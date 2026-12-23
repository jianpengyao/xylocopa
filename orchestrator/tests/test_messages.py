"""Tests for message creation, listing, and pagination."""

import json
import pytest

from models import Agent, AgentMode, AgentStatus, Message, MessageRole, MessageStatus, Project
from schemas import MessageOut
from utils import utcnow as _utcnow


# ---- Model tests ----

def test_message_model_defaults(db_session, sample_agent):
    """Message should get sensible defaults."""
    msg = Message(
        agent_id=sample_agent.id,
        role=MessageRole.USER,
        content="Test content",
    )
    db_session.add(msg)
    db_session.commit()
    db_session.refresh(msg)

    assert len(msg.id) == 12
    assert msg.status == MessageStatus.COMPLETED
    assert msg.created_at is not None
    assert msg.source is None
    assert msg.meta_json is None


def test_message_role_enum_values():
    """MessageRole should have USER, AGENT, SYSTEM."""
    expected = {"USER", "AGENT", "SYSTEM"}
    actual = {r.value for r in MessageRole}
    assert actual == expected


def test_message_status_enum_values():
    """MessageStatus should have all expected values."""
    expected = {"SENT", "EXECUTING", "COMPLETED", "FAILED", "CANCELLED"}
    actual = {s.value for s in MessageStatus}
    assert actual == expected


def test_message_metadata_json_parsing():
    """MessageOut schema should parse JSON string from meta_json."""
    msg = Message(
        id="testmsg12345",
        agent_id="aaaa11112222",
        role=MessageRole.AGENT,
        content="Response",
        status=MessageStatus.COMPLETED,
        meta_json=json.dumps({"key": "value", "count": 42}),
        created_at=_utcnow(),
    )
    out = MessageOut.model_validate(msg, from_attributes=True)
    assert out.metadata == {"key": "value", "count": 42}


def test_message_metadata_none():
    """MessageOut should handle None meta_json gracefully."""
    msg = Message(
        id="testmsg00000",
        agent_id="aaaa11112222",
        role=MessageRole.USER,
        content="Hello",
        status=MessageStatus.COMPLETED,
        meta_json=None,
        created_at=_utcnow(),
    )
    out = MessageOut.model_validate(msg, from_attributes=True)
    assert out.metadata is None


def test_message_metadata_invalid_json():
    """MessageOut should return None for unparseable meta_json."""
    msg = Message(
        id="testmsg99999",
        agent_id="aaaa11112222",
        role=MessageRole.USER,
        content="Hello",
        status=MessageStatus.COMPLETED,
        meta_json="not valid json {{{",
        created_at=_utcnow(),
    )
    out = MessageOut.model_validate(msg, from_attributes=True)
    assert out.metadata is None


# ---- Endpoint tests ----

@pytest.mark.anyio
@pytest.mark.parametrize("part", ["sent", "pre-sent"])
async def test_display_of_an_unknown_agent(client, part):
    resp = await client.get(f"/api/agents/nonexistent1/display/{part}")
    assert resp.status_code == 404


@pytest.mark.anyio
async def test_display_of_an_agent_without_messages(client, sample_agent):
    resp = await client.get(f"/api/agents/{sample_agent.id}/display/sent")
    assert resp.status_code == 200
    assert resp.json() == {"messages": [], "next_offset": 0, "has_earlier": False, "has_later": False}
    resp = await client.get(f"/api/agents/{sample_agent.id}/display/pre-sent")
    assert resp.json() == {"entries": []}


@pytest.mark.anyio
async def test_message_search_too_short(client):
    """Message search with query < 2 chars should return 400."""
    resp = await client.get("/api/messages/search?q=x")
    assert resp.status_code == 400


@pytest.mark.anyio
async def test_message_search_no_results(client):
    """Message search with no matching content should return empty."""
    resp = await client.get("/api/messages/search?q=zzz_nonexistent_query")
    assert resp.status_code == 200
    data = resp.json()
    assert data["results"] == []
    assert data["total"] == 0


@pytest.mark.anyio
async def test_send_message_idle_tmux_pane_missing_falls_back_to_pending(
    client, db_engine, monkeypatch
):
    """IDLE agent with stale pane should queue message instead of 400."""
    from sqlalchemy.orm import sessionmaker
    Session = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)
    db = Session()
    db.add(Project(name="sync-proj", display_name="SP", path="/tmp/sp"))
    db.flush()
    db.add(Agent(
        id="syncmsg11111",
        project="sync-proj",
        name="Sync Agent",
        status=AgentStatus.IDLE,
        cli_sync=True,
        tmux_pane="%999",
        session_id="sess-abc",
    ))
    db.commit()
    db.close()

    monkeypatch.setattr("agent_dispatcher.verify_tmux_pane", lambda _pane: False)
    monkeypatch.setattr(
        "agent_dispatcher._detect_tmux_pane_for_session",
        lambda _sid, _path: None,
    )
    def _unexpected_send(_pane: str, _text: str) -> bool:
        raise AssertionError("should not send via tmux")

    monkeypatch.setattr("agent_dispatcher.send_tmux_message", _unexpected_send)

    resp = await client.post(
        "/api/agents/syncmsg11111/messages",
        json={"content": "hello from web"},
    )
    assert resp.status_code == 201
    payload = resp.json()
    # Pre-sent messages live in the display file with lowercase "queued"
    # status; no DB row is created until promote_to_sent.
    assert payload["status"] == "queued"

    db = Session()
    agent = db.get(Agent, "syncmsg11111")
    assert agent.tmux_pane is None
    msg = db.get(Message, payload["id"])
    assert msg is None  # pre_sent: no DB row
    db.close()


@pytest.mark.anyio
async def test_send_message_idle_tmux_recovers_the_pane(
    client, db_engine, monkeypatch
):
    """A stale pane is replaced by the one the session runs in. The dispatcher sends."""
    from sqlalchemy.orm import sessionmaker
    Session = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)
    db = Session()
    db.add(Project(name="sync-proj2", display_name="SP2", path="/tmp/sp2"))
    db.flush()
    db.add(Agent(
        id="syncmsg22222",
        project="sync-proj2",
        name="Sync Agent 2",
        status=AgentStatus.IDLE,
        cli_sync=True,
        tmux_pane="%111",
        session_id="sess-def",
    ))
    db.commit()
    db.close()

    sent = []

    def _verify(pane: str) -> bool:
        return pane == "%222"

    monkeypatch.setattr("agent_dispatcher.verify_tmux_pane", _verify)
    monkeypatch.setattr(
        "agent_dispatcher._detect_tmux_pane_for_session",
        lambda _sid, _path: "%222",
    )
    monkeypatch.setattr("agent_dispatcher.send_tmux_message", lambda *args: sent.append(args))

    resp = await client.post(
        "/api/agents/syncmsg22222/messages",
        json={"content": "recover and send"},
    )
    assert resp.status_code == 201
    assert resp.json()["status"] == "queued" and sent == []

    db = Session()
    agent = db.get(Agent, "syncmsg22222")
    assert agent.tmux_pane == "%222"
    db.close()
