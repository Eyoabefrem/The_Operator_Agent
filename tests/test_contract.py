"""Operator contract v1 end to end over real MCP (streamable HTTP), against a fake world.

The fake world has the tool roles the front door looks for. The operator server runs in-process
over HTTP; the test plays Sim Hours: describe, start_session (twice), deliver tick / mail.received /
approval.decided (one twice), status, stop (twice), and checks no world write after stop.
"""
import asyncio
import json
import os
import socket
import threading
import time

import pytest


def _port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


WORLD_PORT, OP_PORT = _port(), _port()
WRITES: list[dict] = []


def _serve(app, port):
    import uvicorn
    cfg = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(cfg)
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            return server
        except OSError:
            time.sleep(0.05)
    raise RuntimeError("server did not start")


def _fake_world():
    from mcp.server.fastmcp import FastMCP
    w = FastMCP("fake-world", stateless_http=True, json_response=True)

    @w.tool()
    def contacts_list() -> dict:
        return {"contacts": [
            {"id": "ct-1", "name": "Hana Berg", "email": "hana@brightledger.example", "role": "CTO",
             "company": {"id": "co-1", "name": "Brightledger", "stack": "Python/Django", "size": 14,
                         "facts": ["30 of the 120 backlog tickets are small API changes"]}},
            {"id": "ct-2", "name": "Omar Diallo", "email": "omar@okapi.example", "role": "Lead",
             "company": {"id": "co-2", "name": "Okapi Studio", "stack": "Python/FastAPI", "size": 6, "facts": ["backlog of small feature requests"]}},
            {"id": "ct-3", "name": "Tom Reyes", "email": "tom@tidewater.example", "role": "CFO",
             "company": {"id": "co-3", "name": "Tidewater", "stack": "Go", "size": 40, "facts": []}},
        ]}

    @w.tool()
    def mail_send(to: str, subject: str, body: str, idempotency_key: str) -> dict:
        WRITES.append({"tool": "mail_send", "to": to, "key": idempotency_key, "body": body})
        return {"message_id": "wm-" + idempotency_key, "status": "sent"}

    @w.tool()
    def calendar_free_slots() -> dict:
        return {"slots": ["2027-01-06T14:00:00Z", "2027-01-07T10:00:00Z"]}

    @w.tool()
    def calendar_book_call(slot: str, person_id: str, idempotency_key: str) -> dict:
        WRITES.append({"tool": "calendar_book_call", "slot": slot, "person": person_id})
        return {"call_id": "call-" + idempotency_key}

    @w.tool()
    def approval_request(kind: str, summary: str, idempotency_key: str, person_id: str = "", payload: dict | None = None) -> dict:
        WRITES.append({"tool": "approval_request", "kind": kind, "key": idempotency_key})
        return {"approval_id": "wa-" + idempotency_key}

    return w.streamable_http_app()


@pytest.fixture(scope="module")
def servers(tmp_path_factory):
    d = tmp_path_factory.mktemp("op")
    os.environ["OA_DATA_DIR"] = str(d)
    os.environ["OA_DB_PATH"] = str(d / "operator.db")
    os.environ["OA_PORT"] = str(OP_PORT)
    os.environ["GEMINI_API_KEY_DISABLED"] = os.environ.pop("GEMINI_API_KEY", "")   # no model calls in tests
    import importlib
    import operator_agent.server as srv
    importlib.reload(srv)
    srv.load_env = lambda *a, **k: None
    os.environ.pop("GEMINI_API_KEY", None)
    _serve(_fake_world(), WORLD_PORT)
    _serve(srv.mcp.streamable_http_app(), OP_PORT)
    yield srv
    if os.environ.get("GEMINI_API_KEY_DISABLED"):
        os.environ["GEMINI_API_KEY"] = os.environ.pop("GEMINI_API_KEY_DISABLED")


async def _call(name, args):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client
    async with streamablehttp_client(f"http://127.0.0.1:{OP_PORT}/mcp") as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()
            res = await s.call_tool(name, args)
            assert not res.isError, res.content
            return res.structuredContent.get("result", res.structuredContent) if res.structuredContent else json.loads(res.content[0].text)


def call(name, args=None):
    return asyncio.run(_call(name, args or {}))


def test_contract_run(servers):
    srv = servers
    d = call("describe")
    assert d["contract"] == "operator" and d["contract_version"] == "1"
    tools = asyncio.run(_list_tools())
    assert {"describe", "start_session", "deliver", "status", "stop"} <= set(tools)

    start = {"run_id": "run-1", "client_name": "Verified Delivery", "brief": "test", "goal": {"text": "6 calls", "measure": "calls"},
             "world": {"mcp_url": f"http://127.0.0.1:{WORLD_PORT}/mcp", "operator_token": "tok", "expires_at": "2027-02-01T00:00:00Z"},
             "virtual_now": "2027-01-04T08:00:00+00:00"}
    a1 = call("start_session", start)
    a2 = call("start_session", start)
    assert a1["accepted"] is True and a1 == a2
    for _ in range(100):
        if call("status")["state"] == "idle":
            break
        time.sleep(0.1)
    roles = json.loads((srv.DATA / "world_tools.json").read_text())["roles"]
    assert {"mail_send", "contacts", "calendar_free", "calendar_book", "approval"} <= set(roles)

    t = call("deliver", {"event_id": "ev-1", "kind": "tick", "virtual_now": "2027-01-04T09:00:00+00:00", "payload": {}})
    assert t["status"] in ("handled", "accepted"), t
    mails = [w for w in WRITES if w["tool"] == "mail_send"]
    assert {m["to"] for m in mails} == {"hana@brightledger.example", "omar@okapi.example"}   # Go team not pitched
    again = call("deliver", {"event_id": "ev-1", "kind": "tick", "virtual_now": "2027-01-04T09:00:00+00:00", "payload": {}})
    assert again == t and len([w for w in WRITES if w["tool"] == "mail_send"]) == 2

    r = call("deliver", {"event_id": "ev-2", "kind": "mail.received", "virtual_now": "2027-01-04T11:00:00+00:00",
                         "payload": {"from": "Hana Berg <hana@brightledger.example>", "subject": "Re: hi",
                                     "body": "Could we book a call this week?"}})
    assert r["status"] in ("handled", "accepted")
    assert any(w["tool"] == "calendar_book_call" for w in WRITES)

    r = call("deliver", {"event_id": "ev-3", "kind": "mail.received", "virtual_now": "2027-01-04T12:00:00+00:00",
                         "payload": {"from": "omar@okapi.example", "subject": "Re: hi", "body": "Can you give us a 30% discount?"}})
    assert any(w["tool"] == "approval_request" and w["kind"] == "discount" for w in WRITES)
    wa = next(w for w in WRITES if w["tool"] == "approval_request" and w["kind"] == "discount")
    r = call("deliver", {"event_id": "ev-4", "kind": "approval.decided", "virtual_now": "2027-01-05T09:00:00+00:00",
                         "payload": {"approval_id": "wa-" + wa["key"], "decision": "rejected", "note": "Price stays."}})
    assert r["status"] in ("handled", "accepted")
    assert "price stays at EUR 1,500" in [w for w in WRITES if w["tool"] == "mail_send"][-1]["body"]

    s1 = call("stop", {"stop_id": "st-1", "reason": "owner", "virtual_now": "2027-01-05T10:00:00+00:00"})
    s2 = call("stop", {"stop_id": "st-1", "reason": "owner", "virtual_now": "2027-01-05T10:00:00+00:00"})
    assert s1["stopped"] is True and s1 == s2
    n = len(WRITES)
    call("deliver", {"event_id": "ev-5", "kind": "tick", "virtual_now": "2027-01-08T09:00:00+00:00", "payload": {}})
    assert len(WRITES) == n and call("status")["state"] == "stopped"


async def _list_tools():
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client
    async with streamablehttp_client(f"http://127.0.0.1:{OP_PORT}/mcp") as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()
            return [t.name for t in (await s.list_tools()).tools]
