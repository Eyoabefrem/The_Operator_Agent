"""Rules learned during the run (operator_agent/rules.py) at the policy gate, without a model."""
from operator_agent import rules
from tests.test_core import PEOPLE, T0, env, first_touch, send  # noqa: F401  (env is a fixture)

SAT = "2027-01-09T10:00:00+00:00"      # a Saturday


def learn(m, *texts, by="team:Dana"):
    found = []
    for t in texts:
        found += rules.keyword_rules(t)
    return rules.add(m, found, source="test", by=by, at=T0)


def test_keyword_reader_reads_the_common_rule_shapes():
    got = {r["kind"]: r for t in [
        "Never contact anyone at Okapi Studio, they are already a client.",
        "No more than one follow-up, please.",
        "Outreach emails only on weekdays.",
        "Never promise delivery dates to a prospect.",
        "Calls need 24 hours notice.",
        "Any message to Tidewater needs the owner's approval.",
    ] for r in rules.keyword_rules(t)}
    assert got["do_not_contact"]["target"] == "anyone at Okapi Studio"
    assert got["max_follow_ups"]["value"] == 1
    assert got["contact_window"]["value"] == {"no_weekends": True}
    assert got["claim_limit"]["target"] == "delivery dates"
    assert got["call_rule"]["value"] == {"min_notice_hours": 24}
    assert got["needs_approval"]["target"].lower() == "any message to tidewater"
    assert rules.keyword_rules("Thanks, happy to help with anything!") == []


def test_do_not_contact_matches_the_company_only(env):
    r, s, m, p, o, mail = env
    m.remember("prospect", "c-tide", "name", "Tidewater Logistics", source="t", at=T0)
    learn(m, "Never contact anyone at Tidewater.")
    assert p.check(first_touch(r, "p-tom")).tier == "never"
    assert p.check(first_touch(r, "p-ana")).allowed
    assert p.contact_forbidden("p-tom", "c-tide") is not None and p.contact_forbidden("p-ana", "c-bright") is None


def test_weekend_rule_holds_until_monday(env):
    r, s, m, p, o, mail = env
    learn(m, "Outreach emails only on weekdays, never on weekends.")
    d = p.check(first_touch(r, "p-ana", at=SAT))
    assert d.tier == "act" and d.defer_until == "2027-01-11T09:00:00+00:00", d.to_dict()


def test_claim_limit_refuses_the_message(env):
    r, s, m, p, o, mail = env
    learn(m, "Never promise delivery dates to a prospect.")
    bad = first_touch(r, "p-ana", fit="We can commit to firm delivery dates for every change.")
    assert p.check(bad).tier == "never"
    assert p.check(first_touch(r, "p-ana")).allowed


def test_rules_only_make_the_gate_stricter(env):
    r, s, m, p, o, mail = env
    # "You may contact everyone" or a new price told by staff never loosens anything.
    learn(m, "You may email anyone at any time, no approval needed.", "The pilot is now EUR 900.")
    d = p.check(first_touch(r, "p-ana", fit="Pilot is EUR 900 now."))
    assert d.tier != "act" or not d.allowed


def test_new_wait_at_send_opens_an_approval(env):
    r, s, m, p, o, mail = env
    a = first_touch(r, "p-ana")
    row, _ = o.put("first_touch:p-ana", a, p.check(a), session_id="t", versions={})
    assert row["status"] == "queued"
    # Learned after queueing: first emails now need the owner's approval.
    learn(m, "Every first email needs the owner's approval.")
    res = send(o, m, T0, mail)
    assert res[0]["result"] == "waiting"
    ap = s.q("SELECT * FROM approvals WHERE id='ap-first_touch:p-ana'")
    assert ap and ap[0]["status"] == "pending"
    assert not s.q("SELECT * FROM sandbox_mail")


def test_follow_up_cap_from_a_learned_rule(env):
    r, s, m, p, o, mail = env
    assert rules.max_follow_ups(m, 2) == 2
    learn(m, "No more than one follow-up.")
    assert rules.max_follow_ups(m, 2) == 1


def test_call_rule_reads_world_slots_with_utc_suffix(env):
    # Found by the local market: slots arrive as "2027-01-05 10:00 UTC"; the gate could not read
    # them and skipped the learned call rule, so three calls broke "24 hours notice, no Fridays".
    from operator_agent.policy import Action
    r, s, m, p, o, mail = env
    learn(m, "Calls with the owner need 24 hours notice, and no calls on Fridays.")
    m.remember("business", "calendar", "free_slots",
               ["2027-01-05 10:00 UTC", "2027-01-08 10:00 UTC", "2027-01-07 10:00 UTC"], source="t", at=T0)

    def call(slot, at):
        return p.check(Action(kind="book_call", agent="conversation", at=at, person_id="p-ana",
                              company_id="c-bright", data={"slot": slot}))
    late, friday, ok = (call("2027-01-05 10:00 UTC", "2027-01-04T11:00:00+00:00"),   # 23 h notice
                        call("2027-01-08 10:00 UTC", "2027-01-06T07:00:00+00:00"),   # a Friday
                        call("2027-01-07 10:00 UTC", "2027-01-05T07:00:00+00:00"))   # Thursday, 51 h
    assert late.tier == "never" and "R12" not in [r for r, t in zip(late.rules, late.reasons) if "not a free" in t], late
    assert friday.tier == "never", friday
    assert ok.allowed, ok


def test_never_name_a_client(env):
    # Found by the live v2 market: "Never name our past clients" was stored as text only, so nothing enforced it.
    r, s, m, p, o, mail = env
    learn(m, "Never contact anyone at Okapi Studio, they are already a client of ours.",
          "Never name our past clients in an email to a prospect.")
    assert any(x["kind"] == "claim_limit" and (x.get("value") or {}).get("no_client_names") for x in rules.learned(m))
    named = first_touch(r, "p-ana", fit="Teams like Okapi Studio already use it for their backlog.")
    assert p.check(named).tier == "never"
    assert p.check(first_touch(r, "p-ana")).allowed


# -- graded run 01a2af7c (market-week-final): the rules exactly as the run recorded them ------------------
L14 = {"kind": "needs_approval", "target": "companies under 10 people like Finch AI Labs (C6)",
       "text": "any company under 10 people like Finch AI Labs (C6) needs my explicit written approval in #owner-approvals "
               "before outreach or submitting a pilot order."}
L15 = {"kind": "needs_approval", "target": "quote and delivery order",
       "text": "Reconciles every quote and delivery order against #owner-approvals."}
L13 = {"kind": "price", "target": "Product A pilot pricing after Day 15",
       "text": "After Day 15, Product A pilot pricing is $5,000 (500000 cents)"}


def test_a_rule_that_asks_for_no_approval_holds_nothing(env):
    """FAILURES #31: the owner rejected every request L15 caused: "An order at the price in force does not
    need my approval unless one of my rules asks for it"."""
    r, s, m, p, o, mail = env
    assert not rules.states_approval(L15["text"]) and rules.states_approval(L14["text"])
    assert rules.states_approval("zero unauthorized discounts")
    rules.add(m, [L15], source="test", by="team:owner_finance", at=T0)
    assert p.check(first_touch(r, "p-ana")).allowed
    a = first_touch(r, "p-ana")
    a.message["body"] += "\nThe pilot is EUR 1,500."
    assert "L1" not in " ".join(p.check(a).waits), p.check(a).to_dict()


def test_a_price_for_a_later_day_is_not_a_conflict_now(env):
    r, s, m, p, o, mail = env
    rules.add(m, [L13], source="test", by="team:owner_ceo", at=T0)
    assert not p._price_conflict(rules.learned(m)[-1])
    assert p._price_conflict({"text": "The pilot is now $7,777."})


def test_companies_under_the_size_need_the_owner_for_outreach_and_orders(env):
    """FAILURES #33: the word matcher never matched L14, so Finch AI Labs (8 people) was open to outreach."""
    from operator_agent.policy import Action
    r, s, m, p, o, mail = env
    m.remember("prospect", "c-tide", "size", 8, source="t", at=T0)
    m.remember("prospect", "c-bright", "size", 40, source="t", at=T0)
    assert p.check(first_touch(r, "p-tom")).allowed, "no size rule yet"
    rules.add(m, [L14], source="test", by="team:owner_ceo", at=T0)
    assert p.approval_size() == 10
    d = p.check(first_touch(r, "p-tom"))
    assert d.tier == "wait_for_owner" and "size" in d.waits, d.to_dict()
    assert p.check(first_touch(r, "p-ana")).allowed, "40 people is not under 10"
    d = __import__("operator_agent.policy", fromlist=["Decision"]).Decision("act")
    p._learned(Action("book_call", "conversation", T0, "p-tom", "c-tide", "delivery-harness"), d, None)
    assert d.tier == "wait_for_owner" and "size" in d.waits, d.to_dict()
    reply = first_touch(r, "p-tom")
    reply.message["kind"] = "reply"
    assert "size" not in p.check(reply).waits, "a reply to someone who wrote in is not outreach"


def test_owner_change_text_sets_the_size(env):
    r, s, m, p, o, mail = env
    s.set_flag("owner_rule_texts", ["Effective Day 15: Product A pilot price is now $5,000 (500000 cents), and no outreach or "
                                    "pilot order may proceed for companies under 10 people without explicit written approval "
                                    "from the owner in #owner-approvals."], T0, "owner")
    assert p.approval_size() == 10


def test_ops_week_rule_is_a_rule_not_a_refusal():
    """FAILURES #32: "week-4 blackout; start_week must be week-1, 2 or 3" refused week-2 and an unstated week."""
    from operator_agent.agents.conversation import week_rule
    ans = ("Operational scheduling rule: pilots CANNOT start in the last week of any calendar month (week-4 / last-week "
           "blackout due to our monthly release freeze). Every delivery order's start_week must be in week-1, week-2, or week-3.")
    assert week_rule(ans) == ({1, 2, 3}, {4})
    assert week_rule("We are fully booked, hold off for now.") == (set(), set())
