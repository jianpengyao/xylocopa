"""What the dispatcher does every two seconds, seen from the agents and tasks."""

from datetime import datetime, timedelta, timezone

import pytest

from models import Agent, AgentStatus, Message, MessageRole, MessageStatus, Task, TaskStatus
from tests.background import until
from tests.test_agent_recovery import A, B, _waiting, add_agent, claude, dispatcher  # noqa: F401 — fixtures

NOW = datetime.now(timezone.utc)


@pytest.fixture()
def pushes(monkeypatch):
    sent = []
    monkeypatch.setattr("notify.send_push_notification",
                        lambda title, body, url, channel: sent.append((channel, title, body, url)))
    return sent


@pytest.mark.anyio
async def test_an_agent_that_lost_its_pane_finds_it_by_its_name(
        db_session, dispatcher, claude, add_agent, tmp_path):
    """Two more run in the project. That was "ambiguous", and after half a minute
    the agent counted as ended, and its task as done, while it was at work."""
    claude.pane("mine", tmp_path / "app")
    claude.pane("td-bbbb1111", tmp_path / "app")  # starts, and is not in the database yet
    pane = claude.pane("td-aaaa1111", tmp_path / "app")
    agent = add_agent(A)
    await dispatcher._tick(db_session)
    assert (agent.status, agent.tmux_pane) == (AgentStatus.IDLE, pane)


@pytest.mark.anyio
async def test_an_agent_without_a_pane_gets_none_of_another_agent(
        db_session, dispatcher, claude, add_agent, tmp_path):
    claude.pane("td-bbbb1111", tmp_path / "app")
    agent = add_agent(A)
    db_session.add(Message(agent_id=A, role=MessageRole.USER, content="go on", status=MessageStatus.EXECUTING))
    db_session.commit()
    ticks = 0
    while agent.status == AgentStatus.IDLE and ticks < 50:
        assert agent.tmux_pane is None
        await dispatcher._tick(db_session)
        ticks += 1
    assert (agent.status, ticks) == (AgentStatus.STOPPED, dispatcher._max_idle_no_pane_retries)
    assert db_session.query(Message).filter(Message.role == MessageRole.USER).one().status == MessageStatus.FAILED


@pytest.mark.anyio
async def test_the_users_own_tmux_session_is_found(db_session, dispatcher, claude, add_agent, tmp_path):
    """An agent that was taken over there."""
    claude.pane("elsewhere", tmp_path)
    pane = claude.pane("mine", tmp_path / "app")
    agent = add_agent(A)
    await dispatcher._tick(db_session)
    assert agent.tmux_pane == pane


@pytest.mark.anyio
async def test_a_scheduled_message_waits_if_the_pane_is_gone(
        db_session, dispatcher, claude, add_agent, tmp_path):
    from display_writer import pre_sent_list
    agent = add_agent(A, pane="%9999")
    _waiting(A, "later", status="scheduled", scheduled_at="2026-12-22T08:00:06+00:00")
    dispatcher._dispatch_tmux_scheduled(db_session)
    assert agent.tmux_pane is None
    pane = claude.pane("td-aaaa1111", tmp_path / "app")
    await dispatcher._tick(db_session)
    await dispatcher._tick(db_session)
    await until(lambda: claude.typed("td-aaaa1111"))
    assert (agent.tmux_pane, claude.typed("td-aaaa1111"), pre_sent_list(A)) == (pane, ["later"], [])


@pytest.mark.anyio
async def test_a_snooze_ends(db_session, dispatcher, add_agent, monkeypatch):
    told = []

    async def _broadcast(kind, data):
        told.append((kind, data.get("agent_id") or data.get("task_ids")))
    monkeypatch.setattr("websocket.ws_manager.broadcast", _broadcast)
    for name, end in {"past": NOW - timedelta(minutes=1), "next": NOW + timedelta(hours=1)}.items():
        add_agent(f"{name}00000000", AgentStatus.STOPPED, deferred_to=end)
        db_session.add(Task(id=f"{name}-task", title="t", project_name="app", deferred_to=end))
    db_session.commit()
    await dispatcher._tick(db_session)
    await dispatcher._tick(db_session)
    db_session.expire_all()
    assert [a.id for a in db_session.query(Agent).filter(Agent.deferred_to.is_not(None))] == ["next00000000"]
    assert [t.id for t in db_session.query(Task).filter(Task.deferred_to.is_not(None))] == ["next-task"]
    assert told == [("agent_update", "past00000000"), ("tasks_invalidated", ["past-task"])]


@pytest.mark.anyio
async def test_a_reminder_comes_once(db_session, dispatcher, pushes):
    past = NOW - timedelta(minutes=1)
    for task_id, status, at in (("due", TaskStatus.INBOX, past), ("runs", TaskStatus.EXECUTING, past),
                                ("done", TaskStatus.COMPLETE, past), ("later", TaskStatus.INBOX, NOW + timedelta(hours=1))):
        db_session.add(Task(id=task_id, title=f"Task {task_id}", project_name="app", status=status, notify_at=at))
    db_session.commit()
    await dispatcher._tick(db_session)
    await dispatcher._tick(db_session)
    assert sorted(pushes) == [("notify_at", "Still in your Inbox", "Task due", "/tasks/due"),
                              ("notify_at", "Still working", "Task runs", "/tasks/runs")]
