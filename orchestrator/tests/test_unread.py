"""The button that jumps from one unread agent to the next."""

from datetime import datetime, timezone

import pytest

from models import Agent, Project


@pytest.mark.anyio
async def test_the_one_that_waits_longest_comes_first(client, db_session):
    db_session.add(Project(name="app", display_name="App", path="/srv/app"))
    db_session.flush()
    for agent, minute, unread, subagent in [
            ("newest", 9, 2, False), ("never", None, 1, False), ("read", 1, 0, False), ("sub", 0, 3, True), ("oldest", 5, 1, False)]:
        db_session.add(Agent(id=agent, project="app", name=agent, unread_count=unread, is_subagent=subagent,
                             last_message_at=None if minute is None else datetime(2026, 1, 1, 0, minute, tzinfo=timezone.utc)))
    db_session.commit()

    async def unread():
        return [a["id"] for a in (await client.get("/api/agents/unread-list")).json()["agents"]]

    assert await unread() == ["oldest", "newest", "never"]
    await client.put("/api/agents/oldest/read")
    assert await unread() == ["newest", "never"]
    await client.put("/api/agents/read-all")
    assert await unread() == []
