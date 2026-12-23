"""The backup copies of the transcripts of running agents. After a deleted or
damaged ~/.claude they are what is left of a conversation."""

import asyncio
import json
import os
from unittest.mock import MagicMock

import pytest

import session_cache
from agent_dispatcher import AgentDispatcher
from models import Agent, AgentStatus, Project
from tests.background import until

SID = "11111111-1111-4111-8111-111111111111"


@pytest.fixture()
def home(tmp_path, monkeypatch):
    """`home.write` adds entries to the transcript of a session that runs in a folder."""
    monkeypatch.setattr(session_cache, "CLAUDE_HOME", str(tmp_path / "claude"))
    monkeypatch.setattr(session_cache, "CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(session_cache, "_encoded_name_cache", {})

    class Home:
        project = str(tmp_path / "app")

        def transcript(self, cwd=None, sid=SID):
            return os.path.join(session_cache.session_source_dir(cwd or self.project), f"{sid}.jsonl")

        def copy(self, cwd=None, sid=SID):
            return os.path.join(session_cache.session_cache_dir(cwd or self.project), f"{sid}.jsonl")

        def write(self, *texts, mode="a", **which):
            path = self.transcript(**which)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, mode) as f:
                f.writelines(json.dumps({"text": text}) + "\n" for text in texts)

        def read(self, path):
            with open(path) as f:
                return [json.loads(line)["text"] for line in f]

    os.mkdir(Home.project)
    return Home()


def test_the_copy_grows_with_the_transcript(home):
    assert session_cache.cache_session(SID, home.project) is False  # nothing was said yet
    home.write("one")
    assert session_cache.cache_session(SID, home.project) is True
    assert session_cache.cache_session(SID, home.project) is False
    home.write("two", "three")
    assert session_cache.cache_session(SID, home.project) is True
    assert home.read(home.copy()) == ["one", "two", "three"]


def test_a_half_written_line_is_completed_later(home):
    home.write("one")
    with open(home.transcript(), "a") as f:
        f.write('{"text": ')
        f.flush()
        session_cache.cache_session(SID, home.project)
        f.write('"two"}\n')
    session_cache.cache_session(SID, home.project)
    assert home.read(home.copy()) == ["one", "two"]


def test_a_transcript_that_was_written_anew_is_copied_anew(home):
    """Compaction writes a shorter one. When that had grown longer than the copy,
    its end was put behind the old text, in the middle of a line."""
    home.write("a long first conversation", "with a second line")
    session_cache.cache_session(SID, home.project)
    home.write("summary", mode="w")
    assert session_cache.cache_session(SID, home.project) is False  # the copy still has more
    home.write("and then many new things were said", "and even more of them")
    assert session_cache.cache_session(SID, home.project) is True
    assert home.read(home.copy()) == home.read(home.transcript())


def test_subagents_are_in_the_copy(home):
    """Only what they had said in the first seconds of the first one was."""
    home.write("one")
    folder = os.path.join(os.path.dirname(home.transcript()), SID, "subagents")
    copy = os.path.join(os.path.dirname(home.copy()), SID, "subagents")
    os.makedirs(folder)
    for name in ("agent-1.jsonl", "agent-2.jsonl"):
        for text in ("started", "\nfinished"):
            with open(os.path.join(folder, name), "a") as f:
                f.write(text)
            assert session_cache.cache_session(SID, home.project) is True
    assert session_cache.cache_session(SID, home.project) is False
    for name in ("agent-1.jsonl", "agent-2.jsonl"):
        with open(os.path.join(copy, name)) as f:
            assert f.read() == "started\nfinished"


@pytest.fixture()
async def backups(db_session, home, monkeypatch):
    """The loop that makes the copies, without its minutes of waiting."""
    monkeypatch.setattr(session_cache, "SESSION_CACHE_INTERVAL", 0.01)
    db_session.add(Project(name="app", display_name="App", path=home.project))
    db_session.commit()
    loop = asyncio.ensure_future(session_cache.run_session_cache_loop(AgentDispatcher(MagicMock()).get_active_sessions))
    yield loop
    loop.cancel()
    await asyncio.gather(loop, return_exceptions=True)


def _agent(db, agent_id, sid, status=AgentStatus.IDLE, **fields):
    db.add(Agent(id=agent_id, project="app", name="a", status=status, session_id=sid, **fields))
    db.commit()


@pytest.mark.anyio
async def test_running_agents_are_backed_up(db_session, home, backups):
    """Also those in a worktree, whose transcripts are in a folder of their own."""
    worktree = os.path.join(home.project, ".claude", "worktrees", "fix")
    os.makedirs(worktree)
    home.write("in the project", sid="s-idle")
    home.write("at work", sid="s-busy")
    home.write("in the worktree", sid="s-tree", cwd=worktree)
    home.write("ended", sid="s-ended")
    _agent(db_session, "ended0000000", "s-ended", AgentStatus.STOPPED)
    _agent(db_session, "idle00000000", "s-idle")
    _agent(db_session, "busy00000000", "s-busy", AgentStatus.EXECUTING)
    _agent(db_session, "tree00000000", "s-tree", worktree="fix")

    await until(lambda: os.path.exists(home.copy(cwd=worktree, sid="s-tree")), seconds=2)
    assert home.read(home.copy(cwd=worktree, sid="s-tree")) == ["in the worktree"]
    assert home.read(home.copy(sid="s-idle")) == ["in the project"]
    assert home.read(home.copy(sid="s-busy")) == ["at work"]
    assert not os.path.exists(home.copy(sid="s-ended"))


@pytest.mark.anyio
async def test_a_session_that_cannot_be_copied_does_not_stop_the_others(db_session, home, backups):
    _agent(db_session, "bad000000000", "s-bad")
    _agent(db_session, "good00000000", "s-good")
    os.makedirs(home.copy(sid="s-bad"))  # a folder is in the way
    home.write("lost", sid="s-bad")
    home.write("kept", sid="s-good")
    await until(lambda: os.path.exists(home.copy(sid="s-good")))
    home.write("and more", sid="s-good")
    await until(lambda: home.read(home.copy(sid="s-good")) == ["kept", "and more"])
    assert not backups.done()


@pytest.mark.parametrize("worktree", [None, "fix"])
def test_deleting_a_session_removes_transcript_and_copy(home, worktree):
    cwd = os.path.join(home.project, ".claude", "worktrees", worktree) if worktree else home.project
    os.makedirs(cwd, exist_ok=True)
    for sid in (SID, "other"):
        home.write("text", cwd=cwd, sid=sid)
        folder = os.path.join(os.path.dirname(home.transcript(cwd=cwd)), sid, "subagents")
        os.makedirs(folder)
        with open(os.path.join(folder, "agent-1.jsonl"), "w") as f:
            f.write("{}")
        session_cache.cache_session(sid, cwd)
    places = [os.path.dirname(home.transcript(cwd=cwd)), os.path.dirname(home.copy(cwd=cwd))]
    assert [sorted(os.listdir(p)) for p in places] == [sorted([SID, f"{SID}.jsonl", "other", "other.jsonl"])] * 2

    assert session_cache.cleanup_source_session(SID, home.project, worktree) is True
    session_cache.evict_session(SID, home.project, worktree)
    assert [sorted(os.listdir(p)) for p in places] == [["other", "other.jsonl"]] * 2
    assert session_cache.cleanup_source_session(SID, home.project, worktree) is False
