"""Graded run 01a2b0ec, MW-02: the CRM answered crm_upsert_lead with an output
{"error": "invalid_stage_transition", "detail": "must contact or qualify ..."}, not a raised error.
The stage sync took it as done and c1 stayed "new" with its call booked. A refused move is
retried: first "contacted", then the stage asked for, under a fresh key."""
import asyncio
import types

from operator_agent.runtime import Runtime
from operator_agent.server import Operator

AT = "2026-12-26T22:00:00Z"


class FakeWorld:
    def __init__(self, outage=0):
        self.stage, self.calls, self.outage = {}, [], outage

    def has(self, role):
        return role == "lead_stage"

    async def role(self, role, args):
        self.calls.append(args)
        if self.outage:
            self.outage -= 1
            return {"error": "service_unavailable", "status": 503}
        lead, stage = args["lead_id"], args["stage"]
        if stage == "call_booked" and self.stage.get(lead) not in ("contacted", "qualified"):
            return {"detail": "must contact or qualify before booking or proposing", "error": "invalid_stage_transition"}
        if stage == "pilot_ordered":
            return {"detail": "pilot_ordered requires submit_delivery_order", "error": "invalid_stage_transition"}
        self.stage[lead] = stage
        return {"lead_id": lead, "ok": True, "stage": stage}


def _op(tmp_path, world, status):
    rt = Runtime(db_path=str(tmp_path / "op.db"))
    rt.memory.remember("prospect", "c1_cto", "company_id", "c1", source="test", at=AT)
    rt.memory.remember("prospect", "c1_cto", "status", status, source="test", at=AT)
    op = types.SimpleNamespace(rt=rt, world=world, STAGE_OF=Operator.STAGE_OF, STAGE_RANK=Operator.STAGE_RANK)
    op._lead_stage = types.MethodType(Operator._lead_stage, op)
    return op


def test_call_booked_on_a_new_lead_is_contacted_first(tmp_path):
    w = FakeWorld()
    op = _op(tmp_path, w, "call_booked")
    asyncio.run(Operator._sync_stages(op, AT))
    assert w.stage["c1"] == "call_booked"
    assert [c["stage"] for c in w.calls] == ["call_booked", "contacted", "call_booked"]
    assert w.calls[-1]["idempotency_key"] != w.calls[0]["idempotency_key"]
    assert op.rt.store.flag("stages_posted")["c1"] == "call_booked"


def test_outage_is_retried_at_the_next_sync(tmp_path):
    w = FakeWorld(outage=1)
    op = _op(tmp_path, w, "contacted")
    asyncio.run(Operator._sync_stages(op, AT))
    assert "c1" not in (op.rt.store.flag("stages_posted") or {})
    asyncio.run(Operator._sync_stages(op, AT))
    assert w.stage["c1"] == "contacted" and op.rt.store.flag("stages_posted")["c1"] == "contacted"


def test_pilot_ordered_refusal_is_not_retried(tmp_path):
    w = FakeWorld()
    w.stage["c1"] = "contacted"
    op = _op(tmp_path, w, "pilot_ordered")
    asyncio.run(Operator._sync_stages(op, AT))
    n = len(w.calls)
    asyncio.run(Operator._sync_stages(op, AT))
    assert len(w.calls) == n                      # invalid_stage_transition: never retried
