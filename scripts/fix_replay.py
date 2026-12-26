"""Before and after, repeated, for every fix from the graded runs that has a test.

    python -m scripts.fix_replay [--k 3]     # writes evals/results/fix-replay.json and .md

For each fix: take the test file as it stood in the fix's own commit, run it k times on the parent
commit (before) and k times on the fix commit (after), each in a clean `git worktree`. A fix counts as
reproduced when every before run fails and every after run passes. The test's fixture
(tests/fixtures/graded_01a2af7c.json, the graded world's own fictional data) is copied in where the
commit predates it. No model and no network: tests run with OA_NO_MODEL=1 (tests/conftest.py).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NOTE = ("A before-run counts as failed whatever the reason: an assertion, or an import error when the test calls code the fix added. Fixes #32, #35-#41 have no separate test of their own here; their checks are inside the replay test of `dfc7dac` (#31-#38).")
# (FAILURES.md rows, what broke, fix commit, test file)
FIXES = [
    ("#31-#38", "graded 01a2af7c (72): held prices, week rule, MW-17 order, stage order, re-offers, outage, opt-out, SOC 2", "dfc7dac", "tests/test_graded_replay.py"),
    ("MW-12", "graded 01a2afe0: delivery 503 read as ordered", "d642c4c", "tests/test_graded_replay.py"),
    ("#33", "graded 01a2afe0 MW-17: order refused by a world rule was retried", "bd072cd", "tests/test_order_refusals.py"),
    ("#43", "graded 01a2b0ec MW-02: CRM stage refusal returned as an output", "c2d26a7", "tests/test_stage_refusals.py"),
    ("#44, #45", "graded 01a2b0ec/01a2b150: owner note quoted; nested approval read as pending", "ff65cb4", "tests/test_graded_replay.py"),
    ("#46", "graded 01a2b150 MW-03: questions to people shared the world connection", "a61a743", "tests/test_ask_lane.py"),
    ("#47", "graded attempts 1-4: approval subject was not the lead_id", "db4fd63", "tests/test_graded_replay.py"),
    ("#48 (quote)", "graded attempts 1-4 MW-09: claimed discount", "f511a1b", "tests/test_graded_replay.py"),
    ("#49", "graded 01a2b0ec/01a2b150: no brand post in the owner-change phase", "7198614", "tests/test_graded_replay.py"),
    ("#50", "graded 01a2b1a7 MW-16: interest read as a pilot request", "7a4aa3b", "tests/test_world_intent.py"),
    ("#48 (hand-off), #51", "graded 01a2b1fb: MW-09 left at contacted; MW-01/02 no_answer", "f64c63a", "tests/test_event_priority.py"),
    ("#48 (hand-off)", "graded 01a2b1fb MW-09: the lead must end handed to the owner", "f64c63a", "tests/test_graded_replay.py"),
]


def git(*a: str, cwd: Path = ROOT) -> str:
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout


def run_tests(tree: Path, test: str, k: int) -> list[str]:
    env = {**os.environ, "OA_NO_MODEL": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    out = []
    for _ in range(k):
        p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", test], cwd=tree,
                           capture_output=True, text=True, env=env, timeout=600)
        out.append("pass" if p.returncode == 0 else "fail")
    return out


def checkout(commit: str, test_src: str, test: str, base: Path) -> Path:
    tree = base / commit
    if tree.exists():
        shutil.rmtree(tree, ignore_errors=True)
    git("worktree", "add", "--detach", "-q", str(tree), commit)
    (tree / test).write_text(test_src, encoding="utf-8")
    fx = ROOT / "tests" / "fixtures" / "graded_01a2af7c.json"
    for d in ("fixtures", "data"):
        dst = tree / "tests" / d / fx.name
        if not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(fx, dst)
    return tree


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--k", type=int, default=3)
    k = ap.parse_args().k
    base = Path(tempfile.mkdtemp(prefix="fix-replay-"))
    rows = []
    try:
        for rows_ref, what, commit, test in FIXES:
            src = git("show", f"{commit}:{test}")
            parent = git("rev-parse", "--short", f"{commit}^").strip()
            res = {}
            for label, c in (("before", parent), ("after", commit)):
                tree = checkout(c, src, test, base)
                res[label] = run_tests(tree, test, k)
                git("worktree", "remove", "--force", str(tree))
            ok = all(x == "fail" for x in res["before"]) and all(x == "pass" for x in res["after"])
            rows.append({"failures": rows_ref, "what": what, "fix": commit, "before_commit": parent, "test": test,
                         "before": res["before"], "after": res["after"], "reproduced": ok})
            print(f"{rows_ref:22} {commit} {test:34} before {res['before']} after {res['after']} {'OK' if ok else 'CHECK'}")
    finally:
        git("worktree", "prune")
        shutil.rmtree(base, ignore_errors=True)
    out = ROOT / "evals" / "results"
    (out / "fix-replay.json").write_text(json.dumps({"k": k, "fixes": rows}, indent=2), encoding="utf-8")
    md = [f"# Fixes before and after, k = {k} (generated by `python -m scripts.fix_replay`)", "",
          "Each test is the version committed with its fix, run on the parent commit (before) and on the fix commit "
          "(after), each in a clean worktree, with no model and no network.", "",
          "| FAILURES.md | What broke | Fix | Test | Before | After | Reproduced |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        md.append(f"| {r['failures']} | {r['what']} | `{r['fix']}` (before `{r['before_commit']}`) | `{r['test']}` | "
                  f"{r['before'].count('fail')}/{k} fail | {r['after'].count('pass')}/{k} pass | {'yes' if r['reproduced'] else 'no'} |")
    n = sum(r["reproduced"] for r in rows)
    md += ["", f"{n} of {len(rows)} reproduced: the test fails every time before its fix and passes every time after.",
           "", NOTE]
    (out / "fix-replay.md").write_text("\n".join(md) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
