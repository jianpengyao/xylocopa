"""Question cards (AskUserQuestion) with some of their answers: from the hook that
waits, over the web UI and the remote MCP, to the end of the agent's turn.
"""

import asyncio
import json
from types import SimpleNamespace

import pytest

import database
import main
import mcp_remote
import mcp_server
from models import Agent, AgentMode, AgentStatus, Message, MessageRole, Project
from permissions import PermissionManager
from routers.agents import _dismiss_pending_interactive_cards
from tests.auth_helpers import call, make_auth_db

AGENT, CARD = "question00001", "toolu_ask"
QUESTIONS = [
    {"question": "Which plan?", "header": "Plan", "options": [{"label": "Plan A"}, {"label": "Plan B"}]},
    {"question": "Push after?", "header": "Push", "options": [{"label": "Yes"}, {"label": "No"}]},
]
DISMISSED = "The user doesn't want to proceed with this tool call"


@pytest.fixture
def world(tmp_path, monkeypatch):
    """An agent in a tmux pane; `keys` are what is typed into it."""
    Session, _engine = make_auth_db(tmp_path)
    monkeypatch.setattr(database, "SessionLocal", Session)
    monkeypatch.setattr("routers.hooks.SessionLocal", Session)
    monkeypatch.setattr("routers.hooks._resolve_agent_for_hook", lambda request, body: AGENT)
    monkeypatch.setattr("routers.hooks._is_subprocess_session", lambda *a: False)
    monkeypatch.setattr("display_writer.flush_agent", lambda *a, **k: None)
    monkeypatch.setattr("display_writer.update_after_metadata_change", lambda *a, **k: None)
    keys = []
    monkeypatch.setattr("agent_dispatcher.verify_tmux_pane", lambda pane: True)
    monkeypatch.setattr("agent_dispatcher.send_tmux_keys", lambda pane, sent, **k: keys.append(sent) or True)
    monkeypatch.setenv("TIDIER_PERMISSION_TIMEOUT", "20")
    db = Session()
    db.add(Project(name="p", display_name="p", path=str(tmp_path)))
    db.commit()
    db.add(Agent(id=AGENT, project="p", name="asker", mode=AgentMode.AUTO, tmux_pane="%99",
                 status=AgentStatus.EXECUTING, skip_permissions=True))
    db.commit()
    pm = PermissionManager()
    monkeypatch.setattr(main.app.state, "permission_manager", pm, raising=False)
    monkeypatch.setattr(main.app.state, "agent_dispatcher", None, raising=False)
    # The remote MCP reads the same database and calls this backend.
    monkeypatch.setattr(mcp_server, "DB_PATH", str(tmp_path / "auth.db"))
    yield SimpleNamespace(db=db, pm=pm, keys=keys)
    db.close()


def card(world):
    world.db.expire_all()
    [message] = world.db.query(Message).filter(Message.agent_id == AGENT).all()
    return json.loads(message.meta_json)["interactive"][0]


async def ask(world):
    """The agent asks. Returns the call of its hook, which waits for the answers."""
    hook = asyncio.create_task(call("POST", "/api/hooks/agent-permission", ip="127.0.0.1", json={
        "hook_event_name": "PreToolUse", "tool_name": "AskUserQuestion", "tool_use_id": CARD,
        "tool_input": {"questions": QUESTIONS}}))
    while not (world.pm.get_pending(AGENT) and world.db.query(Message).count()):
        await asyncio.sleep(0.01)
    return hook


async def tap(question, option):
    status, _headers, reply = await call("POST", f"/api/agents/{AGENT}/answer", ip="127.0.0.1", json={
        "tool_use_id": CARD, "type": "ask_user_question", "question_index": question, "selected_index": option})
    return status, reply


@pytest.fixture
async def remote(monkeypatch):
    """Runs a tool of the remote MCP, as its own process would."""
    loop, posted = asyncio.get_running_loop(), []

    def backend_call(method, path, body=None):
        if method == "POST":
            posted.append((body["question_index"], body["selected_index"]))
        reply = asyncio.run_coroutine_threadsafe(call(method, path, ip="127.0.0.1", json=body), loop).result(20)
        return reply[0], reply[2]

    monkeypatch.setattr(mcp_remote, "backend_call", backend_call)

    async def run(tool, *args):
        return await asyncio.to_thread(tool, *args)
    run.posted = posted
    return run


async def waiting(remote):
    text = await remote(mcp_remote.attention_summary)
    return text.split("## Waiting for your answer")[1].split("\n## ")[0]


@pytest.mark.anyio
async def test_remote_client_finishes_a_card(world, remote):
    """The user answers one question in the web UI and leaves the rest to Claude."""
    hook = await ask(world)
    assert "(one option number per question)" in await waiting(remote)
    assert await tap(0, 1) == (200, {"detail": "ok", "partial": True, "question_index": 0})

    shown = await waiting(remote)
    assert shown.startswith(" (1)") and "(one option number per question that is still open)" in shown
    assert "Q1 [Plan] Which plan? (already answered: Plan B)\n  Q2 [Push] Push after?\n     0. Yes\n" in shown
    assert "Plan A" not in shown

    refused = await remote(mcp_remote.agent_answer, AGENT, CARD, [0, 0])
    assert refused == "This card has 1 open question(s), Q2; pass exactly that many choices."
    assert "Q2 has options 0 to 1" in await remote(mcp_remote.agent_answer, AGENT, CARD, [2])
    assert remote.posted == [] and not hook.done()

    assert await remote(mcp_remote.agent_answer, AGENT, CARD, [1]) == "Answered **asker**: Q2 → No."
    reply = (await hook)[2]["hookSpecificOutput"]
    assert reply["updatedInput"]["answers"] == {"Which plan?": "Plan B", "Push after?": "No"}
    assert remote.posted == [(1, 1)] and world.keys == []
    assert (await waiting(remote)).startswith(" (0)")

    # Answered completely: it stays as it is when the turn ends.
    before = card(world)
    assert _dismiss_pending_interactive_cards(world.db, AGENT) == [] and card(world) == before


@pytest.mark.anyio
async def test_the_last_question_can_be_answered_first(world):
    """The agent gets the answers when it has all of them, in whatever order they come."""
    hook = await ask(world)
    assert await tap(1, 0) == (200, {"detail": "ok", "partial": True, "question_index": 1})
    await asyncio.sleep(0.1)
    assert not hook.done()

    assert await tap(0, 1) == (200, {"detail": "ok", "method": "updatedInput"})
    reply = (await hook)[2]["hookSpecificOutput"]
    assert reply["updatedInput"] == {
        "questions": QUESTIONS, "answers": {"Which plan?": "Plan B", "Push after?": "Yes"}}
    assert world.keys == []


@pytest.mark.anyio
@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
async def test_two_answers_at_the_same_time(world, order):
    hook = await ask(world)
    replies = await asyncio.gather(*(tap(question, 0) for question in order))
    assert [status for status, _reply in replies] == [200, 200]
    assert (await hook)[2]["hookSpecificOutput"]["updatedInput"]["answers"] == {
        "Which plan?": "Plan A", "Push after?": "Yes"}
    assert world.keys == []


@pytest.mark.anyio
@pytest.mark.parametrize("answers", [[], [(0, 1)]])
async def test_card_is_open_as_long_as_its_hook_waits(world, answers):
    """A turn can end while a subagent asks, or a new one asks before the end of the last is imported."""
    hook = await ask(world)
    for answer in answers:
        await tap(*answer)
    before = card(world)
    assert _dismiss_pending_interactive_cards(world.db, AGENT) == [] and card(world) == before

    # After an interrupt it is over, also if the hook hasn't noticed.
    assert len(_dismiss_pending_interactive_cards(world.db, AGENT, interrupted=True)) == 1
    assert card(world)["answer"].startswith(DISMISSED)
    world.pm.respond(world.pm.get_pending(AGENT)[0]["request_id"], "deny")
    await hook


@pytest.mark.anyio
async def test_half_answered_card_ends_with_the_agents_question(world, remote):
    """The user stops the agent after the first of two answers. The other question
    can't be answered any more: that would send an Escape into the next turn."""
    hook = await ask(world)
    await tap(0, 1)
    world.pm.respond(world.pm.get_pending(AGENT)[0]["request_id"], "deny", "Dismissed by user")
    await hook
    # Until the card is dismissed, a moment later, the remote MCP asks the backend.
    late = await remote(mcp_remote.agent_answer, AGENT, CARD, [0])
    assert "no longer waits for this card" in late and "Nothing was sent" in late

    assert len(_dismiss_pending_interactive_cards(world.db, AGENT)) == 1
    item = card(world)
    assert item["answer"] == f'{DISMISSED}\n"Which plan?"="Plan B"'
    assert item["selected_indices"] == {"0": 1}  # the web UI still shows it
    assert (await waiting(remote)).startswith(" (0)")
    assert "No unanswered card" in await remote(mcp_remote.agent_answer, AGENT, CARD, [0])

    # A page that hasn't heard of it yet
    assert await tap(1, 0) == (409, {"detail": "This question is no longer open"})
    assert card(world) == item and world.keys == [] and remote.posted == []
    assert _dismiss_pending_interactive_cards(world.db, AGENT) == []


@pytest.mark.anyio
@pytest.mark.parametrize("ends", ["gone", "timeout"])
async def test_nobody_waits_for_the_answer(world, monkeypatch, ends):
    """Claude Code ended the call, for example because another one beside it failed."""
    gone = asyncio.Event()

    async def receive(self):
        await gone.wait()
        return {"type": "http.disconnect"}

    monkeypatch.setattr("starlette.requests.Request.receive", property(lambda self: lambda: receive(self)))
    monkeypatch.setenv("TIDIER_PERMISSION_TIMEOUT", "20" if ends == "gone" else "1")
    hook = await ask(world)
    await tap(0, 1)
    if ends == "gone":
        gone.set()
    reply = (await asyncio.wait_for(hook, 5))[2]["hookSpecificOutput"]
    assert reply["permissionDecision"] == "deny"
    assert (await call("GET", f"/api/agents/{AGENT}/permissions/pending", ip="127.0.0.1"))[2] == []
    assert len(_dismiss_pending_interactive_cards(world.db, AGENT)) == 1


@pytest.mark.parametrize("item", [
    # The result of the call, which the agent has: once with an answer in the user's own words, once cut.
    {"answer": 'User has answered your questions: "Which plan?"="Plan A", "Push after?"="ask me then"',
     "selected_indices": {"0": 0}},
    {"answer": 'Your questions have been answered: "Which plan?"="Plan A", "Pus', "selected_indices": {"0": 0}},
    {"answer": "<tool_use_error>InputValidationError: too many options"},
    {"answer": '"Which plan?"="Plan A"', "selected_indices": {"0": 0}, "auto_approved": True},
    {"answer": f'{DISMISSED}\n"Which plan?"="Plan A"', "selected_indices": {"0": 0}},
])
def test_cards_that_are_over_stay_as_they_are(world, item):
    item = {"type": "ask_user_question", "tool_use_id": CARD, "questions": QUESTIONS, **item}
    world.db.add(Message(agent_id=AGENT, role="AGENT", content="", tool_use_id=CARD,
                         meta_json=json.dumps({"interactive": [item]})))
    world.db.commit()
    assert _dismiss_pending_interactive_cards(world.db, AGENT) == [] and card(world) == item
    assert "## Waiting for your answer (0)" in mcp_remote.attention_summary()


def add_card(world, kind, **item):
    world.db.add(Message(agent_id=AGENT, role=MessageRole.AGENT, content="", tool_use_id=CARD, meta_json=json.dumps(
        {"interactive": [{"type": kind, "tool_use_id": CARD, **item}]})))
    world.db.commit()


@pytest.mark.anyio
@pytest.mark.parametrize("kind, item", [
    ("ask_user_question", {"questions": QUESTIONS[:1], "answer": DISMISSED}),
    ("ask_user_question", {"questions": QUESTIONS[:1], "answer": '"Which plan?"="Plan A"', "selected_indices": {"0": 0}}),
    ("exit_plan_mode", {"answer": "Yes, and bypass permissions"}),
    ("permission_prompt", {"answer": "Allow"}),
])
async def test_a_late_tap_types_nothing_into_the_terminal(world, kind, item):
    add_card(world, kind, **item)
    status, _headers, _reply = await call("POST", f"/api/agents/{AGENT}/answer", ip="127.0.0.1", json={
        "tool_use_id": CARD, "type": kind, "selected_index": 1})
    assert status == 409 and world.keys == []


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["exit_plan_mode", "permission_prompt"])
async def test_an_open_card_is_answered_in_the_terminal(world, monkeypatch, kind):
    monkeypatch.setattr("agent_dispatcher.capture_tmux_pane", lambda pane: "")
    add_card(world, kind, answer=None)
    status, _headers, _reply = await call("POST", f"/api/agents/{AGENT}/answer", ip="127.0.0.1", json={
        "tool_use_id": CARD, "type": kind, "selected_index": 1})
    assert status == 200 and world.keys == [["Down", "Enter"]]
