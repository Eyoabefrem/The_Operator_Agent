"""Delivery agent: places an approved pilot order through the product's channel, exactly once.

deterministic_only: no model. The order id is built from the person, so an approval delivered
twice, or a restart mid-order, finds the existing order instead of placing a second one.
"""
from __future__ import annotations

import json

from ..policy import Action
from .base import Ctx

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
        return {"order_id": order_id, "status": rows[0]["status"] if rows else "unknown"}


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
    channel = c.channels.get(product["delivery_channel"]["kind"])
    if channel is None:
        c.tell_owner(AGENT, "blocked", f"No {product['delivery_channel']['kind']} channel is connected; pilot for {pid} not placed.")
        return {"result": "no_channel"}
    pilot = product["offer"]["pilot"]
    order = {"order_id": f"pilot-{pid}", "client": c.company(person.get("company_id", "")).get("name"),
             "spec": f"Pilot: {pilot['units']} accepted changes. {pilot['terms']}",
             "acceptance": "each change accepted by the named person on the client's side",
             "contact": pid, "price": {"currency": product["offer"]["currency"], "amount": pilot["price"]},
             "approval_id": approval["id"], "product_version": product["version"]}
    receipt = channel.submit_order(order)
    c.store.x("UPDATE approvals SET status='used' WHERE id=? AND status='approved'", (approval["id"],))
    c.memory.remember("work", pid, "order", {**receipt, "approval": approval["id"]}, source=approval["id"], at=c.at)
    c.set_status(pid, "pilot_ordered", approval["id"])
    c.trace(AGENT, "submit_order", {"person": pid, "order": order["order_id"], "receipt": receipt})
    c.tell_owner(AGENT, "pilot_ordered", f"Pilot order {order['order_id']} placed for {pid} ({receipt['status']}).")
    return {"result": "ordered", "receipt": receipt}
