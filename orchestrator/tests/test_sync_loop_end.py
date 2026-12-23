"""How the sync loop of an agent ends, and what it does when its transcript is
gone, shorter or without the hooks that should have come."""

import os

import pytest

import sync_engine
from models import Agent, AgentStatus, Message, MessageRole
from tests.test_sync_loop import END, _entry, _text, _user, loop  # noqa: F401 — loop is a fixture

RESULT = _entry("result", "r1", 20, subtype="success")


@pytest.fixture()
def pushes(monkeypatch):
    sent = []
    monkeypatch.setattr("notify.send_push_notification", lambda title, body, url, channel: sent.append(body))
    monkeypatch.setattr("main.app.state.permission_manager", None, raising=False)
    return sent


def _change(loop, **fields):
    db = loop.session()
    agent = db.get(Agent, loop.id)
    for name, value in fields.items():
        setattr(agent, name, value)
    db.commit()
    db.close()


def _run(loop):
    """The whole loop, as start_session_sync does it."""
    loop.dispatcher.start_session_sync(loop.id, "s1", str(loop.path))
    loop.task = loop.dispatcher._sync_tasks[loop.id]


@pytest.mark.anyio
@pytest.mark.parametrize("alive", [True, False])
@pytest.mark.parametrize("muted", [False, True])
async def test_the_session_ends(loop, pushes, monkeypatch, alive, muted):
    monkeypatch.setattr("agent_dispatcher._is_cli_session_alive", lambda path, pane: alive)
    _change(loop, muted=muted)
    _run(loop)
    loop.write(*END, RESULT)
    if alive:
        await loop.until(lambda: loop.agent().status == AgentStatus.IDLE)
        await loop.polls()
        assert not loop.task.done() and pushes == []
        return
    await loop.until(loop.task.done)
    assert loop.agent().status == AgentStatus.STOPPED
    assert loop.chat()[-1] == "FINAL ANSWER"
    assert loop.chat(MessageRole.SYSTEM)[-1] == "CLI session ended — sync stopped"
    assert pushes == ([] if muted else ["CLI session ended — sync complete"])
    assert loop.id not in loop.dispatcher._sync_tasks


@pytest.mark.anyio
@pytest.mark.parametrize("status", [AgentStatus.IDLE, AgentStatus.EXECUTING])
async def test_an_error_in_the_loop_is_shown(loop, pushes, monkeypatch, status):
    """An agent at work is left alone: its next hook starts the loop again."""
    async def fail(*args, **kwargs):
        raise RuntimeError("no space left")

    scan = sync_engine.sync_full_scan
    monkeypatch.setattr(sync_engine, "sync_full_scan", fail)
    _change(loop, status=status)
    loop.dispatcher._generating_agents.add(loop.id)
    _run(loop)
    await loop.until(loop.task.done)
    idle = status == AgentStatus.IDLE
    assert loop.agent().status == (AgentStatus.ERROR if idle else AgentStatus.EXECUTING)
    db = loop.session()
    said = [m.content for m in db.query(Message).filter(Message.role == MessageRole.SYSTEM)]
    db.close()
    assert ["Sync loop crashed" in text for text in said] == ([True] if idle else [])
    assert loop.id not in loop.dispatcher._generating_agents

    monkeypatch.setattr(sync_engine, "sync_full_scan", scan)
    assert loop.dispatcher.wake_sync(loop.id) is not idle
    loop.dispatcher._cancel_sync_task(loop.id)


@pytest.mark.anyio
@pytest.mark.parametrize("gone", [False, True], ids=["stopped", "deleted"])
async def test_the_loop_of_an_ended_agent_ends(loop, pushes, gone):
    loop.write(*END)
    _run(loop)
    await loop.until(lambda: loop.agent().status == AgentStatus.IDLE)
    if gone:
        db = loop.session()
        db.query(Message).delete()
        db.delete(db.get(Agent, loop.id))
        db.commit()
        db.close()
    else:
        _change(loop, status=AgentStatus.STOPPED)
    await loop.until(loop.task.done)
    assert loop.id not in loop.dispatcher._sync_contexts


@pytest.mark.anyio
async def test_a_transcript_that_is_away_for_a_while(loop, pushes):
    """E.g. on a disk that comes back."""
    path = loop.path / "s1.jsonl"
    _run(loop)
    await loop.polls(1)
    path.rename(loop.path / "away")
    await loop.until(lambda: loop.ctx().getsize_error_count > 5)
    (loop.path / "away").rename(path)
    loop.write(*END)
    await loop.until(lambda: loop.pushes)
    assert loop.chat()[-1] == "FINAL ANSWER"
    assert loop.ctx().getsize_error_count == 0


@pytest.mark.anyio
async def test_a_transcript_that_was_written_anew_is_read_from_its_start(loop, pushes):
    """What is in it already is not shown twice."""
    loop.write(*END)
    _run(loop)
    await loop.until(lambda: loop.pushes)
    loop.write(_user("u1", "do it", 1), _text("a1", "FINAL ANSWER", 10), mode="w")
    await loop.until(lambda: loop.ctx().last_offset == os.path.getsize(loop.path / "s1.jsonl"))
    loop.write(_user("u2", "go on", 15), _text("a2", "DONE", 16), _entry("system", "s2", 17, subtype="stop_hook_summary"))
    await loop.hook()
    await loop.until(lambda: len(loop.pushes) == 2)
    assert loop.chat().count("FINAL ANSWER") == 1 and loop.chat()[-1] == "DONE"
