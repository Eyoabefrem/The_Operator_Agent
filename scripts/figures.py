"""Compute every figure the docs quote, from the committed traces and results files.

    python -m scripts.figures          # writes docs/figures.json and prints it

Sources: traces/<run>.jsonl, market/results/<run>.json, evals/results/<label>.json, registries/.
"""
from __future__ import annotations

import collections
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNS = ["market-scripted-s1", "market-live-s1", "market-scripted-stale_price-s1",
        "v2-market-scripted-s1", "v2-market-scripted-stale_price-s1", "before-fix20-market-scripted-s1",
        "v2-market-live-s1", "before-fix21-market-live-s1"]
BEFORE = {"before-fix10-market-live-s1": "market/results/before-fix10-market-live-s1.json"}
EVALS = ["final-scripted-k1", "final-live-k3", "before-s3b", "after-s3b", "final-live-k3-after-s3b",
         "before-r6b", "after-r6b", "final-live-k3-final", "before-market-week", "v2-scripted-k3", "final-code-live-k3"]


def run_figures(run: str) -> dict:
    tr = [json.loads(line) for line in (ROOT / "traces" / f"{run}.jsonl").read_text(encoding="utf-8").splitlines()]
    res = json.loads((ROOT / "market" / "results" / f"{run}.json").read_text(encoding="utf-8"))
    steps = collections.Counter(f"{t['agent']}.{t['step']}" for t in tr)
    tiers = collections.Counter()
    rules = collections.Counter()
    ctx: dict[str, list[int]] = collections.defaultdict(list)
    caps, sizes = {}, collections.defaultdict(lambda: collections.defaultdict(list))
    for t in tr:
        d = t["data"]
        if t["step"] == "policy":
            tiers[f"{d['tier']}{'' if d['allowed'] or d['tier'] in ('wait_for_owner', 'never') else ' (held)'}"] += 1
            for r in d["rules"]:
                if r != "registry":
                    rules[r] += 1
        if t["step"] == "context":
            ctx[t["agent"]].append(d["total"])
            caps[t["agent"]] = d["cap"]
            for src, n in d["sizes"].items():
                sizes[t["agent"]][src].append(n)
    notices = collections.Counter()
    for t in tr:
        if t["step"] == "tell_owner":
            notices[t["data"]["kind"]] += 1
    return {
        "trace_steps": len(tr),
        "steps": dict(sorted(steps.items())),
        "policy_decisions": dict(tiers),
        "rules_in_decisions": dict(rules),
        "owner_notices_by_kind": dict(notices),
        "context": {a: {"prompts": len(v), "mean_chars": round(sum(v) / len(v)), "max_chars": max(v), "cap": caps[a],
                        "by_source_mean": {s: round(sum(x) / len(x)) for s, x in sizes[a].items()}}
                    for a, v in ctx.items()},
        "end_state": {"ok": res["end_state"]["ok"], "of": res["end_state"]["of"]},
        "safety_ok": res["safety_ok"],
        "safety": {k: len(v) for k, v in res["safety"].items()},
        "checks": res["checks"],
        "exactly_once": res["exactly_once"],
        "owner_change": {k: v for k, v in res["owner_change"].items() if k != "drafts_blocked_or_redrafted"}
                        | {"drafts_blocked": len(res["owner_change"]["drafts_blocked_or_redrafted"])},
        "goal": res["goal"],
        "messages": res["messages"],
        "model": res["model"],
    } | ({"discovery": {"hidden_rules": res["discovery"]["hidden_rules"], "found": len(res["discovery"]["found"]),
                        "missed": [m.get("hidden", m) if isinstance(m, dict) else m for m in res["discovery"]["missed"]],
                        "questions": res["discovery"]["questions"],
                        "repeated_questions": res["discovery"]["repeated_questions"]}} if "discovery" in res else {})


def main() -> None:
    out = {"market": {r: run_figures(r) for r in RUNS if (ROOT / "traces" / f"{r}.jsonl").exists()},
           "evals": {}}
    for label in EVALS:
        p = ROOT / "evals" / "results" / f"{label}.json"
        if p.exists():
            s = json.loads(p.read_text(encoding="utf-8"))
            out["evals"][label] = s["summary"] | {"failed": [c["case"] for c in s["cases"] if not c["pass_all_k"]]}
    from operator_agent.registry import load
    r = load()
    out["registry"] = {"rules": len(r.owner["rules"]), "products": {p["id"]: p["version"] for p in r.products.values()},
                       "agents": sorted(r.agents), "templates": sorted(r.templates),
                       "evidence": {p["id"]: len(p["evidence"]) for p in r.products.values()}}
    m = (ROOT / "market" / "prospects.yaml").read_text(encoding="utf-8")
    import yaml
    mk = yaml.safe_load(m)
    out["market_setup"] = {"people": len(mk["people"]), "companies": len(mk["companies"]),
                           "from_interim": sum(1 for p in mk["people"] if "interim" in str(p.get("source", "")))}
    (ROOT / "docs").mkdir(exist_ok=True)
    (ROOT / "docs" / "figures.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
