"""What the web UI types into an agent's terminal for a plan, a permission or
"interrupt", and how it wakes agents."""

import asyncio
import json
import subprocess
from unittest.mock import AsyncMock, MagicMock

import pytest

import main
from agent_dispatcher import AgentDispatcher, capture_tmux_pane
from models import Agent, AgentStatus, Message, MessageRole, Project
from permissions import PermissionManager
from tests.background import until
from worker_manager import WorkerManager

URL = "/api/agents/aaaa11112222"
DOWN, ENTER, INTERRUPT, CLEAR = "^[[B", "^M", "^C", "^U"


@pytest.fixture()
async def agent(db_session, tmp_path, launches, monkeypatch):
    """An agent that asks something, in a real tmux pane that shows the keys it gets."""
    ad = AgentDispatcher(MagicMock(spec=WorkerManager))
    ad.dispatch_pending_message = AsyncMock()
    monkeypatch.setattr(main.app.state, "agent_dispatcher", ad, raising=False)
    monkeypatch.setattr(main.app.state, "permission_manager", PermissionManager(), raising=False)
    monkeypatch.setattr("routers.agents._last_escape", {})
    pane = subprocess.run(["tmux", "new-session", "-dP", "-F", "#{pane_id}", "-s", "td-aaaa1111",
                           "stty raw -echo; echo ready; exec cat -v"],
                          check=True, capture_output=True, text=True).stdout.strip()
    await until(lambda: "ready" in (capture_tmux_pane(pane) or ""))
    db_session.add(Project(name="app", display_name="App", path=str(tmp_path)))
    db_session.flush()
    agent = Agent(id="aaaa11112222", project="app", name="a", status=AgentStatus.EXECUTING, tmux_pane=pane)
    db_session.add(agent)
    db_session.commit()
    agent.dispatcher = ad
    return agent


def _card(db, kind, **fields):
    item = {"type": kind, "tool_use_id": "toolu_1", "answer": None, **fields}
    db.add(Message(id="card", agent_id="aaaa11112222", role=MessageRole.AGENT, content="", tool_use_id="toolu_1",
                   meta_json=json.dumps({"interactive": [item]})))
    db.commit()


def _shown(db):
    db.expire_all()
    return json.loads(db.get(Message, "card").meta_json)["interactive"][0]


def _keys(pane):
    return capture_tmux_pane(pane).replace("ready", "").replace("\n", "").strip()


def _answer(client, kind, **choice):
    return client.post(f"{URL}/answer", json={"tool_use_id": "toolu_1", "type": kind, **choice})


PLAN, PERMISSION = "exit_plan_mode", "permission_prompt"


@pytest.mark.anyio
@pytest.mark.parametrize("kind, choice, keys, index", [
    (PLAN, {"selected_index": 0}, ENTER, 0),
    (PLAN, {"selected_index": 2}, DOWN * 2 + ENTER, 2),
    (PLAN, {"approved": True}, ENTER, 0),
    # Never the first option, which lets the agent do everything
    (PLAN, {"approved": False}, DOWN + ENTER, 1),
    (PERMISSION, {"selected_index": 0}, ENTER, 0),
    (PERMISSION, {"selected_index": 2}, DOWN * 2 + ENTER, 2),
])
async def test_answer(client, db_session, agent, kind, choice, keys, index):
    _card(db_session, kind)
    reply = (await _answer(client, kind, **choice)).json()
    assert (reply["detail"], reply["keys_sent"], reply["auto_approved"]) == ("ok", index + 1, False)
    await until(lambda: _keys(agent.tmux_pane) == keys)
    assert _shown(db_session)["selected_index"] == index and _shown(db_session)["answer"]

    # A second tap would choose something in what the agent shows next
    assert (await _answer(client, kind, **choice)).status_code == 409
    assert _keys(agent.tmux_pane) == keys


@pytest.mark.anyio
@pytest.mark.parametrize("kind", [PLAN, PERMISSION])
async def test_answer_without_a_terminal(client, db_session, agent, kind):
    """Nothing waits for the answer; the card shows it."""
    agent.tmux_pane = None
    _card(db_session, kind)
    reply = (await _answer(client, kind, selected_index=1)).json()
    assert (reply["keys_sent"], reply["auto_approved"]) == (0, True)
    assert _shown(db_session)["selected_index"] == 1


@pytest.mark.anyio
@pytest.mark.parametrize("change, kind, choice, code, detail", [
    ({}, PLAN, {}, 400, "selected_index or approved required"),
    ({}, PLAN, {"selected_index": 21}, 400, "too large"),
    ({}, PERMISSION, {}, 400, "selected_index required"),
    ({}, PERMISSION, {"selected_index": -1}, 400, "selected_index required"),
    ({}, PERMISSION, {"selected_index": 21}, 400, "too large"),
    ({}, "ask_user_question", {}, 400, "selected_index required"),
    ({}, "ask_user_question", {"selected_index": 21}, 400, "too large"),
    ({}, "other", {"selected_index": 0}, 400, "Unknown type"),
    ({"status": AgentStatus.STOPPED}, PLAN, {"selected_index": 0}, 400, "isn't running"),
    ({"tmux_pane": "%987654"}, PLAN, {"selected_index": 0}, 400, "terminal is gone"),
])
async def test_no_answer(client, db_session, agent, change, kind, choice, code, detail):
    pane = agent.tmux_pane
    for column, value in change.items():
        setattr(agent, column, value)
    _card(db_session, kind)
    reply = await _answer(client, kind, **choice)
    assert reply.status_code == code and detail in reply.json()["detail"]
    assert _shown(db_session)["answer"] is None and _keys(pane) == ""


@pytest.mark.anyio
@pytest.mark.parametrize("kind", [PLAN, PERMISSION])
async def test_keys_that_do_not_arrive(client, db_session, agent, monkeypatch, kind):
    """The card stays open, so the user can tap again."""
    _card(db_session, kind)
    monkeypatch.setattr("agent_dispatcher.send_tmux_keys", lambda *args: False)
    assert (await _answer(client, kind, selected_index=0)).status_code == 500
    assert _shown(db_session)["answer"] is None


@pytest.mark.anyio
async def test_interrupt(client, db_session, agent):
    """The agent stops, its card is over, and the next message goes out."""
    _card(db_session, "ask_user_question", questions=[])
    assert (await client.post(f"{URL}/escape")).status_code == 200
    await until(lambda: _keys(agent.tmux_pane) == INTERRUPT + CLEAR)
    assert _shown(db_session)["answer"].startswith("The user doesn't want to proceed")
    db_session.refresh(agent)
    assert agent.status == AgentStatus.IDLE
    agent.dispatcher.dispatch_pending_message.assert_called_once_with("aaaa11112222", delay=0)

    # Twice in a row it would end Claude Code
    assert (await client.post(f"{URL}/escape")).status_code == 429
    assert _keys(agent.tmux_pane) == INTERRUPT + CLEAR


@pytest.mark.anyio
@pytest.mark.parametrize("pane, detail", [(None, "This agent has no terminal."),
                                          ("%987654", "The agent's terminal is gone. Stop the agent, then resume it.")])
async def test_no_interrupt(client, db_session, agent, pane, detail):
    agent.tmux_pane = pane
    db_session.commit()
    answer = await client.post(f"{URL}/escape")
    assert (answer.status_code, answer.json()["detail"]) == (400, detail)
    db_session.refresh(agent)
    assert agent.status == AgentStatus.EXECUTING


@pytest.mark.anyio
@pytest.mark.parametrize("url", [f"{URL}/wake-sync", "/api/agents/wake-sync-all"])
async def test_wake(client, db_session, agent, url):
    """Also an agent with an error, which nothing else brings back. Not a stopped one."""
    db_session.add_all([Agent(id="bbbb11112222", project="app", name="b", status=AgentStatus.STOPPED)])
    agent.status = AgentStatus.ERROR
    db_session.commit()
    woken = agent.dispatcher._sync_wake[agent.id] = asyncio.Event()
    answer = await client.post(url)
    assert answer.status_code == 200 and woken.is_set()
    if url.endswith("all"):
        assert answer.json() == {"ok": True, "woken": 1, "recovered": 1, "total": 1}
    agent.dispatcher.dispatch_pending_message.assert_called_once_with("aaaa11112222", delay=0)
    db_session.expire_all()
    assert agent.status == AgentStatus.IDLE
    assert db_session.get(Agent, "bbbb11112222").status == AgentStatus.STOPPED


@pytest.mark.anyio
async def test_nothing_to_wake(client, agent):
    assert (await client.post(f"{URL}/wake-sync")).status_code == 409
    assert (await client.post("/api/agents/wake-sync-all")).json()["woken"] == 0


@pytest.mark.anyio
async def test_scan_finds_an_agent_whose_terminal_is_gone(client, db_session, agent):
    subprocess.run(["tmux", "kill-session", "-t", "td-aaaa1111"], check=True)
    for _ in range(5):  # one look may be wrong
        assert (await client.post("/api/agents/scan")).json() == {"ok": True}
    db_session.refresh(agent)
    assert agent.status == AgentStatus.STOPPED
