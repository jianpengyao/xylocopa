"""After /clear or /resume in the terminal the agent goes on in another transcript.

SessionStart leaves a signal file with the new session id. These tests run the
real sync loop and send the hooks that Claude Code sends.
"""

import json
import os
import uuid
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import agent_dispatcher
import main
import session_cache
from models import Agent, AgentMode, AgentStatus, Base, Message, MessageRole, Project
from permissions import PermissionManager
from route_helpers import find_session_signal, session_signal_path, unlink_session_signals

OLD, NEW = "0ld00000-0000-4000-8000-000000000000", "0ew00000-0000-4000-8000-000000000000"
PANE = "%77"


def _entry(kind, uid, sec, **fields):
    return {"type": kind, "uuid": uid, "timestamp": f"2026-12-22T08:00:{sec:02d}.000Z", **fields}


def _user(uid, text, sec):
    return _entry("user", uid, sec, message={"role": "user", "content": text})


def _text(uid, text, sec):
    return _entry("assistant", uid, sec, message={"id": f"m-{uid}", "content": [{"type": "text", "text": text}]})


def _stop(uid, sec):
    return _entry("system", uid, sec, subtype="stop_hook_summary")


@pytest.fixture(params=[None, "wt1"], ids=["project", "worktree"])
async def world(request, tmp_path, monkeypatch):
    """An idle agent whose session OLD is synced, as after a start of the backend."""
    worktree = request.param
    engine = create_engine(f"sqlite:///{tmp_path}/test.db")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    for module in ("database", "display_writer", "sync_engine", "agent_dispatcher", "routers.hooks",
                   "cc_session_writer"):
        monkeypatch.setattr(f"{module}.SessionLocal", Session)
    monkeypatch.setattr("session_history.HISTORY_DIR", str(tmp_path / "history"))
    monkeypatch.setattr(session_cache, "CLAUDE_HOME", str(tmp_path / "claude"))

    async def _quiet(*args, **kwargs):
        return 0
    for name in ("websocket.ws_manager.broadcast", "websocket.emit_context_usage",
                 "routers.projects._refresh_resume_hint", "routers.hooks._await_jsonl_flush"):
        monkeypatch.setattr(name, _quiet)

    project = tmp_path / "proj"
    cwd = project / ".claude" / "worktrees" / worktree if worktree else project
    cwd.mkdir(parents=True)
    folder = session_cache.session_source_dir(os.path.realpath(cwd))
    os.makedirs(folder)

    agent_id = uuid.uuid4().hex[:12]
    with Session() as db:
        db.add(Project(name="p", display_name="p", path=str(project)))
        db.flush()
        db.add(Agent(id=agent_id, project="p", name="a", mode=AgentMode.AUTO, status=AgentStatus.IDLE,
                     session_id=OLD, worktree=worktree, tmux_pane=PANE))
        db.commit()

    ad = agent_dispatcher.AgentDispatcher(MagicMock())
    ad._is_agent_in_use = lambda *a: False
    ad._maybe_notify_message = lambda agent: None
    monkeypatch.setattr(agent_dispatcher, "_build_tmux_claude_map", lambda: {PANE: {"is_orchestrator": False}})
    monkeypatch.setattr(main.app.state, "agent_dispatcher", ad, raising=False)
    monkeypatch.setattr(main.app.state, "permission_manager", PermissionManager(), raising=False)

    class World:
        dispatcher, id, wt, path, permissions = ad, agent_id, worktree, str(project), main.app.state.permission_manager

        def write(self, session, *entries):
            with open(os.path.join(folder, f"{session}.jsonl"), "a") as f:
                f.writelines(json.dumps(e) + "\n" for e in entries)

        def agent(self):
            with Session() as db:
                return db.get(Agent, agent_id)

        def chat(self):
            with Session() as db:
                return [m.content for m in db.query(Message).filter(
                    Message.agent_id == agent_id, Message.role != MessageRole.SYSTEM).order_by(Message.display_seq)]

    world = World()
    world.write(OLD, _user("u1", "do it", 1), _text("a1", "Done.", 2), _stop("s1", 3))
    yield world
    ad._cancel_sync_task(agent_id)
    unlink_session_signals(agent_id)
    engine.dispose()


@pytest.mark.anyio
async def test_next_session_is_found(world):
    with open(session_signal_path(world.id), "w") as f:
        f.write(NEW)

    def look():
        return world.dispatcher._detect_successor_session(OLD, world.path, world.id, worktree=world.wt)
    assert look() is None  # Claude Code hasn't written it yet
    assert find_session_signal(world.id)
    world.write(NEW, _user("u2", "next", 10))
    assert look() == NEW
    assert not find_session_signal(world.id)
