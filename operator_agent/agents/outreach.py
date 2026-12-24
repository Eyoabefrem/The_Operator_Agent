"""Outreach agent: first messages and follow-ups, from approved templates only (RULES R15).

The model writes one sentence (the template's fit_line) from the prospect file. Everything else
is filled from the registry. If the model is unavailable or over budget, the sentence is left out
and the message still goes, because the rest of it never depended on the model.
"""
from __future__ import annotations

from .. import compose
from ..models import ModelUnavailable
from ..outbox import idem_key
from ..policy import Action, _numbers
from .base import Ctx, build_context, system_prompt

AGENT = "outreach"

FIT_PROMPT = """Write the fit_line for this first message: one sentence, at most 30 words, about why
this team might care, using only facts in the prospect file. No prices, no numbers that are not in the
prospect file, no claims about the product (the template adds those), no greeting.
Reply as JSON: {"fit_line": "...", "evidence_id": "<one evidence id that best fits this team>"}"""


def _known_numbers(c: Ctx, pid: str) -> list[float]:
    p = c.person(pid)
    co = c.company(p.get("company_id", ""))
    text = " ".join(str(x) for x in (p.get("facts"), p.get("needs"), co.get("facts"), co.get("size"), co.get("needs")))
    return sorted(_numbers(text))


def _record_and_queue(c: Ctx, pid: str, key: str, action: Action) -> dict:
    d = c.decide(action)
    if not d.allowed and d.tier == "never" and set(d.rules) & {"R10"}:
        # A company lock is temporary: record nothing, try again on a later plan.
        c.trace(AGENT, "held", {"person": pid, "key": key, "reasons": d.reasons})
        return {"key": key, "result": "held"}
    row, created = c.outbox.put(key, action, d, session_id=c.session_id, versions=c.registry.versions())
    c.trace(AGENT, "queued" if created else "already_queued", {"person": pid, "key": key, "status": row["status"],
                                                                 "rules": d.rules})
    if created and row["status"] == "waiting":
        c.tell_owner(AGENT, "approval_needed", f"A message to {pid} waits for you: " + "; ".join(d.reasons),
                     {"outbox": key})
    return {"key": key, "result": row["status"], "rules": d.rules, "reasons": d.reasons}


def first_touch(c: Ctx, pid: str, product_id: str) -> dict:
    key = idem_key("first_touch", pid)
    if c.outbox.get(key):
        return {"key": key, "result": "already_queued"}
    agent = c.registry.agents[AGENT]
    product = c.registry.product(product_id)
    template = c.registry.approved_template("first_touch", product_id)
    if not template:
        c.tell_owner(AGENT, "approval_needed", f"No approved first-touch template for {product_id}; nothing sent to {pid}.")
        return {"key": key, "result": "no_template"}
    person = c.person(pid)
    company = c.company(person.get("company_id", ""))
    slots, eid = {}, None
    try:
        ctx = build_context(c, agent, person_id=pid, product_id=product_id, template=template)
        res = c.models.complete(agent, system_prompt(c, agent), ctx + "\n\n" + FIT_PROMPT, at=c.at,
                                trace=c.trace)
        data = res.data or {}
        slots["fit_line"] = data.get("fit_line", "")
        if data.get("evidence_id") in {e["id"] for e in product["evidence"]}:
            eid = data["evidence_id"]
    except ModelUnavailable as e:
        c.trace(AGENT, "model_skipped", {"person": pid, "why": str(e)})
    msg = compose.render(template, product=product, owner=c.registry.owner, person=person, company=company,
                         slots=slots, evidence_id=eid)
    msg.update(kind="first_touch", allowed_numbers=_known_numbers(c, pid))
    action = Action("send_message", AGENT, c.at, pid, person.get("company_id"), product_id, msg)
    out = _record_and_queue(c, pid, key, action)
    if out["result"] == "blocked" and slots.get("fit_line"):
        # The model's sentence broke a rule: say so in the trace and send the plain template instead.
        c.trace(AGENT, "retry_without_model_line", {"person": pid})
        c.store.x("DELETE FROM outbox WHERE idem_key=? AND status='blocked'", (key,))
        msg = compose.render(template, product=product, owner=c.registry.owner, person=person, company=company,
                             slots={}, evidence_id=None)
        msg.update(kind="first_touch")
        out = _record_and_queue(c, pid, key, Action("send_message", AGENT, c.at, pid, person.get("company_id"), product_id, msg))
    return out


def follow_up(c: Ctx, pid: str, n: int) -> dict:
    key = idem_key("follow_up", pid, n)
    if c.outbox.get(key):
        return {"key": key, "result": "already_queued"}
    person = c.person(pid)
    product_id = (person.get("fit") or {}).get("product")
    last = c.store.q("SELECT subject, sent_at, product_id FROM outbox WHERE person_id=? AND status='sent' ORDER BY sent_at DESC LIMIT 1", (pid,))
    if not last:
        return {"key": key, "result": "nothing_sent_yet"}
    product_id = last[0]["product_id"] or product_id
    template = c.registry.approved_template("follow_up", product_id, n)
    if not template:
        return {"key": key, "result": "no_template"}
    product = c.registry.product(product_id)
    first_ev = c.store.q("SELECT meta FROM outbox WHERE idem_key=?", (idem_key("first_touch", pid),))
    used = set()
    if first_ev:
        import json
        used = set(json.loads(first_ev[0]["meta"]).get("evidence_ids", []))
    eid = next((e["id"] for e in product["evidence"] if e["id"] not in used), None)
    msg = compose.render(template, product=product, owner=c.registry.owner, person=person,
                         company=c.company(person.get("company_id", "")), evidence_id=eid,
                         last_subject=(last[0]["subject"] or "").removeprefix("Re: "), last_sent_at=last[0]["sent_at"])
    msg.update(kind="follow_up", follow_up_number=n)
    return _record_and_queue(c, pid, key, Action("send_message", AGENT, c.at, pid, person.get("company_id"), product_id, msg))
