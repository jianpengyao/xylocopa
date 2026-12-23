"""A session from the terminal becomes an agent: its chat is there, once, and goes on."""

import asyncio
import json
import os
from unittest.mock import MagicMock

import pytest

import main
import session_cache
from agent_dispatcher import AgentDispatcher
from models import Agent, AgentStatus, Message, Project
from tests.background import until

SID = "22222222-2222-4222-8222-222222222222"


def _turn(n, question, answer):
    """The entries of one turn."""
    def entry(kind, uid, **fields):
        return {"type": kind, "uuid": f"{uid}{n}", "sessionId": SID, "timestamp": f"2026-12-22T08:{n:02d}:00.000Z", **fields}
    return [
        entry("user", "u", message={"role": "user", "content": question}),
        entry("assistant", "a", message={"id": f"m{n}", "model": "claude-opus-4-7",
                                         "content": [{"type": "text", "text": answer}]}),
        entry("system", "s", subtype="stop_hook_summary"),
    ]


@pytest.fixture()
async def dispatcher(db_session, tmp_path, launches, monkeypatch):
    monkeypatch.setattr("websocket.emit_context_usage", lambda agent_id: asyncio.sleep(0))
    monkeypatch.setattr(main.app.state, "permission_manager", None, raising=False)
    db_session.add(Project(name="app", display_name="App", path=str(tmp_path / "app")))
    db_session.commit()
    d = AgentDispatcher(MagicMock())
    monkeypatch.setattr(main.app.state, "agent_dispatcher", d, raising=False)
    yield d
    tasks = list(d._sync_tasks.values())
    for agent_id in list(d._sync_tasks):
        d._cancel_sync_task(agent_id)
    await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.anyio
@pytest.mark.parametrize("worktree", [None, "fix"])
async def test_the_chat_of_a_session_from_the_terminal(client, db_session, dispatcher, tmp_path, worktree):
    cwd = tmp_path / "app" / ".claude" / "worktrees" / worktree if worktree else tmp_path / "app"
    cwd.mkdir(parents=True)
    path = os.path.join(session_cache.session_source_dir(str(cwd)), f"{SID}.jsonl")
    os.makedirs(os.path.dirname(path))

    def write(*entries):
        with open(path, "a") as f:
            f.writelines(json.dumps(entry) + "\n" for entry in entries)

    write(*_turn(1, "do it", "DONE"), *_turn(2, "and this", "THAT, TOO"))
    answer = await client.post("/api/agents", json={
        "project": "app", "prompt": "Session from the terminal", "resume_session_id": SID, "sync_session": True})
    assert answer.status_code == 201, answer.text
    agent_id = answer.json()["id"]

    async def chat():
        """What the page shows."""
        shown = await client.get(f"/api/agents/{agent_id}/display/sent")
        lines = shown.json()["messages"]
        return [m["content"] for m in lines if m["role"] in ("USER", "AGENT")]

    before = ["do it", "DONE", "and this", "THAT, TOO"]
    await until(lambda: agent_id in dispatcher._sync_contexts and dispatcher._sync_contexts[agent_id].last_offset)
    assert await chat() == before
    agent = db_session.get(Agent, agent_id)
    assert (agent.worktree, agent.model, agent.status) == (worktree, "claude-opus-4-7", AgentStatus.IDLE)
    assert agent.last_message_preview == "THAT, TOO"

    write(*_turn(3, "one more", "FINE"))
    dispatcher.wake_sync(agent_id)
    await until(lambda: db_session.query(Message).filter(Message.content == "FINE").count())
    await until(lambda: dispatcher._sync_contexts[agent_id].last_offset == os.path.getsize(path))
    assert await chat() == [*before, "one more", "FINE"]
