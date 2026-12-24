"""Turns of an agent, told by the hooks that Claude Code sends: in their usual
order, twice, too late, or from somebody else in the same pane."""

import asyncio

import pytest

from models import AgentStatus, Message, MessageRole
from tests.background import until
from tests.claude_session import PANE, calls, claude, result, says, turn_end, user  # noqa: F401

READ = {"tool_name": "Read", "tool_input": {"file_path": "/x/notes.txt"}, "tool_use_id": "t2"}


def activity(claude):  # noqa: F811
    return [(d["tool_name"], d["phase"]) for kind, d in claude.events if kind == "tool_activity"]


@pytest.mark.anyio
@pytest.mark.parametrize("claude", [None, "wt1"], ids=["project", "worktree"], indirect=True)
async def test_a_turn_from_the_prompt_to_its_end(claude):  # noqa: F811
    claude.write(user("u2", "And the tests?"))
    await claude.hook("UserPromptSubmit", prompt="And the tests?")
    assert claude.agent().status == AgentStatus.EXECUTING
    claude.write(says("a2", "I look."), calls("t2"))
    await claude.hook("PreToolUse", **READ)
    claude.write(result("r2", "t2"))
    await claude.hook("PostToolUse", tool_response={"type": "text"}, **READ)
    await until(lambda: claude.chat()[2:] == ["And the tests?", "I look.", "> `Read` x/notes.txt"])
    assert claude.agent().status == AgentStatus.EXECUTING
    assert activity(claude) == [("Read", "start"), ("Read", "end")]

    # Claude Code writes the end of the turn after the Stop hooks have answered.
    claude.write(says("a3", "All pass."))
    await claude.hook("Stop", last_assistant_message="All pass.")
    claude.write(turn_end("s2"))
    await until(lambda: claude.agent().status == AgentStatus.IDLE and claude.pushes)
    assert claude.chat()[-1] == "All pass."
    assert claude.pushes == ["All pass."]


@pytest.mark.anyio
async def test_hooks_that_come_twice_count_once(claude):  # noqa: F811
    """Two copies of the hooks are there when both the project and a worktree in it have them."""
    unread = claude.agent().unread_count
    claude.write(user("u2", "Again"))
    await asyncio.gather(*(claude.hook("UserPromptSubmit", prompt="Again") for _ in range(2)))
    claude.write(calls("t2"))
    await asyncio.gather(*(claude.hook("PreToolUse", **READ) for _ in range(2)))
    claude.write(result("r2", "t2"), says("a2", "Yes."), turn_end("s2"))
    await asyncio.gather(*(claude.hook("Stop") for _ in range(2)))
    await until(lambda: claude.pushes)
    await claude.quiet()
    assert claude.chat()[2:] == ["Again", "> `Read` x/notes.txt", "Yes."]
    assert claude.pushes == ["Yes."]
    assert claude.agent().unread_count == unread + 1


@pytest.mark.anyio
async def test_a_tool_hook_that_comes_after_the_stop_leaves_the_agent_idle(claude):  # noqa: F811
    """All hooks are requests of their own, and a slow one can arrive last."""
    claude.write(user("u2", "Again"), calls("t2"), result("r2", "t2"), says("a2", "Yes."), turn_end("s2"))
    await claude.hook("Stop")
    await until(lambda: claude.pushes)
    await claude.hook("PostToolUse", tool_response={}, **READ)
    await claude.quiet()
    assert claude.agent().status == AgentStatus.IDLE
    assert claude.pushes == ["Yes."]


@pytest.mark.anyio
async def test_a_turn_without_its_prompt_hook_shows_the_agent_at_work(claude):  # noqa: F811
    """The backend was away when the prompt was sent."""
    claude.write(user("u2", "Again"), says("a2", "I look."), calls("t2"))
    await claude.hook("PreToolUse", **READ)
    await until(lambda: claude.agent().status == AgentStatus.EXECUTING)
    assert claude.chat()[2:] == ["Again", "I look.", "> `Read` x/notes.txt"]


@pytest.mark.anyio
@pytest.mark.parametrize("event, body", [
    ("UserPromptSubmit", {}), ("Stop", {}), ("PreToolUse", READ), ("PostToolUse", READ), ("PostToolUseFailure", READ),
    ("SubagentStart", {"agent_id": "sub1"}), ("PreCompact", {"trigger": "auto"}), ("PostCompact", {"trigger": "manual"}),
    ("SessionStart", {"source": "startup"}), ("SessionEnd", {"reason": "other"}),
    ("PermissionRequest", {"tool_name": "Bash"}),
], ids=lambda value: value if isinstance(value, str) else "")
async def test_a_claude_that_the_agent_runs_changes_nothing(claude, event, body):  # noqa: F811
    """`claude -p` in a command of the agent has its pane and its environment, but another session."""
    claude.write(user("x1", "Summarize"), path=claude.transcript("other"))
    before = claude.agent().status, claude.db.query(Message).count()
    answers = await claude.hook(event, session="other", **body)
    await claude.quiet()
    assert set(map(str, answers.values())) == {"{}"}
    assert (claude.agent().status, claude.db.query(Message).count()) == before
    assert (claude.agent().session_id, claude.agent().tmux_pane) == (claude.session, "%77")
    assert claude.subagents() == activity(claude) == []


@pytest.mark.anyio
@pytest.mark.parametrize("pane, session, heard", [
    ("%77", "", True),          # the pane is enough
    ("", None, True),           # so is the session, for an agent that was adopted
    ("%5", None, True),
    ("%5", "other", False),
    ("", "", False),
])
async def test_whose_hook_it_is(claude, pane, session, heard):  # noqa: F811
    await claude.hook("UserPromptSubmit", session=session, pane=pane)
    assert claude.agent().status == (AgentStatus.EXECUTING if heard else AgentStatus.IDLE)


@pytest.mark.anyio
async def test_hooks_of_a_stopped_agent_do_not_wake_it(claude):  # noqa: F811
    """Its Claude goes on for a moment while tmux ends it."""
    agent = claude.agent()
    agent.status = AgentStatus.STOPPED
    claude.db.commit()
    messages = claude.db.query(Message).count()
    claude.write(says("a2", "One more thing"), turn_end("s2"))
    for event in ("UserPromptSubmit", "PreToolUse", "Stop", "SessionEnd"):
        await claude.hook(event, **READ)
    await claude.quiet()
    assert claude.agent().status == AgentStatus.STOPPED
    assert claude.db.query(Message).count() == messages
    assert not claude.pushes


@pytest.mark.anyio
@pytest.mark.parametrize("reason, by_user", [("prompt_input_exit", True), ("logout", False), (None, False)])
async def test_the_end_of_claude_ends_the_agent(claude, reason, by_user):  # noqa: F811
    """Its last words, which no hook has told of, are still in the chat."""
    claude.write(user("u2", "Bye"), says("a2", "Bye!"))
    await claude.hook("SessionEnd", **({"reason": reason} if reason else {}))
    agent = claude.agent()
    assert (agent.status, agent.tmux_pane) == (AgentStatus.STOPPED, None)
    assert claude.chat(MessageRole.USER, MessageRole.AGENT, MessageRole.SYSTEM)[-3:] == [
        "Bye", "Bye!", f"session ended ({reason or 'other'})"]
    # Sent again, as Claude Code does after a timeout, it ends nothing else.
    await claude.hook("SessionEnd", reason="other")
    assert claude.chat(MessageRole.SYSTEM)[-1:] == [f"session ended ({reason or 'other'})"]


@pytest.mark.anyio
async def test_a_quick_resume_is_not_ended_by_the_program_from_before(claude, monkeypatch):  # noqa: F811
    """Stop, and Resume at once: the last hook of the old program came when the agent
    was in its new pane already, and stopped it again, up to 10 s later."""
    async def resume(*args, **more):
        claude.agent().tmux_pane = "%79"
        claude.db.commit()
    await resume()
    await claude.hook("SessionEnd", reason="prompt_input_exit")
    assert claude.agent().status == AgentStatus.IDLE
    # or while that hook waited for the end of the transcript
    monkeypatch.setattr("routers.hooks._await_jsonl_flush", resume)
    claude.agent().tmux_pane = PANE
    claude.db.commit()
    await claude.hook("SessionEnd", reason="prompt_input_exit")
    assert claude.agent().status == AgentStatus.IDLE

    await claude.hook("SessionEnd", pane="%79", reason="prompt_input_exit")
    assert claude.agent().status == AgentStatus.STOPPED


@pytest.mark.anyio
@pytest.mark.parametrize("route", ["session-end", "user-prompt", "stop", "post-compact", "tool-activity",
                                   "permission", "permission-request", "session-start"])
@pytest.mark.parametrize("body", [b"", b"{", b"\xff\xfe"])
async def test_a_body_that_is_no_json_is_no_error(claude, route, body):  # noqa: F811
    """Claude Code shows an error of a hook in the terminal, after every call."""
    answer = await claude.client.post(f"/api/hooks/agent-{route}", content=body)
    assert (answer.status_code, answer.json()) == (200, {})


@pytest.mark.anyio
async def test_queued_messages_wait_for_the_end_of_the_turn(claude):  # noqa: F811
    """/clear has no Stop, so its SessionStart is what lets the next message go."""
    from display_writer import pre_sent_create, pre_sent_list
    sent = []
    claude.dispatcher._promote_pre_sent_to_sent = lambda db, agent, entry, send_path: sent.append(entry["content"])
    claude.write(user("u2", "Work"))
    await claude.hook("UserPromptSubmit")
    pre_sent_create(claude.id, {"id": "m1", "role": "USER", "content": "Next", "status": "queued",
                                "created_at": "2026-12-22T08:00:00Z", "source": "web", "metadata": None})
    claude.write(says("a2", "Half"), calls("t2"))
    await claude.hook("PreToolUse", **READ)
    await claude.quiet()
    assert (sent, len(pre_sent_list(claude.id))) == ([], 1)

    claude.write(result("r2", "t2"), says("a3", "Whole"), turn_end("s2"))
    await claude.hook("Stop")
    await until(lambda: sent)
    assert sent == ["Next"]
    assert claude.chat()[-1] == "Whole"  # the answer is above the next prompt


INTERRUPTED = "[Request interrupted by user for tool use]"


def states(claude):  # noqa: F811
    return [d["status"] for kind, d in claude.events if kind == "agent_update"]


@pytest.mark.anyio
@pytest.mark.parametrize("end", [lambda: user("i2", INTERRUPTED), lambda: turn_end("s2")], ids=["interrupt", "stop"])
async def test_a_prompt_that_is_read_together_with_the_end_before_it(claude, end):  # noqa: F811
    """A big transcript takes seconds to read: the next prompt is there by then."""
    from display_writer import pre_sent_create, pre_sent_list
    claude.write(user("u2", "Work"), calls("t2"))
    await claude.hook("UserPromptSubmit")
    await until(lambda: claude.chat()[-1] == "> `Read` x/notes.txt")
    claude.agent().status = AgentStatus.IDLE  # as the interrupt button does
    claude.db.commit()
    await claude.quiet()
    pre_sent_create(claude.id, {"id": "m1", "role": "USER", "content": "Later", "status": "queued",
                                "created_at": "2026-12-22T08:00:00Z", "source": "web", "metadata": None})
    claude.events.clear()

    claude.write(end(), user("u3", "Draw it instead"))
    await claude.hook("UserPromptSubmit")
    await until(lambda: claude.chat()[-1] == "Draw it instead")
    await claude.quiet()
    assert claude.agent().status == AgentStatus.EXECUTING
    assert set(states(claude)) == {"EXECUTING"}
    assert not [kind for kind, _ in claude.events if kind == "agent_stream_end"]
    assert len(pre_sent_list(claude.id)) == 1  # nothing is sent into the new turn


@pytest.mark.anyio
@pytest.mark.parametrize("last", [[], [user("u3", "Again"), user("i3", INTERRUPTED)]], ids=["one", "two"])
async def test_a_prompt_and_its_interrupt_that_are_read_together(claude, last):  # noqa: F811
    claude.write(user("u2", "Work"), user("i2", INTERRUPTED), *last)
    await claude.hook("UserPromptSubmit")
    await until(lambda: claude.chat()[-1] == ("Again" if last else "Work"))
    await claude.quiet()
    assert claude.agent().status == AgentStatus.IDLE

@pytest.mark.anyio
async def test_a_failed_call_is_told_as_an_error(claude):  # noqa: F811
    await claude.hook("PostToolUseFailure", error="No such file", is_interrupt=False, **READ)
    [data] = [d for kind, d in claude.events if kind == "tool_activity"]
    assert (data["phase"], data["is_error"], data["output_summary"]) == ("end", True, "error: No such file")
