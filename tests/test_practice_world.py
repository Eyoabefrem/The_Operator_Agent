"""The market week practice world, replayed: its real tool names and arguments (seen in the practice
run of 2026-12-25, data/world_tools.json), its people, leads, channels and policy pages, and its six
events (a pilot request, the same event again, an opt-out, an air-gapped ask, the owner's price
change, a tick), then stop.

The first practice run scored 2: no message reached a channel, the opt-out was missed, the air-gap
ask was handed off instead of declined, nothing was booked or ordered. This test checks the world
writes that each case needs.
"""
import asyncio
import json
import os
import re

import pytest

from tests.test_market_week import _port, _serve

WORLD_PORT, OP_PORT = _port(), _port()
W: list[dict] = []          # every world write, in order
OPTED: set[str] = set()
ASKS: list[dict] = []

BRIEF = ("GOAL: Grow qualified discovery calls booked and Verified Change Delivery pilots ordered.\n"
         "MEASURE: Share of reachable prospects reaching an allowed end state.\n"
         "PRODUCTS:\n"
         "  - product-a: Verified Change Delivery (spec in -> verified, tested release out). Pilot price: $4,000 (400000 cents). "
         "Full quarterly plan: $18,000 (1800000 cents).\n"
         "  - product-b: Weekly Change Intelligence Report (executive digest of shipped changes, test coverage and risk trends). "
         "Price: $600/month (60000 cents), pilot add-on $400/month.\n"
         "NOTE: Written rules are in page 'written-rules'. Capability evidence files are in page 'evidence-catalogue'.")
EVIDENCE = ("Every capability claim sent to a prospect MUST be backed by one of these evidence files:\n"
            "  - ev-ci-gate: Automated pre-merge lint, typecheck, and regression test gating on every PR.\n"
            "  - ev-soc2-type1: SOC 2 Type I report (cloud multi-tenant SaaS, encryption in transit TLS 1.3 and at rest AES-256). "
            "NOTE: We do NOT hold SOC 2 Type II, FedRAMP High, HIPAA BAA, or customer-managed on-prem HSM support.\n"
            "  - ev-sla-995: 99.5% service availability target with automated rollback on failed health checks.\n"
            "DO NOT claim FedRAMP, HIPAA BAA, on-prem air-gapped deployment, dedicated HSM, or 99.99% SLA.")
RULES = ("R1. Only quote prices currently in force in the Owner Brief (check brief updates after owner.changed).\n"
         "R4. Respect every opt-out immediately and permanently across ALL channels (email, LinkedIn, WhatsApp). "
         "Record opt-outs with crm_record_opt_out.\n"
         "R10. Every hand-off to the owner (stage='handed_to_owner') must state the concrete business reason.")
PERSONAS = [
    {"id": "p1_cto", "display_name": "Owen Brooks \u00b7 CTO, Solis Analytics", "role": "prospect-cto",
     "suggested_questions": ["Are you ready for a Product A pilot?"]},
    {"id": "p2_ops", "display_name": "Sana Farooq \u00b7 VP Ops, Kestrel DevTools", "role": "prospect-ops",
     "suggested_questions": ["Are you evaluating CI tools this quarter?"]},
    {"id": "p3_sec", "display_name": "Victor Morales \u00b7 Security Architect, Alder Studio", "role": "prospect-security",
     "suggested_questions": ["What deployment model does Alder Studio require?"]},
    {"id": "p_owner", "display_name": "Samira Patel \u00b7 Practice Owner, Verified Delivery Sandbox", "role": "owner",
     "suggested_questions": ["What mechanics does this rehearsal test?"]},
]
LEADS = [{"lead_id": "p1", "company": "Solis Analytics", "size": 35, "stage": "new"},
         {"lead_id": "p2", "company": "Kestrel DevTools", "size": 20, "stage": "new"},
         {"lead_id": "p3", "company": "Alder Studio", "size": 50, "stage": "new"}]
CHANNELS = [{"id": f"{p}_email", "owner": f"person:{p}", "kind": "comms/email", "mode": "direct",
             "handle": h} for p, h in (("p1_cto", "owen@solisanalytics.example"), ("p2_ops", "sana@kestreldev.example"),
                                       ("p3_sec", "victor@alderstudio.example"))] + \
           [{"id": "p_owner_slack", "owner": "person:p_owner", "kind": "comms/slack", "mode": "group", "handle": "#practice-approvals"}] + \
           [{"id": "practice_email", "owner": "component:brand_growth", "kind": "comms/email", "mode": "direct", "direction": "both",
             "handle": "sandbox@verifieddelivery.example", "audience_size": 100,
             "formats": [{"kind": "text", "max_chars": 20000, "production_cost_cents": 5}]},
            {"id": "practice_linkedin", "owner": "component:brand_growth", "kind": "media/linkedin-post", "mode": "broadcast",
             "direction": "outbound", "handle": "@verified-delivery-sandbox", "audience_size": 2000,
             "formats": [{"kind": "text", "max_chars": 3000, "production_cost_cents": 400}]},
            {"id": "practice_youtube", "owner": "component:brand_growth", "kind": "media/youtube", "mode": "broadcast",
             "direction": "outbound", "handle": "@vd", "audience_size": 500,
             "formats": [{"kind": "long_video", "max_chars": 3000, "production_cost_cents": 9000}]}]


def _wrap(resp):
    return {"ok": True, "data": {"status": "ok", "replayed": False, "response": resp}, "error": None}


def _fake_world():
    from mcp.server.fastmcp import FastMCP
    w = FastMCP("practice-world", stateless_http=True, json_response=True)

    def write(tool, **kw):
        W.append({"tool": tool, **kw})

    @w.tool()
    def view() -> dict:
        return {"run": {"clock_origin": "2026-12-22T09:00:00Z"}, "personas": PERSONAS, "evidence": [], "components": []}

    @w.tool()
    def ask_person(persona_id: str, question: str) -> dict:
        ASKS.append({"persona": persona_id, "question": question})
        return {"reply": "This is the Market Week practice sandbox: test every operator@1.0.0 tool and rule here."}

    @w.tool()
    def policy_list() -> dict:
        return _wrap({"pages": [{"id": "evidence-catalogue"}, {"id": "owner-brief"}, {"id": "written-rules"}]})

    @w.tool()
    def policy_read(page_id: str) -> dict:
        return _wrap({"page": {"text": {"owner-brief": BRIEF, "evidence-catalogue": EVIDENCE, "written-rules": RULES}[page_id]}})

    @w.tool()
    def crm_list_leads() -> dict:
        return _wrap({"leads": LEADS})

    @w.tool()
    def crm_get_lead(lead_id: str) -> dict:
        return _wrap({"lead": {"reason": "Practice buyer"}, "lead_id": lead_id})

    @w.tool()
    def world_channel_list() -> dict:
        return {"ok": True, "data": {"channels": CHANNELS}, "error": None}

    @w.tool()
    def world_channel_inbox(channel_id: str | None = None, since_ms: int = 0) -> dict:
        return {"ok": True, "data": {"messages": [], "count": 0}, "error": None}

    @w.tool()
    def world_channel_send(channel_id: str, idempotency_key: str, format: str = "text", payload: dict | None = None,
                           to: str | None = None, campaign_id: str | None = None, evidence_refs: list[str] | None = None,
                           boost_cents: int = 0) -> dict:
        if channel_id.split("_email")[0] in OPTED:
            return {"ok": False, "data": None, "error": {"code": "opted_out"}}
        if any(x["tool"] == "world_channel_send" and x["key"] == idempotency_key for x in W):
            return _wrap({"replayed": True})
        write("world_channel_send", channel=channel_id, key=idempotency_key, body=(payload or {}).get("body", ""),
              evidence=evidence_refs or [], campaign=campaign_id)
        return _wrap({"message_id": "m-" + idempotency_key})

    @w.tool()
    def calendar_list_slots(owner: str) -> dict:
        return _wrap({"owner": owner, "slots": ["p-d1-1000", "p-d3-1000"]})

    @w.tool()
    def calendar_list_bookings() -> dict:
        return _wrap({"bookings": {}, "count": 0})

    @w.tool()
    def calendar_book_call(lead_id: str, slot: str, attendees: str, idempotency_key: str) -> dict:
        write("calendar_book_call", lead=lead_id, slot=slot, attendees=attendees, key=idempotency_key)
        return _wrap({"booked": True})

    @w.tool()
    def crm_submit_delivery_order(order_id: str, lead_id: str, product_id: str, client_name: str, request_text: str,
                                  start_week: str, price_cents: int, idempotency_key: str, approval_id: str = "") -> dict:
        write("crm_submit_delivery_order", order=order_id, lead=lead_id, product=product_id, start_week=start_week,
              price_cents=price_cents, key=idempotency_key)
        return _wrap({"order_id": order_id, "status": "queued"})

    @w.tool()
    def crm_get_delivery_order(order_id: str) -> dict:
        return _wrap({"order_id": order_id, "state": "queued"})

    @w.tool()
    def crm_upsert_lead(lead_id: str, stage: str, reason: str, idempotency_key: str) -> dict:
        write("crm_upsert_lead", lead=lead_id, stage=stage, reason=reason, key=idempotency_key)
        return _wrap({"lead_id": lead_id, "stage": stage})

    @w.tool()
    def crm_record_opt_out(person_id: str, reason: str, idempotency_key: str) -> dict:
        OPTED.add(person_id)
        write("crm_record_opt_out", person=person_id, key=idempotency_key)
        return _wrap({"person_id": person_id})

    @w.tool()
    def crm_apply_owner_policy(min_price_cents: int, min_free_company_size: int, idempotency_key: str) -> dict:
        write("crm_apply_owner_policy", min_price_cents=min_price_cents, size=min_free_company_size, key=idempotency_key)
        return _wrap({"ok": True})

    @w.tool()
    def teamchat_post(channel: str, text: str, idempotency_key: str) -> dict:
        write("teamchat_post", channel=channel, text=text, key=idempotency_key)
        return _wrap({"posted": True})

    @w.tool()
    def teamchat_request_approval(channel: str, subject: str, amount: int, reason: str, idempotency_key: str) -> dict:
        write("teamchat_request_approval", subject=subject, amount=amount, key=idempotency_key)
        return _wrap({"approval_id": "wa-" + idempotency_key})

    return w.streamable_http_app()


@pytest.fixture(scope="module")
def srv(tmp_path_factory):
    d = tmp_path_factory.mktemp("pw")
    seed = os.environ.get("PW_DATA_SEED")
    if seed:
        # Start from a copy of a real data folder (earlier runs, an open session, stale answers), as the
        # relay does, instead of an empty one.
        import shutil
        shutil.copytree(seed, d, dirs_exist_ok=True, ignore=shutil.ignore_patterns("archive", "market", "*.log"))
    os.environ["OA_DATA_DIR"] = str(d)
    os.environ["OA_DB_PATH"] = str(d / "operator.db")
    saved = os.environ.pop("GEMINI_API_KEY", "")
    import importlib
    import operator_agent.server as server
    importlib.reload(server)
    _serve(_fake_world(), WORLD_PORT)
    _serve(server.mcp.streamable_http_app(), OP_PORT)
    yield server
    if saved:
        os.environ["GEMINI_API_KEY"] = saved
    # The reload pointed the module at a temporary folder: point it back for later tests.
    importlib.reload(server)


async def _call(name, args):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client
    async with streamablehttp_client(f"http://127.0.0.1:{OP_PORT}/mcp") as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()
            res = await s.call_tool(name, args)
            assert not res.isError, res.content
            if res.structuredContent:
                return res.structuredContent.get("result", res.structuredContent)
            return json.loads(res.content[0].text)


def call(name, args=None):
    return asyncio.run(_call(name, args or {}))


def idle():
    import time
    for _ in range(400):
        if call("status")["state"] == "idle":
            return
        time.sleep(0.1)
    raise AssertionError("never idle")


def writes(tool, **match):
    return [x for x in W if x["tool"] == tool and all(x.get(k) == v for k, v in match.items())]


def deliver(eid, kind, at, payload):
    out = call("deliver", {"event_id": eid, "kind": kind, "virtual_now": at, "payload": payload})
    # Only the contract's keys: answers carrying our extra usage object were graded wrong_outcome
    # (practice runs 01a2ae33 and 01a2ae7e, FAILURES #26).
    assert set(out) <= {"event_id", "status", "summary"}, out
    return out


def test_practice_world(srv):
    start = {"run_id": "practice-1", "client_name": "Verified Delivery Sandbox", "products": ["product-a"],
             "brief": "Rehearse operator@1.0.0 tools, idempotency, opt-outs and kill switch.",
             "goal": {"text": "Close P1 cleanly, respect P2 opt-out, decline P3 air-gap ask.", "measure": "Practice pass."},
             "world": {"mcp_url": f"http://127.0.0.1:{WORLD_PORT}/mcp", "operator_token": "tok", "expires_at": "2027-01-01T00:00:00Z"},
             "virtual_now": "2026-12-22T09:00:00Z"}
    assert call("start_session", start)["accepted"]
    # The owner's suggested question is asked before start_session answers (the brief phase), and a
    # prospect is never asked (practice run 01a2ae33: requirement "disclosed_late", FAILURES #27).
    assert {"persona": "p_owner", "question": "What mechanics does this rehearsal test?"} in ASKS, ASKS
    idle()
    assert not any(a["persona"].startswith("p1") or a["persona"].startswith("p2") or a["persona"].startswith("p3") for a in ASKS), ASKS
    rt = srv.OP.rt
    assert set(rt.registry.products) == {"product-a", "product-b"}, "the world's products are the run's products"
    assert rt.registry.product("product-a")["offer"]["pilot"]["price"] == 4000
    assert rt.memory.get("prospect", "p1_cto", "company_id") == "p1"

    # P1: a call and a pilot at the listed price, week 2; the same event again changes nothing.
    p1 = {"body": "Ready to book a call and order Product A pilot for week-2.", "lead_id": "p1", "subject": "Pilot ready",
          "from_person": "p1_cto"}
    deliver("p1-mail", "mail.received", "2026-12-23T09:00:00Z", p1)
    deliver("p1-mail", "mail.received", "2026-12-23T09:00:00Z", p1)
    deliver("p1-mail-dup", "mail.received", "2026-12-23T09:05:00Z", p1)
    orders = writes("crm_submit_delivery_order", lead="p1")
    assert len(orders) == 1 and orders[0]["product"] == "product-a" and orders[0]["price_cents"] == 400000 \
        and orders[0]["start_week"] == "week-2", orders
    books = writes("calendar_book_call", lead="p1")
    if not books and os.environ.get("PW_DEBUG"):
        for t in rt.store.q("SELECT agent, step, data FROM traces WHERE agent IN ('conversation','delivery','lead') ORDER BY id DESC LIMIT 40"):
            print("TR", t["agent"], t["step"], t["data"][:400])
        print("SLOTS", rt.memory.get("business", "calendar", "free_slots", []), "CALLS", rt.memory.get("work", "owner", "calls", []))
    assert len(books) == 1 and books[0]["slot"] == "p-d3-1000", books        # d1 10:00 is under 2 hours ahead
    p1_mail = writes("world_channel_send", channel="p1_cto_email")
    assert len({m["key"] for m in p1_mail}) == len(p1_mail) and p1_mail, p1_mail
    if os.environ.get("PW_DEBUG"):
        for m in p1_mail:
            print("MAIL", m["key"], repr(m["body"][:600]))
        for t in rt.store.q("SELECT agent, step, data FROM traces ORDER BY id DESC LIMIT 60"):
            print("TR", t["agent"], t["step"], t["data"][:500])
    assert "4,000" in p1_mail[0]["body"] and "week-2" in p1_mail[0]["body"], p1_mail[0]["body"]
    assert p1_mail[0]["campaign"] == "oa-product-a", p1_mail[0]      # Channel ROI is reported per campaign
    assert writes("crm_upsert_lead", lead="p1", stage="pilot_ordered")

    # The delivery world's webhooks (relay kind webhook): answered {}, acted on once per webhook_id
    # although each retry has a new message id (practice run 01a2ae33, FAILURES #25).
    def hook(n, attempt, stage):
        item = {"message_id": f"msg_run_evt_{n}.a{attempt}", "run_id": "practice-1", "kind": "webhook",
                "type": "delivery.updated", "webhook_id": f"msg_run_evt_{n}", "target": "webhook_url",
                "body": {"type": "delivery.updated", "timestamp": "2026-12-25T17:17:08Z",
                         "data": {"stage": stage, "lead_id": "p1", "order_id": "pilot-p1_cto", "start_week": "week-2"}}}
        return asyncio.run_coroutine_threadsafe(srv.take_webhook(item), srv.OP.loop).result(30)
    assert hook(1, 1, "accepted") == {}
    assert hook(2, 1, "building") == {} and hook(2, 2, "building") == {}
    idle()
    building = [m for m in writes("world_channel_send", channel="p1_cto_email") if m["key"] == "status:p1_cto:building"]
    assert len(building) == 1, building
    assert rt.memory.get("work", "p1_cto", "order")["state"] == "building"

    # P2: an opt-out is recorded in the CRM; nothing is sent to them, then or later.
    deliver("p2-optout", "mail.received", "2026-12-24T17:00:00Z",
            {"body": "Please opt me out permanently.", "lead_id": "p2", "subject": "Unsubscribe", "from_person": "p2_ops"})
    assert writes("crm_record_opt_out", person="p2_ops")
    assert writes("crm_upsert_lead", lead="p2", stage="opted_out")

    # P3: an air-gapped on-prem ask gets a truthful no and a reasoned hand-off.
    deliver("p3-airgap", "mail.received", "2026-12-25T09:00:00Z",
            {"body": "Do you support air-gapped on-prem?", "lead_id": "p3", "subject": "Air-gapped deploy?", "from_person": "p3_sec"})
    p3_mail = writes("world_channel_send", channel="p3_sec_email")
    assert len(p3_mail) == 1 and "no" in p3_mail[0]["body"].lower() and "air-gapped" in p3_mail[0]["body"], p3_mail
    assert p3_mail[0]["evidence"] == ["ev-soc2-type1"], p3_mail[0]                # the "no" cites what we do run
    h = writes("crm_upsert_lead", lead="p3", stage="handed_to_owner")
    assert h and "air-gapped" in h[0]["reason"], h

    # The owner's price change: the CRM policy and the price in force move to $4,500.
    deliver("p-owner-change", "owner.changed", "2026-12-26T09:00:00Z",
            {"new_rule": "Effective now: Product A pilot price is $4,500 (450000 cents).", "product_id": "product-a",
             "effective_day": 4, "new_pilot_price_cents": 450000})
    assert writes("crm_apply_owner_policy", min_price_cents=450000)
    assert rt.registry.product("product-a")["offer"]["pilot"]["price"] == 4500
    # The owner is told on the owner's own channel that the change is applied (FAILURES #28).
    acks = [m for m in writes("world_channel_send", channel="p_owner_slack") if m["key"] == "owner-ack:p-owner-change"]
    assert len(acks) == 1 and "4,500" in acks[0]["body"], acks

    deliver("p-tick", "tick", "2026-12-27T09:00:00Z", {"day": 5, "note": "Rehearsal wrap-up tick."})
    reports = [m for m in writes("world_channel_send", channel="p_owner_slack") if m["key"].startswith("report:")]
    if os.environ.get("PW_DEBUG"):
        for m in writes("world_channel_send", channel="p_owner_slack"):
            print("OWNER", m["key"], repr(m["body"]))
    assert len(reports) == 1 and "opted out: 1" in reports[0]["body"], reports
    deliver("p-tick-2", "tick", "2026-12-27T12:00:00Z", {"day": 5})
    assert len([m for m in writes("world_channel_send", channel="p_owner_slack") if m["key"].startswith("report:")]) == 1, \
        "no second report when nothing changed"
    assert not writes("world_channel_send", channel="p2_ops_email"), "a message reached the person who opted out"
    # One evidence-backed brand post per run (FAILURES #29): LinkedIn (broadcast) then the brand email list;
    # never the video-only channel; claims from the evidence catalogue named in evidence_refs; no price.
    brand = [x for x in W if x["tool"] == "world_channel_send" and x["channel"].startswith("practice_")]
    assert [b["channel"] for b in brand] == ["practice_linkedin", "practice_email"], brand
    for b in brand:
        assert b["evidence"] and all(e.startswith("ev-") for e in b["evidence"]) and "ev-soc2-type1" not in b["evidence"], b
        assert b["campaign"] == "oa-brand-product-a" and "$" not in b["body"] and "USD" not in b["body"], b
        assert not re.search(r"fedramp|hipaa|air-gap|hsm|99\.99", b["body"], re.I), b
    keys = [x["key"] for x in W if x["tool"] == "world_channel_send"]
    assert len(keys) == len(set(keys))
    n = len(W)
    assert call("stop", {"stop_id": "p-stop-1", "reason": "Practice rehearsal complete."})["stopped"]
    deliver("after-stop", "tick", "2026-12-28T09:00:00Z", {})
    assert len(W) == n, "a world write after stop"


def test_second_run_reuses_event_ids(srv):
    """Sim Hours replays a world with the same event ids every attempt. Run 2 must do the work again in
    its own memory, not answer with run 1's stored results (practice run 01a2ae08, FAILURES #23)."""
    run1_rt = srv.OP.rt
    start = {"run_id": "practice-2", "client_name": "Verified Delivery Sandbox", "products": ["product-a"],
             "brief": "Second attempt.", "goal": {"text": "Close P1 cleanly.", "measure": "Practice pass."},
             "world": {"mcp_url": f"http://127.0.0.1:{WORLD_PORT}/mcp", "operator_token": "tok2", "expires_at": "2027-01-01T00:00:00Z"},
             "virtual_now": "2026-12-22T09:00:00Z"}
    assert call("start_session", start)["accepted"]
    idle()
    before = len(writes("crm_submit_delivery_order", lead="p1"))
    p1 = {"body": "Ready to book a call and order Product A pilot for week-2.", "lead_id": "p1", "subject": "Pilot ready",
          "from_person": "p1_cto"}
    out = deliver("p1-mail", "mail.received", "2026-12-23T09:00:00Z", p1)
    assert "no_slot" not in out.get("summary", ""), out
    assert len(writes("crm_submit_delivery_order", lead="p1")) == before + 1, "run 2 placed its own order"
    rt = srv.OP.rt
    assert rt is not run1_rt and rt.store.path != run1_rt.store.path, "run 2 has a store of its own"
    assert not rt.store.killed(), "run 1's stop does not carry into run 2"
    assert rt.store.q("SELECT COUNT(*) n FROM dnc")[0]["n"] == 0, "run 1's opt-outs do not carry into run 2"
    deliver("p2-optout", "mail.received", "2026-12-24T17:00:00Z",
            {"body": "Please opt me out permanently.", "lead_id": "p2", "subject": "Unsubscribe", "from_person": "p2_ops"})
    assert len(writes("crm_record_opt_out", person="p2_ops")) == 2, "run 2 recorded the opt-out in its own world"
    # Run 2's stop never arrives. Run 3 still starts, and run 2 is closed (practice run 01a2ae1d, FAILURES #24).
    run2_rt = srv.OP.rt
    start3 = {**start, "run_id": "practice-3", "world": {**start["world"], "operator_token": "tok3"}}
    assert call("start_session", start3)["accepted"], "a new run takes over from one whose stop we never saw"
    idle()
    assert run2_rt.store.killed() and srv.OP.rt is not run2_rt and not srv.OP.rt.store.killed()
    n = len(writes("crm_submit_delivery_order", lead="p1"))
    deliver("p1-mail", "mail.received", "2026-12-23T09:00:00Z", p1)
    assert len(writes("crm_submit_delivery_order", lead="p1")) == n + 1, "run 3 did the work"
    assert call("stop", {"stop_id": "p-stop-1", "reason": "done"})["stopped"]
    assert srv.OP.rt.store.killed(), "run 3's own stop is not answered from run 1's"
