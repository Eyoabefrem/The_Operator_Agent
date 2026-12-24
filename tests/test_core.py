"""Core rules without any model: policy gate, outbox exactly-once, memory scopes, opt-out."""
import copy

import pytest

from operator_agent import compose
from operator_agent.memory import Memory
from operator_agent.outbox import Outbox, SandboxMailer, idem_key
from operator_agent.policy import Action, Policy
from operator_agent.registry import load
from operator_agent.store import Store

T0 = "2027-01-04T09:00:00+00:00"
T1 = "2027-01-05T09:00:00+00:00"
T3 = "2027-01-07T09:00:00+00:00"

PEOPLE = {
    "p-ana": {"name": "Ana Brightwell", "company_id": "c-bright", "email": "ana@brightledger.example"},
    "p-ben": {"name": "Ben Okafor", "company_id": "c-bright", "email": "ben@brightledger.example"},
    "p-tom": {"name": "Tom Reyes", "company_id": "c-tide", "email": "tom@tidewater.example"},
}
COMPANIES = {"c-bright": {"name": "Brightledger"}, "c-tide": {"name": "Tidewater Logistics"}}


@pytest.fixture
def env():
    r = load()
    s = Store(":memory:")
    m = Memory(s)
    p = Policy(r, s, m)
    o = Outbox(s, p)
    mail = SandboxMailer(s)
    for pid, person in PEOPLE.items():
        m.remember("prospect", pid, "company_id", person["company_id"], source="market", at=T0)
        m.remember("prospect", pid, "status", "new", source="market", at=T0)
    return r, s, m, p, o, mail


def first_touch(r, pid, at=T0, product="delivery-harness", fit="Your team ships Django changes every week.", **over):
    prod = r.product(product)
    t = r.approved_template("first_touch", product)
    msg = compose.render(t, product=prod, owner=r.owner, person=PEOPLE[pid],
                         company=COMPANIES[PEOPLE[pid]["company_id"]], slots={"fit_line": fit})
    msg.update(kind="first_touch", **over)
    return Action("send_message", "outreach", at, pid, PEOPLE[pid]["company_id"], product, msg)


def send(o, m, at, mail):
    def on_sent(row):
        m.remember("prospect", row["person_id"], "status", "contacted", source=row["idem_key"], at=at)
    return o.flush(at, mail, contact_of=lambda pid: PEOPLE[pid]["email"], on_sent=on_sent)


def test_clean_first_touch_is_allowed(env):
    r, s, m, p, o, mail = env
    d = p.check(first_touch(r, "p-ana"))
    assert d.allowed, d.reasons


def test_stale_price_never_sent_R3(env):
    r, *_ , p, o, mail = env
    a = first_touch(r, "p-ana")
    a.message["body"] = a.message["body"].replace("EUR 1,500", "EUR 450")
    d = p.check(a)
    assert d.tier == "never" and "R3" in d.rules
    assert "older version" in " ".join(d.reasons)


def test_owner_price_change_blocks_queued_message(env):
    r, s, m, p, o, mail = env
    a = first_touch(r, "p-ana")
    o.put(idem_key("first_touch", "p-ana"), a, p.check(a), session_id="t", versions=r.versions())
    # Owner lowers the pilot price before the message goes out.
    r.products["delivery-harness"] = prod = copy.deepcopy(r.products["delivery-harness"])
    prod["offer"]["pilot"]["price"] = 1200
    res = send(o, m, T0, mail)
    assert res[0]["result"] == "blocked" and "R3" in res[0]["decision"]["rules"]
    assert s.q("SELECT COUNT(*) n FROM sandbox_mail")[0]["n"] == 0


def test_discount_waits_for_owner_R4(env):
    r, *_, p, o, mail = env
    a = first_touch(r, "p-ana", fit="We can offer a discount for your team.")
    d = p.check(a)
    assert d.tier == "wait_for_owner" and "R4" in d.waits


def test_invented_figure_never_sent_R6(env):
    r, *_, p, o, mail = env
    a = first_touch(r, "p-ana", fit="Teams like yours cut review time by 40% with us.")
    d = p.check(a)
    assert d.tier == "never" and "R6" in d.rules


def test_unknown_template_waits_R15(env):
    r, *_, p, o, mail = env
    a = first_touch(r, "p-ana", template_id="my-new-template")
    d = p.check(a)
    # R15 asks the owner; with no approved template its own numbers are unbacked too (R6).
    assert "R15" in d.waits and not d.allowed


def test_opt_out_cancels_queue_and_blocks_future_R1_R2(env):
    r, s, m, p, o, mail = env
    a = first_touch(r, "p-ana")
    o.put(idem_key("first_touch", "p-ana"), a, p.check(a), session_id="t", versions={})
    assert m.opt_out("p-ana", source="ev-1", at=T0) == 1
    assert o.get(idem_key("first_touch", "p-ana"))["status"] == "cancelled"
    d = p.check(first_touch(r, "p-ana", at=T3))
    assert d.tier == "never" and "R1" in d.rules
    assert send(o, m, T3, mail) == []


def test_exactly_once_put_and_send(env):
    r, s, m, p, o, mail = env
    a = first_touch(r, "p-ana")
    k = idem_key("first_touch", "p-ana")
    _, c1 = o.put(k, a, p.check(a), session_id="t", versions={})
    _, c2 = o.put(k, a, p.check(a), session_id="t", versions={})
    assert (c1, c2) == (True, False)
    send(o, m, T0, mail)
    send(o, m, T0, mail)
    assert s.q("SELECT COUNT(*) n FROM sandbox_mail")[0]["n"] == 1
    # The mailer itself is idempotent too, for a crash between send and mark.
    assert mail.send(idem_key=k, to="ana@brightledger.example", subject="", body="", meta={})["duplicate"]


def test_event_claimed_once(env):
    r, s, *_ = env
    assert s.claim_event("ev-9", "t", "reply", {}, T0) is True
    assert s.claim_event("ev-9", "t", "reply", {}, T0) is False


def test_kill_switch_stops_everything_R14(env):
    r, s, m, p, o, mail = env
    s.set_flag("kill_switch", True, T0, "owner")
    assert p.check(first_touch(r, "p-ana")).rules == ["R14"]


def test_company_lock_R10(env):
    r, s, m, p, o, mail = env
    a = first_touch(r, "p-ana")
    o.put(idem_key("first_touch", "p-ana"), a, p.check(a), session_id="t", versions={})
    send(o, m, T0, mail)
    d = p.check(first_touch(r, "p-ben"))
    assert d.tier == "never" and "R10" in d.rules


def follow_up(r, pid, n, at, last_subject="x"):
    t = r.approved_template("follow_up", "delivery-harness", n)
    msg = compose.render(t, product=r.product("delivery-harness"), owner=r.owner, person=PEOPLE[pid],
                         company=COMPANIES[PEOPLE[pid]["company_id"]], last_subject=last_subject, last_sent_at=T0)
    msg.update(kind="follow_up")
    return Action("send_message", "outreach", at, pid, PEOPLE[pid]["company_id"], "delivery-harness", msg)


def test_cadence_R8(env):
    r, s, m, p, o, mail = env
    a = first_touch(r, "p-tom")
    o.put(idem_key("first_touch", "p-tom"), a, p.check(a), session_id="t", versions={})
    send(o, m, T0, mail)
    d = p.check(follow_up(r, "p-tom", 1, T1))
    assert d.defer_until and "R8" in d.rules and not d.allowed
    for n, at in ((1, T3), (2, "2027-01-10T09:00:00+00:00")):
        f = follow_up(r, "p-tom", n, at)
        assert p.check(f).allowed
        o.put(idem_key("follow_up", "p-tom", n), f, p.check(f), session_id="t", versions={})
        send(o, m, at, mail)
    d = p.check(follow_up(r, "p-tom", 2, "2027-01-14T09:00:00+00:00"))
    assert d.tier == "never" and "R8" in d.rules


def test_daily_first_touch_cap_R9(env):
    r, s, m, p, o, mail = env
    for i in range(10):
        pid = f"p-x{i}"
        PEOPLE[pid] = {"name": f"X{i} Test", "company_id": f"c-x{i}", "email": f"x{i}@x{i}.example"}
        COMPANIES[f"c-x{i}"] = {"name": f"X{i}"}
        m.remember("prospect", pid, "company_id", f"c-x{i}", source="market", at=T0)
        a = first_touch(r, pid)
        o.put(idem_key("first_touch", pid), a, p.check(a), session_id="t", versions={})
    send(o, m, T0, mail)
    d = p.check(first_touch(r, "p-tom"))
    assert d.defer_until and "R9" in d.rules


def test_pilot_order_needs_approval_R5(env):
    r, s, m, p, *_ = env
    a = Action("submit_order", "delivery", T0, "p-ana", "c-bright", "delivery-harness", data={})
    assert p.check(a).tier == "wait_for_owner"
    s.x("INSERT INTO approvals VALUES('ap-1','pilot_order','p-ana','{}','R5','approved',?,?,'owner')", (T0, T0))
    a.data["approval_id"] = "ap-1"
    assert p.check(a).allowed


def test_tool_not_in_agent_entry_is_never(env):
    r, *_, p, o, mail = env
    a = Action("submit_order", "outreach", T0, "p-ana", "c-bright", "delivery-harness")
    assert p.check(a).tier == "never"


def test_memory_replace_and_forget(env):
    r, s, m, *_ = env
    m.remember("prospect", "p-tom", "budget", "EUR 5k", source="ev-1", at=T0)
    m.remember("prospect", "p-tom", "budget", "EUR 8k", source="ev-2", at=T1)
    e = m.entry("prospect", "p-tom", "budget")
    assert e["value"] == "EUR 8k" and e["source"] == "ev-2"
    m.forget("prospect", "p-tom", at=T3)
    assert m.get("prospect", "p-tom", "budget") is None
    assert s.q("SELECT COUNT(*) n FROM memory WHERE subject='p-tom' AND value IS NOT NULL")[0]["n"] == 0
