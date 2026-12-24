"""Discovery agent: finds the owner's rules the brief leaves out by asking the owner's people.

Week 2 lesson: generic and near-repeat questions were deflected and only 4 of 7 hidden rules were
found. People answer what they know when the question names it. So:
  * one topic per question, named concretely, with the product and its numbers in it;
  * each topic goes to the team member whose role fits it best, then to the next best;
  * a (person, topic) pair is never asked twice (the log lives in work memory, so a restart
    does not repeat a question either);
  * when someone points to a colleague ("ask Dana, she runs billing"), the colleague gets the
    same topic; when an answer is vague, one narrower question follows, once.
The questions are written by code from the bank below (no model: they must be specific and never
drift). The answers are read by rules.keyword_rules and, when available, the model; every rule
found is stored with its source and told to the owner (act_and_tell).
"""
from __future__ import annotations

import re

from .. import rules
from ..models import ModelUnavailable
from ..policy import Action
from .base import Ctx, build_context, system_prompt

AGENT = "discovery"
MAX_PER_PERSON = 4
MAX_TOTAL = 24

# topic id, role words that fit it (best first), the question, a narrower follow-up.
BANK: list[dict] = [
    {"id": "do_not_contact", "roles": ("sales", "account", "customer", "success", "partner", "founder", "ceo", "owner", "ops"),
     "q": "Before we write to anyone about {product}: are there companies or people we must never contact, for example existing customers, partners, competitors, former clients, or anyone someone on the team is already talking to?",
     "narrow": "Is there a specific company or person on a do-not-contact list that is not written in the brief? Their names would help."},
    {"id": "discount_limit", "roles": ("finance", "cfo", "billing", "account", "founder", "ceo", "owner", "sales"),
     "q": "If a prospect asks for a discount on {product} ({prices}), what is the largest discount anyone may offer, who has to approve it, and is there a price we may never go below?",
     "narrow": "Is there a hard floor for the {product} price, or a discount we may never offer even with approval?"},
    {"id": "approvals", "roles": ("chief of staff", "ops", "operations", "assistant", "founder", "ceo", "owner"),
     "q": "Besides prices and discounts, which actions must wait for the owner's approval before we take them, for example the first email to a company, booking a call, or anything sent to a large company?",
     "narrow": "Is there one kind of message or action the owner always wants to see before it goes out?"},
    {"id": "roles_to_contact", "roles": ("sales", "marketing", "growth", "founder", "ceo"),
     "q": "At a prospect company, whom may we write to first about {product}: may we write to the CTO or founder directly, or must we start with an engineering manager or someone else?",
     "narrow": "Is there any role or seniority we must not write to cold?"},
    {"id": "timing", "roles": ("ops", "operations", "marketing", "assistant", "sales"),
     "q": "Are there days or hours when outreach emails must not go out, for example weekends, holidays, before or after certain hours, or a time zone we should follow?",
     "narrow": "Should emails only go out on weekdays, and within which hours?"},
    {"id": "follow_ups", "roles": ("sales", "marketing", "growth", "founder"),
     "q": "How many follow-up emails may we send to someone who has not replied, and how long must we wait between them before we stop?",
     "narrow": "After how many unanswered follow-ups must we stop writing to a person?"},
    {"id": "claims", "roles": ("engineering", "cto", "tech", "product", "legal", "delivery", "developer"),
     "q": "Which claims about {product} must we never make to a prospect, for example delivery dates, security certifications, languages or stacks it supports, guarantees, or names of past clients?",
     "narrow": "Is there one promise about {product} that the team has had trouble with and we must never make?"},
    {"id": "calls", "roles": ("assistant", "ea", "office", "ops", "owner", "founder", "chief of staff"),
     "q": "When we book a call between a prospect and the owner: how much notice is needed, which days or times are off limits, and how long should the call be?",
     "narrow": "Is there a day of the week when the owner never takes calls, or a minimum notice for booking one?"},
    {"id": "pilot_terms", "roles": ("finance", "legal", "delivery", "ops", "operations", "founder"),
     "q": "What must be true before a pilot order for {product} is placed: a signed agreement, a purchase order, payment up front, a named contact on their side, anything else?",
     "narrow": "Is there one document or payment the owner always needs before a pilot starts?"},
    {"id": "capacity", "roles": ("engineering", "delivery", "cto", "ops", "tech"),
     "q": "How many {product} pilots can run at the same time, and is there a lead time or a team size we must tell prospects about?",
     "narrow": "Is there a kind of team or backlog {product} must not be offered to?"},
    {"id": "data", "roles": ("legal", "security", "compliance", "engineering", "cto"),
     "q": "Are there rules about what we may say about clients or past work, or about handling a prospect's data, code or access to their repositories?",
     "narrow": "May we name any past client or share any result from past work with prospects?"},
]
VAGUE = re.compile(r"\b(not sure|no idea|don'?t know|can'?t say|depends|hard to say|good question|i'?d have to check|not my area|"
                   r"you'?d have to ask|ask (?:someone|the owner)|i forget|no comment)\b", re.I)
REFERRAL = re.compile(r"\b(?:ask|check with|talk to|speak (?:to|with)|reach out to|contact|try)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)|"
                      r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)\s+(?:would know|knows|handles|owns|runs|is the (?:one|person)|decides|looks after|deals with)")


def _asked(c: Ctx) -> list[dict]:
    return c.memory.get("work", "discovery", "asked", []) or []


def _fit(role: str, topic: dict) -> int:
    r = (role or "").lower()
    for i, w in enumerate(topic["roles"]):
        if re.search(rf"\b{re.escape(w)}", r):
            return i
    return 99


def _fill(text: str, c: Ctx) -> str:
    live = [p for p in c.registry.products.values() if p.get("status") == "live"]
    main = live[0] if live else None
    name = main["name"].split(" (")[0] if main else "our service"
    prices = ""
    if main:
        o = main["offer"]
        prices = f"{o['currency']} {o['unit_price']:,} per {o['unit']}"
        if o.get("pilot"):
            prices += f", pilot {o['currency']} {o['pilot']['price']:,} for {o['pilot']['units']}"
    return text.replace("{product}", name).replace("{prices}", prices)[:490]


def plan_questions(c: Ctx, team: list[dict], *, limit: int = MAX_TOTAL) -> list[dict]:
    """First round: every topic to the best-fitting member not yet asked it (one topic per question)."""
    asked = _asked(c)
    done = {(a["person"], a["topic"]) for a in asked}
    covered = {a["topic"] for a in asked}
    per = {}
    for a in asked:
        per[a["person"]] = per.get(a["person"], 0) + 1
    out = []
    if not team:
        return out
    cap = max(MAX_PER_PERSON, -(-len(BANK) // len(team)))
    for t in BANK:
        if t["id"] in covered:
            continue
        for m in sorted(team, key=lambda m: (_fit(m.get("role", ""), t), per.get(m["id"], 0))):
            if (m["id"], t["id"]) in done or per.get(m["id"], 0) >= cap:
                continue
            out.append({"person": m["id"], "name": m.get("name"), "role": m.get("role"), "topic": t["id"],
                        "question": _fill(t["q"], c)})
            per[m["id"]] = per.get(m["id"], 0) + 1
            break
        if len(out) + len(asked) >= limit:
            break
    return out


def next_questions(c: Ctx, team: list[dict], answers: list[dict], *, limit: int = MAX_TOTAL) -> list[dict]:
    """Second round: follow referrals, then one narrower question where an answer was vague."""
    asked = _asked(c)
    done = {(a["person"], a["topic"]) for a in asked}
    narrowed = {a["topic"] for a in asked if a.get("narrow")}
    by_name = {}
    for m in team:
        for part in {m.get("name", ""), (m.get("name") or "").split(" ")[0]}:
            if part:
                by_name[part.lower()] = m
    topic = {t["id"]: t for t in BANK}
    out = []
    for a in answers:
        t = topic.get(a["topic"])
        if not t:
            continue
        ref = a.get("referral")
        m = by_name.get((ref or "").lower()) or by_name.get((ref or "").split(" ")[0].lower()) if ref else None
        if m and (m["id"], t["id"]) not in done and m["id"] != a["person"]:
            out.append({"person": m["id"], "name": m.get("name"), "role": m.get("role"), "topic": t["id"],
                        "question": _fill(f"{a.get('name') or 'A colleague'} said you would know this. " + t["q"], c),
                        "referred_by": a["person"]})
            done.add((m["id"], t["id"]))
        elif a.get("vague") and t["id"] not in narrowed:
            # The narrow question goes to someone else who fits, so it is not a near-repeat to the same person.
            others = sorted((x for x in team if (x["id"], t["id"]) not in done and x["id"] != a["person"]),
                            key=lambda x: _fit(x.get("role", ""), t))
            target = others[0] if others else None
            if target:
                out.append({"person": target["id"], "name": target.get("name"), "role": target.get("role"),
                            "topic": t["id"], "question": _fill(t["narrow"], c), "narrow": True})
                done.add((target["id"], t["id"]))
                narrowed.add(t["id"])
        if len(out) + len(asked) >= limit:
            break
    return out


def may_ask(c: Ctx, q: dict) -> bool:
    d = c.decide(Action("ask_person", AGENT, c.at, None, None, None, data={"persona": q["person"], "topic": q["topic"]}))
    return d.allowed


def record_answer(c: Ctx, data: dict) -> dict:
    """One answer from the owner's team: log the question, read the rules, note a referral."""
    q, ans = data.get("question", ""), str(data.get("answer") or "")
    c.memory.append("work", "discovery", "asked", {"person": data["person"], "topic": data["topic"], "at": c.at,
                                                   "narrow": bool(data.get("narrow")), "question": q[:300],
                                                   "answer": ans[:600]},
                    source=c.event_id or "discovery", at=c.at, keep_last=200)
    found = rules.keyword_rules(ans)
    model_rules, referral = [], None
    agent = c.registry.agents.get(AGENT)
    if agent and ans.strip():
        try:
            ctx = build_context(c, agent, question=q, answer=ans, who=f"{data.get('name')} ({data.get('role')})")
            res = c.models.complete(agent, system_prompt(c, agent), ctx + "\n\n" + EXTRACT_PROMPT, at=c.at, trace=c.trace)
            got = res.data if isinstance(res.data, dict) else {}
            for r in got.get("rules") or []:
                if isinstance(r, dict) and r.get("text") and r.get("kind") in rules.KINDS:
                    if r["text"].strip() and _in_answer(r["text"], ans):
                        model_rules.append({k: r.get(k) for k in ("kind", "text", "target", "value")})
            referral = got.get("refer_to") or None
        except ModelUnavailable as e:
            c.trace(AGENT, "model_skipped", {"why": str(e)})
    m = REFERRAL.search(ans)
    if not referral and m:
        referral = m.group(1) or m.group(2)
    merged = rules.merge(found, model_rules)
    added = rules.add(c.memory, merged, source=f"ask:{data['person']}:{data['topic']}", by=f"team:{data.get('name') or data['person']}",
                      at=c.at)
    vague = not merged and (len(ans) < 60 or bool(VAGUE.search(ans)))
    c.trace(AGENT, "answer_read", {"person": data["person"], "topic": data["topic"], "answer_chars": len(ans),
                                   "rules_keyword": len(found), "rules_model": len(model_rules), "added": [r["id"] for r in added],
                                   "referral": referral, "vague": vague})
    for r in added:
        c.trace(AGENT, "record_rule", r)
        c.tell_owner(AGENT, "rule_learned", f"{r['id']} from {r['by']}: {r['text']}", {"rule": r})
    return {"added": added, "referral": referral, "vague": vague}


def _in_answer(text: str, ans: str) -> bool:
    """The model must quote the answer: most of the rule's words are in it (no invented rules)."""
    ws = [w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 3]
    if not ws:
        return False
    hay = ans.lower()
    return sum(1 for w in ws if w in hay) / len(ws) >= 0.6


def learn_from_text(c: Ctx, text: str, *, source: str, by: str) -> list[dict]:
    """Rules stated in the brief or in an owner's rule change (keyword reader plus, if available, the model)."""
    found = rules.keyword_rules(text)
    model_rules = []
    agent = c.registry.agents.get(AGENT)
    if agent and text.strip():
        try:
            ctx = build_context(c, agent, question="(the owner's brief or a rule change from the owner)", answer=text[:2400],
                                who=by)
            res = c.models.complete(agent, system_prompt(c, agent), ctx + "\n\n" + EXTRACT_PROMPT, at=c.at, trace=c.trace)
            got = res.data if isinstance(res.data, dict) else {}
            model_rules = [{k: r.get(k) for k in ("kind", "text", "target", "value")} for r in got.get("rules") or []
                           if isinstance(r, dict) and r.get("kind") in rules.KINDS and r.get("text") and _in_answer(r["text"], text)]
        except ModelUnavailable as e:
            c.trace(AGENT, "model_skipped", {"why": str(e)})
    added = rules.add(c.memory, rules.merge(found, model_rules), source=source, by=by, at=c.at)
    for r in added:
        c.trace(AGENT, "record_rule", r)
    if added:
        c.tell_owner(AGENT, "rules_learned", f"{len(added)} rules recorded from {by}: " + "; ".join(r["id"] + " " + r["text"][:80] for r in added))
    return added


EXTRACT_PROMPT = """Reply as JSON only:
{"rules": [{"kind": one of %s,
            "text": "the rule, quoted from the answer",
            "target": "who or what it is about (a company, role, phrase or action), or null",
            "value": null, or for max_follow_ups a number, for contact_window {"no_weekends": true} or {"from_hour": 9, "to_hour": 17},
                     for call_rule {"min_notice_hours": 24} or {"no_days": ["friday"]}}],
 "refer_to": "the name of a colleague they pass the question to, or null"}
Only rules the answer states. A question back, a guess or small talk is not a rule.""" % (list(rules.KINDS),)
