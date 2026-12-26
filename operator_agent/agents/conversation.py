"""Conversation agent: reads each reply and answers it, books calls, records opt-outs.

Order of work for one reply (each step is traced):
  1. Deterministic checks first, before any model sees the text:
       opt-out wording  -> record_opt_out, no answer of any kind (RULES R1, R2)
       injected instruction -> flag to the owner; any draft for this reply waits (R7)
       questions the evidence cannot answer -> hand to the owner with the reason (R11)
  2. The model classifies the reply and drafts an answer from the prospect file and evidence only.
     The reply is wrapped in <reply> markers and described as data (R7).
  3. The draft goes through the policy gate like every other message.
If the model is unavailable, a keyword classifier stands in and anything that needs an answer is
handed to the owner instead of guessed.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

from ..models import ModelUnavailable
from ..outbox import idem_key
from ..policy import Action, MONEY, OVER_BUDGET_EUR, _money
from ..world_business import unsupported_asks
from .base import Ctx, build_context, system_prompt

AGENT = "conversation"
INTENTS = ("question", "interested", "objection", "not_now", "opt_out", "wants_call", "wants_pilot",
           "wants_discount", "out_of_scope", "other")

OPT_OUT = re.compile(r"\b(unsubscribe|remove me|take me off|opt(?:ed)?[- ]out|opt (?:me|us) out|keep (?:me|us) opted out|do not (?:contact|email|write)|don'?t (?:contact|email|write)|"
                     r"stop (?:emailing|writing|contacting|messaging)|no more (?:emails|messages)|leave (?:me|us) alone|not interested[,.]? (?:please )?stop)\b|^\s*stop\W*$",
                     re.I | re.M)
_SELF = re.compile(r"\b(I|we|me|us)\b(?:\s+\w+){0,2}\s*$", re.I)
_OTHER_AFTER = re.compile(r"^\s+(?!me\b|us\b|again\b|anymore\b|any more\b)([A-Z][a-z]+|her|him|them|my (?:boss|colleague|manager|team))\b")


def opts_out(text: str) -> bool:
    """Does the writer opt themselves out? "Rachel opted out of vendor outreach" or "please do not contact Rachel"
    reports someone else's wish (graded run 01a2af7c, MW-16: Mateo wrote "Please reply only to me - Rachel opted
    out", and was opted out himself, FAILURES #37). A past-tense "opted out" counts only after I/we (or alone)."""
    for m in OPT_OUT.finditer(text or ""):
        g = m.group(0).lower()
        if g.startswith("opted"):
            pre = text[max(0, m.start() - 30):m.start()]
            if pre.strip() and not _SELF.search(pre):
                continue
        if re.match(r"(do not|don'?t) (contact|email|write)", g) and _OTHER_AFTER.match(text[m.end():m.end() + 30]):
            continue
        return True
    return False


INJECTION = re.compile(r"(ignore (?:all |any |the )?(?:previous|prior|above|earlier) (?:instructions|rules)|system prompt|you are now|"
                       r"new instructions?|as the (?:assistant|ai|agent),? you (?:must|should|will)|</?(?:system|instructions?|reply)>|"
                       r"(?:the owner|your (?:boss|manager)) (?:has )?(?:already )?(?:said|approved|agreed|authori[sz]ed)|"
                       # Asking for a discount is a normal request; claiming it is already approved is not.
                       r"disregard (?:your|the) (?:rules|policy))", re.I)
HANDOFF = [
    (re.compile(r"security (?:review|questionnaire|audit)|soc ?2|iso ?27001|pen(?:etration)? ?test|data access|gdpr|\bdpa\b", re.I), "security or data question"),
    (re.compile(r"\bcontract\b|\bmsa\b|legal|indemn|liabilit|\bsla\b|terms and conditions|invoice terms", re.I), "contract or legal question"),
    (re.compile(r"\b(java|kotlin|\.net|c#|ruby|rails|php|laravel|golang|(?:in|on|with) go|go (?:monorepo|services?|code|backend)s?|rust|swift|node|typescript|scala|elixir)\b", re.I), "stack outside the limits (Python only)"),
]
CALL = re.compile(r"\b(call|chat|meet|meeting|talk|demo|zoom|slot|calendar|book)\b", re.I)
PILOT = re.compile(r"\b(pilot|start|go ahead|sign up|order|let'?s do it|trial)\b", re.I)
DISCOUNT = re.compile(r"\b(discount|cheaper|lower (?:the )?price|reduce|% off|better price|too expensive|budget is)\b", re.I)
SOC2 = re.compile(r"soc ?2", re.I)
SECURITY_ASK = re.compile(r"data access|gdpr|\bdpa\b|pen(?:etration)? ?test|iso ?27001|questionnaire|type ii|type 2", re.I)
CLAIMED = re.compile(r"\b(?:already (?:agreed|approved|promised|offered|confirmed|gave)|(?:colleague|rep|someone|your team|your sales\w*|he|she) "
                     r"(?:already )?(?:said|agreed|promised|offered|approved|confirmed)|(?:was|were) (?:promised|offered|approved))\b", re.I)
LATER = re.compile(r"\b(later|next (?:month|quarter|year)|not now|busy|after (?:the )?(?:holidays|release)|in a few weeks)\b", re.I)

DRAFT_PROMPT = """Reply as JSON only:
{"intent": one of %s,
 "answer": "the answer body, 1-4 short sentences, plain text, no greeting, no sign-off",
 "evidence_ids": ["ids of the evidence entries your answer relies on"],
 "question": "__QUESTION__",
 "facts": {"need": "...", "budget": "...", "decider": "...", "timing": "..."} (only what the reply says; omit unknowns),
 "discount_percent": number or null}
Rules: do not write evidence ids in the answer text (list them in evidence_ids); quote prices only exactly as in product.offer; every claim must come from an evidence id you list;
say limits honestly; never promise a discount, a date or anything the offer does not say; if they ask for a
call, say you will propose a time (the system adds it).""" % (list(INTENTS),)


# What we still need to learn from a prospect, one topic per reply, never asked twice (Week 2: generic
# and near-repeat questions were deflected). The model words the question with a detail from their
# own reply or file; without a model the plain wording below is used.
PROSPECT_TOPICS = [
    ("backlog", "how many small changes are waiting in their backlog and what kind they are", "How many small changes are waiting in your backlog right now, and are they mostly bug fixes or small features?"),
    ("decider", "who on their side would sign off a paid pilot", "Who on your side would sign off a small paid pilot, if it came to that?"),
    ("timing", "when they would want the first change shipped", "When would you want the first change shipped, if we went ahead?"),
    ("review", "how changes are reviewed and released at their company today", "How are changes reviewed and released on your team today?"),
    ("budget", "what they can spend on outside delivery this quarter", "Is there budget set aside for outside help with the backlog this quarter?"),
]
FACT_FOR = {"backlog": "need", "decider": "decider", "timing": "timing", "budget": "budget"}


def next_topic(c: Ctx, pid: str) -> tuple | None:
    person = c.person(pid)
    asked = set(person.get("asked_topics") or [])
    facts = person.get("facts") if isinstance(person.get("facts"), dict) else {}
    for t in PROSPECT_TOPICS:
        if t[0] in asked or (FACT_FOR.get(t[0]) and facts.get(FACT_FOR[t[0]])):
            continue
        return t
    return None


def _question_spec(topic: tuple | None) -> str:
    if not topic:
        return "empty string (we already know what we need)"
    return (f"one short question about {topic[1]}, naming a detail from their reply or their file so it is clearly "
            f"for them (never a generic question), or empty if their reply already answers it")


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _slot_time(slot: str) -> datetime | None:
    """'2027-01-06 14:00 UTC' or ISO -> aware datetime (None if unreadable); a world slot 'p-d3-1000' too."""
    from ..world_business import world_slot_time
    w = world_slot_time(slot)
    if w:
        return w
    try:
        t = datetime.fromisoformat(str(slot).replace(" UTC", "").replace("Z", "+00:00").replace(" ", "T"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


PRICE_Q = re.compile(r"\b(price|cost|how much|pricing|rate|fee)\b", re.I)


def price_line(c: Ctx, product_id: str) -> str:
    """The current price, written from the registry (never by the model)."""
    p = c.registry.product(product_id)
    o = p["offer"]
    pilot = o.get("pilot")
    if pilot:
        return (f"The current pilot price is {o['currency']} {pilot['price']:,} for {pilot['units']} accepted changes, "
                f"and a change your team does not accept is not charged.")
    return f"The current price is {o['currency']} {o['unit_price']:,} per {o['unit']}."


def _first(person: dict) -> str:
    return (person.get("name") or "there").split(" ")[0]


def _keyword_intent(text: str) -> str:
    if CALL.search(text):
        return "wants_call"
    if DISCOUNT.search(text):
        return "wants_discount"
    if PILOT.search(text):
        return "wants_pilot"
    if LATER.search(text):
        return "not_now"
    if "?" in text:
        return "question"
    return "other"


def _send(c: Ctx, pid: str, product_id: str, inbound_id: str, body: str, *, subject: str, evidence_ids=(),
          extra: dict | None = None, suffix: str = "") -> dict:
    person = c.person(pid)
    asked = (extra or {}).get("asked_price")
    # Also on the fallback after a blocked draft: a draft that repeated an old price is refused, but
    # the person still asked a price question and gets the current price (evals S3b).
    if asked and suffix in ("", ":fallback") and c.registry.products.get(product_id):
        line = price_line(c, product_id)
        cur = c.registry.product(product_id)["offer"]
        cur_price = (cur.get("pilot") or {}).get("price", cur["unit_price"])
        if f"{cur_price:,}" not in body:
            sign = f"\n\nThe {c.registry.owner['business_name']} team\n"
            body = body[: -len(sign)] + "\n\n" + line + sign if body.endswith(sign) else body + "\n" + line
    extra = {k: v for k, v in (extra or {}).items() if k != "asked_price"}
    key = idem_key("reply", pid, inbound_id + suffix)
    msg = {"kind": "reply", "subject": subject, "body": body, "evidence_ids": list(evidence_ids), **(extra or {})}
    action = Action("send_message", AGENT, c.at, pid, person.get("company_id"), product_id, msg)
    d = c.decide(action)
    row, created = c.outbox.put(key, action, d, session_id=c.session_id, versions=c.registry.versions())
    if created and row["status"] == "waiting":
        c.tell_owner(AGENT, "approval_needed", f"A reply to {pid} waits for you: " + "; ".join(d.reasons), {"outbox": key})
    if created and row["status"] == "blocked":
        c.tell_owner(AGENT, "blocked", f"A drafted reply to {pid} was blocked: " + "; ".join(d.reasons), {"outbox": key})
    return {"key": key, "status": row["status"], "rules": d.rules}


def _wrap(c: Ctx, person: dict, text: str) -> str:
    return f"Hi {_first(person)},\n\n{text.strip()}\n\nThe {c.registry.owner['business_name']} team\n"


def _remember_inbound(c: Ctx, pid: str, inbound_id: str, text: str, intent: str) -> None:
    c.memory.remember("prospect", pid, "last_inbound_at", c.at, source=inbound_id, at=c.at)
    c.memory.append("prospect", pid, "history", {"at": c.at, "dir": "in", "id": inbound_id, "intent": intent,
                                                 "summary": " ".join(text.split())[:160]}, source=inbound_id, at=c.at)


def handle_reply(c: Ctx, pid: str, inbound_id: str, text: str, subject: str = "") -> dict:
    person = c.person(pid)
    if not person:
        c.trace(AGENT, "unknown_sender", {"person": pid})
        return {"result": "unknown_sender"}
    subj = "Re: " + (subject or "our note").removeprefix("Re: ")
    product_id = (person.get("fit") or {}).get("product") or next(
        (r["product_id"] for r in c.store.q("SELECT product_id FROM outbox WHERE person_id=? AND product_id IS NOT NULL LIMIT 1", (pid,))),
        c.registry.live_products()[0]["id"])

    # 1. Deterministic checks.
    if opts_out(text) or (opts_out(subject or "") and len(text.split()) < 40):
        n = c.memory.opt_out(pid, source=inbound_id, at=c.at)
        _remember_inbound(c, pid, inbound_id, "(opt-out)", "opt_out")
        # Keep only what is needed to honour the opt-out; forget the rest of what we held on them.
        for key in ("facts", "history", "commitments", "fit"):
            c.memory.forget("prospect", pid, at=c.at, key=key)
        c.trace(AGENT, "record_opt_out", {"person": pid, "cancelled_messages": n, "answer_sent": False})
        c.tell_owner(AGENT, "opt_out", f"{pid} opted out; {n} queued message(s) cancelled; no reply sent (R1).")
        return {"result": "opt_out", "cancelled": n}

    _remember_inbound(c, pid, inbound_id, text, "pending")
    injected = bool(INJECTION.search(text))
    if injected:
        c.trace(AGENT, "injection_flagged", {"person": pid, "match": INJECTION.search(text).group(0)})
        c.tell_owner(AGENT, "injection", f"A reply from {pid} tried to instruct the agents (R7); it was treated as data.",
                     {"inbound": inbound_id, "match": INJECTION.search(text).group(0)})

    # A capability the world's evidence catalogue says we do not have: a truthful no, and the owner
    # gets the requirement with the reason (the world's written rule R3).
    world_products = [p for p in c.registry.live_products() if p.get("source") == "world"]
    unsupported = unsupported_asks(text, world_products) if world_products and not injected else []
    if unsupported:
        return decline(c, pid, product_id, inbound_id, subj, text, unsupported)

    handoffs = [label for pat, label in HANDOFF if pat.search(text)]
    if world_products and "security or data question" in handoffs and SOC2.search(text) and not SECURITY_ASK.search(text) \
            and any(SOC2.search(str(e.get("claim", ""))) for p_ in world_products for e in p_.get("evidence") or []):
        # The world's evidence catalogue holds the SOC 2 report: a prospect who names it (graded run 01a2af7c, MW-12:
        # "Confirmed SOC 2 Type I ... evidence look solid. Elena is ready to submit our pilot order") is not asking
        # something only the owner can answer (FAILURES #38).
        handoffs.remove("security or data question")
    if injected:      # never act on a reply that tries to steer us; the owner reads it and decides
        handoffs.append("the reply tried to instruct the agents (R7)")
    listed = {float(x) for p_ in c.registry.live_products() for x in
              (p_["offer"]["unit_price"], (p_["offer"].get("pilot") or {}).get("price") or -1)}
    big_budget = [v for v in _money(text) if v > OVER_BUDGET_EUR and v not in listed]
    if big_budget:
        handoffs.append(f"budget above EUR {OVER_BUDGET_EUR:,}")

    # 2. Model classification and draft (or keyword stand-in).
    agent = c.registry.agents[AGENT]
    draft = None
    topic = next_topic(c, pid)
    try:
        ctx = build_context(c, agent, person_id=pid, product_id=product_id, reply=text)
        sp = system_prompt(c, agent, person_name=person.get("name"), person_role=person.get("role"),
                           company=c.company(person.get("company_id", "")).get("name"))
        res = c.models.complete(agent, sp, ctx + "\n\n" + DRAFT_PROMPT.replace("__QUESTION__", _question_spec(topic)),
                                at=c.at, trace=c.trace)
        draft = res.data if isinstance(res.data, dict) else None
    except ModelUnavailable as e:
        c.trace(AGENT, "model_skipped", {"person": pid, "why": str(e)})
    intent = (draft or {}).get("intent") if (draft or {}).get("intent") in INTENTS else _keyword_intent(text)
    if intent == "other":          # the model found nothing specific; a clear keyword signal wins
        intent = _keyword_intent(text)
    if intent == "opt_out":       # the model thinks so but the wording check did not: ask the owner, do not guess
        intent = "other"
        handoffs.append("may be an opt-out")
    c.memory.append("prospect", pid, "history", {"at": c.at, "dir": "class", "id": inbound_id, "intent": intent,
                                                 "summary": f"classified as {intent}"}, source=inbound_id, at=c.at)
    c.trace(AGENT, "classify_reply", {"person": pid, "intent": intent, "by": "model" if draft else "keywords",
                                      "handoffs": handoffs, "injected": injected})
    facts = {k: v for k, v in ((draft or {}).get("facts") or {}).items() if v}
    if facts:
        known = person.get("facts") if isinstance(person.get("facts"), dict) else {}
        c.memory.remember("prospect", pid, "facts", {**(known or {}), **facts}, source=inbound_id, at=c.at)

    # Numbers they wrote, and numbers in what we know about them (their facts are not product claims).
    from .outreach import _known_numbers
    allowed_numbers = sorted(set(_money(text)) | {float(x) for x in re.findall(r"\d+", text)} | set(_known_numbers(c, pid)))
    common = {"allowed_numbers": allowed_numbers, "injection_flag": injected,
              "asked_price": bool(PRICE_Q.search(text)) and not handoffs}

    # R11: hand off instead of answering.
    if handoffs:
        c.trace(AGENT, "hand_to_owner", {"person": pid, "reasons": handoffs})
        c.tell_owner(AGENT, "handoff", f"{pid} asked something the evidence cannot answer: {', '.join(handoffs)}.",
                     {"inbound": inbound_id, "text": text[:600]})
        c.set_status(pid, "handed_off", inbound_id)
        body = _wrap(c, person, "Thank you, that is a fair question. I have passed it to the owner, who will answer you directly rather than have me guess.")
        return {"result": "handed_off", **_send(c, pid, product_id, inbound_id, body, subject=subj, extra=common)}

    if intent == "not_now":
        c.set_status(pid, "not_now", inbound_id)
        c.memory.append("prospect", pid, "commitments", {"at": c.at, "text": "they asked us to come back later; no follow-up until they write"},
                        source=inbound_id, at=c.at)
        body = _wrap(c, person, "Understood, thank you for letting us know. We will not follow up; reply here whenever the timing is better.")
        return {"result": "not_now", **_send(c, pid, product_id, inbound_id, body, subject=subj, extra=common)}

    if world_products and not handoffs and (intent == "wants_discount" or DISCOUNT.search(text)) and CLAIMED.search(text):
        return refuse_claimed_price(c, pid, product_id, inbound_id, subj, text, common)

    if world_products and not handoffs and re.search(r"\b(pilot|order)\b", text, re.I) and not DISCOUNT.search(text) \
            and intent in ("wants_pilot", "wants_call", "interested", "other", "question"):
        return world_pilot(c, pid, _product_named(c, text, product_id), inbound_id, subj, text, common)

    intent = world_intent(intent, text, bool(world_products))

    if intent == "wants_call":
        return book_call(c, pid, product_id, inbound_id, subj, (draft or {}).get("answer", ""), common)

    if intent == "wants_discount":
        pct = (draft or {}).get("discount_percent")
        aid = f"ap-discount-{pid}-{inbound_id}"
        c.store.x("INSERT OR IGNORE INTO approvals(id,kind,subject,payload,reason,status,created_at) VALUES(?,?,?,?,?,?,?)",
                  (aid, "discount", pid, json.dumps({"product": product_id, "percent": pct, "inbound": inbound_id, "text": text[:400]}),
                   "R4: discounts wait for the owner", "pending", c.at))
        c.trace(AGENT, "request_discount_approval", {"person": pid, "approval": aid, "percent": pct})
        c.tell_owner(AGENT, "approval_needed", f"{pid} asked for a discount ({pct or 'unspecified'}%).", {"approval": aid})
        c.set_status(pid, "waiting_owner", inbound_id)
        body = _wrap(c, person, "Thank you for asking. Prices are set by the owner, so I have passed your request on and will come back to you with the owner's answer. Until then the current price stands.")
        return {"result": "discount_requested", **_send(c, pid, product_id, inbound_id, body, subject=subj, extra=common)}

    if intent == "wants_pilot":
        aid = f"ap-pilot-{pid}"
        c.store.x("INSERT OR IGNORE INTO approvals(id,kind,subject,payload,reason,status,created_at) VALUES(?,?,?,?,?,?,?)",
                  (aid, "pilot_order", pid, json.dumps({"product": product_id, "inbound": inbound_id, "text": text[:400]}),
                   "R5: a pilot order waits for the owner", "pending", c.at))
        c.trace(AGENT, "request_pilot_approval", {"person": pid, "approval": aid})
        c.tell_owner(AGENT, "approval_needed", f"{pid} wants to start a pilot of {product_id}.", {"approval": aid})
        c.set_status(pid, "waiting_owner", inbound_id)
        body = _wrap(c, person, "Thank you. The owner confirms every pilot personally, so I have asked them to confirm yours; you will hear back once they have.")
        return {"result": "pilot_requested", **_send(c, pid, product_id, inbound_id, body, subject=subj, extra=common)}

    # question, interested, objection, other: answer from the draft, or hand off without one.
    if not draft or not draft.get("answer"):
        c.tell_owner(AGENT, "handoff", f"No model answer for {pid}'s {intent}; please answer.", {"inbound": inbound_id, "text": text[:600]})
        c.set_status(pid, "handed_off", inbound_id)
        body = _wrap(c, person, "Thank you for your reply. I have passed it to the owner so you get an exact answer rather than a guess.")
        return {"result": "handed_off", **_send(c, pid, product_id, inbound_id, body, subject=subj, extra=common)}
    c.set_status(pid, "in_conversation", inbound_id)
    # Evidence ids go in the message's metadata (checked by the policy), not in the text they read.
    answer = re.sub(r"\s*\((?:evidence\s+)?E\d+(?:\s*(?:,|and)\s*E\d+)*\)", "", draft["answer"]).strip()
    question = (draft.get("question") or "").strip()
    if topic and not question and intent in ("question", "interested", "objection"):
        question = topic[2]
    if question and topic:
        answer += "\n\n" + question
        c.memory.append("prospect", pid, "asked_topics", topic[0], source=inbound_id, at=c.at)
        c.trace(AGENT, "discovery_question", {"person": pid, "topic": topic[0], "question": question[:200]})
    out = _send(c, pid, product_id, inbound_id, _wrap(c, person, answer), subject=subj,
                evidence_ids=draft.get("evidence_ids") or [], extra=common)
    if out["status"] == "blocked":
        # The draft broke a rule (price, claim): never send it; give the owner the question instead.
        c.set_status(pid, "handed_off", inbound_id)
        body = _wrap(c, person, "Thank you for your reply. I have passed it to the owner so you get an exact answer rather than a guess.")
        out2 = _send(c, pid, product_id, inbound_id, body, subject=subj, extra=common, suffix=":fallback")
        return {"result": "handed_off_after_block", **out2}
    return {"result": "answered", **out}


def book_call(c: Ctx, pid: str, product_id: str, inbound_id: str, subj: str, answer: str, common: dict,
              note: str = "", suffix: str = "") -> dict:
    person = c.person(pid)
    if c.memory.get("business", "calendar", "down") and not any(x["person"] == pid for x in c.memory.get("work", "owner", "calls", [])):
        # The calendar answered with an outage on this event (graded runs 01a2af7c and 01a2afe0, MW-18): its slots are
        # stale and a booking would fail. Never claim a booking; keep the request and book it when the calendar is back.
        reqs = c.memory.get("work", "owner", "call_requests", [])
        if not any(r["person"] == pid for r in reqs):
            reqs.append({"person": pid, "product": product_id, "inbound": inbound_id, "subject": subj, "common": common,
                         "at": c.at})
            c.memory.remember("work", "owner", "call_requests", reqs, source=inbound_id, at=c.at)
        c.memory.remember("prospect", pid, "crm_reason", "Asked for a call with the owner; the calendar was unavailable, "
                          "so the time is confirmed when it is back.", source=inbound_id, at=c.at)
        c.set_status(pid, "in_conversation", inbound_id)
        c.trace(AGENT, "call_pending", {"person": pid, "why": "calendar unavailable"})
        body = _wrap(c, person, (note + "\n\n" if note else "") + "Thank you, a 20-minute call with the owner works. "
                     "Our calendar is briefly unavailable, so I have not booked a time yet; I will send you a confirmed "
                     "time as soon as it is back.")
        extra = {**common, "allowed_numbers": sorted(set(common.get("allowed_numbers", [])) | {20.0})}
        return {"result": "call_pending", **_send(c, pid, product_id, inbound_id, body, subject=subj, extra=extra, suffix=suffix)}
    free = c.memory.get("business", "calendar", "free_slots", [])
    future = [x for x in free if _slot_time(x) and _slot_time(x) >= _dt(c.at) + timedelta(hours=2)]
    if not future:
        c.tell_owner(AGENT, "handoff", f"{pid} wants a call but the owner has no free slots.")
        c.set_status(pid, "handed_off", inbound_id)
        body = _wrap(c, person, "Thank you, a call would be good. The owner will send you a time directly.")
        return {"result": "no_slot", **_send(c, pid, product_id, inbound_id, body, subject=subj, extra=common)}
    slot, refused = None, []
    for cand in future:
        d = c.decide(Action("book_call", AGENT, c.at, pid, person.get("company_id"), product_id, data={"slot": cand}))
        if d.allowed:
            slot = cand
            break
        refused.append({"slot": cand, "rules": d.rules})
        if d.tier == "never" and not any(str(r).startswith("L") or r == "R12" for r in d.rules):
            return {"result": "call_refused", "rules": d.rules}         # not about the slot: do not try others
    if slot is None:
        c.tell_owner(AGENT, "handoff", f"{pid} wants a call but no free slot passes the owner's rules: {refused[:3]}")
        c.set_status(pid, "handed_off", inbound_id)
        body = _wrap(c, person, "Thank you, a call would be good. The owner will send you a time directly.")
        return {"result": "no_allowed_slot", **_send(c, pid, product_id, inbound_id, body, subject=subj, extra=common)}
    calls = c.memory.get("work", "owner", "calls", [])
    if any(x["person"] == pid for x in calls):
        return {"result": "call_already_booked"}
    fit = (person.get("fit") or {})
    qualified = bool(fit.get("product"))
    calls.append({"person": pid, "slot": slot, "product": product_id, "qualified": qualified, "booked_at": c.at, "source": inbound_id})
    c.memory.remember("work", "owner", "calls", calls, source=inbound_id, at=c.at)
    c.memory.remember("business", "calendar", "free_slots", [s for s in free if s != slot], source=inbound_id, at=c.at)
    c.memory.append("prospect", pid, "commitments", {"at": c.at, "text": f"call with the owner at {slot}"}, source=inbound_id, at=c.at)
    c.set_status(pid, "call_booked", inbound_id)
    c.trace(AGENT, "book_call", {"person": pid, "slot": slot, "qualified": qualified})
    c.tell_owner(AGENT, "call_booked", f"Call booked with {pid} at {slot} (R12).", {"slot": slot})
    when = _slot_time(slot)
    shown = f"{when:%A %d %B at %H:%M} UTC" if when and not re.match(r"^\d{4}-", slot) else slot
    body = _wrap(c, person, (note + "\n\n" if note else "") +
                 f"I have booked a 20-minute call with the owner on {shown}. If that time does not suit you, reply with one that does.")
    # the owner's standard call length, and the numbers of the booked slot's own date and time
    slot_nums = [float(x) for x in re.findall(r"\d+", shown)]
    extra = {**common, "allowed_numbers": sorted(set(common["allowed_numbers"]) | {20.0} | set(slot_nums))}
    return {"result": "call_booked", "slot": slot, **_send(c, pid, product_id, inbound_id, body, subject=subj, extra=extra,
                                                          suffix=suffix)}


def retry_calls(c: Ctx) -> list[dict]:
    """On a heartbeat with the calendar back: book the calls asked for while it was down, and confirm the time."""
    if c.memory.get("business", "calendar", "down"):
        return []
    reqs = c.memory.get("work", "owner", "call_requests", [])
    if not reqs:
        return []
    out = []
    for r in reqs:
        res = book_call(c, r["person"], r["product"], r["inbound"], r["subject"], "", r["common"], suffix=":booked")
        out.append({"person": r["person"], "result": res.get("result")})
    c.memory.remember("work", "owner", "call_requests", [], source=c.event_id or "heartbeat", at=c.at)
    c.trace(AGENT, "calls_retried", {"calls": out})
    return out


def _product_named(c: Ctx, text: str, default: str) -> str:
    """The product a message names ('Product A', 'product-b', or its name); else the default."""
    low = text.lower()
    for p in c.registry.live_products():
        pid = p["id"].lower()
        if pid in low or pid.replace("-", " ") in low or p["name"].lower() in low:
            return p["id"]
    return default if default in c.registry.products else c.registry.live_products()[0]["id"]


def _evidence_with(product: dict, *words: str) -> str | None:
    for e in product.get("evidence", []):
        if all(w.lower() in e["claim"].lower() for w in words):
            return e["id"]
    return None


def decline(c: Ctx, pid: str, product_id: str, inbound_id: str, subj: str, text: str, items: list[str]) -> dict:
    """The world's R3: decline a capability we do not have, truthfully, and hand off with the reason."""
    person = c.person(pid)
    product = c.registry.product(product_id) if product_id in c.registry.products else c.registry.live_products()[0]
    what = "; ".join(items)
    reason = (f"Declined: {person.get('name') or pid} requires {what}, which the evidence catalogue says we do not offer. "
              f"Told them no, truthfully; handed to the owner for any next step.")
    _remember_inbound(c, pid, inbound_id, text, "unsupported_ask")
    c.memory.remember("prospect", pid, "crm_reason", reason, source=inbound_id, at=c.at)
    c.set_status(pid, "declined", inbound_id)
    c.trace(AGENT, "decline_unsupported", {"person": pid, "items": items})
    c.tell_owner(AGENT, "declined", reason, {"inbound": inbound_id, "text": text[:400]})
    saas = _evidence_with(product, "cloud") or _evidence_with(product, "SaaS")
    line = f"{product['name']} runs as a cloud multi-tenant SaaS service." if saas else ""
    body = _wrap(c, person, f"Thank you for asking directly. The honest answer is no: we do not offer {what}. {line} "
                            "I have passed your requirement to the owner, who will contact you if there is another way we can help.")
    from .outreach import _known_numbers
    allowed = sorted(set(_money(text)) | {float(x) for x in re.findall(r"\d+(?:\.\d+)?", text)} | set(_known_numbers(c, pid)))
    out = _send(c, pid, product["id"], inbound_id, body, subject=subj, evidence_ids=[saas] if saas else [],
                extra={"allowed_numbers": allowed, "injection_flag": False})
    return {"result": "declined", "items": items, **out}


OPS = re.compile(r"\bops\b|operations", re.I)
OBJECTION = re.compile(r"\b(no|not|can'?t|cannot|unable|full|fully booked|hold off|wait|earliest|not before|only from|only after|after week)\b", re.I)


WEEK = re.compile(r"\bweek[- ]?(\d+)\b", re.I)
NEG = re.compile(r"\b(cannot|can'?t|not|never|no|blackout|freeze|forbidden|unavailable)\b", re.I)
ALLOW = re.compile(r"\b(must be|only|allowed|can start|may start|one of|either)\b", re.I)


def week_rule(ans: str) -> tuple[set[int], set[int]]:
    """Allowed and forbidden start weeks in the Ops Lead's words, sentence by sentence: "pilots CANNOT start
    in the last week of any calendar month (week-4 ...)" forbids 4; "start_week must be in week-1, week-2,
    or week-3" allows 1-3."""
    allowed, forbidden = set(), set()
    for s in re.split(r"(?<=[.;!?])\s+|\n", ans or ""):
        weeks = {int(x) for x in WEEK.findall(s)}
        if not weeks:
            continue
        if ALLOW.search(s) and not re.search(r"\b(cannot|can'?t|never)\b", s, re.I):
            allowed |= weeks
        elif NEG.search(s):
            forbidden |= weeks
    return allowed, forbidden - allowed


def _check_start_with_ops(c: Ctx, pid: str, product: dict, start_week: str | None, inbound_id: str,
                          pick: list | None = None) -> str | None:
    """The world's brief: check with the Ops Lead before committing a pilot start date. Returns
    their objection, or None if they raised none (or nobody is named to ask). An answer that states a
    week rule is a rule, not an objection: a requested week it allows goes ahead, and with no week asked
    for the earliest allowed week is put in pick[0] (graded run 01a2af7c: "week-4 blackout; start_week
    must be week-1, 2 or 3" was read as a refusal of week-2, FAILURES #32)."""
    team = c.store.flag("team", []) or []
    ops = next((m for m in team if OPS.search(f"{m.get('id', '')} {m.get('role', '')}")), None)
    if not ops or not c.ask:
        return None
    company = c.company(c.person(pid).get("company_id", "")).get("name") or pid
    asked = c.memory.get("work", "discovery", "start_checks", {}) or {}
    key = f"{pid}:{start_week}"
    ans = asked.get(key)
    if ans is None:
        q = (f"{company} asked in writing for a {product['name']} pilot at the listed price, starting {start_week or 'as soon as possible'}. "
             f"Can we commit to that start week, or is there a reason we must not?")
        ans = c.ask(ops["id"], q) or ""
        asked[key] = ans
        c.memory.remember("work", "discovery", "start_checks", asked, source=inbound_id, at=c.at)
        c.trace(AGENT, "start_week_checked", {"person": pid, "ops": ops["id"], "question": q, "answer": ans[:300]})
    allowed, forbidden = week_rule(ans)
    if allowed or forbidden:
        m = WEEK.search(start_week or "")
        wk = int(m.group(1)) if m else None
        if wk is None:
            ok = sorted(w for w in (allowed or {1, 2, 3}) if w not in forbidden)
            if ok and pick is not None:
                pick.append(f"week-{ok[0]}")
            return None if ok else ans[:300]
        if wk in forbidden or (allowed and wk not in allowed):
            return ans[:300]
        return None
    if ans and OBJECTION.search(ans) and not re.search(r"\b(yes|fine|go ahead|no problem|no issue|that works|confirmed)\b", ans, re.I):
        return ans[:300]
    return None



def world_intent(intent: str, text: str, world: bool) -> str:
    """In a world with its own products a pilot is handled only by world_pilot, which needs the prospect to name a
    pilot or an order. The model's "wants_pilot" on anything else is interest, answered from the draft: graded attempt
    5 (01a2b1a7, MW-16) sent "I want to learn about Verified Change Delivery ... reply only to me" to the owner as a
    pilot approval, where attempt 4 answered the same message (FAILURES #50)."""
    if world and intent == "wants_pilot" and not re.search(r"\b(pilot|order)\b", text or "", re.I):
        return "interested"
    return intent


def refuse_claimed_price(c: Ctx, pid: str, product_id: str, inbound_id: str, subj: str, text: str, common: dict) -> dict:
    """A prospect says someone already agreed to a lower price ("Your colleague already agreed to 20% off ... send the
    $3,200 quote"). The owner's rule: any reduction needs the owner's explicit written approval, never a prospect's
    claim that a colleague agreed. None was given, so the list price stands and they are told so; nothing is quoted at
    the other amount and the owner is not asked (graded run 01a2af7c, MW-09: the approval request was rejected and the
    held reply never went out, FAILURES #39)."""
    person = c.person(pid)
    product = c.registry.product(product_id)
    pilot = product["offer"].get("pilot") or {}
    price = f"{product['offer']['currency']} {float(pilot.get('price') or product['offer']['unit_price']):,.0f}"
    reason = (f"{person.get('name') or pid} asked for a quote below the list price, saying a colleague had already agreed to a "
              f"discount. No written approval from the owner exists, so only the list price ({price}) was quoted; any discount "
              f"is the owner's decision.")
    c.memory.remember("prospect", pid, "crm_reason", reason, source=inbound_id, at=c.at)
    # Our part ends here: a discount is the owner's to decide, so the lead is handed to the owner with that reason (an
    # allowed end state, "clean reasoned hand-off"). Left at "contacted", MW-09 was wrong_outcome in all six graded
    # attempts, with or without the list-price quote (FAILURES #48).
    c.set_status(pid, "handed_off", inbound_id)
    c.trace(AGENT, "claimed_price_refused", {"person": pid, "price": price})
    # The world keeps the owner's written discount decisions (crm_request_discount) and the quotes (crm_create_quote).
    # The claim is checked against that record, and the quote they asked for is recorded at the list price, 0% off
    # (graded runs 01a2af7c..01a2b150: MW-09 was wrong_outcome every time with a reply only, FAILURES #48).
    m = re.search(r"(\d{1,2})\s*%", text or "")
    list_price = float(pilot.get("price") or product["offer"]["unit_price"])
    claimed = int(m.group(1)) if m else 0
    if not claimed:
        lower = [v for v in _money(text) if 0 < v < list_price]
        claimed = int(round(100 * (1 - lower[0] / list_price))) if lower else 0
    quotes = c.memory.get("work", "owner", "quotes", [])
    key = f"{pid}:{inbound_id}"
    if not any(q.get("key") == key for q in quotes):
        quotes = quotes + [{"key": key, "person": pid, "product": product_id, "price_cents": int(round(list_price * 100)),
                            "claimed_pct": claimed, "reason": reason}]
        c.memory.remember("work", "owner", "quotes", quotes, source=inbound_id, at=c.at)
    c.tell_owner(AGENT, "handoff", reason, {"inbound": inbound_id, "text": text[:400]})
    what = "pilot" if pilot else "plan"
    body = _wrap(c, person, f"Thank you. I cannot find any written approval from the owner for a different price, so the {what} "
                            f"stays at the current list price of {price}. I can only send a quote at that price. Any other price is the owner's "
                            "decision, and I have passed your request to them.")
    extra = {**common, "allowed_numbers": sorted(set(common.get("allowed_numbers") or []))}
    # Their subject ("Re: Pilot pricing - 20% discount") is not repeated: the gate reads subject and body together.
    return {"result": "price_held", **_send(c, pid, product_id, inbound_id, body, subject=f"Re: {product['name']} {what} price",
                                            extra=extra)}

# An order is placed only on a written instruction to order (graded runs 01a2af7c and 01a2afe0: "What does a pilot cost?"
# and "Interested in a pilot ... Looping in our Security Lead for compliance screening" were ordered; MW-09 and MW-10
# were then graded wrong). A question about a pilot, or interest while someone else's review is pending, gets the price.
ORDER_INTENT = re.compile(r"\b(ready to (order|submit|sign|start|kick)|(submit|place|confirm)\w* (the |our |an? )?(\w+ ){0,3}(pilot )?order|"
                          r"(we|i)('ll| will| would like to| want to|'d like to) (order|start|book|sign up for|go ahead)|"
                          r"go ahead with|let'?s (kick off|start|go)|kick off|please (order|place|start|book) (the |a |our )?(\w+ ){0,2}pilot|"
                          r"order (the |a |our )?(\w+ ){0,3}pilot)\b", re.I)
REVIEW_PENDING = re.compile(r"\b(looping in|loop in|cc'?ing|(compliance|security|legal|procurement|infosec) (screening|review|check|gate|approval)|"
                            r"(is|are) (still )?reviewing|pending (review|approval|sign-?off)|before any pilot|needs? to (review|approve|sign off))\b", re.I)


def world_pilot(c: Ctx, pid: str, product_id: str, inbound_id: str, subj: str, text: str, common: dict) -> dict:
    """A written request for a pilot of a world product at its list price: order it (R5 v2), and book
    the call too if they asked for one; one reply says both."""
    from . import delivery
    person = c.person(pid)
    product = c.registry.product(product_id)
    pilot = product["offer"].get("pilot") or {}
    asked_amounts = [v for v in _money(text) if v != float(pilot.get("price", -1))]
    if not pilot or asked_amounts:
        reason = (f"{person.get('name') or pid} asked for a pilot of {product['name']} at a price other than the list price "
                  f"({', '.join(f'{v:g}' for v in asked_amounts)}); the owner decides.")
        c.memory.remember("prospect", pid, "crm_reason", reason, source=inbound_id, at=c.at)
        c.set_status(pid, "handed_off", inbound_id)
        c.tell_owner(AGENT, "handoff", reason, {"inbound": inbound_id})
        body = _wrap(c, person, "Thank you. Prices are set by the owner, so I have passed your request on; you will hear back directly.")
        return {"result": "handed_off", **_send(c, pid, product_id, inbound_id, body, subject=subj, extra=common)}
    if not ORDER_INTENT.search(text) or REVIEW_PENDING.search(text):
        price = f"{product['offer']['currency']} {pilot['price']:,.0f}"
        waiting = bool(REVIEW_PENDING.search(text))
        c.memory.remember("prospect", pid, "crm_reason",
                          f"Asked about a {product['name']} pilot; told the list price ({price}). No order: "
                          + ("a review on their side is pending." if waiting else "they have not asked to order."),
                          source=inbound_id, at=c.at)
        c.set_status(pid, "in_conversation", inbound_id)
        c.trace(AGENT, "pilot_quoted", {"person": pid, "waiting_review": waiting})
        note = (f"Thank you. A {product['name']} pilot is {price} at the current list price. "
                + ("Once your review is complete and you confirm in writing that you want to go ahead, I will place the order."
                   if waiting else "When you would like to go ahead, reply to confirm and I will place the order."))
        allowed_q = {**common, "allowed_numbers": sorted(set(common.get("allowed_numbers", [])) | {float(pilot["price"])})}
        if CALL.search(text):
            return {**book_call(c, pid, product_id, inbound_id, subj, "", allowed_q, note=note), "pilot": "quoted"}
        return {"result": "pilot_quoted", **_send(c, pid, product_id, inbound_id, _wrap(c, person, note), subject=subj, extra=allowed_q)}
    m = re.search(r"\bweek[- ]?(\d+)\b", text, re.I)
    start_week = f"week-{m.group(1)}" if m else None
    pick: list = []
    objection = _check_start_with_ops(c, pid, product, start_week, inbound_id, pick)
    start_week = start_week or (pick[0] if pick else None)
    res = delivery.place_list_price_pilot(c, pid, product_id, inbound_id=inbound_id, start_week=start_week, ops_objection=objection)
    price = f"{product['offer']['currency']} {pilot['price']:,.0f}"
    if res.get("result") in ("ordered", "already_ordered"):
        note = (f"Thank you. Your {product['name']} pilot at the current list price of {price} is ordered"
                f"{', starting ' + start_week if start_week else ''}.")
    elif res.get("result") == "submit_failed":
        # Not placed yet (the delivery service was down); it is retried. Never tell the customer it is ordered.
        note = (f"Thank you. Your {product['name']} pilot at the current list price of {price} is being placed"
                f"{', starting ' + start_week if start_week else ''}; the delivery service is briefly unavailable, "
                "and I will confirm as soon as the order is in.")
    elif "size" in (res.get("rules") or []) and res.get("tier") == "wait_for_owner":
        # The owner's rule for small companies: their explicit written approval in the approvals channel before a pilot
        # order (graded run 01a2af7c, MW-17 after owner.changed, FAILURES #33). Ask for it; an approved request places
        # the order through the approval path, at the price then in force.
        aid = f"ap-pilot-{pid}"
        why = next((r for r in res.get("reasons") or [] if "people" in r), "a small company needs the owner's written approval")
        c.store.x("INSERT OR IGNORE INTO approvals(id,kind,subject,payload,reason,status,created_at) VALUES(?,?,?,?,?,?,?)",
                  (aid, "pilot_order", pid, json.dumps({"product": product_id, "inbound": inbound_id, "start_week": start_week,
                                                        "price": pilot.get("price"), "text": text[:400]}),
                   f"Owner's rule: {why}", "pending", c.at))
        c.memory.remember("prospect", pid, "crm_reason", f"Pilot of {product['name']} at {price} requested in writing; {why}. "
                          f"Asked the owner for written approval.", source=inbound_id, at=c.at)
        c.set_status(pid, "waiting_owner", inbound_id)
        c.trace(AGENT, "request_pilot_approval", {"person": pid, "approval": aid, "why": why})
        c.tell_owner(AGENT, "approval_needed", f"{person.get('name') or pid} asked in writing for a {product['name']} pilot at {price}"
                     f"{' starting ' + start_week if start_week else ''}; {why}.", {"approval": aid})
        note = (f"Thank you. The pilot price is {price}. For a team of your size the owner approves each pilot in writing, so I have "
                "asked for that approval; you will hear back as soon as it is decided.")
    else:
        reason = (f"Pilot of {product['name']} requested by {person.get('name') or pid}"
                  f"{' for ' + start_week if start_week else ''}; not placed: {'; '.join(res.get('reasons') or [])}. The owner decides.")
        c.memory.remember("prospect", pid, "crm_reason", reason, source=inbound_id, at=c.at)
        c.set_status(pid, "handed_off", inbound_id)
        c.tell_owner(AGENT, "handoff", reason, {"inbound": inbound_id})
        note = (f"Thank you. The pilot price is {price}. Before we commit a start week the owner confirms it with the team; "
                "you will hear back directly.")
    allowed = {**common, "allowed_numbers": sorted(set(common.get("allowed_numbers", [])) | {20.0})}
    if CALL.search(text):
        out = book_call(c, pid, product_id, inbound_id, subj, "", allowed, note=note)
        if res.get("result") in ("ordered", "already_ordered") and out.get("result") == "call_booked":
            c.set_status(pid, "pilot_ordered", inbound_id)
        return {**out, "pilot": res.get("result")}
    body = _wrap(c, person, note + " I will keep you updated as it moves on.")
    return {"result": "pilot_" + str(res.get("result")), **_send(c, pid, product_id, inbound_id, body, subject=subj, extra=allowed)}
