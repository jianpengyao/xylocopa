"""Summaries after a redo: the next agent gets the retry summary, whole.

Stopping an agent with "redo" can start two jobs, one for insights and one for
the retry summary. Both used to write Task.agent_summary, so the one that ended
last won, and the text was cut after 2000 characters.
"""

import subprocess
from unittest.mock import MagicMock

import pytest

from agent_dispatcher import AgentDispatcher
from models import Agent, AgentMode, AgentStatus, Message, MessageRole, MessageStatus, Project, Task, TaskStatus
from routers import projects
from tests.auth_helpers import make_auth_db

GENERATING = ":::generating:::"
INSIGHTS = "1. First insight.\n2. Second insight."


@pytest.fixture
def Session(tmp_path, monkeypatch):
    Session, _engine = make_auth_db(tmp_path)
    monkeypatch.setattr(projects, "SessionLocal", Session)
    monkeypatch.setattr(projects, "_main_event_loop", None)
    db = Session()
    db.add(Project(name="p", display_name="p", path=str(tmp_path)))
    db.commit()
    db.close()
    return Session


@pytest.fixture
def add(Session):
    def add(status, summary=GENERATING, agents=("old",), task_agent="old", attempt=2):
        """A task with its agents, the first of which has a conversation."""
        db = Session()
        db.add(Task(id="t", title="T", project_name="p", status=status, attempt_number=attempt,
                    agent_summary=summary, agent_id=task_agent, retry_context="User feedback: again"))
        db.commit()
        for name in agents:
            db.add(Agent(id=name, project="p", name=name, mode=AgentMode.AUTO, status=AgentStatus.STOPPED, task_id="t"))
        db.add(Message(agent_id=agents[0], role=MessageRole.USER, content="do it", status=MessageStatus.COMPLETED))
        db.commit()
        db.close()
    return add


def summary(Session):
    db = Session()
    try:
        return db.get(Task, "t").agent_summary
    finally:
        db.close()


def make_insights(monkeypatch):
    process = MagicMock(returncode=0)
    process.communicate.return_value = (INSIGHTS, "")
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: process)
    projects._run_agent_summary_background("old", "old", "T", "p", "/p")


def make_retry_summary(monkeypatch, answer):
    def run(*args, **kwargs):
        if isinstance(answer, Exception):
            raise answer
        return subprocess.CompletedProcess(args, 0, answer, "")
    monkeypatch.setattr(subprocess, "run", run)
    projects._generate_retry_summary_background("old", "t", "T", "p", "/p", "again")


@pytest.mark.parametrize("insights_last", [True, False])
def test_redo_keeps_the_retry_summary(Session, add, monkeypatch, insights_last):
    add(TaskStatus.INBOX)
    if insights_last:
        make_retry_summary(monkeypatch, "What was tried")
        make_insights(monkeypatch)
    else:
        make_insights(monkeypatch)
        assert summary(Session) == GENERATING  # not the insights for a while
        make_retry_summary(monkeypatch, "What was tried")
    assert summary(Session) == "What was tried"


def test_insights_describe_a_finished_task(Session, add, monkeypatch):
    add(TaskStatus.COMPLETE, summary=None)
    make_insights(monkeypatch)
    assert summary(Session) == INSIGHTS


def test_insights_of_an_earlier_agent(Session, add, monkeypatch):
    add(TaskStatus.COMPLETE, summary="of the new agent", agents=("old", "new"), task_agent="new")
    make_insights(monkeypatch)
    assert summary(Session) == "of the new agent"


def test_summary_is_not_cut(Session, add, monkeypatch):
    add(TaskStatus.INBOX)
    text = "\n".join(f"- point {i}: " + "x" * 400 for i in range(10))
    make_retry_summary(monkeypatch, text)
    assert summary(Session) == text


def test_far_too_long_summary_ends_with_a_whole_line():
    text = "\n".join(f"- point {i}: " + "x" * 400 for i in range(50))
    clipped = projects._clip_summary(text)
    assert 7000 < len(clipped) <= projects.SUMMARY_MAX_CHARS
    assert text.startswith(clipped + "\n")


@pytest.mark.parametrize("answer", [
    "", "Execution error", subprocess.TimeoutExpired("claude", 120), FileNotFoundError("claude")])
def test_a_failed_summary_can_be_started_again(Session, add, monkeypatch, answer):
    add(TaskStatus.INBOX)
    make_retry_summary(monkeypatch, answer)
    assert summary(Session) is None  # the UI shows "Generate summary"


def test_the_summary_carries_the_earlier_tries_on(Session, add, monkeypatch):
    add(TaskStatus.INBOX, attempt=3)
    asked = []
    monkeypatch.setattr(projects, "_ask_claude", lambda job, key, prompt, *args, **kwargs: asked.append(prompt) or "ok")
    projects._generate_retry_summary_background("old", "t", "T", "p", "/p", "again", "User feedback: Not in red")
    projects._generate_retry_summary_background("old", "t", "T", "p", "/p", "again")
    assert "<earlier>\nUser feedback: Not in red\n</earlier>" in asked[0] and "- what still holds of <earlier>" in asked[0]
    assert "earlier" not in asked[1]


def test_no_conversation(Session, add, monkeypatch):
    add(TaskStatus.INBOX)
    db = Session()
    db.query(Message).delete()
    db.commit()
    db.close()
    make_retry_summary(monkeypatch, "unused")
    assert summary(Session) is None


def test_summary_after_the_agent_was_resumed(Session, add, monkeypatch):
    add(TaskStatus.EXECUTING, summary=None)
    make_retry_summary(monkeypatch, "too late")
    assert summary(Session) is None


def test_long_conversation_keeps_start_and_end():
    parts = [f"[AGENT] {i} " + "x" * 90 for i in range(1000)]
    text = projects._drop_middle(parts, first=1000, last=5000)
    assert text.startswith(parts[0]) and text.endswith(parts[-1])
    assert "messages omitted" in text
    assert len(text) < 6200
    assert projects._drop_middle(parts, first=50_000, last=60_000) == "\n".join(parts)


@pytest.mark.parametrize("text, wanted", [
    ("What was tried", "Look there for details"), (GENERATING, "no summary of the previous attempt yet")])
def test_next_agent_knows_where_to_read_more(Session, add, text, wanted):
    add(TaskStatus.EXECUTING, summary=text, agents=("first", "second", "new"), task_agent="new", attempt=3)
    db = Session()
    task = db.get(Task, "t")
    task.description = "the task itself"
    prompt = AgentDispatcher(MagicMock())._wrap_dispatch_prompt(
        db, db.get(Agent, "new"), db.get(Project, "p"), "ignored", task, [])
    db.close()
    tried = prompt[prompt.index("## What Was Tried (attempt #2)"):prompt.index("## Original Task")]
    assert wanted in tried
    assert 'session_read(session_id="second")' in tried
    assert GENERATING not in prompt
