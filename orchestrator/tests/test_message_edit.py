"""Change a message that is not sent yet, and find messages again."""

import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

import main
from agent_dispatcher import AgentDispatcher, _build_tmux_claude_map
from models import Agent, AgentStatus, Message, MessageRole, Project
from tests.background import finished, until
from worker_manager import WorkerManager

URL = "/api/agents/aaaa11112222/messages"
TOMORROW = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()


@pytest.fixture()
async def agent(db_session, tmp_path, launches, monkeypatch):
    """An idle agent in a real tmux pane; "claude" is a copy of `cat`, which shows what is typed."""
    monkeypatch.setattr(main.app.state, "agent_dispatcher", AgentDispatcher(MagicMock(spec=WorkerManager)), raising=False)
    monkeypatch.setattr("agent_dispatcher._query_insights_threadsafe", lambda *args: [])
    shutil.copy(shutil.which("cat"), tmp_path / "claude")
    pane = subprocess.run(["tmux", "new-session", "-dP", "-F", "#{pane_id}", "-s", "td-aaaa1111", f"{tmp_path}/claude; true"],
                          check=True, capture_output=True, text=True).stdout.strip()
    await until(lambda: pane in _build_tmux_claude_map())
    db_session.add(Project(name="app", display_name="App", path=str(tmp_path)))
    db_session.flush()
    agent = Agent(id="aaaa11112222", project="app", name="Fix_it", status=AgentStatus.IDLE, tmux_pane=pane)
    db_session.add(agent)
    db_session.commit()
    agent.shows = lambda: subprocess.run(["tmux", "capture-pane", "-p", "-t", pane], capture_output=True, text=True).stdout
    return agent


async def _later(client, content="Deploy it"):
    """A message for tomorrow."""
    return (await client.post(URL, json={"content": content, "scheduled_at": TOMORROW})).json()["id"]


async def _waiting(client):
    entries = (await client.get("/api/agents/aaaa11112222/display/pre-sent")).json()["entries"]
    return [(e["content"], e["status"]) for e in entries]


@pytest.mark.anyio
async def test_send_now(client, db_session, agent):
    """"Sending now" was shown, but an idle agent got the message only after the next one."""
    message = await _later(client)
    answer = await client.put(f"{URL}/{message}", json={"scheduled_at": ""})
    assert (answer.json()["status"], answer.json()["scheduled_at"]) == ("queued", None)
    await until(lambda: "Deploy it" in agent.shows())
    await until(lambda: db_session.query(Message).count())
    assert db_session.query(Message).one().id == message
    assert await _waiting(client) == []


@pytest.mark.anyio
async def test_new_words_for_a_later_message_send_nothing(client, db_session, agent):
    message = await _later(client)
    assert (await client.put(f"{URL}/{message}", json={"content": " Test it "})).json()["content"] == "Test it"
    await client.post("/api/agents/aaaa11112222/wake-sync")
    await finished(lambda coro: "dispatch_pending_message" in coro.__qualname__)
    assert await _waiting(client) == [("Test it", "scheduled")]
    assert "it" not in agent.shows() and db_session.query(Message).count() == 0


@pytest.mark.anyio
@pytest.mark.parametrize("change, detail", [
    ({"scheduled_at": "tomorrow"}, "Invalid scheduled_at format"),
    ({"content": "  "}, "Content cannot be empty"),
    # Typed into the terminal it would end the agent
    ({"content": "/exit"}, "/exit can only be used directly in the terminal"),
])
async def test_refused(client, agent, change, detail):
    """The same as for a new message; the old one stays."""
    message = await _later(client)
    answer = await client.put(f"{URL}/{message}", json=change)
    assert (answer.status_code, answer.json()["detail"]) == (400, detail)
    if change != {"content": "  "}:
        assert (await client.post(URL, json={"content": "x", **change})).json()["detail"] == detail
    assert await _waiting(client) == [("Deploy it", "scheduled")]


# ---- Search ----

@pytest.mark.anyio
@pytest.mark.parametrize("query, found", [
    ("tables", ["The TABLES are fixed"]),
    ("tab*fix", ["The TABLES are fixed"]),
    ("t?bles", ["The TABLES are fixed"]),
    ("fixed*tab", []),
    # % and _ are letters here
    ("0%", ["It is 100% done, really"]), ("is*100%", ["It is 100% done, really"]), ("%d", []), ("e_f", ["the_file"]),
    ("a\\", ["a\\b"]),
    ("**", ["The TABLES are fixed", "It is 100% done, really", "the_file", "a\\b"]),
    # The name of the agent
    ("fix_it", ["The TABLES are fixed", "It is 100% done, really", "the_file", "a\\b"]),
])
async def test_search(client, db_session, agent, query, found):
    for text in ("The TABLES are fixed", "It is 100% done, really", "the_file", "a\\b"):
        db_session.add(Message(agent_id=agent.id, role=MessageRole.AGENT, content=text))
    db_session.commit()
    answer = (await client.get("/api/messages/search", params={"q": query})).json()
    assert sorted(r["content_snippet"] for r in answer["results"]) == sorted(found) and answer["total"] == len(found)


@pytest.mark.anyio
@pytest.mark.parametrize("query", ["needle", "nee*le", "need?e"])
async def test_search_shows_the_words_around(client, db_session, agent, query):
    db_session.add(Message(agent_id=agent.id, role=MessageRole.AGENT, content="a" * 200 + "Needle" + "b" * 200))
    db_session.commit()
    result, = (await client.get("/api/messages/search", params={"q": query, "limit": 999})).json()["results"]
    assert result["content_snippet"] == "..." + "a" * 80 + "Needle" + "b" * 80 + "..."


@pytest.mark.anyio
async def test_search_without_subagents(client, db_session, agent):
    db_session.add(Agent(id="cccc11112222", project="app", name="sub", is_subagent=True, parent_id=agent.id))
    db_session.flush()
    db_session.add_all(Message(agent_id=a, role=MessageRole.AGENT, content="Needle") for a in (agent.id, "cccc11112222"))
    db_session.commit()
    for include, count in (("true", 2), ("false", 1)):
        assert (await client.get("/api/messages/search", params={"q": "needle", "include_subagents": include})).json()["total"] == count
