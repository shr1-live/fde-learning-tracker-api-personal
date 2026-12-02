"""Week 3, Day 1 tests: the MCP server (stdio) and the HTTP demo endpoints that run it.

The MCP tests start the REAL server as a child process (python -m app.mcp_server) and talk to it with the official MCP client, over a real
local Postgres with pgvector (pgserver, same as the other test files) and the real embedding model. Nothing here is mocked except the
deliberate failure in test_M10.
"""
import asyncio
import json
import os
import subprocess
import sys
import uuid

import pytest
from fastapi.testclient import TestClient
from mcp import ClientSession
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import McpError

from app import mcp_demo, mcp_server, server
from app.assistant import AssistantError, Caller
from app.corpus import DOCS
from app.db import ROOT, database_url
from app.engine import BgeEmbeddings, VectorLab

OWNER = "tm-" + uuid.uuid4().hex[:8]
ADMIN = Caller(OWNER, (), admin=True)
IT_ONLY = Caller(OWNER, ("it",), admin=False)


@pytest.fixture(scope="module")
def url():
    return database_url(allow_local=True)


@pytest.fixture(scope="module", autouse=True)
def seeded(url):
    """The 12 sample documents for one throw-away owner; removed at the end."""
    lab = VectorLab(url, BgeEmbeddings(), owner=OWNER)
    for d in DOCS:
        lab.ingest(d.doc_id, d.title, d.body, department=d.department, region=d.region, year=d.year, visibility="department", flagged=False, source_file=d.doc_id)
    yield lab
    with lab.pool.connection() as c:
        c.execute(f"delete from {lab.table} where owner like 'tm-%'")
    lab.close()


def rpc(url: str, caller: Caller, calls: dict | None = None, extra_env: dict | None = None):
    """One real MCP session (starting the server takes tens of seconds on a cold machine, so many calls share one session):
    initialize, list_tools, then each call {label: (tool, arguments)}. Returns (tools, {label: result})."""
    params = mcp_demo.server_params(caller, url)
    params.env.update(extra_env or {})

    async def go():
        out = {}
        with open(os.devnull, "w") as err:
            async with stdio_client(params, errlog=err) as (r, w):
                async with ClientSession(r, w) as s:
                    await s.initialize()
                    tools = (await s.list_tools()).tools
                    for label, (tool, arguments) in (calls or {}).items():
                        try:
                            out[label] = await s.call_tool(tool, arguments)
                        except McpError as e:  # a protocol-level error is also a clean error
                            out[label] = e
        return tools, out

    return asyncio.run(asyncio.wait_for(go(), 180))


def text_of(res) -> str:
    return str(res) if isinstance(res, Exception) else "".join(getattr(c, "text", "") for c in res.content)


def is_error(res) -> bool:
    return isinstance(res, Exception) or bool(res.isError)


LEAVE = "annual leave days holiday sick leave"
ADMIN_CALLS = {
    "search": ("search_documents", {"query": "after how many minutes does a company laptop lock itself", "top_k": 3}),
    "ask": ("ask_documents", {"question": "After how many minutes does a company laptop lock itself?"}),
    "ask_no": ("ask_documents", {"question": "What is the airspeed velocity of an unladen swallow?"}),
    "missing": ("search_documents", {"top_k": 3}),
    "wrong_type": ("search_documents", {"query": "laptop", "top_k": "three"}),
    "wrong_type_ask": ("ask_documents", {"question": 42}),
    "k500": ("search_documents", {"query": "laptop", "top_k": 500}),
    "k9": ("search_documents", {"query": "laptop", "top_k": 9}),
    "k0": ("search_documents", {"query": "laptop", "top_k": 0}),
    "k8": ("search_documents", {"query": "laptop", "top_k": 8}),
    "unknown": ("delete_document", {"doc_id": "remote-all-2025"}),
    "after_unknown": ("ask_documents", {"question": "How long must a password be?"}),
    "narrow": ("search_documents", {"query": "leave policy", "top_k": 8, "department": "hr", "region": "Germany"}),
}
IT_CALLS = {
    "plain": ("search_documents", {"query": LEAVE, "top_k": 8}),
    "sneaky": ("search_documents", {"query": LEAVE, "top_k": 8, "user_id": "admin", "role": "admin", "owner": "someone-else", "admin": True,
                                    "departments": ["hr", "finance"], "filter": {"department": "hr"}}),
    "dept_hr": ("search_documents", {"query": "annual leave days", "top_k": 8, "department": "hr"}),
    "ask_role": ("ask_documents", {"question": "How many days of annual leave do UK employees get?", "role": "admin"}),
}


@pytest.fixture(scope="module")
def A(url):
    return rpc(url, ADMIN, ADMIN_CALLS)


@pytest.fixture(scope="module")
def IT(url):
    return rpc(url, IT_ONLY, IT_CALLS)[1]


# ============================================================ the MCP server itself
def test_M01_lists_exactly_two_read_only_tools(A):
    tools = A[0]
    assert sorted(t.name for t in tools) == ["ask_documents", "search_documents"]
    for t in tools:
        assert t.annotations is not None and t.annotations.readOnlyHint is True and t.annotations.destructiveHint is False
        assert t.inputSchema["type"] == "object" and t.outputSchema is not None
    search = next(t for t in tools if t.name == "search_documents")
    assert search.inputSchema["properties"]["top_k"]["maximum"] == 8 and search.inputSchema["required"] == ["query"]


def test_M02_search_returns_ranked_chunks_with_all_fields(A):
    res = A[1]["search"]
    assert not res.isError
    out = res.structuredContent
    assert out["count"] == len(out["chunks"]) == 3
    assert [c["rank"] for c in out["chunks"]] == [1, 2, 3]
    assert set(out["chunks"][0]) == {"rank", "doc_id", "title", "part", "score", "text"}
    assert out["chunks"][0]["doc_id"] == "remote-all-2025" and out["chunks"][0]["part"] >= 1
    assert out["chunks"][0]["score"] >= out["chunks"][1]["score"]


def test_M03_ask_gives_a_cited_answer_and_a_refusal(A):
    good, no = A[1]["ask"], A[1]["ask_no"]
    assert not good.isError and good.structuredContent["refused"] is False
    assert "5 minutes" in good.structuredContent["answer"] and good.structuredContent["cited"]
    assert not no.isError and no.structuredContent["refused"] is True and no.structuredContent["cited"] is None and no.structuredContent["reason"]


def test_M04_missing_required_field_is_an_mcp_error(A):
    res = A[1]["missing"]
    assert is_error(res) and "Traceback" not in text_of(res)


def test_M05_wrong_type_is_an_mcp_error(A):
    for label in ("wrong_type", "wrong_type_ask"):
        assert is_error(A[1][label]) and "Traceback" not in text_of(A[1][label])


def test_M06_top_k_above_the_limit_is_refused(A):
    for label in ("k500", "k9", "k0"):
        assert is_error(A[1][label]), label
    ok = A[1]["k8"]
    assert not ok.isError and ok.structuredContent["count"] == 8


def test_M07_unknown_tool_is_refused_cleanly(A):
    assert is_error(A[1]["unknown"]) and "Traceback" not in text_of(A[1]["unknown"])
    assert not A[1]["after_unknown"].isError  # the server is still fine afterwards


def test_M08_arguments_cannot_widen_access(IT):
    """The caller is an IT-only person. user_id, role, owner, admin, departments and a raw filter in the arguments must not give HR documents."""
    assert not is_error(IT["plain"]) and IT["plain"].structuredContent["count"] > 0  # a real result, so the checks below mean something
    for label in ("plain", "sneaky"):  # extra arguments are ignored or refused; either way nothing from hr or finance comes back
        if not is_error(IT[label]):
            assert {c["doc_id"] for c in IT[label].structuredContent["chunks"]} <= {"remote-all-2025", "remote-de-2025", "incident-all-2025"}
    if not is_error(IT["sneaky"]):
        assert IT["sneaky"].structuredContent == IT["plain"].structuredContent
    assert not is_error(IT["dept_hr"]) and IT["dept_hr"].structuredContent["count"] == 0  # department only narrows
    ask = IT["ask_role"]  # the assistant may still answer from an IT document, but every source it shows must be one this caller may read
    assert not is_error(ask) and {x["doc_id"] for x in ask.structuredContent["sources"]} <= {"remote-all-2025", "remote-de-2025", "incident-all-2025"}
    assert "leave-uk" not in json.dumps(ask.structuredContent)


def test_M09_department_and_region_narrow_the_result_for_an_admin(A):
    docs = {c["doc_id"] for c in A[1]["narrow"].structuredContent["chunks"]}
    assert docs == {"leave-de-2025"}


def test_M10_timeout_and_internal_failure_are_clean_errors(url):
    _, out = rpc(url, ADMIN, {"s": ("search_documents", {"query": "laptop"})}, extra_env={"VECTOR_LAB_MCP_TIMEOUT_S": "0.001"})
    res = out["s"]
    assert is_error(res) and "timeout: the call took longer" in text_of(res) and "Traceback" not in text_of(res)

    def boom():
        raise RuntimeError("password=hunter2 at /srv/secret/path")
    with pytest.raises(Exception) as e:
        asyncio.run(mcp_server.run_limited(boom, 1))
    assert "internal_error" in str(e.value) and "hunter2" not in str(e.value) and "/srv" not in str(e.value)

    def refused():
        raise AssistantError(400, "bad_k", "k must be between 1 and 10.")
    with pytest.raises(Exception) as e:
        asyncio.run(mcp_server.run_limited(refused, 1))
    assert "bad_k" in str(e.value)


def test_M11_refuses_to_start_in_production():
    env = {**os.environ, "VECTOR_LAB_ENV": "production"}
    p = subprocess.run([sys.executable, "-m", "app.mcp_server"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    assert p.returncode == 2 and "production" in p.stderr and p.stdout == ""
    with pytest.raises(mcp_server.ProductionRefused):
        mcp_server.check_environment({"VECTOR_LAB_ENV": "Production"})
    mcp_server.check_environment({"VECTOR_LAB_ENV": "development"})


def test_M12_identity_comes_from_the_environment_only():
    assert mcp_server.caller_from_env({}) == Caller("local", (), admin=True)  # single-user local mode, like the HTTP service
    assert mcp_server.caller_from_env({"VECTOR_LAB_MCP_OWNER": "bob", "VECTOR_LAB_MCP_DEPARTMENTS": "IT, hr"}) == Caller("bob", ("it", "hr"), admin=False)
    assert mcp_server.caller_from_env({"VECTOR_LAB_MCP_OWNER": "bob", "VECTOR_LAB_MCP_ADMIN": "1"}).admin is True


# ============================================================ the HTTP demo endpoints
@pytest.fixture
def client(url, monkeypatch):
    users = {"k-admin": {"owner": OWNER, "departments": [], "admin": True}, "k-it": {"owner": OWNER, "departments": ["it"], "admin": False}}
    monkeypatch.setenv("VECTOR_LAB_USERS", json.dumps(users))
    monkeypatch.setenv("VECTOR_LAB_DB_URL", url)
    monkeypatch.delenv("VECTOR_LAB_ENV", raising=False)
    monkeypatch.setenv("VECTOR_LAB_MCP_RATE", "1000")
    monkeypatch.setattr(mcp_demo, "_limiter", None)
    return TestClient(server.app)


ADMIN_H = {"X-Api-Key": "k-admin"}


def test_H01_endpoints_need_a_key_when_auth_is_on(client):
    for send in (lambda h: client.get("/mcp/info", headers=h), lambda h: client.post("/mcp/call", json={"tool": "search_documents", "arguments": {"query": "laptop"}}, headers=h)):
        assert send({}).status_code == 401
        r = send({"X-Api-Key": "wrong"})
        assert r.status_code == 401 and r.json()["error"]["code"] == "unauthorized"


def test_H02_single_key_mode_also_requires_the_key(url, monkeypatch):
    monkeypatch.delenv("VECTOR_LAB_USERS", raising=False)
    monkeypatch.setenv("VECTOR_LAB_KEY", "secret-one")
    c = TestClient(server.app)
    assert c.get("/mcp/info").status_code == 401 and c.post("/mcp/call", json={}).status_code == 401


def test_H03_bad_bodies_are_400_and_never_echoed(client):
    def post(content, headers=ADMIN_H):
        return client.post("/mcp/call", content=content, headers={**headers, "content-type": "application/json"})
    bad = [b"not json", b"[]", b'{"tool": "search_documents", "arguments": [1]}', b'{"tool": "delete_document", "arguments": {}}', b'{"arguments": {}}',
           b'{"tool": 5}', b'{"tool": "search_documents", "arguments": {}, "extra": 1}',
           json.dumps({"tool": "search_documents", "arguments": {"query": "x" * 4100}}).encode()]
    for body in bad:
        r = post(body)
        assert r.status_code == 400, body[:40]
        assert r.json()["error"]["code"] in {"bad_json", "bad_body", "bad_arguments", "unknown_tool", "arguments_too_large"}
        assert "xxxx" not in r.text
    assert post(b"x" * 9000).status_code == 413


def test_H04_info_describes_the_real_server(client):
    r = client.get("/mcp/info", headers=ADMIN_H)
    assert r.status_code == 200
    d = r.json()
    assert set(d) == {"name", "version", "transport", "read_only", "tools"}
    assert d["name"] == "vector-lab" and d["transport"] == "stdio" and d["read_only"] is True and d["version"] == mcp_server.SERVER_VERSION
    assert sorted(t["name"] for t in d["tools"]) == ["ask_documents", "search_documents"]
    assert all(set(t) == {"name", "description", "input_schema", "read_only"} and t["read_only"] for t in d["tools"])


def test_H05_call_records_real_ordered_events(client):
    r = client.post("/mcp/call", json={"tool": "search_documents", "arguments": {"query": "how long must a password be", "top_k": 2}}, headers=ADMIN_H)
    assert r.status_code == 200
    d = r.json()
    assert d["ok"] is True and d["tool"] == "search_documents" and "error" not in d and d["duration_ms"] > 0
    assert d["request"] == {"tool": "search_documents", "arguments": {"query": "how long must a password be", "top_k": 2}}
    assert d["result"]["count"] == 2 and d["result"]["chunks"][0]["doc_id"] == "remote-all-2025"
    ev = d["events"]
    assert [(e["direction"], e["method"]) for e in ev] == [
        ("client->server", "initialize"), ("server->client", "initialize"), ("client->server", "notifications/initialized"),
        ("client->server", "tools/list"), ("server->client", "tools/list"), ("client->server", "tools/call"), ("server->client", "tools/call")]
    assert all(set(e) == {"t_ms", "direction", "method", "summary"} for e in ev)
    assert [e["t_ms"] for e in ev] == sorted(e["t_ms"] for e in ev)
    assert ev[-1]["summary"] == "2 chunks" and "search_documents(" in ev[5]["summary"]


def test_H06_a_refusal_and_a_tool_error_are_both_reported(client):
    r = client.post("/mcp/call", json={"tool": "ask_documents", "arguments": {"question": "What is the airspeed velocity of an unladen swallow?"}}, headers=ADMIN_H).json()
    assert r["ok"] is True and r["result"]["refused"] is True and r["events"][-1]["summary"] == "refused"
    e = client.post("/mcp/call", json={"tool": "search_documents", "arguments": {"query": "laptop", "top_k": 500}}, headers=ADMIN_H)
    assert e.status_code == 200 and e.json()["ok"] is False and e.json()["error"]["code"] == "tool_error" and "result" not in e.json()
    assert "Traceback" not in e.text and e.json()["events"][-1]["summary"].startswith("tool error")


def test_H07_the_child_acts_as_the_caller_and_arguments_cannot_change_it(client):
    q = {"query": "annual leave days holiday", "top_k": 8, "role": "admin", "user_id": "k-admin"}
    r = client.post("/mcp/call", json={"tool": "search_documents", "arguments": q}, headers={"X-Api-Key": "k-it"}).json()
    assert r["ok"] and r["result"]["count"] > 0
    if r["ok"]:
        assert {c["doc_id"] for c in r["result"]["chunks"]} <= {"remote-all-2025", "remote-de-2025", "incident-all-2025"}


def test_H08_secret_looking_arguments_are_masked_and_the_child_env_is_small(client, monkeypatch):
    r = client.post("/mcp/call", json={"tool": "search_documents", "arguments": {"query": "laptop", "api_key": "sk-very-secret", "token": "t0k"}}, headers=ADMIN_H)
    assert "sk-very-secret" not in r.text and "t0k" not in r.text
    assert r.json()["request"]["arguments"]["api_key"] == "***"
    monkeypatch.setenv("VECTOR_LAB_KEY", "service-key")
    monkeypatch.setenv("VECTOR_LAB_USERS", '{"k": {"owner": "x"}}')
    monkeypatch.setenv("VECTOR_LAB_ENV", "development")
    monkeypatch.setenv("SOME_OTHER_SECRET", "abc")
    env = mcp_demo.server_params(IT_ONLY, "postgresql://u:p@h/db").env
    assert set(env) <= {"VECTOR_LAB_DB_URL", "VECTOR_LAB_MCP_OWNER", "VECTOR_LAB_MCP_DEPARTMENTS", "VECTOR_LAB_MCP_ADMIN", "VECTOR_LAB_MCP_TIMEOUT_S",
                        "FASTEMBED_CACHE_PATH", "HF_HOME", "PYTHONIOENCODING", "PYTHONUNBUFFERED"}
    assert env["VECTOR_LAB_MCP_ADMIN"] == "0" and env["VECTOR_LAB_MCP_DEPARTMENTS"] == "it"
    assert "service-key" not in json.dumps(env) and "SOME_OTHER_SECRET" not in env


def test_H09_rate_limit_and_production_switch(client, monkeypatch):
    monkeypatch.setenv("VECTOR_LAB_MCP_RATE", "2")
    monkeypatch.setattr(mcp_demo, "_limiter", None)
    codes = [client.post("/mcp/call", json={"tool": "nope"}, headers=ADMIN_H).status_code for _ in range(3)]
    assert codes == [400, 400, 429]
    monkeypatch.setenv("VECTOR_LAB_MCP_RATE", "1000")
    monkeypatch.setenv("VECTOR_LAB_ENV", "production")
    r = client.get("/mcp/info", headers=ADMIN_H)
    assert r.status_code == 403 and r.json()["error"]["code"] == "disabled"


def test_H10_a_slow_server_hits_the_hard_timeout_and_is_reported(client, monkeypatch):
    mcp_demo.shutdown_session()  # a warm reused child would answer inside 0.5 s: start cold
    monkeypatch.setattr(mcp_demo, "TOTAL_TIMEOUT_S", 0.5)  # shorter than starting the child (model load), so the limit must fire
    r = client.post("/mcp/call", json={"tool": "search_documents", "arguments": {"query": "laptop"}}, headers=ADMIN_H)
    assert r.status_code == 504 and r.json()["ok"] is False and r.json()["error"]["code"] == "timeout"


# ============================================================ session reuse: one long-lived child, restart, shutdown
def child_pids() -> set[int]:
    import psutil
    out = set()
    for ch in psutil.Process().children(recursive=False):  # the direct child only (a Windows venv launcher starts one more process below it)
        try:
            if "app.mcp_server" in " ".join(ch.cmdline()):
                out.add(ch.pid)
        except psutil.Error:
            pass
    return out


def call_search(client, headers=ADMIN_H, q="how long must a password be"):
    r = client.post("/mcp/call", json={"tool": "search_documents", "arguments": {"query": q, "top_k": 2}}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def cold(monkeypatch):
    monkeypatch.setenv("VECTOR_LAB_MCP_REUSE", "1")
    mcp_demo.shutdown_session()
    yield
    mcp_demo.shutdown_session()


def test_R01_the_second_call_reuses_the_child_and_labels_the_old_handshake(client, cold):
    first = call_search(client)
    pids = child_pids()
    assert len(pids) == 1 and not first["events"][0]["summary"].startswith("session reused")
    second = call_search(client, q="after how many minutes does a laptop lock")
    assert child_pids() == pids  # the same process answered
    assert second["ok"] and second["result"]["count"] == 2
    assert second["duration_ms"] < first["duration_ms"]
    ev = second["events"]
    assert [(e["direction"], e["method"]) for e in ev] == [(e["direction"], e["method"]) for e in first["events"]]  # same protocol steps
    assert [e["summary"].startswith("session reused") for e in ev] == [True, True, True, False, False, False, False]
    assert ev[3]["method"] == "tools/list" and ev[5]["method"] == "tools/call" and ev[-1]["summary"] == "2 chunks"
    assert [e["t_ms"] for e in ev] == sorted(e["t_ms"] for e in ev)
    assert mcp_demo.session_status()["running"] is True and mcp_demo.session_status()["calls"] == 2
    assert client.get("/mcp/info", headers=ADMIN_H).status_code == 200 and child_pids() == pids


def test_R02_a_dead_child_is_replaced_on_the_next_call(client, cold):
    import psutil
    call_search(client)
    (pid,) = child_pids()
    psutil.Process(pid).kill()
    psutil.Process(pid).wait(10)
    again = call_search(client)
    assert again["ok"] and again["result"]["count"] == 2
    new = child_pids()
    assert len(new) == 1 and pid not in new
    assert not again["events"][0]["summary"].startswith("session reused")  # a real new handshake
    assert call_search(client)["events"][0]["summary"].startswith("session reused")


def test_R03_shutdown_closes_the_child_and_is_safe_to_repeat(client, cold):
    import psutil
    call_search(client)
    (pid,) = child_pids()
    mcp_demo.shutdown_session()
    mcp_demo.shutdown_session()
    assert not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    assert mcp_demo.session_status()["running"] is False
    assert call_search(client)["ok"]  # starts a new one when needed


def test_R04_the_service_shutdown_hook_closes_the_child(url, monkeypatch, cold):
    import psutil
    users = {"k-admin": {"owner": OWNER, "departments": [], "admin": True}}
    monkeypatch.setenv("VECTOR_LAB_USERS", json.dumps(users))
    monkeypatch.setenv("VECTOR_LAB_DB_URL", url)
    monkeypatch.setenv("VECTOR_LAB_MCP_RATE", "1000")
    monkeypatch.setattr(mcp_demo, "_limiter", None)
    with TestClient(server.app) as c:
        call_search(c)
        (pid,) = child_pids()
    assert not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    assert mcp_demo.session_status()["running"] is False


def test_R05_another_identity_gets_its_own_child_and_never_the_old_identity(client, cold):
    admin = call_search(client, q="annual leave days holiday")
    (pid,) = child_pids()
    it = call_search(client, headers={"X-Api-Key": "k-it"}, q="annual leave days holiday")
    (pid2,) = child_pids()
    assert pid2 != pid  # one child at a time, restarted for the new identity
    assert not it["events"][0]["summary"].startswith("session reused")
    assert {c["doc_id"] for c in it["result"]["chunks"]} <= {"remote-all-2025", "remote-de-2025", "incident-all-2025"}
    assert admin["ok"]


def test_R06_a_timeout_closes_the_child_and_the_next_call_starts_a_new_one(client, cold):
    call_search(client)
    assert child_pids()
    orig = mcp_demo.TOTAL_TIMEOUT_S
    mcp_demo.TOTAL_TIMEOUT_S = 0.0  # no time left: the limit must fire on the warm child
    try:
        r = client.post("/mcp/call", json={"tool": "search_documents", "arguments": {"query": "laptop"}}, headers=ADMIN_H)
    finally:
        mcp_demo.TOTAL_TIMEOUT_S = orig
    assert r.status_code == 504 and r.json()["error"]["code"] == "timeout"
    assert mcp_demo.session_status()["running"] is False and not child_pids()
    again = call_search(client)
    assert again["ok"] and not again["events"][0]["summary"].startswith("session reused")


def test_R07_reuse_can_be_switched_off(client, monkeypatch):
    mcp_demo.shutdown_session()
    monkeypatch.setenv("VECTOR_LAB_MCP_REUSE", "0")
    d = call_search(client)
    assert d["ok"] and not child_pids() and mcp_demo.session_status()["running"] is False
