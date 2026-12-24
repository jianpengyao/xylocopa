"""Cards in the chat for what Claude Code asks: a question, a plan, or whether a
call may run. The user can also answer in the terminal, and only hooks tell of that."""

import asyncio
import json

import pytest

import main
from models import AgentStatus, Message
from permissions import PermissionManager
from tests.background import until
from tests.claude_session import calls, claude, says, turn_end, user  # noqa: F401

QUESTIONS = [
    {"question": "Which plan?", "header": "Plan", "options": [{"label": "Plan A"}, {"label": "Plan B"}]},
    {"question": "Push after?", "header": "Push", "options": [{"label": "Yes"}, {"label": "No"}]},
]
BASH = {"tool_name": "Bash", "tool_input": {"command": "make install"}, "tool_use_id": "b1"}


@pytest.fixture()
def keys(monkeypatch):
    """What is typed into the pane."""
    typed = []
    monkeypatch.setattr("agent_dispatcher.verify_tmux_pane", lambda pane: True)
    monkeypatch.setattr("agent_dispatcher.capture_tmux_pane", lambda pane: "")
    monkeypatch.setattr("agent_dispatcher.send_tmux_keys", lambda pane, sent, **options: typed.append(sent) or True)
    return typed


def cards(claude):  # noqa: F811
    claude.db.expire_all()
    rows = claude.db.query(Message).filter(Message.meta_json.contains('"interactive"')).order_by(Message.display_seq)
    return [item for row in rows for item in json.loads(row.meta_json)["interactive"]]


async def shows_plan(claude, supervised=False):  # noqa: F811
    claude.agent().skip_permissions = not supervised
    claude.db.commit()
    claude.write(user("u2", "Plan it"), calls("p1", "ExitPlanMode", plan="# Tables\nManual work"))
    call = {"tool_name": "ExitPlanMode", "tool_input": {"plan": "# Tables\nManual work"}, "tool_use_id": "p1"}
    await claude.client.post("/api/hooks/agent-tool-activity", headers={"X-Tmux-Pane": "%77"}, json={
        "hook_event_name": "PreToolUse", "session_id": claude.session, **call})
    await until(lambda: cards(claude))
    assert (cards(claude)[0]["type"], cards(claude)[0]["answer"]) == ("exit_plan_mode", None)
    return call


async def tap(claude, **answer):  # noqa: F811
    return await claude.client.post(f"/api/agents/{claude.id}/answer", json=answer)


@pytest.mark.anyio
@pytest.mark.parametrize("supervised", [False, True])
async def test_a_plan_that_is_approved_in_the_terminal_closes_its_card(claude, keys, supervised):  # noqa: F811
    """The card stayed open until the end of the turn, and a tap on it pressed Enter
    in the terminal of the working agent."""
    call = await shows_plan(claude, supervised)
    await claude.hook("PostToolUse", tool_response={"plan": "# Tables\nManual work", "isAgent": False}, **call)
    [card] = cards(claude)
    assert (card["answer"], bool(card.get("auto_approved"))) == ("Approved", not supervised)
    assert "selected_index" not in card
    assert "metadata_update" in dict(claude.events)  # the page asks for the chat again

    late = await tap(claude, tool_use_id="p1", type="exit_plan_mode", selected_index=0)
    assert (late.status_code, keys) == (409, [])


@pytest.mark.anyio
async def test_a_plan_that_was_approved_on_its_card_keeps_the_choice(claude, keys):  # noqa: F811
    call = await shows_plan(claude, supervised=True)
    assert (await tap(claude, tool_use_id="p1", type="exit_plan_mode", selected_index=1)).status_code == 200
    assert keys == [["Down", "Enter"]]
    [before] = cards(claude)
    await claude.hook("PostToolUse", tool_response={"plan": "..."}, **call)
    assert cards(claude) == [before]
    assert before["selected_index"] == 1


@pytest.mark.anyio
@pytest.mark.parametrize("response, answer, selected", [
    ({"answers": {"Which plan?": "Plan B", "Push after?": "Yes"}},
     '"Which plan?"="Plan B" "Push after?"="Yes"', {"0": 1, "1": 0}),
    ({"answers": {"Which plan?": "Something else", "Push after?": "No"}},
     '"Which plan?"="Something else" "Push after?"="No"', {"1": 1}),
    ({"answers": {}}, None, None), ("done", None, None), (None, None, None),
])
async def test_a_question_that_is_answered_in_the_terminal(claude, response, answer, selected):  # noqa: F811
    claude.write(user("u2", "Ask me"), calls("q1", "AskUserQuestion", questions=QUESTIONS))
    claude.dispatcher.wake_sync(claude.id)
    await until(lambda: cards(claude))
    await claude.hook("PostToolUse", tool_name="AskUserQuestion", tool_input={"questions": QUESTIONS},
                      tool_use_id="q1", tool_response=response)
    [card] = cards(claude)
    assert (card["answer"], card.get("selected_indices")) == (answer, selected)
    assert "auto_approved" not in card


@pytest.mark.anyio
async def test_a_question_that_is_refused(claude):  # noqa: F811
    claude.write(user("u2", "Ask me"), calls("q1", "AskUserQuestion", questions=QUESTIONS))
    claude.dispatcher.wake_sync(claude.id)
    await until(lambda: cards(claude))
    refused = "The user doesn't want to proceed with this tool use."
    await claude.hook("PostToolUseFailure", tool_name="AskUserQuestion", tool_input={}, tool_use_id="q1", error=refused)
    assert [(card["answer"], card.get("selected_indices")) for card in cards(claude)] == [(refused, None)]


async def ask(claude, supervised=True, **call):  # noqa: F811
    """A call whose PreToolUse hook waits for the user."""
    claude.agent().skip_permissions = not supervised
    claude.db.commit()
    call = {**BASH, **call}
    claude.write(calls(call["tool_use_id"], call["tool_name"], command="make install"))
    hook = asyncio.ensure_future(claude.hook("PreToolUse", **call))
    await until(lambda: claude.permissions.get_pending(claude.id) and cards(claude) or hook.done())
    return hook


async def respond(claude, request_id, agent_id=None, **body):  # noqa: F811
    answer = await claude.client.post(
        f"/api/agents/{agent_id or claude.id}/permission/{request_id}/respond", json=body)
    return answer.status_code


def decision(answers):
    return answers["agent-permission"].get("hookSpecificOutput", {}).get("permissionDecision")


@pytest.mark.anyio
@pytest.mark.parametrize("given, allowed, answer, index, asks_again", [
    ("allow", "allow", "Allow", 0, True), ("allow_always", "allow", "Always allow", 1, False),
    ("deny", "deny", "Deny", 2, True), ("nonsense", "deny", "Deny", 2, True),
])
async def test_the_user_decides_about_a_call(claude, given, allowed, answer, index, asks_again):  # noqa: F811
    claude.write(user("u2", "Install it"), says("a2", "I install."))
    hook = await ask(claude)
    pending = (await claude.client.get(f"/api/agents/{claude.id}/permissions/pending")).json()
    assert [(p["tool_name"], p["tool_input"]) for p in pending] == [("Bash", {"command": "make install"})]
    assert claude.pushes == ["Needs your OK: make install"]
    assert claude.chat()[2:] == ["Install it", "I install.", "> `Bash` make install", ""]  # the card is last

    assert await respond(claude, pending[0]["request_id"], decision=given, tool_name="Bash") == 200
    assert decision(await hook) == allowed
    [card] = cards(claude)
    assert (card["answer"], card["selected_index"]) == (answer, index)
    assert (await claude.client.get(f"/api/agents/{claude.id}/permissions/pending")).json() == []

    again = await ask(claude, tool_use_id="b2")
    assert again.done() is not asks_again
    claude.permissions.clear_agent(claude.id)
    await again


@pytest.fixture()
def ended(monkeypatch):
    """The hooks that Claude Code has ended, by the pane that they name."""
    ended = set()

    async def receive(request):
        await until(lambda: request.headers.get("x-tmux-pane") in ended)
        return {"type": "http.disconnect"}
    monkeypatch.setattr("starlette.requests.Request.receive", property(lambda self: lambda: receive(self)))
    return ended


async def second_hook(claude, **call):  # noqa: F811
    """`hooks/pretooluse-safety.py --approve` asks about the same call: (decision, reason)."""
    answer = await claude.client.post("/api/hooks/agent-permission", headers={"X-Tmux-Pane": "%78"}, json={
        "hook_event_name": "PreToolUse", "session_id": claude.session, "cwd": str(claude.cwd), **BASH, **call})
    said = answer.json()["hookSpecificOutput"]
    return said["permissionDecision"], said.get("permissionDecisionReason")


async def ask_twice(claude, monkeypatch, **call):  # noqa: F811
    """What an agent that isn't on Auto does before a step (route_helpers.claude_command)."""
    monkeypatch.setattr("routers.hooks._resolve_agent_for_hook", lambda request, body: claude.id)
    first = await ask(claude, **call)
    second = asyncio.ensure_future(second_hook(claude, **call))
    [question] = claude.permissions.questions.values()
    await until(lambda: question.hooks == 2)
    return first, second


@pytest.mark.anyio
@pytest.mark.parametrize("given, answer, decided", [
    ({"decision": "allow"}, "Allow", ("allow", None)),
    ({"decision": "allow_always", "tool_name": "Bash"}, "Always allow", ("allow", None)),
    ({"decision": "deny", "reason": "Not today"}, "Deny", ("deny", "Not today")),
])
async def test_two_hooks_ask_with_one_card(claude, monkeypatch, given, answer, decided):  # noqa: F811
    first, second = await ask_twice(claude, monkeypatch)
    [pending] = claude.permissions.get_pending(claude.id)
    assert await respond(claude, pending["request_id"], **given) == 200
    assert (decision(await first), await second) == (decided[0], decided)
    assert await second_hook(claude) == decided  # one that starts later than the answer comes
    assert [card["answer"] for card in cards(claude)] == [answer]
    assert claude.pushes == ["Needs your OK: make install"]

    await claude.hook("PostToolUse", **BASH)
    assert claude.permissions.questions == {}


@pytest.mark.anyio
async def test_two_hooks_and_no_answer(claude, monkeypatch):  # noqa: F811
    told = []
    monkeypatch.setattr("notify.notify", lambda *args, **more: told.append(args[-1]))
    monkeypatch.setenv("TIDIER_PERMISSION_TIMEOUT", "1")
    first, second = await ask_twice(claude, monkeypatch)
    assert await second == ("deny", "Permission request timed out")
    assert decision(await first) == "deny"
    assert [card["answer"] for card in cards(claude)] == ["Timed out"]
    assert told == ["No answer from you, so Bash did not run"]


@pytest.mark.anyio
async def test_the_card_is_open_as_long_as_one_hook_waits(claude, monkeypatch, ended):  # noqa: F811
    first, second = await ask_twice(claude, monkeypatch)
    [question], [pending] = claude.permissions.questions.values(), claude.permissions.get_pending(claude.id)
    ended.add("%77")
    await until(lambda: question.hooks == 1)
    assert [card["answer"] for card in cards(claude)] == [None]
    ended.add("%78")
    assert (await second)[0] == decision(await first) == "deny"
    assert cards(claude)[0]["answer"].startswith("The user doesn't want to proceed")
    assert claude.permissions.questions == {}
    assert await respond(claude, pending["request_id"], decision="allow") == 404


@pytest.mark.anyio
async def test_the_card_goes_on_after_a_restart(claude, monkeypatch):  # noqa: F811
    """Only the second hook asks again. There was no other that could."""
    before = await ask_twice(claude, monkeypatch)
    [lost] = claude.permissions.questions.values()
    main.app.state.permission_manager = claude.permissions = PermissionManager()
    again = asyncio.ensure_future(second_hook(claude))
    await until(lambda: claude.permissions.get_pending(claude.id))
    [card], [pending] = cards(claude), claude.permissions.get_pending(claude.id)
    assert (card["answer"], card["request_id"]) == (None, pending["request_id"])
    assert await respond(claude, card["request_id"], decision="allow") == 200
    assert await again == ("allow", None)
    assert [card["answer"] for card in cards(claude)] == ["Allow"]
    for task in (*before, lost.answer):
        task.cancel()


@pytest.mark.anyio
@pytest.mark.parametrize("ids", [("b1", "b2"), ("", "")])
async def test_an_answer_counts_for_one_call(claude, ids):  # noqa: F811
    """A Claude Code that gives no ids: nothing says that both hooks ask about the same call."""
    first = await ask(claude, tool_use_id=ids[0])
    second = asyncio.ensure_future(second_hook(claude, tool_use_id=ids[1]))
    await until(lambda: len(claude.permissions.get_pending(claude.id)) == 2)
    one, other = claude.permissions.get_pending(claude.id)
    assert await respond(claude, one["request_id"], decision="allow") == 200
    await until(lambda: first.done() or second.done())
    await asyncio.sleep(0.05)
    assert not (first.done() and second.done())
    assert await respond(claude, other["request_id"], decision="allow") == 200
    assert (decision(await first), (await second)[0]) == ("allow", "allow")


@pytest.mark.anyio
async def test_an_agent_that_ends_leaves_no_question(claude, monkeypatch):  # noqa: F811
    first, second = await ask_twice(claude, monkeypatch)
    await claude.hook("SessionEnd", reason="other")
    assert await second == ("deny", "Agent stopped")
    assert decision(await first) == "deny"
    assert (claude.permissions.get_pending(), claude.permissions.questions) == ([], {})
    assert cards(claude)[0]["answer"].startswith("The user doesn't want to proceed")


@pytest.mark.anyio
async def test_an_answer_that_comes_too_late_allows_nothing(claude):  # noqa: F811
    """"Always allow" on a card that was over was an error on the page, but every later call ran."""
    hook = await ask(claude)
    [pending] = claude.permissions.get_pending(claude.id)
    assert await respond(claude, pending["request_id"], decision="deny") == 200
    await hook
    assert await respond(claude, pending["request_id"], decision="allow_always", tool_name="Bash") == 404
    again = await ask(claude, tool_use_id="b2")
    assert not again.done()
    claude.permissions.clear_agent(claude.id)
    assert decision(await again) == "deny"


@pytest.mark.anyio
async def test_a_request_is_answered_under_its_own_agent(claude):  # noqa: F811
    hook = await ask(claude)
    [pending] = claude.permissions.get_pending(claude.id)
    assert await respond(claude, pending["request_id"], agent_id="bbbb11112222", decision="allow_always",
                         tool_name="Bash") == 404
    assert not hook.done()
    assert await respond(claude, pending["request_id"], decision="deny", reason="Not today") == 200
    answer = (await hook)["agent-permission"]["hookSpecificOutput"]
    assert (answer["permissionDecision"], answer["permissionDecisionReason"]) == ("deny", "Not today")


@pytest.mark.anyio
@pytest.mark.parametrize("supervised, tool, outcome", [
    (True, "Read", "allow"), (True, "Grep", "allow"), (False, "Bash", None), (False, "Read", "allow"),
])
async def test_calls_that_need_no_answer(claude, supervised, tool, outcome):  # noqa: F811
    hook = await ask(claude, supervised, tool_name=tool)
    assert decision(await hook) == outcome
    assert cards(claude) == []


@pytest.mark.anyio
async def test_an_agent_that_ends_leaves_no_request(claude):  # noqa: F811
    hook = await ask(claude)
    await claude.hook("SessionEnd", reason="other")
    assert decision(await hook) == "deny"
    assert claude.permissions.get_pending() == []
    assert claude.agent().status == AgentStatus.STOPPED


@pytest.mark.anyio
async def test_the_end_of_the_turn_closes_a_card_that_nobody_answered(claude, keys):  # noqa: F811
    await shows_plan(claude)
    claude.write(says("a3", "I went on."), turn_end("s2"))
    await claude.hook("Stop")
    await until(lambda: cards(claude)[0]["answer"])
    assert cards(claude)[0]["answer"].startswith("The user doesn't want to proceed")
    assert (await tap(claude, tool_use_id="p1", type="exit_plan_mode", selected_index=0)).status_code == 409
    assert keys == []
