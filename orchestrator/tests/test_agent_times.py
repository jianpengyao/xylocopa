"""The times of an agent, as the web app gets them on its different ways."""

from datetime import datetime, timedelta, timezone

import pytest

import websocket


@pytest.mark.anyio
async def test_every_way_tells_the_same_moment(client, db_session, sample_agent, monkeypatch):
    """A browser takes a time without a zone for its own local time. So the time
    until which an agent is set aside, and the order of the unread chats, were
    wrong by the user's distance from UTC once an update had come in."""
    last = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    sample_agent.last_message_at, sample_agent.deferred_to = last, last + timedelta(days=1)
    sample_agent.unread_count = 1
    db_session.commit()
    sent = {}

    async def broadcast(event, data):
        sent[event] = data

    monkeypatch.setattr(websocket.ws_manager, "broadcast", broadcast)
    await websocket.emit_agent_update(sample_agent.id, "IDLE", sample_agent.project)
    update = sent["agent_update"]
    unread = (await client.get("/api/agents/unread-list")).json()["agents"][0]
    record = (await client.get(f"/api/agents/{sample_agent.id}")).json()

    for told in (update, unread, record):
        assert datetime.fromisoformat(told["last_message_at"]) == last
    for told in (update, record):
        assert datetime.fromisoformat(told["deferred_to"]) == last + timedelta(days=1)
