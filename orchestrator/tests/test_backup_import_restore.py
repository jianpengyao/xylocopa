"""An imported backup stays in its own folder, a restore also works when it is needed
most, and a link in a project doesn't fill the disk."""

import os
import resource
import shutil
import zipfile

import pytest

from tests.test_backup import _damage, _make, state  # noqa: F401


@pytest.mark.anyio
@pytest.mark.parametrize("name", ["{outside}", "b/{outside}", "../outside.txt", "b/../../outside.txt"])
async def test_an_import_writes_nothing_outside_its_folder(client, state, tmp_path, name):
    made = await _make(client, state, 1)
    outside = tmp_path / "outside.txt"
    outside.write_text("mine")
    upload = tmp_path / "upload.zip"
    with zipfile.ZipFile(upload, "w") as zf:
        zf.write(state.backups / made / "orchestrator.db", "b/orchestrator.db")
        zf.writestr(name.format(outside=outside), "of the zip")
    with open(upload, "rb") as f:
        response = await client.post("/api/system/backup/import", files={"file": f})
    assert outside.read_text() == "mine"
    assert response.status_code == 400
    assert state.folders() == [made]


@pytest.mark.anyio
async def test_a_download_can_be_imported_and_restored(client, state, tmp_path):
    """Also after the backup itself is gone."""
    (tmp_path / "registry.yaml").write_text("projects:\n- name: garden\n")
    made = await _make(client, state, 1)
    download = (await client.get(f"/api/system/backup/{made}/download")).content
    shutil.rmtree(state.backups / made)
    state.rename("orchard")
    (tmp_path / "registry.yaml").write_text("projects:\n- name: orchard\n")
    name = (await client.post("/api/system/backup/import", files={"file": download})).json()["name"]
    result = (await client.post(f"/api/system/backup/{name}/restore")).json()
    assert result["restored"] == ["database", "registry"]
    assert state.project == "garden"
    assert "garden" in (tmp_path / "registry.yaml").read_text()


@pytest.mark.anyio
@pytest.mark.parametrize("how", ["empty", "a page overwritten"])
async def test_a_damaged_live_database_can_be_replaced(client, state, tmp_path, how):
    made = await _make(client, state, 1)
    state.rename("orchard")
    _damage(tmp_path / "live.db", how)
    response = await client.post(f"/api/system/backup/{made}/restore")
    assert response.status_code == 200
    assert state.project == "garden"


@pytest.fixture
def small_files():
    """Let endless writing fail after 20 MB, instead of filling the disk."""
    old = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (20 * 2**20, old[1]))
    yield
    resource.setrlimit(resource.RLIMIT_FSIZE, old)


@pytest.mark.anyio
@pytest.mark.skipif(not os.path.exists("/proc/self/pagemap"), reason="needs Linux")
async def test_progress_notes_that_never_end(client, state, tmp_path, small_files):
    """A cloned repository can have PROGRESS.md as a link, also to a file without an end."""
    (tmp_path / "garden").mkdir()
    (tmp_path / "garden" / "PROGRESS.md").symlink_to("/proc/self/pagemap")
    made = await _make(client, state, 1)
    sizes = [file.stat().st_size for file in (state.backups / made).rglob("*") if file.is_file()]
    assert max(sizes) < 10 * 2**20
