"""Prune deletes in Dropbox what the user deleted, not what can't be seen at the moment."""

import errno
import os
import shutil

import pytest

from tests.test_dropbox_engine import _make_project, _Run, client_for_fake, fake, sync_dir  # noqa: F401
from dropbox_sync import engine, scanner

FILES = {"top.txt": "1", "data/a.txt": "2", "data/deep/b.txt": "3", "docs/c.txt": "4"}


@pytest.fixture
async def synced(tmp_path, sync_dir, fake):
    """A project whose files are all in Dropbox, and prune switched on."""
    run = _Run(engine, fake, _make_project(tmp_path, "proj", FILES))
    await run()
    engine._cfg.prune = True
    assert _in_dropbox(fake) == set(FILES)
    yield run
    for folder, _, _ in os.walk(tmp_path):
        os.chmod(folder, 0o755)


def _in_dropbox(fake):
    return {path.removeprefix("/proj/") for path in fake.files}


def _emptied(path):
    shutil.rmtree(path)
    os.mkdir(path)


@pytest.mark.anyio
@pytest.mark.parametrize("folder", [".", "data", "data/deep"])
@pytest.mark.parametrize("hide", [
    pytest.param(lambda path: os.chmod(path, 0), id="unreadable"),
    pytest.param(lambda path: os.chmod(path, 0o400), id="only its names readable"),
    pytest.param(_emptied, id="disk not mounted"),
])
async def test_what_cant_be_seen_is_not_deleted(synced, fake, folder, hide):
    hide(os.path.normpath(os.path.join(synced.path, folder)))
    run = await synced()
    assert _in_dropbox(fake) == set(FILES)
    assert run["files_deleted"] == 0
    assert set(engine.get_state().get_project_files("proj")) == set(FILES)


@pytest.mark.anyio
async def test_project_folder_that_is_not_there(synced, fake):
    shutil.rmtree(synced.path)
    await synced()
    assert _in_dropbox(fake) == set(FILES)


@pytest.mark.anyio
async def test_disk_that_fails_during_the_scan(synced, fake, monkeypatch):
    listed = scanner.os.scandir

    def scandir(path):
        if str(path).endswith("deep"):
            raise OSError(errno.EIO, "Input/output error")
        return listed(path)

    monkeypatch.setattr(scanner.os, "scandir", scandir)
    await synced()
    assert _in_dropbox(fake) == set(FILES)


@pytest.mark.anyio
async def test_an_unreadable_folder_is_no_reason_for_a_run(synced, monkeypatch):
    project = {"name": "proj", "path": synced.path, "dropbox_folders": None, "dropbox_ignore": None}
    monkeypatch.setattr(engine, "_active_projects_from_db", lambda: [project])
    os.chmod(os.path.join(synced.path, "data"), 0)
    assert await engine.run_scheduled_check() == []


@pytest.mark.anyio
async def test_what_the_user_deleted_is_deleted(synced, fake):
    """Also while another folder can't be read."""
    os.remove(os.path.join(synced.path, "top.txt"))
    shutil.rmtree(os.path.join(synced.path, "data", "deep"))
    os.chmod(os.path.join(synced.path, "docs"), 0)
    run = await synced()
    assert _in_dropbox(fake) == {"data/a.txt", "docs/c.txt"}
    assert (run["status"], run["files_deleted"]) == ("ok", 2)


@pytest.mark.anyio
async def test_only_what_is_really_deleted_is_counted(synced, fake):
    os.remove(os.path.join(synced.path, "top.txt"))
    fake.fail_next_delete_batch()
    run = await synced()
    assert "top.txt" in _in_dropbox(fake)
    assert run["files_deleted"] == 0


@pytest.mark.anyio
async def test_a_name_in_other_letters_stays(synced, fake, tmp_path):
    """For Dropbox docs/C.txt and docs/c.txt are one file."""
    os.rename(os.path.join(synced.path, "docs/c.txt"), os.path.join(synced.path, "docs/C.txt"))
    await synced()
    assert _in_dropbox(fake) == set(FILES)

    os.remove(os.path.join(synced.path, "docs/C.txt"))
    _make_project(tmp_path, "proj", {"docs/d.txt": "5"})
    await synced()
    assert _in_dropbox(fake) == set(FILES) - {"docs/c.txt"} | {"docs/d.txt"}
