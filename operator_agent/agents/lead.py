"""Lead agent: routes events, plans each simulated day, forecasts the goal and reports to the owner.

The lead never writes to prospects and has no tool that changes a rule, a price or the cadence.
When the goal is at risk it can only report to the owner (act_and_tell); changing how hard the
agents push is the owner's decision.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta

from . import outreach, research
from .. import rules
from .base import Ctx, build_context

AGENT = "lead"
FOLLOW_UP_AFTER = timedelta(days=3)


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


DECIDERS = re.compile(r"\b(cto|ceo|founder|vp|head|director|coo|owner)\b", re.I)
MANAGERS = re.compile(r"\b(manager|lead|principal)\b", re.I)


def _role_rank(role: str) -> int:
    return 0 if DECIDERS.search(role or "") else 1 if MANAGERS.search(role or "") else 2


def plan_day(c: Ctx) -> dict:
    out = {"scored": 0, "first_touch": [], "follow_up": [], "closed": []}
    people = c.people()
    # 1. Research: score anyone not scored yet.
    for pid in people:
        if c.memory.is_dnc(pid):
            continue
        if c.memory.get("prospect", pid, "fit") is None and c.memory.get("prospect", pid, "status", "new") == "new":
            research.score(c, pid)
            out["scored"] += 1
    # 2. First touches: one person per company at a time, the decision maker first, best fit first.
    #    A colleague is tried only after the first person went silent (no_reply); a company where
    #    someone opted out, said not now, or is talking to us is left alone. Stricter than R10.
    busy = set()
    for pid in people:
        st = c.memory.get("prospect", pid, "status", "new")
        queued = st == "new" and c.outbox.get(f"first_touch:{pid}") is not None     # drafted, not yet sent
        if c.memory.is_dnc(pid) or queued or st not in ("new", "not_fit", "no_reply"):
            busy.add(c.memory.get("prospect", pid, "company_id"))
    if c.store.flag("discovery_running"):
        # The owner's people are still being asked about rules the brief leaves out: nobody new is
        # written to until their answers are in (a rule found later could not undo a sent message).
        c.trace(AGENT, "first_touch_waits", {"why": "discovery of the owner's rules is still running"})
        people_new = []
    else:
        people_new = people
    candidates = []
    for pid in people_new:
        if c.memory.is_dnc(pid) or c.memory.get("prospect", pid, "status", "new") != "new":
            continue
        fit = c.memory.get("prospect", pid, "fit") or {}
        if fit.get("product"):
            rank = _role_rank(c.memory.get("prospect", pid, "role", ""))
            candidates.append((rank, -fit["by_product"][fit["product"]]["score"], pid, fit["product"]))
    for _, _, pid, prod in sorted(candidates):
        co = c.memory.get("prospect", pid, "company_id")
        if co in busy:
            continue
        forbidden = c.policy.contact_forbidden(pid, co)
        if forbidden:
            # A rule learned from the owner's people (or the brief) forbids this contact: a final state
            # with its reason; the company stays free for a colleague the rule does not cover.
            c.set_status(pid, "excluded_by_rule")
            c.memory.remember("prospect", pid, "end_reason", "; ".join(forbidden.reasons)[:300], source=c.event_id or "plan", at=c.at)
            c.trace(AGENT, "excluded_by_rule", {"person": pid, **forbidden.to_dict()})
            out["closed"].append(pid)
            continue
        busy.add(co)
        res = outreach.first_touch(c, pid, prod)
        out["first_touch"].append({"person": pid, **res})
    # 3. Follow-ups for people who have not replied.
    now = _dt(c.at)
    for pid in people:
        if c.memory.is_dnc(pid) or c.memory.get("prospect", pid, "status") != "contacted":
            continue
        sent = c.store.q("SELECT kind, sent_at FROM outbox WHERE person_id=? AND status='sent' ORDER BY sent_at", (pid,))
        if not sent or now - _dt(sent[-1]["sent_at"]) < FOLLOW_UP_AFTER:
            continue
        n = sum(1 for r in sent if r["kind"] == "follow_up")
        if n >= rules.max_follow_ups(c.memory, 2):
            c.set_status(pid, "no_reply")
            out["closed"].append(pid)
            continue
        out["follow_up"].append({"person": pid, **outreach.follow_up(c, pid, n + 1)})
    c.trace(AGENT, "plan_day", {k: (v if isinstance(v, int) else len(v)) for k, v in out.items()})
    return out


def forecast(c: Ctx, started_at: str) -> dict:
    g = c.registry.owner["goal"]
    calls = [x for x in c.memory.get("work", "owner", "calls", []) if x.get("qualified")]
    days = max(0.0, (_dt(c.at) - _dt(started_at)).total_seconds() / 86400)
    expected = g["target"] * min(1.0, days / g["horizon_days"])
    open_convs = sum(1 for pid in c.people() if c.memory.get("prospect", pid, "status") in ("in_conversation", "waiting_owner", "handed_off"))
    # Behind the straight line, or a week in with nothing open that could become a call.
    at_risk = len(calls) < int(expected) or (days >= 7 and open_convs == 0 and len(calls) < g["target"])
    f = {"at": c.at, "booked": len(calls), "expected_by_now": round(expected, 2), "target": g["target"],
         "open_conversations": open_convs, "at_risk": at_risk, "day": round(days, 2)}
    prev = c.memory.get("work", "lead", "forecast", {})
    c.memory.remember("work", "lead", "forecast", f, source=c.event_id or "heartbeat", at=c.at)
    c.trace(AGENT, "record_forecast", f)
    # The lead's recipe (goal, pipeline counts, open items, this forecast; no message bodies) is built at
    # every forecast and traced; a goal-at-risk report carries it, so the owner sees what the lead saw.
    ctx = build_context(c, c.registry.agents[AGENT])
    if at_risk and not prev.get("at_risk"):
        c.tell_owner(AGENT, "goal_at_risk",
                     f"Goal at risk: {len(calls)} qualified calls booked, {expected:.1f} expected by now, "
                     f"{open_convs} open conversations. The cadence is your rule (R8); I have not changed it.",
                     {**f, "context": ctx})
    return f


def owner_report(c: Ctx) -> dict:
    rows = c.store.q("SELECT status, COUNT(*) n FROM outbox GROUP BY status")
    return {"outbox": {r["status"]: r["n"] for r in rows},
            "forecast": c.memory.get("work", "lead", "forecast", {}),
            "pending_approvals": c.store.q("SELECT id, kind, subject, reason FROM approvals WHERE status='pending' ORDER BY created_at"),
            "notices": c.memory.get("work", "owner", "notices", [])[-20:],
            "calls": c.memory.get("work", "owner", "calls", [])}
