"""Prune deletes in Dropbox what was deleted here. A file that is still here, but
isn't synced any more, keeps the copy that it has."""

import json
import os

import pytest

from tests.test_dropbox_engine import _make_project, _Run, fake, sync_dir  # noqa: F401
from dropbox_sync import engine

FILES = {"top.txt": "1", "data/a.txt": "2", "data/film.mp4": "3"}


@pytest.fixture
async def synced(tmp_path, sync_dir, fake):
    """A project whose files are all in Dropbox, and prune switched on."""
    run = _Run(engine, fake, _make_project(tmp_path, "proj", FILES))
    await run()
    engine._cfg.prune = True
    return run.path


def _grown(path):
    engine._cfg.max_file_mb = 1
    os.truncate(os.path.join(path, "data/film.mp4"), 1024 * 1024 + 1)


def _other_types_only(path):
    engine._cfg.allowlist_mode = True
    engine._cfg.allowlist_exts = [".txt"]


def _ignored(path):
    with open(os.path.join(path, ".xylocopa-syncignore"), "w") as f:
        f.write("*.mp4\n")


def _on_another_disk(path):
    other = path + "-other-disk"
    os.rename(os.path.join(path, "data"), other)
    os.symlink(other, os.path.join(path, "data"))


@pytest.mark.anyio
@pytest.mark.parametrize("change, folders", [
    pytest.param(_grown, None, id="larger than the limit now"),
    pytest.param(_other_types_only, None, id="its type isn't on the list"),
    pytest.param(_ignored, None, id="an ignore rule"),
    pytest.param(lambda path: None, ["."], id="its folder isn't selected"),
    pytest.param(_on_another_disk, None, id="moved to another disk with a link"),
])
async def test_a_file_that_is_still_here_keeps_its_copy(synced, fake, change, folders):
    change(synced)
    await engine._run_projects([{
        "name": "proj", "path": synced, "dropbox_ignore": None,
        "dropbox_folders": folders and json.dumps(folders),
    }], "manual")
    assert os.path.exists(os.path.join(synced, "data/film.mp4"))
    assert "/proj/data/film.mp4" in fake.files


@pytest.mark.anyio
async def test_a_deleted_file_goes_whatever_the_rules_say(synced, fake):
    _ignored(synced)
    os.remove(os.path.join(synced, "data/film.mp4"))
    await engine._run_projects([{
        "name": "proj", "path": synced, "dropbox_folders": None, "dropbox_ignore": None}], "manual")
    assert "/proj/data/film.mp4" not in fake.files
