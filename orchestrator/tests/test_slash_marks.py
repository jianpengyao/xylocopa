"""When a slash command counts as delivered and as done. Claude Code sends no
UserPromptSubmit or Stop hook for some of them, so other hooks say it."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

import main
import slash_commands
from models import Agent, AgentStatus, Message, MessageRole, MessageStatus, Project

AGENT, PANE = "aaaa11112222", "%42"
SENT, EXECUTING, DONE = MessageStatus.SENT, MessageStatus.EXECUTING, MessageStatus.COMPLETED


@pytest.fixture()
def commands(db_session, tmp_path, monkeypatch):
    """Adds commands that the user has sent, the last one is the newest."""
    ad = MagicMock(_sync_contexts={}, _launch_session_futures={}, _drain_session_sync=AsyncMock(),
                   dispatch_pending_message=AsyncMock())
    monkeypatch.setattr(main.app.state, "agent_dispatcher", ad, raising=False)
    monkeypatch.setattr("routers.hooks._await_jsonl_flush", AsyncMock())
    monkeypatch.setattr("route_helpers.session_signal_path", lambda agent_id: str(tmp_path / agent_id))
    db_session.add(Project(name="app", display_name="App", path=str(tmp_path)))
    db_session.flush()
    db_session.add(Agent(id=AGENT, project="app", name="a", status=AgentStatus.EXECUTING, tmux_pane=PANE))
    db_session.commit()

    def add(*sent):
        for i, (content, status) in enumerate(sent):
            at = datetime(2026, 1, 1, 0, i, tzinfo=timezone.utc)
            db_session.add(Message(id=f"m{i}", agent_id=AGENT, role=MessageRole.USER, source="web", content=content,
                                   status=status, created_at=at, delivered_at=at if status == EXECUTING else None))
        db_session.commit()
    return add


def _state(db):
    """[(status, delivered, done)] of the commands."""
    db.expire_all()
    return [(m.status, m.delivered_at is not None, m.completed_at is not None)
            for m in db.query(Message).filter(Message.role == MessageRole.USER).order_by(Message.id)]


async def _hook(client, name, **body):
    assert (await client.post(f"/api/hooks/{name}", json=body, headers={"X-Tmux-Pane": PANE})).status_code == 200


async def _compacts(client):
    await _hook(client, "agent-tool-activity", hook_event_name="PreCompact")


async def _clears(client):
    await _hook(client, "agent-session-start", source="clear", session_id="new")


async def _ends(client):
    await _hook(client, "agent-session-end", reason="clear")


async def _stops(client):
    slash_commands.mark_completed(AGENT)  # by the sync loop, after the Stop hook


WAITS, RUNS, FINISHED = (SENT, False, False), (EXECUTING, True, False), (DONE, True, True)


@pytest.mark.anyio
@pytest.mark.parametrize("event, sent, state", [
    (_compacts, [("/compact the API", SENT)], [RUNS]),
    (_compacts, [("/compact", SENT), ("/compact", SENT)], [WAITS, RUNS]),
    (_compacts, [("Fix it", SENT)], [WAITS]),
    (_clears, [("/clear", EXECUTING)], [FINISHED]),
    (_clears, [("/loop 5m check", EXECUTING), ("/clear", EXECUTING)], [RUNS, FINISHED]),
    (_ends, [("/loop 5m check", EXECUTING)], [FINISHED]),
    (_ends, [("/goal all tests pass", EXECUTING), ("/review", EXECUTING)], [FINISHED, RUNS]),
    (_ends, [("Fix it", EXECUTING)], [RUNS]),
    (_stops, [("/review", EXECUTING)], [FINISHED]),
    (_stops, [("Fix it", EXECUTING)], [RUNS]),
    # After each round comes a Stop; /compact and /clear have their own hooks
    *[(_stops, [(command, EXECUTING)], [RUNS]) for command in ("/loop 5m check", "/goal x", "/compact", "/clear")],
    # The user's own commands that only begin like these
    (_compacts, [("/compact-notes", SENT)], [WAITS]),
    (_clears, [("/clear-cache", EXECUTING)], [RUNS]),
    (_ends, [("/loop-status", EXECUTING)], [RUNS]),
])
async def test_what_ends_a_command(client, db_session, commands, event, sent, state):
    commands(*sent)
    await event(client)
    assert _state(db_session) == state


@pytest.mark.anyio
async def test_the_chat_shows_it(client, db_session, commands):
    commands(("/clear", EXECUTING))
    await _clears(client)
    from display_writer import flush_agent
    flush_agent(AGENT)
    shown = (await client.get(f"/api/agents/{AGENT}/display/sent")).json()["messages"]
    assert {m["content"]: bool(m["completed_at"]) for m in shown if m["role"] == "USER"} == {"/clear": True}
    assert [m["content"] for m in shown if m["role"] == "SYSTEM"] == ["Context cleared. New session."]
    # A made-up id: the new transcript doesn't have the command, so nothing waits for it there.
    assert db_session.get(Message, "m0").jsonl_uuid == "slash-m0"
