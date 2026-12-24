"""The relay worker across a restart (Week 2 lost one delivery per relay restart).

Sim Hours offers a polled item again after 30 s unless it was answered or acked. So the worker
acks only after its reply is stored, ignores a re-offer of an item it is still working on, and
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
        try:                                     # re-offered after 30 s while still working: must be ignored
            await asyncio.wait_for(r.handle(s, item), 2)
        except asyncio.TimeoutError:
            raise AssertionError("a re-offered item was run a second time while the first run was still working")
        assert [x[0] for x in log] == [], "nothing may be replied or acked before the work is done"
        gate.set()
        await first
        assert [x[0] for x in log] == ["endpoint_reply", "endpoint_inbox_ack"]
        assert len(runs) == 1

        # restart: a new worker, same reply file; the item comes again (its reply was lost)
        log2 = []
        r2 = relay.Relay.__new__(relay.Relay)
        r2.done, r2.working, r2.tasks, r2.reply_conn = load_done(), set(), set(), FakeConn(log2)
        await r2.handle(FakeConn(log2), item)
        assert len(runs) == 1, "the tool ran again after a restart"
        assert log2[0][0] == "endpoint_reply" and log2[0][2] == log[0][2]

    asyncio.run(scenario())
    assert (tmp_path / "relay_done.jsonl").exists(), "replies are not kept on disk"
    rec = json.loads((tmp_path / "relay_done.jsonl").read_text().splitlines()[0])
    assert rec["mid"] == "msg-1"
