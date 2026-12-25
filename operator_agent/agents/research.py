"""Research agent: scores fit with rules, never a model (deterministic_only in its entry).

Signals come only from what the prospect file says (company stack, size, facts, needs). Unknown
stays unknown: a team whose stack we do not know can still be contacted to find out, but a team
whose stack is outside a product's limits is not pitched that product.
"""
from __future__ import annotations

import re

from .base import Ctx

AGENT = "research"

POSITIVE = {
    "delivery-harness": [(r"backlog|tickets?|small (api )?changes?|feature requests?|bug ?fix|rules? change", 2, "has a backlog of small changes"),
                         (r"contractor|fixed price|per change|outsourc|agency", 1, "buys work from outside"),
                         (r"tests? per change|\bci\b|code review", 1, "cares about checked changes")],
    "mutation-report": [(r"\btests?\b|pytest|test suite|coverage", 2, "has tests to measure"),
                        (r"flaky|regression|bugs? (slipped|escaped|in production)|not sure .*tests", 2, "unsure its tests catch regressions")],
}
NEGATIVE = {
    "delivery-harness": [(r"migration|rewrite|re-?platform", -3, "wants a migration or rewrite (a limit)"),
                         (r"no one (can|to) accept|no reviewer", -2, "nobody to accept changes")],
    "mutation-report": [(r"no (automated )?tests", -4, "has no automated tests yet")],
}
PYTHON = re.compile(r"python|django|flask|fastapi", re.I)


def _text(person: dict, company: dict) -> str:
    bits = [str(company.get("stack", "")), str(company.get("needs", "")), str(person.get("needs", "")),
            " ".join(map(str, company.get("facts", []) or [])), " ".join(map(str, person.get("facts", []) or []))]
    return " ".join(bits).lower()


def score(c: Ctx, pid: str) -> dict:
    person = c.person(pid)
    company = c.company(person.get("company_id", ""))
    text = _text(person, company)
    stack = str(company.get("stack", "") or "")
    out = {}
    for prod in c.registry.live_products():
        if prod.get("source") == "world":
            # The world's CRM lists the target accounts: each is a fit for the world's products unless
            # what we know about them asks for something the evidence catalogue says we do not offer.
            from ..world_business import unsupported_asks
            bad = unsupported_asks(text, [prod])
            out[prod["id"]] = {"score": -9 if bad else 2 + (1 if (prod["offer"].get("pilot")) else 0),
                               "fit": not bad, "why": [f"needs {', '.join(bad)} (not offered)"] if bad
                               else ["a target account in the world's CRM"]}
            continue
        s, why = 0, []
        if stack:
            if PYTHON.search(stack):
                s += 2
                why.append("Python stack (inside limits)")
            else:
                out[prod["id"]] = {"score": -9, "fit": False, "why": [f"stack {stack!r} is outside the limits (Python only)"]}
                continue
        else:
            why.append("stack unknown: ask before pitching")
        for pat, w, label in POSITIVE.get(prod["id"], []) + NEGATIVE.get(prod["id"], []):
            if re.search(pat, text):
                s += w
                why.append(label)
        out[prod["id"]] = {"score": s, "fit": s >= 2, "why": why}
    best = max(out.items(), key=lambda kv: kv[1]["score"]) if out else (None, {"fit": False})
    result = {"by_product": out, "product": best[0] if best[1]["fit"] else None}
    c.memory.remember("prospect", pid, "fit", result, source=f"research:{c.event_id or 'plan'}", at=c.at)
    c.trace(AGENT, "score_fit", {"person": pid, **result})
    if not result["product"]:
        c.set_status(pid, "not_fit")
    return result
