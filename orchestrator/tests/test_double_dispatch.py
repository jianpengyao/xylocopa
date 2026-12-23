"""A task is started once, however often and from wherever it is asked for, and
a task that is cancelled while it starts gets no agent."""

import asyncio
import threading
from unittest.mock import MagicMock

import pytest
from sqlalchemy.orm import sessionmaker

import main
from agent_dispatcher import AgentDispatcher
from models import Agent, AgentStatus, Project, Task, TaskStatus
from tests.background import until
from worker_manager import WorkerManager


@pytest.fixture()
def dispatcher(db_engine, monkeypatch):
    monkeypatch.setattr("agent_dispatcher.SessionLocal",
                        sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False))
    monkeypatch.setattr("agent_dispatcher._query_insights_threadsafe", lambda *args: [])
    d = AgentDispatcher(MagicMock(spec=WorkerManager))
    monkeypatch.setattr(d, "_emit", lambda message: message.close())
    monkeypatch.setattr(main.app.state, "agent_dispatcher", d, raising=False)
    monkeypatch.setattr(main.app.state, "permission_manager", None, raising=False)
    return d


@pytest.fixture()
def task(db_session, tmp_path, dispatcher, launches):
    db_session.add(Project(name="app", display_name="App", path=str(tmp_path)))
    task = Task(id="task1", title="Tables", description="Fix the tables", project_name="app",
                status=TaskStatus.INBOX)
    db_session.add(task)
    db_session.commit()
    return task


@pytest.fixture()
def tmux_starts(launches):
    """tmux doesn't come up before `go_on` is set."""
    go_on = threading.Event()
    launches.before = lambda: go_on.wait(3)
    yield go_on
    go_on.set()


def _post(client, verb):
    return asyncio.ensure_future(client.post(f"/api/v2/tasks/task1/{verb}"))


@pytest.mark.anyio
async def test_a_second_click_starts_no_second_agent(client, db_session, task, launches, tmux_starts):
    first = _post(client, "dispatch")
    await until(lambda: launches.commands)
    second = _post(client, "dispatch")
    await asyncio.wait([second], timeout=1)
    tmux_starts.set()

    assert ((await first).status_code, (await second).status_code) == (200, 409)
    await until(lambda: launches.prompts)
    db_session.refresh(task)
    agent = db_session.query(Agent).one()
    assert (task.status, task.agent_id) == (TaskStatus.EXECUTING, agent.id)
    assert (await first).json()["agent_id"] == agent.id
    assert len(launches.commands) == len(launches.prompts) == len(launches.sessions()) == 1


@pytest.mark.anyio
async def test_a_click_and_the_queue_start_one_agent(client, db_session, dispatcher, task, launches, tmux_starts):
    task.status = TaskStatus.PENDING
    db_session.commit()

    queue = asyncio.ensure_future(dispatcher._dispatch_pending_tasks(db_session))
    await until(lambda: launches.commands)
    click = _post(client, "dispatch")
    await asyncio.wait([click], timeout=1)
    tmux_starts.set()

    await queue
    assert (await click).status_code == 409
    assert db_session.query(Agent).count() == len(launches.commands) == 1


@pytest.mark.anyio
async def test_a_task_that_is_cancelled_while_tmux_starts_gets_no_agent(
        client, db_session, task, launches, tmux_starts):
    """The agent started all the same and got the prompt."""
    start = _post(client, "dispatch")
    await until(lambda: launches.commands)
    assert (await _post(client, "cancel")).status_code == 200
    tmux_starts.set()

    assert (await start).status_code == 409
    db_session.refresh(task)
    assert task.status == TaskStatus.CANCELLED
    assert {a.status for a in db_session.query(Agent)} <= {AgentStatus.STOPPED}
    assert launches.sessions() == launches.prompts == []


@pytest.mark.anyio
async def test_a_task_that_is_cancelled_before_its_prompt_gets_no_agent(
        client, db_session, dispatcher, task, launches, monkeypatch):
    prepared, prepare = asyncio.Event(), dispatcher._prepare_dispatch

    async def slowly(*args, **kwargs):
        await prepared.wait()
        return await prepare(*args, **kwargs)

    monkeypatch.setattr(dispatcher, "_prepare_dispatch", slowly)
    start = _post(client, "dispatch")
    await until(launches.sessions)
    await until(lambda: dispatcher._launch_tasks)
    assert (await _post(client, "cancel")).status_code == 200
    prepared.set()

    assert (await start).status_code == 409
    db_session.refresh(task)
    assert task.status == TaskStatus.CANCELLED
    assert {a.status for a in db_session.query(Agent)} == {AgentStatus.STOPPED}
    assert launches.sessions() == launches.prompts == []


@pytest.mark.anyio
@pytest.mark.parametrize("verb, end", [("cancel", TaskStatus.CANCELLED), ("complete", TaskStatus.COMPLETE)])
async def test_a_running_task_can_be_ended(client, db_session, task, launches, verb, end):
    """This was an error 500, after the agent's tmux session was already gone."""
    assert (await _post(client, "dispatch")).status_code == 200
    answer = await _post(client, verb)

    assert (answer.status_code, answer.json()["status"]) == (200, end.value)
    assert db_session.query(Agent).one().status == AgentStatus.STOPPED
    assert launches.sessions() == []


@pytest.mark.anyio
@pytest.mark.parametrize("broken", ["tmux", "prompt"])
async def test_a_launch_that_fails_leaves_the_task_as_it_was(
        client, db_session, dispatcher, task, launches, monkeypatch, broken):
    def fail(*args, **kwargs):
        raise RuntimeError("no space left")

    if broken == "tmux":
        launches.before = fail
    else:
        monkeypatch.setattr(dispatcher, "_prepare_dispatch", fail)
    kept = dict(status=TaskStatus.FAILED, attempt_number=2, agent_summary="Tried this and that",
                retry_context="Look at the borders", error_message="Boom")
    for column, value in kept.items():
        setattr(task, column, value)
    db_session.commit()

    with pytest.raises(RuntimeError, match="no space left"):
        await _post(client, "dispatch")

    db_session.refresh(task)
    assert {column: getattr(task, column) for column in kept} == kept
    assert task.agent_id is None
    assert {a.status for a in db_session.query(Agent)} <= {AgentStatus.ERROR}
    assert launches.sessions() == []


@pytest.mark.anyio
async def test_the_next_attempt_reads_the_last_one_that_ran(client, db_session, dispatcher, task, launches, monkeypatch):
    """Its prompt named the agent of a launch that had failed, which has no conversation."""
    db_session.add(Agent(id="ran000000000", project="app", name="ran", task_id="task1", session_id="s1",
                         status=AgentStatus.STOPPED))
    task.status = TaskStatus.FAILED
    db_session.commit()

    prepare = dispatcher._prepare_dispatch
    monkeypatch.setattr(dispatcher, "_prepare_dispatch", MagicMock(side_effect=RuntimeError("no space left")))
    with pytest.raises(RuntimeError):
        await _post(client, "dispatch")
    monkeypatch.setattr(dispatcher, "_prepare_dispatch", prepare)
    assert (await _post(client, "dispatch")).status_code == 200

    await until(lambda: launches.prompts)
    assert 'session_read(session_id="ran000000000")' in launches.prompts[0]
