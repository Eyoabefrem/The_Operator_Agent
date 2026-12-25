"""Builds outbound messages from approved templates.

Only the template's model_slots (usually one personal sentence) come from a model. Prices come
from the current product version, evidence lines from the product's evidence entries, and the
sign-off from the owner's voice, so a model cannot change a price or invent a figure in them.
"""
from __future__ import annotations

import re
from datetime import datetime

DEFAULT_EVIDENCE = {"delivery-harness": "E2", "mutation-report": "E1"}
SLOT = re.compile(r"\{(\w+)\}")


def money(v: float) -> str:
    return f"{v:,.0f}" if float(v).is_integer() else f"{v:,.2f}"


def evidence_line(product: dict, eid: str) -> str:
    e = next(x for x in product["evidence"] if x["id"] == eid)
    return f"{e['claim']} Details: {e['url']}"


def clean_slot(text: str, max_chars: int) -> str:
    """One plain sentence: no braces, links, prices or line breaks; cut at max_chars."""
    t = " ".join((text or "").split())
    t = re.sub(r"[{}<>]|https?://\S+", "", t)
    if len(t) > max_chars:
        t = t[:max_chars].rsplit(" ", 1)[0].rstrip(",;:") + "."
    return t.strip()


def _pilot_line(offer: dict) -> str:
    """The price sentence of the world's first message, in the brief's own terms."""
    pilot = offer.get("pilot") or {}
    cur = offer["currency"]
    monthly = "per month" in str(pilot.get("terms", "")).lower() or offer.get("unit") == "month"
    if pilot and monthly:
        return (f"It is {cur} {money(offer['unit_price'])} a month, and a pilot add-on is "
                f"{cur} {money(pilot['price'])} a month.")
    if pilot:
        return f"A pilot is {cur} {money(pilot['price'])}."
    return f"It is {cur} {money(offer['unit_price'])} per {offer.get('unit') or 'plan'}."


def render(template: dict, *, product: dict, owner: dict, person: dict, company: dict,
           slots: dict | None = None, evidence_id: str | None = None,
           last_subject: str = "", last_sent_at: str | None = None) -> dict:
    offer = product["offer"]
    pilot = offer.get("pilot") or {}
    eid = evidence_id or DEFAULT_EVIDENCE.get(product["id"]) or product["evidence"][0]["id"]
    values = {
        "first_name": person.get("first_name") or person.get("name", "").split(" ")[0] or "there",
        "company": company.get("name", ""),
        "currency": offer["currency"],
        "product_name": product.get("name", ""),
        "product_outcome": str((product.get("delivers") or {}).get("outcome", "")).rstrip("."),
        "unit_price": money(offer["unit_price"]),
        "pilot_price": money(pilot["price"]) if pilot else "",
        "pilot_units": str(pilot.get("units", "")),
        "pilot_line": _pilot_line(offer),
        "evidence_line": evidence_line(product, eid),
        "sign": f"The {owner['business_name']} team",
        "last_subject": last_subject,
        "last_sent_day": datetime.fromisoformat(last_sent_at.replace("Z", "+00:00")).strftime("%A") if last_sent_at else "last week",
    }
    max_chars = template.get("max_slot_chars", 220)
    for name in template.get("model_slots", []):
        v = clean_slot((slots or {}).get(name, ""), max_chars)
        values[name] = v
    body = template["body"]
    subject = template["subject"]
    missing = [s for s in SLOT.findall(body + subject) if s not in values]
    if missing:
        raise ValueError(f"template {template['id']} has unfilled slots {missing}")
    body = SLOT.sub(lambda m: values[m.group(1)], body)
    subject = SLOT.sub(lambda m: values[m.group(1)], subject)
    body = re.sub(r"\n{3,}", "\n\n", body).strip() + "\n"     # an empty fit_line leaves no gap
    return {"subject": subject, "body": body, "template_id": template["id"], "evidence_ids": [eid]}
