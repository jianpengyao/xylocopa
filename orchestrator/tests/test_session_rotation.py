"""After /clear or /resume in the terminal the agent goes on in another transcript.

SessionStart leaves a signal file with the new session id. These tests run the
real sync loop and send the hooks that Claude Code sends.
"""

import asyncio
import json
import os
import uuid
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

import agent_dispatcher
import main
import session_cache
from models import Agent, AgentMode, AgentStatus, Base, Message, MessageRole, Project
from permissions import PermissionManager
from route_helpers import find_session_signal, session_signal_path, unlink_session_signals
from tests.auth_helpers import call
from tests.background import until

OLD, NEW = "0ld00000-0000-4000-8000-000000000000", "0ew00000-0000-4000-8000-000000000000"
PANE = "%77"


def _entry(kind, uid, sec, **fields):
    return {"type": kind, "uuid": uid, "timestamp": f"2026-12-22T08:00:{sec:02d}.000Z", **fields}


def _user(uid, text, sec):
    return _entry("user", uid, sec, message={"role": "user", "content": text})


def _text(uid, text, sec):
    return _entry("assistant", uid, sec, message={"id": f"m-{uid}", "content": [{"type": "text", "text": text}]})


def _tool(uid, sec):
    return _entry("assistant", uid, sec, message={"id": f"m-{uid}", "content": [
        {"type": "tool_use", "id": uid, "name": "Read", "input": {"file_path": "x"}}]})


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

        async def start(self):
            ad.start_session_sync(agent_id, OLD, str(project))
            ad.wake_sync(agent_id)
            await until(lambda: self.chat() == ["do it", "Done."])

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


def _hook(name, session, **body):
    return call("POST", f"/api/hooks/{name}", ip="127.0.0.1", headers=[("x-tmux-pane", PANE)],
                json={"session_id": session, **body})


async def _switch(source):
    """The user types /clear, or /resume and picks a session."""
    await _hook("agent-session-end", OLD, reason=source)
    await _hook("agent-session-start", NEW, source=source)


@pytest.mark.anyio
@pytest.mark.parametrize("source", ["clear", "resume"])
async def test_chat_goes_on_at_once(world, source):
    await world.start()
    await _switch(source)

    # The first hook can come before the first entry.
    await _hook("agent-user-prompt", NEW)
    assert world.agent().status == AgentStatus.EXECUTING
    world.write(NEW, _user("u2", "next", 10), _text("a2", "On it.", 11), _tool("t2", 11))
    await asyncio.gather(*(_hook(name, NEW, hook_event_name="PreToolUse", tool_name="Read", tool_input={})
                           for name in ("agent-permission", "agent-tool-activity")))
    assert world.agent().session_id == NEW
    world.write(NEW, _text("a3", "Done, too.", 12), _stop("s2", 13))
    await _hook("agent-stop", NEW)
    await until(lambda: world.agent().status == AgentStatus.IDLE)
    assert [text for text in world.chat() if "Read" not in text] == ["do it", "Done.", "next", "On it.", "Done, too."]


@pytest.mark.anyio
async def test_both_hooks_of_a_call_are_heard_right_after_the_switch(world):
    """They come at the same time. The one of the permissions must not be ignored."""
    await world.start()
    await _switch("clear")
    world.write(NEW, _user("u2", "next", 10))
    heard = await asyncio.gather(*(_hook("agent-permission", NEW, hook_event_name="PreToolUse", tool_name="Read",
                                         tool_input={}) for _ in range(5)))
    assert [reply["hookSpecificOutput"]["permissionDecision"] for _s, _h, reply in heard] == ["allow"] * 5


@pytest.mark.anyio
async def test_hooks_of_other_sessions_stay_ignored(world):
    """`claude -p` run by the agent has its pane, but no part in its chat."""
    await world.start()
    other = "0ther000-0000-4000-8000-000000000000"
    world.write(other, _user("x1", "summarize", 10))
    await _hook("agent-session-start", other, source="startup")
    await _hook("agent-user-prompt", other)
    assert world.agent().status == AgentStatus.IDLE

    await _switch("clear")
    await _hook("agent-user-prompt", other)
    assert (world.agent().status, world.agent().session_id) == (AgentStatus.IDLE, OLD)


@pytest.mark.anyio
async def test_hooks_of_other_sessions_stay_ignored_before_the_loop_runs(world):
    """Right after a start of the app. The end of `claude -p` would stop its agent."""
    other = "0ther000-0000-4000-8000-000000000000"
    await _hook("agent-session-start", other, source="startup")
    assert not find_session_signal(world.id)
    await _hook("agent-user-prompt", other)
    assert world.agent().status == AgentStatus.IDLE
    await _hook("agent-session-end", other, reason="other")
    assert world.agent().status == AgentStatus.IDLE

    _announce(world, NEW)
    await _hook("agent-user-prompt", NEW)
    assert world.agent().status == AgentStatus.EXECUTING
    await _hook("agent-session-end", NEW, reason="prompt_input_exit")
    assert world.agent().status == AgentStatus.STOPPED


@pytest.mark.anyio
async def test_locked_database_only_delays_the_switch(world, monkeypatch):
    await world.start()
    await _switch("clear")
    world.write(NEW, _user("u2", "next", 10))

    def _locked(*args, **kwargs):
        raise OperationalError("UPDATE", {}, Exception("database is locked"))
    with monkeypatch.context() as during:
        during.setattr(world.dispatcher, "_rotate_agent_session", _locked)
        with pytest.raises(OperationalError):
            await _hook("agent-user-prompt", NEW)
    await _hook("agent-user-prompt", NEW)
    assert world.agent().session_id == NEW


@pytest.fixture()
def quick(monkeypatch):
    """The loop's 5 seconds are 0.02 here. Its 5 minutes stay, so no test gets there by a poll."""
    real = asyncio.wait_for
    monkeypatch.setattr(asyncio, "wait_for", lambda awaitable, timeout=None: real(
        awaitable, {5: 0.02}.get(timeout, timeout)))


def _announce(world, session):
    with open(session_signal_path(world.id), "w") as f:
        f.write(session)


@pytest.mark.anyio
@pytest.mark.parametrize("looks", [0, 1])
async def test_the_chat_follows_without_another_hook(world, quick, looks):
    """Claude Code's http hooks don't name their pane, so those of the new session
    find no agent. And it writes the transcript only after the hook of SessionStart."""
    await world.start()
    for _ in range(looks):
        idle = world.dispatcher._sync_contexts[world.id].idle_polls
        world.dispatcher.wake_sync(world.id)
        await until(lambda: world.dispatcher._sync_contexts[world.id].idle_polls > idle)
    await _switch("clear")
    await asyncio.sleep(0.1)
    assert world.agent().session_id == OLD
    world.write(NEW, _user("u2", "next", 10), _text("a2", "On it.", 11), _stop("s2", 12))
    await until(lambda: "On it." in world.chat())
    assert (world.agent().session_id, world.chat()) == (NEW, ["do it", "Done.", "next", "On it."])


@pytest.mark.anyio
@pytest.mark.parametrize("rest, chat", [
    ([], []),
    ([_user("u9", "and this", 4), _text("a9", "I will", 5)], ["and this", "I will"]),  # interrupted, then /clear
])
async def test_a_switch_while_no_backend_ran(world, quick, rest, chat):
    """The start of the backend leaves the signal (_replay_session_start)."""
    await world.start()
    world.dispatcher._cancel_sync_task(world.id)
    if rest:
        world.write(OLD, *rest)
    world.write(NEW, _user("u2", "next", 10), _text("a2", "On it.", 11), _stop("s2", 12))
    _announce(world, NEW)
    world.dispatcher.start_session_sync(world.id, OLD, world.path)
    await until(lambda: "On it." in world.chat())
    assert (world.agent().session_id, world.chat()) == (NEW, ["do it", "Done.", *chat, "next", "On it."])


@pytest.mark.anyio
async def test_no_way_back_after_a_compaction(world, quick):
    """Older versions of Claude Code compact into another session. The signal that the
    launch left for the first one is still there."""
    await world.start()
    _announce(world, OLD)
    world.write(NEW, _user("u2", "summary", 10), _text("a2", "On it.", 11), _stop("s2", 12))
    await _hook("agent-session-start", NEW, source="compact")
    await until(lambda: "On it." in world.chat())
    await asyncio.sleep(0.2)
    assert world.agent().session_id == NEW
