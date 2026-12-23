"""The clean-up requests of the Monitor page: what they delete, and what they must leave.

Real rows, transcripts and tmux sessions; the numbers in the answers are what the page shows.
"""

import os
import subprocess
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

import display_writer
import orphan_cleanup
import session_cache
import session_history
from models import (
    Agent, AgentMode, AgentStatus, Message, MessageRole, ProgressInsight, Project, StarredSession, Task, TaskStatus,
)

LONG_AGO = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=45)


@pytest.fixture()
def disk(tmp_path, db_engine, db_session, monkeypatch):
    """The project "app" with its folder, in a home of its own."""
    for module in (orphan_cleanup, session_cache):
        monkeypatch.setattr(module, "CLAUDE_HOME", str(tmp_path / "claude"))
        monkeypatch.setattr(module, "CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(session_cache, "_encoded_name_cache", {})
    monkeypatch.setattr(orphan_cleanup, "engine", db_engine)
    monkeypatch.setattr(orphan_cleanup.tempfile, "gettempdir", lambda: str(tmp_path / "logs"))
    monkeypatch.setattr(session_history, "HISTORY_DIR", str(tmp_path / "history"))
    for folder in ("app", "logs", "history"):
        (tmp_path / folder).mkdir()
    db_session.add(Project(name="app", display_name="App", path=str(tmp_path / "app")))
    db_session.commit()
    return tmp_path


@pytest.fixture()
def add(disk, db_session):
    def add(agent_id, status=AgentStatus.STOPPED, since=LONG_AGO, project="app", **fields):
        """An agent with a message and all of its files, which are returned."""
        session = f"session-{agent_id}"
        db_session.add(Agent(id=agent_id, project=project, name=agent_id, mode=AgentMode.AUTO, status=status,
                             session_id=session, created_at=since, last_message_at=since, **fields))
        db_session.flush()
        db_session.add(Message(agent_id=agent_id, role=MessageRole.USER, content="hi"))
        db_session.commit()
        folder = str(disk / project)
        files = [
            os.path.join(session_cache.session_source_dir(folder), f"{session}.jsonl"),
            os.path.join(session_cache.session_source_dir(folder), session, "subagents", "agent-1.jsonl"),
            os.path.join(session_cache.session_cache_dir(folder), f"{session}.jsonl"),
            display_writer._display_path(agent_id),
            session_history._history_file(agent_id),
        ]
        for path in files:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write("{}\n")
        return files
    return add


def left(files):
    return [path for path in files if os.path.exists(path)]


def ids(db, column=Agent.id):
    db.expire_all()
    return sorted(value for value, in db.query(column))


# ---- Agents that ended long ago ----

@pytest.mark.anyio
async def test_an_old_agent_goes_with_everything_of_its_own(client, db_session, add):
    old = add("aaaa00000001") + add("aaaa00000002", parent_id="aaaa00000001", is_subagent=True)
    kept = add("bbbb00000001")
    db_session.add(StarredSession(session_id="session-bbbb00000001", project="app"))
    db_session.add(Task(id="t1", title="Tables", project_name="app", status=TaskStatus.COMPLETE, agent_id="aaaa00000001"))
    db_session.commit()

    found = (await client.get("/api/system/stale-agents/scan")).json()
    assert found == {"eligible_count": 1, "total_subagents": 1, "orphan_subagent_count": 0,
                     "skipped_starred": 1, "skipped_tmux": 0}
    assert len(ids(db_session)) == 3 and len(left(old)) == len(old)

    done = (await client.post("/api/system/stale-agents/clean")).json()
    assert done == {"deleted_agents": 1, "deleted_subagents": 1, "deleted_messages": 2, "cleaned_files": 2}
    assert ids(db_session) == ids(db_session, Message.agent_id) == ["bbbb00000001"]
    assert left(old) == [] and left(kept) == kept
    task = db_session.get(Task, "t1")  # the user's task stays
    assert (task.status, task.agent_id) == (TaskStatus.COMPLETE, None)


@pytest.mark.anyio
@pytest.mark.parametrize("fields", [
    {"status": AgentStatus.IDLE},
    {"status": AgentStatus.EXECUTING},
    {"status": AgentStatus.STARTING},
    {"since": datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=29)},
], ids=["idle", "at work", "starting", "ended lately"])
async def test_an_agent_in_use_stays(client, db_session, add, fields):
    files = add("aaaa00000001", **fields)
    done = (await client.post("/api/system/stale-agents/clean")).json()
    assert done["deleted_agents"] == done["deleted_messages"] == 0
    assert ids(db_session) == ["aaaa00000001"] and left(files) == files


@pytest.mark.anyio
async def test_an_agent_of_last_month_that_was_used_today_stays(client, db_session, add):
    files = add("aaaa00000001")
    db_session.get(Agent, "aaaa00000001").last_message_at = datetime.now(timezone.utc)
    db_session.commit()
    assert (await client.get("/api/system/stale-agents/scan")).json()["eligible_count"] == 0
    await client.post("/api/system/stale-agents/clean")
    assert ids(db_session) == ["aaaa00000001"] and left(files) == files


@pytest.mark.anyio
@pytest.mark.parametrize("prefix", ["xy", "ah"])
async def test_an_agent_whose_tmux_session_runs_stays(client, db_session, add, launches, disk, prefix):
    """Its sync broke, so it counts as failed, but Claude goes on."""
    files = add("aaaa00000001", status=AgentStatus.ERROR)
    launches._create(f"{prefix}-aaaa0000", str(disk), "claude")
    assert (await client.get("/api/system/stale-agents/scan")).json()["skipped_tmux"] == 1
    await client.post("/api/system/stale-agents/clean")
    assert ids(db_session) == ["aaaa00000001"] and left(files) == files


@pytest.mark.anyio
async def test_nothing_goes_while_tmux_does_not_answer(client, db_session, add, monkeypatch):
    """Nobody knows then which agents still run."""
    files = add("aaaa00000001", status=AgentStatus.ERROR)

    def hang(args, **kw):
        raise subprocess.TimeoutExpired(args, 5)

    monkeypatch.setattr(subprocess, "run", hang)
    await client.post("/api/system/stale-agents/clean")
    assert ids(db_session) == ["aaaa00000001"] and left(files) == files


@pytest.mark.anyio
async def test_subagents_without_their_agent_go(client, db_session, add):
    add("aaaa00000001", since=datetime.now(timezone.utc))
    add("aaaa00000002", since=datetime.now(timezone.utc), is_subagent=True, parent_id="aaaa00000001")
    alone = add("cccc00000001", is_subagent=True)
    db_session.add(Task(id="t1", title="Tables", project_name="app", agent_id="cccc00000001"))
    db_session.commit()
    done = (await client.post("/api/system/stale-agents/clean")).json()
    assert (done["deleted_agents"], done["deleted_subagents"], done["deleted_messages"]) == (0, 1, 1)
    assert ids(db_session) == ["aaaa00000001", "aaaa00000002"]
    assert ids(db_session, Task.id) == ["t1"]
    assert left(alone) == []


@pytest.mark.anyio
async def test_no_file_goes_if_the_database_says_no(client, db_session, add, monkeypatch):
    files = add("aaaa00000001")

    def fail(self):
        raise OperationalError("COMMIT", {}, Exception("database is locked"))

    with monkeypatch.context() as patch:
        patch.setattr("sqlalchemy.orm.Session.commit", fail)
        assert (await client.post("/api/system/stale-agents/clean")).json() == {"error": "commit failed"}
    assert ids(db_session) == ["aaaa00000001"] and left(files) == files


# ---- Projects whose folder was deleted ----

@pytest.fixture()
def gone(disk, add, db_session):
    """A project without a folder, with something in every table that names it."""
    (disk / "gone").mkdir()
    db_session.add(Project(name="gone", display_name="Gone", path=str(disk / "gone")))
    db_session.commit()
    add("dddd00000001", project="gone")
    db_session.add_all([
        Task(id="t-gone", title="Tables", project_name="gone", project="gone", agent_id="dddd00000001"),
        Task(id="t-moved", title="Moved", project_name="app", project="gone"),
        Task(id="t-loose", title="Taken out", project_name=None, project="gone"),
        StarredSession(session_id="session-dddd00000001", project="gone"),
        ProgressInsight(project="gone", date="2026-01-01", content="A lesson"),
    ])
    db_session.commit()
    (disk / "gone").rmdir()


def _older_database(engine):
    """Its tables have no ON DELETE."""
    with engine.connect() as conn:
        conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
        for table in ("tasks", "messages", "agents", "starred_sessions", "progress_insights"):
            create = conn.exec_driver_sql(f"SELECT sql FROM sqlite_master WHERE name = '{table}'").scalar()
            rows = conn.exec_driver_sql(f"SELECT * FROM {table}").fetchall()
            conn.exec_driver_sql(f"DROP TABLE {table}")
            conn.exec_driver_sql(create.replace(" ON DELETE SET NULL", "").replace(" ON DELETE CASCADE", ""))
            for row in rows:
                conn.exec_driver_sql(f"INSERT INTO {table} VALUES ({', '.join('?' * len(row))})", tuple(row))
        conn.commit()


@pytest.mark.anyio
@pytest.mark.parametrize("older", [False, True])
async def test_a_project_without_its_folder_goes_whole(client, db_session, db_engine, add, gone, older):
    add("aaaa00000001")
    if older:
        _older_database(db_engine)
    assert (await client.get("/api/system/orphans/scan")).json()["orphan_project_count"] == 1
    assert (await client.post("/api/system/orphans/clean")).json()["deleted_projects"] == 1
    assert ids(db_session, Project.name) == ["app"]
    assert ids(db_session) == ids(db_session, Message.agent_id) == ["aaaa00000001"]
    # Only tasks that are in the project now, not those that were once.
    assert ids(db_session, Task.id) == ["t-loose", "t-moved"]
    assert db_session.query(StarredSession).count() == db_session.query(ProgressInsight).count() == 0
    with db_engine.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []


@pytest.mark.anyio
async def test_a_project_that_can_not_be_deleted_keeps_its_messages(client, db_session, db_engine, gone, disk):
    """All or nothing for each project, and the next one still goes."""
    db_session.add(Project(name="empty", display_name="Empty", path=str(disk / "empty")))
    db_session.commit()
    with db_engine.connect() as conn:
        conn.execute(text("CREATE TRIGGER stop BEFORE DELETE ON projects WHEN old.name = 'gone' "
                          "BEGIN SELECT RAISE(ABORT, 'no'); END"))
        conn.commit()
    assert (await client.post("/api/system/orphans/clean")).json()["deleted_projects"] == 1
    assert ids(db_session, Project.name) == ["app", "gone"]
    assert ids(db_session) == ids(db_session, Message.agent_id) == ["dddd00000001"]
    assert "t-gone" in ids(db_session, Task.id)


# ---- Files ----

@pytest.mark.anyio
async def test_left_over_files(client, db_session, add, disk):
    kept = add("aaaa00000001")
    message, = db_session.query(Message.id).one()
    logs = [disk / "logs" / name for name in (f"claude-output-{message}.log", "claude-output-gone.log", "other.log")]
    for log in logs:
        log.write_text("12345")
    empty = disk / "claude" / "projects" / "-home-me-empty"
    empty.mkdir()

    found = (await client.get("/api/system/orphans/scan")).json()
    assert {name: value for name, value in found.items() if value} == {
        "orphan_log_count": 1, "orphan_log_bytes": 5, "empty_dir_count": 1, "total_files": 1, "total_bytes": 5}
    assert all(log.exists() for log in logs) and empty.exists()

    done = (await client.post("/api/system/orphans/clean")).json()
    assert {name: value for name, value in done.items() if value} == {
        "deleted_logs": 1, "deleted_dirs": 1, "freed_bytes": 5}
    assert [log.exists() for log in logs] == [True, False, True]
    assert not empty.exists() and left(kept) == kept


@pytest.mark.skipif(os.geteuid() == 0, reason="root may delete everything")
def test_what_can_not_be_deleted_is_not_counted(disk):
    logs = disk / "logs"
    (logs / "claude-output-gone.log").write_text("12345")
    (disk / "claude" / "projects" / "x").mkdir(parents=True)
    found = orphan_cleanup.scan_orphans()
    (disk / "claude" / "projects" / "x" / "new.jsonl").write_text("{}")  # a session that starts just now
    logs.chmod(0o500)
    try:
        done = orphan_cleanup.delete_orphans(found)
    finally:
        logs.chmod(0o700)
    assert not any(done.values()), done
    assert (disk / "claude" / "projects" / "x" / "new.jsonl").exists()
