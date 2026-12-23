"""The sync loop without hooks: after a restart, and at its 5-minute poll.

A hook that comes while the backend is down is lost. If it was the Stop hook,
nothing told the loop about the end of the turn: the scan at startup and the
poll saw it, but only logged it, and the answer stayed out of the chat until
the next hook. These tests run the real loop with shorter waits.
"""

import asyncio
import json
import os
import threading
import time
import uuid
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from models import Agent, AgentMode, AgentStatus, Base, CCSession, Message, MessageRole, MessageStatus, Project
from route_helpers import session_signal_path, unlink_session_signals

POLL = 0.1  # seconds, for the 300 of the real loop
LOOK = 0.02  # for the 5 seconds after the start


def _entry(kind, uid, sec, **fields):
    return {"type": kind, "uuid": uid, "sessionId": "s1",
            "timestamp": f"2026-12-22T08:{sec // 60:02d}:{sec % 60:02d}.000Z", **fields}


def _user(uid, text, sec):
    return _entry("user", uid, sec, message={"role": "user", "content": text})


def _text(uid, text, sec):
    return _entry("assistant", uid, sec,
                  message={"id": f"m-{uid}", "content": [{"type": "text", "text": text}]})


def _tool(uid, sec, name="Bash", **tool_input):
    return _entry("assistant", uid, sec, message={"id": f"m-{uid}", "content": [
        {"type": "tool_use", "id": uid, "name": name, "input": tool_input or {"command": "ls"}}]})


def _stop(uid, sec):
    return _entry("system", uid, sec, subtype="stop_hook_summary")


START = [_user("u1", "do it", 1), _tool("t1", 2)]
END = [_text("a1", "FINAL ANSWER", 10), _stop("s1", 11)]


@pytest.fixture()
async def loop(monkeypatch, tmp_path):
    """An EXECUTING agent whose chat has START, and the loop to run on it."""
    import agent_dispatcher
    import sync_engine
    from display_writer import DISPLAY_DIR, _display_path

    # A file, so that the loop and the test have their own connections.
    engine = create_engine(f"sqlite:///{tmp_path}/test.db")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    for module in ("database", "display_writer", "sync_engine", "agent_dispatcher", "routers.hooks",
                   "cc_session_writer"):
        monkeypatch.setattr(f"{module}.SessionLocal", Session)
    monkeypatch.setattr("session_history.HISTORY_DIR", str(tmp_path / "history"))

    async def _quiet(*args, **kwargs):
        return 0
    monkeypatch.setattr("websocket.ws_manager.broadcast", _quiet)
    monkeypatch.setattr("websocket.emit_context_usage", _quiet)
    monkeypatch.setattr("routers.projects._refresh_resume_hint", _quiet)
    os.makedirs(DISPLAY_DIR, exist_ok=True)

    real_wait_for = asyncio.wait_for

    async def _wait_for(awaitable, timeout=None):
        return await real_wait_for(awaitable, {300: POLL, 5: LOOK}.get(timeout, timeout))
    monkeypatch.setattr(asyncio, "wait_for", _wait_for)

    path = tmp_path / "s1.jsonl"
    monkeypatch.setattr(agent_dispatcher, "_resolve_session_jsonl", lambda *a, **k: str(path))

    ad = agent_dispatcher.AgentDispatcher(MagicMock())
    pushes = []
    ad._is_agent_in_use = lambda *a: False
    ad._maybe_notify_message = lambda agent: pushes.append(agent.last_message_preview)
    ad._bump_unread_and_notify_interactive = lambda aid, body: pushes.append(body)

    agent_id = uuid.uuid4().hex[:12]
    db = Session()
    db.add(Project(name="loop-proj", display_name="LP", path=str(tmp_path)))
    db.flush()
    db.add(Agent(id=agent_id, project="loop-proj", name="Loop Agent", mode=AgentMode.AUTO,
                 status=AgentStatus.STARTING, model="claude-opus-4-7", session_id="s1"))
    db.commit()
    db.close()

    class Loop:
        dispatcher, id, session, path = ad, agent_id, Session, tmp_path

        def write(self, *entries, mode="a"):
            with open(path, mode) as f:
                f.writelines(json.dumps(e) + "\n" for e in entries)

        def start(self):
            """Like start_session_sync, after a start of the backend."""
            ad._sync_wake[agent_id] = asyncio.Event()
            self.task = asyncio.ensure_future(ad._sync_session_loop_inner(agent_id, "s1", str(tmp_path)))

        async def stop(self):
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

        async def polls(self, n=3):
            await asyncio.sleep(n * POLL + 0.05)

        async def until(self, done):
            for _ in range(300):
                if done():
                    return
                await asyncio.sleep(0.01)
            assert done()

        async def hook(self):
            ad.wake_sync(agent_id)
            await asyncio.sleep(0.1)

        def ctx(self):
            return ad._sync_contexts[agent_id]

        def get(self, model, key):
            db = Session()
            try:
                return db.get(model, key)
            finally:
                db.close()

        def agent(self):
            return self.get(Agent, agent_id)

        def chat(self, role=MessageRole.AGENT):
            """The shown messages, as the display file has them."""
            with open(_display_path(agent_id)) as f:
                shown = {m["id"]: m for m in map(json.loads, filter(str.strip, f)) if "id" in m}
            db = Session()
            try:
                return [m.content for m in db.query(Message).filter(
                    Message.agent_id == agent_id, Message.role == role).order_by(Message.display_seq)
                    if m.id in shown]
            finally:
                db.close()

    run = Loop()
    run.pushes = pushes
    run.write(*START, mode="w")
    ctx = sync_engine.SyncContext(agent_id=agent_id, session_id="s1", project_path=str(tmp_path),
                                  jsonl_path=str(path))
    await sync_engine.sync_import_new_turns(ad, ctx)
    assert run.agent().status == AgentStatus.EXECUTING
    yield run
    await run.stop()
    engine.dispose()
    if os.path.exists(_display_path(agent_id)):
        os.unlink(_display_path(agent_id))


@pytest.mark.anyio
async def test_answer_written_during_a_restart_arrives_without_a_hook(loop):
    loop.write(*END)
    loop.start()
    await loop.until(lambda: loop.pushes)
    assert loop.chat()[-1] == "FINAL ANSWER"
    assert loop.agent().status == AgentStatus.IDLE

    # Neither the next polls nor a late hook bring it a second time.
    await loop.polls()
    await loop.hook()
    assert loop.chat().count("FINAL ANSWER") == 1
    assert loop.pushes == ["FINAL ANSWER"]
    assert loop.agent().unread_count == 1


@pytest.mark.anyio
async def test_poll_imports_a_turn_whose_hook_was_lost(loop):
    loop.start()
    await loop.polls(1)
    loop.write(*END)
    await loop.until(lambda: loop.pushes)
    await loop.polls()
    assert loop.chat()[-1] == "FINAL ANSWER"
    assert loop.agent().status == AgentStatus.IDLE
    assert loop.pushes == ["FINAL ANSWER"]


@pytest.mark.anyio
async def test_text_that_can_still_grow_waits_for_its_end(loop):
    """The parser joins text entries of one turn. Half of it must not get in."""
    loop.write(_text("a1", "First half.", 10))
    loop.start()
    await loop.polls()
    assert "First half." not in loop.chat()

    loop.write(_text("a2", "Second half.", 900), _stop("s1", 901))
    await loop.until(lambda: loop.pushes)
    assert loop.chat()[-1] == "First half.\n\nSecond half."
    assert len(loop.pushes) == 1


@pytest.mark.anyio
async def test_the_signal_of_the_launch_ends_no_turn(loop):
    """It names this session, and stays until the loop is idle."""
    with open(session_signal_path(loop.id), "w") as f:
        f.write("s1")
    loop.write(_text("a1", "First half.", 10))
    loop.start()
    await loop.polls()
    unlink_session_signals(loop.id)
    assert "First half." not in loop.chat()


@pytest.mark.anyio
async def test_working_agent_is_not_set_to_idle(loop):
    """One turn ended during the restart and the next one runs already."""
    loop.write(*END, _user("u2", "and this", 20), _tool("t2", 21))
    loop.start()
    await loop.polls()
    assert loop.agent().status == AgentStatus.EXECUTING
    assert loop.pushes == []

    # Its next hook imports both turns, as ever.
    loop.write(_tool("t3", 30))
    await loop.hook()
    assert "FINAL ANSWER" in loop.chat()
    assert len(loop.pushes) == 1


@pytest.mark.anyio
async def test_late_entry_of_the_ended_turn_is_no_new_turn(loop):
    """Claude Code sometimes writes the answer after the end of the turn."""
    loop.write(END[1], END[0])
    loop.start()
    await loop.until(lambda: loop.pushes)
    assert loop.chat()[-1] == "FINAL ANSWER"
    assert loop.agent().status == AgentStatus.IDLE


@pytest.mark.anyio
async def test_long_call_shows_up_while_the_agent_goes_on(loop):
    loop.write(_text("a1", "Now the long run.", 10), _tool("t2", 11))
    loop.start()
    await loop.until(lambda: "Now the long run." in loop.chat())
    assert loop.agent().status == AgentStatus.EXECUTING
    assert loop.pushes == []


@pytest.mark.anyio
async def test_running_compaction_is_left_alone(loop):
    loop.start()
    await loop.polls(1)
    before = loop.chat(), loop.ctx().last_turn_count
    loop.ctx().compact_notified = True
    loop.write(_stop("s9", 5), mode="w")  # the file while it is written anew
    await loop.polls()
    assert (loop.chat(), loop.ctx().last_turn_count) == before
    assert loop.ctx().compact_notified
    assert loop.agent().status == AgentStatus.EXECUTING


@pytest.mark.anyio
async def test_old_gap_waits_for_a_hook_and_is_read_once(loop, monkeypatch):
    """A turn missing further up is no news: it would land at the bottom."""
    import jsonl_parser
    loop.write(START[0], _tool("t0", 1), *START[1:], mode="w")
    looks = []
    real = jsonl_parser.Transcript.turns
    monkeypatch.setattr(jsonl_parser.Transcript, "turns", lambda self, path: looks.append(path) or real(self, path))

    loop.start()
    await loop.polls(4)
    assert len(loop.chat()) == 1
    assert len(looks) == 1  # for all polls together
    await loop.hook()
    assert len(loop.chat()) == 2


@pytest.mark.anyio
@pytest.mark.parametrize("entries", [
    [_entry("system", "n1", 60, subtype="informational", content="Remote Control disconnected")],
    [_entry("system", "n1", 60, subtype="local_command", content="<local-command-stdout>Kept model as Opus</local-command-stdout>")],
    [_user("n1", "<bash-input>ls</bash-input>", 60), _user("n2", "<bash-stdout>x</bash-stdout><bash-stderr></bash-stderr>", 61)],
])
async def test_agent_that_did_nothing_stays_as_it_is(loop, entries):
    loop.write(*END)
    loop.start()
    await loop.until(lambda: loop.pushes)
    await loop.polls(1)
    before = loop.agent()
    loop.write(*entries)
    await loop.polls()
    after = loop.agent()
    assert after.status == AgentStatus.IDLE
    assert (after.last_message_preview, after.last_message_at) == ("FINAL ANSWER", before.last_message_at)

    # Nor does it hide an answer whose hook was lost.
    loop.write(_user("u2", "and this", 70), _text("a2", "SECOND ANSWER", 80), _stop("s2", 81))
    await loop.until(lambda: len(loop.pushes) == 2)
    assert loop.chat()[-1] == "SECOND ANSWER"


@pytest.mark.anyio
async def test_open_question_is_notified_once(loop):
    """After a restart the import can start before a question that is known."""
    ask = _tool("q1", 5, name="AskUserQuestion", questions=[{"question": "Which one?", "options": []}])
    loop.write(ask)
    loop.start()
    await loop.until(lambda: loop.pushes)
    assert loop.pushes == ["Which one?"]

    loop.ctx().last_turn_count = 0
    loop.write(_user("u2", "never mind", 9), _tool("t2", 10))
    await loop.until(lambda: len(loop.chat(MessageRole.USER)) == 2)
    await loop.polls(1)
    assert len(loop.pushes) == 1


# ---------------------------------------------------------------- token count


def _answer(uid, text, sec, **usage):
    entry = _text(uid, text, sec)
    entry["message"]["usage"] = usage
    return entry


@pytest.fixture()
def counts(monkeypatch):
    """The threads that counted a transcript, 0.3 s each: a long file."""
    import session_history
    threads = []
    real = session_history.UsageCount.totals

    def _slow(self, path):
        threads.append(threading.current_thread())
        time.sleep(0.3)
        return real(self, path)
    monkeypatch.setattr(session_history.UsageCount, "totals", _slow)
    return threads


@pytest.mark.anyio
async def test_chat_and_loop_do_not_wait_for_the_token_count(loop, counts):
    loop.write(_answer("a1", "FINAL ANSWER", 10, input_tokens=7, output_tokens=5), END[1])
    loop.start()
    await loop.until(lambda: counts)
    assert loop.chat()[-1] == "FINAL ANSWER"
    assert loop.agent().status == AgentStatus.IDLE
    assert loop.pushes == ["FINAL ANSWER"]

    longest, last = 0, time.monotonic()
    while loop.get(CCSession, "s1").total_output_tokens != 5:
        await asyncio.sleep(0.005)
        longest, last = max(longest, time.monotonic() - last), time.monotonic()
    assert longest < 0.25
    assert threading.main_thread() not in counts
    assert loop.get(CCSession, "s1").total_input_tokens == 7


@pytest.mark.anyio
async def test_rotation_uses_the_count_of_its_caller(loop, counts):
    from session_history import read_history
    from sync_engine import count_usage
    loop.write(_answer("a1", "FINAL ANSWER", 10, input_tokens=7, output_tokens=5), END[1])
    loop.start()
    await loop.until(lambda: loop.get(CCSession, "s1").total_output_tokens == 5)
    loop.write(_answer("a2", "one more", 20, input_tokens=1, output_tokens=2))
    await count_usage(loop.ctx())
    counts.clear()

    # An entry after the count: it must not be missing in the totals.
    for extra, reads, output in (([], 0, 7), ([_answer("a3", "late", 21, output_tokens=100)], 1, 107)):
        loop.write(*extra)
        ctx = loop.ctx()
        assert loop.dispatcher._rotate_agent_session(loop.id, "s1", loop.agent().project)
        loop.dispatcher._cancel_sync_task(loop.id)
        loop.dispatcher._sync_contexts[loop.id] = ctx
        assert len(counts) == reads
        assert read_history(loop.id)[-1]["usage"]["output_tokens"] == output


@pytest.mark.anyio
async def test_rotation_during_the_count_has_the_last_word(loop, counts):
    loop.write(*END)
    loop.start()
    await loop.polls(1)
    loop.write(_answer("a2", "one more", 20, output_tokens=2))
    counts.clear()
    drain = asyncio.ensure_future(loop.dispatcher._drain_session_sync(loop.id))
    await loop.until(lambda: counts)
    assert loop.dispatcher._rotate_agent_session(loop.id, "s2", loop.agent().project)
    loop.dispatcher._cancel_sync_task(loop.id)
    await drain
    assert loop.get(CCSession, "s1").end_reason == "rotation"
    assert loop.get(CCSession, "s1").total_output_tokens == 2


@pytest.mark.anyio
async def test_tokens_are_recorded_if_the_agent_is_stopped_during_the_count(loop, counts):
    loop.write(_answer("a1", "FINAL ANSWER", 10, output_tokens=5), END[1])
    loop.start()
    await loop.until(lambda: loop.pushes and counts)
    await loop.stop()
    assert loop.get(CCSession, "s1").total_output_tokens == 0
    await loop.until(lambda: loop.get(CCSession, "s1").total_output_tokens == 5)


@pytest.mark.anyio
async def test_a_slow_count_does_not_replace_a_later_one(loop, monkeypatch):
    import session_history
    from sync_engine import count_usage, counted_usage
    waits = [0.3, 0]

    def _count(self, path):
        wait = waits.pop(0)
        time.sleep(wait)
        return {"output": wait}
    monkeypatch.setattr(session_history.UsageCount, "totals", _count)
    loop.start()
    await loop.polls(1)
    ctx = loop.ctx()
    slow = asyncio.ensure_future(count_usage(ctx))
    await asyncio.sleep(0.1)
    loop.write(_tool("t2", 3))
    assert await count_usage(ctx) == {"output": 0}
    assert await slow == {"output": 0.3}
    assert counted_usage(ctx, ctx.jsonl_path) == {"output": 0}


def test_memory_of_a_big_transcript_is_given_back(monkeypatch, tmp_path):
    import jsonl_parser
    calls = []
    monkeypatch.setattr(jsonl_parser, "_give_memory_back", lambda: calls.append(1))
    path = tmp_path / "s1.jsonl"
    path.write_text("".join(json.dumps(e) + "\n" for e in START + END))
    turns = jsonl_parser.parse_session_turns(str(path))
    assert calls == []
    monkeypatch.setattr(jsonl_parser, "_TRIM_ABOVE", 100)
    assert jsonl_parser.parse_session_turns(str(path)) == turns
    assert calls == [1]


def test_system_without_malloc_trim(monkeypatch):
    import jsonl_parser
    jsonl_parser._give_memory_back()
    monkeypatch.setattr(jsonl_parser.ctypes, "CDLL", lambda name: object())
    jsonl_parser._give_memory_back()


def _question(**tool_input):
    return _tool("q1", 5, name="AskUserQuestion", **tool_input)


@pytest.mark.anyio
@pytest.mark.parametrize("odd", [
    _tool("x1", 5, name="Grep", pattern=404),
    _tool("x1", 5, name="Grep", pattern=None),
    _tool("x1", 5, name="Bash", command=["ls", "-l"]),
    _tool("x1", 5, name="Bash", description=None, command="ls"),
    _tool("x1", 5, name="Read", file_path=None),
    _tool("x1", 5, name="Edit", file_path=7),
    _tool("x1", 5, name="Skill", skill=None, args=3),
    _entry("assistant", "x1", 5, message={"id": "m-x1", "content": [
        {"type": "tool_use", "id": "x1", "name": "Bash", "input": "ls"}]}),
    _question(questions="Which one?"),
    _question(questions=["Which one?"]),
    _question(questions=[{"question": None}]),
    _tool("p1", 5, name="ExitPlanMode", plan=["step 1"]),
    _entry("assistant", "x1", 5, message={"id": "m-x1", "content": None}),
    _entry("assistant", "x1", 5, message={"id": "m-x1", "content": [{"type": "text", "text": None}]}),
    _entry("assistant", "x1", 5, message=None),
    _entry("user", "x1", 5, message="hi"),
    ["not", "an", "entry"],
    404,
    _text("x1", "half of an emoji: \ud83d", 5),
    _user("x1", "half of an emoji: \ud83d", 5),
], ids=lambda odd: json.dumps(odd.get("message") if isinstance(odd, dict) else odd)[:90])
async def test_odd_entry_does_not_end_the_chat(loop, odd):
    """What the transcript holds is up to Claude Code and the model."""
    loop.start()
    await loop.polls(1)
    loop.write(odd, *END)
    await loop.hook()
    await loop.until(lambda: loop.task.done() or loop.agent().status == AgentStatus.IDLE)
    assert not loop.task.done(), loop.task.exception()
    assert any(text.endswith("FINAL ANSWER") for text in loop.chat())


# ---------------------------------------------------------------------------
# What the user types while the agent works
# ---------------------------------------------------------------------------

def _typed_meanwhile(uid, prompt, sec, origin="human", mode="prompt"):
    """Claude Code gives it to the model between two calls. It writes no user
    entry, only this one, with the time at which the user sent it."""
    return {**_entry("attachment", uid, sec), "attachment": {
        "type": "queued_command", "prompt": prompt, "commandMode": mode, "origin": {"kind": origin}}}


@pytest.mark.anyio
async def test_text_typed_in_the_terminal_meanwhile_is_in_the_chat(loop):
    loop.start()
    await loop.polls(1)
    loop.write(_tool("t2", 5), _typed_meanwhile("q1", "use the small set", 3), _tool("t3", 6))
    await loop.hook()
    assert loop.chat(MessageRole.USER) == ["do it", "use the small set"]
    assert loop.agent().status == AgentStatus.EXECUTING
    loop.write(*END)
    await loop.hook()
    assert loop.chat(MessageRole.USER) == ["do it", "use the small set"]


@pytest.mark.anyio
async def test_web_message_that_got_there_meanwhile_is_delivered(loop):
    db = loop.session()
    db.add(Message(id="web1", agent_id=loop.id, role=MessageRole.USER, content="use the small set",
                   source="web", status=MessageStatus.SENT))
    db.commit()
    db.close()
    loop.start()
    await loop.polls(1)
    loop.write(_typed_meanwhile("q1", "use the small set", 3), _tool("t2", 5))
    await loop.hook()
    message = loop.get(Message, "web1")
    assert (message.status, message.jsonl_uuid) == (MessageStatus.COMPLETED, "q1")
    assert message.delivered_at


@pytest.mark.anyio
@pytest.mark.parametrize("last", [[], [_tool("t2", 5)]], ids=["at the end", "before a call"])
async def test_text_typed_meanwhile_during_a_restart(loop, last):
    loop.write(_typed_meanwhile("q1", "use the small set", 3), *last)
    loop.start()
    await loop.polls(1)
    await loop.hook()
    assert loop.chat(MessageRole.USER) == ["do it", "use the small set"]


@pytest.mark.anyio
async def test_old_text_typed_meanwhile_does_not_land_at_the_end_of_the_chat(loop):
    """Chats from before it was imported: it is missing further up."""
    old = [_typed_meanwhile("q1", "long ago", 3), _tool("t2", 5), *END]
    loop.write(*old)
    loop.start()
    await loop.polls(1)
    await loop.hook()
    await loop.stop()
    db = loop.session()
    db.query(Message).filter(Message.jsonl_uuid == "q1").delete()
    db.get(Agent, loop.id).sync_last_turn_count -= 1
    db.commit()
    db.close()
    before = loop.chat()

    loop.start()
    await loop.polls(2)
    loop.write(_user("u2", "and now?", 20), _tool("t3", 21))
    await loop.hook()
    assert loop.chat(MessageRole.USER) == ["do it", "and now?"]
    assert loop.chat()[:len(before)] == before


# ---------------------------------------------------------------------------
# Busy or not
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_a_job_that_waits_for_the_end_of_the_turn_fires(loop):
    from attention.conditions import evaluate
    condition, memo = {"signal": "agent.is_generating", "op": "became", "value": False, "agent_id": loop.id}, {}

    def fires():
        db = loop.session()
        try:
            return evaluate(condition, db, memo)
        finally:
            db.close()
    loop.start()
    assert not fires()
    loop.write(*END)
    await loop.hook()
    assert loop.agent().status == AgentStatus.IDLE
    assert fires()
    assert not fires()


@pytest.mark.anyio
async def test_no_message_is_sent_at_a_rate_limit(loop, monkeypatch):
    """Not even if the turn began before the last restart."""
    from display_writer import pre_sent_create
    sent = []
    monkeypatch.setattr("agent_dispatcher.send_tmux_message", lambda pane, text: sent.append(text) or True)
    monkeypatch.setattr("agent_dispatcher.capture_tmux_pane", lambda pane: "")
    monkeypatch.setattr("agent_dispatcher._build_tmux_claude_map", lambda: {
        "%5": {"is_orchestrator": False, "session_name": f"td-{loop.id[:8]}", "cwd": str(loop.path)}})
    db = loop.session()
    db.get(Agent, loop.id).tmux_pane = "%5"
    db.commit()
    db.close()
    pre_sent_create(loop.id, {"id": "q" + loop.id[1:], "role": "USER", "content": "next step", "source": "web",
                              "status": "queued", "created_at": "2026-12-22T08:00:05+00:00",
                              "scheduled_at": None, "metadata": None})
    monkeypatch.setattr(loop.dispatcher, "start_session_sync", lambda *a, **k: loop.start())
    monkeypatch.setattr("agent_dispatcher.CONFIRM_SECONDS", 0.1)
    loop.dispatcher._recover_agents()
    await loop.polls(1)
    loop.write(_entry("assistant", "r1", 9, isApiErrorMessage=True, error="rate_limit", message={
        "id": "m-r1", "content": [{"type": "text", "text": "You've hit your limit"}]}))
    await loop.hook()
    await loop.polls()
    assert loop.agent().status == AgentStatus.IDLE
    assert sent == []

    loop.write(_user("u2", "go on", 15), *END)
    await loop.hook()
    await loop.until(lambda: sent)
    assert sent == ["next step"]
