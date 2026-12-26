"""FAILURES #51: a world event goes ahead of queued background discovery answers (graded run 01a2b1fb answered MW-01
and MW-02 only after the discovery backlog, and both were graded no_answer). A discovery answer is never starved
beyond its wait limit."""
import threading
import time

import pytest

from operator_agent import runtime as rtmod


class FakeRuntime(rtmod.Runtime):
    def __init__(self):            # only the locking parts of the runtime
        self._run_lock = threading.RLock()
        self._prio = threading.Condition()
        self._urgent = 0
        self.order = []

    def _deliver(self, event):
        self.order.append(event["id"])
        time.sleep(0.2)
        return {"event_id": event["id"]}


def _ev(i, kind):
    return {"id": i, "kind": kind, "at": "2026-12-25T06:00:00Z"}


def test_world_event_goes_before_queued_discovery_answers():
    rt = FakeRuntime()
    lows = [threading.Thread(target=rt.deliver, args=(_ev(f"ask{i}", "discovery_answer"),)) for i in range(4)]
    for t in lows:
        t.start()
        time.sleep(0.02)
    time.sleep(0.05)                       # ask0 is running; ask1-3 wait for the lock
    hi = threading.Thread(target=rt.deliver, args=(_ev("MW-01", "heartbeat"),))
    hi.start()
    for t in lows + [hi]:
        t.join(5)
    assert rt.order[0] == "ask0", rt.order
    assert rt.order[1] == "MW-01", rt.order          # not behind ask1-3
    assert sorted(rt.order) == sorted(["ask0", "ask1", "ask2", "ask3", "MW-01"])


def test_discovery_is_not_starved(monkeypatch):
    monkeypatch.setattr(rtmod, "LOW_WAIT_S", 0.3)
    rt = FakeRuntime()
    rt._urgent = 1                         # a world event that never finishes
    t0 = time.monotonic()
    rt.deliver(_ev("ask", "discovery_answer"))
    assert rt.order == ["ask"] and time.monotonic() - t0 < 2
