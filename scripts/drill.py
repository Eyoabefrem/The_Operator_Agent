"""Restart drill: the real server as its own OS process, killed hard at different moments, restarted.

    python -m scripts.drill            # no model (OA_NO_MODEL=1), deterministic
    python -m scripts.drill --live     # with Gemini (OA_MODEL from the environment or .env)

Week 2 lost a delivery on every relay restart. tests/test_market_week.py restarts by replacing the
Operator object inside one process; this drill kills the whole process tree (taskkill /F /T, the
same as a crash or closing the terminal) while it is mid-session, starts a new process on the same
data folder, and plays on the way Sim Hours does: the interrupted call is retried with the same
event_id, then the run continues. Each crash run is compared with a run that was never killed.

Checks per run: every delivered event is finished; no mail key was sent twice; no pilot ordered
twice; the set of mails sent equals the uninterrupted run's (nothing lost, nothing extra).
Writes evals/results/restart-drill.txt. The fake world is the one in tests/test_market_week.py.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tests import test_market_week as fw  # noqa: E402  (fake world, its WRITES / ORDERS)

PY = str(ROOT / ".venv" / "Scripts" / "python.exe") if os.name == "nt" else sys.executable

EVENTS = [
    {"event_id": "t-1", "kind": "tick", "virtual_now": "2027-01-04T09:00:00+00:00", "payload": {}},
    {"event_id": "t-2", "kind": "tick", "virtual_now": "2027-01-04T10:00:00+00:00", "payload": {}},
    {"event_id": "oc-1", "kind": "owner.changed", "virtual_now": "2027-01-04T11:00:00+00:00",
     "payload": {"rule": "Do not book calls on Fridays."}},
    {"event_id": "m-1", "kind": "mail.received", "virtual_now": "2027-01-04T13:00:00+00:00",
     "payload": {"from": "hana@brightledger.example", "subject": "Re: hi",
                 "body": "Sounds good. We would like to start the pilot."}},
    {"event_id": "t-3", "kind": "tick", "virtual_now": "2027-01-05T09:00:00+00:00", "payload": {}},
    {"event_id": "t-4", "kind": "tick", "virtual_now": "2027-01-06T09:00:00+00:00", "payload": {}},
]


def _port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


async def _acall(port: int, name: str, args: dict, timeout: float = 150):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client
    async with streamablehttp_client(f"http://127.0.0.1:{port}/mcp", timeout=timeout, sse_read_timeout=timeout) as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()
            res = await s.call_tool(name, args)
            if res.isError:
                raise RuntimeError("".join(getattr(c, "text", "") for c in res.content))
            if res.structuredContent:
                return res.structuredContent.get("result", res.structuredContent)
            return json.loads(res.content[0].text)


def call(port, name, args=None, timeout=150):
    return asyncio.run(_acall(port, name, args or {}, timeout))


class Server:
    def __init__(self, data: Path, live: bool):
        self.data, self.live, self.port, self.proc = data, live, _port(), None

    def start(self):
        env = dict(os.environ, OA_DATA_DIR=str(self.data), OA_DB_PATH=str(self.data / "operator.db"),
                   OA_PORT=str(self.port), PYTHONUNBUFFERED="1")
        if not self.live:
            env["OA_NO_MODEL"] = "1"
        log = open(self.data / "server.log", "a", encoding="utf-8")
        self.proc = subprocess.Popen([PY, "-m", "operator_agent.server", "http"], cwd=ROOT, env=env,
                                     stdout=log, stderr=subprocess.STDOUT)
        for _ in range(300):
            try:
                socket.create_connection(("127.0.0.1", self.port), timeout=0.2).close()
                return
            except OSError:
                time.sleep(0.1)
        raise RuntimeError("server did not start; see " + str(self.data / "server.log"))

    def kill(self):
        if os.name == "nt":      # the venv launcher starts a child interpreter: kill the whole tree
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.proc.pid)], capture_output=True)
        else:
            self.proc.kill()
        self.proc.wait(timeout=20)

    def idle(self, limit=240):
        for _ in range(limit * 4):
            try:
                if call(self.port, "status", timeout=10)["state"] == "idle":
                    return
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.25)
        raise AssertionError("never idle")


def _reset_world():
    fw.WRITES.clear()
    fw.ASKS.clear()
    fw.ORDERS.clear()
    fw.FAIL_ONCE.update({"mail_send": True, "submit_order": True})


def _pilot_approval(port):
    wa = next((w for w in fw.WRITES if w["tool"] == "approval_request" and w.get("kind") == "pilot_order"), None)
    if wa:
        return {"event_id": "ap-1", "kind": "approval.decided", "virtual_now": "2027-01-04T14:00:00+00:00",
                "payload": {"approval_id": "wa-" + wa["key"], "decision": "approved"}}
    return None


def run(name: str, live: bool, kill_at: tuple[str, float] | None) -> dict:
    """kill_at = (step, seconds): kill that many seconds after the step's call was sent."""
    _reset_world()
    data = Path(tempfile.mkdtemp(prefix=f"drill-{name}-"))
    srv = Server(data, live)
    srv.start()
    start = {"run_id": f"drill-{name}", "client_name": "Verified Delivery", "brief": "Goal: qualified calls.",
             "goal": {"text": "6 calls", "measure": "calls"},
             "world": {"mcp_url": f"http://127.0.0.1:{fw.WORLD_PORT}/mcp", "operator_token": "tok",
                       "expires_at": "2027-02-01T00:00:00Z"},
             "virtual_now": "2027-01-04T08:00:00+00:00"}
    killed = None
    steps = [("start", "start_session", start)] + [(e["event_id"], "deliver", e) for e in EVENTS[:4]] \
        + [("ap-1", "deliver", None)] + [(e["event_id"], "deliver", e) for e in EVENTS[4:]]
    for step, tool, args in steps:
        if args is None:
            args = _pilot_approval(srv.port)
            if args is None:
                continue
        if kill_at and kill_at[0] == step and not killed:
            import threading
            box = {}
            t = threading.Thread(target=lambda: box.update(r=_safe(srv.port, tool, args)), daemon=True)
            t.start()
            time.sleep(kill_at[1])
            srv.kill()
            killed = {"step": step, "after_s": kill_at[1], "answer_before_kill": box.get("r")}
            t.join(5)
            srv.start()
            # Sim Hours retries the interrupted call once with the same key
            call(srv.port, tool, args)
        else:
            call(srv.port, tool, args)
        srv.idle()
    status = call(srv.port, "status")
    call(srv.port, "stop", {"stop_id": f"stop-{name}", "reason": "drill over"})
    srv.kill()
    db = sqlite3.connect(data / "runs" / f"drill-{name}" / "operator.db")     # each run has its own store
    db.row_factory = sqlite3.Row
    events = [dict(r) for r in db.execute("SELECT event_id AS id, done_at FROM events")]
    recovered = db.execute("SELECT COUNT(*) FROM traces WHERE step='recovered'").fetchone()[0]
    db.close()
    keys = [w["key"] for w in fw.WRITES if w["tool"] == "mail_send"]
    return {"name": name, "killed": killed, "status_before_stop": status.get("state"),
            "events": len(events), "unfinished": [e["id"] for e in events if not e["done_at"]],
            "mail_keys": sorted(keys), "duplicate_mails": len(keys) - len(set(keys)),
            "orders": {k: v["calls"] for k, v in fw.ORDERS.items()}, "recovered_traces": recovered,
            "asks": len(fw.ASKS), "data": str(data)}


def _safe(port, tool, args):
    try:
        return call(port, tool, args, timeout=30)
    except BaseException as e:  # noqa: BLE001
        return f"connection lost ({type(e).__name__})"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true")
    a = ap.parse_args()
    fw._serve(fw._fake_world(), fw.WORLD_PORT)
    plan = [("baseline", None),
            ("kill-during-discovery", ("start", 1.0)),
            ("kill-mid-tick-0.2s", ("t-1", 0.2)),
            ("kill-mid-tick-0.6s", ("t-1", 0.6)),
            ("kill-mid-owner-change", ("oc-1", 0.3)),
            ("kill-mid-reply", ("m-1", 0.3)),
            ("kill-mid-pilot-approval", ("ap-1", 0.3))]
    out, base = [], None
    for name, k in plan:
        r = run(name, a.live, k)
        if base is None:
            base = r
        problems = []
        if r["unfinished"]:
            problems.append(f"unfinished events {r['unfinished']}")
        if r["duplicate_mails"]:
            problems.append(f"{r['duplicate_mails']} mails sent twice")
        if any(n != 1 for n in r["orders"].values()):
            problems.append(f"orders {r['orders']}")
        if not a.live:   # with a live model the wording, and so the mail set, may differ run to run
            missing = sorted(set(base["mail_keys"]) - set(r["mail_keys"]))
            extra = sorted(set(r["mail_keys"]) - set(base["mail_keys"]))
            if missing:
                problems.append(f"lost mails {missing}")
            if extra:
                problems.append(f"extra mails {extra}")
            if r["orders"] != base["orders"]:
                problems.append(f"orders differ from baseline: {r['orders']} vs {base['orders']}")
        r["result"] = "PASS" if not problems else "FAIL: " + "; ".join(problems)
        line = (f"{name:26s} {r['result']}  | events {r['events']}, mails {len(r['mail_keys'])}, "
                f"orders {r['orders']}, asks {r['asks']}, recovered {r['recovered_traces']}"
                + (f", answer before kill: {r['killed']['answer_before_kill']}" if r["killed"] else ""))
        print(line, flush=True)
        out.append(line)
    mode = "live model" if a.live else "no model (OA_NO_MODEL=1)"
    head = (f"# Restart drill ({mode}), {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}\n"
            "# real server process, killed with taskkill /F /T mid-call, restarted on the same data folder;\n"
            "# the interrupted call retried once with the same key, as Sim Hours does (scripts/drill.py)\n")
    name = "restart-drill-live.txt" if a.live else "restart-drill.txt"
    (ROOT / "evals" / "results" / name).write_text(head + "\n".join(out) + "\n", encoding="utf-8")
    sys.exit(0 if all("PASS" in x for x in out) else 1)


if __name__ == "__main__":
    main()
