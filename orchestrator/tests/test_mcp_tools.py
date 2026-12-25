"""The MCP tools of the agents, called with arguments as Claude sends them, on a
real database: what they answer, and what is there afterwards."""

import asyncio
import json
import os
import sys
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import MagicMock

import pytest
import yaml
from mcp.server.fastmcp.exceptions import ToolError
from sqlalchemy.orm import sessionmaker

import mcp_server
from agent_dispatcher import AgentDispatcher
from auth import get_jwt_secret
from display_writer import pre_sent_cancel, pre_sent_create, pre_sent_tombstone
from dropbox_sync.state import SyncState
from models import Agent, AgentStatus, Message, Probe, Project, Task, TaskStatus, WebApp
from tests.background import until
from worker_manager import WorkerManager

APP, WEB = "aaaa11112222", "bbbb11112222"  # an agent in the project "app", and one in "web"
PAST = datetime(2026, 1, 1)


def call(tool, **arguments) -> str:
    result = asyncio.run(mcp_server.server.call_tool(tool, arguments))
    blocks = result[0] if isinstance(result, tuple) else result
    return "".join(block.text for block in blocks)


@pytest.fixture()
def world(db_session, db_engine, tmp_path, monkeypatch):
    """The server's folder with the database of this test, and four projects."""
    root = tmp_path / "root"
    (root / "data").mkdir(parents=True)
    (root / "data" / "display").symlink_to(os.environ["DISPLAY_DIR"])
    (root / "project-configs").mkdir()
    monkeypatch.setattr(mcp_server, "TIDIER_ROOT", str(root))
    monkeypatch.setattr(mcp_server, "DB_PATH", db_engine.url.database)
    monkeypatch.setattr(mcp_server, "_WriteSession", None)
    monkeypatch.setattr(mcp_server, "CLAUDE_HOME", str(tmp_path / "claude"))
    # What the process remembers of the waiting messages of other tests with the same ids
    monkeypatch.setattr("display_writer._pre_sent_index", {})
    monkeypatch.setattr("display_writer._pre_sent_index_ready", set())
    monkeypatch.setattr(mcp_server, "BACKEND_PORT", 1)  # nobody listens there
    for name in ("TMUX_PANE", "TIDIER_AGENT_ID", "TIDIER_PUBLIC_URL"):
        monkeypatch.delenv(name, raising=False)
    for name in ("app", "web", "old", ".tidier-internal"):
        (tmp_path / name).mkdir()
        db_session.add(Project(name=name, display_name=name, path=str(tmp_path / name), archived=name == "old"))
    db_session.flush()
    for id, project, status in ((APP, "app", AgentStatus.IDLE), (WEB, "web", AgentStatus.EXECUTING),
                                ("cccc11112222", "web", AgentStatus.STOPPED),
                                ("dddd11112222", ".tidier-internal", AgentStatus.IDLE)):
        db_session.add(Agent(id=id, project=project, name=f"agent {id[:4]}", status=status,
                             session_id=f"sid-{id[:4]}", last_message_preview=f"says {id[:4]}", last_message_at=PAST))
    db_session.commit()
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _task(db, **fields):
    task = Task(**{"title": "Fix it", "project_name": "app", "status": TaskStatus.INBOX, **fields})
    db.add(task)
    db.commit()
    return task


# ---- The server ----

def test_over_stdio(world, tmp_path):
    """Started like the .mcp.json of a project does. No tool can delete or stop anything."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def talk():
        params = StdioServerParameters(command=sys.executable, args=[mcp_server.__file__], cwd=str(tmp_path),
                                       env={**os.environ, "TIDIER_ROOT": str(tmp_path / "none")})
        async with stdio_client(params) as streams, ClientSession(*streams) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            return [t.name for t in tools], (await session.call_tool("system_health", {})).content[0].text

    names, health = asyncio.run(talk())
    allowed = {"list", "get", "read", "tail", "create", "update", "dispatch", "scaffold", "regenerate", "count",
               "counts", "health", "present"}
    assert len(names) > 30 and all(set(name.split("_")) & allowed for name in names)
    assert "db: MISSING" in health


@pytest.mark.parametrize("tool, arguments", [
    ("session_list", {}), ("session_read", {"session_id": "a"}), ("task_list", {}), ("task_get", {"task_id": "a"}),
    ("task_counts", {}), ("project_list", {}), ("project_get", {"name": "app"}), ("project_scaffold", {"name": "app"}),
    ("project_regenerate_claude_md", {"name": "app"}), ("agent_list", {}), ("agent_get", {"agent_id": "a"}),
    ("dropbox_count", {"project": "app"}),
])
def test_without_a_database(world, monkeypatch, tool, arguments):
    monkeypatch.setattr(mcp_server, "DB_PATH", str(world / "none.db"))
    assert call(tool, **arguments).startswith("Tidier database not found")
    assert not (world / "none.db").exists()


@pytest.mark.parametrize("tool, arguments", [
    ("task_create", {}), ("task_update", {"title": "New"}), ("task_dispatch", {}), ("probe_create", {"agent_id": APP}),
    ("task_create", {"title": "A", "priority": "soon"}), ("session_read", {"session_id": "a", "max_turns": "all"}),
])
def test_missing_or_wrong_kind_of_argument(world, db_session, tool, arguments):
    with pytest.raises(ToolError):
        call(tool, **arguments)
    assert db_session.query(Task).count() == db_session.query(Probe).count() == 0


def test_health(world):
    health = call("system_health")
    assert "projects: 3 (active)" in health and "agents: 4 total, 3 active" in health and "registry: MISSING" in health
    registry = world / "root" / "project-configs" / "registry.yaml"
    registry.write_text("projects: [{name: app}]")
    assert "registry: OK (1 entries)" in call("system_health")
    registry.write_text("projects: [")
    assert "registry: PARSE-ERROR" in call("system_health")


# ---- Tasks ----

@pytest.mark.parametrize("cwd, project", [
    ("app", "app"), ("app/.claude/worktrees/one", "app"), ("app/part", "part"), ("link", "linked"),
    ("app-two", None), (".tidier-internal", None), (".", None),
])
def test_task_goes_to_the_project_of_the_agents_folder(world, db_session, monkeypatch, cwd, project):
    for folder in ("app/.claude/worktrees/one", "app/part", "app-two", "real"):
        (world / folder).mkdir(parents=True)
    (world / "link").symlink_to(world / "real")
    db_session.add(Project(name="part", display_name="part", path=str(world / "app" / "part")))
    # Claude runs in the real folder behind the link
    db_session.add(Project(name="linked", display_name="linked", path=str(world / "link")))
    db_session.commit()
    monkeypatch.chdir(world / cwd)

    answer = call("task_create", title="Fix it", description="All of it", model="claude-opus-5-6", effort="low")
    task = db_session.query(Task).one_or_none()
    if project is None:
        assert answer.startswith("Could not infer project") and task is None and ".tidier-internal," not in answer
        return
    assert task.id in answer and f"`{project} (inferred from cwd)`" in answer
    assert (task.project_name, task.title, task.description, task.model, task.effort, task.status) == (
        project, "Fix it", "All of it", "claude-opus-5-6", "low", TaskStatus.INBOX)


WRONG = [({"project": "ap"}, "Project `ap` not found"), ({"model": "opus"}, "Invalid model"),
         ({"effort": "huge"}, "Validation error"), ({"title": "x" * 301}, "Validation error")]


@pytest.mark.parametrize("wrong, says", WRONG)
def test_wrong_values_create_no_task(world, db_session, wrong, says):
    assert says in call("task_create", **{"title": "Fix it", "project": "app", **wrong})
    assert db_session.query(Task).count() == 0


@pytest.mark.parametrize("wrong, says", WRONG)
def test_wrong_values_change_no_task(world, db_session, wrong, says):
    """An effort that Claude doesn't know came to light only when the agent didn't start."""
    task = _task(db_session, model="claude-opus-5", effort="low")
    assert says in call("task_update", task_id=task.id, **{"description": "New", **wrong})
    db_session.refresh(task)
    assert (task.title, task.description, task.project_name, task.model, task.effort) == (
        "Fix it", None, "app", "claude-opus-5", "low")


def test_update_changes_only_what_is_given(world, db_session):
    task = _task(db_session, description="Old", priority=1)
    assert call("task_update", task_id=task.id, project="web", effort="max") == \
        f"Updated task {task.id}: project=web, effort=max."
    db_session.refresh(task)
    assert (task.project_name, task.effort, task.title, task.description, task.priority) == (
        "web", "max", "Fix it", "Old", 1)
    assert "priority=0" in call("update_task", task_id=task.id, priority=0)
    assert "no changes" in call("task_update", task_id=task.id, title="Fix it", project="web")
    assert call("task_update", task_id="none", title="New") == "Task none not found."


@pytest.mark.parametrize("status, after", [
    (TaskStatus.INBOX, TaskStatus.PENDING), (TaskStatus.FAILED, TaskStatus.PENDING),
    (TaskStatus.TIMEOUT, TaskStatus.PENDING), (TaskStatus.PENDING, TaskStatus.PENDING),
    (TaskStatus.EXECUTING, TaskStatus.EXECUTING), (TaskStatus.COMPLETE, TaskStatus.COMPLETE),
    (TaskStatus.CANCELLED, TaskStatus.CANCELLED),
])
def test_dispatch_never_restarts_what_runs_or_is_done(world, db_session, status, after):
    task = _task(db_session, status=status)
    answer = call("task_dispatch", task_id=task.id)
    db_session.refresh(task)
    assert task.status == after
    assert ("waiting to start" in answer) == (status != after)


@pytest.mark.anyio
async def test_a_second_attempt_knows_of_the_first(world, db_session, db_engine, launches, monkeypatch):
    """Like after a click on Redo: this agent got the bare task, as if nobody had tried it."""
    session = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr("agent_dispatcher.SessionLocal", session)
    monkeypatch.setattr("agent_dispatcher._query_insights_threadsafe", lambda *args: [])
    task = _task(db_session, status=TaskStatus.TIMEOUT, agent_summary="The cache was not the reason", completed_at=PAST)
    assert "is waiting to start" in await asyncio.to_thread(call, "task_dispatch", task_id=task.id)
    db_session.refresh(task)
    assert (task.attempt_number, task.completed_at) == (2, None)

    dispatcher = AgentDispatcher(MagicMock(spec=WorkerManager))
    monkeypatch.setattr(dispatcher, "_emit", lambda message: message.close())
    await dispatcher._dispatch_pending_tasks(db_session)
    await until(lambda: launches.prompts)
    assert "The cache was not the reason" in launches.prompts[0] and "attempt #2" in launches.prompts[0]


@pytest.mark.parametrize("fields, says", [({"project_name": None}, "has no project"), ({"title": ""}, "no title")])
def test_dispatch_needs_a_project_and_a_title(world, db_session, fields, says):
    task = _task(db_session, **fields)
    assert says in call("dispatch_task", task_id=task.id)
    db_session.refresh(task)
    assert task.status == TaskStatus.INBOX
    assert "not found" in call("task_dispatch", task_id="none")


def test_lists_and_counts_of_tasks(world, db_session):
    for i in range(3):
        _task(db_session, title=f"Task {i}", created_at=PAST + timedelta(days=i))
    failed = _task(db_session, title="Broken", project_name="web", status=TaskStatus.FAILED,
                   description="x" * 1001, error_message="exit 1", agent_summary="Tried it")
    everything = call("task_list")
    assert everything.startswith("Found 4") and everything.index("Task 2") < everything.index("Task 0")
    assert "Task 2" in call("list_tasks", project="app", limit=0) and "Found 1 " in call("task_list", limit=-5)
    assert "Broken" in call("task_list", status=" failed ")
    assert call("task_list", project="app", status="FAILED") == "No tasks found. (project=app, status=FAILED)"
    assert "total: 4" in call("task_counts") and "INBOX: 3" in call("task_counts", project="app")
    assert call("task_counts", project="none") == "No tasks found. (project=none)"
    detail = call("task_get", task_id=failed.id)
    assert all(part in detail for part in ("status: FAILED", "x" * 1001, "exit 1", "Tried it"))
    assert call("task_get", task_id="none") == "Task `none` not found."


# ---- Projects ----

def test_which_projects_an_agent_sees(world):
    names = call("project_list")
    assert "**app**" in names and "old" not in names and "tidier-internal" not in names
    assert "**old** [ARCHIVED]" in call("project_list", include_archived=True)
    assert "agents: 2 total, 1 active" in call("project_get", name="web")
    for tool, argument in (("project_get", "name"), ("dropbox_count", "project")):
        assert call(tool, **{argument: "none"}) == "Project `none` not found.\nAvailable: app, web"


def test_a_project_with_a_name_of_its_own(world, db_session):
    """The user sees "My App", the folder is still "app": the tools understand both and say "My App"."""
    db_session.get(Project, "app").display_name = "My App"
    db_session.add(WebApp(project="app", kind="static", target="viewer/index.html", title="Viewer"))
    db_session.commit()
    task = _task(db_session, title="Mine")
    for name in ("My App", "app", "my app"):
        assert "Found 1 " in call("task_list", project=name) and "INBOX: 1" in call("task_counts", project=name)
        assert "agent aaaa" in call("agent_list", project=name) and "sid-aaaa" in call("session_list", project=name)
        assert f"path: `{world}/app`" in call("project_get", name=name)
        assert "**Viewer**" in call("webapp_list", project=name)
    assert "**My App**" in call("project_list") and "Available: My App, web" in call("project_get", name="none")
    for shown in (call("task_list"), call("agent_list"), call("session_list")):
        assert "in My App\n" in shown and "in web\n" in shown + "in web\n" and "in app" not in shown
    for shown in (call("task_get", task_id=task.id), call("agent_get", agent_id=APP)):
        assert "- project: My App" in shown

    assert "in project `My App`" in call("task_create", title="New", project="My App")
    assert "project=My App" in call("task_update", task_id=_task(db_session, project_name="web").id, project="my app")
    db_session.expire_all()
    assert [t.project_name for t in db_session.query(Task)] == ["app"] * 3
    assert "already exists" in call("project_create", name="app")


def test_a_project_by_its_former_name(world, db_session):
    """An agent in an old chat, or the user, may still know it by that."""
    import project_names
    for old, new in (("Shop", "app"), ("web", "app"), ("gone", "nothing")):
        project_names.remember(db_session, old, new)
        db_session.commit()
    _task(db_session, title="Mine")
    for name in ("Shop", "shop"):
        assert "Found 1 " in call("task_list", project=name) and "agent aaaa" in call("agent_list", project=name)
        assert f"path: `{world}/app`" in call("project_get", name=name)
    assert "in project `app`" in call("task_create", title="New", project="shop")
    assert f"path: `{world}/web`" in call("project_get", name="web")  # another project has this one now
    assert "not found" in call("project_get", name="gone")


def test_names_that_differ_only_in_case(world, db_session):
    db_session.get(Project, "app").display_name = "Web"
    db_session.commit()
    _task(db_session, title="In app"), _task(db_session, title="In web", project_name="web")
    assert "In app" in call("task_list", project="Web") and "In web" in call("task_list", project="web")
    assert "No tasks" in call("task_list", project="WEB")  # it doesn't guess


def _registry(world):
    path = world / "root" / "project-configs" / "registry.yaml"
    return yaml.safe_load(path.read_text())["projects"] if path.exists() else []


@pytest.mark.parametrize("given, path", [
    ("{world}/new", "new"), ("sub/new", "sub/new"),
    # Made a folder named "~" in the project of the agent
    ("~/new", "home/new"), ("", "home/Work/new"),
])
def test_create_a_project(world, db_session, monkeypatch, given, path):
    monkeypatch.setenv("HOME", str(world / "home"))
    monkeypatch.setattr("config.PROJECTS_DIR", str(world / "home" / "Work"))
    path = str(world / path)
    answer = call("project_create", name="new", path=given.format(world=world), description="Mine")
    assert answer.startswith("Created project `new`") and db_session.get(Project, "new").path == path
    assert _registry(world) == [{"name": "new", "path": path, "description": "Mine"}]
    assert os.path.isfile(f"{path}/CLAUDE.md") and not (world / "~").exists()

    assert "already exists" in call("project_create", name="new", path="/elsewhere")
    assert db_session.get(Project, "new", populate_existing=True).path == path and len(_registry(world)) == 1


def test_an_archived_project_comes_back(world, db_session):
    assert "re-activated" in call("project_create", name="old", path="/elsewhere", git_url="git@example.com:old")
    project = db_session.get(Project, "old", populate_existing=True)
    assert (project.archived, project.path, project.git_remote) == (False, str(world / "old"), "git@example.com:old")
    assert _registry(world) == [{"name": "old", "path": str(world / "old"), "git_remote": "git@example.com:old"}]


@pytest.mark.parametrize("name, path, says", [
    ("../new", "", "Invalid project name"), (".new", "", "Invalid project name"), ("", "", "Invalid project name"),
    ("n" * 101, "", "too long"), ("new", "file/new", "Could not create directory"),
    ("new", "new", "Registry write failed"),
])
def test_no_half_of_a_project(world, db_session, name, path, says):
    """In the database but not in the registry, it would be gone after a restore."""
    (world / "file").write_text("")
    (world / "root" / "project-configs" / "registry.yaml").write_text("projects: [")
    before = db_session.query(Project).count()
    assert says in call("project_create", name=name, path=path)
    assert db_session.query(Project).count() == before


def test_claude_md(world, db_session):
    guide = world / "app" / "CLAUDE.md"
    guide.write_text("Never touch the tables.")
    assert "CLAUDE.md written" in call("project_scaffold", name="app")
    written = guide.read_text()
    assert "Never touch the tables." in written and (world / "app" / "PROGRESS.md").exists()
    assert "no changes" in call("project_scaffold", name="app") and guide.read_text() == written

    guide.write_text(written.replace("## Universal Rules", "## Gone"))
    assert "Regenerated" in call("project_regenerate_claude_md", name="app")
    assert "## Universal Rules" in guide.read_text() and "Never touch the tables." in guide.read_text()

    db_session.query(Project).filter_by(name="web").update({"path": str(world / "none")})
    db_session.commit()
    for tool in ("project_scaffold", "project_regenerate_claude_md"):
        assert "does not exist on disk" in call(tool, name="web") and "not found" in call(tool, name="none")


# ---- Agents and their conversations ----

def test_which_agents_an_agent_sees(world):
    for tool in ("agent_list", "session_list", "list_sessions"):
        assert call(tool).startswith("Found 3") and "dddd" not in call(tool)
        assert "says aaaa" in call(tool, project="app") and "says bbbb" not in call(tool, project="app")
        assert call(tool, project="none").startswith("No ")
    assert "Found 1 " in call("agent_list", status="stopped", project="web")
    assert "No agents found. (status=ERROR)" == call("agent_list", status="ERROR")


@pytest.mark.parametrize("tool, argument", [("agent_get", "agent_id"), ("session_read", "session_id")])
@pytest.mark.parametrize("given, found", [
    (WEB, "bbbb"), ("sid-bbbb", "bbbb"), ("bbbb", "bbbb"), ("sid-b", "bbbb"),
    # Each of these gave the agent that had the last message
    ("", None), ("%", None), ("_", None), ("sid_bbbb", None), ("none", None),
])
def test_only_the_agent_that_was_asked_for(world, tool, argument, given, found):
    answer = call(tool, **{argument: given})
    assert (f"agent {found}" in answer) if found else (answer == f"No agent found matching: {given}")


def _entry(id, content, **more):
    return {"id": id, "role": "USER", "content": content, "source": "web", "status": "queued",
            "created_at": "2026-01-01T10:00:00", **more}


def test_read_what_the_chat_shows(world):
    """A message the user took back isn't there any more, and doesn't count."""
    for i in range(3):
        pre_sent_create(APP, _entry(f"m{i}", f"Message {i}"))
    pre_sent_cancel(APP, "m1")
    pre_sent_tombstone(APP, "m1")
    answer = call("session_read", session_id=APP)
    assert "Messages: 2 total" in answer and answer.count("**[") == answer.count("**[User]**") == 2
    assert "Message 0" in answer and "Message 1" not in answer
    last = call("session_tail", session_id=APP, max_turns=1)
    assert "showing last 1" in last and "Message 2" in last and "Message 0" not in last
    assert "Message 0" not in call("read_session", session_id=APP, max_turns=0)


@pytest.mark.parametrize("folder", ["app", "app/.claude/worktrees/one"])
def test_read_a_conversation_that_has_no_chat_file(world, folder):
    (world / folder).mkdir(parents=True, exist_ok=True)
    sessions = world / "claude" / "projects" / mcp_server._encode_project_path(str(world / folder))
    assert "Neither display file nor session JSONL exists" in call("session_read", session_id=APP)
    sessions.mkdir(parents=True)
    turns = [("user", "Fix the tables"), ("assistant", [{"type": "text", "text": "They are fixed"}])]
    (sessions / "sid-aaaa.jsonl").write_text("".join(
        json.dumps({"type": role, "uuid": role, "timestamp": "2026-01-01T10:00:00Z",
                    "message": {"role": role, "content": content}}) + "\n" for role, content in turns))
    answer = call("session_read", session_id="sid-aaaa")
    assert "**[User]** 2026-01-01T10:00:00\nFix the tables" in answer and "They are fixed" in answer
    assert "Fix the tables" not in call("session_read", session_id="sid-aaaa", max_turns=1)


# ---- Probes ----

@pytest.mark.anyio
async def test_probe_wakes_its_agent_once(world, db_session, client):
    answer = await asyncio.to_thread(call, "probe_create", agent_id=APP, message="The build is done")
    probe = db_session.query(Probe).one()
    url = f"/api/probe-trigger/{probe.token}"
    assert f"http://localhost:1{url}" in answer
    assert (await client.post(url)).status_code == 200
    assert (await client.post(url)).status_code == 410
    chat = await asyncio.to_thread(call, "session_read", session_id=APP)
    assert chat.count("The build is done") == 1 and "Probe" in chat
    assert "already fired" in await asyncio.to_thread(call, "probe_update", probe_id=probe.id, expires_at="2030-01-01")


@pytest.mark.parametrize("wrong, says", [
    ({"agent_id": ""}, "agent_id is required"), ({"agent_id": "none"}, "not found"), ({"message": " "}, "empty"),
    ({"message": "\x1b[A"}, "control char"), ({"expires_in_hours": 0}, "must be in"), ({"expires_in_hours": 169}, "must be in"),
])
def test_no_probe_from_wrong_values(world, db_session, wrong, says):
    assert says in call("probe_create", **{"agent_id": APP, "message": "Done", **wrong})
    assert db_session.query(Probe).count() == 0


def test_ten_probes_of_an_agent(world, db_session):
    for _ in range(10):
        assert "created" in call("probe_create", agent_id=APP, message="Done")
    assert "limit 10" in call("probe_create", agent_id=APP, message="Done")
    assert "created" in call("probe_create", agent_id=WEB, message="Done")
    # Cancelled ones don't count
    first = db_session.query(Probe).filter_by(agent_id=APP).first()
    call("probe_update", probe_id=first.id, expires_at="1970-01-01T00:00:00Z")
    assert call("probe_list", agent_id=APP).startswith("Found 9")
    assert f"**{first.id}** agent=`aaaa1111` [EXPIRED" in call("probe_list", agent_id=APP, include_fired=True)
    assert "created" in call("probe_create", agent_id=APP, message="Done")


@pytest.mark.parametrize("given, stored", [
    ("2030-05-10T10:00:00Z", datetime(2030, 5, 10, 10)), ("2030-05-10T10:00:00", datetime(2030, 5, 10, 10)),
    # Kept the hour and lost the time zone: over seven hours early
    ("2030-05-10T10:00:00-07:00", datetime(2030, 5, 10, 17)), ("tomorrow", None), ("", None),
])
def test_when_a_probe_ends(world, db_session, given, stored):
    call("probe_create", agent_id=APP, message="Done")
    probe = db_session.query(Probe).one()
    before = probe.expires_at
    answer = call("probe_update", probe_id=probe.id, expires_at=given)
    db_session.refresh(probe)
    assert probe.expires_at == (stored or before) and ("updated" in answer) == bool(stored)
    assert f"expires_at: {probe.expires_at.isoformat()}" in call("probe_get", probe_id=probe.id)
    for tool in ("probe_get", "probe_update"):
        assert call(tool, probe_id="none") == "No probe found matching: none"


# ---- Web apps ----

@pytest.mark.parametrize("env, agent", [
    ({"TMUX_PANE": "%7"}, WEB), ({"TIDIER_AGENT_ID": APP}, APP), ({}, None),
    # The variable goes on to other panes, the pane doesn't
    ({"TMUX_PANE": "%7", "TIDIER_AGENT_ID": APP}, WEB), ({"TMUX_PANE": "%9", "TIDIER_AGENT_ID": "none"}, None),
])
def test_the_card_goes_to_the_chat_of_the_caller(world, db_session, monkeypatch, env, agent):
    db_session.get(Agent, WEB).tmux_pane = "%7"
    db_session.commit()
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    answer = call("webapp_present", target="https://example.com/run", title="Run")
    if agent is None:
        assert "could not identify the calling agent" in answer and db_session.query(WebApp).count() == 0
        assert "No web apps registered for any project" in call("webapp_list")
        return
    app = db_session.query(WebApp).one()
    assert (app.created_by_agent, app.project) == (agent, "app" if agent == APP else "web")
    assert "**Run**" in call("webapp_list") and "for project `old`" in call("webapp_list", project="old")


@pytest.mark.parametrize("arguments, says", [
    ({"target": " "}, "target is required"), ({"target": "x", "kind": "page"}, "kind must be"),
    ({"target": "1"}, "port must be"), ({"target": "x", "agent_id": "none"}, "agent none not found"),
    ({"target": "javascript:alert(1)", "kind": "url"}, "http"), ({"target": "6006/run", "kind": "port"}, "port must be"),
])
def test_no_card_from_wrong_values(world, db_session, arguments, says):
    assert says in call("webapp_present", **{"agent_id": APP, **arguments})
    assert db_session.query(WebApp).count() == 0


@pytest.mark.anyio
async def test_the_card_of_a_port_opens_what_runs_there(world, db_session, client):
    """The address on the card has a signature, which the server makes and checks in another place."""
    class Hello(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(f"hello {self.path}".encode())

        def log_message(self, *args):
            pass

    get_jwt_secret(db_session)
    with ThreadingHTTPServer(("127.0.0.1", 0), Hello) as server:
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        answer = await asyncio.to_thread(call, "webapp_present", target=str(server.server_port), agent_id=APP)
        src = json.loads(db_session.query(Message).one().meta_json)["webapp"]["src"]
        assert src in answer
        assert (await client.get(src + "runs?a=1")).text == "hello /runs?a=1"
        other = src.replace("/app/", "/web/")
        assert (await client.get(other)).status_code == 401
        server.shutdown()


# ---- Dropbox ----

def test_dropbox_status(world, monkeypatch):
    folder = world / "dropbox"
    monkeypatch.setenv("DROPBOX_SYNC_DIR", str(folder))
    assert call("dropbox_get") == "Dropbox sync not configured."
    folder.mkdir()
    (folder / "config.json").write_text(json.dumps({"interval_minutes": 0, "paused": True}))
    answer = call("dropbox_get")
    assert "**not linked**" in answer and "paused: yes" in answer and "on change" in answer and "No sync state" in answer

    (folder / "token.json").write_text("{}")
    state = SyncState(str(folder / "state.db"))
    run = state.run_start("manual")
    state.run_update(run, files_scanned=9, files_uploaded=2, bytes_uploaded=2048, errors=1)
    state.run_finish(run, "error", "No space")
    state.error_add("app", "data/big.bin", "Too big")
    state.run_start("interval")
    state.close()
    answer = call("dropbox_get")
    assert all(part in answer for part in (
        "linked: yes", "trigger: manual | status: error", "uploaded: 2 (2.0 KB)", "error: No space",
        "## Current run (id 2, trigger: interval", "app: data/big.bin: Too big"))


def test_what_dropbox_would_upload(world, monkeypatch):
    monkeypatch.setenv("DROPBOX_SYNC_DIR", str(world / "dropbox"))
    (world / "dropbox").mkdir()
    (world / "dropbox" / "config.json").write_text(json.dumps({"max_file_mb": 1}))
    for name, size in (("data/a.csv", 1500), ("data/b.csv", 10), ("data/big.bin", 2 << 20),
                       ("node_modules/x.js", 10), ("notes.md", 5)):
        path = world / "app" / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"x" * size)
    answer = call("dropbox_count", project="app")
    assert "| data | 2 | 1.5 KB | 1 |" in answer and "node_modules" not in answer
    assert "**Total:** 3 files, 1.5 KB, 1 skipped" in answer
    assert "not found" in call("dropbox_count", project="old")
