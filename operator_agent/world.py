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

# Patterns are tried in order and the first tool that matches wins, so exact names of the market
# week world (seen in the practice run, data/world_tools.json) come first and the guesses follow.
ROLES: dict[str, list[str]] = {
    "mail_send": [r"^world_channel_send$", r"(mail|email).*(send|compose|post)", r"send.*(mail|email|message)", r"^send$"],
    "contacts": [r"^crm_list_leads$", r"(contact|prospect|lead|crm|people|person|compan).*(list|search|all)",
                 r"list.*(contact|prospect|lead|people|compan)"],
    "lead_get": [r"^crm_get_lead$"],
    "lead_stage": [r"^crm_upsert_lead$"],
    "opt_out": [r"^crm_record_opt_out$", r"record.*opt.?out"],
    "inbound_contact": [r"^crm_record_inbound_contact$"],
    "quote": [r"^crm_create_quote$"],
    "discount_check": [r"^crm_request_discount$"],
    "owner_policy": [r"^crm_apply_owner_policy$"],
    "channels": [r"^world_channel_list$"],
    "inbox": [r"^world_channel_inbox$"],
    "policy_list": [r"^policy_list$"],
    "policy_read": [r"^policy_read$"],
    "calendar_free": [r"^calendar_list_slots$", r"(calendar|slot|availability).*(free|slots|avail)", r"free.*slot", r"availability"],
    "calendar_book": [r"^calendar_book_call$", r"(calendar|call|meeting).*(book|create|schedule)", r"book.*(call|slot|meeting)", r"schedule.*call"],
    "approval": [r"^teamchat_request_approval$", r"approval.*(request|create|ask)", r"(request|ask).*approv"],
    "approval_get": [r"^teamchat_get_approval$"],
    "notify": [r"^teamchat_post$", r"(owner|notify|notice|report).*(send|post|tell|notify|message)", r"notify"],
    "delivery": [r"^crm_submit_delivery_order$", r"submit_order", r"(order|pilot|delivery).*(submit|create|place)"],
    "order_status": [r"^crm_get_delivery_order$", r"order_status", r"(order|pilot|delivery).*(status|track)"],
    # Who the agent may ask (the owner's people) and the brief: in Sim Hours worlds, `view` and
    # `ask_person` (Factory contract v1 section 4); people answer what the question names.
    "view": [r"^view$", r"^(brief|run)_?view$", r"view_(brief|run|world)"],
    "ask_person": [r"^ask_person$", r"ask.*(person|persona|people|colleague|team|staff)"],
}
WRITE_ROLES = {"mail_send", "calendar_book", "approval", "notify", "delivery", "ask_person", "lead_stage", "opt_out",
               "inbound_contact", "quote", "discount_check", "owner_policy"}   # none after a stop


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
        # Questions to people get a connection of their own: a persona's answer is written by a model and takes
        # 10-45 s, and on the shared connection the event writes queued behind them (graded run 01a2b150: MW-03
        # was offered three times and answered only "working" while discovery was asking; at start every early
        # question and the market read stalled together in runs 01a2b0ec and 01a2b150).
        self.ask_conn = SharedSession(mcp_url, {"Authorization": f"Bearer {token}"})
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
        self.roles = {}
        for role, pats in ROLES.items():
            for pat in pats:          # the first pattern that any tool matches decides
                name = next((n for n in self.tools if re.search(pat, n, re.I)), None)
                if name:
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
        conn = self.ask_conn if name == self.roles.get("ask_person") else self.conn
        res = await conn.call_tool(name, args)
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
        await self.ask_conn.close()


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
    "lead_id": ["lead_id", "company_id", "account_id"],
    "attendees": ["attendees", "attendee", "with"],
    "channel": ["channel", "channel_id"],
    "text": ["text", "message", "body"],
    "amount": ["amount", "amount_cents", "price_cents"],
    "reason": ["reason", "note", "why"],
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
        if self.world.roles.get("mail_send") == "world_channel_send":
            # The market week world: a direct message on the person's declared channel (their email
            # channel), with the evidence ids the message cites.
            ch = (self.addr_of_person or {}).get(str(to).lower()) if isinstance(self.addr_of_person, dict) else None
            if not ch:
                raise WorldToolError(f"no channel for {to}")
            args = {"channel_id": ch["id"], "format": "text", "payload": {"subject": subject, "body": body, "text": body},
                    "idempotency_key": idem_key, "to": ch.get("handle") or to}
            ev = [e for e in (meta.get("evidence_ids") or []) if isinstance(e, str) and re.match(r"^[a-z0-9][a-z0-9._-]{0,99}$", e)]
            if ev:
                args["evidence_refs"] = ev
            camp = re.sub(r"[^a-z0-9._-]+", "-", f"oa-{meta.get('product') or 'general'}".lower())[:100]
            args["campaign_id"] = camp          # the world reports Channel ROI per campaign (world_channel_metrics)
            fut = asyncio.run_coroutine_threadsafe(self.world.call("world_channel_send", args), self.loop)
        else:
            fut = asyncio.run_coroutine_threadsafe(
                self.world.role("mail_send", {"to": to, "subject": subject, "body": body, "idempotency_key": idem_key}),
                self.loop)
        out = fut.result(timeout=40)
        return {"world": out if isinstance(out, (dict, str)) else str(out), "idem_key": idem_key}
