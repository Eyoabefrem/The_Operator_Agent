"""Graded runs 01a2b0ec and 01a2b150: questions to people (slow, model-written answers) shared the world
connection with the event writes, and MW-03 was answered only "working" until its deadline passed.
ask_person now has a connection of its own; everything else stays on the shared one."""
import asyncio
import types

from operator_agent.world import World


class FakeConn:
    def __init__(self, name, log):
        self.name, self.log = name, log

    async def call_tool(self, tool, args):
        self.log.append((self.name, tool))
        return types.SimpleNamespace(content=[types.SimpleNamespace(text='{"ok": true}')], isError=False,
                                     structuredContent={"ok": True})


def test_ask_person_has_its_own_connection(tmp_path):
    w = World("http://x/mcp", "tok", data_dir=tmp_path)
    log = []
    w.conn, w.ask_conn = FakeConn("shared", log), FakeConn("ask", log)
    w.roles = {"ask_person": "ask_person", "mail_send": "world_channel_send"}
    asyncio.run(w.call("ask_person", {"persona_id": "owner_ops", "question": "q"}))
    asyncio.run(w.call("world_channel_send", {"channel_id": "c"}))
    asyncio.run(w.call("crm_get_lead", {"lead_id": "c1"}))
    assert log == [("ask", "ask_person"), ("shared", "world_channel_send"), ("shared", "crm_get_lead")]
