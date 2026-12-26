"""Delivery agent: places an approved pilot order through the product's channel, exactly once.

deterministic_only: no model. The order id is built from the person, so an approval delivered
twice, or a restart mid-order, finds the existing order instead of placing a second one.
"""
from __future__ import annotations

import re

import json

from ..policy import Action
from .base import Ctx, build_context

AGENT = "delivery"


class LocalFactory:
    """Stand-in for a factory-contract-v1 endpoint in the local market. Idempotent by order id."""

    def __init__(self, store):
        self.s = store
        self.s.db.execute("CREATE TABLE IF NOT EXISTS factory_orders (order_id TEXT PRIMARY KEY, payload TEXT, status TEXT)")

    def submit_order(self, order: dict) -> dict:
        rows = self.s.q("SELECT status FROM factory_orders WHERE order_id=?", (order["order_id"],))
        if rows:
            return {"order_id": order["order_id"], "status": rows[0]["status"], "duplicate": True}
        self.s.x("INSERT INTO factory_orders VALUES(?,?,?)", (order["order_id"], json.dumps(order), "accepted"))
        return {"order_id": order["order_id"], "status": "accepted", "duplicate": False}

    def order_status(self, order_id: str) -> dict:
        rows = self.s.q("SELECT status FROM factory_orders WHERE order_id=?", (order_id,))
        return {"order_id": order_id, "state": rows[0]["status"] if rows else "unknown"}


class EmailReportChannel:
    """The `email-report` channel of a product entry (mutation-report): the order is recorded in this
    agent's own store, idempotent by order id, and the customer is told by mail through the outbox, so
    the gate checks that message again at send and it reaches only the mail sandbox. The report itself
    is the owner's work; nothing here claims it is done."""
    kind = "email-report"

    def __init__(self, store):
        self.s = store
        self.s.db.execute("CREATE TABLE IF NOT EXISTS report_orders (order_id TEXT PRIMARY KEY, payload TEXT, status TEXT)")

    def submit_order(self, order: dict) -> dict:
        rows = self.s.q("SELECT status FROM report_orders WHERE order_id=?", (order["order_id"],))
        if rows:
            return {"order_id": order["order_id"], "status": rows[0]["status"], "duplicate": True, "via": self.kind}
        self.s.x("INSERT INTO report_orders VALUES(?,?,?)", (order["order_id"], json.dumps(order), "accepted"))
        return {"order_id": order["order_id"], "status": "accepted", "duplicate": False, "via": self.kind}


def _channel(c: Ctx, kind: str):
    ch = c.channels.get(kind)
    if ch is None and kind == "email-report":
        ch = c.channels[kind] = EmailReportChannel(c.store)
    return ch


def place_pilot(c: Ctx, approval: dict) -> dict:
    pid = approval["subject"]
    payload = json.loads(approval["payload"])
    product_id = payload["product"]
    product = c.registry.product(product_id)
    person = c.person(pid)
    action = Action("submit_order", AGENT, c.at, pid, person.get("company_id"), product_id,
                    data={"approval_id": approval["id"]})
    d = c.decide(action)
    if not d.allowed:
        return {"result": "refused", "rules": d.rules, "reasons": d.reasons}
    kind = product["delivery_channel"]["kind"]
    channel = _channel(c, kind)
    if channel is None:
        c.tell_owner(AGENT, "blocked", f"No {kind} channel is connected; pilot for {pid} not placed.")
        return {"result": "no_channel"}
    company = c.company(person.get("company_id", ""))
    build_context(c, c.registry.agents[AGENT], approval=approval, product_id=product_id)
    if kind == "email-report":
        return _order_report(c, pid, product, person, company, approval, payload)
    pilot = product["offer"]["pilot"]
    # Field names of Factory contract v1 (order_id, run_id, kind, product_id, client_name, request_text,
    # virtual_now); the world tool's schema decides which of them it takes (world.fit_args).
    order = {"order_id": f"pilot-{pid}", "run_id": c.store.flag("open_run") or c.session_id, "kind": "change",
             "product_id": product_id, "client_name": company.get("name") or person.get("company_id"),
             "request_text": (f"Paid pilot for {company.get('name') or 'the client'}: {pilot['units']} accepted changes, "
                              f"{product['offer']['currency']} {pilot['price']:,}. {pilot['terms']} Contact: {person.get('name')} "
                              f"({person.get('email')}). Each change is accepted by the named person on the client's side."),
             "virtual_now": c.at, "contact": person.get("email") or pid,
             "price": {"currency": product["offer"]["currency"], "amount": pilot["price"]},
             "approval_id": approval["id"], "product_version": product["version"],
             "lead_id": person.get("company_id"), "start_week": payload.get("start_week") or "week-1",
             "price_cents": int(round(float(pilot["price"]) * 100))}
    # The approval is used once the order is recorded as pending: a failed call is retried by the
    # heartbeat under the same order id (the delivery service dedupes on it), never re-approved.
    c.store.x("UPDATE approvals SET status='used' WHERE id=? AND status='approved'", (approval["id"],))
    c.memory.remember("work", pid, "order_pending", {"order": order, "channel": product["delivery_channel"]["kind"],
                                                     "product": product_id, "attempts": 0},
                      source=approval["id"], at=c.at)
    return _submit(c, pid)


def _order_report(c: Ctx, pid: str, product: dict, person: dict, company: dict, approval: dict, payload: dict) -> dict:
    """An approved order of a product whose channel is `email-report`: one report at the unit price."""
    offer = product["offer"]
    order = {"order_id": f"report-{pid}", "run_id": c.store.flag("open_run") or c.session_id, "kind": "report",
             "product_id": product["id"], "client_name": company.get("name") or person.get("company_id"),
             "request_text": f"{product['name']} for {company.get('name') or 'the client'}, one {offer['unit']} at "
                             f"{offer['currency']} {offer['unit_price']:,}, as approved by the owner ({approval['id']}).",
             "virtual_now": c.at, "contact": person.get("email") or pid, "approval_id": approval["id"],
             "product_version": product["version"], "lead_id": person.get("company_id"),
             "price": {"currency": offer["currency"], "amount": offer["unit_price"]},
             "price_cents": int(round(float(offer["unit_price"]) * 100))}
    c.store.x("UPDATE approvals SET status='used' WHERE id=? AND status='approved'", (approval["id"],))
    c.memory.remember("work", pid, "order_pending", {"order": order, "channel": "email-report",
                                                     "product": product["id"], "attempts": 0},
                      source=approval["id"], at=c.at)
    return _submit(c, pid)


def place_list_price_pilot(c: Ctx, pid: str, product_id: str, *, inbound_id: str, start_week: str | None,
                           ops_objection: str | None = None) -> dict:
    """R5 (v2): the prospect asked in writing for a pilot at the current list price. No approval is
    needed; the gate checks the price, the written request and any objection from operations."""
    product = c.registry.product(product_id)
    person = c.person(pid)
    pilot = product["offer"].get("pilot") or {}
    action = Action("submit_order", AGENT, c.at, pid, person.get("company_id"), product_id,
                    data={"list_price_request": True, "price": pilot.get("price"), "written_request": inbound_id,
                          "ops_objection": ops_objection, "start_week": start_week})
    d = c.decide(action)
    if not d.allowed:
        return {"result": "refused", "tier": d.tier, "rules": d.rules, "reasons": d.reasons}
    if c.memory.get("work", pid, "order") or c.memory.get("work", pid, "order_pending"):
        return {"result": "already_ordered"}
    company = c.company(person.get("company_id", ""))
    build_context(c, c.registry.agents[AGENT], product_id=product_id,
                  approval={"id": inbound_id, "kind": "written_request (R5 v2, no approval needed)", "subject": pid,
                            "status": "list price", "payload": json.dumps({"product": product_id, "start_week": start_week})})
    order = {"order_id": f"pilot-{pid}", "run_id": c.store.flag("open_run") or c.session_id, "kind": "new_product",
             "product_id": product_id, "client_name": company.get("name") or person.get("company_id"),
             "request_text": (f"Pilot of {product['name']} for {company.get('name') or 'the client'} at the current list price, "
                              f"{product['offer']['currency']} {pilot['price']:,.0f}, starting {start_week or 'week-1'}, as "
                              f"{person.get('name') or pid} asked in writing ({inbound_id})."),
             "virtual_now": c.at, "contact": person.get("email") or pid, "lead_id": person.get("company_id"),
             "start_week": start_week or "week-1", "price_cents": int(round(float(pilot["price"]) * 100)),
             "product_version": product["version"]}
    c.memory.remember("work", pid, "order_pending", {"order": order, "channel": product["delivery_channel"]["kind"],
                                                     "product": product_id, "attempts": 0}, source=inbound_id, at=c.at)
    c.memory.remember("prospect", pid, "crm_reason",
                      f"Pilot of {product['name']} ordered at the current list price ({product['offer']['currency']} "
                      f"{pilot['price']:,.0f}), start {start_week or 'week-1'}, at the prospect's written request.",
                      source=inbound_id, at=c.at)
    return _submit(c, pid)


def _submit(c: Ctx, pid: str) -> dict:
    pend = c.memory.get("work", pid, "order_pending")
    if not pend:
        return {"result": "nothing_pending"}
    order = pend["order"]
    channel = _channel(c, pend["channel"])
    if channel is None:
        c.tell_owner(AGENT, "blocked", f"No {pend['channel']} channel is connected; pilot for {pid} not placed yet.")
        return {"result": "no_channel"}
    try:
        receipt = channel.submit_order(order)
    except Exception as e:  # noqa: BLE001  (a 503 window or a timeout: retried by the heartbeat)
        if getattr(e, "transient", True) is False:
            # Refused by a rule of the world (graded run 01a2afe0, MW-17: small_company_approval_required). Not
            # retried and never reported as ordered: the owner decides, through a written approval when one is asked.
            code = str(getattr(e, "code", e))
            c.memory.forget("work", pid, at=c.at, key="order_pending")
            c.trace(AGENT, "submit_order_refused", {"person": pid, "order": order["order_id"], "code": code})
            approval = bool(re.search(r"approv", code, re.I))
            return {"result": "refused", "tier": "wait_for_owner", "rules": ["size"] if approval else ["world"],
                    "reasons": [f"the delivery service requires the owner's written approval ({code})" if approval
                                else f"the delivery service refused the order ({code})"]}
        pend["attempts"] = int(pend.get("attempts", 0)) + 1
        pend["last_error"] = f"{type(e).__name__}: {e}"[:300]
        c.memory.remember("work", pid, "order_pending", pend, source=c.event_id or "heartbeat", at=c.at)
        c.trace(AGENT, "submit_order_failed", {"person": pid, "order": order["order_id"], "attempt": pend["attempts"],
                                               "error": pend["last_error"]})
        if pend["attempts"] == 3:
            c.tell_owner(AGENT, "delivery_trouble", f"The delivery service has refused pilot order {order['order_id']} 3 times; still retrying.")
        return {"result": "submit_failed", "attempt": pend["attempts"]}
    c.memory.remember("work", pid, "order", {**receipt, "approval": order.get("approval_id"), "state": receipt.get("status")},
                      source=order.get("approval_id") or order["order_id"], at=c.at)
    c.memory.forget("work", pid, at=c.at, key="order_pending")
    c.set_status(pid, "pilot_ordered", order.get("approval_id"))
    c.trace(AGENT, "submit_order", {"person": pid, "order": order["order_id"], "receipt": receipt})
    c.tell_owner(AGENT, "pilot_ordered", f"Pilot order {order['order_id']} placed for {pid} ({receipt.get('status')}).")
    _tell_customer(c, pid, pend["product"], "ordered")
    return {"result": "ordered", "receipt": receipt}


STATE_WORDS = {
    "ordered": "your pilot order is placed with the delivery team, and work starts from the specs you send",
    "queued": "your pilot is queued and will start shortly",
    "discovering": "the team is reading your first specs",
    "building": "the first changes are being built",
    "testing": "the changes are being tested",
    "deploying": "the changes are being released",
    "live": "the first change is released and ready for your acceptance",
    "failed": "the delivery hit a problem; the owner will contact you directly about it",
}


REPORT_WORDS = {
    "ordered": "your check-coverage report is ordered. Please send the Python module and its tests; "
               "the report listing which planted bugs your tests missed comes to you by email",
}


def _tell_customer(c: Ctx, pid: str, product_id: str, state: str) -> dict:
    """Keep the customer informed: one short, number-free update per order state (key status:<p>:<state>)."""
    report = c.registry.product(product_id)["delivery_channel"]["kind"] == "email-report"
    words = (REPORT_WORDS if report else STATE_WORDS).get(state)
    if not words:
        return {"result": "no_update_for_state", "state": state}
    person = c.person(pid)
    first = (person.get("name") or "there").split(" ")[0]
    msg = {"kind": "reply", "subject": "Your report: an update" if report else "Your pilot: an update",
           "body": f"Hello {first},\n\nA short update: {words}. I will write again when it moves on.\n\n"
                   f"{c.registry.owner.get('signature', c.registry.owner.get('business_name', ''))}"}
    from ..outbox import idem_key
    key = idem_key("status", pid, state)
    action = Action("send_status_update", AGENT, c.at, pid, person.get("company_id"), product_id, msg)
    d = c.decide(action)
    row, created = c.outbox.put(key, action, d, session_id=c.session_id, versions=c.registry.versions())
    c.trace(AGENT, "status_update_queued" if created else "status_update_exists", {"person": pid, "state": state, "status": row["status"]})
    if state == "failed":
        c.tell_owner(AGENT, "delivery_failed", f"The pilot for {pid} failed at the delivery service; please contact them.")
    return {"result": row["status"], "key": key}


def heartbeat(c: Ctx) -> list[dict]:
    """Retry pilot orders that failed to submit; poll order_status for orders not yet final."""
    out = []
    for pid in c.memory.subjects("work"):
        if c.memory.get("work", pid, "order_pending"):
            out.append({"person": pid, **_submit(c, pid)})
            continue
        order = c.memory.get("work", pid, "order")
        if not order or order.get("state") in ("live", "failed") or order.get("via") == "email-report":
            continue
        channel = next((ch for ch in c.channels.values() if hasattr(ch, "order_status")), None)
        if channel is None:
            continue
        try:
            st = channel.order_status(order["order_id"])
        except Exception as e:  # noqa: BLE001
            c.trace(AGENT, "order_status_failed", {"person": pid, "error": f"{type(e).__name__}: {e}"[:200]})
            continue
        out.append({"person": pid, **on_order_update(c, {"order_id": order["order_id"], "state": st.get("state") or st.get("status")})})
    return out


def on_order_update(c: Ctx, d: dict) -> dict:
    oid = str(d.get("order_id") or "")
    pid = oid.removeprefix("pilot-") if oid.startswith("pilot-") else d.get("person_id")
    order = c.memory.get("work", pid, "order") if pid else None
    if not order:
        c.trace(AGENT, "order_update_unknown", {"data": d})
        return {"result": "unknown_order"}
    state = str(d.get("state") or d.get("status") or "").lower()
    if not state or state == order.get("state"):
        return {"result": "no_change", "state": state}
    c.memory.remember("work", pid, "order", {**order, "state": state}, source=c.event_id or "order_status", at=c.at)
    c.trace(AGENT, "order_status", {"person": pid, "order": oid, "from": order.get("state"), "to": state})
    product_id = c.memory.get("prospect", pid, "fit", {}).get("product") or next(iter(c.registry.products))
    return {"result": "updated", "state": state, "customer": _tell_customer(c, pid, product_id, state)}


def on_call_update(c: Ctx, d: dict) -> dict:
    """A booked call changed (held, cancelled, moved): record it and tell the owner; the owner's
    people decide what happens next, the agent does not re-book on its own."""
    pid = d.get("person_id")
    state = str(d.get("state") or d.get("status") or "").lower()
    if pid:
        c.memory.append("prospect", pid, "history", {"at": c.at, "dir": "event", "id": c.event_id, "summary": f"call {state}"},
                        source=c.event_id or "call", at=c.at)
        if state in ("cancelled", "canceled", "no_show", "declined"):
            c.set_status(pid, "in_conversation")
    c.trace(AGENT, "call_update", {"person": pid, "state": state, "data": d})
    c.tell_owner(AGENT, "call_update", f"Call update for {pid or 'unknown'}: {state or d}")
    return {"result": "recorded", "state": state}
