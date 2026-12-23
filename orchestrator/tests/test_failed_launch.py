"""Agents that don't get past "starting": nothing of them goes on in the
background, and their task can be started again."""

import asyncio
import subprocess
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from sqlalchemy.orm import sessionmaker

from agent_dispatcher import AgentDispatcher
from models import Agent, AgentStatus, Message, Project, Task, TaskStatus
from routers.agents import _launch_tmux_background
from worker_manager import WorkerManager


@pytest.fixture()
def dispatcher(db_engine, monkeypatch):
    session = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr("agent_dispatcher.SessionLocal", session)
    monkeypatch.setattr("database.SessionLocal", session)
    monkeypatch.setattr("main.app.state.permission_manager", None, raising=False)
    d = AgentDispatcher(MagicMock(spec=WorkerManager))
    monkeypatch.setattr(d, "_emit", lambda message: message.close())
    return d


@pytest.fixture()
def starting(db_session, tmp_path, launches):
    """An agent that starts, for a task, with its tmux session."""
    db_session.add(Project(name="app", display_name="App", path=str(tmp_path)))
    task = Task(id="task1", title="Tables", project_name="app", status=TaskStatus.EXECUTING)
    db_session.add(task)
    db_session.flush()
    agent = Agent(id="aaaa11112222", project="app", name="Task: Tables", status=AgentStatus.STARTING, task_id="task1",
                  created_at=datetime.now(timezone.utc) - timedelta(minutes=1),
                  tmux_pane=launches._create("td-aaaa1111", str(tmp_path), "claude"))
    db_session.add(agent)
    db_session.flush()
    task.agent_id = agent.id
    db_session.commit()
    return agent


@pytest.mark.anyio
async def test_claude_does_not_work_on_unseen_after_a_failed_launch(
        db_session, dispatcher, starting, launches, tmp_path, monkeypatch):
    """The agent was shown as failed and its task went back to the inbox, while
    Claude already worked on it. A new start did the work a second time."""
    pane, sent = starting.tmux_pane, []

    async def no_hook(future, timeout):
        raise asyncio.TimeoutError

    monkeypatch.setattr("agent_dispatcher._build_tmux_claude_map", lambda: {pane: {"is_orchestrator": False}})
    monkeypatch.setattr("agent_dispatcher.capture_tmux_pane", lambda pane: "? for shortcuts")
    monkeypatch.setattr("agent_dispatcher.send_tmux_message", lambda pane, text: sent.append(text) or True)
    monkeypatch.setattr("routers.agents.asyncio.wait_for", no_hook)

    await _launch_tmux_background(dispatcher, starting.id, pane, "Fix the tables", str(tmp_path))

    db_session.expire_all()
    assert sent == ["Fix the tables"]
    assert starting.status == AgentStatus.ERROR
    assert db_session.get(Task, "task1").status == TaskStatus.INBOX
    assert launches.sessions() == []


@pytest.mark.anyio
async def test_a_launch_that_fails_because_tmux_hangs_is_marked_as_failed(
        db_session, dispatcher, starting, tmp_path, monkeypatch):
    """The agent stayed "starting", and later its task counted as done."""
    def hangs(command, **kwargs):
        raise subprocess.TimeoutExpired(command, kwargs.get("timeout"))

    monkeypatch.setattr("agent_dispatcher.capture_tmux_pane", lambda pane: "? for shortcuts")
    monkeypatch.setattr("agent_dispatcher._build_tmux_claude_map", lambda: {starting.tmux_pane: {"is_orchestrator": False}})
    monkeypatch.setattr("agent_dispatcher.send_tmux_message", lambda pane, text: False)
    monkeypatch.setattr("subprocess.run", hangs)
    await _launch_tmux_background(dispatcher, starting.id, starting.tmux_pane, "Fix the tables", str(tmp_path))
    monkeypatch.undo()
    db_session.expire_all()
    assert starting.status == AgentStatus.ERROR
    assert db_session.get(Task, "task1").status == TaskStatus.INBOX


@pytest.mark.anyio
@pytest.mark.parametrize("pane_is_left", [True, False])
async def test_a_restart_ends_agents_that_were_starting(db_session, dispatcher, starting, launches, monkeypatch, pane_is_left):
    """The launch is lost with the old process. The agent said "starting" for
    ever, nobody could write to it, and its task counted as running."""
    if not pane_is_left:  # the restart came before tmux
        starting.tmux_pane = None
        db_session.commit()

    dispatcher._recover_agents()

    db_session.expire_all()
    assert (starting.status, starting.tmux_pane) == (AgentStatus.ERROR, None)
    assert db_session.get(Task, "task1").status == TaskStatus.INBOX
    assert "restarted" in db_session.query(Message).one().content
    assert launches.sessions() == []


@pytest.mark.anyio
async def test_a_restart_goes_on_with_an_agent_that_has_its_session(db_session, dispatcher, starting, launches, monkeypatch):
    """It has the prompt and works; only the first line of it wasn't seen yet."""
    starting.session_id = "11111111-1111-4111-8111-111111111111"
    db_session.commit()
    pane, synced = starting.tmux_pane, []
    monkeypatch.setattr("agent_dispatcher._build_tmux_claude_map",
                        lambda: {pane: {"is_orchestrator": False, "session_name": "td-aaaa1111"}})
    monkeypatch.setattr("agent_dispatcher._is_cli_session_alive", lambda path, pane: True)
    monkeypatch.setattr(dispatcher, "start_session_sync", lambda agent_id, *args: synced.append(agent_id))

    dispatcher._recover_agents()

    db_session.expire_all()
    assert (starting.status, starting.tmux_pane) == (AgentStatus.STARTING, pane)
    assert synced == [starting.id]
    assert db_session.get(Task, "task1").status == TaskStatus.EXECUTING
    assert launches.sessions() == ["td-aaaa1111"]


@pytest.mark.anyio
async def test_a_second_try_of_the_recovery_leaves_new_agents_alone(db_session, dispatcher, starting, launches):
    """It is tried again when it fails. The user may have started an agent since."""
    starting.created_at = datetime.now(timezone.utc)
    db_session.commit()

    dispatcher._recover_agents()

    db_session.expire_all()
    assert starting.status == AgentStatus.STARTING
    assert db_session.get(Task, "task1").status == TaskStatus.EXECUTING
    assert launches.sessions() == ["td-aaaa1111"]


def test_no_start_in_another_folder(tmp_path):
    """The disk of the project isn't mounted: tmux would take the home folder."""
    from fastapi import HTTPException
    from route_helpers import create_tmux_claude_session
    with pytest.raises(HTTPException, match="Project folder not found"):
        create_tmux_claude_session("td-nofolder", str(tmp_path / "usb" / "app"), "sleep 100")
    sessions = subprocess.run(["tmux", "list-sessions", "-F", "#{session_name}"], capture_output=True, text=True)
    assert "td-nofolder" not in sessions.stdout
