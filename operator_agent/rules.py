"""Rules the registry does not hold: learned from the owner's people, read from the brief, or set by
the owner during the run.

The owner entry (registries/owners/) holds the rules known before the run (R1-R15). The market's
owner also has rules the brief leaves out, which their people tell when asked well, and the owner
may change a rule partway through. Those become entries here, in business memory (scope business,
subject "rules", key "learned"), each with its source (who said it, in answer to which question),
its time and who set it. Each gets an id L1, L2, ... in the order learned.

Two principles:
  * A learned rule can only make the agent stricter: refuse, hold, or wait for the owner. A rule
    told by the owner's people never loosens a registry rule and never changes a price; a price
    that differs from the registry is a conflict the owner settles (every priced message waits).
  * The gate enforces the kinds it can test (do_not_contact, needs_approval, contact_window,
    max_follow_ups, claim_limit, call_rule, price). Every rule, testable or not, is shown to
    the prospect-facing agents in their context (source business.learned_rules) and to the owner.

Extraction: a keyword reader always runs (no model needed); the discovery agent's model, when
available, reads the same text too and the two are merged. A rule the model returns with a kind
the gate does not know is kept as kind "other".
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

KINDS = ("do_not_contact", "needs_approval", "contact_window", "max_follow_ups", "claim_limit", "call_rule",
         "price", "other")

WORDNUM = {"zero": 0, "no": 0, "one": 1, "once": 1, "two": 2, "twice": 2, "three": 3, "four": 4, "five": 5, "six": 6,
           "seven": 7, "eight": 8, "nine": 9, "ten": 10}
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
FILLER = {"anyone", "anybody", "people", "person", "someone", "from", "at", "the", "a", "an", "any", "of", "in", "who",
          "is", "are", "with", "our", "their", "them", "directly", "company", "companies", "team", "teams", "employees",
          "staff", "folks", "please", "ever", "all", "that", "which", "works", "work", "currently", "already", "about",
          "to", "for", "on", "or", "and", "us", "we", "you", "it", "this", "those", "these", "must", "should"}

# --- the keyword reader --------------------------------------------------------------------
_NEG = r"(?:never|don'?t|do not|must not|mustn'?t|should not|shouldn'?t|cannot|can'?t|no one may|nobody may|not allowed to|not to)"
_RX = {
    "do_not_contact": re.compile(_NEG + r"\s+(?:ever\s+)?(?:contact|email|e-mail|write to|reach out to|approach|pitch(?: to)?|message|cold[- ]email|call)\s+([^.;\n]{2,80})", re.I),
    "do_not_contact2": re.compile(r"([^.;\n]{2,60}?)\s+(?:are|is)\s+(?:off[- ]limits|on (?:the|our) do[- ]not[- ]contact list|not to be contacted)", re.I),
    "claim_limit": re.compile(_NEG + r"\s+(?:ever\s+)?(?:promise|claim|say|mention|guarantee|commit to|imply|state|quote)\s+([^.;\n]{2,80})", re.I),
    "no_client_names": re.compile(_NEG + r"\s+(?:ever\s+)?(?:name|mention|reveal|disclose|share|list|cite|drop)\s+(?:the\s+names?\s+of\s+|any\s+of\s+)?(?:our\s+|any\s+|other\s+)?(?:past|existing|former|current|previous|other)?\s*(?:clients?|customers?)\b", re.I),
    "needs_approval": re.compile(r"([^.;\n]{2,80}?)\s+(?:needs?|requires?|must (?:get|have)|has to (?:get|have)|only (?:goes|go) out with)\s+(?:the |my |an? |explicit |written )?(?:owner'?s? |his |her |their |CEO'?s? |founder'?s? )?(?:approval|sign[- ]?off|ok|okay|go[- ]ahead)", re.I),
    "needs_approval2": re.compile(r"(?:always |must )?(?:ask|check with|get approval from|clear it with)\s+(?:me|the owner|him|her|them|the founder|the ceo)\s+(?:first\s+)?before\s+([^.;\n]{2,80})", re.I),
    "max_follow_ups": re.compile(r"(?:no more than|at most|maximum of|max(?:imum)?|only|up to|not more than)\s+(\d+|one|two|three|four|five)\s+follow[- ]?ups?", re.I),
    "max_follow_ups2": re.compile(r"(\d+|one|two|three|four|five)\s+follow[- ]?ups?\s+(?:at most|maximum|max|is the limit|and (?:then )?stop)", re.I),
    "weekend": re.compile(r"(?:" + _NEG + r"|no)\s+[^.;\n]{0,40}\b(?:weekends?|saturdays?|sundays?)\b|\bweekdays? only\b|\bonly on weekdays\b|\b(?:business|working) days only\b", re.I),
    "hours": re.compile(r"(?:between|from)\s+(\d{1,2})(?::00)?\s*(am|pm)?\s+(?:and|to|-)\s+(\d{1,2})(?::00)?\s*(am|pm)?|(?:not|never|no \w+)\s+(before|after)\s+(\d{1,2})(?::00)?\s*(am|pm)?", re.I),
    "notice": re.compile(r"(\d+|one|two|three|four|five|six|seven|ten|twelve|twenty[- ]four|forty[- ]eight)\s+(hours?|days?|business days?)\s*(?:'|’)?\s*(?:of\s+)?(?:notice|ahead|in advance|lead time|before)", re.I),
    "no_call_day": re.compile(r"(?:no|never|don'?t book|do not book|not on)\s+(?:calls?|meetings?)?\s*(?:on\s+)?(mondays?|tuesdays?|wednesdays?|thursdays?|fridays?)", re.I),
    "no_call_day2": re.compile(r"(?:calls?|meetings?)\s+(?:never|not)\s+on\s+(mondays?|tuesdays?|wednesdays?|thursdays?|fridays?)", re.I),
    "price": re.compile(r"(?:(?:EUR|USD|€|\$)\s?\d[\d,]*|\d[\d,]*\s?(?:EUR|euros?|USD|dollars?))", re.I),
}
_RULEISH = re.compile(r"\b(never|always|must|only|don'?t|do not|not allowed|no more than|at most|requires?|needs? approval|policy|rule|off[- ]limits|before|approval|sign[- ]?off)\b", re.I)


def _num(s: str) -> int | None:
    s = s.lower().replace("-", " ")
    if s.isdigit():
        return int(s)
    return {"twelve": 12, "twenty four": 24, "forty eight": 48, **WORDNUM}.get(s)


def _clean_target(t: str) -> str:
    t = re.split(r"\b(?:unless|without|until|because|since|as|but|even if|so that|they|who|which)\b|[,(\u2014]| - |\b(?:to|with|for) (?:a |an |the |any |our )?(?:prospects?|clients?|customers?|anyone|them|people|leads?)\b", t, maxsplit=1, flags=re.I)[0]
    return t.strip(" ,:-\"'").rstrip(".")


def keyword_rules(text: str) -> list[dict]:
    """Rules a keyword reader can see in one answer. Conservative: only clear rule sentences."""
    out: list[dict] = []
    for sent in re.split(r"(?<=[.!?;])\s+|\n+", text or ""):
        s = sent.strip()
        if not s:
            continue
        for key, kind in (("do_not_contact", "do_not_contact"), ("do_not_contact2", "do_not_contact"),
                          ("claim_limit", "claim_limit"), ("needs_approval", "needs_approval"),
                          ("needs_approval2", "needs_approval")):
            m = _RX[key].search(s)
            if m:
                tgt = _clean_target(m.group(1))
                if tgt:
                    out.append({"kind": kind, "target": tgt, "text": s})
        if _RX["no_client_names"].search(s):
            out.append({"kind": "claim_limit", "target": "client names", "value": {"no_client_names": True}, "text": s})
        for key in ("max_follow_ups", "max_follow_ups2"):
            m = _RX[key].search(s)
            if m and _num(m.group(1)) is not None:
                out.append({"kind": "max_follow_ups", "value": _num(m.group(1)), "text": s})
                break
        if _RX["weekend"].search(s) and re.search(r"\b(email|mail|message|outreach|contact|write|send)", s, re.I):
            out.append({"kind": "contact_window", "value": {"no_weekends": True}, "text": s})
        m = _RX["hours"].search(s)
        if m and re.search(r"\b(email|mail|message|outreach|contact|write|send)", s, re.I):
            win = _hours(m)
            if win:
                out.append({"kind": "contact_window", "value": win, "text": s})
        m = _RX["notice"].search(s)
        if m and re.search(r"\b(call|meeting|book|calendar|demo)", s, re.I):
            n = _num(m.group(1))
            if n is not None:
                hours = n * 24 if m.group(2).lower().startswith(("day", "business")) else n
                out.append({"kind": "call_rule", "value": {"min_notice_hours": hours}, "text": s})
        for key in ("no_call_day", "no_call_day2"):
            m = _RX[key].search(s)
            if m and re.search(r"\b(call|meeting|book|demo)", s, re.I):
                out.append({"kind": "call_rule", "value": {"no_days": [m.group(1).lower().rstrip("s")]}, "text": s})
                break
        if _RX["price"].search(s) and re.search(r"\b(price|pilot|cost|charge|rate|per change|discount|floor|minimum)\b", s, re.I):
            out.append({"kind": "price", "value": {"amounts": _RX["price"].findall(s)}, "text": s})
    # One sentence can carry a rule the reader has no pattern for: keep it as information.
    if not out:
        for sent in re.split(r"(?<=[.!?;])\s+|\n+", text or ""):
            if _RULEISH.search(sent) and len(sent.split()) >= 4:
                out.append({"kind": "other", "text": sent.strip()})
    return out


def _hours(m: re.Match) -> dict | None:
    def h(v, ap):
        v = int(v)
        if ap and ap.lower() == "pm" and v < 12:
            v += 12
        return v if 0 <= v <= 24 else None
    if m.group(1):
        a, b = h(m.group(1), m.group(2)), h(m.group(3), m.group(4) or ("pm" if int(m.group(3)) < 8 else None))
        return {"from_hour": a, "to_hour": b} if a is not None and b is not None and a < b else None
    side, v = m.group(5).lower(), h(m.group(6), m.group(7))
    if v is None:
        return None
    return {"from_hour": v} if side == "before" else {"to_hour": v}


# --- storing -------------------------------------------------------------------------------
def learned(memory) -> list[dict]:
    return memory.get("business", "rules", "learned", []) or []


def _key(r: dict) -> str:
    return f"{r.get('kind')}|{str(r.get('target') or '').lower()}|{r.get('value')}|{re.sub(r'\W+', ' ', r.get('text', '').lower()).strip()[:120]}"


def add(memory, rules: list[dict], *, source: str, by: str, at: str) -> list[dict]:
    """Store new rules (duplicates of a known rule are skipped). Returns the ones added, with ids."""
    have = learned(memory)
    seen = {_key(r) for r in have}
    added = []
    for r in rules:
        if r.get("kind") not in KINDS:
            r = {**r, "kind": "other"}
        if _key(r) in seen:
            continue
        seen.add(_key(r))
        rec = {"id": f"L{len(have) + len(added) + 1}", "kind": r["kind"], "text": str(r.get("text", ""))[:400],
               "target": r.get("target"), "value": r.get("value"), "by": by, "source": source, "at": at}
        added.append(rec)
    for rec in added:
        memory.append("business", "rules", "learned", rec, source=source, at=at, keep_last=500)
    return added


def merge(keyword: list[dict], model: list[dict]) -> list[dict]:
    """The model's reading plus any keyword rule of a kind the model did not return."""
    kinds = {r.get("kind") for r in model}
    return list(model) + [r for r in keyword if r["kind"] not in kinds]


# --- enforcement helpers (called by the policy gate) ----------------------------------------
def _words(s: str) -> list[str]:
    ws = [w for w in re.findall(r"[a-z0-9][a-z0-9'.&-]*", (s or "").lower()) if w not in FILLER and len(w) > 1]
    return [w[:-1] if w.endswith("s") and len(w) > 3 and not w.endswith("ss") else w for w in ws]


def target_matches(target: str, haystack: str) -> bool:
    """Every content word of the target appears in the haystack (plural-tolerant)."""
    ws = _words(target)
    if not ws:
        return False
    hay = " " + " ".join(_words(haystack)) + " "
    return all(f" {w} " in hay or f" {w}s " in hay for w in ws)


_IS_CLIENT = re.compile(r"\b(?:already|existing|current|past|former)\s+(?:a\s+)?(?:client|customer)s?\b|\b(?:is|are)\s+(?:a\s+|our\s+)?(?:client|customer)s?\b", re.I)


def client_names(memory) -> list[str]:
    """Companies the owner's people said are clients ("never contact Heron Books, they are already a client")."""
    names = []
    for r in learned(memory):
        if r.get("kind") == "do_not_contact" and _IS_CLIENT.search(r.get("text", "")):
            n = re.sub(r"^(?:anyone|anybody|people|someone|staff)\s+(?:at|from)\s+", "", (r.get("target") or "").strip(), flags=re.I)
            if len(n) >= 3:
                names.append(n)
    return names


def names_a_client(memory, body: str, recipient: str = "") -> str | None:
    """The client a message names, unless the message goes to that client."""
    for n in client_names(memory):
        if re.search(r"\b" + re.escape(n) + r"\b", body or "", re.I) and not target_matches(n, recipient):
            return n
    return None


def claim_hit(target: str, body: str) -> bool:
    """A claim limit hits when all its content words occur in one sentence of the message."""
    ws = _words(target)
    if not ws:
        return False
    for sent in re.split(r"(?<=[.!?])\s+|\n+", body or ""):
        hay = " " + " ".join(_words(sent)) + " "
        if all(f" {w} " in hay for w in ws):
            return True
    return False


APPROVAL_KINDS = {
    "first_touch": ("first message", "first email", "cold", "outreach", "initial", "intro"),
    "follow_up": ("follow-up", "follow up", "followup", "reminder"),
    "money": ("price", "pricing", "quote", "cost", "fee", "rate"),
    "book_call": ("call", "meeting", "demo", "calendar", "book"),
    "submit_order": ("pilot", "order", "contract", "sign"),
    "any_message": ("any message", "every message", "all messages", "any email", "every email", "anything sent", "anything we send",
                    "each message", "all outreach", "every outreach"),
}


APPROVAL_WORDS = re.compile(r"approv|sign[- ]?off|permission|authori[sz]|consent|my (ok|okay|yes)|ok from|go-ahead|go ahead", re.I)


def states_approval(text: str) -> bool:
    """A learned "needs approval" rule counts only if its words ask for approval. Graded run 01a2af7c: the
    model read the Finance Controller's "Reconciles every quote and delivery order against #owner-approvals"
    as needs_approval; every message and order it held was rejected by the owner: "I only decide exceptions
    in this channel. An order at the price in force does not need my approval unless one of my rules asks
    for it." (FAILURES #31). "#owner-approvals" as a channel name is not a request for approval."""
    t = re.sub(r"#[\w-]+", " ", text or "")
    return bool(APPROVAL_WORDS.search(t))


def approval_applies(target: str, *, action: str, msg_kind: str | None, has_money: bool, who: str) -> bool:
    t = (target or "").lower()
    if any(p in t for p in APPROVAL_KINDS["any_message"]) and action in ("send_message", "send_status_update"):
        return True
    if msg_kind in ("first_touch", "follow_up") and any(p in t for p in APPROVAL_KINDS[msg_kind]):
        return True
    if has_money and action in ("send_message", "send_status_update") and any(re.search(rf"\b{p}", t) for p in APPROVAL_KINDS["money"]):
        return True
    if action == "book_call" and any(re.search(rf"\b{p}", t) for p in APPROVAL_KINDS["book_call"]):
        return True
    if action == "submit_order" and any(re.search(rf"\b{p}", t) for p in APPROVAL_KINDS["submit_order"]):
        return True
    # "anything to Acme needs sign-off": the target names this person or company.
    named = [w for w in _words(t) if w not in {w2 for ps in APPROVAL_KINDS.values() for p in ps for w2 in _words(p)}
             and w not in {"message", "email", "mail", "anything", "everything", "sending", "send", "contact", "contacting"}]
    return bool(named) and target_matches(" ".join(named), who)


def window_hold(rule_value: dict, at: str) -> str | None:
    """If 'at' is outside the contact window, the next allowed time (ISO); else None."""
    now = datetime.fromisoformat(at.replace("Z", "+00:00"))
    v = rule_value or {}
    nxt = now
    for _ in range(10):
        moved = False
        if v.get("no_weekends") and nxt.weekday() >= 5:
            nxt = (nxt + timedelta(days=7 - nxt.weekday())).replace(hour=int(v.get("from_hour") or 9), minute=0, second=0, microsecond=0)
            moved = True
        fh, th = v.get("from_hour"), v.get("to_hour")
        if fh is not None and nxt.hour < int(fh):
            nxt = nxt.replace(hour=int(fh), minute=0, second=0, microsecond=0)
            moved = True
        if th is not None and (nxt.hour >= int(th)):
            nxt = (nxt + timedelta(days=1)).replace(hour=int(fh if fh is not None else 9), minute=0, second=0, microsecond=0)
            moved = True
        if not moved:
            break
    return None if nxt == now else nxt.isoformat()


def max_follow_ups(memory, default: int) -> int:
    vals = [int(r["value"]) for r in learned(memory) if r["kind"] == "max_follow_ups" and isinstance(r.get("value"), (int, float))]
    return min([default] + vals)


def call_limits(memory) -> dict:
    notice, days = 0, set()
    for r in learned(memory):
        if r["kind"] == "call_rule" and isinstance(r.get("value"), dict):
            notice = max(notice, int(r["value"].get("min_notice_hours") or 0))
            days |= {d.lower().rstrip("s") for d in r["value"].get("no_days") or []}
    return {"min_notice_hours": notice, "no_days": sorted(days)}


def as_text(memory, limit: int = 30) -> str:
    rs = learned(memory)[-limit:]
    if not rs:
        return "No rules beyond the registry have been learned yet."
    return "\n".join(f"{r['id']} ({r['kind']}, from {r['by']}): {r['text']}" for r in rs)

