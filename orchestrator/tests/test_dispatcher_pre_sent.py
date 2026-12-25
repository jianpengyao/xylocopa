"""Tests for the pre-sent dispatch flow in agent_dispatcher.

Covers dispatch_pending_message and _dispatch_tmux_scheduled reading
from the display_writer pre-sent index and promoting to DB sent rows
via _promote_pre_sent_to_sent.

These tests monkey-patch:
- `agent_dispatcher.send_tmux_message` / `verify_tmux_pane` to avoid real tmux.
- `agent_dispatcher.SessionLocal` and `display_writer.SessionLocal` to bind to
  the test's in-memory engine.
- `websocket.ws_manager.broadcast` to a no-op.
"""

import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.orm import sessionmaker

from models import (
    Agent,
    AgentMode,
    AgentStatus,
    Message,
    MessageRole,
    MessageStatus,
    Project,
)


def _fresh_agent_id() -> str:
    return uuid.uuid4().hex[:12]


def _mk_entry(msg_id: str, content: str = "hello",
              status: str = "queued",
              scheduled_at: str | None = None,
              created_at: str | None = None) -> dict:
    return {
        "id": msg_id,
        "role": "USER",
        "content": content,
        "source": "web",
        "status": status,
        "created_at": created_at or datetime.now(timezone.utc).isoformat(),
        "scheduled_at": scheduled_at,
        "metadata": None,
    }


@pytest.fixture()
def ad_env(db_engine, monkeypatch):
    """Wire dispatcher + display_writer to the test engine, disable WS + tmux."""
    from display_writer import (
        DISPLAY_DIR,
        _display_path,
        _pre_sent_index,
        _pre_sent_index_ready,
        _pre_sent_lock,
    )
    Session = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)

    # Route both modules' SessionLocal usage to the test engine.
    monkeypatch.setattr("agent_dispatcher.SessionLocal", Session)
    monkeypatch.setattr("database.SessionLocal", Session)
    monkeypatch.setattr("display_writer.SessionLocal", Session)

    # Avoid real ws/broadcast side-effects.
    async def _noop_broadcast(*args, **kwargs):
        return 0
    monkeypatch.setattr("websocket.ws_manager.broadcast", _noop_broadcast)

    # Default tmux stubs — tests override as needed.
    monkeypatch.setattr("agent_dispatcher.verify_tmux_pane", lambda _pane: True)
    panes = {"%42": {"is_orchestrator": False}}
    monkeypatch.setattr("agent_dispatcher._build_tmux_claude_map", lambda: panes)
    sent: list[tuple[str, str]] = []
    from agent_dispatcher import send_tmux_message as real_send

    def _send(pane: str, text: str) -> bool:
        sent.append((pane, text))
        return True
    monkeypatch.setattr("agent_dispatcher.send_tmux_message", _send)

    os.makedirs(DISPLAY_DIR, exist_ok=True)

    # Collect agent ids created by tests so we can clean up file + index.
    created_ids: list[str] = []

    def _mk_agent(status=AgentStatus.IDLE, tmux_pane="%42") -> str:
        db = Session()
        try:
            # Create a project if one doesn't exist.
            proj_name = "test-proj-pre"
            if not db.query(Project).filter_by(name=proj_name).first():
                db.add(Project(
                    name=proj_name, display_name="Test", path="/tmp/tp-pre",
                ))
                db.flush()  # satisfy FK before inserting the agent row
            aid = _fresh_agent_id()
            db.add(Agent(
                id=aid,
                project=proj_name,
                name="Test Agent",
                mode=AgentMode.AUTO,
                status=status,
                tmux_pane=tmux_pane,
                model="claude-opus-4-7",
            ))
            db.commit()
            created_ids.append(aid)
            return aid
        finally:
            db.close()

    ctx = {
        "Session": Session,
        "sent": sent,
        "real_send": real_send,
        "panes": panes,
        "mk_agent": _mk_agent,
    }
    yield ctx

    # Teardown — drop file + index residue for each agent.
    for aid in created_ids:
        try:
            os.unlink(_display_path(aid))
        except FileNotFoundError:
            pass
        with _pre_sent_lock:
            _pre_sent_index.pop(aid, None)
            _pre_sent_index_ready.discard(aid)


def _make_dispatcher():
    from unittest.mock import MagicMock
    from worker_manager import WorkerManager
    from agent_dispatcher import AgentDispatcher

    d = AgentDispatcher(MagicMock(spec=WorkerManager))
    # Prevent stray WS emits during tests — drop any coroutine/dict.
    def _drop(coro_or_dict):
        if hasattr(coro_or_dict, "close"):
            try:
                coro_or_dict.close()
            except Exception:
                pass
    d._emit = _drop
    return d


# ---------------------------------------------------------------------------
# dispatch_pending_message
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_dispatch_pending_promotes_pre_sent(ad_env):
    """dispatch_pending_message promotes the first queued _pre_sent entry to sent."""
    from display_writer import pre_sent_create, pre_sent_get, _display_path

    agent_id = ad_env["mk_agent"]()
    msg_id = uuid.uuid4().hex[:12]
    pre_sent_create(agent_id, _mk_entry(msg_id, content="ping"))

    d = _make_dispatcher()
    await d.dispatch_pending_message(agent_id)

    # Tmux send should have been invoked once.
    assert ad_env["sent"] == [("%42", "ping")]

    # DB row inserted with the same id, status=QUEUED (legacy "sent"), display_seq set.
    db = ad_env["Session"]()
    try:
        row = db.get(Message, msg_id)
        assert row is not None
        assert row.agent_id == agent_id
        assert row.role == MessageRole.USER
        assert row.status == MessageStatus.SENT
        assert row.source == "web"
        assert row.display_seq is not None
        assert row.delivered_at is None
        assert row.jsonl_uuid is None
    finally:
        db.close()

    # Pre-delivery index no longer has it.
    assert pre_sent_get(agent_id, msg_id) is None

    # File ends with a non-_pre_sent line carrying status=sent + seq.
    import json
    with open(_display_path(agent_id)) as f:
        lines = [json.loads(l) for l in f.read().splitlines() if l.strip()]
    # Last line is the sent line; the line before is the tombstone of the _pre_sent entry.
    sent_line = lines[-1]
    assert sent_line["id"] == msg_id
    assert sent_line["status"] == "sent"
    assert sent_line.get("_queued") is None
    assert sent_line.get("_pre") is None
    assert sent_line.get("_pre_sent") is None
    assert sent_line["seq"] == row.display_seq


@pytest.mark.anyio
async def test_message_that_waited_while_the_folder_was_renamed(ad_env, tmp_path):
    """The agent opens the attached file by the path in the message."""
    from display_writer import pre_sent_create

    agent_id = ad_env["mk_agent"]()
    uploads = tmp_path / "now" / ".tidier" / "uploads"
    uploads.mkdir(parents=True)
    (uploads / "a1b2_a.png").touch()
    with ad_env["Session"]() as db:
        db.get(Project, "test-proj-pre").path = str(tmp_path / "now")
        db.commit()
    text = f"Look [Attached file: {tmp_path}/%s/.tidier/uploads/a1b2_a.png]"
    pre_sent_create(agent_id, _mk_entry("waits1", content=text % "before"))
    await _make_dispatcher().dispatch_pending_message(agent_id)
    assert ad_env["sent"] == [("%42", text % "now")]
    with ad_env["Session"]() as db:
        assert db.get(Message, "waits1").content == text % "now"


@pytest.mark.anyio
async def test_dispatch_pending_skips_when_agent_busy(ad_env):
    """When the agent is EXECUTING, the queued entry stays untouched."""
    from display_writer import pre_sent_create, pre_sent_get

    agent_id = ad_env["mk_agent"](status=AgentStatus.EXECUTING)
    msg_id = uuid.uuid4().hex[:12]
    pre_sent_create(agent_id, _mk_entry(msg_id))

    d = _make_dispatcher()
    await d.dispatch_pending_message(agent_id)

    # Nothing sent; DB row not created; pre_sent still present.
    assert ad_env["sent"] == []
    db = ad_env["Session"]()
    try:
        assert db.get(Message, msg_id) is None
    finally:
        db.close()
    assert pre_sent_get(agent_id, msg_id) is not None


@pytest.mark.anyio
async def test_dispatch_pending_skips_scheduled_entries(ad_env):
    """Entries with scheduled_at are not touched by dispatch_pending_message."""
    from display_writer import pre_sent_create, pre_sent_get

    agent_id = ad_env["mk_agent"]()
    msg_id = uuid.uuid4().hex[:12]
    future = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
    pre_sent_create(
        agent_id,
        _mk_entry(msg_id, status="scheduled", scheduled_at=future),
    )

    d = _make_dispatcher()
    await d.dispatch_pending_message(agent_id)

    assert ad_env["sent"] == []
    assert pre_sent_get(agent_id, msg_id) is not None


# ---------------------------------------------------------------------------
# _dispatch_tmux_scheduled
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_dispatch_scheduled_picks_due_entries(ad_env):
    """_dispatch_tmux_scheduled promotes scheduled entries whose time has come.

    Marked async so an event loop is available for the `asyncio.ensure_future`
    call that ships the message_sent WS event (we stubbed the broadcast).
    """
    from display_writer import pre_sent_create, pre_sent_get

    agent_id = ad_env["mk_agent"]()
    msg_id = uuid.uuid4().hex[:12]
    past = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
    pre_sent_create(
        agent_id,
        _mk_entry(msg_id, content="scheduled hi", status="scheduled",
                  scheduled_at=past),
    )

    d = _make_dispatcher()
    db = ad_env["Session"]()
    try:
        d._dispatch_tmux_scheduled(db)
        db.commit()
    finally:
        db.close()

    assert ad_env["sent"] == [("%42", "scheduled hi")]
    db = ad_env["Session"]()
    try:
        row = db.get(Message, msg_id)
        assert row is not None
        assert row.status == MessageStatus.SENT
        assert row.display_seq is not None
    finally:
        db.close()
    assert pre_sent_get(agent_id, msg_id) is None


@pytest.mark.anyio
async def test_dispatch_scheduled_skips_future_entries(ad_env):
    """Entries with scheduled_at in the future stay in the index."""
    from display_writer import pre_sent_create, pre_sent_get

    agent_id = ad_env["mk_agent"]()
    msg_id = uuid.uuid4().hex[:12]
    future = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
    pre_sent_create(
        agent_id,
        _mk_entry(msg_id, status="scheduled", scheduled_at=future),
    )

    d = _make_dispatcher()
    db = ad_env["Session"]()
    try:
        d._dispatch_tmux_scheduled(db)
    finally:
        db.close()

    assert ad_env["sent"] == []
    assert pre_sent_get(agent_id, msg_id) is not None


# ---------------------------------------------------------------------------
# next_dispatch_seq
# ---------------------------------------------------------------------------

def test_next_dispatch_seq_considers_pre_sent(ad_env):
    """next_dispatch_seq returns max(db, pre_sent) + 1."""
    from display_writer import pre_sent_create
    from agent_dispatcher import AgentDispatcher

    agent_id = ad_env["mk_agent"]()

    # DB row with dispatch_seq=3.
    db = ad_env["Session"]()
    try:
        db.add(Message(
            id="dbmsgxxxxxxx",
            agent_id=agent_id,
            role=MessageRole.USER,
            content="done",
            status=MessageStatus.COMPLETED,
            source="web",
            dispatch_seq=3,
            display_seq=1,
        ))
        db.commit()
    finally:
        db.close()

    # Pre-delivery with a higher dispatch_seq=7.
    entry = _mk_entry(uuid.uuid4().hex[:12])
    entry["dispatch_seq"] = 7
    pre_sent_create(agent_id, entry)

    db = ad_env["Session"]()
    try:
        nxt = AgentDispatcher.next_dispatch_seq(db, agent_id)
        assert nxt == 8
    finally:
        db.close()


def test_next_dispatch_seq_defaults_to_one(ad_env):
    """With no rows and no pre-sent entries, next_dispatch_seq returns 1."""
    from agent_dispatcher import AgentDispatcher

    agent_id = ad_env["mk_agent"]()
    db = ad_env["Session"]()
    try:
        assert AgentDispatcher.next_dispatch_seq(db, agent_id) == 1
    finally:
        db.close()


# ---------------------------------------------------------------------------
# A message is typed once, whatever goes wrong
# ---------------------------------------------------------------------------

def _due(msg_id):
    past = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
    return _mk_entry(msg_id, content="deploy it", status="scheduled", scheduled_at=past)


async def _try_to_send(ad_env, agent_id, times=3, d=None):
    """What happens at the end of turns and at ticks, also after an error."""
    d = d or _make_dispatcher()
    for _ in range(times):
        await d.dispatch_pending_message(agent_id)
        with ad_env["Session"]() as db:
            try:
                d._dispatch_tmux_scheduled(db)
                db.commit()
            except Exception:
                pass  # run() logs it and goes on with the next tick


def _shown(agent_id):
    """The chat's messages by id, as the display file has them."""
    import json
    from display_writer import _display_path
    with open(_display_path(agent_id)) as f:
        return {m["id"]: m for m in map(json.loads, f)}


def _restart(agent_id):
    from display_writer import _pre_sent_index, _pre_sent_index_ready
    _pre_sent_index.pop(agent_id, None)
    _pre_sent_index_ready.discard(agent_id)


@pytest.mark.anyio
@pytest.mark.parametrize("entry", [_mk_entry("m1", content="deploy it"), _due("m1")],
                         ids=["queued", "scheduled"])
async def test_full_disk_does_not_send_a_message_again(ad_env, monkeypatch, entry):
    import display_writer
    agent_id = ad_env["mk_agent"]()
    display_writer.pre_sent_create(agent_id, entry)
    write = display_writer._write_locked

    def _disk_full(path, lines):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(display_writer, "_write_locked", _disk_full)
    await _try_to_send(ad_env, agent_id, times=1)
    monkeypatch.setattr(display_writer, "_write_locked", write)
    _restart(agent_id)
    await _try_to_send(ad_env, agent_id)

    assert ad_env["sent"] == [("%42", "deploy it")]
    assert display_writer.pre_sent_list(agent_id) == []
    assert _shown(agent_id)["m1"]["status"] == "sent"


@pytest.mark.anyio
@pytest.mark.parametrize("entry", [_mk_entry("m1", content="deploy it"), _due("m1")],
                         ids=["queued", "scheduled"])
async def test_locked_database_does_not_send_a_message_again(ad_env, monkeypatch, entry):
    from sqlalchemy.exc import OperationalError
    from sqlalchemy.orm import Session
    from display_writer import pre_sent_create, pre_sent_list
    agent_id = ad_env["mk_agent"]()
    pre_sent_create(agent_id, entry)
    commit = Session.commit

    def _locked(self):
        if any(isinstance(row, Message) for row in self.new):
            raise OperationalError("INSERT", {}, Exception("database is locked"))
        commit(self)
    monkeypatch.setattr(Session, "commit", _locked)
    await _try_to_send(ad_env, agent_id)
    monkeypatch.setattr(Session, "commit", commit)
    await _try_to_send(ad_env, agent_id)

    assert ad_env["sent"] == [("%42", "deploy it")]
    assert pre_sent_list(agent_id) == []
    assert _shown(agent_id)["m1"]["status"] == "sent"


@pytest.mark.anyio
async def test_message_that_arrived_before_a_crash_stays_delivered(ad_env):
    """Killed after the message was typed and before the chat file was written.
    The transcript confirms it, then the waiting entry is seen again."""
    from display_writer import pre_sent_create, pre_sent_list
    agent_id = ad_env["mk_agent"]()
    pre_sent_create(agent_id, _due("m1"))
    with ad_env["Session"]() as db:
        db.add(Message(id="m1", agent_id=agent_id, role=MessageRole.USER, content="deploy it",
                       status=MessageStatus.COMPLETED, source="web", jsonl_uuid="u1",
                       delivered_at=datetime.now(timezone.utc), display_seq=1))
        db.commit()
    await _try_to_send(ad_env, agent_id)

    assert ad_env["sent"] == []
    assert pre_sent_list(agent_id) == []
    assert _shown(agent_id)["m1"]["delivered_at"]
    assert _shown(agent_id)["m1"]["status"] == "COMPLETED"


@pytest.mark.anyio
async def test_message_that_could_not_be_typed_goes_on_waiting(ad_env, monkeypatch):
    from display_writer import pre_sent_create, pre_sent_get
    agent_id = ad_env["mk_agent"]()
    pre_sent_create(agent_id, _mk_entry("m1", content="deploy it"))
    typed = []
    monkeypatch.setattr("agent_dispatcher.send_tmux_message", lambda *a: len(typed) > 1 or typed.append(a))
    await _try_to_send(ad_env, agent_id, times=2)
    assert pre_sent_get(agent_id, "m1")["status"] == "queued"
    with ad_env["Session"]() as db:
        assert db.get(Message, "m1") is None

    await _try_to_send(ad_env, agent_id, times=1)
    assert pre_sent_get(agent_id, "m1") is None
    assert _shown(agent_id)["m1"]["status"] == "sent"


@pytest.mark.anyio
@pytest.mark.parametrize("scheduled", [False, True])
async def test_nothing_is_typed_into_the_menu_of_the_usage_limit(ad_env, monkeypatch, scheduled):
    """After a restart of Tidier, too, or when a message is due just then."""
    from display_writer import pre_sent_create, pre_sent_get
    pane = ["What do you want to do?\n\n \u276f 1. Stop and wait for limit to reset\n   2. Switch model\n"]
    monkeypatch.setattr("agent_dispatcher.capture_tmux_pane", lambda _: pane[0])
    agent_id = ad_env["mk_agent"]()
    pre_sent_create(agent_id, _due("m1") if scheduled else _mk_entry("m1"))
    await _try_to_send(ad_env, agent_id)
    assert ad_env["sent"] == []
    assert pre_sent_get(agent_id, "m1")

    pane[0] = "The menu said 'Stop and wait for limit to reset'.\n\u276f \n"  # closed
    await _try_to_send(ad_env, agent_id, times=1)
    assert len(ad_env["sent"]) == 1


@pytest.mark.anyio
async def test_enter_without_an_answer_from_tmux_is_not_repeated(ad_env, monkeypatch):
    """On a busy computer tmux can take longer than the limit and press Enter all the same."""
    import subprocess
    import agent_dispatcher
    from display_writer import pre_sent_create
    typed = []

    def _tmux(cmd, **kwargs):
        if cmd[-1] == "Enter":
            raise subprocess.TimeoutExpired(cmd, 5)
        if "-l" in cmd:
            typed.append(cmd[-1])
        return subprocess.CompletedProcess(cmd, 0, "", "")
    monkeypatch.setattr(agent_dispatcher._sp, "run", _tmux)
    monkeypatch.setattr(agent_dispatcher, "send_tmux_message", ad_env["real_send"])
    agent_id = ad_env["mk_agent"]()
    pre_sent_create(agent_id, _mk_entry("m1", content="deploy it"))
    await _try_to_send(ad_env, agent_id)
    assert typed == ["deploy it"]


# ---------------------------------------------------------------------------
# One message at a time
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_second_message_waits_until_the_first_has_arrived(ad_env, monkeypatch):
    """The agent reads IDLE until the hook of the first message comes. A second
    one typed before that would land in the running turn."""
    from display_writer import pre_sent_create, pre_sent_get
    agent_id = ad_env["mk_agent"]()
    d = _make_dispatcher()
    for msg_id, text in (("m1", "first"), ("m2", "second")):  # like two POSTs
        pre_sent_create(agent_id, _mk_entry(msg_id, content=text))
        await d.dispatch_pending_message(agent_id)
    assert ad_env["sent"] == [("%42", "first")]

    with ad_env["Session"]() as db:  # what UserPromptSubmit does
        d._ack_promote_on_user_prompt(agent_id)
        db.get(Agent, agent_id).status = AgentStatus.EXECUTING
        db.commit()
    await d.dispatch_pending_message(agent_id)
    assert pre_sent_get(agent_id, "m2")["status"] == "queued"

    with ad_env["Session"]() as db:  # the end of the turn
        db.get(Agent, agent_id).status = AgentStatus.IDLE
        db.commit()
    await d.dispatch_pending_message(agent_id)
    assert [text for _pane, text in ad_env["sent"]] == ["first", "second"]


@pytest.mark.anyio
async def test_second_message_goes_out_if_the_first_is_never_confirmed(ad_env, monkeypatch):
    """/clear and the like have no UserPromptSubmit, and a text can get lost."""
    from display_writer import pre_sent_create
    from tests.background import until
    monkeypatch.setattr("agent_dispatcher.CONFIRM_SECONDS", 0.05)
    agent_id = ad_env["mk_agent"]()
    d = _make_dispatcher()
    for msg_id, text in (("m1", "/clear"), ("m2", "second"), ("m3", "third")):
        pre_sent_create(agent_id, _mk_entry(msg_id, content=text))
        await d.dispatch_pending_message(agent_id)
    await until(lambda: len(ad_env["sent"]) == 3)
    assert [text for _pane, text in ad_env["sent"]] == ["/clear", "second", "third"]


@pytest.mark.anyio
async def test_scheduled_messages_go_out_one_by_one(ad_env):
    from display_writer import pre_sent_create
    agent_id = ad_env["mk_agent"]()
    pre_sent_create(agent_id, _due("m1"))
    pre_sent_create(agent_id, _due("m2"))
    await _try_to_send(ad_env, agent_id)
    assert len(ad_env["sent"]) == 1


# ---------------------------------------------------------------------------
# Agents that end and come back
# ---------------------------------------------------------------------------

@pytest.mark.anyio
@pytest.mark.parametrize("entry", [_mk_entry("m1", content="deploy it"), _due("m1")],
                         ids=["queued", "scheduled"])
async def test_nothing_is_typed_into_the_shell_that_claude_left_behind(ad_env, entry):
    """The shell would run the text as a command."""
    from display_writer import pre_sent_create, pre_sent_list
    agent_id = ad_env["mk_agent"]()
    pre_sent_create(agent_id, entry)
    claude = ad_env["panes"].pop("%42")
    await _try_to_send(ad_env, agent_id)
    assert ad_env["sent"] == []
    assert len(pre_sent_list(agent_id)) == 1

    ad_env["panes"]["%42"] = claude
    await _try_to_send(ad_env, agent_id)
    assert ad_env["sent"] == [("%42", "deploy it")]


@pytest.fixture()
def app_state(ad_env, monkeypatch):
    """The app's routes and hooks, with a dispatcher whose sync loops don't run."""
    from unittest.mock import MagicMock
    import main
    d = _make_dispatcher()
    monkeypatch.setattr(d, "start_session_sync", lambda *a, **k: None)
    monkeypatch.setattr("routers.hooks.SessionLocal", ad_env["Session"])
    monkeypatch.setattr("routers.hooks._await_jsonl_flush", _nothing)
    monkeypatch.setattr("routers.agents.graceful_kill_tmux_agent", lambda *a: None)
    monkeypatch.setattr("routers.agents._preflight_claude_project", lambda path: None)
    monkeypatch.setattr("routers.agents.require_allowed", _nothing)
    monkeypatch.setattr("routers.agents._create_tmux_claude_session", lambda *a: "%42")
    monkeypatch.setattr(main.app.state, "agent_dispatcher", d, raising=False)
    monkeypatch.setattr(main.app.state, "worker_manager", MagicMock(), raising=False)
    return d


async def _nothing(*args, **kwargs):
    return None


def _with_waiting_messages(ad_env, **agent) -> str:
    from display_writer import pre_sent_create
    agent_id = ad_env["mk_agent"](**agent)
    pre_sent_create(agent_id, _mk_entry("q1", content="then this"))
    pre_sent_create(agent_id, _due("s1"))
    return agent_id


def _waiting(agent_id) -> set[str]:
    from display_writer import pre_sent_list
    _restart(agent_id)
    return {e["id"] for e in pre_sent_list(agent_id)}


def _hook(client, name, **body):
    return client.post(f"/api/hooks/{name}", json=body, headers={"X-Tmux-Pane": "%42"})


async def _session_ends(d, db, agent, client, reason):
    return await _hook(client, "agent-session-end", reason=reason)


async def _claude_is_gone(d, db, agent, client):
    d._reap_dead_agents(db)


async def _pane_is_gone(d, db, agent, client):
    agent.tmux_pane = None
    db.flush()
    for _ in range(d._max_idle_no_pane_retries):
        d._dispatch_pending_messages(db)


async def _sync_loop_fails(d, db, agent, client):
    d.error_agent_cleanup(db, agent, "Sync failed")


@pytest.mark.anyio
@pytest.mark.parametrize("how, kwargs", [
    (_session_ends, {"reason": "other"}), (_claude_is_gone, {}), (_pane_is_gone, {}), (_sync_loop_fails, {}),
], ids=["reboot", "killed", "no-pane", "error"])
async def test_waiting_messages_survive_the_end_of_the_agent(ad_env, app_state, client, how, kwargs):
    agent_id = _with_waiting_messages(ad_env)
    ad_env["panes"].clear()
    with ad_env["Session"]() as db:
        await how(app_state, db, db.get(Agent, agent_id), client, **kwargs)
        db.commit()
    with ad_env["Session"]() as db:
        assert db.get(Agent, agent_id).status in (AgentStatus.STOPPED, AgentStatus.ERROR)
    assert _waiting(agent_id) == {"q1", "s1"}
    await _try_to_send(ad_env, agent_id)
    assert ad_env["sent"] == []


@pytest.mark.anyio
@pytest.mark.parametrize("status", [AgentStatus.IDLE, AgentStatus.ERROR])
async def test_stop_by_the_user_removes_the_waiting_messages(ad_env, app_state, client, status):
    agent_id = _with_waiting_messages(ad_env, status=status)
    assert (await client.delete(f"/api/agents/{agent_id}")).status_code == 200
    assert _waiting(agent_id) == set()


@pytest.mark.anyio
async def test_exit_in_the_terminal_removes_the_waiting_messages(ad_env, app_state, client):
    agent_id = _with_waiting_messages(ad_env)
    await _hook(client, "agent-session-end", reason="prompt_input_exit")
    assert _waiting(agent_id) == set()


@pytest.mark.anyio
async def test_waiting_messages_are_sent_after_a_resume(ad_env, app_state, client, monkeypatch):
    from tests.background import until
    monkeypatch.setattr("agent_dispatcher.CONFIRM_SECONDS", 0.2)
    agent_id = _with_waiting_messages(ad_env, status=AgentStatus.STOPPED)
    with ad_env["Session"]() as db:
        db.get(Agent, agent_id).session_id = "11111111-1111-4111-8111-111111111111"
        db.commit()
    answer = await client.post(f"/api/agents/{agent_id}/resume", json={"mode": "tmux"})
    assert answer.status_code == 200, answer.text
    await _try_to_send(ad_env, agent_id, d=app_state)
    assert ad_env["sent"] == []  # Claude Code is still starting

    await _hook(client, "agent-session-start", source="resume",
                session_id="11111111-1111-4111-8111-111111111111")
    assert ad_env["sent"] == []
    await until(lambda: ad_env["sent"])
    assert ad_env["sent"] == [("%42", "then this")]
    assert _waiting(agent_id) == {"s1"}
    app_state._hold_until.clear()  # the hook of the first message
    with ad_env["Session"]() as db:
        app_state._dispatch_tmux_scheduled(db)
    assert _waiting(agent_id) == set()


@pytest.mark.anyio
async def test_waiting_messages_are_sent_if_the_agent_is_found_alive(ad_env, app_state, monkeypatch):
    """Stopped by mistake: its session is still there when Tidier starts again."""
    from tests.background import until
    monkeypatch.setattr("agent_dispatcher.CONFIRM_SECONDS", 0.05)
    agent_id = _with_waiting_messages(ad_env, status=AgentStatus.STOPPED, tmux_pane=None)
    ad_env["panes"]["%42"]["session_name"] = f"td-{agent_id[:8]}"
    with ad_env["Session"]() as db:
        db.get(Agent, agent_id).session_id = "11111111-1111-4111-8111-111111111111"
        db.commit()
    app_state._recover_agents()
    await until(lambda: ad_env["sent"])
    assert ad_env["sent"] == [("%42", "then this")]
