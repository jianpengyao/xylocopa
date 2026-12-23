"""An agent that has ended goes on in its session."""

import asyncio
import json
import os
import shutil
import threading
from unittest.mock import MagicMock

import pytest

import main
from agent_dispatcher import _write_session_owner
from models import Agent, AgentInsightSuggestion, AgentStatus, Message, Project, Task, TaskStatus
from session_cache import session_source_dir
from tests.background import until
from worker_manager import WorkerManager

URL = "/api/agents/aaaa11112222/resume"
SID = "11111111-1111-4111-8111-111111111111"


@pytest.fixture()
def folders(launches, monkeypatch):
    """The folders that Claude was started in."""
    started = []

    def create(name, folder, *args):
        started.append(folder)
        return launches._create(name, folder, *args)

    monkeypatch.setattr("routers.agents._create_tmux_claude_session", create)
    return started


@pytest.fixture()
def dispatcher(monkeypatch):
    d = MagicMock(_session_has_ended=lambda path: False)
    monkeypatch.setattr(main.app.state, "agent_dispatcher", d, raising=False)
    monkeypatch.setattr(main.app.state, "worker_manager", WorkerManager(), raising=False)
    return d


@pytest.fixture()
def agent(db_session, tmp_path, folders, dispatcher):
    (tmp_path / "app").mkdir()
    db_session.add(Project(name="app", display_name="App", path=str(tmp_path / "app")))
    db_session.flush()
    agent = Agent(id="aaaa11112222", project="app", name="Fix tables", status=AgentStatus.STOPPED, session_id=SID)
    db_session.add(agent)
    db_session.commit()
    return agent


def _resume(client, mode="tmux"):
    return client.post(URL, **({"json": {"mode": mode}} if mode else {}))


@pytest.mark.anyio
@pytest.mark.parametrize("status", [AgentStatus.STOPPED, AgentStatus.ERROR])
async def test_resume(client, db_session, agent, launches, folders, dispatcher, tmp_path, status):
    """What was learned up to the last stop is asked for again at the next one."""
    db_session.add(Task(id="task1", title="Tables", project_name="app", status=TaskStatus.COMPLETE, agent_summary="Done"))
    db_session.add_all(AgentInsightSuggestion(id=i, agent_id=agent.id, content="x", status=s)
                       for i, s in enumerate(["pending", "accepted"]))
    db_session.flush()
    agent.status, agent.task_id, agent.has_pending_suggestions, agent.insight_status = status, "task1", True, "failed"
    db_session.commit()

    assert (await _resume(client)).json()["status"] == "IDLE"

    db_session.expire_all()
    assert (agent.has_pending_suggestions, agent.insight_status) == (False, None)
    assert [s.status for s in db_session.query(AgentInsightSuggestion)] == ["accepted"]
    assert db_session.get(Task, "task1").agent_summary is None
    assert launches.sessions() == ["td-aaaa1111"] and f"--resume {SID}" in launches.commands[0]
    assert folders == [str(tmp_path / "app")]
    assert [m.content for m in db_session.query(Message)] == ["Agent resumed — syncing CLI session"]
    dispatcher.start_session_sync.assert_called_once_with(agent.id, SID, str(tmp_path / "app"))
    assert (await _resume(client)).status_code == 400


@pytest.mark.anyio
async def test_resume_an_agent_whose_task_was_started_again(client, db_session, agent):
    """What the newer agent did stays in the task."""
    db_session.add(Agent(id="bbbb11112222", project="app", name="b", status=AgentStatus.STOPPED))
    db_session.flush()
    db_session.add(Task(id="task1", title="Tables", project_name="app", status=TaskStatus.COMPLETE,
                        agent_id="bbbb11112222", agent_summary="Done"))
    db_session.flush()
    agent.task_id = "task1"
    db_session.commit()
    assert (await _resume(client)).status_code == 200
    db_session.expire_all()
    task = db_session.get(Task, "task1")
    assert (task.agent_id, task.agent_summary) == ("bbbb11112222", "Done")


@pytest.mark.anyio
async def test_resume_in_a_worktree(client, db_session, agent, folders, tmp_path):
    """`claude --resume` finds the session only in the folder where it was made."""
    agent.worktree = "fix"
    worktree = tmp_path / "app" / ".claude" / "worktrees" / "fix"
    worktree.mkdir(parents=True)
    db_session.commit()
    assert (await _resume(client)).status_code == 200
    assert folders == [str(worktree)]


@pytest.mark.anyio
async def test_two_clicks_start_claude_once(client, db_session, agent, launches):
    go_on = threading.Event()
    launches.before = lambda: go_on.wait(10)
    first = asyncio.ensure_future(_resume(client))
    await until(lambda: launches.commands)
    second = await _resume(client)
    go_on.set()
    assert ((await first).status_code, second.status_code) == (200, 400)
    assert len(launches.commands) == len(launches.sessions()) == 1


@pytest.mark.anyio
async def test_resume_that_fails_can_be_tried_again(client, db_session, agent, launches):
    def fail():
        raise RuntimeError("no space left")
    launches.before = fail
    with pytest.raises(RuntimeError, match="no space left"):
        await _resume(client)
    db_session.refresh(agent)
    assert agent.status == AgentStatus.ERROR
    launches.before = lambda: None
    assert (await _resume(client)).json()["status"] == "IDLE"


@pytest.mark.anyio
async def test_no_resume(client, db_session, agent, launches, tmp_path):
    """The answer says why, and the agent stays as it is."""
    project = db_session.get(Project, "app")
    project.archived = True
    db_session.commit()
    answer = await _resume(client)
    assert answer.status_code == 400 and "archived" in answer.json()["detail"]

    project.archived = False
    db_session.commit()
    shutil.rmtree(tmp_path / "app")  # a disk that is not mounted
    answer = await _resume(client)
    assert answer.status_code == 409 and str(tmp_path / "app") in answer.json()["detail"]

    # It went on as another agent. A subagent is none.
    db_session.add_all([
        Agent(id="bbbb11112222", project="app", name="next", status=AgentStatus.IDLE, parent_id=agent.id),
        Agent(id="cccc11112222", project="app", name="sub", status=AgentStatus.IDLE, parent_id=agent.id, is_subagent=True)])
    db_session.commit()
    answer = await _resume(client)
    detail = json.loads(answer.json()["detail"])
    assert (answer.status_code, detail["reason"], detail["successor_id"]) == (409, "superseded", "bbbb11112222")
    db_session.refresh(agent)
    assert agent.status == AgentStatus.STOPPED and launches.commands == []


# ---- Without a launch: Claude still runs, only the sync had ended ----

def _transcript(folder, session):
    sessions = session_source_dir(str(folder))
    os.makedirs(sessions, exist_ok=True)
    path = os.path.join(sessions, f"{session}.jsonl")
    with open(path, "w") as f:
        f.write(json.dumps({"type": "user"}) + "\n")
    return path


@pytest.mark.anyio
async def test_follow_the_session_again(client, db_session, agent, launches, dispatcher, tmp_path, monkeypatch):
    monkeypatch.setattr("agent_dispatcher._detect_tmux_pane_for_session", lambda session, path: "%7")
    _transcript(tmp_path / "app", SID)
    answer = (await _resume(client, mode=None)).json()
    assert (answer["status"], answer["tmux_pane"], launches.commands) == ("IDLE", "%7", [])
    dispatcher.start_session_sync.assert_called_once_with(agent.id, SID, str(tmp_path / "app"))


@pytest.mark.anyio
@pytest.mark.parametrize("worktree", [None, "fix"])
async def test_an_agent_that_does_not_know_its_session(client, db_session, agent, dispatcher, tmp_path, monkeypatch, worktree):
    """It took the newest one of the project, whoever had made it, and stayed "starting" for ever."""
    monkeypatch.setattr("agent_dispatcher._detect_tmux_pane_for_session", lambda session, path: "%7")
    db_session.add(Agent(id="bbbb11112222", project="app", name="other", status=AgentStatus.IDLE, session_id="other"))
    agent.session_id, agent.worktree = None, worktree
    db_session.commit()
    folder = tmp_path / "app" / ".claude" / "worktrees" / "fix" if worktree else tmp_path / "app"
    folder.mkdir(parents=True, exist_ok=True)
    for age, session, owner in [(3, "before", agent.id), (2, SID, agent.id), (1, "other", "bbbb11112222"), (0, "users", None)]:
        path = _transcript(folder, session)
        os.utime(path, (1e9 - age, 1e9 - age))
        if owner:
            _write_session_owner(os.path.dirname(path), session, owner)
    assert (await _resume(client, mode=None)).json()["session_id"] == SID
    assert [call.args[1] for call in dispatcher.start_session_sync.call_args_list] == [SID]


@pytest.mark.anyio
async def test_no_session_of_its_own(client, db_session, agent, dispatcher, tmp_path):
    db_session.add(Agent(id="bbbb11112222", project="app", name="other", status=AgentStatus.IDLE, session_id="other"))
    agent.session_id = None
    db_session.commit()
    _write_session_owner(os.path.dirname(_transcript(tmp_path / "app", "other")), "other", "bbbb11112222")
    answer = await _resume(client, mode=None)
    assert (answer.status_code, answer.json()["session_id"]) == (200, None)
    dispatcher.start_session_sync.assert_not_called()
