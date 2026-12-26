"""The relay worker across a restart (Week 2 lost one delivery per relay restart).

Sim Hours offers a polled item again after 30 s unless it was answered or acked. So the worker
acks only after its reply is stored, answers a re-offer of an item it is still working on (the operator
waits for the first run's result), never keeps a placeholder as the answer, and
answers a re-offered item from its reply file after a restart, without running the tool again.
"""
import asyncio
import json


class FakeConn:
    def __init__(self, log):
        self.log = log

    async def call_tool(self, name, args):
        self.log.append((name, args.get("message_id"), args.get("output")))

        class R:
            isError = False
            structuredContent = {"status": "accepted"}
            content = []
        return R()


def test_relay_ack_after_reply_and_restart(tmp_path, monkeypatch):
    import operator_agent.relay as relay
    monkeypatch.setattr(relay, "DONE_FILE", tmp_path / "relay_done.jsonl", raising=False)
    load_done = getattr(relay, "_load_done", dict)       # (the version before the fix kept replies in memory only)
    runs = []
    gate = asyncio.Event()

    async def fake_call_tool(name, args):
        runs.append((name, args.get("event_id")))
        await gate.wait()
        return {"event_id": args.get("event_id"), "status": "handled", "summary": "ok"}

    monkeypatch.setattr(relay, "call_tool", fake_call_tool)
    item = {"message_id": "msg-1", "kind": "call", "tool": "deliver", "args": {"event_id": "ev-9", "kind": "tick"}}

    async def scenario():
        log = []
        r = relay.Relay.__new__(relay.Relay)
        r.done, r.working, r.tasks, r.reply_conn = load_done(), set(), set(), FakeConn(log)
        s = FakeConn(log)
        first = asyncio.create_task(r.handle(s, item))
        await asyncio.sleep(0.05)
        # Re-offered (Sim Hours re-offers every 30 s) while still working: this offer is answered too, once the
        # operator has the result (graded run 01a2af7c, MW-02: offers 2-4 went unanswered, FAILURES #35). The
        # operator itself never runs the work twice (test_redelivery_waits_for_the_first_run).
        second = asyncio.create_task(r.handle(s, item))
        await asyncio.sleep(0.05)
        assert [x[0] for x in log] == [], "nothing may be replied or acked before the work is done"
        gate.set()
        await first
        await second
        assert [x[0] for x in log].count("endpoint_reply") == 2 and log[0][2] == log[2][2], log

        # restart: a new worker, same reply file; the item comes again (its reply was lost)
        log2 = []
        r2 = relay.Relay.__new__(relay.Relay)
        r2.done, r2.working, r2.tasks, r2.reply_conn = load_done(), set(), set(), FakeConn(log2)
        await r2.handle(FakeConn(log2), item)
        assert len(runs) == 2, "the tool ran again after a restart"
        assert log2[0][0] == "endpoint_reply" and log2[0][2] == log[0][2]

    asyncio.run(scenario())
    assert (tmp_path / "relay_done.jsonl").exists(), "replies are not kept on disk"
    rec = json.loads((tmp_path / "relay_done.jsonl").read_text().splitlines()[0])
    assert rec["mid"] == "msg-1"


def test_a_placeholder_is_never_kept_as_the_answer(tmp_path, monkeypatch):
    """FAILURES #35: the cached "working" placeholder answered every later offer of MW-02."""
    import operator_agent.relay as relay
    from operator_agent.server import PLACEHOLDER
    monkeypatch.setattr(relay, "DONE_FILE", tmp_path / "relay_done.jsonl", raising=False)
    answers = [{"event_id": "ev-1", "status": "accepted", "summary": PLACEHOLDER},
               {"event_id": "ev-1", "status": "accepted", "summary": "reply_received; result call_booked; sent 1"}]

    async def fake_call_tool(name, args):
        return answers.pop(0)
    monkeypatch.setattr(relay, "call_tool", fake_call_tool)
    item = {"message_id": "msg-2", "kind": "call", "tool": "deliver", "args": {"event_id": "ev-1", "kind": "tick"}}

    async def scenario():
        log = []
        r = relay.Relay.__new__(relay.Relay)
        r.done, r.working, r.tasks, r.reply_conn = relay._load_done(), set(), set(), FakeConn(log)
        await r.handle(FakeConn(log), item)
        await r.handle(FakeConn(log), item)
        replies = [x[2] for x in log if x[0] == "endpoint_reply"]
        assert "call_booked" in str(replies[-1]) and "msg-2" in r.done, replies
    asyncio.run(scenario())


def test_redelivery_waits_for_the_first_run(tmp_path, monkeypatch):
    """Two offers of one event while it is running: the work runs once and both get its answer."""
    monkeypatch.setenv("OA_DB_PATH", str(tmp_path / "operator.db"))
    import operator_agent.server as server
    op = server.Operator()
    runs = []

    async def fake_run(eid, ev, args):
        runs.append(eid)
        await asyncio.sleep(0.3)
        op.in_flight.pop(eid, None)
        return {"event_id": eid, "status": "accepted", "summary": "done"}
    monkeypatch.setattr(op, "_run", fake_run)
    monkeypatch.setattr(op, "_map_event", lambda args: {"id": args["event_id"], "kind": "custom", "at": "2027-01-04T09:00:00Z", "data": {}})

    async def scenario():
        a = asyncio.create_task(op.deliver({"event_id": "ev-7", "kind": "custom"}))
        await asyncio.sleep(0.05)
        b = await op.deliver({"event_id": "ev-7", "kind": "custom"})
        assert (await a)["summary"] == "done" and b["summary"] == "done", b
        assert runs == ["ev-7"]
    asyncio.run(scenario())
