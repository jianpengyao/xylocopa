"""Agents that don't get past "starting": nothing of them goes on in the
background, and their task can be started again."""

import asyncio
from unittest.mock import MagicMock

import pytest
from sqlalchemy.orm import sessionmaker

from agent_dispatcher import AgentDispatcher
from models import Agent, AgentStatus, Project, Task, TaskStatus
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
                  tmux_pane=launches._create("xy-aaaa1111", str(tmp_path), "claude"))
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
