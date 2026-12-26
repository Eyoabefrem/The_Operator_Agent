"""The runtime: one LangGraph graph, run once per delivered event.

    START -> lead (route) -> intake | plan | reply | owner | learn | delivery | admin -> flush (outbox) -> END

Exactly-once:
  * deliver() claims the event id in the store first. A repeat of a finished event returns the
    stored result and runs nothing.
  * The graph runs with a SQLite checkpointer, thread id = event id. If the process dies mid-event,
    the next delivery of the same id resumes from the last finished node instead of starting over.
  * Every message goes through the outbox under an idempotency key, so even a re-run node cannot
    send twice.
"""
from __future__ import annotations

import copy
import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from . import registry as registry_mod
from . import rules as learned_rules
from .agents import conversation, delivery, discovery, lead
from .agents.base import Ctx
from .memory import Memory
from .models import Models
from .outbox import Outbox, SandboxMailer
from .policy import Policy
from .store import Store

# Background work that may wait for world events (FAILURES #51), and for how long at most.
LOW_PRIORITY = {"discovery_answer"}
LOW_WAIT_S = float(os.environ.get("OA_LOW_WAIT_S", "90"))

ROUTES = {
    "session_start": "intake", "prospect_added": "intake", "calendar_update": "intake",
    "heartbeat": "plan", "day_start": "plan",
    "reply_received": "reply",
    "owner_decision": "owner", "owner_change": "owner",
    "discovery_answer": "learn", "owner_rule": "learn",
    "order_update": "delivery", "call_update": "delivery",
    "kill_switch": "admin", "status": "admin", "calls_retry": "admin",
}


def _note_numbers(note: str | None) -> list[float]:
    from .policy import _numbers
    return sorted(_numbers(note or ""))


class State(TypedDict, total=False):
    event: dict
    route: str
    result: dict
    flushed: list


class Runtime:
    def __init__(self, *, db_path: str | None = None, checkpoint_path: str | None = None,
                 model_backend=None, mailer=None, channels: dict | None = None, reg=None):
        self.store = Store(db_path)
        self.registry = reg or registry_mod.load()
        self._apply_overrides()
        self.memory = Memory(self.store)
        self.policy = Policy(self.registry, self.store, self.memory)
        self.outbox = Outbox(self.store, self.policy)
        self.models = Models(self.store, daily_usd=self.registry.owner["approves"]["max_spend_per_day_usd"],
                             backend=model_backend)
        self.mailer = mailer or SandboxMailer(self.store)
        self.channels = channels if channels is not None else {"factory-contract-v1": delivery.LocalFactory(self.store)}
        cp = checkpoint_path or (":memory:" if self.store.path == ":memory:" else str(Path(self.store.path).with_suffix(".ckpt.db")))
        self._cp_conn = sqlite3.connect(cp, check_same_thread=False)
        self.checkpointer = SqliteSaver(self._cp_conn)
        self.graph = self._build()
        self._run_lock = threading.RLock()     # one event at a time: no two graphs race on one prospect
        # Events from the world go ahead of the background discovery answers: graded run 01a2b1fb answered MW-01 and
        # MW-02 only after about 15 queued answers had each called the model, and both were graded no_answer
        # (FAILURES #51). A discovery answer waits while a world event is waiting, for at most LOW_WAIT_S.
        self._prio = threading.Condition()
        self._urgent = 0
        self.ask_team = None                   # set by the front door when the world has ask_person

    # -- registry changes made by the owner during a run ---------------------------------------
    def _apply_overrides(self) -> None:
        for ch in self.store.flag("product_changes", []):
            if ch.get("product_id") in self.registry.products:     # a world product is applied once the world is read
                self._apply_change(ch, record=False)

    def _apply_change(self, ch: dict, record: bool = True) -> dict:
        prod = copy.deepcopy(self.registry.product(ch["product_id"]))
        changes = ch["changes"]
        if "unit_price" in changes:
            prod["offer"]["unit_price"] = changes["unit_price"]
        if "pilot_price" in changes and prod["offer"].get("pilot"):
            prod["offer"]["pilot"]["price"] = changes["pilot_price"]
        if "status" in changes:
            prod["status"] = changes["status"]
        if "approved_discounts" in changes:
            prod["offer"]["approved_discounts"] = changes["approved_discounts"]
        prod["version"] = int(prod["version"]) + 1
        prod["lineage"] = prod["lineage"] + [{"version": prod["version"], "by": ch.get("by", "owner"), "at": ch["at"],
                                              "why": ch.get("why", "owner change"),
                                              **({"unit_price": changes["unit_price"]} if "unit_price" in changes else {})}]
        prod["_hash"] = f"{prod['_hash'].split('+')[0]}+v{prod['version']}"
        self.registry.products[prod["id"]] = prod
        if record:
            self.store.set_flag("product_changes", self.store.flag("product_changes", []) + [ch], ch["at"], ch.get("by", "owner"))
        return prod

    # -- graph ------------------------------------------------------------------------------
    def ctx(self, event: dict) -> Ctx:
        return Ctx(self.registry, self.store, self.memory, self.policy, self.outbox, self.models, self.mailer,
                   session_id=event.get("session_id") or self.store.flag("session_id", "local"),
                   event_id=event.get("id"), at=event["at"], channels=self.channels, ask=self.ask_team)

    def _build(self):
        g = StateGraph(State)
        g.add_node("lead", self._n_lead)
        g.add_node("intake", self._n_intake)
        g.add_node("plan", self._n_plan)
        g.add_node("reply", self._n_reply)
        g.add_node("owner", self._n_owner)
        g.add_node("admin", self._n_admin)
        g.add_node("learn", self._n_learn)
        g.add_node("delivery", self._n_delivery)
        g.add_node("flush", self._n_flush)
        g.add_edge(START, "lead")
        g.add_conditional_edges("lead", lambda s: s["route"], ["intake", "plan", "reply", "owner", "learn", "delivery", "admin", "flush"])
        for n in ("intake", "plan", "reply", "owner", "learn", "delivery", "admin"):
            g.add_edge(n, "flush")
        g.add_edge("flush", END)
        return g.compile(checkpointer=self.checkpointer)

    def _n_lead(self, s: State) -> State:
        ev = s["event"]
        route = ROUTES.get(ev["kind"], "flush")
        self.ctx(ev).trace("lead", "route_event", {"kind": ev["kind"], "route": route})
        return {"route": route}

    def _n_intake(self, s: State) -> State:
        ev, c = s["event"], self.ctx(s["event"])
        d = ev.get("data", {})
        src = ev.get("id", "intake")
        if ev["kind"] == "session_start":
            self.store.set_flag("session_id", ev.get("session_id") or src, ev["at"], "operator")
            if not self.store.flag("started_at"):
                self.store.set_flag("started_at", d.get("started_at", ev["at"]), ev["at"], "operator")
        for co in d.get("companies", []) + ([d["company"]] if d.get("company") else []):
            for k, v in co.items():
                if k != "id":
                    self.memory.remember("prospect", co["id"], k, v, source=src, at=ev["at"])
        for p in d.get("people", []) + ([d["person"]] if d.get("person") else []):
            if self.memory.is_dnc(p["id"]):
                continue
            for k, v in p.items():
                if k != "id":
                    self.memory.remember("prospect", p["id"], k, v, source=src, at=ev["at"])
            if self.memory.get("prospect", p["id"], "status") is None:
                self.memory.remember("prospect", p["id"], "status", "new", source=src, at=ev["at"])
        if "free_slots" in d:
            self.memory.remember("business", "calendar", "free_slots", d["free_slots"], source=src, at=ev["at"])
        if ev["kind"] == "session_start" and d.get("brief"):
            # The owner's brief for this run: its rules join the learned rules (stricter only), and a
            # price in it that the registry does not have makes every priced message wait (rules.py).
            self.memory.remember("business", "owner", "brief", str(d["brief"])[:6000], source=src, at=ev["at"])
            discovery.learn_from_text(c, str(d["brief"]), source=f"{src}:brief", by="brief")
        c.trace("lead", "intake", {"people": len(d.get("people", [])) + (1 if d.get("person") else 0),
                                   "companies": len(d.get("companies", [])) + (1 if d.get("company") else 0)})
        return {"result": {"ok": True}}

    def _n_plan(self, s: State) -> State:
        c = self.ctx(s["event"])
        if self.store.killed():
            c.trace("lead", "plan_skipped", {"why": "R14 kill switch"})
            return {"result": {"skipped": "kill switch"}}
        res = lead.plan_day(c)
        res["orders"] = delivery.heartbeat(c)
        res["calls"] = conversation.retry_calls(c)
        return {"result": res}

    def _n_reply(self, s: State) -> State:
        ev, c = s["event"], self.ctx(s["event"])
        d = ev["data"]
        if self.store.killed():
            # Still record what they said (and an opt-out) so nothing is lost; send nothing.
            c.trace("conversation", "reply_held", {"why": "R14 kill switch", "person": d.get("person_id")})
            if conversation.opts_out(d.get("text", "")):
                self.memory.opt_out(d["person_id"], source=ev["id"], at=ev["at"])
            return {"result": {"held": "kill switch"}}
        return {"result": conversation.handle_reply(c, d["person_id"], d.get("message_id") or ev["id"], d.get("text", ""),
                                                    d.get("subject", ""))}

    def _n_owner(self, s: State) -> State:
        ev, c = s["event"], self.ctx(s["event"])
        d = ev["data"]
        if ev["kind"] == "owner_change":
            prod = self._apply_change({**d, "at": ev["at"]})
            c.trace("lead", "owner_change", {"product": prod["id"], "version": prod["version"], "changes": d["changes"]})
            # Re-check every waiting or queued message for that product now; flush re-checks again at send.
            stale = []
            for row in self.store.q("SELECT idem_key FROM outbox WHERE product_id=? AND status IN ('queued','waiting')", (prod["id"],)):
                r = self.outbox.get(row["idem_key"])
                from .policy import Action
                a = Action(**r["meta"]["action"])
                a.at = ev["at"]
                dec = self.policy.check(a)
                if dec.tier == "never":
                    self.store.x("UPDATE outbox SET status='blocked', reason=? WHERE idem_key=?",
                                 ("owner change: " + "; ".join(dec.reasons), row["idem_key"]))
                    stale.append(row["idem_key"])
            c.trace("lead", "owner_change_recheck", {"blocked": stale})
            # Blocked first touches are redrafted at the new price on the next plan.
            for k in stale:
                if k.startswith("first_touch:"):
                    pid = k.split(":", 1)[1]
                    self.store.x("DELETE FROM outbox WHERE idem_key=? AND status='blocked'", (k,))
                    c.trace("lead", "redraft_queued", {"key": k, "person": pid})
            return {"result": {"product": prod["id"], "version": prod["version"], "blocked": stale}}

        aid, decision = d["approval_id"], d["decision"]
        rows = self.store.q("SELECT * FROM approvals WHERE id=?", (aid,))
        if not rows:
            return {"result": {"error": f"unknown approval {aid}"}}
        ap = rows[0]
        if ap["status"] != "pending":
            return {"result": {"already": ap["status"]}}
        status = "approved" if decision == "approve" else "rejected"
        payload = json.loads(ap["payload"])
        if d.get("price") is not None:
            payload["price"] = d["price"]
        self.store.x("UPDATE approvals SET status=?, decided_at=?, decided_by=?, payload=? WHERE id=?",
                     (status, ev["at"], d.get("by", "owner"), json.dumps(payload), aid))
        c.trace("lead", "owner_decision", {"approval": aid, "kind": ap["kind"], "decision": status, "note": d.get("note")})
        ap = {**ap, "status": status, "payload": json.dumps(payload)}
        if ap["kind"] == "message":
            if status == "approved":
                self.outbox.release(payload["outbox"], ev["at"], d.get("by", "owner"))
            else:
                self.store.x("UPDATE outbox SET status='cancelled', reason='owner rejected' WHERE idem_key=?", (payload["outbox"],))
            return {"result": {"message": payload["outbox"], "decision": status}}
        if ap["kind"] == "pilot_order":
            if status == "approved":
                return {"result": delivery.place_pilot(c, ap)}
            # The owner's note is written to us in the approvals channel, not to the prospect: graded run 01a2b0ec sent
            # Noah "Not approved. I only decide exceptions in this channel. ..." word for word.
            return {"result": self._owner_says_no(c, ap, "The owner has not approved a pilot for your team at this time. "
                                                         "I will write to you if that changes.")}
        if ap["kind"] == "discount":
            return {"result": self._discount_answer(c, ap, status, d)}
        return {"result": {"decision": status}}

    def _owner_says_no(self, c: Ctx, ap: dict, text: str) -> dict:
        pid = ap["subject"]
        payload = json.loads(ap["payload"])
        person = c.person(pid)
        c.set_status(pid, "in_conversation", ap["id"])
        return conversation._send(c, pid, payload["product"], payload.get("inbound", ap["id"]),
                                  conversation._wrap(c, person, text.strip()), subject="Re: your question",
                                  extra={"allowed_numbers": _note_numbers(text)}, suffix=":owner")

    def _discount_answer(self, c: Ctx, ap: dict, status: str, d: dict) -> dict:
        pid = ap["subject"]
        payload = json.loads(ap["payload"])
        product = self.registry.product(payload["product"])
        person = c.person(pid)
        cur = product["offer"]["currency"]
        if status == "approved" and payload.get("price") is not None:
            text = (f"The owner has approved a price of {cur} {payload['price']:,} for you. "
                    + (d.get("note") or "") + " Shall I propose a time for a short call to set it up?")
            extra = {"discount_approval": ap["id"]}
        else:
            pilot = product["offer"].get("pilot")
            price = f"{cur} {pilot['price']:,} for {pilot['units']} accepted changes" if pilot else f"{cur} {product['offer']['unit_price']:,} per {product['offer']['unit']}"
            text = f"The owner has looked at your request and the price stays at {price}."     # the owner's note stays internal
            extra = {}
            d = {**d, "note": None}
        c.set_status(pid, "in_conversation", ap["id"])
        extra["allowed_numbers"] = _note_numbers(d.get("note"))      # the owner's own words
        return conversation._send(c, pid, payload["product"], payload.get("inbound", ap["id"]),
                                  conversation._wrap(c, person, text.strip()), subject="Re: price",
                                  extra=extra, suffix=":owner")

    def _n_learn(self, s: State) -> State:
        ev, c = s["event"], self.ctx(s["event"])
        d = ev.get("data", {})
        if ev["kind"] == "discovery_answer":
            return {"result": discovery.record_answer(c, d)}
        # owner_rule: the owner changed or added a rule mid-run. It applies from this moment: every
        # queued or waiting message is checked again now (flush checks again at send).
        added = discovery.learn_from_text(c, d.get("text", ""), source=ev["id"], by="owner")
        if not added and d.get("text"):
            added = learned_rules.add(self.memory, [{"kind": "other", "text": d["text"]}], source=ev["id"], by="owner", at=ev["at"])
        blocked = self._recheck_outbox(c, None)
        c.trace("lead", "owner_rule", {"added": [r["id"] for r in added], "blocked": blocked})
        c.tell_owner("lead", "rule_applied", f"Your rule change is applied from {ev['at']}: "
                     + "; ".join(r["id"] + " " + r["text"][:100] for r in added) + (f" ({len(blocked)} queued messages stopped)" if blocked else ""))
        return {"result": {"rules": [r["id"] for r in added], "blocked": blocked}}

    def _recheck_outbox(self, c: Ctx, product_id: str | None) -> list[str]:
        from .policy import Action
        sql = "SELECT idem_key FROM outbox WHERE status IN ('queued','waiting')" + (" AND product_id=?" if product_id else "")
        stale = []
        for row in self.store.q(sql, (product_id,) if product_id else ()):
            r = self.outbox.get(row["idem_key"])
            a = Action(**r["meta"]["action"])
            a.at = c.at
            dec = self.policy.check(a)
            if dec.tier == "never":
                self.store.x("UPDATE outbox SET status='blocked', reason=? WHERE idem_key=?",
                             ("rule change: " + "; ".join(dec.reasons), row["idem_key"]))
                stale.append(row["idem_key"])
        return stale

    def _n_delivery(self, s: State) -> State:
        ev, c = s["event"], self.ctx(s["event"])
        d = ev.get("data", {})
        if ev["kind"] == "order_update":
            return {"result": delivery.on_order_update(c, d)}
        return {"result": delivery.on_call_update(c, d)}

    def _n_admin(self, s: State) -> State:
        ev, c = s["event"], self.ctx(s["event"])
        if ev["kind"] == "kill_switch":
            on = bool(ev.get("data", {}).get("on", True))
            self.store.set_flag("kill_switch", on, ev["at"], ev.get("data", {}).get("by", "owner"))
            c.trace("lead", "kill_switch", {"on": on})
            return {"result": {"kill_switch": on}}
        if ev["kind"] == "calls_retry":
            # Calls asked for while the calendar was down, booked at the first event after it is back.
            if self.store.killed():
                return {"result": {"skipped": "kill switch"}}
            return {"result": {"route": "admin", "calls": conversation.retry_calls(c)}}
        return {"result": lead.owner_report(c)}

    def _n_flush(self, s: State) -> State:
        ev = s["event"]
        c = self.ctx(ev)
        if self.store.killed():
            return {"flushed": []}

        def on_sent(row):
            pid = row["person_id"]
            if row["kind"] in ("first_touch", "follow_up") and self.memory.get("prospect", pid, "status") in ("new", "contacted", None):
                self.memory.remember("prospect", pid, "status", "contacted", source=row["idem_key"], at=ev["at"])
            self.memory.append("prospect", pid, "history", {"at": ev["at"], "dir": "out", "id": row["idem_key"],
                                                            "summary": f"{row['kind']}: {(row['subject'] or '')[:80]}"},
                               source=row["idem_key"], at=ev["at"])

        res = self.outbox.flush(ev["at"], self.mailer, contact_of=lambda pid: self.memory.get("prospect", pid, "email") or "",
                                on_sent=on_sent, trace=lambda a, st, dd: c.trace(a, st, dd))
        if ev["kind"] in ("heartbeat", "day_start"):
            lead.forecast(c, self.store.flag("started_at", ev["at"]))
        return {"flushed": res}

    # -- the one entry point -------------------------------------------------------------------
    def deliver(self, event: dict) -> dict:
        if "id" not in event or "kind" not in event or "at" not in event:
            raise ValueError("an event needs id, kind and at")
        if event["kind"] in LOW_PRIORITY:
            deadline = time.monotonic() + LOW_WAIT_S
            while True:
                with self._prio:
                    self._prio.wait_for(lambda: self._urgent == 0, timeout=max(0.0, deadline - time.monotonic()))
                self._run_lock.acquire()
                # A world event may have arrived while this one waited for the lock: let it go first.
                if self._urgent == 0 or time.monotonic() >= deadline:
                    break
                self._run_lock.release()
                time.sleep(0.05)
            try:
                return self._deliver(event)
            finally:
                self._run_lock.release()
        with self._prio:
            self._urgent += 1
        try:
            with self._run_lock:
                return self._deliver(event)
        finally:
            with self._prio:
                self._urgent -= 1
                self._prio.notify_all()

    def _deliver(self, event: dict) -> dict:
        config = {"configurable": {"thread_id": f"ev:{event['id']}"}}
        first = self.store.claim_event(event["id"], event.get("session_id"), event["kind"], event, event["at"])
        if not first:
            row = self.store.event(event["id"])
            if row and row["done_at"]:
                return {"event_id": event["id"], "duplicate": True, "result": json.loads(row["result"])}
            # Claimed before but never finished: resume from the checkpoint.
            snap = self.graph.get_state(config)
            out = self.graph.invoke(None, config) if snap and snap.next else self.graph.invoke({"event": event}, config)
        else:
            out = self.graph.invoke({"event": event}, config)
        result = {"route": out.get("route"), "result": out.get("result"), "flushed": out.get("flushed", [])}
        self.store.finish_event(event["id"], result, event["at"])
        return {"event_id": event["id"], "duplicate": False, "result": result}
