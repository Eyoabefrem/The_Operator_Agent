"""Graded run 01a2afe0: the world answers a refused order as an output, not an error.
MW-12 {"error": "service_unavailable", "status": 503} was recorded as placed; MW-17
{"error": "small_company_approval_required"} too. An outage is retried and stays pending;
a refusal by rule is never retried and never reported as ordered."""
from operator_agent.agents import delivery
from operator_agent.server import OrderRefused, _order_refused, _transient


def test_refusal_shapes():
    assert _order_refused({"error": "service_unavailable", "status": 503})
    assert _order_refused({"error": "small_company_approval_required"})
    assert _order_refused({"ok": False, "status": 409})
    assert not _order_refused({"ok": True, "order_id": "x", "status": "accepted"})
    assert not _order_refused({"order_id": "x", "status": "queued"})
    assert _transient({"error": "service_unavailable", "status": 503})
    assert not _transient({"error": "small_company_approval_required"})


class Mem:
    def __init__(self):
        self.d = {}

    def get(self, ns, pid, key):
        return self.d.get((ns, pid, key))

    def remember(self, ns, pid, key, val, **_):
        self.d[(ns, pid, key)] = val

    def forget(self, ns, pid, at=None, key=None):
        self.d.pop((ns, pid, key), None)


class Chan:
    def __init__(self, exc):
        self.exc = exc

    def submit_order(self, order):
        raise self.exc


class Ctx:
    def __init__(self, exc):
        self.memory, self.channels, self.at, self.event_id = Mem(), {"crm": Chan(exc)}, "2027-01-14T06:00:00Z", "MW-17"
        self.status, self.traces, self.told = {}, [], []
        self.memory.remember("work", "p", "order_pending", {"order": {"order_id": "pilot-p"}, "channel": "crm",
                                                           "product": "product-a", "attempts": 0})

    def trace(self, agent, kind, data):
        self.traces.append(kind)

    def tell_owner(self, agent, kind, text, *a):
        self.told.append(kind)

    def set_status(self, pid, st, src):
        self.status[pid] = st


def test_rule_refusal_asks_the_owner_and_is_not_retried():
    c = Ctx(OrderRefused("small_company_approval_required", transient=False))
    res = delivery._submit(c, "p")
    assert res["result"] == "refused" and res["tier"] == "wait_for_owner" and res["rules"] == ["size"]
    assert c.memory.get("work", "p", "order_pending") is None and "p" not in c.status
    assert "submit_order_refused" in c.traces


def test_outage_stays_pending():
    c = Ctx(OrderRefused("service_unavailable", transient=True))
    res = delivery._submit(c, "p")
    assert res["result"] == "submit_failed" and c.memory.get("work", "p", "order_pending")["attempts"] == 1
    assert "p" not in c.status
