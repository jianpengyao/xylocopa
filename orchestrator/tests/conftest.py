"""Shared pytest fixtures for Tidier backend tests."""

import os
import shutil
import subprocess
import sys
import tempfile

# Ensure orchestrator package is importable
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

# Disable auth for all tests
os.environ["DISABLE_AUTH"] = "1"
# Everything the server writes goes to a folder of this run, never to the data of
# the running server or the user's ~/.claude. config.py reads these before .env.
RUN_DIR = tempfile.mkdtemp(prefix="tidier-test-")
os.environ["DB_PATH"] = os.path.join(RUN_DIR, "server.db")
os.environ.setdefault("GIT_CONFIG_GLOBAL", os.path.expanduser("~/.gitconfig"))
for _name in ("HOME", "PROJECTS_DIR", "HOST_PROJECTS_DIR", "PROJECT_CONFIGS_PATH", "UPLOADS_DIR",
              "DISPLAY_DIR", "BACKUP_DIR", "LOG_DIR", "DROPBOX_SYNC_DIR"):
    os.environ[_name] = os.path.join(RUN_DIR, _name.lower())
    os.makedirs(os.environ[_name])
os.environ["CLAUDE_HOME"] = os.path.join(os.environ["HOME"], ".claude")
os.makedirs(os.environ["CLAUDE_HOME"])
# Tests start real tmux sessions, but no real Claude Code, and ask nothing of OpenAI.
os.environ["CLAUDE_BIN"] = "true"
os.environ["OPENAI_API_KEY"] = ""
# A tmux server of their own: tests start real sessions, and the user's agents
# run on the normal server. Short, because a socket path has at most 107 characters.
TMUX_DIR = tempfile.mkdtemp(prefix="td-tmux-", dir="/tmp")
os.environ["TMUX_TMPDIR"] = TMUX_DIR
os.environ.pop("TMUX", None)

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.pool import NullPool
from sqlalchemy.orm import sessionmaker

# These keep the SessionLocal of their first import. If that happened in a test that
# replaces it, all later tests of the run would get the database of that test.
import cc_session_reconcile, cc_session_writer, display_writer, main, sync_engine, view_tracking  # noqa: E401, F401
from models import Agent, AgentMode, AgentStatus, Base, Message, MessageRole, MessageStatus, Project, Task, TaskStatus


@pytest.fixture(scope="session", autouse=True)
def _stop_test_tmux_server():
    """End the tmux server of this pytest run, with the sessions in it.

    Tests hit ``/api/v2/tasks/{id}/dispatch`` through the ASGI client, which
    runs production code that calls real ``tmux new-session``. Claude itself
    fails fast on ``/tmp/`` fixture dirs (not a git repo), but the wrapping
    bash shell + tmux session linger forever.
    """
    # Without a session a tmux server ends, and one that is just ending refuses the
    # session of the next test.
    subprocess.run(["tmux", "start-server", ";", "set-option", "-g", "exit-empty", "off"],
                   capture_output=True, timeout=30)
    yield
    # By its socket: a bare `kill-server` could reach the user's agents.
    socket = os.path.join(TMUX_DIR, f"tmux-{os.getuid()}", "default")
    subprocess.run(["tmux", "-S", socket, "kill-server"], capture_output=True, timeout=5)
    for folder in (TMUX_DIR, RUN_DIR):
        shutil.rmtree(folder, ignore_errors=True)


def _open_database(path):
    """Like the engine in database.py: a file, and a connection of its own for
    every session. One shared connection would mix the transactions of threads."""
    engine = create_engine(
        f"sqlite:///{path}", connect_args={"check_same_thread": False}, poolclass=NullPool,
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_conn, connection_record):
        for pragma in ("foreign_keys=ON", "busy_timeout=5000", "synchronous=OFF"):
            dbapi_conn.execute(f"PRAGMA {pragma}")

    return engine


@pytest.fixture(scope="session")
def _empty_database(tmp_path_factory):
    """A database file with all tables, to copy for each test."""
    path = tmp_path_factory.mktemp("database") / "empty.db"
    engine = _open_database(path)
    with engine.connect() as conn:
        conn.exec_driver_sql("PRAGMA journal_mode=WAL")  # the file keeps this mode
    Base.metadata.create_all(bind=engine)
    engine.dispose()
    return path


@pytest.fixture()
def db_engine(_empty_database, tmp_path_factory):
    """A new database with all tables, and no chat files: tests use the same agent ids."""
    shutil.rmtree(os.environ["DISPLAY_DIR"])
    os.mkdir(os.environ["DISPLAY_DIR"])
    import display_writer  # it remembers the messages that wait
    display_writer._pre_sent_index.clear()
    display_writer._pre_sent_index_ready.clear()
    path = tmp_path_factory.mktemp("db") / "test.db"
    shutil.copy(_empty_database, path)
    engine = _open_database(path)
    # Background work opens its sessions with the SessionLocal of database.py.
    import database
    session_local = database.SessionLocal  # a test may put another one there, which is still in place below
    session_local.configure(bind=engine)
    yield engine
    session_local.configure(bind=database.engine)
    engine.dispose()


@pytest.fixture()
def db_session(db_engine):
    """Provide a transactional DB session scoped to each test."""
    Session = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)
    session = Session()
    yield session
    session.close()


@pytest.fixture()
async def client(db_engine):
    """Create a test HTTP client with the DB dependency overridden.

    Async fixture because the AsyncClient must be closed under the same
    event loop that ran the test.  Without ``await c.aclose()``, the
    client is finalized by the GC later — under a closed event loop —
    which raises RuntimeError on connection cleanup and surfaces as
    spurious failures in tests that run after the affected one
    (observed: ``test_pre_sent_reader::test_pre_sent_endpoint_returns_
    index_snapshot`` in the full-suite run only).
    """
    from httpx import ASGITransport, AsyncClient
    from database import get_db
    from main import app

    Session = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)

    def _override_get_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db

    transport = ASGITransport(app=app)
    # Host must pass request_guard's allowlist ("test" is not a local name).
    c = AsyncClient(transport=transport, base_url="http://localhost")
    try:
        yield c
    finally:
        await c.aclose()
        app.dependency_overrides.clear()


@pytest.fixture()
def sample_project(db_session):
    """Insert and return a sample project row."""
    proj = Project(
        name="test-project",
        display_name="Test Project",
        path="/tmp/test-project",
        max_concurrent=2,
        default_model="claude-opus-4-7",
    )
    db_session.add(proj)
    db_session.commit()
    db_session.refresh(proj)
    return proj


@pytest.fixture()
def sample_agent(db_session, sample_project):
    """Insert and return a sample agent row."""
    agent = Agent(
        id="aaaa11112222",
        project=sample_project.name,
        name="Test agent prompt...",
        mode=AgentMode.AUTO,
        status=AgentStatus.IDLE,
        model="claude-opus-4-7",
    )
    db_session.add(agent)
    db_session.commit()
    db_session.refresh(agent)
    return agent


@pytest.fixture()
def sample_task(db_session, sample_project):
    """Insert and return a sample v2 task in INBOX status."""
    task = Task(
        title="Fix the login page",
        description="The login page has a CSS bug",
        project_name=sample_project.name,
        status=TaskStatus.INBOX,
    )
    db_session.add(task)
    db_session.commit()
    db_session.refresh(task)
    return task


@pytest.fixture()
def sample_message(db_session, sample_agent):
    """Insert and return a sample message."""
    msg = Message(
        agent_id=sample_agent.id,
        role=MessageRole.USER,
        content="Hello, agent!",
        status=MessageStatus.COMPLETED,
        source="web",
    )
    db_session.add(msg)
    db_session.commit()
    db_session.refresh(msg)
    return msg


class Launches:
    """What was started instead of Claude: tmux sessions with a `sleep` in them."""

    def __init__(self):
        self.commands = []            # the claude command of each launch
        self.prompts = []             # the prompts that Claude would have got
        self.before = lambda: None    # called in the launching thread before tmux starts

    def _create(self, session_name, project_path, claude_cmd, agent_id=None):
        self.commands.append(claude_cmd)
        self.before()
        made = subprocess.run(
            ["tmux", "new-session", "-d", "-P", "-F", "#{pane_id}", "-s", session_name, "sleep 100"],
            check=True, capture_output=True, text=True)
        return made.stdout.strip()

    async def _background(self, ad, agent_id, pane_id, prompt, project_path, pre_session_id=None):
        self.prompts.append(await prompt)

    def sessions(self):
        """The names of the tmux sessions that run."""
        listed = subprocess.run(["tmux", "list-sessions", "-F", "#{session_name}"], capture_output=True, text=True)
        return listed.stdout.split()


@pytest.fixture()
def launches(monkeypatch, tmp_path):
    """Launch agents without Claude, and without a trace in the user's ~/.claude."""
    made = Launches()
    monkeypatch.setattr("session_cache.CLAUDE_HOME", str(tmp_path / "claude"))
    monkeypatch.setattr("routers.agents._preflight_claude_project", lambda path: None)
    monkeypatch.setattr("routers.agents._launch_tmux_background", made._background)
    monkeypatch.setattr("routers.agents._create_tmux_claude_session", made._create)
    monkeypatch.setattr("routers.agents.create_tmux_claude_session", made._create)
    monkeypatch.setattr("routers.tasks.create_tmux_claude_session", made._create)
    monkeypatch.setattr("route_helpers.create_tmux_claude_session", made._create)
    yield made
    for session in made.sessions():
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)
