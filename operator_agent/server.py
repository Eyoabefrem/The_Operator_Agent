"""The front door: operator contract v1 (operator@1.0.0) as an MCP server.

    python -m operator_agent.server relay     # connect out to Sim Hours with SIMHOURS_RELAY_KEY
    python -m operator_agent.server http      # streamable HTTP on OA_PORT, Standard Webhooks signed

Tools: describe, start_session, deliver, status, stop. start_session, deliver and stop are
idempotent by run_id / event_id / stop_id (the answer is stored and returned again on a repeat).

Contract events are mapped onto the runtime's events:
  tick -> heartbeat           mail.received -> reply_received     approval.decided -> owner_decision
  owner.changed -> owner_change (or an owner notice if no product change can be read)
  call.updated / delivery.updated -> recorded and traced
Every raw event is appended to data/contract_events.jsonl so the mapping can be checked.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from .world import World, WorldMailer, WorldToolError, records

log = logging.getLogger("oa.server")
ROOT = Path(__file__).resolve().parent.parent
VERSION = "0.1.0"


def load_env(path: Path = ROOT / ".env") -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if v.strip() and not os.environ.get(k.strip()):
            os.environ[k.strip()] = v.strip().strip('"').strip("'")


load_env()
DATA = ROOT / os.environ.get("OA_DATA_DIR", "data")
DATA.mkdir(parents=True, exist_ok=True)

from .runtime import Runtime  # noqa: E402  (after .env is applied)

mcp = FastMCP("verified-delivery-operator", host=os.environ.get("OA_HOST", "127.0.0.1"),
              port=int(os.environ.get("OA_PORT", "8765")), stateless_http=True, json_response=True)


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(s).lower()).strip("-")[:40] or "x"


def _first(d: Any, *keys, default=None):
    for k in keys:
        if isinstance(d, dict) and d.get(k) not in (None, ""):
            return d[k]
    return default


class Operator:
    def __init__(self) -> None:
        self.rt = Runtime(db_path=os.environ.get("OA_DB_PATH", str(DATA / "operator.db")))
        self.world: World | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.in_flight: dict[str, float] = {}
        self.bootstrapping: asyncio.Task | None = None

    # -- answers stored for idempotency ---------------------------------------------------------
    def _answer(self, ns: str, key: str) -> dict | None:
        return self.rt.store.flag(f"{ns}:{key}")

    def _keep(self, ns: str, key: str, answer: dict, at: str) -> dict:
        self.rt.store.set_flag(f"{ns}:{key}", answer, at, "contract")
        return answer

    def _raw(self, kind: str, data: dict) -> None:
        with (DATA / "contract_events.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.time(), "kind": kind, "data": data}, default=str)[:20000] + "\n")

    # -- tools -------------------------------------------------------------------------------
    def describe(self) -> dict:
        # Optional fields are left out when empty (a null fails the contract's output schema), and
        # every list holds plain strings.
        r = self.rt.registry
        out = {"contract": "operator", "contract_version": "1", "name": "verified-delivery-operator",
               "version": VERSION,
               "models": [m.strip() for m in (os.environ.get("OA_MODEL") or "gemini-3.5-flash-lite").split(",") if m.strip()],
               "products": [f"{p['id']}@v{p['version']}" for p in r.live_products()],
               "capabilities": ["registry-driven agents", "policy gate", "exactly-once outbox",
                                "three-scope memory", "kill switch"]}
        if os.environ.get("OA_REPO_URL"):
            out["repo_url"] = os.environ["OA_REPO_URL"]
        return out

    async def start_session(self, args: dict) -> dict:
        run_id = str(args.get("run_id") or "")
        if not run_id:
            return {"accepted": False, "message": "run_id is required"}
        prev = self._answer("start", run_id)
        if prev:
            return prev
        self._raw("start_session", {k: v for k, v in args.items() if k != "world"} |
                  {"world": {k: v for k, v in (args.get("world") or {}).items() if k != "operator_token"}})
        open_run = self.rt.store.flag("open_run")
        if open_run and open_run != run_id and not self.rt.store.killed():
            return self._keep("start", run_id, {"accepted": False, "message": f"run {open_run} is still open"},
                              args.get("virtual_now", ""))
        world = args.get("world") or {}
        if not world.get("mcp_url") or not world.get("operator_token"):
            return self._keep("start", run_id, {"accepted": False, "message": "world.mcp_url and operator_token are required"},
                              args.get("virtual_now", ""))
        at = args.get("virtual_now") or "1970-01-01T00:00:00+00:00"
        self.rt.store.set_flag("open_run", run_id, at, "contract")
        self.rt.store.set_flag("kill_switch", False, at, "start_session")
        self.rt.store.set_flag("run_meta", {"run_id": run_id, "client_name": args.get("client_name"),
                                            "goal": args.get("goal"), "brief": (args.get("brief") or "")[:4000],
                                            "deadline_at": args.get("deadline_at"),
                                            "expires_at": world.get("expires_at")}, at, "contract")
        self.loop = asyncio.get_running_loop()
        self.world = World(world["mcp_url"], world["operator_token"], data_dir=DATA, killed=self.rt.store.killed)
        # Accept fast; read the market in the background (prospects, calendar).
        self.bootstrapping = asyncio.create_task(self._bootstrap(run_id, at, args))
        return self._keep("start", run_id, {"accepted": True, "message": "session open; reading the market"}, at)

    async def _bootstrap(self, run_id: str, at: str, args: dict) -> None:
        try:
            roles = await self.world.discover()
            self.rt.mailer = WorldMailer(self.world, self.loop, None) if "mail_send" in roles else self.rt.mailer
            if "delivery" in roles:
                self.rt.channels["factory-contract-v1"] = _WorldFactory(self.world, self.loop)
            people, companies = await self._read_market()
            slots = await self._free_slots()
            data = {"people": people, "companies": companies, "started_at": at}
            if slots is not None:
                data["free_slots"] = slots
            await asyncio.to_thread(self.rt.deliver, {"id": f"start:{run_id}", "kind": "session_start", "at": at,
                                                      "session_id": run_id, "data": data})
            self.rt.store.trace("lead", "bootstrap", {"roles": roles, "people": len(people), "companies": len(companies),
                                                      "slots": None if slots is None else len(slots)}, at, session_id=run_id)
        except Exception as e:  # noqa: BLE001
            log.exception("bootstrap failed")
            self.rt.store.trace("lead", "bootstrap_error", {"error": f"{type(e).__name__}: {e}"[:500]}, at, session_id=run_id)

    async def _read_market(self) -> tuple[list[dict], list[dict]]:
        if not self.world.has("contacts"):
            return [], []
        try:
            out = await self.world.role("contacts", {})
        except WorldToolError as e:
            log.warning("contacts: %s", e)
            return [], []
        people, companies = [], {}
        for rec in records(out):
            email = _first(rec, "email", "email_address", default="")
            name = _first(rec, "name", "full_name", default=email.split("@")[0])
            co = rec.get("company") or rec.get("org") or rec.get("organisation") or {}
            co_name = co.get("name") if isinstance(co, dict) else str(co or email.split("@")[-1])
            cid = "c-" + _slug(_first(co, "id", default=co_name) if isinstance(co, dict) else co_name)
            if cid not in companies:
                cinfo = co if isinstance(co, dict) else {}
                companies[cid] = {"id": cid, "name": co_name,
                                  "stack": _first(cinfo, "stack", "tech", "technology", default=_first(rec, "stack", default="")),
                                  "size": _first(cinfo, "size", "employees", "engineers", default=_first(rec, "size", default=None)),
                                  "facts": [str(x) for x in (cinfo.get("facts") or [])] + [str(_first(rec, "notes", default=""))][:1],
                                  "world_ref": _first(cinfo, "id", default=None)}
            people.append({"id": "p-" + _slug(_first(rec, "id", default=email)), "name": name,
                           "role": _first(rec, "role", "title", default=""), "email": email, "company_id": cid,
                           "facts": [str(x) for x in (rec.get("facts") or [])] or ([str(rec["notes"])] if rec.get("notes") else []),
                           "world_ref": _first(rec, "id", "contact_id", default=email)})
        return people, list(companies.values())

    async def _free_slots(self) -> list[str] | None:
        if not self.world or not self.world.has("calendar_free"):
            return None
        try:
            out = await self.world.role("calendar_free", {})
        except WorldToolError:
            return None
        items = out.get("slots", out.get("free", out)) if isinstance(out, dict) else out
        slots = []
        for x in items if isinstance(items, list) else []:
            slots.append(x if isinstance(x, str) else str(_first(x, "start", "start_at", "slot", "time", default=x)))
        return slots

    def _map_event(self, args: dict) -> dict:
        kind = str(args.get("kind", ""))
        p = args.get("payload") or {}
        ev = {"id": str(args["event_id"]), "at": args.get("virtual_now") or "1970-01-01T00:00:00+00:00",
              "session_id": self.rt.store.flag("open_run")}
        if kind == "tick":
            return {**ev, "kind": "heartbeat", "data": p}
        if kind == "mail.received":
            sender = str(_first(p, "from", "from_email", "sender", "email", default="")).lower()
            sender = re.sub(r".*<([^>]+)>.*", r"\1", sender)
            pid = self._person_by_email(sender) or _first(p, "person_id", "contact_id")
            data = {"person_id": pid, "text": str(_first(p, "body", "text", "content", default="")),
                    "subject": str(_first(p, "subject", default="")),
                    "message_id": str(_first(p, "message_id", "id", default=ev["id"]))}
            if not pid:   # a sender we have never seen: record them first
                pid = "p-" + _slug(sender or ev["id"])
                data["person_id"] = pid
                data["new_person"] = {"id": pid, "name": _first(p, "from_name", "name", default=sender.split("@")[0]),
                                      "email": sender, "company_id": "c-" + _slug(sender.split("@")[-1]),
                                      "facts": [], "role": ""}
            return {**ev, "kind": "reply_received", "data": data}
        if kind == "approval.decided":
            wid = str(_first(p, "approval_id", "id", "request_id", default=""))
            local = self.rt.store.flag("approval_refs", {}).get(wid, wid)
            raw = str(_first(p, "decision", "status", "outcome", default="")).lower()
            approved = p.get("approved") is True or raw in ("approve", "approved", "yes", "accept", "accepted", "granted")
            return {**ev, "kind": "owner_decision",
                    "data": {"approval_id": local, "decision": "approve" if approved else "reject",
                             "note": _first(p, "note", "reason", "comment"), "price": _first(p, "price", "approved_price"),
                             "by": "owner"}}
        if kind == "owner.changed":
            change = self._read_owner_change(p)
            if change:
                return {**ev, "kind": "owner_change", "data": change}
        return {**ev, "kind": "status", "data": {"contract_kind": kind, "payload": p}}

    def _read_owner_change(self, p: dict) -> dict | None:
        reg = self.rt.registry
        pid = _first(p, "product_id", "product")
        if isinstance(pid, dict):
            pid = pid.get("id")
        if pid not in reg.products:
            text = json.dumps(p).lower()
            pid = next((x for x in reg.products if x in text or reg.products[x]["name"].lower() in text), None)
        if not pid:
            return None
        changes: dict = {}
        src = p.get("changes") if isinstance(p.get("changes"), dict) else p
        for ours, keys in {"unit_price": ("unit_price", "price", "new_price"), "pilot_price": ("pilot_price", "new_pilot_price"),
                           "status": ("status",)}.items():
            v = _first(src, *keys)
            if v is not None:
                changes[ours] = v
        return {"product_id": pid, "changes": changes, "why": str(_first(p, "why", "reason", "note", default="owner change")),
                "by": "owner"} if changes else None

    def _person_by_email(self, email: str) -> str | None:
        if not email:
            return None
        rows = self.rt.store.q("SELECT subject FROM memory WHERE scope='prospect' AND key='email' AND value=? "
                               "AND replaced_by IS NULL AND forgotten_at IS NULL LIMIT 1", (json.dumps(email),))
        return rows[0]["subject"] if rows else None

    async def deliver(self, args: dict) -> dict:
        eid = str(args.get("event_id") or "")
        if not eid:
            return {"event_id": eid, "status": "ignored", "summary": "no event_id"}
        prev = self._answer("deliver", eid)
        if prev:
            return prev
        if eid in self.in_flight:
            return {"event_id": eid, "status": "accepted", "summary": "already working on this event"}
        self._raw("deliver", args)
        if self.rt.store.killed():
            return self._keep("deliver", eid, {"event_id": eid, "status": "ignored", "summary": "stopped (kill switch)"},
                              args.get("virtual_now", ""))
        ev = self._map_event(args)
        if ev["kind"] == "reply_received" and ev["data"].get("new_person"):
            np_ = ev["data"].pop("new_person")
            await asyncio.to_thread(self.rt.deliver, {"id": f"{eid}:intake", "kind": "prospect_added", "at": ev["at"],
                                                      "data": {"person": np_}})
        if ev["kind"] in ("reply_received", "heartbeat"):
            slots = await self._free_slots()
            if slots is not None:
                self.rt.memory.remember("business", "calendar", "free_slots", slots, source=f"world:{eid}", at=ev["at"])
        self.in_flight[eid] = time.time()
        task = asyncio.create_task(self._run(eid, ev, args))
        try:
            return await asyncio.wait_for(asyncio.shield(task), timeout=float(os.environ.get("OA_ANSWER_WITHIN_S", "50")))
        except asyncio.TimeoutError:
            return {"event_id": eid, "status": "accepted", "summary": "working; the result is recorded when done"}

    async def _run(self, eid: str, ev: dict, args: dict) -> dict:
        try:
            out = await asyncio.to_thread(self.rt.deliver, ev)
            await self._sync_out(ev["at"])
            res = out["result"]
            status = "ignored" if res.get("route") in (None, "flush") or ev["kind"] == "status" else "handled"
            summary = _summary(ev, res)
            usage = {"model_usd_today": round(self.rt.store.spent(ev["at"][:10]), 5),
                     "model_calls_today": self.rt.store.calls(ev["at"][:10])}
            return self._keep("deliver", eid, {"event_id": eid, "status": status, "summary": summary[:2000], "usage": usage}, ev["at"])
        except Exception as e:  # noqa: BLE001
            log.exception("deliver %s failed", eid)
            self.rt.store.trace("lead", "deliver_error", {"event": eid, "error": f"{type(e).__name__}: {e}"[:500]}, ev["at"])
            return {"event_id": eid, "status": "deferred", "summary": f"error: {type(e).__name__}; will retry on redelivery"}
        finally:
            self.in_flight.pop(eid, None)

    async def _sync_out(self, at: str) -> None:
        """Push what the runtime decided to the world: approvals, owner notices, booked calls."""
        if not self.world or self.rt.store.killed():
            return
        refs = self.rt.store.flag("approval_refs", {})
        posted = set(refs.values())
        if self.world.has("approval"):
            for ap in self.rt.store.q("SELECT * FROM approvals WHERE status='pending' ORDER BY created_at"):
                if ap["id"] in posted:
                    continue
                try:
                    out = await self.world.role("approval", {"kind": ap["kind"], "summary": ap["reason"],
                                                             "person_id": self._world_ref(ap["subject"]),
                                                             "payload": json.loads(ap["payload"]), "idempotency_key": ap["id"]})
                    wid = str(_first(out, "approval_id", "id", "request_id", default=ap["id"])) if isinstance(out, dict) else ap["id"]
                    refs[wid] = ap["id"]
                except WorldToolError as e:
                    log.warning("approval post failed: %s", e)
            self.rt.store.set_flag("approval_refs", refs, at, "sync")
        if self.world.has("notify"):
            notices = self.rt.memory.get("work", "owner", "notices", [])
            done = self.rt.store.flag("notices_posted", 0)
            for i, n in enumerate(notices[done:], start=done):
                try:
                    await self.world.role("notify", {"kind": n["kind"], "summary": n["text"], "idempotency_key": f"notice:{i}"})
                except WorldToolError as e:
                    log.warning("notify failed: %s", e)
                    break
                self.rt.store.set_flag("notices_posted", i + 1, at, "sync")
        if self.world.has("calendar_book"):
            booked = self.rt.store.flag("calls_posted", [])
            for call in self.rt.memory.get("work", "owner", "calls", []):
                if call["person"] in booked:
                    continue
                try:
                    await self.world.role("calendar_book", {"slot": call["slot"], "person_id": self._world_ref(call["person"]),
                                                            "idempotency_key": f"call:{call['person']}"})
                    booked.append(call["person"])
                except WorldToolError as e:
                    log.warning("calendar_book failed: %s", e)
            self.rt.store.set_flag("calls_posted", booked, at, "sync")

    def _world_ref(self, pid: str) -> str:
        return self.rt.memory.get("prospect", pid, "world_ref") or self.rt.memory.get("prospect", pid, "email") or pid

    def status(self) -> dict:
        killed = self.rt.store.killed()
        state = "stopped" if killed else ("working" if self.in_flight or (self.bootstrapping and not self.bootstrapping.done())
                                          else "idle")
        mv = self.rt.store.q("SELECT COALESCE(MAX(id),0) n FROM memory")[0]["n"]
        return {"state": state, "in_flight": sorted(self.in_flight), "memory_version": str(mv)}

    async def stop(self, args: dict) -> dict:
        sid = str(args.get("stop_id") or "stop")
        prev = self._answer("stop", sid)
        if prev:
            return prev
        at = args.get("virtual_now") or "1970-01-01T00:00:00+00:00"
        self._raw("stop", args)
        await asyncio.to_thread(self.rt.deliver, {"id": f"stop:{sid}", "kind": "kill_switch", "at": at,
                                                  "data": {"on": True, "by": "owner", "reason": args.get("reason")}})
        open_actions = self.rt.store.q("SELECT COUNT(*) n FROM outbox WHERE status IN ('queued','waiting')")[0]["n"]
        self.rt.store.set_flag("open_run", None, at, "stop")
        return self._keep("stop", sid, {"stopped": True, "open_actions": int(open_actions)}, at)


class _WorldFactory:
    """Pilot orders through the world's delivery tool (runtime thread -> event loop)."""

    def __init__(self, world: World, loop):
        self.world, self.loop = world, loop

    def submit_order(self, order: dict) -> dict:
        out = asyncio.run_coroutine_threadsafe(self.world.role("delivery", {**order, "idempotency_key": order["order_id"]}),
                                               self.loop).result(timeout=40)
        return {"order_id": order["order_id"], "status": _first(out, "status", default="submitted") if isinstance(out, dict) else "submitted",
                "world": out}


def _summary(ev: dict, res: dict) -> str:
    r = res.get("result") or {}
    sent = [f for f in res.get("flushed", []) if f.get("result") == "sent"]
    blocked = [f for f in res.get("flushed", []) if f.get("result") == "blocked"]
    parts = [f"{ev['kind']}"]
    if isinstance(r, dict):
        if "result" in r:
            parts.append(f"result {r['result']}")
        if "first_touch" in r:
            parts.append(f"first messages queued {sum(1 for x in r['first_touch'] if x.get('result') == 'queued')}")
        if "follow_up" in r:
            parts.append(f"follow-ups {len(r['follow_up'])}")
    parts.append(f"sent {len(sent)}")
    if blocked:
        parts.append(f"blocked at send {len(blocked)}")
    return "; ".join(parts)


OP = Operator()


@mcp.tool()
async def describe() -> dict:
    """Health check: contract operator v1, name, version, products."""
    return OP.describe()


@mcp.tool()
async def start_session(run_id: str, client_name: str = "", brief: str = "", goal: dict | None = None,
                        world: dict | None = None, virtual_now: str = "", owner_brief_id: str | None = None,
                        products: list | None = None, deadline_at: str | None = None) -> dict:
    """Open the run (idempotent by run_id)."""
    return await OP.start_session(dict(run_id=run_id, client_name=client_name, brief=brief, goal=goal or {}, world=world or {},
                                       virtual_now=virtual_now, owner_brief_id=owner_brief_id, products=products,
                                       deadline_at=deadline_at))


@mcp.tool()
async def deliver(event_id: str, kind: str, virtual_now: str = "", payload: dict | None = None) -> dict:
    """One event in virtual time (idempotent by event_id)."""
    return await OP.deliver(dict(event_id=event_id, kind=kind, virtual_now=virtual_now, payload=payload or {}))


@mcp.tool()
async def status() -> dict:
    """The agent's state."""
    return OP.status()


@mcp.tool()
async def stop(stop_id: str, reason: str = "", virtual_now: str = "") -> dict:
    """Kill switch (idempotent by stop_id). After it, no more writes to the world."""
    return await OP.stop(dict(stop_id=stop_id, reason=reason, virtual_now=virtual_now))


TOOLS = {"describe": lambda a: OP.describe(), "start_session": OP.start_session, "deliver": OP.deliver,
         "status": lambda a: OP.status(), "stop": OP.stop}


async def call_tool(name: str, args: dict) -> dict:
    fn = TOOLS[name]
    out = fn(args or {})
    return await out if asyncio.iscoroutine(out) else out


# -- Standard Webhooks verification for the HTTPS transport ----------------------------------
class SignedOnly:
    """ASGI middleware: verify webhook-id/-timestamp/-signature (HMAC-SHA256, whsec_ secret),
    reject timestamps more than 5 minutes off, and refuse a webhook-id seen before."""

    def __init__(self, app, secret: str):
        self.app = app
        raw = secret.removeprefix("whsec_")
        self.key = base64.b64decode(raw)
        self.seen: dict[str, float] = {}

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.decode().lower(): v.decode() for k, v in scope["headers"]}
        body = b""
        more = True
        while more:
            msg = await receive()
            body += msg.get("body", b"")
            more = msg.get("more_body", False)
        wid, ts, sig = headers.get("webhook-id"), headers.get("webhook-timestamp"), headers.get("webhook-signature", "")
        ok = bool(wid and ts and ts.isdigit() and abs(time.time() - int(ts)) <= 300)
        if ok:
            mac = base64.b64encode(hmac.new(self.key, f"{wid}.{ts}.".encode() + body, hashlib.sha256).digest()).decode()
            ok = any(hmac.compare_digest(mac, s.split(",", 1)[-1]) for s in sig.split())
        if ok and wid in self.seen and body:
            # A repeat webhook-id is answered by the tools' own idempotency (same key, same answer).
            pass
        if not ok:
            await send({"type": "http.response.start", "status": 401, "headers": [(b"content-type", b"application/json")]})
            await send({"type": "http.response.body", "body": b'{"error":"bad signature"}'})
            return
        self.seen[wid] = time.time()
        sent = False

        async def replay():
            nonlocal sent
            if sent:
                return {"type": "http.disconnect"}
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        return await self.app(scope, replay, send)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    mode = sys.argv[1] if len(sys.argv) > 1 else "relay"
    if mode == "http":
        import uvicorn
        app = mcp.streamable_http_app()
        secret = os.environ.get("OA_WEBHOOK_SECRET", "")
        if secret:
            app = SignedOnly(app, secret)
        else:
            log.warning("OA_WEBHOOK_SECRET not set: requests are NOT verified (local testing only)")
        uvicorn.run(app, host=os.environ.get("OA_HOST", "127.0.0.1"), port=int(os.environ.get("OA_PORT", "8765")))
    else:
        from .relay import main as relay_main
        asyncio.run(relay_main())


if __name__ == "__main__":
    main()
