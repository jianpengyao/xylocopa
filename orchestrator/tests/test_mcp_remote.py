"""Remote MCP endpoint (mcp_remote.py): the gates in front of MCP, the tool
tiers, and attention_summary over a throwaway database.

Requests go through Starlette's TestClient with a loopback peer, the way
uvicorn (bound to 127.0.0.1, proxy_headers off) sees traffic from the local
TLS proxy; X-Forwarded-For stands in for the proxy's client-IP header.
"""

import http.server
import json
import os
import shutil
import stat
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from starlette.testclient import TestClient

import env_file
import mcp_remote
import mcp_server
import outside_changes
from models import (Agent, AgentMode, AgentStatus, Base, Message, MessageRole, MessageStatus,
                    Project, Task, TaskStatus)

PORT = 8441
HOST = "127.0.0.1:8441"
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
        s.flush()
        s.add_all([
            _card_msg("a2running0001", "toolu_open", now, answer=None),
            _card_msg("a1unread00001", "toolu_done", now, answer="Plan A"),
            _card_msg("a3stopped0001", "toolu_stale", now, answer=None),
        ])
        s.commit()
    engine.dispose()
    monkeypatch.setattr(mcp_server, "DB_PATH", str(db_path))
    monkeypatch.setattr(mcp_server, "_WriteSession", None)  # rebind writes to this DB
    return db_path


def _card_msg(agent_id, tool_use_id, when, answer):
    item = {
        "type": "ask_user_question", "tool_use_id": tool_use_id, "answer": answer,
        "questions": [
            {"question": "Which plan?", "header": "Plan", "multiSelect": False,
             "options": [{"label": "Plan A", "description": "safe"},
                         {"label": "Plan B", "description": "fast"}]},
            {"question": "Push after?", "header": "Push", "multiSelect": False,
             "options": [{"label": "Yes"}, {"label": "No"}]},
        ],
    }
    return Message(agent_id=agent_id, role=MessageRole.AGENT, content="asks",
                   status=MessageStatus.COMPLETED, tool_use_id=tool_use_id,
                   meta_json=json.dumps({"interactive": [item]}), created_at=when)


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
        assert _rpc(c, "tools/list", token="tdr_wrong").status_code == 401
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
            assert _rpc(c, "tools/list", token="tdr_guess", headers=hdr).status_code == 401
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
            assert _rpc(c, "tools/list", token="tdr_guess", headers=hdr).status_code == 401
        assert _rpc(c, "tools/list", token=token, headers=hdr).status_code == 200


# -- tiers -------------------------------------------------------------------

def test_tiers_are_cumulative():
    read = set(mcp_remote.tools_for_tier("read"))
    inbox = set(mcp_remote.tools_for_tier("inbox"))
    dispatch = set(mcp_remote.tools_for_tier("dispatch"))
    act = set(mcp_remote.tools_for_tier("act"))
    assert {"attention_summary", "agent_list", "session_tail"} <= read
    assert not read & {"task_create", "task_update", "task_dispatch"}
    assert inbox - read == {"task_create", "task_update"}
    assert dispatch - inbox == {"task_dispatch"}
    assert act - dispatch == {"agent_send", "agent_answer"}
    # Nothing that deletes, stops or archives, at any tier.
    for name in act:
        assert not any(v in name for v in ("delete", "archive", "kill", "stop", "drop"))


@pytest.mark.parametrize("tier", ["read", "inbox", "act"])
def test_tools_list_matches_tier(token, tier):
    with _client(tier) as c:
        r = _rpc(c, "tools/list", token=token)
        tools = {t["name"]: t for t in r.json()["result"]["tools"]}
    assert set(tools) == set(mcp_remote.tools_for_tier(tier))
    assert tools["agent_list"]["annotations"]["readOnlyHint"] is True
    if tier != "read":
        assert tools["task_create"]["annotations"]["readOnlyHint"] is False
        assert "project" in tools["task_create"]["inputSchema"]["required"]
    if tier == "act":
        for name in ("agent_send", "agent_answer"):
            assert tools[name]["annotations"]["destructiveHint"] is True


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


def test_attention_lists_a_task_that_came_back_to_the_inbox(token, remote_db):
    """The queue could not start it (project_programs.py). It may be an old task."""
    from project_programs import ProgramsNotAllowed
    reason = ProgramsNotAllowed("a-project-with-quite-a-long-name", []).message
    engine = create_engine(f"sqlite:///{remote_db}")
    with sessionmaker(bind=engine)() as s:
        s.add(Task(id="t3heldback001", project_name="demo", title="tables", status=TaskStatus.INBOX,
                   error_message=reason, created_at=datetime(2026, 1, 1)))
        s.add(Task(id="t4oldfailed01", project_name="demo", title="long ago", status=TaskStatus.FAILED,
                   created_at=datetime(2026, 1, 1)))
        s.commit()
    engine.dispose()
    with _client("read") as c:
        text = _call(c, token, "attention_summary")
        other = _call(c, token, "attention_summary", {"project": "other"})
        for name in ("demo", "Demo"):  # its folder, and what the user sees
            assert "tables · Demo" in _call(c, token, "attention_summary", {"project": name})
    tasks = text.split("## Tasks waiting on the user, last 7 days")[1].split("\n## ")[0]
    assert tasks.startswith(" (2)\n- [INBOX] tables · Demo · id `t3heldback001`\n  error: " + reason + "\n")
    assert "[FAILED] flaky build" in tasks and "later" not in tasks and "long ago" not in tasks
    assert "INBOX: 2" in text and "tables" not in other


def test_task_create_requires_project(token, remote_db):
    with _client("inbox") as c:
        text = _call(c, token, "task_create", {"title": "x", "project": " "})
    assert "`project` is required" in text


def test_attention_lists_open_question_cards(token, remote_db):
    with _client("read") as c:
        text = _call(c, token, "attention_summary")
    waiting = text.split("## Waiting for your answer")[1].split("\n## ")[0]
    assert "(1)" in waiting
    assert "toolu_open" in waiting and "busy-agent" in waiting
    assert "Q1 [Plan] Which plan?" in waiting and "0. Plan A: safe" in waiting
    assert "1. No" in waiting
    assert "toolu_done" not in text      # answered
    assert "toolu_stale" not in text     # agent stopped


def test_texts_of_a_question_are_whole_or_marked(token, remote_db):
    """The user decides by what Claude reads out: the end of a text can be the catch."""
    texts = {"question": "Which tables should " + "really " * 90 + "stay?",
             "label": "Rebuild " + "all " * 40 + "of them",
             "description": "Slow. " * 100 + "It also overwrites runs/final"}
    long = "x" * 1001
    _add_card(remote_db, {"type": "ask_user_question", "questions": [
        {"question": texts["question"], "header": "Tables", "options": [
            {"label": texts["label"], "description": texts["description"]},
            {"label": "None", "description": long}]}]})
    with _client("read") as c:
        waiting = _waiting(c, token)
    assert f"  Q1 [Tables] {texts['question']}\n     0. {texts['label']}: {texts['description']}\n" in waiting
    assert f"     1. None: {long[:-1]}… (cut; full text in the web UI)\n" in waiting


def _add_card(remote_db, item):
    """An unanswered permission card in busy-agent's chat (routers/hooks.py, _ask_with_card)."""
    engine = create_engine(f"sqlite:///{remote_db}")
    with sessionmaker(bind=engine)() as s:
        s.add(Message(agent_id="a2running0001", role=MessageRole.AGENT, content="", status=MessageStatus.COMPLETED,
                      tool_use_id="hookperm-1", created_at=datetime.now(timezone.utc).replace(tzinfo=None),
                      meta_json=json.dumps({"interactive": [{
                          "type": "permission_prompt", "tool_use_id": "hookperm-1", "answer": None, **item}]})))
        s.commit()
    engine.dispose()


def _waiting(client, token):
    text = _call(client, token, "attention_summary")
    return text.split("## Waiting for your answer")[1].split("\n## ")[0]


def _review(folder, names, command="rm -r"):
    change = outside_changes._rules().Change
    return outside_changes.review(command, [change("delete", f"{folder}/{name}", "", "old checkpoints") for name in names])


def test_approval_card_is_read_out_but_cannot_be_answered(token, remote_db, backend, tmp_path):
    """Everything that the user sees on the card. In a chat the answer would come
    from Claude, and what it just read might have talked it into that."""
    for name in ("ckpt_1", "ckpt_2"):
        (tmp_path / name).write_text("x" * 2000)
    review = _review(tmp_path, ["ckpt_1", "ckpt_2"])
    _add_card(remote_db, {"tool_name": "Bash", "summary": review["summary"], "review": review})
    with _client("act") as c:
        waiting = _waiting(c, token)
        reply = _call(c, token, "agent_answer", {
            "agent_id": "a2running0001", "tool_use_id": "hookperm-1", "choices": [0]})
    assert f"""
  approval card: Delete 2 items in {tmp_path} (2 files, 4.0 KB)?
  old checkpoints (2 items in {tmp_path}, 2 files, 4.0 KB)
    ckpt_1: 1 file, 2.0 KB, last changed just now
    ckpt_2: 1 file, 2.0 KB, last changed just now
  Only the user can answer this card, with Allow or Deny in the Tidier web UI
""" in waiting
    assert reply.startswith("Only the user can answer this card") and backend == []


def test_command_on_an_approval_card(token, remote_db, tmp_path):
    """If the list doesn't tell everything, the card shows the command, too."""
    review = _review(tmp_path, ["run_$?"], "for r in $OLD; do\n  rm -r run_$r\ndone")
    _add_card(remote_db, {"tool_name": "Bash", "review": review})
    with _client("read") as c:
        waiting = _waiting(c, token)
    assert "  The whole command:\n    for r in $OLD; do\n      rm -r run_$r\n    done\n" in waiting


def test_long_approval_card_is_cut(token, remote_db, tmp_path):
    names = [f"checkpoint_of_a_run_with_a_long_name_{i:03}" for i in range(180)]
    review = _review(tmp_path, names)
    _add_card(remote_db, {"tool_name": "Bash", "review": review})
    with _client("read") as c:
        waiting = _waiting(c, token)
    assert "Delete 180 items" in waiting and names[0] in waiting and names[-1] not in waiting
    assert "… the rest is on the card\n  Only the user can answer this card" in waiting
    assert len(waiting) < mcp_remote.MAX_CARD_CHARS + 1500


def test_question_of_a_supervised_agent(token, remote_db):
    _add_card(remote_db, {"tool_name": "Bash", "summary": "npm install\n&& npm test"})
    with _client("read") as c:
        assert "  approval card: Bash: npm install && npm test\n" in _waiting(c, token)


# -- is Tidier there? ------------------------------------------------------

@pytest.fixture(params=["up", "down"])
def backend_state(request, monkeypatch):
    """A backend that answers, if only with an error, or a port without one."""
    asked = []

    class Answer(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            asked.append(self.path)
            self.send_error(503)

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Answer)
    monkeypatch.setattr(mcp_remote, "BACKEND_URL", f"http://127.0.0.1:{server.server_port}")
    if request.param == "up":
        threading.Thread(target=server.serve_forever, daemon=True).start()
    else:
        server.server_close()
    yield request.param
    if request.param == "up":
        server.shutdown()
        server.server_close()
        assert set(asked) == {"/api/auth/check"}


def test_health_and_dispatch_notice_a_missing_backend(token, remote_db, backend_state):
    """Both read or write the database, which is there without the backend."""
    with _client("dispatch") as c:
        health = _call(c, token, "system_health")
        first = _call(c, token, "task_dispatch", {"task_id": "t2inbox000001"})
        again = _call(c, token, "task_dispatch", {"task_id": "t2inbox000001"})
        assert "`t2inbox000001`" in _call(c, token, "task_list", {"status": "PENDING"})
    queued = "Task t2inbox000001 (later) is waiting to start."
    if backend_state == "up":
        assert "# Tidier health\n- backend: OK\n- db: OK" in health
        assert first == f"{queued} An agent starts on it within a few seconds."
        assert again == "Task t2inbox000001 is already PENDING; an agent will start on it."
    else:
        assert "- backend: DOWN. The Tidier backend doesn't answer" in health and "\n- db: OK" in health
        assert first.startswith(f"{queued} The Tidier backend doesn't answer") and "few seconds" not in first
        assert first.endswith("queued tasks start only once it is back.") and "doesn't answer" in again


def test_live_agents_are_counted_as_active(remote_db):
    """Under the names that the statuses have."""
    assert "- agents: 3 total, 2 active" in mcp_server.system_health()
    assert "- agents: 3 total, 2 active" in mcp_server.project_get("demo")
    for status in AgentStatus:
        assert status.value in mcp_server.agent_list.__doc__


# -- act tools ---------------------------------------------------------------

@pytest.fixture
def backend(monkeypatch):
    """Stand-in for the loopback backend: records calls, answers 201."""
    calls = []

    def fake(method, path, body=None):
        calls.append((method, path, body))
        return 201, {"id": "m1"}

    monkeypatch.setattr(mcp_remote, "backend_call", fake)
    return calls


def test_agent_send_relays_with_prefix(remote_db, backend):
    out = mcp_remote.agent_send("a2running", "  run the tests\x07 again  ")
    assert backend == [("POST", "/api/agents/a2running0001/messages",
                        {"content": "[via Claude Duet] run the tests again"})]
    assert "busy-agent" in out and "queued" in out


@pytest.mark.parametrize("agent_id, message, expect", [
    ("a2running0001", "   ", "empty"),
    ("a2running0001", "x" * 4001, "limit"),
    ("a2r", "hi", "at least 6"),
    ("a3stopped0001", "hi", "STOPPED"),
    ("zzzzzzzz", "hi", "No agent"),
])
def test_agent_send_refusals(remote_db, backend, agent_id, message, expect):
    assert expect in mcp_remote.agent_send(agent_id, message)
    assert backend == []


def test_agent_send_ambiguous_prefix(remote_db, backend):
    # Two live agents share the 6-char prefix "a2runn": refuse rather than guess.
    engine = create_engine(f"sqlite:///{remote_db}")
    with sessionmaker(bind=engine)() as s:
        s.add(Agent(id="a2runnXXXXXX", project="demo", name="twin", mode=AgentMode.AUTO,
                    status=AgentStatus.IDLE))
        s.commit()
    engine.dispose()
    assert "several agents" in mcp_remote.agent_send("a2runn", "hi")
    assert backend == []


def test_agent_answer_posts_each_question(remote_db, backend):
    out = mcp_remote.agent_answer("a2running0001", "toolu_open", [1, 0])
    assert backend == [
        ("POST", "/api/agents/a2running0001/answer",
         {"tool_use_id": "toolu_open", "type": "ask_user_question",
          "selected_index": 1, "question_index": 0}),
        ("POST", "/api/agents/a2running0001/answer",
         {"tool_use_id": "toolu_open", "type": "ask_user_question",
          "selected_index": 0, "question_index": 1}),
    ]
    assert "Q1 → Plan B" in out and "Q2 → Yes" in out


@pytest.mark.parametrize("tool_use_id, choices, expect", [
    ("toolu_open", [0], "2 question(s)"),
    ("toolu_open", [0, 5], "options 0 to 1"),
    ("toolu_done", [0, 0], "No unanswered card"),
])
def test_agent_answer_validates_against_card(remote_db, backend, tool_use_id, choices, expect):
    assert expect in mcp_remote.agent_answer("a2running0001", tool_use_id, choices)
    assert backend == []


# -- bridge session ----------------------------------------------------------

class FakeBackend:
    """Replaces _http: 401 with a scripted reason until told otherwise."""

    def __init__(self):
        self.reasons = []      # popped per call; "" → 201
        self.tokens = []

    def __call__(self, method, path, body, token):
        self.tokens.append(token)
        reason = self.reasons.pop(0) if self.reasons else ""
        if reason:
            return 401, {"x-auth-reason": reason}, {"detail": reason}
        return 201, {}, {"ok": True}


def _bridge_rows(db_path):
    import sqlite3
    c = sqlite3.connect(db_path)
    try:
        return c.execute("SELECT id, device_label, revoked_at FROM auth_sessions "
                         "ORDER BY created_at").fetchall()
    finally:
        c.close()


@pytest.fixture
def fake_http(monkeypatch, token):
    fake = FakeBackend()
    monkeypatch.setattr(mcp_remote, "_http", fake)
    return fake


def test_bridge_session_created_once_and_reused(remote_db, fake_http):
    assert mcp_remote.backend_call("GET", "/api/x") == (201, {"ok": True})
    assert mcp_remote.backend_call("GET", "/api/x") == (201, {"ok": True})
    rows = _bridge_rows(remote_db)
    assert len(rows) == 1 and rows[0][1] == mcp_remote.BRIDGE_LABEL and rows[0][2] is None
    assert fake_http.tokens[0] == fake_http.tokens[1]
    path = mcp_remote._bridge_file()
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_idle_bridge_session_is_replaced(remote_db, fake_http):
    mcp_remote.backend_call("GET", "/api/x")
    fake_http.reasons = ["idle"]
    assert mcp_remote.backend_call("GET", "/api/x")[0] == 201
    rows = _bridge_rows(remote_db)
    assert len(rows) == 2
    assert rows[0][2] is not None and rows[1][2] is None   # old signed out, new live
    assert fake_http.tokens[-1] != fake_http.tokens[0]


def test_signed_out_bridge_session_stays_out(remote_db, fake_http):
    mcp_remote.backend_call("GET", "/api/x")
    fake_http.reasons = ["revoked"]
    with pytest.raises(mcp_remote.BridgeError, match="bridge-reset"):
        mcp_remote.backend_call("GET", "/api/x")
    assert len(_bridge_rows(remote_db)) == 1   # no new session minted


def test_signed_out_bridge_session_stays_out_when_tidier_forgets_it(remote_db, token, monkeypatch):
    """The real session store: 30 days after a sign-out the next login deletes the
    row, and the stored token is unknown instead of signed out."""
    import auth_store
    from sqlalchemy import text
    engine = create_engine(f"sqlite:///{remote_db}")
    db = sessionmaker(bind=engine)()

    def http(method, path, body, token):
        result = auth_store.authenticate(db, token)
        return (201, {}, {"ok": True}) if result.ok else (401, {"x-auth-reason": result.reason}, {})

    monkeypatch.setattr(mcp_remote, "_http", http)
    assert mcp_remote.backend_call("GET", "/api/x")[0] == 201
    auth_store.revoke_session(db, _bridge_rows(remote_db)[0][0], "user")
    db.execute(text("UPDATE auth_sessions SET revoked_at = revoked_at - 31 * 86400"))
    db.commit()
    auth_store.create_session(db, device_label="phone")
    assert [label for _, label, _ in _bridge_rows(remote_db)] == ["phone"]
    for _ in range(2):
        with pytest.raises(mcp_remote.BridgeError, match="signed out .* or is no longer known .* bridge-reset"):
            mcp_remote.backend_call("GET", "/api/x")
    assert [label for _, label, _ in _bridge_rows(remote_db)] == ["phone"]

    assert mcp_remote.main(["bridge-reset"]) == 0
    assert mcp_remote.backend_call("GET", "/api/x")[0] == 201
    # One that only expired is still replaced by itself.
    db.execute(text("UPDATE auth_sessions SET expires_at = expires_at - 100 * 86400"))
    db.commit()
    assert mcp_remote.backend_call("GET", "/api/x")[0] == 201
    db.close()
    engine.dispose()


def test_bridge_reset_signs_out(remote_db, fake_http):
    mcp_remote.backend_call("GET", "/api/x")
    assert mcp_remote.revoke_bridge()
    assert _bridge_rows(remote_db)[0][2] is not None
    assert not os.path.exists(mcp_remote._bridge_file())


# -- start --------------------------------------------------------------------

def test_serves_without_secrets(tmp_path, monkeypatch):
    """The process that the internet can reach has no keys, whoever starts it."""
    env = tmp_path / "dot-env"
    env.write_text("OPENAI_API_KEY=s1\nVAPID_PRIVATE_KEY=s2\nANTHROPIC_API_KEY=s3\nAUTH_SESSION_MAX_DAYS=30\n")
    monkeypatch.setattr(env_file, "ENV_PATH", str(env))
    for name, value in {"OPENAI_API_KEY": "s1", "HF_TOKEN": "s4", "TIDIER_AGENT_ID": "s5", "TIDIER_HOOK_NONCE": "s6",
                        "CLAUDE_CODE_MESSAGING_TOKEN": "s7", "TIDIER_REMOTE_MCP_TIER": "read"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("TIDIER_REMOTE_MCP_NO_SECRETS", raising=False)
    started = []

    def execve(path, argv, env):
        started.append((argv[1:], env))
        raise SystemExit

    monkeypatch.setattr(os, "execve", execve)
    with pytest.raises(SystemExit):
        mcp_remote.main(["serve", "--port", "1"])
    (argv, env), = started
    assert argv == [mcp_remote.__file__, "serve", "--port", "1"]
    assert not {"s1", "s2", "s3", "s4", "s5", "s6", "s7"} & set(env.values())
    # Empty, not missing: python-dotenv doesn't overwrite what is there.
    assert {env[name] for name in ("OPENAI_API_KEY", "VAPID_PRIVATE_KEY", "ANTHROPIC_API_KEY")} == {""}
    assert env["TIDIER_REMOTE_MCP_TIER"] == "read" and env["PATH"] == os.environ["PATH"]
    assert "TIDIER_REMOTE_MCP_NO_SECRETS" in env  # so that it isn't started a third time


@pytest.mark.parametrize("setting, folder", [
    (None, "/box/logs"), ("my-logs", "/box/my-logs"), ("/var/log/tidier", "/var/log/tidier")])
def test_logs_go_where_the_settings_say(setting, folder):
    """The same folder as that of the backend (log_config.py)."""
    env = {**os.environ, "TIDIER_ROOT": "/box", "LOG_DIR": setting}
    done = subprocess.run([sys.executable, "-c", "import mcp_remote; print(mcp_remote.LOG_DIR)"],
                          env={k: v for k, v in env.items() if v is not None}, capture_output=True, text=True,
                          timeout=30, check=True, cwd=os.path.dirname(mcp_remote.__file__))
    assert done.stdout.strip() == folder


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
@pytest.mark.parametrize("settings, expect", [
    ("PORT=8440\n", None),
    ("TIDIER_REMOTE_MCP_PUBLIC_HOST=\nTIDIER_REMOTE_MCP_TIER=act\n", None),
    ("PORT=8081\nOPENAI_API_KEY=s1\nTIDIER_REMOTE_MCP_PUBLIC_HOST=box.example.ts.net\nTIDIER_REMOTE_MCP_TIER=act\n", {
        "PORT": "8081", "TIDIER_REMOTE_MCP_PUBLIC_HOST": "box.example.ts.net", "TIDIER_REMOTE_MCP_TIER": "act",
        "TIDIER_REMOTE_MCP_PORT": "", "TIDIER_REMOTE_MCP_ALLOW_CIDRS": ""}),
    ("TIDIER_REMOTE_MCP_PUBLIC_HOST=  # my workstation\n", None),
    ("TIDIER_REMOTE_MCP_PUBLIC_HOST=box.example.ts.net  # my workstation\nTIDIER_REMOTE_MCP_TIER=read # for now\n", {
        "PORT": "8440", "TIDIER_REMOTE_MCP_PUBLIC_HOST": "box.example.ts.net", "TIDIER_REMOTE_MCP_TIER": "read",
        "TIDIER_REMOTE_MCP_PORT": "", "TIDIER_REMOTE_MCP_ALLOW_CIDRS": ""}),
])
def test_runs_only_if_the_settings_have_its_host(tmp_path, settings, expect):
    for name in ("ecosystem.config.cjs", "brand.json"):
        shutil.copy(os.path.join(os.path.dirname(__file__), "..", "..", name), tmp_path)
    (tmp_path / ".env").write_text(settings)
    done = subprocess.run(["node", "-p", "JSON.stringify(require('./ecosystem.config.cjs').apps)"], cwd=tmp_path,
                          capture_output=True, text=True, timeout=30, check=True)
    apps = {app["name"]: app for app in json.loads(done.stdout)}
    assert list(apps)[:2] == ["tidier-backend", "tidier-frontend"]
    assert apps.get("tidier-remote-mcp", {}).get("env") == expect
