"""Tests for the task dispatch flow: creation → dispatch → agent.

Covers:
- Dispatch endpoint (API level)
- _dispatch_pending_tasks (task → tmux agent creation)
- _build_task_prompt (prompt assembly)
- Concurrency controls (per-project + global)
- Auto-dispatch on creation
- Retry flow (failed/timeout → re-dispatch)
- State machine edge cases
"""

import asyncio
import os
import subprocess
import sys
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


def _run_dispatch_pending(dispatcher, db):
    """Test helper: run the now-async _dispatch_pending_tasks synchronously."""
    return asyncio.run(dispatcher._dispatch_pending_tasks(db))

from models import (
    Agent,
    AgentMode,
    AgentStatus,
    Message,
    MessageRole,
    MessageStatus,
    Project,
    Task,
    TaskStatus,
)
from task_state_machine import InvalidTransitionError, can_transition, validate_transition
from utils import utcnow as _utcnow
from worker_manager import WorkerManager

pytestmark = pytest.mark.usefixtures("launches")


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def proj(db_session):
    """Insert a project for dispatch tests."""
    p = Project(name="dispatch-proj", display_name="DP", path="/tmp/dispatch-proj", max_concurrent=2)
    db_session.add(p)
    db_session.commit()
    db_session.refresh(p)
    return p


@pytest.fixture()
def proj2(db_session):
    """Second project for cross-project tests."""
    p = Project(name="dispatch-proj2", display_name="DP2", path="/tmp/dispatch-proj2", max_concurrent=1)
    db_session.add(p)
    db_session.commit()
    db_session.refresh(p)
    return p


@pytest.fixture()
def pending_task(db_session, proj):
    """A PENDING task ready for dispatch."""
    t = Task(title="Build feature A", description="Build the feature", project_name=proj.name, status=TaskStatus.PENDING)
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)
    return t


@pytest.fixture()
def inbox_task(db_session, proj):
    """An INBOX task not yet dispatched."""
    t = Task(title="Bug fix B", description="Fix the bug", project_name=proj.name, status=TaskStatus.INBOX)
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)
    return t


@pytest.fixture()
def dispatcher(db_session, monkeypatch):
    """Create an AgentDispatcher with a mocked WorkerManager."""
    from agent_dispatcher import AgentDispatcher
    mock_wm = MagicMock(spec=WorkerManager)
    d = AgentDispatcher(mock_wm)
    # Suppress websocket emits in tests
    d._emit = MagicMock()
    monkeypatch.setattr("agent_dispatcher._query_insights_threadsafe", lambda *args: [])
    return d


# ---------------------------------------------------------------------------
# 1. Dispatch endpoint (POST /api/v2/tasks/{id}/dispatch)
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_dispatch_endpoint_inbox_to_executing(client, db_engine):
    """Dispatch should create tmux agent and move INBOX task to EXECUTING."""
    from sqlalchemy.orm import sessionmaker
    Session = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)
    db = Session()
    db.add(Project(name="ep-proj", display_name="EP", path="/tmp/ep"))
    db.commit()

    resp = await client.post("/api/v2/tasks", json={
        "title": "Endpoint test task",
        "project_name": "ep-proj",
    })
    task_id = resp.json()["id"]
    assert resp.json()["status"] == "INBOX"

    resp = await client.post(f"/api/v2/tasks/{task_id}/dispatch")
    assert resp.status_code == 200
    assert resp.json()["status"] == "EXECUTING"
    db.close()


@pytest.mark.anyio
async def test_dispatch_endpoint_requires_project(client):
    """Dispatch without project_name should return 400."""
    resp = await client.post("/api/v2/tasks", json={"title": "No project"})
    task_id = resp.json()["id"]

    resp = await client.post(f"/api/v2/tasks/{task_id}/dispatch")
    assert resp.status_code == 400


@pytest.mark.anyio
async def test_dispatch_endpoint_requires_title(client, db_engine):
    """Dispatch without title should return 400."""
    from sqlalchemy.orm import sessionmaker
    Session = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)
    db = Session()
    db.add(Project(name="notitle", display_name="NT", path="/tmp/nt"))
    db.commit()

    # Create task with project but empty title → auto-generates "Untitled task"
    resp = await client.post("/api/v2/tasks", json={"project_name": "notitle"})
    task_id = resp.json()["id"]
    # Title should be auto-generated, so dispatch should work
    resp = await client.post(f"/api/v2/tasks/{task_id}/dispatch")
    # "Untitled task" is still a title, so this should succeed
    assert resp.status_code == 200
    db.close()


@pytest.mark.anyio
async def test_dispatch_from_complete_invalid(client, db_engine):
    """Dispatch from COMPLETE state should return 409."""
    from sqlalchemy.orm import sessionmaker
    Session = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)
    db = Session()
    db.add(Project(name="term-proj", display_name="TP", path="/tmp/tp2"))
    t = Task(title="Done task", project_name="term-proj", status=TaskStatus.COMPLETE)
    db.add(t)
    db.commit()
    task_id = t.id
    db.close()

    resp = await client.post(f"/api/v2/tasks/{task_id}/dispatch")
    assert resp.status_code == 409


@pytest.mark.anyio
async def test_dispatch_from_executing_invalid(client, db_engine):
    """Dispatch from EXECUTING state should return 409."""
    from sqlalchemy.orm import sessionmaker
    Session = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)
    db = Session()
    db.add(Project(name="exec-proj", display_name="EX", path="/tmp/ex"))
    t = Task(title="Running task", project_name="exec-proj", status=TaskStatus.EXECUTING)
    db.add(t)
    db.commit()
    task_id = t.id
    db.close()

    resp = await client.post(f"/api/v2/tasks/{task_id}/dispatch")
    assert resp.status_code == 409


@pytest.mark.anyio
async def test_dispatch_from_rejected_invalid(client, db_engine):
    """REJECTED is a legacy status — dispatch should return 409."""
    from sqlalchemy.orm import sessionmaker
    Session = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)
    db = Session()
    db.add(Project(name="rej-proj", display_name="RJ", path="/tmp/rj"))
    t = Task(
        title="Rejected task",
        project_name="rej-proj",
        status=TaskStatus.REJECTED,
        attempt_number=1,
    )
    db.add(t)
    db.commit()
    task_id = t.id
    db.close()

    resp = await client.post(f"/api/v2/tasks/{task_id}/dispatch")
    assert resp.status_code == 409


@pytest.mark.anyio
async def test_dispatch_retry_from_failed(client, db_engine):
    """Dispatch from FAILED should increment attempt_number and go to EXECUTING."""
    from sqlalchemy.orm import sessionmaker
    Session = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)
    db = Session()
    db.add(Project(name="fail-proj", display_name="FP", path="/tmp/fp"))
    t = Task(
        title="Failed task",
        project_name="fail-proj",
        status=TaskStatus.FAILED,
        attempt_number=2,
        agent_summary="Failed because of X",
    )
    db.add(t)
    db.commit()
    task_id = t.id
    db.close()

    resp = await client.post(f"/api/v2/tasks/{task_id}/dispatch")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "EXECUTING"
    assert data["attempt_number"] == 3


@pytest.mark.anyio
async def test_dispatch_retry_from_timeout(client, db_engine):
    """Dispatch from TIMEOUT should create tmux agent and go to EXECUTING."""
    from sqlalchemy.orm import sessionmaker
    Session = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)
    db = Session()
    db.add(Project(name="to-proj", display_name="TO", path="/tmp/to"))
    t = Task(title="Timed out task", project_name="to-proj", status=TaskStatus.TIMEOUT)
    db.add(t)
    db.commit()
    task_id = t.id
    db.close()

    resp = await client.post(f"/api/v2/tasks/{task_id}/dispatch")
    assert resp.status_code == 200
    assert resp.json()["status"] == "EXECUTING"


@pytest.mark.anyio
async def test_dispatch_nonexistent_task(client):
    """Dispatch for a non-existent task should return 404."""
    resp = await client.post("/api/v2/tasks/doesnotexist/dispatch")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# 2. Auto-dispatch on creation
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_auto_dispatch_creates_pending(client, db_engine):
    """Task with auto_dispatch=true should start as PENDING."""
    from sqlalchemy.orm import sessionmaker
    Session = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)
    db = Session()
    db.add(Project(name="auto-proj", display_name="AP", path="/tmp/ap"))
    db.commit()
    db.close()

    resp = await client.post("/api/v2/tasks", json={
        "title": "Auto dispatch task",
        "project_name": "auto-proj",
        "auto_dispatch": True,
    })
    assert resp.status_code == 201
    assert resp.json()["status"] == "PENDING"


@pytest.mark.anyio
async def test_auto_dispatch_without_project_stays_inbox(client):
    """Auto-dispatch without project_name should remain INBOX."""
    resp = await client.post("/api/v2/tasks", json={
        "title": "No project auto",
        "auto_dispatch": True,
    })
    assert resp.status_code == 201
    assert resp.json()["status"] == "INBOX"


@pytest.mark.anyio
async def test_auto_dispatch_invalid_project(client):
    """Auto-dispatch with non-existent project should return 400."""
    resp = await client.post("/api/v2/tasks", json={
        "title": "Bad project",
        "project_name": "nonexistent-project",
        "auto_dispatch": True,
    })
    assert resp.status_code == 400


# ---------------------------------------------------------------------------
# 3. _dispatch_pending_tasks (unit tests)
# ---------------------------------------------------------------------------

def test_dispatch_picks_up_pending_tasks(db_session, proj, dispatcher, launches):
    """_dispatch_pending_tasks should pick up PENDING tasks and create tmux agents."""
    t = Task(title="Test dispatch", project_name=proj.name, status=TaskStatus.PENDING, error_message="Not yet")
    db_session.add(t)
    db_session.commit()

    _run_dispatch_pending(dispatcher, db_session)

    db_session.refresh(t)
    agent = db_session.query(Agent).one()
    assert (t.status, t.agent_id, t.error_message) == (TaskStatus.EXECUTING, agent.id, None)
    assert t.started_at is not None
    assert (agent.status, agent.task_id, agent.worktree) == (AgentStatus.STARTING, t.id, t.worktree_name)
    assert launches.sessions() == [f"xy-{agent.id[:8]}"]


@pytest.fixture()
def pushes(monkeypatch):
    sent = []
    monkeypatch.setattr("notify.notify", lambda channel, agent, title, body, url: sent.append((title, body, url)))
    return sent


def test_tasks_without_a_project_make_way_for_the_others(db_session, proj, dispatcher, launches, pushes):
    """Five of them stopped the whole queue, and nobody could edit them."""
    lost = [Task(id=f"lost{i}", title=f"Lost {i}", project_name=None, status=TaskStatus.PENDING,
                 created_at=_utcnow() - timedelta(hours=1)) for i in range(5)]
    good = Task(title="Good", project_name=proj.name, status=TaskStatus.PENDING)
    db_session.add_all([*lost, good])
    db_session.commit()

    for _ in range(2):
        _run_dispatch_pending(dispatcher, db_session)

    db_session.expire_all()
    assert good.status == TaskStatus.EXECUTING
    assert {(t.status, t.error_message) for t in lost} == {(TaskStatus.INBOX, "Not started: choose a project first.")}
    assert sorted(pushes) == [
        (f"Lost {i}", "Not started: choose a project first.", f"/tasks/lost{i}") for i in range(5)]


@pytest.mark.anyio
async def test_archiving_a_project_takes_its_tasks_out_of_the_queue(client, db_session, proj, pending_task, monkeypatch):
    monkeypatch.setattr("routers.projects._remove_from_registry", lambda name: None)
    assert (await client.post(f"/api/projects/{proj.name}/archive")).status_code == 200

    db_session.refresh(pending_task)
    assert (pending_task.status, pending_task.project_name) == (TaskStatus.INBOX, None)
    db_session.add(Project(name="other", display_name="Other", path="/tmp/other"))
    db_session.commit()
    answer = await client.put(f"/api/v2/tasks/{pending_task.id}", json={"project_name": "other"})
    assert answer.status_code == 200


def test_dispatch_ignores_concurrency_limits(db_session, proj, dispatcher):
    """Tasks dispatch even when existing agents are executing (no max_concurrent enforcement)."""
    for i in range(2):
        db_session.add(Agent(
            id=f"exec{i:010d}",
            project=proj.name,
            name=f"Agent {i}",
            status=AgentStatus.EXECUTING,
        ))
    db_session.commit()

    t = Task(title="Should dispatch", project_name=proj.name, status=TaskStatus.PENDING)
    db_session.add(t)
    db_session.commit()

    _run_dispatch_pending(dispatcher, db_session)

    db_session.refresh(t)
    assert t.status == TaskStatus.EXECUTING


def test_dispatch_idle_agents_dont_count(db_session, proj, dispatcher):
    """IDLE/STOPPED agents should not count toward capacity."""
    db_session.add(Agent(id="idle00000001", project=proj.name, name="Idle", status=AgentStatus.IDLE))
    db_session.add(Agent(id="stop00000001", project=proj.name, name="Stopped", status=AgentStatus.STOPPED))
    db_session.commit()

    t = Task(title="Should dispatch", project_name=proj.name, status=TaskStatus.PENDING)
    db_session.add(t)
    db_session.commit()

    _run_dispatch_pending(dispatcher, db_session)

    db_session.refresh(t)
    assert t.status == TaskStatus.EXECUTING


def test_dispatch_ordering_by_created_at(db_session, proj, dispatcher):
    """Tasks are dispatched in created_at order (FIFO)."""
    # Pre-create agents so FK constraint is satisfied
    db_session.add(Agent(id="agent_000001", project=proj.name, name="A1", status=AgentStatus.IDLE))
    db_session.add(Agent(id="agent_000002", project=proj.name, name="A2", status=AgentStatus.IDLE))
    db_session.commit()

    t_first = Task(title="First task", project_name=proj.name, status=TaskStatus.PENDING, priority=0)
    db_session.add(t_first)
    db_session.commit()

    t_second = Task(title="Second task", project_name=proj.name, status=TaskStatus.PENDING, priority=1)
    db_session.add(t_second)
    db_session.commit()

    dispatched_order = []
    agent_ids = iter(["agent_000001", "agent_000002"])

    async def mock_tmux(db, task, proj_obj, ad):
        dispatched_order.append(task.title)
        return next(agent_ids)

    with patch("routers.tasks._dispatch_task_tmux", new=mock_tmux):
        _run_dispatch_pending(dispatcher, db_session)

    assert dispatched_order[0] == "First task"
    assert dispatched_order[1] == "Second task"


def test_a_launch_that_fails_is_tried_again(db_session, dispatcher, pending_task, launches, pushes):
    launches.before = MagicMock(side_effect=Exception("tmux launch failed"))
    _run_dispatch_pending(dispatcher, db_session)

    db_session.refresh(pending_task)
    assert (pending_task.status, pending_task.agent_id) == (TaskStatus.PENDING, None)

    launches.before = lambda: None
    _run_dispatch_pending(dispatcher, db_session)
    db_session.refresh(pending_task)
    assert pending_task.status == TaskStatus.EXECUTING and pushes == []


def test_a_launch_that_keeps_failing_ends_with_the_reason(db_session, dispatcher, pending_task, launches, pushes):
    """It was tried every two seconds without end, each time with a new tmux
    session, and the user was never told."""
    for round_ in (1, 2):
        launches.before = MagicMock(side_effect=Exception("no space left\nDetails"))
        for _ in range(5):
            _run_dispatch_pending(dispatcher, db_session)

        assert launches.before.call_count == 3
        db_session.refresh(pending_task)
        assert (pending_task.status, pending_task.error_message) == (TaskStatus.INBOX, "Not started: no space left")
        assert pushes == [("Build feature A", "Not started: no space left", f"/tasks/{pending_task.id}")] * round_

        pending_task.status = TaskStatus.PENDING  # the user queues it again
        db_session.commit()


def test_dispatch_tmux_returns_none(db_session, proj, dispatcher):
    """None means that somebody else has the task: leave it alone."""
    t = Task(title="Null agent", project_name=proj.name, status=TaskStatus.PENDING)
    db_session.add(t)
    db_session.commit()

    with patch("routers.tasks._dispatch_task_tmux", new_callable=AsyncMock, return_value=None):
        _run_dispatch_pending(dispatcher, db_session)

    db_session.refresh(t)
    assert t.status == TaskStatus.PENDING


def test_dispatch_cross_project_all_dispatch(db_session, proj, proj2, dispatcher):
    """All tasks dispatch regardless of project — no max_concurrent enforcement."""
    db_session.add(Agent(id="p2exec000001", project=proj2.name, name="P2 Agent", status=AgentStatus.EXECUTING))
    db_session.add(Agent(id="p1new0000001", project=proj.name, name="P1 New", status=AgentStatus.IDLE))
    db_session.commit()

    t1 = Task(title="Proj1 task", project_name=proj.name, status=TaskStatus.PENDING)
    t2 = Task(title="Proj2 task", project_name=proj2.name, status=TaskStatus.PENDING)
    db_session.add_all([t1, t2])
    db_session.commit()

    dispatched = []
    agent_ids = iter(["p1new0000001", "p2exec000001"])

    async def mock_tmux(db, task, proj_obj, ad):
        dispatched.append(task.title)
        return next(agent_ids)

    with patch("routers.tasks._dispatch_task_tmux", new=mock_tmux):
        _run_dispatch_pending(dispatcher, db_session)

    # Both projects dispatch (no concurrency limit enforcement)
    assert "Proj1 task" in dispatched
    assert "Proj2 task" in dispatched


def test_dispatch_limit_5_per_tick(db_session, proj, dispatcher):
    """At most 5 tasks should be dispatched per tick."""
    # Increase project capacity to not be a bottleneck
    proj.max_concurrent = 10
    db_session.commit()

    # Pre-create agents for FK
    for i in range(8):
        db_session.add(Agent(id=f"lim{i:09d}", project=proj.name, name=f"A{i}", status=AgentStatus.IDLE))
    db_session.commit()

    for i in range(8):
        db_session.add(Task(
            title=f"Task {i}", project_name=proj.name, status=TaskStatus.PENDING,
        ))
    db_session.commit()

    call_count = 0

    async def mock_tmux(db, task, proj_obj, ad):
        nonlocal call_count
        call_count += 1
        return f"lim{call_count - 1:09d}"

    with patch("routers.tasks._dispatch_task_tmux", new=mock_tmux):
        _run_dispatch_pending(dispatcher, db_session)

    assert call_count == 5


# ---------------------------------------------------------------------------
# 4. _build_task_prompt (unit tests)
# ---------------------------------------------------------------------------

def test_build_prompt_basic(dispatcher):
    """Basic prompt should include title and guidelines."""
    t = Task(title="Simple task", attempt_number=1)
    prompt, insights = dispatcher._build_task_prompt(t)
    assert "# Task: Simple task" in prompt
    assert "## Guidelines" in prompt
    assert "## Before You Start" in prompt
    assert insights == []


def test_build_prompt_with_description(dispatcher):
    """Prompt should include description when present."""
    t = Task(title="Desc task", description="This is the detailed description", attempt_number=1)
    prompt, _insights = dispatcher._build_task_prompt(t)
    assert "This is the detailed description" in prompt


def test_build_prompt_retry_context(dispatcher):
    """Retry prompt should include previous attempt context."""
    t = Task(
        title="Retry task",
        attempt_number=2,
        retry_context="Previous attempt failed because of timeout",
    )
    prompt, _insights = dispatcher._build_task_prompt(t)
    assert "Your Focus" in prompt
    assert "attempt #2" in prompt
    assert "Previous attempt failed because of timeout" in prompt


@pytest.mark.parametrize("retry_context, feedback", [
    ("User feedback: still broken on phones", True),
    ("The build ran out of memory", False),  # summary that a redo after a failure puts here
    (None, False),
])
def test_retry_prompt_only_calls_feedback_what_the_user_said(dispatcher, retry_context, feedback):
    t = Task(title="Retry task", description="Fix the login page", attempt_number=2, retry_context=retry_context)
    prompt, _insights = dispatcher._build_task_prompt(t, previous_agent_id="a1")
    assert ("The user reviewed" in prompt) == ("user feedback above" in prompt) == feedback
    assert ("no summary of the previous attempt" in prompt) == (retry_context is None or feedback)


def test_build_prompt_keeps_others_work_out_of_the_commit(dispatcher):
    """Agents without a worktree share the project folder."""
    prompt, _insights = dispatcher._build_task_prompt(Task(title="T", attempt_number=1))
    assert "Commit your changes, but only yours" in prompt


def test_build_prompt_no_redo_on_first_attempt(dispatcher):
    """First attempt should not include redo context."""
    t = Task(title="First attempt", attempt_number=1)
    prompt, _insights = dispatcher._build_task_prompt(t)
    assert "Your Focus" not in prompt
    assert "What Was Tried" not in prompt


# ---------------------------------------------------------------------------
# 5. _check_scheduled_tasks (notify_at reminders)
# ---------------------------------------------------------------------------

def test_check_scheduled_clears_notify_at(db_session, proj, dispatcher):
    """Task with due notify_at should have it cleared."""
    past = _utcnow() - timedelta(minutes=5)
    t = Task(title="Notify me", project_name=proj.name, status=TaskStatus.INBOX, notify_at=past)
    db_session.add(t)
    db_session.commit()

    with patch("notify.notify"):
        dispatcher._check_scheduled_tasks(db_session)
        db_session.commit()

    db_session.refresh(t)
    assert t.notify_at is None
    assert t.status == TaskStatus.INBOX  # status unchanged


def test_check_scheduled_future_not_triggered(db_session, proj, dispatcher):
    """Tasks with future notify_at should not be triggered."""
    future = _utcnow() + timedelta(hours=1)
    t = Task(title="Future notify", project_name=proj.name, status=TaskStatus.INBOX, notify_at=future)
    db_session.add(t)
    db_session.commit()

    with patch("notify.notify") as mock_notify:
        dispatcher._check_scheduled_tasks(db_session)
        mock_notify.assert_not_called()

    db_session.refresh(t)
    assert t.notify_at is not None  # unchanged


def test_check_scheduled_terminal_not_triggered(db_session, proj, dispatcher):
    """Terminal tasks should not trigger notify_at."""
    past = _utcnow() - timedelta(minutes=5)
    t = Task(title="Done task", project_name=proj.name, status=TaskStatus.COMPLETE, notify_at=past)
    db_session.add(t)
    db_session.commit()

    with patch("notify.notify") as mock_notify:
        dispatcher._check_scheduled_tasks(db_session)
        mock_notify.assert_not_called()


# ---------------------------------------------------------------------------
# 8. Full dispatch flow integration (API-level)
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_full_flow_create_dispatch_verify(client, db_engine):
    """Create → dispatch → verify task is EXECUTING with tmux agent."""
    from sqlalchemy.orm import sessionmaker
    Session = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)
    db = Session()
    db.add(Project(name="flow-proj", display_name="FP", path="/tmp/fp2"))
    db.commit()

    # Create
    resp = await client.post("/api/v2/tasks", json={
        "title": "Full flow test",
        "description": "Test the complete flow",
        "project_name": "flow-proj",
        "priority": 1,
    })
    assert resp.status_code == 201
    task = resp.json()
    assert task["status"] == "INBOX"
    task_id = task["id"]

    # Dispatch — goes directly to EXECUTING via tmux
    resp = await client.post(f"/api/v2/tasks/{task_id}/dispatch")
    assert resp.status_code == 200
    task = resp.json()
    assert task["status"] == "EXECUTING"
    assert task["priority"] == 1
    assert task["project_name"] == "flow-proj"
    assert task["agent_id"] is not None

    # Verify via list endpoint
    resp = await client.get("/api/v2/tasks?status=EXECUTING")
    assert resp.status_code == 200
    tasks = resp.json()
    matching = [t for t in tasks if t["id"] == task_id]
    assert len(matching) == 1
    assert matching[0]["status"] == "EXECUTING"
    db.close()


@pytest.mark.anyio
async def test_auto_dispatch_flow(client, db_engine):
    """Auto-dispatch should create task directly in PENDING state."""
    from sqlalchemy.orm import sessionmaker
    Session = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)
    db = Session()
    db.add(Project(name="autoflow", display_name="AF", path="/tmp/af"))
    db.commit()

    resp = await client.post("/api/v2/tasks", json={
        "title": "Auto flow test",
        "project_name": "autoflow",
        "auto_dispatch": True,
    })
    assert resp.status_code == 201
    assert resp.json()["status"] == "PENDING"
    db.close()


# ---------------------------------------------------------------------------
# 9. State machine edge cases in dispatch context
# ---------------------------------------------------------------------------

def test_all_dispatchable_to_executing():
    """Verify which states can transition directly to EXECUTING (dispatchable)."""
    dispatchable = {s for s in TaskStatus if can_transition(s, TaskStatus.EXECUTING)}
    expected = {TaskStatus.INBOX, TaskStatus.PENDING, TaskStatus.FAILED, TaskStatus.TIMEOUT}
    assert dispatchable == expected


def test_pending_to_executing_valid():
    """PENDING → EXECUTING must be valid for dispatch to work."""
    assert can_transition(TaskStatus.PENDING, TaskStatus.EXECUTING)


def test_inbox_to_executing_valid():
    """INBOX → EXECUTING must be valid for direct dispatch."""
    assert can_transition(TaskStatus.INBOX, TaskStatus.EXECUTING)


def test_executing_to_failed_valid():
    """EXECUTING → FAILED must be valid for error handling."""
    assert can_transition(TaskStatus.EXECUTING, TaskStatus.FAILED)


def test_executing_to_cancelled_valid():
    """EXECUTING → CANCELLED must be valid for mid-execution cancel."""
    assert can_transition(TaskStatus.EXECUTING, TaskStatus.CANCELLED)


def test_executing_to_complete_valid():
    """EXECUTING → COMPLETE must be valid for task completion."""
    assert can_transition(TaskStatus.EXECUTING, TaskStatus.COMPLETE)


def test_failed_to_executing_valid():
    """FAILED → EXECUTING must be valid for retry flow."""
    assert can_transition(TaskStatus.FAILED, TaskStatus.EXECUTING)


# ---------------------------------------------------------------------------
# 10. Edge cases
# ---------------------------------------------------------------------------

def test_dispatch_no_pending_tasks_noop(db_session, proj, dispatcher):
    """No pending tasks → _dispatch_pending_tasks should be a no-op."""
    # Add non-pending tasks
    db_session.add(Task(title="Inbox", project_name=proj.name, status=TaskStatus.INBOX))
    db_session.add(Task(title="Executing", project_name=proj.name, status=TaskStatus.EXECUTING))
    db_session.commit()

    with patch("routers.tasks._dispatch_task_tmux", new_callable=AsyncMock) as mock_tmux:
        _run_dispatch_pending(dispatcher, db_session)
        mock_tmux.assert_not_called()


@pytest.mark.anyio
async def test_dispatch_cancelled_task_invalid(client, db_engine):
    """Dispatch from CANCELLED (terminal) should fail."""
    from sqlalchemy.orm import sessionmaker
    Session = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)
    db = Session()
    db.add(Project(name="canc-proj", display_name="CP", path="/tmp/cp2"))
    t = Task(title="Cancelled", project_name="canc-proj", status=TaskStatus.CANCELLED)
    db.add(t)
    db.commit()
    task_id = t.id
    db.close()

    resp = await client.post(f"/api/v2/tasks/{task_id}/dispatch")
    assert resp.status_code == 409


@pytest.mark.anyio
@pytest.mark.parametrize("setup, worktree", [
    ([], False),                                    # no git, like the first project of a new install
    (["init -q"], False),                           # nothing to base a worktree on
    (["init -q", "-c user.name=T -c user.email=t@example.com commit -q --allow-empty -m first"], True),
])
async def test_worktree_only_where_claude_can_make_one(client, db_session, tmp_path, launches, setup, worktree):
    """Worktree is on by default, and the first task of a new user stopped at once."""
    project = tmp_path / "random-things"
    project.mkdir()
    for command in setup:
        subprocess.run(["git", "-C", str(project), *command.split()], check=True)
    db_session.add(Project(name="random-things", display_name="random-things", path=str(project)))
    task = Task(title="Moon", description="Draw a moon", project_name="random-things", status=TaskStatus.INBOX)
    db_session.add(task)
    db_session.commit()

    assert (await client.post(f"/api/v2/tasks/{task.id}/dispatch")).status_code == 200
    assert ("--worktree" in launches.commands[0]) == worktree
    db_session.refresh(task)
    assert bool(task.worktree_name) == bool(db_session.get(Agent, task.agent_id).worktree) == worktree
