"""init_db(): the message migrations of an old database, and cheap restarts."""

from datetime import datetime

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

import database
from config import CC_MODEL
from models import Agent, AgentMode, AgentStatus, Base, Message, MessageStatus, Project, Task, TaskStatus

OLD_INDEX = ("CREATE UNIQUE INDEX uq_messages_agent_jsonl_uuid ON messages(agent_id, jsonl_uuid) "
             "WHERE jsonl_uuid IS NOT NULL AND jsonl_uuid NOT LIKE 'hook-%'")


@pytest.fixture
def db(tmp_path, monkeypatch):
    """An empty database file; yields (engine, statements that were run)."""
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=engine))
    ran = []
    event.listen(engine, "before_cursor_execute",
                 lambda conn, cur, statement, *_: ran.append(" ".join(statement.split())))
    yield engine, ran
    engine.dispose()


def _add(conn, mid, agent, uuid=None, minute=0, seq=None, content="x", metadata=None):
    columns = "id, agent_id, role, content, status, created_at, jsonl_uuid, metadata"
    values = ":id, :agent, 'AGENT', :content, 'COMPLETED', :at, :uuid, :metadata"
    if seq is not None:
        columns, values = columns + ", session_seq", values + ", :seq"
    conn.execute(text(f"INSERT INTO messages ({columns}) VALUES ({values})"), {
        "id": mid, "agent": agent, "content": content, "at": f"2026-01-01 00:{minute:02d}:00",
        "uuid": uuid, "metadata": metadata, "seq": seq})


def _seqs(engine):
    with engine.connect() as conn:
        return dict(conn.execute(text("SELECT id, session_seq FROM messages")).fetchall())


def _index(engine):
    with engine.connect() as conn:
        return conn.execute(text(
            "SELECT sql FROM sqlite_master WHERE name = 'uq_messages_agent_jsonl_uuid'")).scalar()


def _heavy(ran):
    return [s for s in ran if "uq_messages_agent_jsonl_uuid ON" in s
            or s.startswith(("DROP INDEX", "DELETE FROM messages WHERE id IN", "UPDATE messages SET session_seq"))]


@pytest.mark.parametrize("index", [None, OLD_INDEX])
def test_old_database_is_migrated(db, index):
    engine, ran = db
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE messages (id VARCHAR(12) PRIMARY KEY, agent_id VARCHAR(12), role VARCHAR(6), "
            "content TEXT, status VARCHAR(9), created_at DATETIME, completed_at DATETIME, "
            "delivered_at DATETIME, jsonl_uuid VARCHAR(50), metadata TEXT)"))
        _add(conn, "m2", "a", "u2", 2)
        _add(conn, "m1", "a", "u1", 1)
        _add(conn, "hook", "a", "hook-1", 3)
        _add(conn, "other", "b", "u1", 1)
        if index:
            conn.execute(text(index))
        else:  # without the index there can be duplicates: the one with metadata stays
            _add(conn, "twice", "a", "u1", 1, content="longer", metadata="{}")
    database.init_db()
    first = "m1" if index else "twice"
    assert _seqs(engine) == {first: 0, "m2": 1, "other": 0}
    assert "hook-" not in _index(engine)
    with engine.begin() as conn, pytest.raises(Exception, match="UNIQUE"):
        _add(conn, "again", "a", "u2")

    ran.clear()
    database.init_db()
    assert _heavy(ran) == []
    assert _seqs(engine) == {first: 0, "m2": 1, "other": 0}


def test_index_as_older_versions_wrote_it_is_kept(db):
    engine, ran = db
    database.init_db()
    with engine.begin() as conn:
        conn.execute(text("DROP INDEX uq_messages_agent_jsonl_uuid"))
        conn.execute(text("""
            CREATE UNIQUE INDEX IF NOT EXISTS uq_messages_agent_jsonl_uuid
            ON messages(agent_id, jsonl_uuid)
            WHERE jsonl_uuid IS NOT NULL
        """))
    ran.clear()
    database.init_db()
    assert _heavy(ran) == []


def test_only_agents_with_new_messages_are_numbered(db):
    engine, _ = db
    database.init_db()
    with engine.begin() as conn:
        for agent in "ab":
            for i in range(3):
                _add(conn, f"{agent}{i}", agent, minute=i, seq=i * 10)
        _add(conn, "new", "a", minute=1)
    database.init_db()
    assert _seqs(engine) == {"a0": 0, "a1": 1, "new": 2, "a2": 3, "b0": 0, "b1": 10, "b2": 20}


def test_starts_with_a_task_that_has_no_project(db):
    """An idea in the inbox, or a task whose project was archived."""
    engine, _ = db
    event.listen(engine, "connect", lambda conn, _: conn.execute("PRAGMA foreign_keys=ON"))
    engine.dispose()
    database.init_db()
    with database.SessionLocal() as session:
        session.add(Project(name="garden", display_name="Garden", path="/srv/garden"))
        session.flush()
        session.add_all([Task(id="idea", title="Later"), Task(id="old", title="Before", project="garden"),
                         Task(id="gone", title="Archived", project="cellar")])
        session.commit()
    database.init_db()
    with engine.connect() as conn:
        assert dict(conn.execute(text("SELECT id, project_name FROM tasks")).fetchall()) == {
            "idea": None, "old": "garden", "gone": None}


def test_a_restart_changes_nothing(db):
    """What the user set stays, and no table is changed."""
    engine, ran = db
    database.init_db()
    with database.SessionLocal() as session:
        session.add_all([Task(id="high", title="Fix the login", priority=1),
                         Task(id="later", title="Water the plants", notify_at=datetime(2026, 5, 1, 8))])
        session.commit()
    ran.clear()
    database.init_db()
    with database.SessionLocal() as session:
        assert session.get(Task, "high").priority == 1
        assert session.get(Task, "later").notify_at == datetime(2026, 5, 1, 8)
    assert [s for s in ran if s.startswith("ALTER TABLE")] == []


def test_first_task_table_is_migrated(db):
    """P0/P1/P2 in the column that is now a number, and one time for two purposes."""
    engine, _ = db
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE tasks (id VARCHAR(12) PRIMARY KEY, project VARCHAR(100) NOT NULL, "
            "prompt TEXT NOT NULL, priority VARCHAR(2) NOT NULL, status VARCHAR(11) NOT NULL, "
            "scheduled_at DATETIME)"))
        conn.execute(text(
            "INSERT INTO tasks VALUES ('t1', 'garden', 'Dig', 'P1', 'INBOX', '2026-05-01 08:00:00'), "
            "('t2', 'garden', 'Sow', 'P2', 'COMPLETED', NULL)"))
    for _ in range(2):
        database.init_db()
        with engine.connect() as conn:
            assert conn.execute(text(
                "SELECT id, mode, priority, title, status, notify_at FROM tasks ORDER BY id")).fetchall() == [
                    ("t1", "AUTO", 0, "Dig", "INBOX", "2026-05-01 08:00:00"),
                    ("t2", "AUTO", 0, "Sow", "COMPLETE", None)]
            columns = {row[1]: row[2] for row in conn.execute(text("PRAGMA table_info(tasks)"))}
        assert columns["priority"] == "INTEGER" and "scheduled_at" not in columns


# The tables of February 2026, with the first priority column of agents and tasks
FIRST_SCHEMA = """
CREATE TABLE projects (name VARCHAR(100) NOT NULL PRIMARY KEY, display_name VARCHAR(200) NOT NULL,
    path VARCHAR(500) NOT NULL, git_remote VARCHAR(500), max_concurrent INTEGER NOT NULL, default_model VARCHAR(100) NOT NULL);
CREATE TABLE tasks (id VARCHAR(12) NOT NULL PRIMARY KEY, project VARCHAR(100) NOT NULL, prompt TEXT NOT NULL,
    priority VARCHAR(2) NOT NULL, status VARCHAR(11) NOT NULL, "plan" TEXT, plan_approved BOOLEAN NOT NULL,
    container_id VARCHAR(80), branch VARCHAR(200), retries INTEGER NOT NULL, result_summary TEXT, stream_log TEXT,
    error_message TEXT, created_at DATETIME NOT NULL, started_at DATETIME, completed_at DATETIME, timeout_seconds INTEGER NOT NULL);
CREATE TABLE agents (id VARCHAR(12) NOT NULL PRIMARY KEY, project VARCHAR(100) NOT NULL, name VARCHAR(200) NOT NULL,
    priority VARCHAR(2) NOT NULL, status VARCHAR(11) NOT NULL, container_id VARCHAR(80), branch VARCHAR(200), "plan" TEXT,
    plan_approved BOOLEAN NOT NULL, last_message_preview VARCHAR(200), last_message_at DATETIME, unread_count INTEGER NOT NULL,
    created_at DATETIME NOT NULL, timeout_seconds INTEGER NOT NULL);
CREATE TABLE messages (id VARCHAR(12) NOT NULL PRIMARY KEY, agent_id VARCHAR(12) NOT NULL REFERENCES agents (id),
    role VARCHAR(6) NOT NULL, content TEXT NOT NULL, status VARCHAR(9) NOT NULL, stream_log TEXT, error_message TEXT,
    created_at DATETIME NOT NULL, completed_at DATETIME);
INSERT INTO projects VALUES ('garden', 'Garden', '/srv/garden', NULL, 2, 'a-model-that-is-gone');
INSERT INTO tasks VALUES ('t1', 'garden', 'Dig', 'P0', 'COMPLETED', NULL, 0, NULL, NULL, 0, NULL, NULL, NULL, '2026-02-23', NULL, NULL, 600);
INSERT INTO agents VALUES ('a1', 'garden', 'Digger', 'P2', 'SYNCING', NULL, NULL, NULL, 0, 'Done', NULL, 1, '2026-02-23', 600);
INSERT INTO messages VALUES ('m1', 'a1', 'USER', 'Dig', 'COMPLETED', NULL, NULL, '2026-02-23 10:00:00', NULL),
    ('m2', 'a1', 'AGENT', 'Done', 'TIMEOUT', NULL, NULL, '2026-02-23 10:01:00', NULL),
    ('m3', 'a1', 'USER', 'Never sent', 'PENDING', NULL, NULL, '2026-02-23 10:02:00', NULL)
"""


def test_first_schema_is_migrated(db):
    engine, ran = db
    with engine.begin() as conn:
        for statement in FIRST_SCHEMA.split(";\n"):
            conn.execute(text(statement))
    database.init_db()

    with engine.connect() as conn:
        for table in Base.metadata.tables.values():
            existing = {row[1] for row in conn.execute(text(f"PRAGMA table_info({table.name})"))}
            assert existing >= set(table.columns.keys()), table.name
    with database.SessionLocal() as session:
        project, task, agent = session.query(Project).one(), session.query(Task).one(), session.query(Agent).one()
        assert (project.default_model, project.allowed_programs) == (CC_MODEL, None)
        assert (task.title, task.mode, task.status, task.priority) == ("Dig", AgentMode.AUTO, TaskStatus.COMPLETE, 0)
        assert (agent.name, agent.mode, agent.status) == ("Digger", AgentMode.AUTO, AgentStatus.IDLE)
        assert [(m.id, m.status, m.display_seq) for m in session.query(Message).order_by(Message.id)] == [
            ("m1", MessageStatus.COMPLETED, 1), ("m2", MessageStatus.FAILED, 2)]

    ran.clear()
    database.init_db()
    assert [s for s in ran if s.startswith("ALTER TABLE")] == []
