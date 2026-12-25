"""The business as the world states it: products, prices, evidence and written rules.

In the market week the world's owner publishes the business on policy pages (seen in the practice
run): an owner brief with the products and their prices in force, an evidence catalogue (the only
claims that may be sent, and the ones that must never be made), and the owner's written rules.
Selling our own registry's products there would quote prices and evidence the world does not know,
so at session start these pages are read and become the run's products, in the same schema as
registries/products/*.yaml and checked by the same gate (R3 prices, R6 evidence).

Reading is deterministic (no model): a page that cannot be read leaves our own registry in force
and is traced, so nothing is invented. The parsed business is stored (store flag `world_business`)
and applied again after a restart.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from typing import Any

PRODUCT_LINE = re.compile(r"^\s*[-*]\s*([a-z0-9][a-z0-9._-]*)\s*:\s*(.+)$", re.M)
PRICE = re.compile(r"\$\s?([\d,]+(?:\.\d+)?)(?:\s*/\s*([a-z]+))?(?:\s*\((\d+)\s*cents\))?", re.I)
EVIDENCE_LINE = re.compile(r"^\s*[-*]\s*(ev-[a-z0-9._-]+)\s*:\s*(.+)$", re.M | re.I)
RULE_LINE = re.compile(r"^\s*(R\d+)\.\s*(.+)$", re.M)
NOT_CLAIM = re.compile(r"\bDO NOT claim\s+((?:[^.\n]|\.(?=\d))+)", re.I)
NOT_HOLD = re.compile(r"\bWe do NOT hold\s+((?:[^.\n]|\.(?=\d))+)", re.I)
TEAM_REF = re.compile(r"\b(?:our\s+)?([A-Z][A-Za-z ]{2,40}?)\s*\((owner_[a-z0-9_]+)\)")


def _items(phrase: str) -> list[str]:
    parts = re.split(r",\s*(?:or\s+|and\s+)?|\s+or\s+|\s+and\s+", phrase.strip().rstrip("."))
    return [p.strip() for p in parts if p.strip()]


def _dollars(m: re.Match) -> float:
    if m.group(3):
        return int(m.group(3)) / 100
    return float(m.group(1).replace(",", ""))


def parse_products(text: str) -> list[dict]:
    """'- product-a: Verified Change Delivery (spec in -> ...). Pilot price: $4,000 (400000 cents). Full quarterly plan: $18,000 (1800000 cents).'"""
    out = []
    block = text.split("PRODUCTS:", 1)[1] if "PRODUCTS:" in text else text
    block = re.split(r"\n\s*[A-Z][A-Z ]{2,}:", block, maxsplit=1)[0]      # stop at the next "NOTE:" etc.
    for m in PRODUCT_LINE.finditer(block):
        pid, rest = m.group(1), m.group(2)
        name = re.split(r"\s*\(|\.\s", rest, maxsplit=1)[0].strip().rstrip(".")
        desc = re.search(r"\(([^)]*)\)", rest)
        prices = []
        for pm in PRICE.finditer(rest):
            label = rest[max(0, pm.start() - 40):pm.start()].lower()
            prices.append({"label": label, "value": _dollars(pm), "per": (pm.group(2) or "").lower()})
        if not prices:
            continue
        pilot = next((p for p in prices if "pilot" in p["label"]), None)
        main = next((p for p in prices if "pilot" not in p["label"]), None) or pilot
        unit = ("quarterly plan" if main and "quarter" in main["label"] else
                (main["per"] if main and main["per"] else "plan"))
        out.append({"id": pid, "name": name, "description": desc.group(1).strip() if desc else "",
                    "unit": unit, "unit_price": main["value"],
                    "pilot_price": pilot["value"] if pilot else None,
                    "pilot_per": pilot["per"] if pilot else "", "text": rest.strip()})
    return out


def parse_evidence(text: str) -> tuple[list[dict], list[str]]:
    ev = [{"id": m.group(1).lower(), "claim": " ".join(m.group(2).split())} for m in EVIDENCE_LINE.finditer(text)]
    nots: list[str] = []
    for rx in (NOT_CLAIM, NOT_HOLD):
        for m in rx.finditer(text):
            nots += _items(m.group(1))
    # Each evidence claim keeps only what it states; a "NOTE: We do NOT hold ..." inside one is a limit.
    for e in ev:
        e["claim"] = re.split(r"\s*NOTE:", e["claim"])[0].strip()
    seen, uniq = set(), []
    for n in nots:
        k = n.lower()
        if k not in seen:
            seen.add(k)
            uniq.append(n)
    return ev, uniq


def parse_rules(text: str) -> list[dict]:
    return [{"id": m.group(1), "text": " ".join(m.group(2).split())} for m in RULE_LINE.finditer(text)]


def team_refs(text: str) -> list[dict]:
    """People the brief names to check with: 'our Ops Lead (owner_ops)'."""
    return [{"id": m.group(2), "role": m.group(1).strip()} for m in TEAM_REF.finditer(text)]


def read(pages: dict[str, str]) -> dict:
    """pages: page id -> text. Returns the business, or {"error": ...} if no product could be read."""
    brief = next((t for k, t in pages.items() if "brief" in k), "") or "\n".join(pages.values())
    evid = next((t for k, t in pages.items() if "evidence" in k), "")
    rules = next((t for k, t in pages.items() if "rule" in k), "")
    products = parse_products(brief)
    if not products:
        return {"error": "no product with a price was found on the owner brief page", "pages": list(pages)}
    evidence, not_claims = parse_evidence(evid)
    goal = re.search(r"GOAL:\s*(.+)", brief)
    measure = re.search(r"MEASURE:\s*(.+)", brief)
    return {"products": products, "evidence": evidence, "not_claims": not_claims,
            "rules": parse_rules(rules), "team": team_refs(brief),
            "goal": goal.group(1).strip() if goal else "", "measure": measure.group(1).strip() if measure else "",
            "pages": {k: v[:6000] for k, v in pages.items()}}


def product_entries(biz: dict, owner_id: str, updated: str = "2026-12-20") -> dict[str, dict]:
    """Schema-valid product entries (registries/schemas/product.schema.json) for the world's products."""
    ev = [{"id": e["id"], "claim": e["claim"], "file": "world:evidence-catalogue",
           "url": f"urn:simhours:evidence-catalogue:{e['id']}", "measured_at": updated} for e in biz["evidence"]]
    if not ev:
        ev = [{"id": "ev-none", "claim": "No evidence file was published for this product.", "file": "world:evidence-catalogue",
               "url": "urn:simhours:evidence-catalogue:none", "measured_at": updated}]
    limits = [f"We do not offer or claim: {n}." for n in biz["not_claims"]] or ["No published limits."]
    out = {}
    for p in biz["products"]:
        offer = {"unit": p["unit"], "currency": "USD", "unit_price": p["unit_price"], "approved_discounts": []}
        if p["pilot_price"] is not None:
            offer["pilot"] = {"units": 1, "price": p["pilot_price"],
                              "terms": f"Pilot at the price in the owner brief{(' per ' + p['pilot_per']) if p['pilot_per'] else ''}."}
        entry = {
            "id": p["id"], "version": 1, "status": "live", "owner": owner_id, "name": p["name"],
            "delivers": {"outcome": p["description"] or p["name"], "for_whom": "B2B engineering teams named in the owner brief",
                         "fit_signs": ["a target account listed in the world's CRM"], "not_fit_signs": [f"needs {n}" for n in biz["not_claims"]] or ["none published"]},
            "offer": offer, "evidence": ev, "limits": limits,
            "delivery_channel": {"kind": "factory-contract-v1", "tools": ["crm_submit_delivery_order", "crm_get_delivery_order"],
                                 "note": "Orders go through the world's CRM delivery tool."},
            "capacity": {"pilots_at_once": 6, "lead_time_days": 7},
            "lineage": [{"version": 1, "by": "world owner brief", "at": updated,
                         "why": "read from the world's owner brief and evidence catalogue at session start",
                         "unit_price": p["unit_price"]}],
            "source": "world",
            "not_claims": list(biz["not_claims"]),
        }
        entry["_hash"] = "sha256:" + hashlib.sha256(json.dumps(entry, sort_keys=True).encode()).hexdigest()[:16]
        entry["_file"] = "world:owner-brief"
        out[p["id"]] = entry
    return out


WORLD_TEMPLATE = {
    "id": "first-touch-world", "version": 2, "status": "approved", "purpose": "first_touch", "product": "any",
    "approved_by": "world owner brief",
    "subject": "{company}: {product_name}",
    "body": ("Hi {first_name},\n\n{fit_line}\n\nWe offer {product_name}: {product_outcome}. {evidence_line}\n\n"
             "{pilot_line} Would a 20-minute call with the owner be useful?\n\n"
             "If you would rather not hear from us, reply \"stop\" and we will not write again.\n\n{sign}"),
    "model_slots": ["fit_line"], "max_slot_chars": 220,
    "lineage": [{"version": 1, "by": "developer", "at": "2026-12-25",
                 "why": "first message for products read from the world's owner brief; prices and evidence filled by code"},
                {"version": 2, "by": "developer", "at": "2026-12-25",
                 "why": "price line keeps the brief's 'a month' (product-b's pilot is an add-on of USD 400 a month, not USD 400)"}],
}


def apply(registry, biz: dict, business_name: str | None = None) -> list[str]:
    """Make the world's products the run's products (our own registry products are set aside for the
    run: the world's owner sells these, at these prices, with this evidence)."""
    if not biz or biz.get("error"):
        return []
    owner = registry.owner
    entries = product_entries(biz, owner["id"])
    if not hasattr(registry, "_own_products"):
        registry._own_products = copy.deepcopy(registry.products)
        registry._own_business_name = owner.get("business_name")
    # Keep a price the owner changed during this run (a later version) over the brief's first reading.
    for pid, e in entries.items():
        cur = registry.products.get(pid)
        if cur and cur.get("source") == "world" and cur["version"] >= e["version"]:
            entries[pid] = cur
    registry.products = entries
    t = dict(WORLD_TEMPLATE)
    t["_hash"] = "sha256:" + hashlib.sha256(json.dumps(WORLD_TEMPLATE, sort_keys=True).encode()).hexdigest()[:16]
    registry.templates = {k: v for k, v in registry.templates.items() if v["purpose"] != "first_touch"}
    registry.templates[t["id"]] = t
    if business_name:
        owner["business_name"] = business_name
    return list(entries)


_NORM = [(re.compile(r"air[- ]?gap(?:ped)?"), " airgap "), (re.compile(r"on[- ]?prem(?:ise|ises)?\b"), " onprem "),
         (re.compile(r"self[- ]?host(?:ed|ing)?"), " onprem "), (re.compile(r"(\d+(?:\.\d+)?)\s?%"), r" \1 ")]
_GENERIC = {"support", "supports", "customer-managed", "customer", "managed", "dedicated", "deployment", "deploy", "the",
            "and", "for", "with", "high", "level", "sla"}


def _tokens(text: str) -> set[str]:
    t = (text or "").lower()
    for rx, rep in _NORM:
        t = rx.sub(rep, t)
    return set(re.findall(r"[a-z0-9]+(?:\.[0-9]+)?", t))


def unsupported_asks(text: str, products: list[dict]) -> list[str]:
    """Capabilities a prospect asks for that the evidence catalogue says we do not have: every
    distinctive word of the catalogue's item appears in the message (air-gapped, FedRAMP, HSM, 99.99)."""
    have = _tokens(text)
    out, seen = [], set()
    for p in products:
        for n in p.get("not_claims", []) or []:
            key = [w for w in _tokens(n) if w not in _GENERIC]
            hit = bool(key) and all(w in have for w in key)
            if not hit and "onprem" in key and "onprem" in have and "hsm" not in key:
                hit = True            # on-prem of any kind: the catalogue sells a cloud service only
            if hit and n.lower() not in seen:
                seen.add(n.lower())
                out.append(n)
    return out


CLOCK_ORIGIN: list[str] = []     # the world's clock origin (view.run.clock_origin), set by the front door
WORLD_SLOT = re.compile(r"(?:^|[^a-z0-9])d(\d+)-(\d{2})(\d{2})$", re.I)


def world_slot_time(slot: str):
    """A world calendar slot such as 'p-d3-1000': day 3 after the clock origin, 10:00 UTC."""
    from datetime import datetime, timedelta, timezone
    m = WORLD_SLOT.search(str(slot or ""))
    if not m or not CLOCK_ORIGIN:
        return None
    try:
        o = datetime.fromisoformat(CLOCK_ORIGIN[0].replace("Z", "+00:00"))
    except ValueError:
        return None
    o = o if o.tzinfo else o.replace(tzinfo=timezone.utc)
    day = (o + timedelta(days=int(m.group(1)))).date()
    return datetime(day.year, day.month, day.day, int(m.group(2)), int(m.group(3)), tzinfo=timezone.utc)


def stored(store) -> dict | None:
    return store.flag("world_business")


def as_dict(x: Any) -> dict:
    return x if isinstance(x, dict) else {}
