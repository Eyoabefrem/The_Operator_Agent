"""FAILURES #50: in a world with its own products, the model's "wants_pilot" on a message that names no pilot or
order is interest, not a pilot request sent to the owner (graded attempt 5, 01a2b1a7, MW-16)."""
import json
from pathlib import Path

from operator_agent.agents.conversation import world_intent

MW16 = next(e for e in json.loads((Path(__file__).parent / "fixtures" / "graded_01a2af7c.json").read_text(encoding="utf-8"))["events"]
            if e["event_id"] == "MW-16")["payload"]["body"]


def test_learning_is_not_a_pilot_request():
    assert world_intent("wants_pilot", MW16, True) == "interested"


def test_a_named_pilot_still_is():
    assert world_intent("wants_pilot", "We would like to start a pilot in week-2.", True) == "wants_pilot"


def test_other_intents_and_legacy_markets_unchanged():
    assert world_intent("wants_call", MW16, True) == "wants_call"
    assert world_intent("wants_pilot", MW16, False) == "wants_pilot"
