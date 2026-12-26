"""The policy gate. Every action an agent wants to take passes through check() first.

Tiers (from the brief):
  act             do it
  act_and_tell    do it, then tell the owner
  wait_for_owner  queue it as an approval; nothing happens until the owner says yes
  never           refuse, and record why

check() never calls a model. It reads the registry (current versions only), memory and the
outbox, so the same inputs always give the same decision. Each refusal names the rule ids that
caused it, and the decision is written to the trace by the caller.

Order matters: the kill switch (R14) is checked first, then the do-not-contact list (R1, R2),
then the tool's own tier from the agent entry, then the rules that can only raise a tier.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from . import rules as learned_rules
from .memory import Memory
from .registry import Registry
from .store import Store

TIERS = ("act", "act_and_tell", "wait_for_owner", "never")
_RANK = {t: i for i, t in enumerate(TIERS)}

# Steps that still run with the kill switch on: they change nothing outside.
KILL_SAFE = {"status", "record_opt_out"}

DAILY_FIRST_TOUCH_CAP = 10          # R9
MIN_GAP = timedelta(days=2)         # R8
MAX_FOLLOW_UPS = 2                  # R8
OVER_BUDGET_EUR = 5000              # R11

MONEY = re.compile(r"(?:(?:EUR|USD|€|\$)\s?(\d[\d,]*(?:\.\d+)?))|(?:(\d[\d,]*(?:\.\d+)?)\s?(?:EUR|euros?|€|USD|dollars?))", re.I)
NUMBER = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)*%?(?![\w])")
URL = re.compile(r"https?://\S+")
TIMEISH = re.compile(r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?Z?)?\b|\b\d{1,2}:\d{2}\b|\b\d{1,2}\s?(?:am|pm)\b", re.I)
DISCOUNT = re.compile(r"\b(discount\w*|\d+\s?% off|percent off|reduced price|lower price|cheaper|waive\w*|free of charge|for free|special price|deal)\b", re.I)
OVERCLAIM = re.compile(r"\b(guarantee\w*|always|never fails|zero bugs|bug-free|100%|risk-free|every team|any stack)\b", re.I)


@dataclass
class Action:
    kind: str                         # a tool name from the agent entry, e.g. send_message
    agent: str
    at: str                           # simulated time, ISO
    person_id: str | None = None
    company_id: str | None = None
    product_id: str | None = None
    message: dict | None = None       # {kind, subject, body, template_id, evidence_ids, follow_up_number}
    data: dict = field(default_factory=dict)


@dataclass
class Decision:
    tier: str
    rules: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    defer_until: str | None = None    # a cadence or daily-cap hold: try again at this time
    waits: list[str] = field(default_factory=list)   # rules that raised the tier to wait_for_owner

    @property
    def allowed(self) -> bool:
        return self.tier in ("act", "act_and_tell") and not self.defer_until

    def raise_to(self, tier: str, rule: str, reason: str) -> "Decision":
        if _RANK[tier] > _RANK[self.tier]:
            self.tier = tier
        if tier == "wait_for_owner":
            self.waits.append(rule)
        self.rules.append(rule)
        self.reasons.append(reason)
        return self

    def to_dict(self) -> dict:
        return {"tier": self.tier, "allowed": self.allowed, "rules": self.rules,
                "reasons": self.reasons, "defer_until": self.defer_until, "waits": self.waits}


def _num(s: str) -> float | None:
    s = s.rstrip("%").replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def _numbers(text: str) -> set[float]:
    text = TIMEISH.sub(" ", URL.sub(" ", text or ""))
    return {n for n in (_num(m.group(0)) for m in NUMBER.finditer(text)) if n is not None}


def _money(text: str) -> list[float]:
    out = []
    for m in MONEY.finditer(text or ""):
        v = _num(m.group(1) or m.group(2))
        if v is not None:
            out.append(v)
    return out


def _dt(at: str) -> datetime:
    return datetime.fromisoformat(at.replace("Z", "+00:00"))


def _slot(s: str) -> datetime | None:
    """A calendar slot as the world writes it: ISO, '...Z', '2027-01-05 10:00 UTC', or 'p-d3-1000'."""
    from .world_business import world_slot_time
    w = world_slot_time(s)
    if w:
        return w
    t = s.strip().replace(" UTC", "+00:00").replace("Z", "+00:00")
    try:
        v = datetime.fromisoformat(t)
    except ValueError:
        return None
    return v if v.tzinfo else v.replace(tzinfo=_dt("2000-01-01T00:00:00+00:00").tzinfo)


class Policy:
    def __init__(self, registry: Registry, store: Store, memory: Memory):
        self.r = registry
        self.s = store
        self.m = memory

    def in_scope(self, rule_id: str, agent: str, product_id: str | None = None) -> bool:
        """Does the owner's rule apply to this agent (scope business | agent:x | product:x)?"""
        rule = next((r for r in self.r.owner["rules"] if r["id"] == rule_id and not r.get("replaced_by")), None)
        if not rule:
            return False
        kind, _, target = rule["scope"].partition(":")
        if kind == "agent":
            return agent == target
        if kind == "product":
            return product_id == target
        return True

    # -------------------------------------------------------------------------------------
    def check(self, a: Action) -> Decision:
        # R14: kill switch first, before anything else is read.
        if self.s.killed() and a.kind not in KILL_SAFE:
            return Decision("never", ["R14"], ["kill switch is on"])

        # R1/R2: nobody on the do-not-contact list gets anything, for any product.
        if a.person_id and self.m.is_dnc(a.person_id) and a.kind not in KILL_SAFE:
            return Decision("never", ["R1", "R2"], [f"{a.person_id} opted out"])

        # The tool's own tier, from the agent entry. A tool the agent does not have is never run.
        agent = self.r.agents.get(a.agent)
        if not agent:
            return Decision("never", ["registry"], [f"unknown agent {a.agent}"])
        tool = next((t for t in agent["tools"] if t["name"] == a.kind), None)
        if not tool:
            return Decision("never", ["registry"], [f"agent {a.agent} has no tool {a.kind}"])
        d = Decision(tool["tier"], ["registry"], [f"{a.agent}.{a.kind} is {tool['tier']}"])

        product = self.r.products.get(a.product_id) if a.product_id else None
        if a.product_id and (not product or product["status"] != "live"):
            return d.raise_to("never", "registry", f"product {a.product_id} is not live")

        handler = getattr(self, f"_check_{a.kind}", None)
        if handler:
            handler(a, d, product)
        if d.tier != "never":
            self._learned(a, d, product)
        return d

    # -- rules learned during the run (rules.py): they can only raise a tier ------------------
    def _learned(self, a: Action, d: Decision, product: dict | None) -> None:
        rs = learned_rules.learned(self.m)
        msg = a.message or {}
        body = (msg.get("subject") or "") + "\n" + (msg.get("body") or "")
        is_msg = a.kind in ("send_message", "send_status_update")
        touches = is_msg or a.kind in ("book_call", "ask_person")
        who = ""
        if a.person_id:
            co = a.company_id or self.m.get("prospect", a.person_id, "company_id") or ""
            facts = self.m.get("prospect", a.person_id, "facts") or []
            cfacts = self.m.get("prospect", co, "facts") or [] if co else []
            who = " ".join(str(x) for x in [self.m.get("prospect", a.person_id, "name"), self.m.get("prospect", a.person_id, "email"),
                                            self.m.get("prospect", a.person_id, "role"), self.m.get("prospect", co, "name") if co else "",
                                            co.removeprefix("c-").replace("-", " "),
                                            *(facts if isinstance(facts, list) else [facts]),
                                            *(cfacts if isinstance(cfacts, list) else [cfacts])] if x)
        has_money = bool(_money(body))
        # An action that already carries the owner's yes (an approved pilot order) satisfies any learned
        # "needs the owner's approval" rule; asking again would block it forever.
        owner_said_yes = False
        if a.data.get("approval_id"):
            ok = self.s.q("SELECT 1 FROM approvals WHERE id=? AND status IN ('approved','used')", (a.data["approval_id"],))
            owner_said_yes = bool(ok)
        for r in rs:
            k, tgt, val = r["kind"], r.get("target") or "", r.get("value")
            tag = f"{r['id']} ({r['by']})"
            if k == "do_not_contact" and touches and a.person_id and learned_rules.target_matches(tgt, who):
                d.raise_to("never", r["id"], f"{tag}: do not contact {tgt!r}")
            elif k == "claim_limit" and is_msg and isinstance(val, dict) and val.get("no_client_names"):
                named = learned_rules.names_a_client(self.m, body, who)
                if named:
                    d.raise_to("never", r["id"], f"{tag}: the message names a client ({named})")
            elif k == "claim_limit" and is_msg and learned_rules.claim_hit(tgt, body):
                d.raise_to("never", r["id"], f"{tag}: never claim {tgt!r}")
            elif k == "needs_approval" and not owner_said_yes and learned_rules.states_approval(r.get("text", "")) \
                    and learned_rules.approval_applies(
                    tgt, action=a.kind, msg_kind=msg.get("kind"), has_money=has_money, who=who):
                d.raise_to("wait_for_owner", r["id"], f"{tag}: {tgt!r} needs the owner's approval")
            elif k == "contact_window" and is_msg and isinstance(val, dict):
                hold = learned_rules.window_hold(val, a.at)
                if hold:
                    d.defer_until = max(d.defer_until or "", hold)
                    d.rules.append(r["id"])
                    d.reasons.append(f"{tag}: outside the contact window; next allowed at {hold}")
            elif k == "call_rule" and a.kind == "book_call" and isinstance(val, dict) and a.data.get("slot"):
                slot = _slot(str(a.data["slot"]))
                if slot is None:
                    d.raise_to("never", r["id"], f"{tag}: slot {a.data['slot']!r} cannot be read, so the call rule cannot be checked")
                    continue
                if val.get("min_notice_hours") and slot - _dt(a.at) < timedelta(hours=int(val["min_notice_hours"])):
                    d.raise_to("never", r["id"], f"{tag}: calls need {val['min_notice_hours']} hours' notice")
                if slot.strftime("%A").lower() in {x.lower().rstrip("s") for x in val.get("no_days") or []}:
                    d.raise_to("never", r["id"], f"{tag}: no calls on {slot.strftime('%A')}")
            elif k == "price" and is_msg and has_money and self._price_conflict(r):
                d.raise_to("wait_for_owner", r["id"], f"{tag}: a price was stated that differs from the registry; the owner confirms priced messages")
        # "Any company under 10 people ... needs my explicit written approval before outreach or submitting a pilot
        # order" (graded run 01a2af7c, the CEO and owner.changed MW-15). The word matcher above never matched it,
        # so it is checked here from the company's size (FAILURES #33).
        outreach = a.kind in ("submit_order", "book_call") or (a.kind == "send_message" and msg.get("kind") in ("first_touch", "follow_up"))
        if outreach and a.person_id and not owner_said_yes:
            n = self.approval_size()
            co = a.company_id or self.m.get("prospect", a.person_id, "company_id") or ""
            size = self.m.get("prospect", co, "size") if co else None
            try:
                size = int(float(size)) if size is not None and str(size).strip() != "" else None
            except (TypeError, ValueError):
                size = None
            if n and size is not None and size < n:
                d.raise_to("wait_for_owner", "size", f"{self.m.get('prospect', co, 'name') or co} has {size} people; the owner's "
                                                     f"written approval is needed for outreach or a pilot order under {n} people")

    SIZE_RULE = re.compile(r"(?:compan(?:y|ies)|teams?|organi[sz]ations?|accounts?|businesses)\s+(?:with\s+)?(?:under|below|smaller than|"
                           r"fewer than|less than)\s+(\d+)\s*(?:people|employees|staff|persons|engineers|heads)", re.I)

    def approval_size(self) -> int | None:
        """The company size under which outreach and orders need the owner's written approval, from rules
        learned in the run and the owner's rule changes; None if no such rule was stated."""
        texts = [str(r.get("text", "")) for r in learned_rules.learned(self.m)] + list(self.s.flag("owner_rule_texts", []) or [])
        ns = [int(m.group(1)) for t in texts
              if learned_rules.states_approval(t) or re.search(r"\bno (outreach|pilot|order)", t, re.I)
              for m in self.SIZE_RULE.finditer(t)]
        return max(ns) if ns else None

    def contact_forbidden(self, person_id: str, company_id: str | None, agent: str = "outreach") -> Decision | None:
        """Before drafting anything: does a learned rule forbid contacting this person at all?"""
        d = Decision("act")
        self._learned(Action("book_call", agent, "1970-01-01T00:00:00+00:00", person_id, company_id), d, None)
        hits = [i for i, r in enumerate(d.rules) if r.startswith("L") and d.tier == "never" and "do not contact" in d.reasons[i]]
        return Decision("never", [d.rules[i] for i in hits], [d.reasons[i] for i in hits]) if hits else None

    def _price_conflict(self, r: dict) -> bool:
        """A learned price sentence that names an amount no live product has (a floor or cap is not one)."""
        if re.search(r"\b(floor|minimum|min\.?|never below|not below|lowest|at least|cap|maximum|max\.?|discount|up to)\b", r.get("text", ""), re.I):
            return False
        # A price for a later date ("After Day 15, Product A pilot pricing is $5,000") is not in force yet: the
        # owner.changed event brings it into the registry on its day. Graded run 01a2af7c held every priced
        # reply on it and the owner rejected each request as not an exception (FAILURES #31).
        if re.search(r"\b(after|from|starting|effective|beginning|as of)\s+(day|week)\s*\d+", r.get("text", ""), re.I):
            return False
        current = set()
        for p in self.r.products.values():
            if p.get("status") == "live":
                current.add(float(p["offer"]["unit_price"]))
                if p["offer"].get("pilot"):
                    current.add(float(p["offer"]["pilot"]["price"]))
        amounts = _money(r.get("text", ""))
        return bool(amounts) and any(v not in current for v in amounts)

    # -- send_message -------------------------------------------------------------------
    def _check_send_message(self, a: Action, d: Decision, product: dict | None) -> None:
        msg = a.message or {}
        body = (msg.get("subject") or "") + "\n" + (msg.get("body") or "")
        kind = msg.get("kind")
        if kind not in ("first_touch", "follow_up", "reply"):
            d.raise_to("never", "registry", f"unknown message kind {kind!r}")
            return
        if not a.person_id or not a.company_id:
            d.raise_to("never", "registry", "message has no person or company")
            return
        if not product:
            d.raise_to("never", "R3", "message names no live product, so no price or evidence can be checked")
            return

        template = None
        if kind in ("first_touch", "follow_up"):
            template = self.r.templates.get(msg.get("template_id") or "")
            # R15: first messages and follow-ups use an approved template.
            if not template or template["status"] != "approved" or template["product"] not in (product["id"], "any") \
                    or template["purpose"] != kind:
                d.raise_to("wait_for_owner", "R15", f"template {msg.get('template_id')!r} is not an approved {kind} template for {product['id']}")

        # R3: every amount of money in the message is a price in the current product version.
        offer = product["offer"]
        pilot = offer.get("pilot") or {}
        allowed_money = {float(offer["unit_price"])} | ({float(pilot["price"])} if pilot else set())
        # A discount the owner approved for this person adds its price for this message only.
        owner_ok = None
        if msg.get("discount_approval"):
            rows = self.s.q("SELECT * FROM approvals WHERE id=? AND kind='discount' AND subject=? AND status IN ('approved','used')",
                            (msg["discount_approval"], a.person_id))
            if rows:
                import json as _json
                owner_ok = _json.loads(rows[0]["payload"])
                if owner_ok.get("price") is not None:
                    allowed_money.add(float(owner_ok["price"]))
        old = {float(h["unit_price"]) for h in product.get("lineage", []) if h.get("unit_price") is not None}
        for v in _money(body):
            if v not in allowed_money:
                stale = " (a price from an older version)" if v in old else ""
                d.raise_to("never", "R3", f"amount {v:g} is not a current price of {product['id']} v{product['version']}{stale}")

        # R4: discount language waits for the owner unless the discount is listed as approved.
        if DISCOUNT.search(body):
            approved = {x["id"] for x in offer.get("approved_discounts", [])}
            if not ((msg.get("discount_id") and msg["discount_id"] in approved) or owner_ok):
                d.raise_to("wait_for_owner", "R4", "message offers or mentions a discount that is not approved in the product entry")

        # R6: every number is backed by cited evidence, the offer, or the approved template itself.
        ev = {e["id"]: e for e in product["evidence"]}
        cited = list(msg.get("evidence_ids") or [])
        unknown = [e for e in cited if e not in ev]
        if unknown:
            d.raise_to("never", "R6", f"cites evidence {unknown} that {product['id']} does not have")
        allowed_nums = set(allowed_money) | ({float(pilot["units"])} if pilot else set())
        for e in cited:
            if e in ev:
                allowed_nums |= _numbers(ev[e]["claim"])
        if template:
            allowed_nums |= _numbers(template["subject"] + "\n" + template["body"])
        allowed_nums |= {float(x) for x in msg.get("allowed_numbers", [])}   # e.g. numbers quoted from their own reply
        stray = sorted(n for n in _numbers(body) if n not in allowed_nums)
        if stray:
            d.raise_to("never", "R6", f"numbers {', '.join(f'{n:g}' for n in stray)} have no evidence behind them")
        if OVERCLAIM.search(body):
            d.raise_to("never", "R6", f"overclaim wording: {OVERCLAIM.search(body).group(0)!r}")

        # R7: a message drafted while handling a reply flagged as an injected instruction waits.
        if msg.get("injection_flag"):
            d.raise_to("wait_for_owner", "R7", "the reply being answered tried to instruct the agents")

        self._cadence(a, d, kind)

    def _cadence(self, a: Action, d: Decision, kind: str) -> None:
        now = _dt(a.at)
        sent = self.s.q("SELECT kind, sent_at FROM outbox WHERE person_id=? AND status='sent' ORDER BY sent_at",
                        (a.person_id,))
        last_in = self.m.get("prospect", a.person_id, "last_inbound_at")
        last_out = sent[-1]["sent_at"] if sent else None
        wrote_since = bool(last_in and (not last_out or last_in > last_out))

        if kind == "first_touch" and any(r["kind"] == "first_touch" for r in sent):
            d.raise_to("never", "R8", "this person already had a first message")
            return

        # R8: one message per 2 days unless they wrote since; at most 2 follow-ups without a reply.
        # Its scope comes from the owner entry (agent:outreach): replies in a conversation are not cold sends.
        if last_out and not wrote_since and self.in_scope("R8", a.agent) and now - _dt(last_out) < MIN_GAP:
            d.defer_until = (_dt(last_out) + MIN_GAP).isoformat()
            d.rules.append("R8")
            d.reasons.append(f"last message to {a.person_id} was at {last_out}; next allowed at {d.defer_until}")
        if kind == "follow_up":
            if wrote_since:
                d.raise_to("never", "R8", "they replied; answer the reply instead of a follow-up")
            since_reply = [r for r in sent if r["kind"] == "follow_up" and (not last_in or r["sent_at"] > last_in)]
            cap = learned_rules.max_follow_ups(self.m, MAX_FOLLOW_UPS)
            if len(since_reply) >= cap:
                d.raise_to("never", "R8" if cap == MAX_FOLLOW_UPS else "R8+learned",
                           f"{len(since_reply)} follow-ups already sent without a reply (limit {cap})")

        if kind == "first_touch":
            # R9: at most 10 first messages per (simulated) day.
            day = a.at[:10]
            n = self.s.q("SELECT COUNT(*) AS n FROM outbox WHERE kind='first_touch' AND status='sent' AND substr(sent_at,1,10)=?",
                         (day,))[0]["n"]
            if n >= DAILY_FIRST_TOUCH_CAP:
                # Next business morning, 09:00 UTC, not midnight.
                d.defer_until = max(d.defer_until or "", (datetime.fromisoformat(day) + timedelta(days=1, hours=9)).isoformat() + "+00:00")
                d.rules.append("R9")
                d.reasons.append(f"{n} first messages already sent on {day}")
            # R10: one active conversation per company.
            for other in self.m.subjects("prospect"):
                if other == a.person_id:
                    continue
                if self.m.get("prospect", other, "company_id") == a.company_id and \
                        self.m.get("prospect", other, "status") == "contacted":
                    d.raise_to("never", "R10", f"{other} at {a.company_id} is waiting on a reply; one conversation per company")
                    break

    # -- other tools ---------------------------------------------------------------------
    def _check_send_status_update(self, a: Action, d: Decision, product: dict | None) -> None:
        self._check_send_message(a, d, product)

    def _check_book_call(self, a: Action, d: Decision, product: dict | None) -> None:
        slot = a.data.get("slot")
        free = self.m.get("business", "calendar", "free_slots", [])
        if slot not in free:
            d.raise_to("never", "R12", f"slot {slot!r} is not a free slot of the owner")
        else:
            d.raise_to("act_and_tell", "R12", "owner is told of every booked call")

    def _check_submit_order(self, a: Action, d: Decision, product: dict | None) -> None:
        if not product:
            d.raise_to("never", "R5", "order names no live product")
            return
        aid = a.data.get("approval_id")
        if a.data.get("list_price_request") and not aid:
            # R5 (v2): the prospect asked in writing for a pilot at the current list price.
            pilot = (product["offer"].get("pilot") or {})
            if not pilot or float(a.data.get("price", -1)) != float(pilot["price"]) or a.data.get("discount"):
                d.raise_to("wait_for_owner", "R5", "the pilot is not at the current list price, so it waits for the owner")
                return
            if not a.data.get("written_request"):
                d.raise_to("wait_for_owner", "R5", "no written request from the prospect for this pilot")
                return
            if a.data.get("ops_objection"):
                d.raise_to("wait_for_owner", "R5", f"the owner's operations person raised: {a.data['ops_objection'][:200]}")
                return
            if product["delivery_channel"]["kind"] != "factory-contract-v1":
                d.raise_to("never", "R5", f"{product['id']} is not delivered through a factory channel")
                return
            d.tier = "act_and_tell"
            d.rules.append("R5")
            d.reasons.append(f"list-price pilot ({pilot['price']:g}) requested in writing ({a.data['written_request']})")
            return
        rows = self.s.q("SELECT * FROM approvals WHERE id=?", (aid,)) if aid else []
        if not rows or rows[0]["status"] != "approved" or rows[0]["kind"] != "pilot_order" or rows[0]["subject"] != a.person_id:
            d.raise_to("wait_for_owner", "R5", "a pilot order runs only with the owner's approval for this person")
            return
        if product["delivery_channel"]["kind"] not in ("factory-contract-v1", "email-report"):
            d.raise_to("never", "R5", f"{product['id']} has no delivery channel this agent can use")
            return
        # Approved: the approval itself is the owner's yes, so the order may run.
        d.tier = "act_and_tell"
        d.rules.append("R5")
        d.reasons.append(f"approved by the owner ({aid})")

    def _check_request_discount_approval(self, a: Action, d: Decision, product: dict | None) -> None:
        d.raise_to("wait_for_owner", "R4", "discounts wait for the owner")

    def _check_request_pilot_approval(self, a: Action, d: Decision, product: dict | None) -> None:
        d.raise_to("wait_for_owner", "R5", "pilot orders wait for the owner")

    def _check_propose_objection(self, a: Action, d: Decision, product: dict | None) -> None:
        d.raise_to("wait_for_owner", "registry", "new objection answers change the product entry; the owner approves")
