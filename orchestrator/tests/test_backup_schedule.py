"""The daily backup is due a day after the last one, however often the backend restarts."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

import backup

HOUR = 3600


@pytest.fixture
def made(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "BACKUP_DIR", str(tmp_path))
    monkeypatch.setattr(backup, "_rt_interval_hours", 24)
    monkeypatch.setattr(backup, "_rt_enabled", True)

    def make(hours_ago, database=True):
        at = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
        folder = tmp_path / f"backup_{at:%Y%m%d_%H%M%S}"
        folder.mkdir()
        if database:
            (folder / "orchestrator.db").write_text("x")
    return make


def test_counts_from_the_newest_backup(made):
    made(50)
    made(20)
    assert backup._first_wait() == pytest.approx(4 * HOUR, abs=5)


def test_overdue_or_none_yet(made, tmp_path):
    assert backup._first_wait() == backup._OVERDUE_DELAY
    made(30)
    assert backup._first_wait() == backup._OVERDUE_DELAY


def test_what_doesnt_count(made, tmp_path):
    made(1, database=False)  # broken off
    for name in ("backup_imported", "backup_20261340_250000"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "orchestrator.db").write_text("x")
    assert backup._first_wait() == backup._OVERDUE_DELAY
    made(-5)  # the clock was wrong
    assert backup._first_wait() == backup._OVERDUE_DELAY


@pytest.mark.parametrize("enabled", [True, False])
def test_the_loop_uses_it_once(made, monkeypatch, enabled):
    waits, backups = [], []

    async def wait_for(waiting, timeout):
        waiting.close()
        waits.append(timeout)
        if len(waits) == 3:
            raise asyncio.CancelledError
        raise asyncio.TimeoutError

    made(23)
    monkeypatch.setattr(backup, "_rt_enabled", enabled)
    monkeypatch.setattr(backup, "do_backup", lambda: backups.append(1))
    monkeypatch.setattr(backup.asyncio, "wait_for", wait_for)
    asyncio.run(backup.run_backup_loop())
    assert waits[0] == pytest.approx(HOUR, abs=5) and waits[1:] == [24 * HOUR] * 2
    assert len(backups) == (2 if enabled else 0)


def test_an_interval_that_is_changed_during_a_backup_counts_at_once(made, monkeypatch):
    waits = []

    async def wait_for(waiting, timeout):
        waiting.close()
        waits.append(timeout)
        if len(waits) == 2:
            raise asyncio.CancelledError
        raise asyncio.TimeoutError

    made(30)
    monkeypatch.setattr(backup, "do_backup", lambda: backup.update_runtime_config(interval_hours=1))
    monkeypatch.setattr(backup.asyncio, "wait_for", wait_for)
    asyncio.run(backup.run_backup_loop())
    assert waits == [backup._OVERDUE_DELAY, HOUR]
    assert not backup._wake_event.is_set()
