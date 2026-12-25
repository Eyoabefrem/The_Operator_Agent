"""A worker restart in the middle of a run (FAILURES #11).

Sim Hours calls start_session once per run. After a restart the new process must reach the open
run's world again by itself, finish an event the old process claimed but did not finish, and send
the answer to the next event through the world's mail tool, once.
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
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError("server did not start")


def _fake_world():
    from mcp.server.fastmcp import FastMCP
    w = FastMCP("fake-world-restart", stateless_http=True, json_response=True)

    @w.tool()
    def contacts_list() -> dict:
        return {"contacts": [{"id": "ct-1", "name": "Hana Berg", "email": "hana@brightledger.example", "role": "CTO",
                              "company": {"id": "co-1", "name": "Brightledger", "stack": "Python/Django", "size": 14,
                                          "facts": ["backlog of small API changes"]}}]}

    @w.tool()
    def mail_send(to: str, subject: str, body: str, idempotency_key: str) -> dict:
        if not any(x["key"] == idempotency_key for x in WRITES):
            WRITES.append({"to": to, "key": idempotency_key})
        return {"message_id": "wm-" + idempotency_key, "status": "sent"}

    @w.tool()
    def calendar_free_slots() -> dict:
        return {"slots": ["2027-01-06T14:00:00Z"]}

    return w.streamable_http_app()


@pytest.fixture(scope="module")
def srv(tmp_path_factory):
    d = tmp_path_factory.mktemp("rs")
    os.environ["OA_DATA_DIR"] = str(d)
    os.environ["OA_DB_PATH"] = str(d / "operator.db")
    os.environ["OA_PORT"] = str(OP_PORT)
    os.environ["OA_NO_MODEL"] = "1"
    import importlib
    import operator_agent.server as server
    importlib.reload(server)
    _serve(_fake_world(), WORLD_PORT)
    _serve(server.mcp.streamable_http_app(), OP_PORT)
    return server


async def _call(name, args):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client
    async with streamablehttp_client(f"http://127.0.0.1:{OP_PORT}/mcp") as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()
            res = await s.call_tool(name, args)
            assert not res.isError, res.content
            if res.structuredContent:
                return res.structuredContent.get("result", res.structuredContent)
            return json.loads(res.content[0].text)


def call(name, args=None):
    return asyncio.run(_call(name, args or {}))


def test_restart_mid_run(srv):
    start = {"run_id": "rs-1", "client_name": "Verified Delivery", "brief": "", "goal": {"text": "calls", "measure": "calls"},
             "world": {"mcp_url": f"http://127.0.0.1:{WORLD_PORT}/mcp", "operator_token": "tok", "expires_at": "2027-02-01T00:00:00Z"},
             "virtual_now": "2027-01-04T08:00:00+00:00"}
    assert call("start_session", start)["accepted"] is True
    for _ in range(100):
        if call("status")["state"] == "idle":
            break
        time.sleep(0.1)
    call("deliver", {"event_id": "t-1", "kind": "tick", "virtual_now": "2027-01-04T09:00:00+00:00", "payload": {}})
    assert [w["to"] for w in WRITES] == ["hana@brightledger.example"]

    # The old process claimed this event and died before finishing it.
    srv.OP.rt.store.claim_event("t-crash", "rs-1", "heartbeat",
                                {"id": "t-crash", "kind": "heartbeat", "at": "2027-01-04T12:00:00+00:00", "session_id": "rs-1", "data": {}},
                                "2027-01-04T12:00:00+00:00")
    srv.OP = srv.Operator()                      # the restart: a new process, no start_session
    r = call("deliver", {"event_id": "m-1", "kind": "mail.received", "virtual_now": "2027-01-04T13:00:00+00:00",
                         "payload": {"from": "hana@brightledger.example", "subject": "Re: hi", "body": "Could we book a call?"}})
    assert r["status"] in ("handled", "accepted"), r
    assert srv.OP.rt.store.event("t-crash")["done_at"], "the claimed event was never finished"
    replies = [w for w in WRITES if w["key"].startswith("reply:")]
    assert len(replies) == 1, f"the answer after the restart did not reach the world's mail: {WRITES}"
