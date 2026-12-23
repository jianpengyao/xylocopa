"""Xylocopa finds its agents again by their processes: after a restart, and when
Claude was started or ended in the terminal. Real tmux, and a program named "claude"."""

import asyncio
import json
import os
import subprocess
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

import main
import session_cache
from agent_dispatcher import AgentDispatcher
from models import Agent, AgentStatus, Message, MessageRole, Project, Task, TaskStatus
from tests.background import until
from tests.fake_claude import FakeClaude

A, B = "aaaa11112222", "bbbb11112222"


@pytest.fixture()
def claude(tmp_path, launches):
    return FakeClaude(tmp_path)


@pytest.fixture()
async def dispatcher(db_session, tmp_path, launches, monkeypatch):
    """The project "app", and a dispatcher that has just been started."""
    monkeypatch.setattr("websocket.emit_context_usage", lambda agent_id: asyncio.sleep(0))
    monkeypatch.setattr("agent_dispatcher.CONFIRM_SECONDS", 0.05)
    monkeypatch.setattr(main.app.state, "permission_manager", None, raising=False)
    (tmp_path / "app").mkdir()
    db_session.add(Project(name="app", display_name="App", path=str(tmp_path / "app")))
    db_session.commit()
    d = AgentDispatcher(MagicMock())
    monkeypatch.setattr(main.app.state, "agent_dispatcher", d, raising=False)
    yield d
    tasks = list(d._sync_tasks.values())
    for agent_id in list(d._sync_tasks):
        d._cancel_sync_task(agent_id)
    await asyncio.gather(*tasks, return_exceptions=True)


@pytest.fixture()
def add_agent(db_session, tmp_path):
    def add(agent_id, status=AgentStatus.IDLE, pane=None, spoke=0, **fields):
        """An agent that wrote to its transcript `spoke` seconds ago."""
        session_id = fields.setdefault("session_id", f"sid-{agent_id}")
        db_session.add(Agent(id=agent_id, project=fields.pop("project", "app"), name="a", status=status,
                             tmux_pane=pane, **fields))
        db_session.commit()
        if session_id:
            folder = session_cache.session_source_dir(str(tmp_path / "app"))
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, f"{session_id}.jsonl")
            with open(path, "w") as f:
                f.write(json.dumps({"type": "user", "uuid": f"u-{agent_id}", "timestamp": "2026-12-22T08:00:00.000Z",
                                    "message": {"role": "user", "content": "hi"}}) + "\n")
            os.utime(path, (os.path.getmtime(path) - spoke,) * 2)
        return db_session.get(Agent, agent_id)
    return add


def _state(db, d, agent):
    """What the user sees of an agent, and whether its chat is kept up to date."""
    db.refresh(agent)
    return agent.status, agent.tmux_pane, agent.id in d._sync_tasks


IDLE, BUSY, STOPPED, ERROR = AgentStatus.IDLE, AgentStatus.EXECUTING, AgentStatus.STOPPED, AgentStatus.ERROR


@pytest.mark.anyio
@pytest.mark.parametrize("before, session, after", [
    (IDLE, "xy-aaaa1111", IDLE),
    (BUSY, "xy-aaaa1111", BUSY),
    (IDLE, "ah-aaaa1111", IDLE),  # from before the app was renamed
    (STOPPED, "xy-aaaa1111", IDLE),  # stopped by mistake
    (ERROR, "xy-aaaa1111", ERROR),
])
async def test_a_restart_goes_on_with_agents_that_still_run(
        db_session, dispatcher, claude, add_agent, tmp_path, before, session, after):
    pane = claude.pane(session, tmp_path / "app")
    agent = add_agent(A, before, pane="%9999")  # a number from another tmux server
    dispatcher._recover_agents()
    assert _state(db_session, dispatcher, agent) == (after, "%9999" if after == ERROR else pane, after != ERROR)
    assert (A in dispatcher._generating_agents) == (after == BUSY)
    assert db_session.query(Message).filter(Message.role == MessageRole.SYSTEM).count() == 0


@pytest.mark.anyio
@pytest.mark.parametrize("status", [IDLE, BUSY])
@pytest.mark.parametrize("pane_left", [True, False], ids=["claude ended", "tmux ended"])
async def test_a_restart_stops_agents_that_have_ended(
        db_session, dispatcher, claude, add_agent, launches, tmp_path, status, pane_left):
    pane = launches._create("xy-aaaa1111", str(tmp_path), "claude") if pane_left else "%9999"
    task = Task(id="task1", title="t", project_name="app", status=TaskStatus.EXECUTING)
    db_session.add(task)
    db_session.commit()
    agent = add_agent(A, status, pane=pane, task_id="task1")
    task.agent_id = A
    db_session.commit()

    dispatcher._recover_agents()

    assert _state(db_session, dispatcher, agent) == (STOPPED, None, False)
    db_session.refresh(task)
    assert task.status == TaskStatus.COMPLETE
    assert [m.content for m in db_session.query(Message)] == ["CLI session ended — sync stopped"]
    assert dispatcher._generating_agents == set()


@pytest.mark.anyio
@pytest.mark.parametrize("other", [IDLE, BUSY])
async def test_an_agent_never_gets_the_pane_of_another_one(
        db_session, dispatcher, claude, add_agent, tmp_path, other):
    """A new tmux server counts its panes from %0 again: the number of an agent
    that has ended can now be that of another agent."""
    pane = claude.pane("xy-bbbb1111", tmp_path / "app")
    ended = add_agent(A, pane=pane)
    runs = add_agent(B, other, pane=pane, spoke=60)
    dispatcher._recover_agents()
    assert _state(db_session, dispatcher, ended) == (STOPPED, None, False)
    assert _state(db_session, dispatcher, runs) == (other, pane, True)


@pytest.mark.anyio
async def test_a_second_claude_in_the_tmux_session_of_an_agent(
        db_session, dispatcher, claude, add_agent, tmp_path):
    """The user split its window. That one can be an agent, too."""
    pane = claude.pane("xy-aaaa1111", tmp_path / "app")
    second = claude.pane("second", tmp_path / "app", beside="xy-aaaa1111")
    first, adopted = add_agent(A, pane=pane), add_agent(B, pane=second)
    dispatcher._recover_agents()
    assert _state(db_session, dispatcher, first) == (IDLE, pane, True)
    assert _state(db_session, dispatcher, adopted) == (IDLE, second, True)


async def _tick(d, db):
    """A tick that also looks for agents in tmux, as every 15th one does."""
    d._cli_detect_counter = d._cli_detect_interval
    await d._tick(db)


@pytest.mark.anyio
@pytest.mark.parametrize("other", [IDLE, BUSY])
async def test_of_two_agents_with_one_pane_the_right_one_stays(
        db_session, dispatcher, claude, add_agent, tmp_path, other):
    pane = claude.pane("xy-bbbb1111", tmp_path / "app")
    ended = add_agent(A, pane=pane)
    runs = add_agent(B, other, pane=pane, spoke=60)
    await _tick(dispatcher, db_session)
    assert (ended.status, ended.tmux_pane) == (STOPPED, None)
    assert (runs.status, runs.tmux_pane) == (other, pane)


@pytest.mark.anyio
async def test_in_the_users_own_tmux_the_last_agent_that_wrote_stays(
        db_session, dispatcher, claude, add_agent, tmp_path):
    pane = claude.pane("mine", tmp_path / "app")
    before = add_agent(A, pane=pane, spoke=60)
    now = add_agent(B, pane=pane)
    await _tick(dispatcher, db_session)
    assert (before.status, now.status) == (STOPPED, IDLE)
    assert [m.agent_id for m in db_session.query(Message)] == [A]


def _waiting(agent_id, text, **fields):
    from display_writer import pre_sent_create
    pre_sent_create(agent_id, {"id": f"m-{agent_id[:4]}", "role": "USER", "content": text, "source": "web",
                               "status": "queued", "created_at": "2026-12-22T08:00:05+00:00",
                               "scheduled_at": None, "metadata": None, **fields})


@pytest.mark.anyio
@pytest.mark.parametrize("scheduled", [False, True])
async def test_a_message_is_not_typed_into_the_claude_of_another_agent(
        db_session, dispatcher, claude, add_agent, tmp_path, scheduled):
    pane = claude.pane("xy-bbbb1111", tmp_path / "app")
    fields = {"status": "scheduled", "scheduled_at": "2026-12-22T08:00:06+00:00"} if scheduled else {}
    for agent_id in (A, B):
        add_agent(agent_id, pane=pane)
        _waiting(agent_id, f"for {agent_id}", **fields)
    if scheduled:
        dispatcher._dispatch_tmux_scheduled(db_session)
    else:
        await dispatcher.dispatch_pending_message(A)
        await dispatcher.dispatch_pending_message(B)
    await until(lambda: claude.typed("xy-bbbb1111"))
    assert claude.typed("xy-bbbb1111") == [f"for {B}"]


@pytest.mark.anyio
@pytest.mark.parametrize("known", [True, False], ids=["resumed", "first start"])
async def test_an_agent_that_the_user_starts_again_in_its_terminal(
        db_session, dispatcher, claude, add_agent, tmp_path, known):
    """Its session is new to Xylocopa if it was stopped before Claude had one: then
    the SessionStart hook has left it in a file."""
    from route_helpers import session_signal_path
    agent = add_agent(A, STOPPED)
    if not known:
        with open(session_signal_path(A), "w") as f:
            f.write(agent.session_id)
        agent.session_id = None
        db_session.commit()
    add_agent(B, STOPPED)
    await _tick(dispatcher, db_session)
    assert _state(db_session, dispatcher, agent) == (STOPPED, None, False)

    pane = claude.pane("xy-aaaa1111", tmp_path / "app")
    claude.pane("mine", tmp_path / "app")
    claude.pane("xy-bbbb1111", tmp_path)  # not in a project
    await _tick(dispatcher, db_session)
    assert _state(db_session, dispatcher, agent) == (IDLE, pane, True)
    assert agent.session_id == f"sid-{A}"
    assert db_session.get(Agent, B).status == STOPPED


@pytest.mark.anyio
async def test_the_button_that_looks_for_ended_agents(
        client, db_session, dispatcher, claude, add_agent, launches, tmp_path):
    now = datetime.now(timezone.utc)
    app, shell = str(tmp_path / "app"), launches._create("xy-shell000", str(tmp_path), "claude")
    agents = {
        "runs": add_agent("runs00000000", BUSY, pane=claude.pane("xy-runs0000", app)),
        "claude ended": add_agent("shell0000000", BUSY, pane=shell),
        "pane ended": add_agent("nopane000000", pane="%9999"),
        "another's pane": add_agent("wrong0000000", pane=None),
        "wrote lately": add_agent("lately000000", BUSY),
        "long silent": add_agent("silent000000", BUSY, spoke=7200),
        "starts": add_agent("starts000000", AgentStatus.STARTING, session_id=None, created_at=now),
        "never started": add_agent("never0000000", AgentStatus.STARTING, session_id=None,
                                   created_at=now - timedelta(minutes=2)),
    }
    agents["another's pane"].tmux_pane = agents["runs"].tmux_pane
    db_session.commit()
    assert (await client.post("/api/agents/scan")).status_code == 200
    db_session.expire_all()
    assert {name for name, agent in agents.items() if agent.status != STOPPED} == {"runs", "wrote lately", "starts"}
    assert agents["claude ended"].tmux_pane is None
    assert "xy-shell000" in launches.sessions()


@pytest.mark.anyio
async def test_a_project_inside_another_one(db_session, dispatcher, claude, add_agent, tmp_path):
    """The transcript was searched in the outer project."""
    cwd = tmp_path / "app" / "inner" / ".claude" / "worktrees" / "fix"
    cwd.mkdir(parents=True)
    db_session.add(Project(name="inner", display_name="Inner", path=str(tmp_path / "app" / "inner")))
    db_session.commit()
    agent = add_agent(A, STOPPED, project="inner", worktree="fix")
    old = session_cache.session_source_dir(str(tmp_path / "app"))
    os.renames(os.path.join(old, f"sid-{A}.jsonl"), os.path.join(session_cache.session_source_dir(str(cwd)), f"sid-{A}.jsonl"))
    pane = claude.pane("xy-aaaa1111", cwd)
    await _tick(dispatcher, db_session)
    assert _state(db_session, dispatcher, agent) == (IDLE, pane, True)
