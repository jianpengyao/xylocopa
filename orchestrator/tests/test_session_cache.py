"""The backup copies of the transcripts of running agents. After a deleted or
damaged ~/.claude they are what is left of a conversation."""

import asyncio
import errno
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


def _no_links(src, dst):
    raise OSError(errno.EXDEV, "Invalid cross-device link")


@pytest.mark.parametrize("links", [True, False])
def test_subagents_are_in_the_copy(home, monkeypatch, links):
    """Only what they had said in the first seconds of the first one was."""
    if not links:
        monkeypatch.setattr(os, "link", _no_links)
    home.write("one")
    folder = os.path.join(os.path.dirname(home.transcript()), SID, "subagents")
    copy = os.path.join(os.path.dirname(home.copy()), SID, "subagents")
    os.makedirs(folder)
    for name in ("agent-1.jsonl", "agent-2.jsonl"):
        for text in ("started", "\nfinished"):
            with open(os.path.join(folder, name), "a") as f:
                f.write(text)
            grew_by_itself = links and text != "started"
            assert session_cache.cache_session(SID, home.project) is not grew_by_itself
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


# ---- Subagents: a second name for the file instead of a copy ----

@pytest.fixture()
def subagent(home):
    """The transcript of a subagent, and where its backup is."""
    home.write("main chat")

    class Subagent:
        original = os.path.join(os.path.dirname(home.transcript()), SID, "subagents", "agent-1.jsonl")
        backup = os.path.join(os.path.dirname(home.copy()), SID, "subagents", "agent-1.jsonl")

        def write(self, path, text):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write(text)

        def saved(self):
            with open(self.backup) as f:
                return f.read()

    return Subagent()


def test_the_backup_of_a_subagent_takes_no_room(home, subagent):
    subagent.write(subagent.original, "started")
    session_cache.cache_session(SID, home.project)
    assert os.path.samefile(subagent.original, subagent.backup)
    with open(subagent.original, "a") as f:
        f.write(" and finished")
    assert session_cache.cache_session(SID, home.project) is False  # it grew by itself
    os.unlink(subagent.original)
    assert subagent.saved() == "started and finished"


def test_the_main_chat_and_the_results_of_tools_are_real_copies(home):
    home.write("one")
    result = os.path.join(os.path.dirname(home.transcript()), SID, "tool-results", "1.txt")
    os.makedirs(os.path.dirname(result))
    with open(result, "w") as f:
        f.write("output")
    session_cache.cache_session(SID, home.project)
    for original, backup in ((home.transcript(), home.copy()),
                             (result, os.path.join(os.path.dirname(home.copy()), SID, "tool-results", "1.txt"))):
        assert os.path.exists(backup) and not os.path.samefile(original, backup)


def test_a_disk_without_links_gets_copies(home, subagent, monkeypatch):
    monkeypatch.setattr(os, "link", _no_links)
    for text in ("started", "started and finished"):
        subagent.write(subagent.original, text)
        assert session_cache.cache_session(SID, home.project) is True
        assert subagent.saved() == text
    assert not os.path.samefile(subagent.original, subagent.backup)
    assert session_cache._link_old_copies([subagent.backup]) == 0
    assert subagent.saved() == "started and finished"


def test_a_file_that_lost_its_end_does_not_shorten_the_backup(home, subagent):
    subagent.write(subagent.backup, "started and finished")
    subagent.write(subagent.original, "started")
    assert session_cache.cache_session(SID, home.project) is True  # the main chat
    assert subagent.saved() == "started and finished"
    subagent.write(subagent.original, "a new and much longer version")
    assert session_cache.cache_session(SID, home.project) is True
    assert os.path.samefile(subagent.original, subagent.backup)


@pytest.mark.parametrize("original, kept, linked", [
    ("started and finished", "started and finished", True),
    ("started and finished, later", "started and finished, later", True),  # ended after the last backup
    ("a new and much longer version", "a new and much longer version", True),  # Claude Code wrote it anew
    ("started\0\0\0\0\0\0\0\0\0\0\0\0\0", "started and finished", False),  # damaged, as after a power cut
    ("started", "started and finished", False),
    (None, "started and finished", False),
])
def test_old_copies_become_links_unless_they_have_more(home, subagent, original, kept, linked):
    subagent.write(subagent.backup, "started and finished")
    if original:
        subagent.write(subagent.original, original)
    old = session_cache._old_subagent_copies()
    assert old == [subagent.backup]
    assert session_cache._link_old_copies(old) == (len("started and finished") if linked else 0)
    assert old == [] and subagent.saved() == kept
    assert os.listdir(os.path.dirname(subagent.backup)) == ["agent-1.jsonl"]
    if original:
        assert os.path.samefile(subagent.original, subagent.backup) is linked
    assert session_cache._old_subagent_copies() == ([] if linked else [subagent.backup])


def test_a_backup_that_was_interrupted_does_not_stop_the_next(home, subagent):
    subagent.write(subagent.original, "started")
    subagent.write(subagent.backup + ".tmp", "sta")
    session_cache.cache_session(SID, home.project)
    assert os.path.samefile(subagent.original, subagent.backup)
    assert os.listdir(os.path.dirname(subagent.backup)) == ["agent-1.jsonl"]


def test_a_restored_session_does_not_share_its_files_with_the_backup(home, subagent):
    subagent.write(subagent.original, "started")
    session_cache.cache_session(SID, home.project)
    session_cache.cleanup_source_session(SID, home.project)
    assert session_cache.restore_session(SID, home.project) is True
    subagent.write(subagent.original, "x")
    assert subagent.saved() == "started"


@pytest.fixture()
def old_copy(subagent):
    """As older versions left it. The loop looks for these only when it starts."""
    for path in (subagent.original, subagent.backup):
        subagent.write(path, "started and finished")


@pytest.mark.anyio
async def test_old_copies_are_linked_while_no_agent_runs(home, subagent, old_copy, backups):
    await until(lambda: os.path.samefile(subagent.original, subagent.backup), seconds=2)
    assert not backups.done()


@pytest.mark.anyio
async def test_the_storage_numbers_count_a_linked_backup_once(client, home, subagent, tmp_path, monkeypatch):
    from routers import system

    monkeypatch.setattr(system, "CLAUDE_HOME", session_cache.CLAUDE_HOME)
    monkeypatch.setattr(system, "BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.setattr(session_cache, "CACHE_DIR", str(tmp_path / "backups" / "session-cache"))
    subagent.write(subagent.original, "s" * 100_000)
    session_cache.cache_session(SID, home.project)
    with open(tmp_path / "backups" / "app.db", "w") as f:
        f.write("d" * 5000)

    sizes = {c["name"]: (c["size_bytes"], c["file_count"])
             for c in (await client.get("/api/system/storage")).json()["categories"]}
    chat = os.path.getsize(home.transcript())
    assert sizes["Session files"] == (chat + 100_000, 2)
    assert sizes["Session cache"] == (chat, 2)
    assert sizes["Database backups"] == (5000, 1)
