"""How a turn can end besides a plain Stop, and what follows it at once: an error
of the API, an interrupt, the notice of a background task, a `!command`."""

import asyncio
import json

import pytest

from display_writer import pre_sent_create
from jsonl_parser import Transcript, parse_session_turns
from models import AgentStatus, Message, MessageRole
from routers import agents
from tests.background import until
from tests.claude_session import calls, claude, duration, notice, refused, says, turn_end, user  # noqa: F401

INTERRUPTED = "[Request interrupted by user]"
LIMIT = "You've hit your limit, resets 3am"
CALL = "> `Read` x/notes.txt"
ENDS = {"interrupt": lambda: user("i2", INTERRUPTED), "stop": lambda: turn_end("s2")}


@pytest.fixture
def sent(claude, monkeypatch):  # noqa: F811
    """What is typed into the pane."""
    typed = []
    monkeypatch.setattr("agent_dispatcher.send_tmux_message", lambda pane, text: typed.append(text) or True)
    monkeypatch.setattr("agent_dispatcher.capture_tmux_pane", lambda pane: "")
    monkeypatch.setattr("agent_dispatcher.verify_tmux_pane", lambda pane: True)
    monkeypatch.setattr("agent_dispatcher.INTERRUPT_SECONDS", 0.8)
    monkeypatch.setattr(agents, "_last_escape", {})
    return typed


@pytest.fixture
def button(claude, sent, monkeypatch):  # noqa: F811
    """The interrupt button. `button.writes` is what Claude Code writes then."""
    async def press():
        answer = await claude.client.post(f"/api/agents/{claude.id}/escape")
        assert answer.status_code == 200
    press.writes = []
    monkeypatch.setattr("agent_dispatcher.send_tmux_keys", lambda pane, keys, **options:
                        keys == ["C-c"] and claude.write(*press.writes) or True)
    return press


def wait_with(claude, text="Later"):  # noqa: F811
    pre_sent_create(claude.id, {"id": "m1", "role": "USER", "content": text, "status": "queued",
                                "created_at": "2026-12-22T08:00:00Z", "source": "web", "metadata": None})


def shown(claude):  # noqa: F811
    """The chat in its order. A message that waits stands below it, whenever it was written."""
    claude.db.rollback()
    return [text for text, in claude.db.query(Message.content).filter(
        Message.agent_id == claude.id, Message.display_seq.isnot(None)).order_by(Message.display_seq)]


async def at_work(claude):  # noqa: F811
    claude.write(user("u2", "Work"), calls("t2"))
    await claude.hook("UserPromptSubmit")
    await until(lambda: claude.chat()[-1] == CALL)
    await claude.quiet()
    assert claude.agent().status == AgentStatus.EXECUTING


@pytest.mark.anyio
@pytest.mark.parametrize("end", ["interrupt", "stop", None])
async def test_a_prompt_that_is_interrupted_before_it_was_read(claude, sent, button, end):  # noqa: F811
    """So early, Claude Code writes no interruption: only the button tells of it."""
    await at_work(claude)
    if not end:
        claude.write(turn_end("s2"))
        await claude.hook("Stop")
        await until(lambda: claude.agent().status == AgentStatus.IDLE)
        await claude.quiet()
    async with claude.dispatcher._sync_locks[claude.id]:  # another import takes its time
        claude.write(*([ENDS[end]()] if end else []), user("u3", "Oops"))
        await claude.hook("UserPromptSubmit")
        assert claude.agent().status == AgentStatus.EXECUTING
        wait_with(claude)
        await button()
    await until(lambda: "Oops" in claude.chat() and sent)
    await claude.quiet()
    assert claude.agent().status == AgentStatus.IDLE
    assert sent == ["Later"]


@pytest.mark.anyio
@pytest.mark.parametrize("own_batch", [True, False])
@pytest.mark.parametrize("error, text", [
    ("rate_limit", LIMIT), ("server_error", "API Error: Overloaded"), ("invalid_request", "Prompt is too long")])
async def test_an_error_of_the_api_ends_the_turn(claude, sent, error, text, own_batch):  # noqa: F811
    """No Stop comes then, and what waits isn't sent: it would be refused, too."""
    await at_work(claude)
    wait_with(claude)
    if own_batch:
        claude.write(refused("e2", error, text), duration("d2"))
        await claude.hook("StopFailure", error=error)
    else:
        async with claude.dispatcher._sync_locks[claude.id]:
            claude.write(user("i2", INTERRUPTED), user("u3", "Again"), refused("e3", error, text), duration("d3"))
            await claude.hook("UserPromptSubmit")
            await claude.hook("StopFailure", error=error)
    await until(lambda: text in claude.chat(MessageRole.SYSTEM))
    await claude.quiet()
    assert claude.agent().status == AgentStatus.IDLE
    assert sent == []
    assert [kind for kind, _ in claude.events if kind == "agent_stream_end"]


@pytest.mark.anyio
async def test_an_error_that_claude_code_gets_over_ends_nothing(claude, sent):  # noqa: F811
    """After "Prompt is too long" it makes the prompt shorter and goes on."""
    await at_work(claude)
    claude.write(refused("e2", "invalid_request", "Prompt is too long"))
    claude.dispatcher.wake_sync(claude.id)
    await asyncio.sleep(0.1)
    claude.write(says("a2", "It works."), calls("t3"))
    await claude.hook("PreToolUse", tool_name="Read", tool_use_id="t3")
    await until(lambda: claude.chat()[-2:] == ["It works.", CALL])
    assert claude.agent().status == AgentStatus.EXECUTING
    assert "Prompt is too long" not in claude.chat(MessageRole.SYSTEM)


@pytest.mark.anyio
@pytest.mark.parametrize("end", ENDS)
async def test_the_notice_of_a_task_begins_a_turn(claude, sent, end):  # noqa: F811
    """Claude Code gives it to Claude as soon as the turn is over."""
    await at_work(claude)
    wait_with(claude)
    claude.events.clear()
    claude.write(ENDS[end](), notice("n3"))
    await claude.hook("UserPromptSubmit")
    await claude.hook("Stop")
    await until(lambda: claude.db.query(Message).filter(Message.jsonl_uuid.in_(["i2", "s2"])).count() or claude.db.rollback())
    await claude.quiet()
    assert claude.agent().status == AgentStatus.EXECUTING
    assert "IDLE" not in [d["status"] for kind, d in claude.events if kind == "agent_update"]
    assert sent == []

    claude.write(says("a3", "The task is done."), turn_end("s3"))
    await claude.hook("Stop")
    await until(lambda: sent)
    assert sent == ["Later"]
    assert shown(claude)[-3:] == ["The task is done.", "stop hook summary", "Later"]
    assert not [text for text in shown(claude) if "task-notification" in text or not text]


@pytest.mark.anyio
async def test_a_command_with_an_exclamation_mark_is_no_turn(claude, sent):  # noqa: F811
    await at_work(claude)
    claude.write(says("a2", "Done"), turn_end("s2"), user("b1", "<bash-input>ls</bash-input>"),
                 user("b2", "<bash-stdout>x</bash-stdout><bash-stderr></bash-stderr>"))
    await claude.hook("Stop")
    await until(lambda: "Done" in claude.chat())
    await claude.quiet()
    assert claude.agent().status == AgentStatus.IDLE


@pytest.mark.anyio
@pytest.mark.parametrize("last", ["withdrawn", "refused", "killed"])
async def test_an_adopted_session_whose_last_turn_never_ended_rests(claude, last):  # noqa: F811
    session = "5e551000-0000-4000-8000-000000000002"
    claude.write(user("h1", "One"), says("h2", "Yes."), turn_end("h3"), user("h4", "Two"), *{
        "withdrawn": [], "refused": [refused("e2", "server_error", "API Error"), duration("d2")], "killed": [calls("t2")],
    }[last], path=claude.transcript(session))
    claude.dispatcher._cancel_sync_task(claude.id)
    agent = claude.agent()
    agent.session_id, agent.sync_last_offset, agent.sync_last_turn_count, agent.sync_last_content_hash = session, 0, 0, ""
    claude.db.commit()
    claude.dispatcher.start_session_sync(claude.id, session, str(claude.cwd))
    claude.dispatcher.wake_sync(claude.id)
    await until(lambda: "Two" in claude.chat())
    await claude.quiet()
    assert claude.agent().status == AgentStatus.IDLE


@pytest.mark.anyio
@pytest.mark.parametrize("late", [0.0, 0.1, None], ids=["at once", "late", "never"])
async def test_what_is_sent_with_an_interrupt_stands_below_it(claude, sent, button, late):  # noqa: F811
    await at_work(claude)
    wait_with(claude)
    if late == 0.0:
        button.writes = [user("i2", INTERRUPTED)]
    await button()
    if late:
        await asyncio.sleep(late)
        assert sent == []
        claude.write(user("i2", INTERRUPTED))
    await until(lambda: sent)
    assert shown(claude)[-2:] == [CALL if late is None else INTERRUPTED[1:-1], "Later"]


@pytest.mark.anyio
async def test_old_errors_are_not_added_to_the_chat(claude):  # noqa: F811
    """Earlier versions left them out. The look at the whole transcript finds
    them there and not in the database."""
    claude.write(user("u2", "Go on"), refused("e2", "server_error", "API Error"), duration("d2"),
                 user("u3", "Again"), says("a3", "Now it works."), turn_end("s3"))
    await claude.hook("Stop")
    await until(lambda: claude.chat()[-1] == "Now it works.")
    await claude.quiet()
    [row] = claude.db.query(Message).filter(Message.jsonl_uuid == "e2").all()
    claude.db.delete(row)
    claude.db.commit()
    before = claude.chat(*MessageRole)
    await claude.dispatcher._drain_session_sync(claude.id, run_compact_full_scan=True)
    claude.write(user("u4", "Thanks"), says("a4", "Welcome."), turn_end("s4"))
    await claude.hook("Stop")
    await until(lambda: claude.chat()[-1] == "Welcome.")
    assert [text for text in claude.chat(*MessageRole)[len(before):] if text != "stop hook summary"] == ["Thanks", "Welcome."]
    assert claude.db.query(Message).filter(Message.jsonl_uuid == "e2").count() == 0


def test_the_parser_gives_signals_only_to_the_sync(tmp_path):
    path = tmp_path / "t.jsonl"
    entries = [user("u1", "Go"), says("a1", "First."), notice("n1"), says("a2", "Second."), refused("e1", "invalid_request", "Too long"),
               says("a3", "Third."), refused("e2", "invalid_request", "Too long"), duration("d1"), notice("n2")]
    transcript = Transcript()
    with open(path, "a") as f:
        for entry in entries:
            f.write(json.dumps(entry) + "\n")
            f.flush()
            assert transcript.turns(str(path)) == parse_session_turns(str(path), signals=True)
    turns = parse_session_turns(str(path))
    assert [(role, text, uuid, kind) for role, text, _, uuid, kind, _ in turns] == [
        ("user", "Go", "u1", None), ("assistant", "First.\n\nSecond.\n\nThird.", "a1", "text"),
        ("system", "Too long", "e2", "api_error")]
    signals = [turn[3] for turn in parse_session_turns(str(path), signals=True) if turn[4] == "turn_signal"]
    assert signals == ["n1", "n2"]


def test_a_template_from_before_gets_the_hook_for_errors(monkeypatch):
    template = json.loads(agents._DEFAULT_AGENT_HOOKS_JSON.replace("{{BASE_URL}}", "http://localhost:1/api/hooks"))
    del template["StopFailure"]
    monkeypatch.setattr(agents, "_load_agent_hooks_template", lambda url, script: template)
    hooks = agents._agent_hooks()
    [[hook]] = [group["hooks"] for group in hooks["StopFailure"]]
    assert hook["url"].endswith("/agent-stop")
    assert hooks["StopFailure"] == hooks["Stop"]
