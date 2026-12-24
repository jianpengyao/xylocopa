"""Start an agent from the web UI, up to the moment its session is known. Claude
Code is a script in a real tmux pane that shows the same signs."""

import json
import os
import shutil
import sqlite3
import subprocess
from unittest.mock import AsyncMock, MagicMock

import pytest

import main
from agent_dispatcher import AgentDispatcher, capture_tmux_pane
from models import Agent, AgentStatus, Message, MessageRole, Project, Task, TaskStatus
from routers.agents import _launch_tmux_background
from tests.background import finished, until
from worker_manager import WorkerManager

LAUNCH = "/api/agents/launch-tmux"
TRUST = "echo 'Yes, I trust this folder'; read answer; clear; "
READY = "echo '? for shortcuts'; cat"
NO_IS_MARKED = r"""
show() { clear; echo 'Trust this folder?'; echo "$1 No, exit"; echo "$2 Yes, I trust this folder"; }
show '❯' ' '; yes=
while IFS= read -rsn1 key && [ "$key" ]; do [ "$key" = B ] && yes=1 && show ' ' '❯'; done
[ "$yes" ] || exit 1; clear
"""


@pytest.fixture()
def project(db_session, tmp_path):
    (tmp_path / "app").mkdir()
    project = Project(name="app", display_name="App", path=str(tmp_path / "app"))
    db_session.add(project)
    db_session.commit()
    return project


@pytest.fixture()
def dispatcher(monkeypatch):
    ad = AgentDispatcher(MagicMock(spec=WorkerManager))
    ad.start_session_sync = MagicMock()
    ad.dispatch_pending_message = AsyncMock()
    monkeypatch.setattr(main.app.state, "agent_dispatcher", ad, raising=False)
    monkeypatch.setattr("agent_dispatcher._query_insights_threadsafe", lambda *args: [])
    return ad


@pytest.fixture()
def claude(launches, dispatcher, project, tmp_path, monkeypatch):
    """Set `claude.script` to what Claude Code does. The launch is the real one."""
    (tmp_path / "bin").mkdir()
    shutil.copy(shutil.which("bash"), tmp_path / "bin" / "claude")
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    monkeypatch.setattr("routers.agents._launch_tmux_background", _launch_tmux_background)
    monkeypatch.setattr("routers.agents._TUI_SETTLE_DELAY", 0)

    def create(session_name, project_path, command, agent_id=None):
        script = tmp_path / "script.sh"
        script.write_text(f"stty -echo; {launches.script}\n")
        return subprocess.run(
            ["tmux", "new-session", "-dP", "-F", "#{pane_id}", "-s", session_name, "-c", project_path,
             f"{tmp_path}/bin/claude {script}; sleep 100"], check=True, capture_output=True, text=True).stdout.strip()

    monkeypatch.setattr("routers.agents._create_tmux_claude_session", create)
    launches.script = READY
    return launches


def _is_launch(coro):
    return coro.__qualname__ == "_launch_tmux_background"


async def _session_starts(client, agent, session="new-session"):
    """The hook of Claude Code."""
    answer = await client.post("/api/hooks/agent-session-start", headers={"X-Tmux-Pane": agent["tmux_pane"]},
                               json={"session_id": session, "source": "startup"})
    assert answer.status_code == 200


@pytest.mark.anyio
@pytest.mark.parametrize("url, status", [(LAUNCH, 201), ("/api/agents", 201)])
@pytest.mark.parametrize("script", [READY, TRUST + READY, NO_IS_MARKED + READY], ids=["ready", "trust", "no is marked"])
async def test_the_prompt_arrives(client, db_session, project, dispatcher, claude, url, status, script):
    claude.script = script
    answer = await client.post(url, json={"project": "app", "prompt": "Fix the tables"})
    agent = answer.json()
    assert (answer.status_code, agent["status"], agent["name"]) == (status, "STARTING", "Fix the tables")
    await until(lambda: "Fix the tables" in capture_tmux_pane(agent["tmux_pane"]))
    await _session_starts(client, agent)
    await finished(_is_launch)
    dispatcher.start_session_sync.assert_called_once_with(agent["id"], "new-session", project.path)
    db_session.expire_all()
    assert db_session.get(Agent, agent["id"]).session_id == "new-session"
    message = db_session.query(Message).filter(Message.role == MessageRole.USER).one()
    assert (message.agent_id, message.content, message.source) == (agent["id"], "Fix the tables", "web")


@pytest.mark.anyio
@pytest.mark.parametrize("url", [LAUNCH, "/api/agents"])
async def test_the_database_is_free_while_the_terminal_opens(client, db_engine, project, dispatcher, launches, url):
    """The launch itself has to write to it, too: the secret of the agent's hooks."""
    def write():
        other = sqlite3.connect(db_engine.url.database, timeout=0)
        other.execute("BEGIN IMMEDIATE")
        other.close()

    launches.before = write
    answer = await client.post(url, json={"project": "app", "prompt": "Fix the tables"})
    assert answer.status_code == 201, answer.text


@pytest.mark.anyio
@pytest.mark.parametrize("launch_is_waiting", [True, False])
async def test_the_session_starts_before_the_prompt_is_sent(
        client, db_session, project, dispatcher, claude, tmp_path, launch_is_waiting):
    """The hook may even come before the launch looks out for it. Then it leaves a file."""
    claude.script = f"until [ -e '{tmp_path}/go' ]; do sleep 0.05; done; " + READY
    agent = (await client.post(LAUNCH, json={"project": "app", "prompt": "Fix the tables"})).json()
    if not launch_is_waiting:
        await until(lambda: dispatcher._launch_session_futures.pop(agent["id"], None))
    await _session_starts(client, agent)
    assert not dispatcher.start_session_sync.called
    (tmp_path / "go").touch()
    await finished(_is_launch)
    assert dispatcher.start_session_sync.call_args.args[:2] == (agent["id"], "new-session")
    assert "Fix the tables" in capture_tmux_pane(agent["tmux_pane"])


@pytest.mark.anyio
@pytest.mark.parametrize("script, session", [
    ("exit 1", None),           # Claude Code ends at once
    ("sleep 100", None),        # it hangs
    (READY, "of-another"),
])
async def test_a_launch_that_fails(client, db_session, project, dispatcher, claude, monkeypatch, script, session):
    """The agent shows the error, its terminal is closed, and its task can be started again."""
    monkeypatch.setattr("routers.agents._TUI_STARTUP_TIMEOUT", 30 if session else 1)
    db_session.add_all([Agent(id="bbbb11112222", project="app", name="b", status=AgentStatus.IDLE, session_id="of-another"),
                        Task(id="task1", title="Tables", project_name="app", status=TaskStatus.INBOX)])
    db_session.commit()
    claude.script = script
    if session:  # the hook refuses it already
        monkeypatch.setattr("asyncio.wait_for", AsyncMock(return_value=session))
    agent = (await client.post(LAUNCH, json={"project": "app", "prompt": "Fix the tables", "task_id": "task1"})).json()
    await finished(_is_launch)
    db_session.expire_all()
    assert db_session.get(Agent, agent["id"]).status == AgentStatus.ERROR
    assert db_session.get(Agent, "bbbb11112222").session_id == "of-another"
    assert db_session.get(Task, "task1").status == TaskStatus.INBOX
    assert claude.sessions() == [] and not dispatcher.start_session_sync.called


@pytest.mark.anyio
@pytest.mark.parametrize("prompt", [None, "", " "])
async def test_without_a_prompt(client, db_session, project, dispatcher, launches, prompt):
    """The user types in the terminal. "auto" takes the name of the worktree from the prompt."""
    answer = await client.post(LAUNCH, json={"project": "app", "prompt": prompt, "worktree": "auto"})
    assert (answer.status_code, answer.json()["name"]) == (201, "CLI session")
    assert answer.json()["worktree"] == "task" and "--worktree task" in launches.commands[0]
    assert db_session.query(Message).count() == 0


@pytest.mark.anyio
@pytest.mark.parametrize("status, linked", [
    (TaskStatus.INBOX, True), (TaskStatus.PENDING, True), (TaskStatus.EXECUTING, False), (TaskStatus.COMPLETE, False)])
async def test_for_a_task(client, db_session, project, launches, status, linked):
    db_session.add(Task(id="task1", title="Tables", project_name="app", status=status))
    db_session.commit()
    agent = (await client.post(LAUNCH, json={
        "project": "app", "prompt": "Fix the borders of tables", "worktree": "auto", "task_id": "task1"})).json()
    db_session.expire_all()
    task = db_session.get(Task, "task1")
    assert agent["worktree"] == "fix-borders-tables"
    expected = (TaskStatus.EXECUTING, agent["id"], "fix-borders-tables", "worktree-fix-borders-tables")
    assert (task.status, task.agent_id, task.worktree_name, task.branch_name) == (
        expected if linked else (status, None, None, None))


@pytest.mark.anyio
@pytest.mark.parametrize("body, change, code, detail", [
    ({}, {}, 400, "Project is required"),
    ({"project": "none"}, {}, 404, "not found"),
    ({"project": "app"}, {"path": "/not/mounted"}, 400, "Couldn't find the project's folder."),
    ({"project": "app"}, {"archived": True}, 400, "archived"),
])
async def test_no_launch(client, db_session, project, launches, body, change, code, detail):
    for column, value in change.items():
        setattr(project, column, value)
    db_session.commit()
    answer = await client.post(LAUNCH, json={"prompt": "Fix it", **body})
    assert answer.status_code == code and detail in answer.json()["detail"]
    assert launches.commands == [] and db_session.query(Agent).count() == 0


@pytest.mark.anyio
async def test_too_many_at_once(client, db_session, project, launches):
    """Each needs the processor for some seconds. The user can try again."""
    db_session.add_all(Agent(id=f"aaaa1111222{n}", project="app", name="a", status=AgentStatus.STARTING) for n in range(10))
    db_session.commit()
    assert (await client.post(LAUNCH, json={"project": "app"})).status_code == 429
    db_session.query(Agent).filter(Agent.id == "aaaa11112220").delete()
    db_session.commit()
    assert (await client.post(LAUNCH, json={"project": "app"})).status_code == 201


# ---- Go on in the web UI with a session of the terminal ----

@pytest.mark.anyio
@pytest.mark.parametrize("worktree", [None, "fix"])
async def test_import_a_session(client, db_session, project, dispatcher, launches, worktree):
    """Nothing is started: its Claude may still run."""
    from session_cache import session_source_dir
    started_in = f"{project.path}/.claude/worktrees/{worktree}" if worktree else project.path
    os.makedirs(started_in, exist_ok=True)
    folder = session_source_dir(started_in)
    os.makedirs(folder)
    with open(f"{folder}/old-session.jsonl", "w") as f:
        for role, text in (("user", "Fix the tables"), ("assistant", "Done")):
            f.write(json.dumps({"type": role, "uuid": text, "message": {"role": role, "content": [{"type": "text", "text": text}]}}) + "\n")
    answer = await client.post("/api/agents", json={
        "project": "app", "prompt": "Tables", "resume_session_id": "old-session", "sync_session": True})
    agent = answer.json()
    assert (agent["status"], agent["session_id"], agent["worktree"]) == ("IDLE", "old-session", worktree)
    assert [m.content for m in db_session.query(Message).order_by(Message.created_at, Message.id)] == ["Fix the tables", "Done"]
    dispatcher.start_session_sync.assert_called_once_with(agent["id"], "old-session", project.path)
    assert launches.commands == []


@pytest.mark.anyio
@pytest.mark.parametrize("project_name, archived, detail", [("none", False, "not found"), ("app", True, "Unarchive it first")])
async def test_no_agent(client, db_session, project, launches, project_name, archived, detail):
    project.archived = archived
    db_session.commit()
    answer = await client.post("/api/agents", json={"project": project_name, "prompt": "Fix it"})
    assert answer.status_code == 400 and detail in answer.json()["detail"]
    assert launches.commands == []
