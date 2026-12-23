"""What the user decides when an agent ends: the outcome of its task, the insights
that go into PROGRESS.md, and whether the agent is deleted for good."""

import json
import os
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
                  session_id=SID, tmux_pane=launches._create("td-aaaa1111", str(tmp_path), "claude"))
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
        (name, arguments), = jobs
        assert name == "_generate_retry_summary_background" and arguments[-1] == ""  # no tries before this one
    else:
        assert jobs == []
    # The chat shows it, too
    shown = (await client.get(f"{AGENT}/display/sent")).json()["messages"]
    assert ["Agent stopped", *([choice["incomplete_reason"]] if said else [])] == [
        m["content"] for m in shown if m["role"] == "SYSTEM"]


@pytest.mark.anyio
async def test_the_third_try_also_hears_of_the_first(client, db_session, agent, jobs):
    """The summary of a try was written without what its agent had been told, so
    the user's words and the findings of the first try ended with the second."""
    task = db_session.get(Task, "task1")
    task.attempt_number, task.retry_context, task.agent_summary = 2, "User feedback: Not in red", "- the old library is too slow"
    db_session.commit()

    await client.delete(AGENT, params={"task_complete": False, "incomplete_reason": "Wider"})

    (_, arguments), = jobs
    assert arguments[-2:] == ("Wider", "User feedback: Not in red\n\n- the old library is too slow")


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


# ---- Insights ----

@pytest.fixture()
def insights(db_session, agent):
    """Three suggestions that wait for the user, by their number."""
    db_session.execute(text("CREATE VIRTUAL TABLE progress_insights_fts USING fts5(content, content='progress_insights', content_rowid='id')"))
    agent.status, agent.has_pending_suggestions = AgentStatus.STOPPED, True
    db_session.add_all(AgentInsightSuggestion(id=i, agent_id=agent.id, content=f"Insight {i}") for i in (1, 2, 3))
    db_session.add(Agent(id="bbbb11112222", project="app", name="other", status=AgentStatus.STOPPED))
    db_session.flush()
    db_session.add(AgentInsightSuggestion(id=9, agent_id="bbbb11112222", content="Of another agent"))
    db_session.commit()


async def _listed(client, status):
    return [s["id"] for s in (await client.get(f"{AGENT}/suggestions", params={"status": status})).json()]


@pytest.mark.anyio
@pytest.mark.parametrize("before, start", [
    (None, ""), ("", ""), ("# Progress", "# Progress\n\n"), ("# Progress\n", "# Progress\n\n"),
    ("# Progress\n\n", "# Progress\n\n")])
async def test_apply_insights(client, db_session, agent, insights, tmp_path, before, start):
    file = tmp_path / "app" / "PROGRESS.md"
    if before is not None:
        file.write_text(before)
    answer = await client.post(f"{AGENT}/apply-suggestions", json={
        "accepted": [{"id": 1}, {"id": 2, "edited_content": "Better words"}, {"id": 9}], "rejected_ids": [9]})
    assert answer.json() == {"success": True, "accepted": 2}

    written = file.read_text()
    assert written.startswith(start + "## 20") and written.endswith(" — Tables\n1. Insight 1\n2. Better words\n")
    assert [i.content for i in db_session.query(ProgressInsight).order_by(ProgressInsight.id)] == ["Insight 1", "Better words"]
    assert (await _listed(client, "accepted"), await _listed(client, "rejected")) == ([1, 2], [3])
    assert await _listed(client, "processed") == [1, 2, 3] and await _listed(client, "pending") == []
    db_session.expire_all()
    assert not agent.has_pending_suggestions
    assert db_session.get(AgentInsightSuggestion, 9).status == "pending"


@pytest.mark.anyio
async def test_apply_insights_twice(client, db_session, insights, tmp_path):
    """Two devices, or a slow answer and a second click."""
    for _ in range(2):
        assert (await client.post(f"{AGENT}/apply-suggestions", json={"accepted": [{"id": 1}]})).status_code == 200
    assert (tmp_path / "app" / "PROGRESS.md").read_text().count("Insight 1") == 1
    assert (await _listed(client, "accepted"), await _listed(client, "rejected")) == ([1], [2, 3])


@pytest.mark.anyio
async def test_insights_that_can_not_be_written_down_stay(client, db_session, agent, insights, tmp_path):
    """They counted as accepted, and were nowhere."""
    (tmp_path / "app" / "PROGRESS.md").mkdir()
    answer = await client.post(f"{AGENT}/apply-suggestions", json={"accepted": [{"id": 1}], "rejected_ids": [2]})
    assert answer.status_code == 500 and "PROGRESS.md" in answer.json()["detail"]
    assert await _listed(client, "pending") == [1, 2, 3]
    db_session.expire_all()
    assert agent.has_pending_suggestions


@pytest.mark.anyio
async def test_insights_are_not_written_through_a_link_out_of_the_project(client, insights, tmp_path):
    (tmp_path / "bashrc").write_text("mine")
    (tmp_path / "app" / "PROGRESS.md").symlink_to("../bashrc")
    answer = await client.post(f"{AGENT}/apply-suggestions", json={"accepted": [{"id": 1}]})
    assert answer.status_code == 400 and "outside the project" in answer.json()["detail"]
    assert (tmp_path / "bashrc").read_text() == "mine"
    assert await _listed(client, "pending") == [1, 2, 3]


@pytest.mark.anyio
async def test_insights_leave_the_rest_of_the_file_as_it_is(client, insights, tmp_path):
    """A letter in an old encoding was replaced by a question mark."""
    file = tmp_path / "app" / "PROGRESS.md"
    file.write_bytes(b"caf\xe9\r\n")
    await client.post(f"{AGENT}/apply-suggestions", json={"accepted": [{"id": 1}]})
    assert file.read_bytes().startswith(b"caf\xe9\r\n\n## 20")


@pytest.mark.anyio
async def test_discard_insights(client, db_session, agent, insights, tmp_path):
    assert (await client.delete(f"{AGENT}/suggestions")).json() == {"success": True}
    assert await _listed(client, "rejected") == [1, 2, 3]
    db_session.expire_all()
    assert not agent.has_pending_suggestions and db_session.get(AgentInsightSuggestion, 9).status == "pending"
    assert not (tmp_path / "app" / "PROGRESS.md").exists()


@pytest.mark.anyio
@pytest.mark.parametrize("fields, refused", [
    ({}, None),
    ({"insight_status": "failed", "task_id": None}, None),
    ({"insight_status": "generating"}, "The lessons are being written already."),
    ({"has_pending_suggestions": True}, "There are lessons to look at already."),
    ({"status": AgentStatus.IDLE}, "Stop the agent first."),
])
async def test_ask_for_insights_again(client, db_session, agent, jobs, fields, refused):
    for column, value in {"status": AgentStatus.STOPPED, **fields}.items():
        setattr(agent, column, value)
    db_session.commit()
    answer = await client.post(f"{AGENT}/regenerate-insights")
    if refused:
        assert (answer.status_code, answer.json()["detail"], jobs) == (400, refused, [])
        return
    db_session.expire_all()
    assert agent.insight_status == "generating"
    (name, arguments), = jobs
    assert name == "_run_agent_summary_background" and arguments[2] == ("Tables" if agent.task_id else "Unknown task")


# ---- Delete for good ----

def _session(folder, session):
    """A transcript with its folder of tool results."""
    sessions = session_source_dir(str(folder))
    os.makedirs(os.path.join(sessions, session))
    path = os.path.join(sessions, f"{session}.jsonl")
    with open(path, "w") as f:
        f.write(json.dumps({"type": "user"}) + "\n")
    return path


@pytest.mark.anyio
async def test_delete_for_good(client, db_session, agent, launches, tmp_path, with_or_without_dispatcher):
    """Everything of this agent goes, and nothing of another one."""
    worktree = tmp_path / "app" / ".claude" / "worktrees" / "fix"
    worktree.mkdir(parents=True)
    agent.status, agent.worktree = AgentStatus.STOPPED, "fix"
    db_session.add_all([
        Agent(id="cccc11112222", project="app", name="sub", status=AgentStatus.STOPPED, parent_id=agent.id, is_subagent=True),
        Agent(id="bbbb11112222", project="app", name="next", status=AgentStatus.IDLE, parent_id=agent.id, session_id="other")])
    db_session.flush()
    db_session.add_all([
        Message(id="sub1", agent_id="cccc11112222", role=MessageRole.AGENT, content="x"),
        Message(id="next1", agent_id="bbbb11112222", role=MessageRole.USER, content="Go on")])
    db_session.flush()
    db_session.add_all(BookmarkedMessage(message_id=m, agent_id=a, project="app") for m, a in [
        ("prompt", agent.id), ("next1", "bbbb11112222")])
    db_session.commit()
    gone, stays = _session(worktree, SID), _session(tmp_path / "app", "other")
    for one in (agent.id, "bbbb11112222"):
        display_writer.pre_sent_create(one, {"id": f"q-{one}", "role": "USER", "content": "later", "status": "queued",
                                             "source": "web", "created_at": "2026-01-01T00:00:00+00:00"})

    assert (await client.delete(f"{AGENT}/permanent")).json()["deleted_subagents"] == 1

    db_session.expire_all()
    assert [a.id for a in db_session.query(Agent)] == ["bbbb11112222"]
    assert [m.id for m in db_session.query(Message)] == ["next1"]
    assert [b.message_id for b in db_session.query(BookmarkedMessage)] == ["next1"]
    assert db_session.get(Agent, "bbbb11112222").parent_id is None
    assert db_session.get(Task, "task1").agent_id is None  # the task itself stays
    assert (os.path.exists(gone), os.path.exists(gone[:-6]), os.path.exists(stays), os.path.exists(stays[:-6])) == (
        False, False, True, True)
    assert os.listdir(display_writer.DISPLAY_DIR) == ["bbbb11112222.jsonl"]
    assert display_writer.pre_sent_list("aaaa11112222") == []
    assert launches.sessions() == []  # it had lingered
    assert (await client.get(AGENT)).status_code == 404
