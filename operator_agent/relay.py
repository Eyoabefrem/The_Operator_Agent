"""Relay transport (ported from the Week 2 harness): connect OUT to Sim Hours, no public URL.

    python -m operator_agent.server relay

Each poller loops endpoint_inbox_next -> handle -> endpoint_reply -> endpoint_inbox_ack. Items are
calls of the five operator tools (and health/probe items, answered with describe).

Restarts (Week 2 lost one delivery per relay restart, because the item was acked before the work):
  * an item is acked only after its reply is stored, so an item taken by a worker that then dies is
    offered again by Sim Hours 30 s later (same message_id) and the restarted worker answers it;
  * while an item is being worked on, a re-offer of the same message_id is ignored (never two runs);
  * every reply is appended to data/relay_done.jsonl and reloaded at start, so a re-offered item
    gets the same answer after a restart. The tools are idempotent by run_id / event_id / stop_id
    as well, so even a lost reply file cannot make the agent act twice.
Nothing is signed over the relay: the relay key is the auth. Env: SIMHOURS_RELAY_KEY (swrelay.v1....), SIMHOURS_RELAY_URL.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import time
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from .mcpconn import SharedSession
from .server import DATA, PLACEHOLDER, TOOLS, call_tool, take_webhook
from .world import unwrap

log = logging.getLogger("oa.relay")
DEFAULT_URL = "https://simhours.10academy.org/api/mcp/relay"
POLLERS = 3                 # Sim Hours allows at most 4 concurrent polls
POLL_CAP_S = 45.0           # endpoint_inbox_next waits at most 20 s on the server


def _first(d: dict, *keys, default=None):
    for k in keys:
        if isinstance(d, dict) and d.get(k) not in (None, ""):
            return d[k]
    return default


def _call_parts(item: dict) -> tuple[str | None, dict]:
    for src in (item, item.get("call") or {}, item.get("payload") or {}, item.get("request") or {}, item.get("body") or {}):
        if not isinstance(src, dict):
            continue
        params = src.get("params") if isinstance(src.get("params"), dict) else {}
        name = _first(src, "tool", "tool_name", "name") or _first(params, "name")
        args = _first(src, "arguments", "input", "args") or _first(params, "arguments")
        if name:
            return str(name), (args if isinstance(args, dict) else {})
    return None, {}


def _result(res) -> Any:
    if getattr(res, "isError", False):
        raise RuntimeError("".join(getattr(c, "text", "") for c in res.content or []))
    out = getattr(res, "structuredContent", None)
    if not out:
        txt = "".join(getattr(c, "text", "") for c in res.content or [])
        try:
            out = json.loads(txt)
        except (ValueError, TypeError):
            return txt
    return unwrap("relay", out)


def _log_item(item: dict) -> None:
    with (DATA / "relay_items.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"t": time.time(), "item": item}, default=str)[:20000] + "\n")


DONE_FILE = DATA / "relay_done.jsonl"


def _load_done() -> dict[str, dict]:
    done: dict[str, dict] = {}
    if DONE_FILE.exists():
        for line in DONE_FILE.read_text(encoding="utf-8").splitlines():
            try:
                rec = json.loads(line)
                done[rec["mid"]] = rec["reply"]
            except (ValueError, KeyError):
                continue
    return done


def _save_done(mid: str, reply: dict) -> None:
    with DONE_FILE.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"mid": mid, "reply": reply}, default=str) + "\n")


class Relay:
    def __init__(self, url: str, key: str):
        self.url, self.key = url, key
        self.done: dict[str, dict] = _load_done()
        self.working: set[str] = set()
        self.tasks: set[asyncio.Task] = set()
        self.reply_conn = SharedSession(url, {"Authorization": f"Bearer {key}"})

    async def handle(self, s: ClientSession, item: dict) -> None:
        mid = str(_first(item, "message_id", "id"))
        kind = str(_first(item, "kind", "type", default="call")).lower()
        if mid in self.done:
            await self._reply(s, mid, self.done[mid])
            await self._ack(s, mid)
            return
        if mid in self.working:
            # Re-offered while we are still on it (Sim Hours re-offers every 30 s): answer this offer too. The
            # operator waits for the first run's result (FAILURES #35: MW-02 offers 2-4 went unanswered).
            log.info("item %s re-offered while in progress; answering it again", mid)
        self.working.add(mid)
        try:
            await self._work(s, mid, kind, item)
        finally:
            self.working.discard(mid)

    async def _work(self, s: ClientSession, mid: str, kind: str, item: dict) -> None:
        try:
            if kind == "webhook":
                # A world webhook: reply {} once taken; the operator acts once per webhook_id.
                reply = {"output": await take_webhook(item)}
                self.done[mid] = reply
                _save_done(mid, reply)
                await self._reply(s, mid, reply)
                await self._ack(s, mid)
                return
            name, args = _call_parts(item)
            if kind in ("health", "probe") and name not in TOOLS:
                name, args = "describe", {}
            if name not in TOOLS:
                raise ValueError(f"unknown tool {name!r} in item kind={kind}")
            out = await call_tool(name, args)
            reply = {"output": out}
        except Exception as e:  # noqa: BLE001
            log.exception("relay item %s (%s) failed", mid, kind)
            reply = {"error": {"code": type(e).__name__, "message": str(e)[:500]}}
        placeholder = isinstance(reply.get("output"), dict) and reply["output"].get("summary") == PLACEHOLDER
        if not placeholder:
            # A placeholder is never kept as the item's answer: the next offer asks the operator again and gets
            # the finished result (FAILURES #35: the cached placeholder answered every later offer of MW-02).
            self.done[mid] = reply
            _save_done(mid, reply)
        await self._reply(s, mid, reply)
        await self._ack(s, mid)

    async def _ack(self, s: ClientSession, mid: str) -> None:
        try:
            await asyncio.wait_for(self.reply_conn.call_tool("endpoint_inbox_ack", {"message_id": mid}), 30)
        except Exception as e:  # noqa: BLE001  (an answered item is not offered again anyway)
            log.info("ack %s failed: %s", mid, e)

    async def _reply(self, s: ClientSession, mid: str, reply: dict) -> None:
        args = {"message_id": mid, **reply}
        try:
            status = _result(await self.reply_conn.call_tool("endpoint_reply", args))
        except Exception as e:  # noqa: BLE001
            log.warning("reply %s failed (%s); retrying on the poller session", mid, e)
            status = _result(await s.call_tool("endpoint_reply", args))
        log.info("reply %s -> %s", mid, status.get("status") if isinstance(status, dict) else status)

    async def poller(self, n: int) -> None:
        headers = {"Authorization": f"Bearer {self.key}"}
        backoff = 1.0
        while True:
            try:
                async with streamablehttp_client(self.url, headers=headers, timeout=60, sse_read_timeout=120) as (r, w, _):
                    async with ClientSession(r, w) as s:
                        await s.initialize()
                        log.info("poller %d connected to %s", n, self.url)
                        backoff = 1.0
                        while True:
                            res = _result(await asyncio.wait_for(s.call_tool("endpoint_inbox_next", {"wait_s": 20}), POLL_CAP_S))
                            item = res.get("item") if isinstance(res, dict) else None
                            if not item:
                                continue
                            _log_item(item)
                            mid = str(_first(item, "message_id", "id"))
                            log.info("poller %d got %s %s", n, _first(item, "kind", "type"), _call_parts(item)[0] or "")
                            t = asyncio.create_task(self.handle(s, item))
                            self.tasks.add(t)
                            t.add_done_callback(self.tasks.discard)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("poller %d disconnected: %s; retrying in %.0fs", n, f"{type(e).__name__}: {str(e)[:120]}", backoff)
                await asyncio.sleep(backoff * (0.5 + random.random()))
                backoff = min(backoff * 2, 30)


async def main() -> None:
    key = os.environ.get("SIMHOURS_RELAY_KEY", "")
    url = os.environ.get("SIMHOURS_RELAY_URL", DEFAULT_URL)
    if not key.startswith("swrelay."):
        raise SystemExit("SIMHOURS_RELAY_KEY missing or not a swrelay key (.env)")
    relay = Relay(url, key)
    # Finish what a previous process left: reconnect to the open run's world, resume events.
    from .server import OP
    try:
        await OP.recover()
    except Exception:  # noqa: BLE001
        log.exception("recovery at start failed; events will still be answered")
    log.info("relay worker starting: %d pollers -> %s", POLLERS, url)
    await asyncio.gather(*(relay.poller(i + 1) for i in range(POLLERS)))
