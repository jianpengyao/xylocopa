"""Comprehensive tests for the Messages API endpoints.

Covers: send, read, delete, update, and search.
"""

import json
from datetime import timedelta

import pytest

from models import Agent, AgentMode, AgentStatus, Message, MessageRole, MessageStatus, Project
from utils import utcnow as _utcnow


def _make_session(db_engine):
    """Helper to create a DB session from an engine."""
    from sqlalchemy.orm import sessionmaker
    Session = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)
    return Session()


def _seed_agent(db, *, agent_id, project_name="test-proj", status=AgentStatus.IDLE):
    """Insert a project + agent pair and return the agent id."""
    existing = db.get(Project, project_name)
    if not existing:
        db.add(Project(name=project_name, display_name=project_name.title(), path=f"/tmp/{project_name}"))
        db.flush()
    db.add(Agent(
        id=agent_id,
        project=project_name,
        name=f"Agent {agent_id[:6]}",
        mode=AgentMode.AUTO,
        status=status,
        model="claude-opus-4-7",
    ))
    db.commit()
    return agent_id


async def _queue(client, agent_id, content="Hello", **more):
    """Send a message to an agent and return its id. It stays queued: no dispatcher runs."""
    resp = await client.post(f"/api/agents/{agent_id}/messages", json={"content": content, **more})
    assert resp.status_code == 201
    return resp.json()["id"]


async def _waiting(client, agent_id):
    """The messages that are not sent yet, by id."""
    resp = await client.get(f"/api/agents/{agent_id}/display/pre-sent")
    return {entry["id"]: entry for entry in resp.json()["entries"]}


@pytest.fixture(autouse=True)
def _display_files(tmp_path, monkeypatch):
    """The chats' display files of a test go into its own folder."""
    import display_writer
    monkeypatch.setattr(display_writer, "DISPLAY_DIR", str(tmp_path))
    monkeypatch.setattr("routers.agents.DISPLAY_DIR", str(tmp_path))
    yield tmp_path
    with display_writer._pre_sent_lock:
        display_writer._pre_sent_index.clear()
        display_writer._pre_sent_index_ready.clear()


# ===========================================================================
# Send message tests
# ===========================================================================

@pytest.mark.anyio
async def test_send_message_to_idle_agent(client, db_engine):
    """POST /api/agents/{id}/messages to an IDLE agent returns 201; the message is queued."""
    db = _make_session(db_engine)
    _seed_agent(db, agent_id="idle11112222", status=AgentStatus.IDLE)
    db.close()

    resp = await client.post(
        "/api/agents/idle11112222/messages",
        json={"content": "Hello idle agent"},
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["status"] == "queued"
    assert data["content"] == "Hello idle agent"
    assert data["agent_id"] == "idle11112222"
    assert data["role"] == "USER"
    assert data["source"] == "web"

    # It waits outside the database: the row is created when it goes to tmux.
    db = _make_session(db_engine)
    assert db.get(Message, data["id"]) is None
    db.close()
    assert (await _waiting(client, "idle11112222"))[data["id"]]["content"] == "Hello idle agent"


@pytest.mark.anyio
async def test_a_message_sent_again_with_its_id_is_the_same_one(client, db_engine):
    """The answer to the first request was lost, so the browser sends it again,
    maybe only after the agent got it."""
    db = _make_session(db_engine)
    _seed_agent(db, agent_id="twic11112222")
    _seed_agent(db, agent_id="othr11112222")
    for _ in range(2):
        assert await _queue(client, "twic11112222", "deploy", id="0123456789ab") == "0123456789ab"
    assert list(await _waiting(client, "twic11112222")) == ["0123456789ab"]

    db.add(Message(id="ba9876543210", agent_id="twic11112222", role=MessageRole.USER, content="deploy",
                   status=MessageStatus.COMPLETED))
    db.commit()
    assert await _queue(client, "twic11112222", "deploy", id="ba9876543210") == "ba9876543210"
    assert list(await _waiting(client, "twic11112222")) == ["0123456789ab"]

    resp = await client.post("/api/agents/twic11112222/messages", json={"content": "x", "id": "../../etc"})
    assert resp.status_code == 422


@pytest.mark.anyio
async def test_send_message_to_stopped_agent(client, db_engine):
    """POST to a STOPPED agent returns 400."""
    db = _make_session(db_engine)
    _seed_agent(db, agent_id="stop11112222", status=AgentStatus.STOPPED)
    db.close()

    resp = await client.post(
        "/api/agents/stop11112222/messages",
        json={"content": "Hello stopped agent"},
    )
    assert resp.status_code == 400
    assert "stopped" in resp.json()["detail"].lower()


@pytest.mark.anyio
async def test_send_message_empty_content(client, db_engine):
    """POST with empty content should return 422 validation error (min_length=1)."""
    db = _make_session(db_engine)
    _seed_agent(db, agent_id="empt11112222", status=AgentStatus.IDLE)
    db.close()

    resp = await client.post(
        "/api/agents/empt11112222/messages",
        json={"content": ""},
    )
    assert resp.status_code == 422


@pytest.mark.anyio
async def test_send_message_agent_not_found(client):
    """POST to a non-existent agent returns 404."""
    resp = await client.post(
        "/api/agents/nope11112222/messages",
        json={"content": "Hello?"},
    )
    assert resp.status_code == 404


@pytest.mark.anyio
async def test_send_message_with_queue_flag(client, db_engine):
    """POST with queue=true should queue message as PENDING."""
    db = _make_session(db_engine)
    _seed_agent(db, agent_id="queu11112222", status=AgentStatus.IDLE)
    db.close()

    resp = await client.post(
        "/api/agents/queu11112222/messages",
        json={"content": "Queued message", "queue": True},
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["status"] == "queued"
    assert data["content"] == "Queued message"


@pytest.mark.anyio
async def test_send_message_with_scheduled_at(client, db_engine):
    """POST with scheduled_at should persist that timestamp on the message."""
    db = _make_session(db_engine)
    _seed_agent(db, agent_id="sched1112222", status=AgentStatus.IDLE)
    db.close()

    future = (_utcnow() + timedelta(hours=1)).isoformat()
    resp = await client.post(
        "/api/agents/sched1112222/messages",
        json={"content": "Scheduled msg", "scheduled_at": future},
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["scheduled_at"] is not None
    assert data["status"] == "scheduled"


# ===========================================================================
# Read messages: the display file, by byte offset
# ===========================================================================

def _write_display(folder, agent_id, count=10):
    """`count` lines of the same length. Returns that length."""
    lines = [json.dumps({
        "id": f"message{i:05}", "seq": i, "role": "USER", "content": f"Message {i:05} " + "x" * 1000,
        "source": "web", "status": "sent", "created_at": "2026-04-24T00:00:00+00:00",
    }) + "\n" for i in range(count)]
    (folder / f"{agent_id}.jsonl").write_text("".join(lines))
    return len(lines[0])


async def _sent(client, agent_id, **params):
    """(numbers of the messages, the rest of the answer)"""
    resp = await client.get(f"/api/agents/{agent_id}/display/sent", params=params)
    assert resp.status_code == 200
    data = resp.json()
    return [int(m["id"][-5:]) for m in data.pop("messages")], data


@pytest.mark.anyio
async def test_display_last_part_first_then_what_is_new(client, sample_agent, _display_files):
    line = _write_display(_display_files, sample_agent.id)
    numbers, rest = await _sent(client, sample_agent.id, tail_bytes=3 * line + 10)
    assert numbers == [7, 8, 9]  # the cut line is left out
    assert rest == {"next_offset": 10 * line, "has_earlier": True, "has_later": False}

    assert (await _sent(client, sample_agent.id, offset=10 * line))[0] == []
    _write_display(_display_files, sample_agent.id, 12)
    numbers, rest = await _sent(client, sample_agent.id, offset=10 * line)
    assert numbers == [10, 11]
    assert rest["next_offset"] == (_display_files / f"{sample_agent.id}.jsonl").stat().st_size


@pytest.mark.anyio
async def test_display_whole_file(client, sample_agent, _display_files):
    line = _write_display(_display_files, sample_agent.id, 3)
    whole = [0, 1, 2], {"next_offset": 3 * line, "has_earlier": False, "has_later": False}
    assert await _sent(client, sample_agent.id) == whole
    assert await _sent(client, sample_agent.id, tail_bytes=10**6) == whole


@pytest.mark.anyio
async def test_display_around_a_message(client, sample_agent, _display_files):
    """Opened from the search or a bookmark."""
    line = _write_display(_display_files, sample_agent.id)
    numbers, rest = await _sent(client, sample_agent.id, focus_id="message00005", tail_bytes=2 * line)
    assert 5 in numbers and numbers == list(range(numbers[0], numbers[-1] + 1)) and len(numbers) < 5
    assert rest["has_earlier"] and rest["has_later"]
    assert rest["next_offset"] == (numbers[-1] + 1) * line

    end = await _sent(client, sample_agent.id, tail_bytes=2 * line)
    assert await _sent(client, sample_agent.id, focus_id="unknown", tail_bytes=2 * line) == end


@pytest.mark.anyio
async def test_display_last_line_of_a_message_counts(client, sample_agent, _display_files):
    _write_display(_display_files, sample_agent.id, 3)
    entry = {"role": "AGENT", "content": "new", "created_at": "2026-04-24T00:00:00+00:00"}
    with open(_display_files / f"{sample_agent.id}.jsonl", "a") as f:
        f.write(json.dumps({"id": "message00001", "seq": 1, "_replace": True, **entry}) + "\n")
        f.write(json.dumps({"id": "message00002", "_deleted": True}) + "\n")
        f.write('{"id": "half a li\n')
        f.write(json.dumps({"id": "message00009", "seq": -1, **entry}) + "\n")
    resp = await client.get(f"/api/agents/{sample_agent.id}/display/sent")
    assert [(m["id"], m["content"][:3]) for m in resp.json()["messages"]] == [
        ("message00009", "new"), ("message00000", "Mes"), ("message00001", "new"),
    ]


@pytest.mark.anyio
async def test_reading_the_chat_does_not_reset_unread(client, db_session, sample_agent, _display_files):
    """Only PUT /read does: the app also polls chats that nobody looks at."""
    _write_display(_display_files, sample_agent.id)
    sample_agent.unread_count = 3
    db_session.commit()
    await _sent(client, sample_agent.id, tail_bytes=100_000)
    db_session.refresh(sample_agent)
    assert sample_agent.unread_count == 3


# ===========================================================================
# Delete and cancel message tests
# ===========================================================================

@pytest.mark.anyio
@pytest.mark.parametrize("before", ["queued", "scheduled", "cancelled"])
async def test_delete_message_that_was_not_sent(client, sample_agent, before):
    """DELETE removes the bubble, whatever it was waiting for."""
    when = {"scheduled_at": "2030-01-01T00:00:00Z"} if before == "scheduled" else {}
    msg_id = await _queue(client, sample_agent.id, **when)
    if before == "cancelled":
        await client.post(f"/api/agents/{sample_agent.id}/messages/{msg_id}/cancel")
    assert (await _waiting(client, sample_agent.id))[msg_id]["status"] == before

    resp = await client.delete(f"/api/agents/{sample_agent.id}/messages/{msg_id}")
    assert (resp.status_code, resp.json()) == (200, {"detail": "deleted"})
    assert await _waiting(client, sample_agent.id) == {}
    assert (await client.delete(f"/api/agents/{sample_agent.id}/messages/{msg_id}")).status_code == 404


@pytest.mark.anyio
async def test_cancelled_message_stays_visible(client, sample_agent):
    msg_id = await _queue(client, sample_agent.id)
    url = f"/api/agents/{sample_agent.id}/messages/{msg_id}/cancel"
    assert (await client.post(url)).json() == {"detail": "cancelled"}
    assert (await _waiting(client, sample_agent.id))[msg_id]["status"] == "cancelled"
    assert (await client.post(url)).status_code == 400
    assert (await client.post(url.replace(msg_id, "unknown"))).status_code == 404


@pytest.mark.anyio
async def test_delete_completed_message_rejected(client, db_engine):
    """DELETE a non-PENDING (COMPLETED) message returns 400."""
    db = _make_session(db_engine)
    _seed_agent(db, agent_id="delc11112222", project_name="delc-proj")
    msg = Message(
        agent_id="delc11112222",
        role=MessageRole.USER,
        content="Already done",
        status=MessageStatus.COMPLETED,
    )
    db.add(msg)
    db.commit()
    db.refresh(msg)
    msg_id = msg.id
    db.close()

    resp = await client.delete(f"/api/agents/delc11112222/messages/{msg_id}")
    assert resp.status_code == 400
    assert "haven't gone out" in resp.json()["detail"]


@pytest.mark.anyio
async def test_delete_message_not_found(client, db_engine):
    """DELETE a non-existent message returns 404."""
    db = _make_session(db_engine)
    _seed_agent(db, agent_id="deln11112222", project_name="deln-proj")
    db.close()

    resp = await client.delete("/api/agents/deln11112222/messages/nonexistent99")
    assert resp.status_code == 404


@pytest.mark.anyio
async def test_delete_message_wrong_agent(client, db_engine):
    """DELETE where the message belongs to a different agent returns 404."""
    db = _make_session(db_engine)
    _seed_agent(db, agent_id="delw11112222", project_name="delw-proj")
    _seed_agent(db, agent_id="delw22222222", project_name="delw-proj")
    msg = Message(
        agent_id="delw11112222",
        role=MessageRole.USER,
        content="Belongs to agent1",
        status=MessageStatus.SENT,
    )
    db.add(msg)
    db.commit()
    db.refresh(msg)
    msg_id = msg.id
    db.close()

    # Try to delete via agent2
    resp = await client.delete(f"/api/agents/delw22222222/messages/{msg_id}")
    assert resp.status_code == 404


# ===========================================================================
# Update message tests
# ===========================================================================

@pytest.mark.anyio
async def test_update_queued_message_content(client, sample_agent):
    msg_id = await _queue(client, sample_agent.id, "Original content")
    resp = await client.put(
        f"/api/agents/{sample_agent.id}/messages/{msg_id}", json={"content": "  Updated content\n"})
    assert resp.status_code == 200
    assert (resp.json()["id"], resp.json()["content"]) == (msg_id, "Updated content")
    assert (await _waiting(client, sample_agent.id))[msg_id]["content"] == "Updated content"


@pytest.mark.anyio
async def test_update_when_a_message_is_sent(client, sample_agent):
    """A time makes it a scheduled message, and an empty time a queued one again."""
    msg_id = await _queue(client, sample_agent.id)
    url = f"/api/agents/{sample_agent.id}/messages/{msg_id}"
    for time, status in (("2030-01-01T00:00:00Z", "scheduled"), ("", "queued")):
        resp = await client.put(url, json={"scheduled_at": time})
        assert (resp.status_code, resp.json()["status"]) == (200, status)
        entry = (await _waiting(client, sample_agent.id))[msg_id]
        assert entry["status"] == status and bool(entry["scheduled_at"]) == bool(time)
    resp = await client.put(url, json={"scheduled_at": "tomorrow"})
    assert (resp.status_code, resp.json()["detail"]) == (400, "Invalid scheduled_at format")


@pytest.mark.anyio
async def test_update_completed_message_rejected(client, db_engine):
    """PUT on a COMPLETED message returns 400."""
    db = _make_session(db_engine)
    _seed_agent(db, agent_id="updc11112222", project_name="updc-proj")
    msg = Message(
        agent_id="updc11112222",
        role=MessageRole.USER,
        content="Done message",
        status=MessageStatus.COMPLETED,
    )
    db.add(msg)
    db.commit()
    db.refresh(msg)
    msg_id = msg.id
    db.close()

    resp = await client.put(
        f"/api/agents/updc11112222/messages/{msg_id}",
        json={"content": "Trying to update"},
    )
    assert resp.status_code == 400
    assert "can't be changed" in resp.json()["detail"]


@pytest.mark.anyio
async def test_update_message_empty_content(client, sample_agent):
    """PUT with empty content (whitespace-only) returns 400."""
    msg_id = await _queue(client, sample_agent.id, "Some content")
    resp = await client.put(f"/api/agents/{sample_agent.id}/messages/{msg_id}", json={"content": "   "})
    assert resp.status_code == 400
    assert "empty" in resp.json()["detail"].lower()
    assert (await _waiting(client, sample_agent.id))[msg_id]["content"] == "Some content"


# ===========================================================================
# Search tests
# ===========================================================================

@pytest.mark.anyio
async def test_message_search_with_results(client, db_engine):
    """Search should find messages matching the query string."""
    db = _make_session(db_engine)
    _seed_agent(db, agent_id="srch11112222", project_name="search-proj")
    db.add(Message(
        agent_id="srch11112222",
        role=MessageRole.USER,
        content="The quick brown fox jumps over the lazy dog",
        status=MessageStatus.COMPLETED,
        created_at=_utcnow(),
    ))
    db.add(Message(
        agent_id="srch11112222",
        role=MessageRole.AGENT,
        content="Another message without the keyword",
        status=MessageStatus.COMPLETED,
        created_at=_utcnow() + timedelta(seconds=1),
    ))
    db.add(Message(
        agent_id="srch11112222",
        role=MessageRole.USER,
        content="The brown fox strikes again",
        status=MessageStatus.COMPLETED,
        created_at=_utcnow() + timedelta(seconds=2),
    ))
    db.commit()
    db.close()

    resp = await client.get("/api/messages/search?q=brown fox")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 2
    assert len(data["results"]) == 2
    # Both results should contain the search term in the snippet
    for result in data["results"]:
        assert "brown fox" in result["content_snippet"].lower()


@pytest.mark.anyio
async def test_message_search_filter_by_project(client, db_engine):
    """Search with project= param should only return messages from that project."""
    db = _make_session(db_engine)
    _seed_agent(db, agent_id="srchp1112222", project_name="alpha-proj")
    _seed_agent(db, agent_id="srchp2222222", project_name="beta-proj")
    db.add(Message(
        agent_id="srchp1112222",
        role=MessageRole.USER,
        content="Unique zebra content in alpha",
        status=MessageStatus.COMPLETED,
        created_at=_utcnow(),
    ))
    db.add(Message(
        agent_id="srchp2222222",
        role=MessageRole.USER,
        content="Unique zebra content in beta",
        status=MessageStatus.COMPLETED,
        created_at=_utcnow() + timedelta(seconds=1),
    ))
    db.commit()
    db.close()

    resp = await client.get("/api/messages/search?q=zebra&project=alpha-proj")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 1
    assert data["results"][0]["project"] == "alpha-proj"


@pytest.mark.anyio
async def test_message_search_filter_by_role(client, db_engine):
    """Search with role= param should only return messages of that role."""
    db = _make_session(db_engine)
    _seed_agent(db, agent_id="srchr1112222", project_name="role-proj")
    db.add(Message(
        agent_id="srchr1112222",
        role=MessageRole.USER,
        content="Unique giraffe from user",
        status=MessageStatus.COMPLETED,
        created_at=_utcnow(),
    ))
    db.add(Message(
        agent_id="srchr1112222",
        role=MessageRole.AGENT,
        content="Unique giraffe from agent",
        status=MessageStatus.COMPLETED,
        created_at=_utcnow() + timedelta(seconds=1),
    ))
    db.commit()
    db.close()

    resp = await client.get("/api/messages/search?q=giraffe&role=USER")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 1
    assert data["results"][0]["role"] == "USER"
