"""Assistant jobs at a time of day, in the days when the clocks change, and jobs that count."""

import json
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from attention import conditions
from attention.compiler import CompileError, validate_spec
from attention.registry import TRIGGERS
from models import Agent, AgentStatus, AttentionJob, Task, TaskStatus

# Zones, and days shortly before their clocks change: one hour, or half an hour on Lord Howe.
CHANGES = [
    ("America/Los_Angeles", "2026-10-30"), ("America/Los_Angeles", "2027-03-12"),
    ("Europe/Berlin", "2026-10-23"), ("Europe/Berlin", "2027-03-26"),
    ("Australia/Lord_Howe", "2026-10-02"), ("Australia/Lord_Howe", "2027-04-02"),
    ("Asia/Shanghai", "2026-10-30"),  # never changes them
]


@pytest.fixture()
def move_to(monkeypatch):
    """Put this process into a time zone."""
    def move(zone):
        monkeypatch.setenv("TZ", zone)
        time.tzset()

    yield move
    monkeypatch.undo()
    time.tzset()


def _runs(zone, first_day, config, days):
    """Local times of a job made in the evening of `first_day`, until `days` later."""
    tz = ZoneInfo(zone)
    evening = datetime.fromisoformat(first_day + "T20:00").replace(tzinfo=tz)
    now = evening.astimezone(timezone.utc).replace(tzinfo=None)
    end = now + timedelta(days=days)
    run = TRIGGERS["every"].initial(config, now)
    runs = []
    while run <= end:
        assert run > now, "a run in the past would start at once"
        runs.append(run.replace(tzinfo=timezone.utc).astimezone(tz))
        now = run + timedelta(seconds=2)  # the next look at the jobs
        job = AttentionJob(trigger_type="every", trigger_config=json.dumps(config), next_run_at=run)
        run = TRIGGERS["every"].advance(job, now, None)
    return runs


@pytest.mark.parametrize("zone, first_day", CHANGES)
@pytest.mark.parametrize("daily_at", ["09:00", "00:10", "23:50"])
def test_daily_job_when_the_clocks_change(move_to, zone, first_day, daily_at):
    move_to(zone)
    runs = _runs(zone, first_day, {"daily_at": daily_at}, 5)
    start = datetime.fromisoformat(first_day) + timedelta(days=daily_at < "20:00")
    assert [f"{r:%Y-%m-%d %H:%M}" for r in runs] == [
        f"{start + timedelta(days=n):%Y-%m-%d} {daily_at}" for n in range(5)]


@pytest.mark.parametrize("zone, first_day, daily_at, on_the_day", [
    ("America/Los_Angeles", "2026-10-30", "01:30", "2026-11-01 01:30-07:00"),  # comes twice
    ("America/Los_Angeles", "2027-03-12", "02:30", "2027-03-14 03:30-07:00"),  # is left out
    ("Europe/Berlin", "2026-10-23", "02:30", "2026-10-25 02:30+02:00"),
    ("Europe/Berlin", "2027-03-26", "02:30", "2027-03-28 03:30+02:00"),
])
def test_time_that_comes_twice_or_not_at_all(move_to, zone, first_day, daily_at, on_the_day):
    """Once a day in either case."""
    move_to(zone)
    runs = _runs(zone, first_day, {"daily_at": daily_at}, 5)
    assert len({r.date() for r in runs}) == len(runs) == 5
    assert on_the_day in [r.isoformat(sep=" ", timespec="minutes") for r in runs]


def test_job_made_in_the_hour_that_comes_twice(move_to):
    now = datetime(2026, 11, 1, 9, 10)  # 01:10 for the second time
    move_to("America/Los_Angeles")
    assert TRIGGERS["every"].initial({"daily_at": "01:30"}, now) == datetime(2026, 11, 1, 9, 30)


def test_weekdays_when_the_clocks_change(move_to):
    move_to("Europe/Berlin")
    runs = _runs("Europe/Berlin", "2026-10-23", {"daily_at": "09:00", "weekdays": [0, 4]}, 8)
    assert [f"{r:%a %d %H:%M}" for r in runs] == ["Mon 26 09:00", "Fri 30 09:00"]


@pytest.mark.parametrize("daily_at", ["9", "9 am", "25:00", "09:60", 9, ["09", "00"]])
def test_time_that_is_none(daily_at):
    now = datetime(2026, 12, 23, 12)
    assert TRIGGERS["every"].initial({"daily_at": daily_at}, now) is None
    job = AttentionJob(trigger_type="every", trigger_config=json.dumps({"daily_at": daily_at}))
    assert TRIGGERS["every"].advance(job, now, None) is None


def test_time_with_an_offset(db_session, sample_project):
    config = {"at": "2030-12-24T09:00:00+08:00"}
    spec = validate_spec({"title": "t", "trigger_type": "at", "trigger_config": config,
                          "action_type": "notify", "action_config": {"title": "t"}})
    assert TRIGGERS["at"].initial(spec["trigger_config"], None) == datetime(2030, 12, 24, 1)
    with pytest.raises(CompileError):  # 23:00 UTC the day before
        validate_spec({**spec, "trigger_config": {"at": "2020-01-01T07:00:00+08:00"}})

    agent = Agent(project=sample_project.name, name="a", last_message_at=datetime(2026, 12, 24, 5))
    db_session.add(agent)
    db_session.commit()
    after = {"signal": "agent.last_message_at", "op": "gt", "agent_id": agent.id}
    assert conditions.evaluate({**after, "value": "2026-12-24T09:00:00+08:00"}, db_session, {})
    assert not conditions.evaluate({**after, "value": "2026-12-24T14:00:00+08:00"}, db_session, {})


@pytest.mark.parametrize("params, count", [
    ({}, 5), ({"status": "EXECUTING"}, 4), ({"status": "EXECUTING", "project": "test-project"}, 4),
    ({"project": "other"}, 0),
])
def test_jobs_that_count(db_session, sample_project, params, count):
    for n in range(5):
        db_session.add(Agent(project=sample_project.name, name=f"a{n}",
                             status=AgentStatus.EXECUTING if n else AgentStatus.IDLE))
        db_session.add(Task(title=f"t{n}", project_name=sample_project.name,
                            status=TaskStatus.EXECUTING if n else TaskStatus.REVIEW))
    db_session.commit()
    for signal in ("agents.count", "tasks.count"):
        def holds(op, value):
            condition = {"signal": signal, "op": op, "value": value, **params}
            conditions.validate(condition)
            return conditions.evaluate(condition, db_session, {})
        assert holds("eq", count) and holds("gt", count - 1) and not holds("gt", count)
