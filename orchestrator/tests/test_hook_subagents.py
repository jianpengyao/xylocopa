"""Subagents (the Agent tool) work inside the process of their agent. Only the
hooks SubagentStart and SubagentStop tell of them; their transcript is a file of
its own, which is read when they stop."""

import pytest

import main
from models import AgentStatus
from tests.background import until
from tests.claude_session import calls, claude, says, user  # noqa: F401


def transcript(claude, name="sub1"):  # noqa: F811
    return claude.transcript().replace(".jsonl", f"/subagents/agent-{name}.jsonl")


async def start(claude, name="sub1"):  # noqa: F811
    await claude.hook("SubagentStart", agent_id=name, agent_type="Explore")


async def stop(claude, name="sub1", said="Found it."):  # noqa: F811
    await claude.hook("SubagentStop", agent_id=name, agent_type="Explore", last_assistant_message=said,
                      agent_transcript_path=transcript(claude, name), stop_hook_active=False)


def has_worked(claude, name="sub1", *more):  # noqa: F811
    claude.write(user(f"{name}-u", "Look for it"), calls(f"{name}-t"), says(f"{name}-a", "Found it."), *more,
                 path=transcript(claude, name))


WORK = ["Look for it", "> `Read` x/notes.txt", "Found it."]


@pytest.mark.anyio
async def test_a_subagent_from_its_start_to_its_end(claude):  # noqa: F811
    await start(claude)
    [sub] = claude.subagents()
    assert (sub.status, sub.is_subagent, sub.project) == (AgentStatus.IDLE, True, "app")
    has_worked(claude)
    await stop(claude)
    [sub] = claude.subagents()
    assert (sub.status, sub.last_message_preview) == (AgentStatus.STOPPED, "Found it.")
    assert claude.chat(agent_id=sub.id) == WORK
    # Nothing of it is the main agent's
    assert claude.chat() == ["Do it", "Done."]
    assert (claude.agent().status, claude.pushes) == (AgentStatus.IDLE, [])


@pytest.mark.anyio
async def test_two_subagents_at_the_same_time(claude):  # noqa: F811
    await start(claude, "sub1")
    await start(claude, "sub2")
    has_worked(claude, "sub2")
    await stop(claude, "sub2")
    first, second = claude.subagents()
    assert (first.claude_agent_id, first.status) == ("sub1", AgentStatus.IDLE)
    assert (second.claude_agent_id, second.status) == ("sub2", AgentStatus.STOPPED)
    assert (claude.chat(agent_id=first.id), claude.chat(agent_id=second.id)) == ([], WORK)


@pytest.mark.anyio
async def test_a_subagent_that_is_continued_stays_one(claude):  # noqa: F811
    """The agent can send a finished subagent another message. Claude Code then
    sends both hooks again, with the same id, and goes on in the same transcript."""
    await start(claude)
    has_worked(claude)
    await stop(claude)
    await start(claude)
    [sub] = claude.subagents()
    assert sub.status == AgentStatus.IDLE
    claude.write(user("more-u", "And the other?"), says("more-a", "There, too."), path=transcript(claude))
    await stop(claude, said="There, too.")
    [sub] = claude.subagents()
    assert (sub.status, sub.last_message_preview) == (AgentStatus.STOPPED, "There, too.")
    assert claude.chat(agent_id=sub.id) == [*WORK, "And the other?", "There, too."]


@pytest.mark.anyio
async def test_hooks_that_come_twice(claude):  # noqa: F811
    await start(claude)
    await start(claude)
    has_worked(claude)
    await stop(claude)
    await stop(claude)
    [sub] = claude.subagents()
    assert sub.status == AgentStatus.STOPPED
    assert claude.chat(agent_id=sub.id) == WORK


@pytest.mark.anyio
async def test_a_subagent_that_ends_after_a_restart_of_the_backend(claude, monkeypatch):  # noqa: F811
    await start(claude)
    claude.dispatcher._known_subagents.clear()  # they are only in memory
    has_worked(claude)
    await stop(claude)
    [sub] = claude.subagents()
    assert sub.status == AgentStatus.STOPPED
    assert claude.chat(agent_id=sub.id) == WORK


@pytest.mark.anyio
async def test_a_background_subagent_goes_on_while_its_agent_compacts(claude):  # noqa: F811
    await start(claude)
    await claude.hook("PreCompact", trigger="auto")
    await claude.hook("SessionStart", source="compact")
    await claude.hook("PostCompact", trigger="auto")
    await until(lambda: claude.id in claude.dispatcher._sync_contexts)
    has_worked(claude)
    await stop(claude)
    [sub] = claude.subagents()
    assert sub.status == AgentStatus.STOPPED
    assert claude.chat(agent_id=sub.id) == WORK


@pytest.mark.anyio
async def test_a_stop_without_a_start(claude):  # noqa: F811
    """Claude Code's own forks, such as the one that writes the summary of a compaction."""
    has_worked(claude, "fork")
    await stop(claude, "fork", said="<summary>...</summary>")
    assert claude.subagents() == []
    assert claude.agent().status == AgentStatus.IDLE


@pytest.mark.anyio
@pytest.mark.parametrize("said", ["", None, {"content": "Found it."}, "x" * 500])
async def test_a_subagent_without_a_transcript_ends_too(claude, said):  # noqa: F811
    await start(claude)
    await stop(claude, said=said)
    [sub] = claude.subagents()
    assert sub.status == AgentStatus.STOPPED
    assert (sub.last_message_preview or "") in ("", "Found it.", "x" * 200)


@pytest.mark.anyio
async def test_subagents_end_with_their_agent(claude):  # noqa: F811
    await start(claude)
    await claude.hook("SessionEnd", reason="other")
    [sub] = claude.subagents()
    assert (claude.agent().status, sub.status) == (AgentStatus.STOPPED, AgentStatus.STOPPED)


@pytest.mark.anyio
async def test_looking_for_dead_agents_leaves_a_running_subagent_alone(claude):  # noqa: F811
    """It has neither a pane nor a session, so it looked dead."""
    await start(claude)
    main.app.state.agent_dispatcher._reap_dead_agents(claude.db)
    claude.db.commit()
    assert [sub.status for sub in claude.subagents()] == [AgentStatus.IDLE]
