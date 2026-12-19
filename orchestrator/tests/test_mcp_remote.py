"""Remote MCP endpoint (mcp_remote.py): the gates in front of MCP, the tool
tiers, and attention_summary over a throwaway database.

Requests go through Starlette's TestClient with a loopback peer, the way
uvicorn (bound to 127.0.0.1, proxy_headers off) sees traffic from the local
TLS proxy; X-Forwarded-For stands in for the proxy's client-IP header.
"""

import os
import stat
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from starlette.testclient import TestClient

import mcp_remote
import mcp_server
from models import Agent, AgentMode, AgentStatus, Base, Project, Task, TaskStatus

PORT = 8092
HOST = "127.0.0.1:8092"
ANTHROPIC_IP = "160.79.105.7"


@pytest.fixture
def remote_db(tmp_path, monkeypatch):
    """A file DB with the real schema, plugged into mcp_server's read path."""
    db_path = tmp_path / "orchestrator.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with Session() as s:
        s.add(Project(name="demo", display_name="Demo", path=str(tmp_path / "demo")))
        s.flush()
        s.add_all([
            Agent(id="a1unread00001", project="demo", name="finished-agent", mode=AgentMode.AUTO,
                  status=AgentStatus.IDLE, unread_count=2, last_message_preview="done: tests pass",
                  last_message_at=now),
            Agent(id="a2running0001", project="demo", name="busy-agent", mode=AgentMode.AUTO,
                  status=AgentStatus.EXECUTING, last_message_at=now),
            Agent(id="a3stopped0001", project="demo", name="old-agent", mode=AgentMode.AUTO,
                  status=AgentStatus.STOPPED, last_message_at=now - timedelta(days=3)),
            Task(id="t1failed00001", project_name="demo", title="flaky build",
                 status=TaskStatus.FAILED, error_message="exit 1", created_at=now),
            Task(id="t2inbox000001", project_name="demo", title="later",
                 status=TaskStatus.INBOX, created_at=now),
        ])
        s.commit()
    engine.dispose()
    monkeypatch.setattr(mcp_server, "DB_PATH", str(db_path))
    return db_path


@pytest.fixture
def token(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_remote, "STATE_DIR", str(tmp_path / "remote_mcp"))
    return mcp_remote.new_token()


def _client(tier="inbox", allow_cidrs=None):
    app = mcp_remote.build_app(tier, "box.example.ts.net", PORT, allow_cidrs)
    return TestClient(app, base_url=f"http://{HOST}", client=("127.0.0.1", 50000))


def _rpc(c, method, params=None, token=None, headers=None):
    h = {"Accept": "application/json, text/event-stream",
         "Content-Type": "application/json", "Host": HOST}
    if token:
        h["Authorization"] = f"Bearer {token}"
    h.update(headers or {})
    return c.post("/mcp", headers=h,
                  json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})


def _call(c, token, name, arguments=None):
    r = _rpc(c, "tools/call", {"name": name, "arguments": arguments or {}}, token=token)
    assert r.status_code == 200, r.text
    return r.json()["result"]["content"][0]["text"]


# -- token storage -----------------------------------------------------------

def test_token_stored_as_hash_only_with_0600(token):
    path = mcp_remote._token_file()
    content = open(path).read()
    assert token not in content
    assert content.strip() == mcp_remote._hash_token(token)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert mcp_remote.token_ok(token)
    assert not mcp_remote.token_ok(token + "x")
    assert not mcp_remote.token_ok("")


def test_revoke_refuses_immediately(token, remote_db):
    with _client() as c:
        assert _rpc(c, "tools/list", token=token).status_code == 200
        assert mcp_remote.revoke_token()
        assert _rpc(c, "tools/list", token=token).status_code == 401


# -- gates -------------------------------------------------------------------

def test_missing_or_wrong_token_is_401(token):
    with _client() as c:
        r = _rpc(c, "tools/list")
        assert r.status_code == 401
        assert r.headers["www-authenticate"].startswith("Bearer")
        assert _rpc(c, "tools/list", token="xyr_wrong").status_code == 401
        assert _rpc(c, "tools/list", headers={"Authorization": token}).status_code == 401


def test_ip_gate_runs_before_auth(token):
    with _client() as c:
        # A proxied request from outside Anthropic's ranges is refused even with the token.
        r = _rpc(c, "tools/list", token=token, headers={"X-Forwarded-For": "8.8.8.8"})
        assert r.status_code == 403
        # Only the proxy's own (last) entry counts: a client-supplied prefix can't spoof it.
        r = _rpc(c, "tools/list", token=token,
                 headers={"X-Forwarded-For": f"{ANTHROPIC_IP}, 8.8.8.8"})
        assert r.status_code == 403
        r = _rpc(c, "tools/list", token=token, headers={"X-Forwarded-For": ANTHROPIC_IP})
        assert r.status_code == 200


def test_allow_any_skips_ip_gate_but_not_auth(token):
    with _client(allow_cidrs="any") as c:
        assert _rpc(c, "tools/list", headers={"X-Forwarded-For": "8.8.8.8"}).status_code == 401


def test_only_mcp_path_answers(token):
    with _client() as c:
        h = {"Host": HOST, "Authorization": f"Bearer {token}"}
        assert c.get("/", headers=h).status_code == 404
        assert c.get("/api/agents", headers=h).status_code == 404
        assert c.get("/healthz", headers={"Host": HOST}).status_code == 200
        # health is for this machine only, not through the proxy
        assert c.get("/healthz", headers={"Host": HOST,
                                          "X-Forwarded-For": ANTHROPIC_IP}).status_code == 404


def test_unknown_host_header_rejected(token):
    with _client() as c:
        r = _rpc(c, "tools/list", token=token, headers={"Host": "evil.example.com"})
        assert r.status_code == 421


def test_repeated_bad_tokens_throttled(token):
    with _client(allow_cidrs="any") as c:
        hdr = {"X-Forwarded-For": "203.0.113.9"}
        for _ in range(mcp_remote.AUTH_FAIL_LIMIT):
            assert _rpc(c, "tools/list", token="xyr_guess", headers=hdr).status_code == 401
        # Locked out for that IP, even with the right token …
        assert _rpc(c, "tools/list", token=token, headers=hdr).status_code == 429
        # … but not for others.
        other = {"X-Forwarded-For": "198.51.100.1"}
        assert _rpc(c, "tools/list", token=token, headers=other).status_code == 200


def test_shared_anthropic_egress_never_throttled(token):
    # Any Claude user can aim a connector at this URL; bad tokens arriving
    # through Anthropic's shared egress must not lock out the real connector.
    with _client() as c:
        hdr = {"X-Forwarded-For": ANTHROPIC_IP}
        for _ in range(mcp_remote.AUTH_FAIL_LIMIT + 5):
            assert _rpc(c, "tools/list", token="xyr_guess", headers=hdr).status_code == 401
        assert _rpc(c, "tools/list", token=token, headers=hdr).status_code == 200


# -- tiers -------------------------------------------------------------------

def test_tiers_are_cumulative():
    read = set(mcp_remote.tools_for_tier("read"))
    inbox = set(mcp_remote.tools_for_tier("inbox"))
    dispatch = set(mcp_remote.tools_for_tier("dispatch"))
    assert {"attention_summary", "agent_list", "session_tail"} <= read
    assert not read & {"task_create", "task_update", "task_dispatch"}
    assert inbox - read == {"task_create", "task_update"}
    assert dispatch - inbox == {"task_dispatch"}
    # Nothing that deletes, stops or messages agents, at any tier.
    for name in dispatch:
        assert not any(v in name for v in ("delete", "archive", "kill", "stop", "message", "send"))


@pytest.mark.parametrize("tier", ["read", "inbox"])
def test_tools_list_matches_tier(token, tier):
    with _client(tier) as c:
        r = _rpc(c, "tools/list", token=token)
        tools = {t["name"]: t for t in r.json()["result"]["tools"]}
    assert set(tools) == set(mcp_remote.tools_for_tier(tier))
    assert tools["agent_list"]["annotations"]["readOnlyHint"] is True
    if tier == "inbox":
        assert tools["task_create"]["annotations"]["readOnlyHint"] is False
        assert "project" in tools["task_create"]["inputSchema"]["required"]


# -- tools -------------------------------------------------------------------

def test_attention_summary(token, remote_db):
    with _client("read") as c:
        text = _call(c, token, "attention_summary")
    finished = text.split("## Finished, unread replies")[1].split("##")[0]
    running = text.split("## Running now")[1].split("##")[0]
    assert "finished-agent" in finished and "done: tests pass" in finished
    assert "busy-agent" in running
    assert "old-agent" not in text
    assert "[FAILED] flaky build" in text and "exit 1" in text
    assert "INBOX: 1" in text


def test_task_create_requires_project(token, remote_db):
    with _client("inbox") as c:
        text = _call(c, token, "task_create", {"title": "x", "project": " "})
    assert "`project` is required" in text
