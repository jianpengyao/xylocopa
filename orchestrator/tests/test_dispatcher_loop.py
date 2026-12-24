"""The dispatcher's loop: it goes on after any failure, and /api/health tells
when it does not."""

import asyncio
from datetime import timedelta
from unittest.mock import MagicMock

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

import agent_dispatcher
from agent_dispatcher import AgentDispatcher
from models import Task, TaskStatus
from tests.background import until
from utils import utcnow
from worker_manager import WorkerManager

FULL = OperationalError("COMMIT", {}, Exception("database or disk is full"))


@pytest.fixture()
def dispatcher(db_engine, monkeypatch):
    monkeypatch.setattr("agent_dispatcher.SessionLocal",
                        sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False))
    monkeypatch.setattr("thumbnails.backfill_thumbnails", lambda: None)
    monkeypatch.setattr("asset_index.startup_catch_up", lambda: None)
    d = AgentDispatcher(MagicMock(spec=WorkerManager))
    d._recover_agents = MagicMock()
    return d


@pytest.fixture()
def pauses(monkeypatch):
    """The seconds between the ticks, which don't pass here."""
    seconds, sleep = [], asyncio.sleep

    async def no_sleep(wanted):
        seconds.append(wanted)
        await sleep(0)

    monkeypatch.setattr(agent_dispatcher.asyncio, "sleep", no_sleep)
    return seconds


@pytest.mark.anyio
async def test_the_loop_survives_any_number_of_failed_ticks(dispatcher, pauses):
    """Twenty seconds of a full disk ended the loop for good."""
    ticks = 0

    async def tick(db):
        nonlocal ticks
        ticks += 1
        if ticks == 52:
            dispatcher.stop()
        if ticks <= 50:
            raise FULL

    dispatcher._tick = tick
    await dispatcher.run()

    assert ticks == 52
    failing, working = pauses[:50], pauses[50:]
    assert failing == sorted(failing) and failing[0] > 2 and failing[-1] == 60
    assert working == [2, 2]


@pytest.mark.anyio
async def test_a_failed_recovery_is_tried_again(dispatcher, pauses):
    """A database that was locked at the start left Tidier without a dispatcher."""
    dispatcher._recover_agents.side_effect = [FULL, None]

    async def tick(db):
        dispatcher.stop()

    dispatcher._tick = tick
    await dispatcher.run()

    assert dispatcher._recover_agents.call_count == 2


@pytest.mark.anyio
async def test_health_tells_that_the_dispatcher_does_not_tick(client, dispatcher, pauses, monkeypatch):
    import main
    monkeypatch.setattr(main.app.state, "agent_dispatcher", dispatcher, raising=False)

    async def health():
        answer = await client.get("/api/health")
        assert answer.status_code == 200  # run.sh and the offline page ask for no more
        return answer.json()["dispatcher"], answer.json()["status"]

    async def good_tick(db):
        dispatcher.stop()

    async def broken_from_the_start(db):
        dispatcher.stop()
        raise FULL

    dispatcher._tick = broken_from_the_start
    await dispatcher.run()
    assert (await health())[0] == "starting"  # an update waits for "ok"

    dispatcher._tick = good_tick
    await dispatcher.run()
    assert (await health())[0] == "ok"

    async def bad_tick(db):
        dispatcher._last_good_tick -= 200  # so long ago
        dispatcher.stop()
        raise FULL

    dispatcher._tick = bad_tick
    await dispatcher.run()
    assert await health() == ("error", "degraded")

    dispatcher._tick = good_tick
    await dispatcher.run()
    assert (await health())[0] == "ok"


def test_a_reminder_goes_out_once_even_if_it_can_not_be_saved(db_session, sample_project, dispatcher, monkeypatch):
    """The push went out before the commit, so with a full disk again on every tick."""
    pushes = []
    monkeypatch.setattr("notify.notify", lambda *a, **k: pushes.append(a[3]))
    db_session.add(Task(title="Call back", project_name=sample_project.name, status=TaskStatus.INBOX,
                        notify_at=utcnow() - timedelta(minutes=5)))
    db_session.commit()

    commit = db_session.commit
    monkeypatch.setattr(db_session, "commit", MagicMock(side_effect=FULL))
    for _ in range(3):
        with pytest.raises(OperationalError):
            dispatcher._check_scheduled_tasks(db_session)
            db_session.commit()
        db_session.rollback()
    assert pushes == []

    monkeypatch.setattr(db_session, "commit", commit)
    dispatcher._check_scheduled_tasks(db_session)
    dispatcher._check_scheduled_tasks(db_session)
    assert pushes == ["Call back"]


@pytest.fixture()
def assistant_jobs(db_session, dispatcher, monkeypatch):
    """Two assistant jobs that are due: create a task, then ask Claude. Yields
    the events "Claude was asked" and "Claude may answer"."""
    import json
    import threading

    from models import AttentionJob

    asked, go_on = threading.Event(), threading.Event()

    def claude(prompt):
        asked.set()
        go_on.wait(10)
        return 0, "All is well", ""

    monkeypatch.setattr("attention.actions._claude_p", claude)
    monkeypatch.setattr("notify.notify", lambda *a, **k: "SEND")
    monkeypatch.setattr(dispatcher, "_dispatch_pending_messages", MagicMock())
    for number, (action, config) in enumerate([("dispatch_task", {"title": "Weekly check"}),
                                               ("run_prompt", {"prompt": "What did my agents do?"})]):
        db_session.add(AttentionJob(
            kind="reminder", title=action, status=AttentionJob.STATUS_ACTIVE, max_fires=1,
            trigger_type="at", trigger_config=json.dumps({"at": "2026-01-01T00:00:00"}),
            action_type=action, action_config=json.dumps(config),
            next_run_at=utcnow() - timedelta(minutes=5 - number)))
    db_session.commit()
    yield asked, go_on
    go_on.set()


@pytest.mark.anyio
async def test_a_job_that_asks_claude_does_not_hold_up_the_queue(db_session, dispatcher, assistant_jobs):
    """Claude takes up to three minutes. Until then no queued task started, and
    after a job that wrote something nobody else could write, either."""
    from models import AttentionJob
    asked, go_on = assistant_jobs

    await asyncio.wait_for(dispatcher._tick(db_session), 5)
    await until(asked.is_set)
    await asyncio.wait_for(dispatcher._tick(db_session), 5)  # and doesn't ask a second time

    db_session.expire_all()
    assert db_session.query(Task).one().title == "Weekly check"
    db_session.execute(text("PRAGMA busy_timeout=100"))
    db_session.query(Task).update({"title": "Weekly check, renamed"})
    db_session.commit()

    go_on.set()
    await until(dispatcher._attention_pass.done)
    db_session.expire_all()
    assert {(j.fire_count, j.status) for j in db_session.query(AttentionJob)} == {(1, AttentionJob.STATUS_DONE)}


@pytest.mark.anyio
async def test_an_assistant_reminder_waits_until_the_database_can_be_written(db_session, sample_project, monkeypatch):
    """With a full disk it was pushed on every tick."""
    import json

    from attention.scheduler import tick
    from models import AttentionJob
    pushes = []
    monkeypatch.setattr("notify.notify", lambda *a, **k: pushes.append(a[2]) or "SEND")
    db_session.add(AttentionJob(
        kind="reminder", title="Call back", status=AttentionJob.STATUS_ACTIVE, max_fires=1,
        trigger_type="at", trigger_config=json.dumps({"at": "2026-01-01T00:00:00"}),
        action_type="notify", action_config="{}", next_run_at=utcnow() - timedelta(minutes=5)))
    db_session.commit()

    commit = db_session.commit
    monkeypatch.setattr(db_session, "commit", MagicMock(side_effect=FULL))
    for _ in range(3):
        with pytest.raises(OperationalError):
            await tick(db_session)
            db_session.commit()
        db_session.rollback()
    assert pushes == []

    monkeypatch.setattr(db_session, "commit", commit)
    await tick(db_session)
    await tick(db_session)
    assert pushes == ["Call back"]
