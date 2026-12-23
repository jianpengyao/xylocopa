"""What the page shows of Claude Code's transcript."""

import json

import pytest

from models import AgentStatus, Message, MessageRole, MessageStatus
from tests.background import until
from tests.claude_session import calls, claude, result, says, turn_end, user  # noqa: F401

DISMISSED = "The user doesn't want to proceed with this tool use. The tool use was rejected"
INTERRUPTED = "[Request interrupted by user]"
QUESTIONS = [{"question": f"Question {n}?", "header": "Q", "multiSelect": False,
              "options": [{"label": label, "description": ""} for label in ("Red", "Blue")]} for n in (1, 2)]


async def shows(claude, *entries):  # noqa: F811
    """Claude writes this and ends its turn. Returns what was added to the chat."""
    before = len(claude.chat())
    claude.write(user("u2", "Go on"), *entries, says("end", "The end."), turn_end("s2"))
    await claude.hook("Stop")
    await until(lambda: "The end." in claude.chat())
    await claude.quiet()
    return claude.chat()[before + 1:]


def cards(claude):  # noqa: F811
    claude.db.expire_all()
    return [item for message in claude.db.query(Message).filter(Message.meta_json.is_not(None))
            for item in json.loads(message.meta_json).get("interactive", [])]


@pytest.mark.anyio
async def test_every_call_is_one_line(claude):  # noqa: F811
    lines = {
        ("Bash", "command", "make\ncheck"): "> `Bash` make",
        ("Bash", "command", "x" * 80): "> `Bash` " + "x" * 57 + "...",
        ("Bash", "description", "Run the tests"): "> `Bash` Run the tests",
        ("Bash", "command", None): "> `Bash` ",
        ("Read", "file_path", "/a/b/c/d.py"): "> `Read` c/d.py",
        ("Read", "file_path", "d.py"): "> `Read` d.py",
        ("Write", "file_path", "/a/b/c/plot.PNG"): "> `Write` /a/b/c/plot.PNG",  # the page shows a preview
        ("Grep", "pattern", "y" * 50): '> `Grep` "' + "y" * 37 + '..."',
        ("Glob", "pattern", "**/*.py"): "> `Glob` **/*.py",
        ("Task", "description", "Look around"): "> `Task` Look around",
        ("ToolSearch", "query", "x"): None,
        ("mcp__db__query", "sql", "select 1"): "> `mcp__db__query`",
    }
    shown = await shows(claude, *(calls(f"t{n}", tool, **{key: value}) for n, (tool, key, value) in enumerate(lines)))
    assert shown == [line for line in lines.values() if line] + ["The end."]


@pytest.mark.anyio
async def test_what_claude_code_writes_for_itself_is_not_shown(claude):  # noqa: F811
    hidden = [user(f"h{n}", text) for n, text in enumerate([
        "<system-reminder>Mind the gap</system-reminder>", "<local-command-stdout>ok</local-command-stdout>",
        "<local-command-caveat>x</local-command-caveat>", "<task-notification>x</task-notification>",
        "<command-name>/x</command-name>",
    ])]
    of_subagent = {**says("h7", "From below"), "parent_tool_use_id": "t1"}
    synthetic = says("h8", "No response requested.")
    synthetic["message"]["model"] = "<synthetic>"
    unknown = [{"type": "user", "uuid": "h9", "message": None}, {"type": "assistant", "message": {"content": 5}},
               {"type": "from-the-future"}]
    assert await shows(claude, *hidden, of_subagent, synthetic, *unknown) == ["The end."]


@pytest.mark.anyio
async def test_a_text_that_grows_stays_one_message(claude):  # noqa: F811
    claude.write(user("u2", "Go on"), says("a2", "First."))
    await claude.hook("PreToolUse", tool_name="Read", tool_use_id="t2")
    await until(lambda: claude.chat()[-1] == "First.")
    claude.write(says("a3", "Second."), turn_end("s2"))
    await claude.hook("Stop")
    await until(lambda: claude.pushes)
    assert claude.chat()[2:] == ["Go on", "First.\n\nSecond."]
    assert claude.pushes == ["First.\n\nSecond."]
    assert claude.agent().last_message_preview == "First.\n\nSecond."


@pytest.mark.anyio
async def test_a_limit_that_is_reached_is_told(claude):  # noqa: F811
    limit = {**says("a2", "You've hit your limit, resets 3am"), "isApiErrorMessage": True, "error": "rate_limit"}
    claude.write(user("u2", "Go on"), limit, turn_end("s2"))
    await claude.hook("Stop")
    await until(lambda: "You've hit your limit, resets 3am" in claude.chat(MessageRole.SYSTEM))
    assert claude.chat()[2:] == ["Go on"]


@pytest.mark.anyio
async def test_an_interrupt_ends_the_turn_and_closes_the_question(claude):  # noqa: F811
    """Escape in the terminal has no hook of its own: only the transcript tells of it."""
    await claude.hook("UserPromptSubmit", prompt="Go on")
    claude.write(user("u2", "Go on"), calls("t2", "AskUserQuestion", questions=QUESTIONS))
    await claude.hook("PreToolUse", tool_name="Read", tool_use_id="other")
    await until(lambda: cards(claude))
    assert claude.agent().status == AgentStatus.EXECUTING
    claude.write(user("u3", INTERRUPTED))
    claude.dispatcher.wake_sync(claude.id)
    await until(lambda: claude.agent().status == AgentStatus.IDLE)
    await until(lambda: cards(claude)[0]["answer"])
    assert INTERRUPTED[1:-1] in claude.chat(MessageRole.SYSTEM)


@pytest.mark.anyio
@pytest.mark.parametrize("answer, chosen", [
    ('User has answered your questions: "Question 1?"="Blue", "Question 2?"="Red". You can now go on.', {"0": 1, "1": 0}),
    ([{"type": "text", "text": '"Question 1?"="Red" "Question 2?"="Red"'}], {"0": 0, "1": 0}),
    ('"Question 1?"="Something else", "Question 2?"="Blue"', {"1": 1}),
    (DISMISSED, None),
])
async def test_an_answer_that_was_given_while_xylocopa_was_off(claude, answer, chosen):  # noqa: F811
    """The question and its answer are both in the transcript when it is read. The
    card has no text. It came after everything that Claude said later."""
    assert await shows(claude, calls("t2", "AskUserQuestion", questions=QUESTIONS), result("r2", "t2", answer)
                       ) == ["", "The end."]
    [card] = cards(claude)
    assert card.get("selected_indices") == chosen
    assert card.get("selected_index") == (chosen or {}).get("0")
    assert card["answer"] and not any(event == "interactive" for event, _ in claude.events)


@pytest.mark.anyio
@pytest.mark.parametrize("answer, chosen", [
    ("Yes, bypass permissions", 0), ("Yes, manual approval", 1), ("Give feedback", 2),
    ("Yes, and bypass permissions", 0), (DISMISSED, None),
    ("User has approved your plan. You can now start coding.\n\n## Approved Plan:\nWrite the manual", None),
    ("User has approved your plan. You can now start coding.\n\n## Approved Plan:\nAsk for feedback", None),
])
async def test_which_choice_a_plan_got(claude, answer, chosen):  # noqa: F811
    """The answer may repeat the plan: its words are no choice."""
    await shows(claude, calls("t2", "ExitPlanMode", plan="A plan"), result("r2", "t2", answer))
    [card] = cards(claude)
    assert (card["answer"], card.get("selected_index")) == (answer, chosen)


@pytest.mark.anyio
async def test_a_question_that_claude_code_refused_is_no_card(claude):  # noqa: F811
    refused = result("r2", "t2", "InputValidationError: options: too small")
    refused["message"]["content"][0]["is_error"] = True
    shown = await shows(claude, calls("t2", "AskUserQuestion", questions=QUESTIONS[:1]), refused)
    assert shown == ["> `AskUserQuestion` — rejected: InputValidationError", "The end."]
    assert cards(claude) == []


@pytest.mark.anyio
async def test_a_choice_that_did_not_reach_claude_is_told_once(claude):  # noqa: F811
    claude.write(user("u2", "Go on"), calls("t2", "ExitPlanMode", plan="A plan"))
    await claude.hook("PreToolUse", tool_name="Read", tool_use_id="other")
    await until(lambda: cards(claude))
    message = claude.db.query(Message).filter(Message.tool_use_id == "t2").one()
    meta = json.loads(message.meta_json)
    meta["interactive"][0].update(answer="Yes, manual approval", selected_index=1)
    message.meta_json = json.dumps(meta)
    claude.db.commit()
    claude.write(result("r2", "t2", DISMISSED), says("a3", "Well."), turn_end("s2"))
    await claude.hook("Stop")
    await until(lambda: claude.pushes)
    claude.write(user("u4", "Again"), says("a4", "Yes."), turn_end("s4"))
    await claude.hook("Stop")
    await until(lambda: claude.chat()[-1] == "Yes.")
    told = [text for text in claude.chat(MessageRole.SYSTEM) if text.startswith("Selection didn't reach Claude")]
    assert len(told) == 1
