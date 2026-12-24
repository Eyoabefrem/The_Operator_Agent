"""Registries: owners, products and agents as schema-checked YAML entries.

An entry that fails its schema is never returned to an agent: `load()` raises, so the system does
not start on a bad registry. Agents may extend a base entry; the merged record must have every
field the executor needs (RESOLVED_AGENT_FIELDS).
"""
from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).resolve().parent.parent
REG = ROOT / "registries"
RESOLVED_AGENT_FIELDS = ("role", "goal", "instructions", "model", "tools", "context_recipe", "memory_scopes", "triggers")


class RegistryError(ValueError):
    pass


def _validator(name: str) -> Draft202012Validator:
    schema = json.loads((REG / "schemas" / f"{name}.schema.json").read_text(encoding="utf-8"))
    return Draft202012Validator(schema, format_checker=FormatChecker())


def _load_dir(kind: str, schema: str) -> dict[str, dict]:
    v = _validator(schema)
    out: dict[str, dict] = {}
    for p in sorted((REG / kind).glob("*.yaml")):
        entry = yaml.safe_load(p.read_text(encoding="utf-8"))
        errs = sorted(v.iter_errors(entry), key=lambda e: list(e.path))
        if errs:
            msgs = "; ".join(f"{'/'.join(map(str, e.path)) or '(root)'}: {e.message}" for e in errs[:5])
            raise RegistryError(f"{kind}/{p.name} fails {schema} schema: {msgs}")
        if entry["id"] in out:
            raise RegistryError(f"{kind}: duplicate id {entry['id']}")
        entry["_file"] = str(p.relative_to(ROOT)).replace("\\", "/")
        entry["_hash"] = "sha256:" + hashlib.sha256(p.read_bytes()).hexdigest()[:16]
        out[entry["id"]] = entry
    return out


def _merge(base: dict, child: dict) -> dict:
    """Child fields replace base fields, except: instructions nest (the base template's
    {agent_instructions} slot receives the child's text), evals and lineage are concatenated."""
    out = copy.deepcopy(base)
    for k, v in child.items():
        if k == "instructions" and "{agent_instructions}" in out.get("instructions", ""):
            out["instructions"] = out["instructions"].replace("{agent_instructions}", v.strip())
        elif k in ("evals",):
            out[k] = list(dict.fromkeys(out.get(k, []) + v))
        elif k == "lineage":
            out["base_lineage"] = out.pop("lineage", [])
            out[k] = v
        else:
            out[k] = copy.deepcopy(v)
    out.pop("abstract", None)
    return out


@dataclass
class Registry:
    owners: dict[str, dict]
    products: dict[str, dict]
    agents: dict[str, dict]          # resolved, runnable agents only
    raw_agents: dict[str, dict] = field(default_factory=dict)
    templates: dict[str, dict] = field(default_factory=dict)

    def template(self, tid: str) -> dict:
        if tid not in self.templates:
            raise RegistryError(f"unknown template {tid}")
        return self.templates[tid]

    def approved_template(self, purpose: str, product_id: str, follow_up_number: int | None = None) -> dict | None:
        for t in self.templates.values():
            if t["status"] != "approved" or t["purpose"] != purpose:
                continue
            if t["product"] not in (product_id, "any"):
                continue
            if follow_up_number is not None and t.get("follow_up_number") != follow_up_number:
                continue
            return t
        return None

    @property
    def owner(self) -> dict:
        return next(iter(self.owners.values()))

    def live_products(self) -> list[dict]:
        return [p for p in self.products.values() if p["status"] == "live"]

    def product(self, pid: str) -> dict:
        if pid not in self.products:
            raise RegistryError(f"unknown product {pid}")
        return self.products[pid]

    def versions(self) -> dict[str, str]:
        """Entry versions in force, recorded on every message and trace."""
        out = {f"owner:{o['id']}": f"v{o['version']} {o['_hash']}" for o in self.owners.values()}
        out |= {f"product:{p['id']}": f"v{p['version']} {p['_hash']}" for p in self.products.values()}
        out |= {f"agent:{a['id']}": f"v{a['version']} {a['_hash']}" for a in self.agents.values()}
        out |= {f"template:{t['id']}": f"v{t['version']} {t['_hash']}" for t in self.templates.values()}
        return out


def load() -> Registry:
    owners = _load_dir("owners", "owner")
    products = _load_dir("products", "product")
    raw = _load_dir("agents", "agent")
    templates = _load_dir("templates", "template")
    for t in templates.values():
        if t["product"] != "any" and t["product"] not in products:
            raise RegistryError(f"template {t['id']} names unknown product {t['product']}")
    if len(owners) != 1:
        raise RegistryError(f"expected exactly one owner entry, found {len(owners)}")
    for p in products.values():
        if p["owner"] not in owners:
            raise RegistryError(f"product {p['id']} names unknown owner {p['owner']}")
        ids = {e["id"] for e in p["evidence"]}
        for o in p.get("objections", []):
            missing = set(o["evidence_ids"]) - ids
            if missing:
                raise RegistryError(f"product {p['id']} objection cites unknown evidence {sorted(missing)}")
    agents: dict[str, dict] = {}
    for aid, a in raw.items():
        if a.get("abstract"):
            continue
        rec = a
        base_id = a.get("extends")
        if base_id:
            if base_id not in raw:
                raise RegistryError(f"agent {aid} extends unknown {base_id}")
            rec = _merge(raw[base_id], a)
            rec["_hash"] = a["_hash"] + "+" + raw[base_id]["_hash"][-6:]
        missing = [f for f in RESOLVED_AGENT_FIELDS if f not in rec]
        if missing:
            raise RegistryError(f"agent {aid} is missing {missing} after resolving extends")
        agents[aid] = rec
    for p in products.values():
        unknown = set(p.get("agents", [])) - set(agents)
        if unknown:
            raise RegistryError(f"product {p['id']} names unknown agents {sorted(unknown)}")
    return Registry(owners, products, agents, raw, templates)


if __name__ == "__main__":
    r = load()
    print(f"owner {r.owner['id']} v{r.owner['version']}: {len(r.owner['rules'])} rules")
    for p in r.products.values():
        print(f"product {p['id']} v{p['version']} {p['status']}: {len(p['evidence'])} evidence, price {p['offer']['unit_price']} {p['offer']['currency']}")
    for a in r.agents.values():
        print(f"agent {a['id']} v{a['version']}: {len(a['tools'])} tools, context <= {a['context_recipe'].get('total_max_chars')} chars")
    for t in r.templates.values():
        print(f"template {t['id']} v{t['version']} {t['status']} ({t['purpose']}, {t['product']})")
