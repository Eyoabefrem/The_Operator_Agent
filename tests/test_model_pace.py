"""Free-tier rate limits (FAILURES.md #21): per-minute 429s are waited out, a daily 429 cools the model down."""
import time

from operator_agent import models


def test_429_reading():
    p = models._Pace()
    minute = "429 RESOURCE_EXHAUSTED GenerateRequestsPerMinutePerProjectPerModel-FreeTier Please retry in 6.81s."
    day = "429 RESOURCE_EXHAUSTED GenerateRequestsPerDayPerProjectPerModel-FreeTier Please retry in 7h38m18.9s. 'retryDelay': '27498s'"
    assert p.rate_limited("m1", minute) == 6.81 and not p.cooling("m1")
    assert p.rate_limited("m2", day) is None and p.cooling("m2")
    assert p.rate_limited("m3", "400 INVALID_ARGUMENT") is None and not p.cooling("m3")


def test_window_waits_then_gives_up(monkeypatch):
    monkeypatch.setattr(models, "RPM", 2)
    p = models._Pace()
    assert p.wait_turn("m", 0) and p.wait_turn("m", 0)
    t = time.monotonic()
    assert p.wait_turn("m", 1) is False and time.monotonic() - t < 0.5     # a full window is not waited out past the limit
    p.calls["m"][0] -= 59.5                                                  # the oldest call is about to leave the window
    assert p.wait_turn("m", 2) is True
