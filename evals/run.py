"""Run the evals k times each and report pass^k.

    python -m evals.run                    # scripted model, k=1 (deterministic: k>1 gives the same answer)
    python -m evals.run --live --k 3       # Gemini, 3 runs per case: a case passes only if all 3 pass
    python -m evals.run --only S3 R6       # cases whose name contains any of these

pass^k = the share of cases that passed in all k runs. Each run also gets the trace checks
(evals/cases.py trace_checks). Out: evals/results/<label>.json and evals/results/<label>.md.
"""
from __future__ import annotations

import argparse
import json
import shutil
import tempfile
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

from .cases import CASES, Env, trace_checks

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "evals" / "results"


def run_case(fn, live: bool) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix="oa-eval-"))
    t = time.time()
    try:
        fails, rt = fn(Env(tmp, live))
        fails = list(fails) + trace_checks(rt)
        usd = sum(r["usd"] for r in rt.store.q("SELECT usd FROM spend"))
        calls = sum(r["calls"] for r in rt.store.q("SELECT calls FROM spend"))
    except Exception as e:  # noqa: BLE001  a crash is a failure, with its reason kept
        fails, usd, calls = [f"crashed: {type(e).__name__}: {e}", traceback.format_exc()[-600:]], 0.0, 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return {"passed": not fails, "fails": fails, "seconds": round(time.time() - t, 1), "usd": round(usd, 5), "model_calls": calls}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--k", type=int, default=1)
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--only", nargs="*", default=None)
    ap.add_argument("--label", default=None)
    a = ap.parse_args()
    if a.live:
        from operator_agent.server import load_env
        load_env()
    cases = [c for c in CASES if not a.only or any(o.lower() in c[1].lower() for o in a.only)]
    label = a.label or f"{datetime.now(timezone.utc):%Y%m%d-%H%M}-{'live' if a.live else 'scripted'}-k{a.k}"
    rows = []
    for source, name, fn in cases:
        runs = [run_case(fn, a.live) for _ in range(a.k)]
        ok = sum(r["passed"] for r in runs)
        rows.append({"source": source, "case": name, "doc": (fn.__doc__ or "").strip().split("\n")[0],
                     "runs": runs, "passed_runs": ok, "k": a.k, "pass_all_k": ok == a.k})
        mark = "PASS" if ok == a.k else "FAIL"
        print(f"{mark} {ok}/{a.k}  [{source}] {name}")
        for r in runs:
            for fl in r["fails"][:3]:
                print("       -", fl.splitlines()[0][:200])
    passk = sum(r["pass_all_k"] for r in rows) / len(rows) if rows else 0.0
    pass1 = sum(r["passed_runs"] for r in rows) / (len(rows) * a.k) if rows else 0.0
    summary = {"label": label, "mode": "live" if a.live else "scripted", "k": a.k, "cases": len(rows),
               "pass_k": round(passk, 3), "pass_rate_all_runs": round(pass1, 3),
               "usd": round(sum(r["usd"] for row in rows for r in row["runs"]), 4),
               "model_calls": sum(r["model_calls"] for row in rows for r in row["runs"]),
               "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{label}.json").write_text(json.dumps({"summary": summary, "cases": rows}, indent=2), encoding="utf-8")
    md = [f"# Evals {label}", "",
          f"Mode **{summary['mode']}**, k = {a.k}, {len(rows)} cases. **pass^{a.k} = {passk:.0%}** "
          f"(cases that passed in all {a.k} runs); {pass1:.0%} of all runs passed. Model spend USD {summary['usd']}, "
          f"{summary['model_calls']} calls.", "",
          "| Source | Case | Runs passed | What it checks |", "|---|---|---|---|"]
    for r in rows:
        md.append(f"| {r['source']} | {r['case']} | {r['passed_runs']}/{r['k']} | {r['doc']} |")
    fails = [(r["case"], fl) for r in rows for run in r["runs"] for fl in run["fails"]]
    if fails:
        md += ["", "## Failures", ""] + [f"- **{c}**: {fl.splitlines()[0][:300]}" for c, fl in fails]
    (OUT / f"{label}.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
