"""Backups through the API: made, downloaded, imported, restored, pruned."""

import asyncio
import contextlib
import os
import shutil
import sqlite3
import threading

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import backup
import config
import database
from models import Base, Project
from routers import system


@pytest.fixture
def state(tmp_path, monkeypatch):
    """A live database with one project, in a file of its own, and a folder for backups."""
    path = tmp_path / "live.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)
    monkeypatch.setattr(database, "SessionLocal", session)
    monkeypatch.setattr(backup, "DB_PATH", str(path))
    monkeypatch.setattr(config, "PROJECT_CONFIGS_PATH", str(tmp_path))
    for module in (backup, system):
        monkeypatch.setattr(module, "BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.setattr(backup, "_rt_max_backups", 3)

    class State:
        backups = tmp_path / "backups"

        def rename(self, name):
            with session() as db:
                db.query(Project).delete()
                db.add(Project(name=name, display_name=name, path=str(tmp_path / name)))
                db.commit()

        @property
        def project(self):
            with session() as db:
                return db.query(Project).one().name

        def folders(self):
            return sorted(os.listdir(self.backups))

    state = State()
    state.rename("garden")
    yield state
    engine.dispose()


async def _make(client, state, day):
    """A backup of this day in December."""
    name = (await client.post("/api/system/backup")).json()["name"]
    dated = f"backup_202612{day:02d}_080000"
    os.rename(state.backups / name, state.backups / dated)
    return dated


@pytest.mark.anyio
async def test_downloads_dont_push_out_backups(client, state):
    made = [await _make(client, state, day) for day in (1, 2, 3)]
    for name in made[1:]:
        download = await client.get(f"/api/system/backup/{name}/download")
        assert download.status_code == 200
        assert f'filename="{name}.zip"' in download.headers["content-disposition"]
    assert state.folders() == made
    backup._prune_old_backups()
    assert state.folders() == made
    imported = (await client.post("/api/system/backup/import", files={"file": download.content})).json()["name"]
    assert (state.backups / imported / "orchestrator.db").read_bytes() == (
        state.backups / made[2] / "orchestrator.db").read_bytes()


@pytest.mark.anyio
async def test_zips_of_earlier_downloads(client, state):
    """They stayed in the folder. They don't count as backups, but "delete all" means them, too."""
    made = [await _make(client, state, day) for day in (1, 2, 3)]
    for name in made[1:]:
        (state.backups / f"{name}.zip").write_bytes(b"zip")
    backup._prune_old_backups()
    assert [name for name in state.folders() if not name.endswith(".zip")] == made
    result = (await client.delete("/api/system/backup")).json()
    assert result["deleted"] == 5
    assert state.folders() == []


def _damage(path, how):
    if how == "empty":
        path.write_bytes(b"")
    elif how == "no database":
        path.write_bytes(b"\xff" * 8192)
    elif how == "broken off":
        os.truncate(path, path.stat().st_size // 2)
    elif how == "a page overwritten":
        with open(path, "r+b") as f:
            f.seek(4096 * 3)
            f.write(b"\xff" * 4096)
    elif how == "of another program":
        path.unlink()
        with contextlib.closing(sqlite3.connect(path)) as conn:
            conn.execute("CREATE TABLE projects (name TEXT)")


DAMAGES = pytest.mark.parametrize(
    "how", ["empty", "no database", "broken off", "a page overwritten", "of another program"])


@DAMAGES
@pytest.mark.anyio
async def test_restore_refuses_what_is_not_a_whole_database(client, state, how):
    name = await _make(client, state, 1)
    _damage(state.backups / name / "orchestrator.db", how)
    response = await client.post(f"/api/system/backup/{name}/restore")
    assert state.project == "garden"
    assert response.status_code == 400
    assert state.folders() == [name]


@DAMAGES
@pytest.mark.anyio
async def test_import_refuses_what_is_not_a_whole_database(client, state, tmp_path, how):
    name = await _make(client, state, 1)
    _damage(state.backups / name / "orchestrator.db", how)
    zipped = shutil.make_archive(tmp_path / "upload", "zip", state.backups, name)
    with open(zipped, "rb") as f:
        response = await client.post("/api/system/backup/import", files={"file": f})
    assert response.status_code == 400
    assert state.folders() == [name]


@pytest.mark.anyio
async def test_restore_keeps_the_present_state_as_a_backup(client, state, tmp_path):
    registry = tmp_path / "registry.yaml"
    registry.write_text("old")
    names = [await _make(client, state, day) for day in (1, 2, 3)]
    state.rename("orchard")
    registry.write_text("new")

    result = (await client.post(f"/api/system/backup/{names[0]}/restore")).json()
    assert result["restored"] == ["database", "registry"]
    assert (state.project, registry.read_text()) == ("garden", "old")
    assert state.folders() == names + [result["before"]]  # over the limit until the next backup
    assert result["before"] in [b["name"] for b in (await client.get("/api/system/backup")).json()["backups"]]

    earlier = "backup_20261204_080000_before_restore"
    os.rename(state.backups / result["before"], state.backups / earlier)
    await client.post(f"/api/system/backup/{earlier}/restore")
    assert (state.project, registry.read_text()) == ("orchard", "new")


@pytest.mark.anyio
async def test_a_backup_that_was_broken_off_doesnt_count(client, state, monkeypatch):
    """With a full disk every try would cost one of the backups that are whole."""
    made = [await _make(client, state, day) for day in (1, 2, 3)]

    def disk_full(source, dest):
        with open(dest, "wb") as f:
            f.write(b"half")
        raise sqlite3.OperationalError("database or disk is full")

    with monkeypatch.context() as full:
        full.setattr(backup, "_copy_database", disk_full)
        for tries in (backup.do_backup, lambda: asyncio.run(backup.restore_backup(made[0]))):
            with pytest.raises(sqlite3.OperationalError):
                await asyncio.to_thread(tries)
    assert state.project == "garden"
    assert [name for name in state.folders() if name.startswith("backup_")] == made
    name = (await client.post("/api/system/backup")).json()["name"]
    assert state.folders() == made[1:] + [name]


@pytest.mark.anyio
async def test_two_backups_in_the_same_second(client, state):
    for _ in range(2):
        assert (await client.post("/api/system/backup")).status_code == 200


@pytest.mark.anyio
async def test_the_server_answers_during_a_backup(client, state, monkeypatch):
    """A copy of a large database takes seconds. A second backup waits for the first."""
    copy, started, go_on = backup._copy_database, threading.Event(), threading.Event()

    def slow_copy(source, dest):
        started.set()
        assert go_on.wait(20)
        copy(source, dest)

    monkeypatch.setattr(backup, "_copy_database", slow_copy)
    first = asyncio.create_task(client.post("/api/system/backup"))
    await asyncio.wait_for(asyncio.to_thread(started.wait), 10)
    assert (await client.get("/api/system/backup")).json()["backup_count"] == 0
    second = asyncio.create_task(client.post("/api/system/backup"))
    go_on.set()
    names = [(await task).json()["name"] for task in (first, second)]
    assert all(name.startswith("backup_") for name in names)
    assert state.folders() == sorted(set(names))  # nothing unfinished


@pytest.mark.anyio
async def test_a_file_that_cannot_be_read_does_not_cost_the_backup(client, state, tmp_path):
    notes = tmp_path / "garden" / "PROGRESS.md"
    notes.parent.mkdir()
    notes.write_text("of root")
    notes.chmod(0)
    name = (await client.post("/api/system/backup")).json()["name"]
    assert state.folders() == [name] and (state.backups / name / "orchestrator.db").exists()
