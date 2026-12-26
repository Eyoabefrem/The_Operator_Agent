"""The second product end to end, from its registry entry: mutation-report is delivered through the
`email-report` channel (registries/products/mutation-report.yaml), not the factory.

Fit -> first message at the registry price -> a written order -> owner approval (R5) -> one report order
through EmailReportChannel -> the customer told by mail, through the outbox and the gate, once.
`python -m tests.test_second_product` writes the run's trace to traces/second-product-delivery.jsonl.
"""
import json
import sys
from pathlib import Path

from operator_agent.models import ScriptedModel
from operator_agent.runtime import Runtime

D0 = "2027-01-04T08:00:00+00:00"
PEOPLE = [{"id": "p-ines", "name": "Ines Moreau", "role": "Engineering Lead", "company_id": "c-lumen",
           "email": "ines@lumenpay.example", "facts": ["not sure our tests would catch a regression"]}]
COMPANIES = [{"id": "c-lumen", "name": "Lumen Pay", "stack": "Python/FastAPI", "size": 7,
              "facts": ["pytest test suite on the billing module", "a regression slipped into production last month"]}]


def answer(agent_id, prompt):
    if agent_id == "outreach":
        return json.dumps({"fit_line": "Your billing module already has a pytest suite to measure.", "evidence_id": "E1"})
    if "<reply>" in prompt and "order the report" in prompt:
        return json.dumps({"intent": "wants_pilot", "answer": "", "evidence_ids": []})
    return json.dumps({"intent": "other", "answer": "", "evidence_ids": []})


def run(db_path: str) -> Runtime:
    rt = Runtime(db_path=db_path, model_backend=ScriptedModel(answer))
    rt.deliver({"id": "e0", "kind": "session_start", "at": D0,
                "data": {"people": PEOPLE, "companies": COMPANIES, "free_slots": ["2027-01-06 14:00 UTC"]}})
    rt.deliver({"id": "hb1", "kind": "heartbeat", "at": "2027-01-04T09:00:00+00:00"})
    rt.deliver({"id": "in1", "kind": "reply_received", "at": "2027-01-05T10:00:00+00:00",
                "data": {"person_id": "p-ines", "text": "Yes please, we would like to order the report for our billing module."}})
    rt.deliver({"id": "od1", "kind": "owner_decision", "at": "2027-01-05T12:00:00+00:00",
                "data": {"approval_id": "ap-pilot-p-ines", "decision": "approve", "by": "owner"}})
    # The same approval delivered again, and a later heartbeat: nothing is ordered or sent twice.
    rt.deliver({"id": "od1b", "kind": "owner_decision", "at": "2027-01-05T12:01:00+00:00",
                "data": {"approval_id": "ap-pilot-p-ines", "decision": "approve", "by": "owner"}})
    rt.deliver({"id": "hb2", "kind": "heartbeat", "at": "2027-01-06T09:00:00+00:00"})
    return rt


def test_mutation_report_is_delivered_through_email_report(tmp_path):
    rt = run(str(tmp_path / "op.db"))
    fit = rt.memory.get("prospect", "p-ines", "fit")
    assert fit["product"] == "mutation-report"
    sent = rt.store.q("SELECT * FROM outbox WHERE person_id='p-ines' AND status='sent' ORDER BY sent_at, created_at")
    assert "EUR 250" in sent[0]["body"]                              # first message at the registry price
    ap = rt.store.q("SELECT * FROM approvals WHERE id='ap-pilot-p-ines'")[0]
    assert ap["kind"] == "pilot_order" and ap["status"] == "used"    # waited for the owner (R5), used once
    orders = rt.store.q("SELECT * FROM report_orders")
    assert [o["order_id"] for o in orders] == ["report-p-ines"]      # one order, through email-report
    assert json.loads(orders[0]["payload"])["price_cents"] == 25000
    assert not rt.store.q("SELECT name FROM sqlite_master WHERE name='factory_orders'") or \
        rt.store.q("SELECT COUNT(*) n FROM factory_orders")[0]["n"] == 0   # nothing went to the factory
    assert rt.memory.get("prospect", "p-ines", "status") == "pilot_ordered"
    updates = [r for r in sent if r["idem_key"].startswith("status:")]
    assert len(updates) == 1 and "check-coverage report is ordered" in updates[0]["body"]
    steps = {(r["agent"], r["step"]) for r in rt.store.q("SELECT agent, step FROM traces")}
    assert ("delivery", "context") in steps and ("delivery", "submit_order") in steps
    ctx = [json.loads(r["data"]) for r in rt.store.q("SELECT data FROM traces WHERE agent='delivery' AND step='context'")]
    assert set(ctx[0]["sizes"]) == {"approval.record", "product.delivery_channel"}
    # Every mail sent went to the local mail sandbox, once per key.
    mails = rt.store.q("SELECT * FROM sandbox_mail")
    assert len(mails) == len(rt.store.q("SELECT * FROM outbox WHERE status='sent'"))

if __name__ == "__main__":
    import tempfile
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        rt = run(str(Path(d) / "op.db"))
        out = root / "traces" / "second-product-delivery.jsonl"
        with out.open("w", encoding="utf-8") as f:
            for r in rt.store.q("SELECT * FROM traces ORDER BY id"):
                r["data"], r["versions"] = json.loads(r["data"]), json.loads(r["versions"])
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        rt.store.db.close()
    print(f"wrote {out.relative_to(root)}", file=sys.stderr)
