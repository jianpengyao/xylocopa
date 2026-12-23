"""What the user decides when an agent ends: the outcome of its task, the insights
that go into PROGRESS.md, and whether the agent is deleted for good."""

import json
import os
import subprocess
from unittest.mock import MagicMock

import pytest
from sqlalchemy import text

import display_writer
import main
from agent_dispatcher import AgentDispatcher, _write_session_owner
from models import (
    Agent, AgentInsightSuggestion, AgentStatus, BookmarkedMessage, Message, MessageRole, MessageStatus,
    ProgressInsight, Project, Task, TaskStatus,
)
from session_cache import session_source_dir
from worker_manager import WorkerManager

AGENT = "/api/agents/aaaa11112222"
SID = "11111111-1111-4111-8111-111111111111"


@pytest.fixture()
def jobs(monkeypatch):
    """What was started in the background: (function, arguments). Nothing asks a model."""
    started = []
    monkeypatch.setattr("routers.projects.INSIGHT_EXECUTOR",
                        MagicMock(submit=lambda job, *arguments: started.append((job.__name__, arguments))))
    return started


@pytest.fixture(params=["dispatcher", "no dispatcher"])
def with_or_without_dispatcher(request, monkeypatch):
    """The routes also work in the seconds before the dispatcher runs."""
    ad = AgentDispatcher(MagicMock(spec=WorkerManager)) if request.param == "dispatcher" else None
    monkeypatch.setattr(main.app.state, "agent_dispatcher", ad, raising=False)
    monkeypatch.setattr(main.app.state, "permission_manager", None, raising=False)


@pytest.fixture()
def agent(db_session, tmp_path, launches, jobs, monkeypatch):
    """An agent that works on a task, in its tmux session."""
    monkeypatch.setattr(main.app.state, "agent_dispatcher", None, raising=False)
    (tmp_path / "app").mkdir()
    db_session.add(Project(name="app", display_name="App", path=str(tmp_path / "app")))
    db_session.add(Task(id="task1", title="Tables", project_name="app", status=TaskStatus.EXECUTING))
    db_session.flush()
    agent = Agent(id="aaaa11112222", project="app", name="Fix tables", status=AgentStatus.EXECUTING, task_id="task1",
                  session_id=SID, tmux_pane=launches._create("xy-aaaa1111", str(tmp_path), "claude"))
    db_session.add(agent)
    db_session.flush()
    db_session.get(Task, "task1").agent_id = agent.id
    db_session.add(Message(id="prompt", agent_id=agent.id, role=MessageRole.USER, content="Go", status=MessageStatus.EXECUTING))
    db_session.commit()
    return agent


def _system(db):
    return [m.content for m in db.query(Message).filter(Message.role == MessageRole.SYSTEM).order_by(Message.created_at)]


# ---- Stop ----

@pytest.mark.anyio
@pytest.mark.parametrize("choice, status, said", [
    ({}, TaskStatus.COMPLETE, []),
    ({"task_drop": True}, TaskStatus.CANCELLED, []),
    ({"task_drop": True, "incomplete_reason": "Not needed"}, TaskStatus.CANCELLED, ["Task dropped — Not needed"]),
    ({"task_complete": False}, TaskStatus.INBOX, []),
    ({"task_complete": False, "incomplete_reason": "Wrong file"}, TaskStatus.INBOX, ["Redo — Wrong file"]),
])
async def test_stop_and_the_task(client, db_session, agent, launches, jobs, with_or_without_dispatcher, choice, status, said):
    answer = await client.delete(AGENT, params=choice)

    assert (answer.status_code, answer.json()["status"]) == (200, "STOPPED")
    db_session.expire_all()
    task = db_session.get(Task, "task1")
    assert task.status == status and _system(db_session) == ["Agent stopped", *said]
    prompt = db_session.get(Message, "prompt")
    assert (prompt.status, prompt.error_message) == (MessageStatus.FAILED, "Agent stopped by user")
    assert agent.tmux_pane is None and launches.sessions() == []
    if status == TaskStatus.INBOX:
        # What the next try reads
        assert task.attempt_number == 2 and task.agent_summary == ":::generating:::"
        assert task.retry_context == ("User feedback: Wrong file" if said else None)
        assert [name for name, _ in jobs] == ["_generate_retry_summary_background"]
    else:
        assert jobs == []
    # The chat shows it, too
    shown = (await client.get(f"{AGENT}/display/sent")).json()["messages"]
    assert ["Agent stopped", *([choice["incomplete_reason"]] if said else [])] == [
        m["content"] for m in shown if m["role"] == "SYSTEM"]


@pytest.mark.anyio
async def test_stop_and_write_down_what_was_learned(client, db_session, agent, jobs):
    assert (await client.delete(AGENT, params={"generate_summary": True})).json()["insight_status"] == "generating"
    (name, arguments), = jobs
    assert name == "_run_agent_summary_background" and arguments[:4] == ("aaaa11112222", "Fix tables", "Tables", "app")


@pytest.mark.anyio
@pytest.mark.parametrize("choice", [{}, {"task_drop": True}, {"task_complete": False, "incomplete_reason": "Again"}])
async def test_stop_of_an_old_agent_leaves_the_task_of_a_newer_one(client, db_session, agent, jobs, choice):
    """The first try had failed, the task was started again, and then the user put
    the first agent away: the task counted as done, or could be started a third
    time, while the second agent worked on it."""
    db_session.add(Agent(id="bbbb11112222", project="app", name="second", status=AgentStatus.EXECUTING, task_id="task1"))
    db_session.flush()
    db_session.get(Task, "task1").agent_id = "bbbb11112222"
    agent.status = AgentStatus.ERROR
    db_session.commit()

    assert (await client.delete(AGENT, params=choice)).status_code == 200

    db_session.expire_all()
    task = db_session.get(Task, "task1")
    assert (task.status, task.agent_id, task.agent_summary) == (TaskStatus.EXECUTING, "bbbb11112222", None)
    assert _system(db_session) == ["Agent stopped"] and jobs == []


@pytest.mark.anyio
async def test_stop_ends_the_subagents(client, db_session, agent, launches, tmp_path, with_or_without_dispatcher):
    pane = launches._create("sub", str(tmp_path), "claude")
    db_session.add(Agent(id="cccc11112222", project="app", name="sub", status=AgentStatus.EXECUTING, tmux_pane=pane,
                         parent_id=agent.id, is_subagent=True))
    db_session.commit()
    assert (await client.delete(AGENT)).status_code == 200
    db_session.expire_all()
    assert db_session.get(Agent, "cccc11112222").status == AgentStatus.STOPPED
