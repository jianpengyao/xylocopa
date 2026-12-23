"""Backups through the API: made, downloaded, imported, restored, pruned."""

import os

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
