"""init_db(): the message migrations of an old database, and cheap restarts."""

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

import database
from models import Project, Task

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
