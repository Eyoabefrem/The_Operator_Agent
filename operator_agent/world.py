"""The world: Sim Hours' MCP door for this run (world.mcp_url + operator_token).

The operator contract names the door but not its tools, so the client lists them at session
start, saves the catalogue (data/world_tools.json) and finds each role by name:

  mail_send       send an email to a simulated prospect
  contacts        list the prospects (people and companies) of the market
  calendar_free   the owner's free slots          calendar_book   book a call in a slot
  approval        ask the owner to approve something (answers arrive as approval.decided)
  notify          tell the owner something        delivery        place a pilot order

A role with no matching tool is simply absent: the agents fall back (no slots -> hand the call to
the owner, no approval tool -> the approval waits in our own queue and the owner report lists it).

All writes check the kill switch first (contract: after stop, no more writes to the world).
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from pathlib import Path
from typing import Any

from .mcpconn import SharedSession

log = logging.getLogger("oa.world")

ROLES: dict[str, list[str]] = {
    "mail_send": [r"(mail|email).*(send|compose|post)", r"send.*(mail|email|message)", r"^send$"],
    "contacts": [r"(contact|prospect|lead|crm|people|person|compan).*(list|search|get|all)", r"list.*(contact|prospect|lead|people|compan)"],
    "calendar_free": [r"(calendar|slot|availability).*(free|list|get|avail)", r"free.*slot", r"availability"],
    "calendar_book": [r"(calendar|call|meeting).*(book|create|schedule)", r"book.*(call|slot|meeting)", r"schedule.*call"],
    "approval": [r"approval.*(request|create|ask)", r"(request|ask).*approv"],
    "notify": [r"(owner|notify|notice|report).*(send|post|tell|notify|message)", r"notify"],
    "delivery": [r"submit_order", r"(order|pilot|delivery).*(submit|create|place)"],
    "order_status": [r"order_status", r"(order|pilot|delivery).*(status|track)"],
    # Who the agent may ask (the owner's people) and the brief: in Sim Hours worlds, `view` and
    # `ask_person` (Factory contract v1 section 4); people answer what the question names.
    "view": [r"^view$", r"^(brief|run)_?view$", r"view_(brief|run|world)"],
    "ask_person": [r"^ask_person$", r"ask.*(person|persona|people|colleague|team|staff)"],
}
WRITE_ROLES = {"mail_send", "calendar_book", "approval", "notify", "delivery", "ask_person"}   # none after a stop


class WorldToolError(RuntimeError):
    pass


def unwrap(tool: str, out: Any) -> Any:
    """World answers may be wrapped as {"ok", "data": {"status", "response"}, "error"}."""
    if not (isinstance(out, dict) and "data" in out and ("ok" in out or "error" in out)):
        return out
    if out.get("ok") is False or out.get("error"):
        raise WorldToolError(f"{tool}: {out.get('error')}")
    data = out.get("data")
    if isinstance(data, dict) and "response" in data:
        return data["response"]
    return data


def _result(name: str, res) -> Any:
    text = "".join(getattr(c, "text", "") for c in (res.content or []))
    if getattr(res, "isError", False):
        raise WorldToolError(f"{name}: {text[:300]}")
    out = getattr(res, "structuredContent", None)
    if not out:
        try:
            out = json.loads(text)
        except (ValueError, TypeError):
            return text
    if isinstance(out, dict) and set(out) == {"result"}:
        out = out["result"]
    return unwrap(name, out)


class World:
    def __init__(self, mcp_url: str, token: str, *, data_dir: Path, killed=lambda: False):
        self.url = mcp_url
        self.conn = SharedSession(mcp_url, {"Authorization": f"Bearer {token}"})
        self.data_dir = data_dir
        self.killed = killed
        self.tools: dict[str, dict] = {}
        self.roles: dict[str, str] = {}
        self.calls_log = data_dir / "world_calls.jsonl"

    async def discover(self) -> dict:
        s = await self.conn.session()
        res = await s.list_tools()
        self.tools = {t.name: {"description": t.description or "", "input_schema": t.inputSchema}
                      for t in res.tools}
        for role, pats in ROLES.items():
            for name in self.tools:
                if any(re.search(p, name, re.I) for p in pats):
                    self.roles[role] = name
                    break
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "world_tools.json").write_text(
            json.dumps({"url": self.url, "roles": self.roles, "tools": self.tools}, indent=2), encoding="utf-8")
        log.info("world tools: %d, roles: %s", len(self.tools), self.roles)
        return self.roles

    def has(self, role: str) -> bool:
        return role in self.roles

    def _log(self, rec: dict) -> None:
        with self.calls_log.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, default=str)[:8000] + "\n")

    async def call(self, name: str, args: dict) -> Any:
        is_write = name in {self.roles.get(r) for r in WRITE_ROLES}
        if is_write and self.killed():
            raise WorldToolError(f"{name}: refused, the kill switch is on")
        res = await self.conn.call_tool(name, args)
        out = _result(name, res)
        self._log({"tool": name, "args": args, "out": out})
        return out

    async def role(self, role: str, args: dict) -> Any:
        if role not in self.roles:
            raise WorldToolError(f"no world tool for {role}")
        name = self.roles[role]
        schema = (self.tools[name].get("input_schema") or {}).get("properties", {})
        return await self.call(name, fit_args(args, schema))

    async def close(self) -> None:
        await self.conn.close()


ALIASES = {
    "to": ["to", "recipient", "email", "to_email", "address", "contact_id", "person_id"],
    "subject": ["subject", "title"],
    "body": ["body", "text", "content", "message"],
    "idempotency_key": ["idempotency_key", "idem_key", "client_ref", "external_id", "dedupe_key", "key"],
    "slot": ["slot", "start", "start_at", "time", "when"],
    "person_id": ["person_id", "contact_id", "prospect_id", "attendee", "with"],
    "kind": ["kind", "type", "category"],
    "summary": ["summary", "reason", "text", "description", "message"],
    "payload": ["payload", "details", "data"],
    "persona_id": ["persona_id", "person_id", "person", "persona", "id", "to"],
    "question": ["question", "text", "message", "q", "prompt"],
    "order_id": ["order_id", "id", "reference"],
    "client_name": ["client_name", "client", "customer", "company"],
    "request_text": ["request_text", "request", "spec", "description", "text"],
}


def fit_args(args: dict, schema_props: dict) -> dict:
    """Rename our argument names to the tool's (by known aliases); drop what it does not take."""
    if not schema_props:
        return args
    out = {}
    for ours, val in args.items():
        if ours in schema_props:
            out[ours] = val
            continue
        for alias in ALIASES.get(ours, []):
            if alias in schema_props and alias not in out:
                out[alias] = val
                break
    return out


def records(obj: Any) -> list[dict]:
    """Every dict in a nested answer that looks like a person (has an email or a name)."""
    found: list[dict] = []

    def walk(x):
        if isinstance(x, dict):
            if any(k in x for k in ("email", "email_address")) or ("name" in x and any(k in x for k in ("company", "role", "title", "org"))):
                found.append(x)
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    walk(obj)
    return found


class WorldMailer:
    """Outbox mailer that sends through the world's mail tool, from the runtime's worker thread."""

    def __init__(self, world: World, loop: asyncio.AbstractEventLoop, addr_of_person):
        self.world, self.loop, self.addr_of_person = world, loop, addr_of_person

    def send(self, *, idem_key: str, to: str, subject: str, body: str, meta: dict) -> dict:
        fut = asyncio.run_coroutine_threadsafe(
            self.world.role("mail_send", {"to": to, "subject": subject, "body": body, "idempotency_key": idem_key}),
            self.loop)
        out = fut.result(timeout=40)
        return {"world": out if isinstance(out, (dict, str)) else str(out), "idem_key": idem_key}
