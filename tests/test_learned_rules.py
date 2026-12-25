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
