"""Claude Code without Claude: a transcript on the disk and the hooks that Claude
Code sends while it writes there, for the real routes, dispatcher and sync loop.

    from tests.claude_session import claude  # noqa: F401  the fixture
"""

import asyncio
import json
import os
from unittest.mock import MagicMock

import pytest

import agent_dispatcher
import main
import session_cache
import sync_engine  # noqa: F401  now, not first in a test that has another database.SessionLocal
from display_writer import _display_path
from models import Agent, AgentStatus, Message, MessageRole, Project
from permissions import PermissionManager
from route_helpers import unlink_session_signals
from routers import agents, hooks
from tests.background import finished, until

SESSION = "5e551000-0000-4000-8000-000000000001"
PANE = "%77"


def entry(kind, uid, **fields):
    return {"type": kind, "uuid": uid, "timestamp": f"2026-12-22T08:00:{entry.second:02d}.000Z", **fields}


entry.second = 0


def user(uid, text):
    return entry("user", uid, message={"role": "user", "content": text})


def says(uid, text):
    return entry("assistant", uid, message={"id": f"m-{uid}", "content": [{"type": "text", "text": text}]})


def calls(uid, name="Read", **tool_input):
    return entry("assistant", uid, message={"id": f"m-{uid}", "content": [
        {"type": "tool_use", "id": uid, "name": name, "input": tool_input or {"file_path": "/x/notes.txt"}}]})


def result(uid, call, text="ok"):
    return entry("user", uid, message={"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": call, "content": text}]})


def turn_end(uid):
    return entry("system", uid, subtype="stop_hook_summary")


def refused(uid, error, text):
    """What Claude Code writes when the API gives an error."""
    return {**entry("assistant", uid, message={"id": f"m-{uid}", "model": "<synthetic>", "content": [
        {"type": "text", "text": text}]}), "isApiErrorMessage": True, "error": error}


def duration(uid):
    return entry("system", uid, subtype="turn_duration")


def notice(uid):
    """A background task has ended, and Claude Code tells Claude."""
    return user(uid, "<task-notification>\n<task-id>b1</task-id>\n<status>completed</status>\n</task-notification>")


class Claude:
    """One Claude Code process in the pane of an agent."""

    def __init__(self, client, db, dispatcher, agent, cwd):
        self.client, self.db, self.dispatcher, self.id, self.cwd = client, db, dispatcher, agent.id, cwd
        self.session, self.events, self.pushes = agent.session_id, [], []
        self.folder = session_cache.session_source_dir(os.path.realpath(cwd))
        os.makedirs(self.folder, exist_ok=True)

    def transcript(self, session=None):
        return os.path.join(self.folder, f"{session or self.session}.jsonl")

    def write(self, *entries, path=None, mode="a"):
        """The time goes on with every entry."""
        path = path or self.transcript()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, mode) as f:
            for item in entries:
                entry.second += 1
                item["timestamp"] = f"2026-12-22T08:{entry.second // 60 % 60:02d}:{entry.second % 60:02d}.000Z"
                f.write(json.dumps(item, separators=(",", ":")) + "\n")  # as Claude Code writes it

    async def hook(self, event, session=None, pane=PANE, **body):
        """Send an event to every address in the hooks of a project, at the same time."""
        if event == "SessionStart":  # installed globally, as hooks/tidier-session-start.sh
            routes = ["agent-session-start"]
        else:
            groups = json.loads(agents._DEFAULT_AGENT_HOOKS_JSON)[event]
            routes = [hook["url"].rsplit("/", 1)[1] for group in groups for hook in group["hooks"] if "url" in hook]
        answers = await asyncio.gather(*(self.client.post(
            f"/api/hooks/{route}", headers={"X-Tmux-Pane": pane, "X-Session-Cwd": str(self.cwd)},
            json={"hook_event_name": event, "session_id": self.session if session is None else session, "cwd": str(self.cwd), **body},
        ) for route in routes))
        assert {answer.status_code for answer in answers} == {200}
        return {route: answer.json() for route, answer in zip(routes, answers)}

    def agent(self, agent_id=None):
        self.db.expire_all()
        return self.db.get(Agent, agent_id or self.id)

    async def quiet(self):
        """Wait until the hooks so far have had all their effects."""
        await finished(lambda coro: coro.__qualname__.startswith("hook_agent_")
                       or coro.__qualname__.endswith("dispatch_pending_message"))

    def subagents(self):
        self.db.expire_all()
        return self.db.query(Agent).filter(Agent.parent_id == self.id).order_by(Agent.created_at).all()

    def chat(self, *roles, agent_id=None):
        """What the page shows, in this order. A later line for a message replaces it."""
        shown, path = {}, _display_path(agent_id or self.id)
        for line in open(path) if os.path.exists(path) else ():
            line = json.loads(line)
            if "id" in line:
                shown.setdefault(line["id"], {}).update(line)
        roles = {role.value for role in roles or (MessageRole.USER, MessageRole.AGENT)}
        return [m["content"] for m in shown.values() if m["role"] in roles]


@pytest.fixture(params=[None])
async def claude(request, client, db_engine, db_session, tmp_path, monkeypatch):
    """An idle agent with one finished turn. With the parameter "wt1" it works in a worktree."""
    monkeypatch.setattr(session_cache, "CLAUDE_HOME", str(tmp_path / "claude"))
    monkeypatch.setattr("session_history.HISTORY_DIR", str(tmp_path / "history"))
    # The waits for the transcript, only shorter
    monkeypatch.setattr("config.JSONL_FLUSH_DELAY", 0.01)
    flush = hooks._await_jsonl_flush
    monkeypatch.setattr(hooks, "_await_jsonl_flush", lambda ad, agent_id, wait_for=None, timeout=10:
                        flush(ad, agent_id, wait_for=wait_for, timeout=0.3))
    monkeypatch.setattr(hooks, "_idle_compact_holds", {})
    monkeypatch.setattr(hooks, "_last_turn_hook_at", {})

    project, worktree = tmp_path / "proj", request.param
    cwd = project / ".claude" / "worktrees" / worktree if worktree else project
    cwd.mkdir(parents=True)
    db_session.add(Project(name="app", display_name="App", path=str(project)))
    db_session.flush()
    agent = Agent(id="aaaa11112222", project="app", name="Main", status=AgentStatus.IDLE, session_id=SESSION,
                  cli_sync=True, worktree=worktree, tmux_pane=PANE)
    db_session.add(agent)
    db_session.commit()

    dispatcher = agent_dispatcher.AgentDispatcher(MagicMock())
    run = Claude(client, db_session, dispatcher, agent, cwd)

    async def broadcast(kind, data):
        run.events.append((kind, data))
        return 0
    monkeypatch.setattr("websocket.ws_manager.broadcast", broadcast)
    monkeypatch.setattr(dispatcher, "_send_agent_notification", lambda agent, body: run.pushes.append(body))
    monkeypatch.setattr(agent_dispatcher, "_build_tmux_claude_map", lambda: {PANE: {"is_orchestrator": False}})
    monkeypatch.setattr(main.app.state, "agent_dispatcher", dispatcher, raising=False)
    monkeypatch.setattr(main.app.state, "permission_manager", PermissionManager(), raising=False)
    run.permissions = main.app.state.permission_manager

    run.write(user("u1", "Do it"), says("a1", "Done."), turn_end("s1"))
    dispatcher.start_session_sync(run.id, SESSION, str(project))
    dispatcher.wake_sync(run.id)
    await until(lambda: run.chat() == ["Do it", "Done."] and run.agent().status == AgentStatus.IDLE)
    await run.quiet()
    run.events.clear()
    run.pushes.clear()
    yield run
    dispatcher._cancel_sync_task(run.id)
    unlink_session_signals(run.id)
