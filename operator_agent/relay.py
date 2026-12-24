"""Relay transport (ported from the Week 2 harness): connect OUT to Sim Hours, no public URL.

    python -m operator_agent.server relay

Each poller loops endpoint_inbox_next -> endpoint_inbox_ack -> handle -> endpoint_reply. Items are
calls of the five operator tools (and health/probe items, answered with describe). Answers are kept
by message id, so a re-offered item gets the same reply. Nothing is signed over the relay: the
relay key is the auth. Env: SIMHOURS_RELAY_KEY (swrelay.v1....), SIMHOURS_RELAY_URL.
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
from .server import DATA, TOOLS, call_tool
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


class Relay:
    def __init__(self, url: str, key: str):
        self.url, self.key = url, key
        self.done: dict[str, dict] = {}
        self.tasks: set[asyncio.Task] = set()
        self.reply_conn = SharedSession(url, {"Authorization": f"Bearer {key}"})

    async def handle(self, s: ClientSession, item: dict) -> None:
        mid = str(_first(item, "message_id", "id"))
        kind = str(_first(item, "kind", "type", default="call")).lower()
        if mid in self.done:
            await self._reply(s, mid, self.done[mid])
            return
        try:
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
        self.done[mid] = reply
        await self._reply(s, mid, reply)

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
                            await asyncio.wait_for(s.call_tool("endpoint_inbox_ack", {"message_id": mid}), 30)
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
    log.info("relay worker starting: %d pollers -> %s", POLLERS, url)
    await asyncio.gather(*(relay.poller(i + 1) for i in range(POLLERS)))
