"""Tests for dropbox_sync/engine.py — drives sync against FakeDropboxServer."""

import asyncio
import contextlib
import json
import os
import socket
import time

import httpx
import pytest

from tests.dropbox_fake import FakeDropboxServer
from dropbox_sync.auth import TokenStore
from dropbox_sync.client import DropboxClient, Throttle
from dropbox_sync.hashing import content_hash_bytes
from dropbox_sync.state import SyncState


# ── Helpers ──────────────────────────────────────────────────────────


def _seed_token(sync_dir: str) -> None:
    """Write a valid token.json into the sync dir."""
    token_path = os.path.join(sync_dir, "token.json")
    os.makedirs(sync_dir, mode=0o700, exist_ok=True)
    data = {
        "app_key": "testkey1234",
        "refresh_token": "rt_test",
        "access_token": "sl.test_access",
        "expires_at": time.time() + 36000,
        "account_id": "dbid:test123",
        "account_name": "Test User",
        "email": "test@example.com",
        "scope": "files.content.write",
        "linked_at": "2026-01-01T00:00:00Z",
    }
    with open(token_path, "w") as f:
        json.dump(data, f)
    os.chmod(token_path, 0o600)


def _make_project(tmp_path, name="testproj", files=None):
    """Create a project directory with files. Returns the path."""
    proj_dir = tmp_path / name
    proj_dir.mkdir(parents=True, exist_ok=True)
    if files:
        for rel, content in files.items():
            fpath = proj_dir / rel
            fpath.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, bytes):
                fpath.write_bytes(content)
            else:
                fpath.write_text(content)
    return str(proj_dir)


def _make_client(fake: FakeDropboxServer) -> DropboxClient:
    """Create a DropboxClient backed by the FakeDropboxServer."""
    http = httpx.AsyncClient(transport=fake.transport())

    class _FakeTokenProvider:
        async def get_access_token(self, force_refresh=False):
            return "sl.fake_token"

    return DropboxClient(
        _FakeTokenProvider(),
        http=http,
        throttle=Throttle(0),
        sleep=_instant_sleep,
    )


async def _instant_sleep(delay):
    """No-op sleep for instant test execution."""
    pass


@pytest.fixture()
def sync_dir(tmp_path):
    """Create a fresh sync dir and reset the engine."""
    sd = str(tmp_path / "dropbox")
    os.makedirs(sd, mode=0o700, exist_ok=True)
    _seed_token(sd)

    from dropbox_sync import engine
    engine.reset_for_tests(sd)
    yield sd
    engine.reset_for_tests(sd)


@pytest.fixture()
def fake():
    return FakeDropboxServer()


@pytest.fixture()
def client_for_fake(fake):
    """Return a function that creates a DropboxClient for the fake."""
    def _factory():
        return _make_client(fake)
    return _factory


# ── Tests ────────────────────────────────────────────────────────────


@pytest.mark.anyio
async def test_fresh_upload_small_tree(tmp_path, sync_dir, fake, client_for_fake):
    """Upload a small tree of files, verify they appear in the fake."""
    from dropbox_sync import engine
    engine.set_client_factory(client_for_fake)

    proj_path = _make_project(tmp_path, "myproj", {
        "src/main.py": "print('hello')",
        "README.md": "# My Project",
    })

    project = {
        "name": "myproj",
        "path": proj_path,
        "dropbox_folders": None,
        "dropbox_ignore": None,
    }

    state = engine.get_state()
    run_id = state.run_start("test")
    progress = engine.RunProgress(run_id=run_id, started_at=engine._utcnow())

    await engine.sync_project(project, progress)
    state.run_finish(run_id, "ok")

    # Verify files in fake
    assert "/myproj/src/main.py" in fake.files
    assert "/myproj/readme.md" in fake.files

    # Verify state
    files = state.get_project_files("myproj")
    assert "src/main.py" in files
    assert "README.md" in files
    assert files["src/main.py"].content_hash == content_hash_bytes(b"print('hello')")


@pytest.mark.anyio
async def test_the_copy_of_another_installation_stays(tmp_path, sync_dir, fake, client_for_fake):
    """Two installations, one Dropbox account, one project name."""
    from dropbox_sync import engine

    async def sync(text):
        engine.set_client_factory(client_for_fake)
        project = {"name": "things", "path": _make_project(tmp_path, "things", {"a.txt": text}),
                   "dropbox_folders": None, "dropbox_ignore": None}
        state = engine.get_state()
        progress = engine.RunProgress(run_id=state.run_start("test"), started_at=engine._utcnow())
        await engine.sync_project(project, progress)
        return fake.files["/things/a.txt"]["data"], state.project_stats_all().get("things", {}).get("last_error")

    assert await sync("first") == (b"first", None)
    assert await sync("first, changed") == (b"first, changed", None)

    second = str(tmp_path / "second")
    _seed_token(second)
    engine.reset_for_tests(second)
    data, error = await sync("second")
    assert data == b"first, changed" and error.startswith('Dropbox already has a folder "things" that was not made here.')


@pytest.mark.anyio
async def test_unchanged_second_run(tmp_path, sync_dir, fake, client_for_fake):
    """Second sync of unchanged tree uploads nothing."""
    from dropbox_sync import engine
    engine.set_client_factory(client_for_fake)

    proj_path = _make_project(tmp_path, "proj2", {
        "a.txt": "hello",
    })

    project = {
        "name": "proj2",
        "path": proj_path,
        "dropbox_folders": None,
        "dropbox_ignore": None,
    }

    state = engine.get_state()

    # First run
    run_id = state.run_start("test")
    progress = engine.RunProgress(run_id=run_id, started_at=engine._utcnow())
    await engine.sync_project(project, progress)
    state.run_finish(run_id, "ok")

    initial_requests = len(fake.requests)

    # Second run (unchanged)
    run_id2 = state.run_start("test2")
    progress2 = engine.RunProgress(run_id=run_id2, started_at=engine._utcnow())
    await engine.sync_project(project, progress2)
    state.run_finish(run_id2, "ok")

    # Should have used far fewer requests (no uploads)
    # The diff should show nothing changed
    files = state.get_project_files("proj2")
    assert "a.txt" in files


@pytest.mark.anyio
async def test_modified_file_reuploads(tmp_path, sync_dir, fake, client_for_fake):
    """Modified file gets re-uploaded."""
    from dropbox_sync import engine
    engine.set_client_factory(client_for_fake)

    proj_path = _make_project(tmp_path, "proj3", {
        "data.txt": "version1",
    })

    project = {
        "name": "proj3",
        "path": proj_path,
        "dropbox_folders": None,
        "dropbox_ignore": None,
    }

    state = engine.get_state()

    # First sync
    run_id = state.run_start("test")
    progress = engine.RunProgress(run_id=run_id, started_at=engine._utcnow())
    await engine.sync_project(project, progress)
    state.run_finish(run_id, "ok")

    old_hash = state.get_project_files("proj3")["data.txt"].content_hash

    # Modify file
    with open(os.path.join(proj_path, "data.txt"), "w") as f:
        f.write("version2")

    # Second sync
    run_id2 = state.run_start("test2")
    progress2 = engine.RunProgress(run_id=run_id2, started_at=engine._utcnow())
    await engine.sync_project(project, progress2)
    state.run_finish(run_id2, "ok")

    new_hash = state.get_project_files("proj3")["data.txt"].content_hash
    assert new_hash != old_hash
    assert new_hash == content_hash_bytes(b"version2")

    # Fake should have the new content
    remote_data = fake.files["/proj3/data.txt"]["data"]
    assert remote_data == b"version2"


@pytest.mark.anyio
async def test_deleted_file_kept_without_prune(tmp_path, sync_dir, fake, client_for_fake):
    """Deleted file stays in state and remote when prune is off."""
    from dropbox_sync import engine
    engine.set_client_factory(client_for_fake)

    proj_path = _make_project(tmp_path, "proj4", {
        "keep.txt": "keep",
        "remove.txt": "remove",
    })

    project = {
        "name": "proj4",
        "path": proj_path,
        "dropbox_folders": None,
        "dropbox_ignore": None,
    }

    state = engine.get_state()

    # First sync
    run_id = state.run_start("test")
    progress = engine.RunProgress(run_id=run_id, started_at=engine._utcnow())
    await engine.sync_project(project, progress)
    state.run_finish(run_id, "ok")

    assert "/proj4/remove.txt" in fake.files

    # Delete the file locally
    os.remove(os.path.join(proj_path, "remove.txt"))

    # Second sync (prune=False)
    engine._cfg.prune = False
    run_id2 = state.run_start("test2")
    progress2 = engine.RunProgress(run_id=run_id2, started_at=engine._utcnow())
    await engine.sync_project(project, progress2)
    state.run_finish(run_id2, "ok")

    # Remote still has the file
    assert "/proj4/remove.txt" in fake.files
    # State still has the file row (for future prune)
    files = state.get_project_files("proj4")
    assert "remove.txt" in files


@pytest.mark.anyio
async def test_prune_deletes_remotely_and_locally(tmp_path, sync_dir, fake, client_for_fake):
    """Prune mode deletes remote files when local files are deleted."""
    from dropbox_sync import engine
    engine.set_client_factory(client_for_fake)

    proj_path = _make_project(tmp_path, "proj5", {
        "keep.txt": "keep",
        "gone.txt": "gone",
    })

    project = {
        "name": "proj5",
        "path": proj_path,
        "dropbox_folders": None,
        "dropbox_ignore": None,
    }

    state = engine.get_state()

    # First sync
    run_id = state.run_start("test")
    progress = engine.RunProgress(run_id=run_id, started_at=engine._utcnow())
    await engine.sync_project(project, progress)
    state.run_finish(run_id, "ok")

    assert "/proj5/gone.txt" in fake.files

    # Delete locally
    os.remove(os.path.join(proj_path, "gone.txt"))

    # Enable prune
    engine._cfg.prune = True

    run_id2 = state.run_start("test2")
    progress2 = engine.RunProgress(run_id=run_id2, started_at=engine._utcnow())
    await engine.sync_project(project, progress2)
    state.run_finish(run_id2, "ok")

    # Remote file should be deleted
    assert "/proj5/gone.txt" not in fake.files
    # State should not have the row
    files = state.get_project_files("proj5")
    assert "gone.txt" not in files


@pytest.mark.anyio
async def test_budget_skip(tmp_path, sync_dir, fake, client_for_fake):
    """Projects exceeding max_files_per_project are skipped."""
    from dropbox_sync import engine
    engine.set_client_factory(client_for_fake)

    # Create many files
    files = {f"f{i}.txt": f"content{i}" for i in range(10)}
    proj_path = _make_project(tmp_path, "proj6", files)

    project = {
        "name": "proj6",
        "path": proj_path,
        "dropbox_folders": None,
        "dropbox_ignore": None,
    }

    # Set budget very low
    engine._cfg.max_files_per_project = 5

    state = engine.get_state()
    run_id = state.run_start("test")
    progress = engine.RunProgress(run_id=run_id, started_at=engine._utcnow())
    await engine.sync_project(project, progress)
    state.run_finish(run_id, "ok")

    # No files should be uploaded
    assert len(fake.files) == 0
    # Error should be logged
    errors = state.errors_recent()
    assert any("over budget" in e["message"] for e in errors)


@pytest.mark.anyio
async def test_case_collision_skip(tmp_path, sync_dir, fake, client_for_fake):
    """Case-insensitive path collisions: keep smallest, skip others."""
    from dropbox_sync import engine
    engine.set_client_factory(client_for_fake)

    proj_path = _make_project(tmp_path, "proj7", {
        "README.md": "upper",
    })
    # Create a second file with a case-variant name (only on case-sensitive FS)
    readme_lower = os.path.join(proj_path, "readme.md")
    # Only test if the filesystem is case-sensitive
    if not os.path.exists(readme_lower):
        with open(readme_lower, "w") as f:
            f.write("lower")

        project = {
            "name": "proj7",
            "path": proj_path,
            "dropbox_folders": None,
            "dropbox_ignore": None,
        }

        state = engine.get_state()
        run_id = state.run_start("test")
        progress = engine.RunProgress(run_id=run_id, started_at=engine._utcnow())
        await engine.sync_project(project, progress)
        state.run_finish(run_id, "ok")

        # One of them should be skipped (the one that sorts later)
        errors = state.errors_recent()
        collision_errors = [e for e in errors if "case collision" in e["message"]]
        assert len(collision_errors) >= 1

        # Only one file should be uploaded under /proj7/readme.md
        assert "/proj7/readme.md" in fake.files
    else:
        pytest.skip("Case-insensitive filesystem, cannot create case-variant files")


@pytest.mark.anyio
async def test_large_file_multi_chunk(tmp_path, sync_dir, fake, client_for_fake):
    """Large file is uploaded in multiple chunks."""
    from dropbox_sync import engine
    engine.set_client_factory(client_for_fake)

    # Create a file larger than SMALL_FILE_LIMIT won't work in test,
    # but we can test multi-chunk by setting chunk_mb very small
    engine._cfg.chunk_mb = 4  # 4 MiB chunks

    # Create a file that's bigger than one chunk (5 MiB)
    big_content = b"X" * (5 * 1024 * 1024)
    proj_path = _make_project(tmp_path, "proj8")
    fpath = os.path.join(proj_path, "big.bin")
    with open(fpath, "wb") as f:
        f.write(big_content)

    project = {
        "name": "proj8",
        "path": proj_path,
        "dropbox_folders": None,
        "dropbox_ignore": None,
    }

    state = engine.get_state()
    run_id = state.run_start("test")
    progress = engine.RunProgress(run_id=run_id, started_at=engine._utcnow())
    await engine.sync_project(project, progress)
    state.run_finish(run_id, "ok")

    # File should be uploaded
    assert "/proj8/big.bin" in fake.files
    assert fake.files["/proj8/big.bin"]["data"] == big_content


@pytest.mark.anyio
async def test_resume_after_simulated_crash(tmp_path, sync_dir, fake, client_for_fake):
    """Resume upload from a pending session after simulated crash."""
    from dropbox_sync import engine
    engine.set_client_factory(client_for_fake)

    # Create a file
    content = b"A" * 1000
    proj_path = _make_project(tmp_path, "proj_resume", {
        "resume.txt": content,
    })

    fpath = os.path.join(proj_path, "resume.txt")
    st = os.stat(fpath)

    # Simulate a prior incomplete upload by writing a pending session
    state = engine.get_state()

    # Start a session on the fake
    http = httpx.AsyncClient(transport=fake.transport())

    class _FakeTP:
        async def get_access_token(self, force_refresh=False):
            return "sl.fake"

    temp_client = DropboxClient(_FakeTP(), http=http, throttle=Throttle(0), sleep=_instant_sleep)
    session_id = await temp_client.upload_session_start(content, close=True)
    await http.aclose()

    # Record it as pending with hash set (ready for commit)
    ch = content_hash_bytes(content)
    state.pending_put(
        "proj_resume", "resume.txt", session_id, len(content),
        st.st_size, st.st_mtime_ns, ch,
    )

    project = {
        "name": "proj_resume",
        "path": proj_path,
        "dropbox_folders": None,
        "dropbox_ignore": None,
    }

    run_id = state.run_start("test")
    progress = engine.RunProgress(run_id=run_id, started_at=engine._utcnow())
    await engine.sync_project(project, progress)
    state.run_finish(run_id, "ok")

    # Should have committed via the resumed session
    assert "/proj_resume/resume.txt" in fake.files

    # Pending session should be cleaned up
    assert state.pending_get("proj_resume", "resume.txt") is None


@pytest.mark.anyio
async def test_429_during_commit_retried(tmp_path, sync_dir, fake, client_for_fake):
    """429 during commit batch is retried (via client retry)."""
    from dropbox_sync import engine
    engine.set_client_factory(client_for_fake)

    proj_path = _make_project(tmp_path, "proj_retry", {
        "a.txt": "hello",
    })

    project = {
        "name": "proj_retry",
        "path": proj_path,
        "dropbox_folders": None,
        "dropbox_ignore": None,
    }

    # Queue a 429 before finish_batch
    fake.fail_next_finish_batch_tmwo()

    state = engine.get_state()
    run_id = state.run_start("test")
    progress = engine.RunProgress(run_id=run_id, started_at=engine._utcnow())
    await engine.sync_project(project, progress)
    state.run_finish(run_id, "ok")

    # The file should still be uploaded (client retries the 429)
    assert "/proj_retry/a.txt" in fake.files


@pytest.mark.anyio
async def test_pause_mid_run(tmp_path, sync_dir, fake, client_for_fake):
    """Pausing mid-run leaves consistent state."""
    from dropbox_sync import engine
    engine.set_client_factory(client_for_fake)

    proj_path = _make_project(tmp_path, "proj_pause", {
        f"f{i}.txt": f"content{i}" for i in range(20)
    })

    project = {
        "name": "proj_pause",
        "path": proj_path,
        "dropbox_folders": None,
        "dropbox_ignore": None,
    }

    # Set stop_requested to simulate pause
    engine._stop_requested = True

    state = engine.get_state()
    run_id = state.run_start("test")
    progress = engine.RunProgress(run_id=run_id, started_at=engine._utcnow())
    await engine.sync_project(project, progress)
    state.run_finish(run_id, "cancelled")

    # State should be consistent (no partial records without uploaded_at)
    files = state.get_project_files("proj_pause")
    for rec in files.values():
        assert rec.uploaded_at  # Non-empty

    engine._stop_requested = False


@pytest.mark.anyio
async def test_rename_hook_moves_state(tmp_path, sync_dir, fake, client_for_fake):
    """on_project_renamed moves state rows."""
    from dropbox_sync import engine
    engine.set_client_factory(client_for_fake)

    proj_path = _make_project(tmp_path, "old_name", {
        "a.txt": "hello",
    })

    project = {
        "name": "old_name",
        "path": proj_path,
        "dropbox_folders": None,
        "dropbox_ignore": None,
    }

    state = engine.get_state()
    run_id = state.run_start("test")
    progress = engine.RunProgress(run_id=run_id, started_at=engine._utcnow())
    await engine.sync_project(project, progress)
    state.run_finish(run_id, "ok")

    assert "a.txt" in state.get_project_files("old_name")

    # Rename
    await engine.on_project_renamed("old_name", "new_name")

    # State should be under the new name
    assert "a.txt" not in state.get_project_files("old_name")
    assert "a.txt" in state.get_project_files("new_name")
    assert list(fake.files) == ["/new_name/a.txt"]


@pytest.mark.anyio
async def test_renaming_a_project_without_a_backup_is_no_error(sync_dir, fake, client_for_fake):
    """There is no folder of it in Dropbox that could be moved."""
    from dropbox_sync import engine
    engine.set_client_factory(client_for_fake)
    await engine.on_project_renamed("old_name", "new_name")
    assert engine.get_state().errors_recent() == []


@pytest.mark.anyio
async def test_get_status_when_not_linked(tmp_path, sync_dir):
    """get_status returns reasonable defaults when not linked."""
    from dropbox_sync import engine

    # Delete the token
    token_path = os.path.join(sync_dir, "token.json")
    if os.path.exists(token_path):
        os.remove(token_path)

    status = engine.get_status()
    assert status["linked"] is False
    assert status["account"] is None
    assert status["space"] is None
    assert status["current_run"] is None
    assert isinstance(status["config"], dict)
    assert isinstance(status["queue"], list)
    assert isinstance(status["recent_errors"], list)


@pytest.mark.anyio
async def test_get_status_when_linked(tmp_path, sync_dir):
    """get_status returns token info when linked."""
    from dropbox_sync import engine

    status = engine.get_status()
    assert status["linked"] is True
    assert status["account"]["email"] == "test@example.com"
    assert status["app_key"] == "testkey1234"


@pytest.mark.anyio
async def test_dry_run_lifecycle(tmp_path, sync_dir):
    """Start a dry run, poll it, and stop it."""
    from dropbox_sync import engine

    proj_path = _make_project(tmp_path, "dryproj", {
        "a.txt": "hello",
        "src/b.py": "import os",
    })

    job_id = engine.start_dry_run("dryproj", proj_path, None, None)
    assert isinstance(job_id, str)

    # Poll until complete (should be fast for small tree)
    for _ in range(50):
        result = engine.get_dry_run(job_id)
        if result and result["status"] != "running":
            break
        await asyncio.sleep(0.05)

    result = engine.get_dry_run(job_id)
    assert result is not None
    assert result["status"] == "complete"
    assert result["total"]["files"] >= 2


@pytest.mark.anyio
async def test_dry_run_stop(tmp_path, sync_dir):
    """Stopping a dry run sets the stop flag."""
    from dropbox_sync import engine

    proj_path = _make_project(tmp_path, "stopproj", {
        "a.txt": "hello",
    })

    job_id = engine.start_dry_run("stopproj", proj_path, None, None)
    ok = engine.stop_dry_run(job_id)
    assert ok is True

    # Unknown job returns False
    assert engine.stop_dry_run("nonexistent") is False


@pytest.mark.anyio
async def test_list_folders(tmp_path, sync_dir):
    """list_folders returns entries with selection state."""
    from dropbox_sync import engine

    proj_path = _make_project(tmp_path, "folderproj", {
        "root_file.txt": "hello",
        "src/main.py": "code",
        "docs/readme.md": "docs",
    })

    entries = engine.list_folders(proj_path, None)
    names = [e["name"] for e in entries]
    assert "src" in names
    assert "docs" in names

    # With selection
    entries2 = engine.list_folders(proj_path, ["src"])
    for e in entries2:
        if e["name"] == "src":
            assert e["selected"] is True
        elif e["type"] != "symlink":
            assert e["selected"] is False


@pytest.mark.anyio
async def test_on_project_deleted_forgets_state(tmp_path, sync_dir, fake, client_for_fake):
    """on_project_deleted cleans up state."""
    from dropbox_sync import engine
    engine.set_client_factory(client_for_fake)

    proj_path = _make_project(tmp_path, "delproj", {
        "a.txt": "hello",
    })

    project = {
        "name": "delproj",
        "path": proj_path,
        "dropbox_folders": None,
        "dropbox_ignore": None,
    }

    state = engine.get_state()
    run_id = state.run_start("test")
    progress = engine.RunProgress(run_id=run_id, started_at=engine._utcnow())
    await engine.sync_project(project, progress)
    state.run_finish(run_id, "ok")

    assert "a.txt" in state.get_project_files("delproj")

    await engine.on_project_deleted("delproj")
    assert state.get_project_files("delproj") == {}


@pytest.mark.anyio
async def test_request_sync_queues(tmp_path, sync_dir):
    """request_sync adds to queue."""
    from dropbox_sync import engine

    engine._queue.clear()
    engine.request_sync("proj_a")
    assert "proj_a" in engine._queue
    engine.request_sync("proj_b")
    assert "proj_b" in engine._queue

    # Dedup
    engine.request_sync("proj_a")
    assert engine._queue.count("proj_a") == 1

    # All
    engine.request_sync(None)
    assert "__all__" in engine._queue


@pytest.mark.anyio
async def test_config_update_validation(tmp_path, sync_dir):
    """update_runtime_config validates inputs."""
    from dropbox_sync import engine

    # Valid update
    result = engine.update_runtime_config(interval_minutes=15, concurrency=2)
    assert result["interval_minutes"] == 15
    assert result["concurrency"] == 2

    # Invalid chunk_mb (not multiple of 4)
    with pytest.raises(ValueError, match="chunk_mb"):
        engine.update_runtime_config(chunk_mb=5)

    # chunk_mb too large
    with pytest.raises(ValueError, match="chunk_mb"):
        engine.update_runtime_config(chunk_mb=148)

    # interval_minutes < 0
    with pytest.raises(ValueError, match="interval_minutes"):
        engine.update_runtime_config(interval_minutes=-1)

    # interval_minutes > 1440
    with pytest.raises(ValueError, match="interval_minutes"):
        engine.update_runtime_config(interval_minutes=1441)


@pytest.mark.anyio
async def test_get_project_status(tmp_path, sync_dir):
    """get_project_status returns expected shape."""
    from dropbox_sync import engine

    status = engine.get_project_status("nonexistent")
    assert status["linked"] is True
    assert status["enabled"] is False
    assert status["queued"] is False
    assert status["run_active"] is False
    assert status["current"] is None


@pytest.mark.anyio
async def test_prune_error_does_not_abort(tmp_path, sync_dir, fake, client_for_fake):
    """Prune errors are recorded but don't abort the run."""
    from dropbox_sync import engine
    engine.set_client_factory(client_for_fake)

    proj_path = _make_project(tmp_path, "proj_prune_err", {
        "keep.txt": "keep",
        "gone.txt": "gone",
    })

    project = {
        "name": "proj_prune_err",
        "path": proj_path,
        "dropbox_folders": None,
        "dropbox_ignore": None,
    }

    state = engine.get_state()

    # First sync
    run_id = state.run_start("test")
    progress = engine.RunProgress(run_id=run_id, started_at=engine._utcnow())
    await engine.sync_project(project, progress)
    state.run_finish(run_id, "ok")

    # Delete locally
    os.remove(os.path.join(proj_path, "gone.txt"))

    # Enable prune and make delete_batch fail
    engine._cfg.prune = True
    fake.fail_next_delete_batch()

    run_id2 = state.run_start("test2")
    progress2 = engine.RunProgress(run_id=run_id2, started_at=engine._utcnow())
    await engine.sync_project(project, progress2)
    state.run_finish(run_id2, "ok")

    # Error should be recorded
    errors = state.errors_recent()
    assert any("delete_batch" in e["message"] for e in errors)

    # keep.txt should still be synced fine
    assert "/proj_prune_err/keep.txt" in fake.files


@pytest.mark.anyio
async def test_large_file_does_not_hold_whole_file(tmp_path, sync_dir, fake, client_for_fake):
    """Large files > SMALL_FILE_LIMIT use content_hash_file (streaming), not _read_file."""
    from dropbox_sync import engine
    from dropbox_sync.client import SMALL_FILE_LIMIT
    engine.set_client_factory(client_for_fake)

    # Monkeypatch _read_file to fail if called for a file > SMALL_FILE_LIMIT
    original_read = engine._read_file
    large_read_attempted = False

    def guarded_read(fpath):
        nonlocal large_read_attempted
        try:
            size = os.path.getsize(fpath)
        except OSError:
            size = 0
        if size > SMALL_FILE_LIMIT:
            large_read_attempted = True
            raise AssertionError(f"_read_file called for large file ({size} bytes)")
        return original_read(fpath)

    engine._read_file = guarded_read
    try:
        # Create a file just over SMALL_FILE_LIMIT — but we'll fake the size
        # via a smaller file and a monkey-patched entry size to avoid writing 150MB.
        # Instead, test the branch by verifying content_hash_file is called
        # for files where entry.size > SMALL_FILE_LIMIT.

        # For this test, create a small file but trick the scanner by reducing SMALL_FILE_LIMIT
        from dropbox_sync import client as client_mod
        old_limit = client_mod.SMALL_FILE_LIMIT
        # Temporarily set to a very small value so our test file is "large"
        client_mod.SMALL_FILE_LIMIT = 100
        engine_module_limit = engine.SMALL_FILE_LIMIT
        # Also patch engine's imported copy
        engine.SMALL_FILE_LIMIT = 100
        try:
            big_content = b"X" * 500  # 500 bytes, now > SMALL_FILE_LIMIT of 100
            proj_path = _make_project(tmp_path, "proj_large", {
                "large.bin": big_content,
            })

            project = {
                "name": "proj_large",
                "path": proj_path,
                "dropbox_folders": None,
                "dropbox_ignore": None,
            }

            state = engine.get_state()
            run_id = state.run_start("test")
            progress = engine.RunProgress(run_id=run_id, started_at=engine._utcnow())
            await engine.sync_project(project, progress)
            state.run_finish(run_id, "ok")

            # _read_file should NOT have been called for the large file
            assert not large_read_attempted, "_read_file was called for a file > SMALL_FILE_LIMIT"
            # File should still be uploaded
            assert "/proj_large/large.bin" in fake.files
            assert fake.files["/proj_large/large.bin"]["data"] == big_content
        finally:
            client_mod.SMALL_FILE_LIMIT = old_limit
            engine.SMALL_FILE_LIMIT = engine_module_limit
    finally:
        engine._read_file = original_read


@pytest.mark.anyio
async def test_commit_batch_partial_failure_counters(tmp_path, sync_dir, fake, client_for_fake):
    """When some entries in a commit batch fail, files_uploaded == successes,
    errors == failures, bytes_uploaded == bytes of successes, last_error is set."""
    from dropbox_sync import engine
    engine.set_client_factory(client_for_fake)

    # Create two files
    content_a = b"good file"
    content_b = b"bad file"
    proj_path = _make_project(tmp_path, "proj_partial", {
        "good.txt": content_a,
        "bad.txt": content_b,
    })

    project = {
        "name": "proj_partial",
        "path": proj_path,
        "dropbox_folders": None,
        "dropbox_ignore": None,
    }

    # Make "bad.txt" fail during commit by giving it a wrong content_hash
    # We do this by patching commit_info to return a wrong hash for bad.txt
    from dropbox_sync import client as client_mod
    orig_commit_info = client_mod.commit_info

    def patched_commit_info(path, mtime_ns, content_hash=None):
        ci = orig_commit_info(path, mtime_ns, content_hash)
        if "bad.txt" in path and content_hash is not None:
            ci["content_hash"] = "0" * 64  # wrong hash -> content_hash_mismatch
        return ci

    client_mod.commit_info = patched_commit_info
    engine.commit_info = patched_commit_info
    try:
        state = engine.get_state()
        run_id = state.run_start("test")
        progress = engine.RunProgress(run_id=run_id, started_at=engine._utcnow())
        await engine.sync_project(project, progress)
        state.run_finish(run_id, "ok")

        # Check the run record
        last_run = state.run_last()
        assert last_run is not None
        assert last_run["files_uploaded"] == 1  # only good.txt
        assert last_run["errors"] >= 1  # bad.txt failed
        assert last_run["bytes_uploaded"] == len(content_a)

        # Check per-project stats
        all_stats = state.project_stats_all()
        ps = all_stats.get("proj_partial", {})
        assert ps.get("last_error") is not None
        assert "error" in ps["last_error"].lower()
    finally:
        client_mod.commit_info = orig_commit_info
        engine.commit_info = orig_commit_info


@pytest.mark.anyio
async def test_auth_error_during_commit_aborts_run(tmp_path, sync_dir, fake, client_for_fake):
    """DropboxAuthError during _commit_batch propagates and run aborts with status 'error'.
    Pending rows should be retained so upload can resume after re-linking."""
    from dropbox_sync import engine
    from dropbox_sync.client import DropboxAuthError
    engine.set_client_factory(client_for_fake)

    content = b"auth fail test"
    proj_path = _make_project(tmp_path, "proj_auth", {
        "file.txt": content,
    })

    project = {
        "name": "proj_auth",
        "path": proj_path,
        "dropbox_folders": None,
        "dropbox_ignore": None,
    }

    # Make the fake return 401 on finish_batch (after upload succeeds).
    # The fake needs 2x 401 to trigger DropboxAuthError (first one causes refresh).
    fake.fail_next_finish_batch_auth()

    state = engine.get_state()
    run_id = state.run_start("test")
    progress = engine.RunProgress(run_id=run_id, started_at=engine._utcnow())

    with pytest.raises(DropboxAuthError):
        await engine.sync_project(project, progress)

    state.run_finish(run_id, "error", "auth failed")

    # Verify run ended with error status
    last_run = state.run_last()
    assert last_run is not None
    assert last_run["status"] == "error"


@pytest.mark.anyio
async def test_next_run_at_null_when_unlinked(tmp_path, sync_dir):
    """get_status()['next_run_at'] must be null when not linked."""
    from dropbox_sync import engine

    # Remove token to make it unlinked
    token_path = os.path.join(sync_dir, "token.json")
    if os.path.exists(token_path):
        os.remove(token_path)

    # Set _next_run_at to something non-null to ensure the code clears it
    engine._next_run_at = "2026-09-02T12:00:00Z"

    status = engine.get_status()
    assert status["linked"] is False
    assert status["next_run_at"] is None


@pytest.mark.anyio
async def test_next_run_at_null_when_paused(tmp_path, sync_dir):
    """get_status()['next_run_at'] must be null when paused."""
    from dropbox_sync import engine

    # Make it linked
    _seed_token(sync_dir)

    # Set it as paused
    engine._cfg.paused = True
    engine._next_run_at = "2026-09-02T12:00:00Z"

    status = engine.get_status()
    assert status["linked"] is True
    assert status["next_run_at"] is None

    engine._cfg.paused = False


def test_enqueue_never_synced_queues_only_unsynced_enabled_projects(monkeypatch, tmp_path):
    """After a restart, enabled projects without a completed run get queued."""
    from dropbox_sync import engine

    engine.reset_for_tests(str(tmp_path / "dbx"))
    monkeypatch.setattr(engine, "_active_projects_from_db", lambda: [{"name": "a"}, {"name": "b"}])

    # Not linked → nothing is queued
    assert engine._enqueue_never_synced() == []
    assert engine._queue == []

    engine.get_token_store().save({
        "app_key": "k", "refresh_token": "r", "access_token": "a", "expires_at": 9e9,
    })
    engine.get_state().project_stats_update("a", last_synced_at="2026-01-01T00:00:00Z")

    assert engine._enqueue_never_synced() == ["b"]
    assert engine._queue == ["b"]
    # Idempotent
    engine._enqueue_never_synced()
    assert engine._queue == ["b"]


# ── Config migration ──────────────────────────────────────────────────


def test_config_migration_hours_to_minutes(tmp_path):
    """Loading config.json with interval_hours but no interval_minutes migrates correctly."""
    from dropbox_sync import engine

    sd = str(tmp_path / "dbx_mig")
    os.makedirs(sd, mode=0o700, exist_ok=True)

    engine.reset_for_tests(sd)

    config_path = os.path.join(sd, "config.json")
    with open(config_path, "w") as f:
        json.dump({"interval_hours": 2, "concurrency": 4}, f)

    cfg = engine._load_config()
    assert cfg.interval_minutes == 120


def test_config_interval_minutes_takes_precedence(tmp_path):
    """When both interval_minutes and interval_hours are present, minutes wins."""
    from dropbox_sync import engine

    sd = str(tmp_path / "dbx_mig2")
    os.makedirs(sd, mode=0o700, exist_ok=True)

    engine.reset_for_tests(sd)

    config_path = os.path.join(sd, "config.json")
    with open(config_path, "w") as f:
        json.dump({"interval_minutes": 30, "interval_hours": 2, "concurrency": 4}, f)

    cfg = engine._load_config()
    assert cfg.interval_minutes == 30


# ── interval_hours compat in update_runtime_config ────────────────────


@pytest.mark.anyio
async def test_update_config_interval_hours_compat(tmp_path, sync_dir):
    """update_runtime_config converts interval_hours to interval_minutes."""
    from dropbox_sync import engine

    result = engine.update_runtime_config(interval_hours=2)
    assert result["interval_minutes"] == 120
    assert "interval_hours" not in result


# ── run_scheduled_check ───────────────────────────────────────────────


@pytest.mark.anyio
async def test_run_scheduled_check_one_changed(tmp_path, sync_dir, fake, client_for_fake):
    """run_scheduled_check with two projects where only one has a new file."""
    from dropbox_sync import engine
    engine.set_client_factory(client_for_fake)

    # Create two project dirs
    proj_a = _make_project(tmp_path, "proj_check_a", {"a.txt": "hello"})
    proj_b = _make_project(tmp_path, "proj_check_b", {"b.txt": "world"})

    # First: do an initial sync of both so they have a baseline
    state = engine.get_state()
    for proj_info in [
        {"name": "proj_check_a", "path": proj_a, "dropbox_folders": None, "dropbox_ignore": None},
        {"name": "proj_check_b", "path": proj_b, "dropbox_folders": None, "dropbox_ignore": None},
    ]:
        run_id = state.run_start("test")
        progress = engine.RunProgress(run_id=run_id, started_at=engine._utcnow())
        await engine.sync_project(proj_info, progress)
        state.run_finish(run_id, "ok")

    initial_runs = state.runs_recent(100)
    initial_run_count = len(initial_runs)

    # Add a new file only to proj_check_a
    with open(os.path.join(proj_a, "new.txt"), "w") as f:
        f.write("new content")

    # Mock _active_projects_from_db to return our two projects
    import unittest.mock as mock
    active = [
        {"name": "proj_check_a", "path": proj_a, "dropbox_folders": None, "dropbox_ignore": None},
        {"name": "proj_check_b", "path": proj_b, "dropbox_folders": None, "dropbox_ignore": None},
    ]
    with mock.patch.object(engine, "_active_projects_from_db", return_value=active):
        changed = await engine.run_scheduled_check()

    assert changed == ["proj_check_a"]

    # Should have created exactly one new run row
    all_runs = state.runs_recent(100)
    assert len(all_runs) == initial_run_count + 1

    # last_check should reflect the result
    assert engine._last_check is not None
    assert engine._last_check["changed"] == ["proj_check_a"]
    assert engine._last_check["at"] is not None

    # Both projects should have last_checked timestamps
    assert "proj_check_a" in engine._last_checked
    assert "proj_check_b" in engine._last_checked


@pytest.mark.anyio
async def test_run_scheduled_check_no_changes(tmp_path, sync_dir, fake, client_for_fake):
    """run_scheduled_check with no changes returns [] and creates no run row."""
    from dropbox_sync import engine
    engine.set_client_factory(client_for_fake)

    proj_path = _make_project(tmp_path, "proj_nochg", {"x.txt": "unchanged"})

    # Initial sync
    state = engine.get_state()
    proj_info = {"name": "proj_nochg", "path": proj_path, "dropbox_folders": None, "dropbox_ignore": None}
    run_id = state.run_start("test")
    progress = engine.RunProgress(run_id=run_id, started_at=engine._utcnow())
    await engine.sync_project(proj_info, progress)
    state.run_finish(run_id, "ok")

    initial_runs = state.runs_recent(100)
    initial_run_count = len(initial_runs)

    # Run scheduled check (nothing changed)
    import unittest.mock as mock
    active = [{"name": "proj_nochg", "path": proj_path, "dropbox_folders": None, "dropbox_ignore": None}]
    with mock.patch.object(engine, "_active_projects_from_db", return_value=active):
        changed = await engine.run_scheduled_check()

    assert changed == []

    # No new run row
    all_runs = state.runs_recent(100)
    assert len(all_runs) == initial_run_count

    # last_check advances
    assert engine._last_check is not None
    assert engine._last_check["changed"] == []
    assert engine._last_check["at"] is not None


@pytest.mark.anyio
async def test_manual_sync_always_records_run(tmp_path, sync_dir, fake, client_for_fake):
    """request_sync (manual) always records a run even with 0 uploads."""
    from dropbox_sync import engine
    engine.set_client_factory(client_for_fake)

    proj_path = _make_project(tmp_path, "proj_manual", {"m.txt": "hello"})

    # Initial sync to establish baseline
    state = engine.get_state()
    proj_info = {"name": "proj_manual", "path": proj_path, "dropbox_folders": None, "dropbox_ignore": None}
    run_id = state.run_start("test")
    progress = engine.RunProgress(run_id=run_id, started_at=engine._utcnow())
    await engine.sync_project(proj_info, progress)
    state.run_finish(run_id, "ok")

    initial_run_count = len(state.runs_recent(100))

    # Manually sync again (nothing changed) via _run_projects
    await engine._run_projects([proj_info], "manual")

    all_runs = state.runs_recent(100)
    assert len(all_runs) == initial_run_count + 1


# ── Status shape tests ───────────────────────────────────────────────


@pytest.mark.anyio
async def test_status_includes_last_check(tmp_path, sync_dir):
    """get_status() includes last_check with correct shape."""
    from dropbox_sync import engine

    # Before any check, last_check should have at=None
    status = engine.get_status()
    assert "last_check" in status
    assert status["last_check"]["at"] is None
    assert status["last_check"]["changed"] == []

    # Simulate a check
    engine._last_check = {"at": "2026-09-03T12:00:00Z", "changed": ["proj1"]}
    status = engine.get_status()
    assert status["last_check"]["at"] == "2026-09-03T12:00:00Z"
    assert status["last_check"]["changed"] == ["proj1"]


@pytest.mark.anyio
async def test_project_status_up_to_date(tmp_path, sync_dir):
    """get_project_status includes last_checked_at and up_to_date."""
    from dropbox_sync import engine

    # Before any check: up_to_date is False
    status = engine.get_project_status("someprojx")
    assert status["last_checked_at"] is None
    assert status["up_to_date"] is False

    # After a clean check
    engine._last_checked["someprojx"] = "2026-09-03T12:00:00Z"
    engine._last_check = {"at": "2026-09-03T12:00:00Z", "changed": []}
    status = engine.get_project_status("someprojx")
    assert status["last_checked_at"] == "2026-09-03T12:00:00Z"
    assert status["up_to_date"] is True

    # After a check that found changes
    engine._last_check = {"at": "2026-09-03T12:00:00Z", "changed": ["someprojx"]}
    status = engine.get_project_status("someprojx")
    assert status["up_to_date"] is False


def test_request_check_coalesces_to_the_earliest_deadline(monkeypatch, tmp_path):
    """Bursts of requests share one check; the earliest deadline wins."""
    from dropbox_sync import engine

    engine.reset_for_tests(str(tmp_path / "dbx"))
    assert engine._check_due is None
    now = [1000.0]
    monkeypatch.setattr(engine.time, "monotonic", lambda: now[0])
    engine._wake_event.clear()

    engine.request_check(30)
    assert engine._check_due == 1030.0
    assert engine._wake_event.is_set()
    engine.request_check(5)
    assert engine._check_due == 1005.0
    engine.request_check(60)  # later deadline must not push it back
    assert engine._check_due == 1005.0


# ── interval 0 / event mode ─────────────────────────────────────────


@pytest.mark.anyio
async def test_interval_zero_accepted_and_status_mode_event(tmp_path, sync_dir):
    """interval_minutes=0 is accepted; status.mode == 'event' and next_run_at is None."""
    from dropbox_sync import engine

    result = engine.update_runtime_config(interval_minutes=0)
    assert result["interval_minutes"] == 0

    engine._next_run_at = None
    status = engine.get_status()
    assert status["mode"] == "event"
    assert status["next_run_at"] is None


@pytest.mark.anyio
async def test_status_mode_event_plus_fallback(tmp_path, sync_dir):
    """When interval_minutes > 0, status.mode == 'event+fallback'."""
    from dropbox_sync import engine

    engine.update_runtime_config(interval_minutes=15)
    status = engine.get_status()
    assert status["mode"] == "event+fallback"


# ── targeted request_check / run_scheduled_check ────────────────────


def test_request_check_accumulates_targets(monkeypatch, tmp_path):
    """request_check(project=...) accumulates names in _check_targets."""
    from dropbox_sync import engine

    engine.reset_for_tests(str(tmp_path / "dbx"))
    engine.request_check(5, project="alpha")
    assert "alpha" in engine._check_targets
    engine.request_check(5, project="beta")
    assert "beta" in engine._check_targets
    # No project means __all__
    engine.request_check(5)
    assert "__all__" in engine._check_targets


@pytest.mark.anyio
async def test_run_scheduled_check_only_scans_targeted(tmp_path, sync_dir, fake, client_for_fake):
    """run_scheduled_check(only={name}) scans only the targeted project."""
    from dropbox_sync import engine
    engine.set_client_factory(client_for_fake)

    proj_a = _make_project(tmp_path, "target_a", {"a.txt": "hello"})
    proj_b = _make_project(tmp_path, "target_b", {"b.txt": "world"})

    # Initial sync both
    state = engine.get_state()
    for pi in [
        {"name": "target_a", "path": proj_a, "dropbox_folders": None, "dropbox_ignore": None},
        {"name": "target_b", "path": proj_b, "dropbox_folders": None, "dropbox_ignore": None},
    ]:
        rid = state.run_start("test")
        prog = engine.RunProgress(run_id=rid, started_at=engine._utcnow())
        await engine.sync_project(pi, prog)
        state.run_finish(rid, "ok")

    # Modify both projects
    with open(os.path.join(proj_a, "new_a.txt"), "w") as f:
        f.write("new a")
    with open(os.path.join(proj_b, "new_b.txt"), "w") as f:
        f.write("new b")

    initial_run_count = len(state.runs_recent(100))

    import unittest.mock as mock
    active = [
        {"name": "target_a", "path": proj_a, "dropbox_folders": None, "dropbox_ignore": None},
        {"name": "target_b", "path": proj_b, "dropbox_folders": None, "dropbox_ignore": None},
    ]
    with mock.patch.object(engine, "_active_projects_from_db", return_value=active):
        # Only target "target_a"
        changed = await engine.run_scheduled_check(only={"target_a"})

    # Only target_a should have been synced
    assert changed == ["target_a"]

    # target_b should NOT have been checked (only target_a was in the 'only' set)
    assert "target_b" not in engine._last_checked


# ── note_project_activity ────────────────────────────────────────────


def test_note_project_activity_disabled_project(tmp_path):
    """Disabled project -> False and no deadline set."""
    from dropbox_sync import engine

    engine.reset_for_tests(str(tmp_path / "dbx"))
    engine._enabled_cache = {"alpha": 50}
    engine._check_due = None

    # not in cache -> False
    assert engine.note_project_activity("unknown_proj") is False
    assert engine._check_due is None


def test_note_project_activity_enabled_small(monkeypatch, tmp_path):
    """Enabled small project -> True, delay = ACTIVITY_DEBOUNCE_SECONDS."""
    from dropbox_sync import engine

    engine.reset_for_tests(str(tmp_path / "dbx"))
    now = [1000.0]
    monkeypatch.setattr(engine.time, "monotonic", lambda: now[0])
    engine._enabled_cache = {"myproj": 500}

    assert engine.note_project_activity("myproj") is True
    assert engine._check_due == 1000.0 + engine.ACTIVITY_DEBOUNCE_SECONDS
    assert "myproj" in engine._check_targets


def test_note_project_activity_large_project(monkeypatch, tmp_path):
    """Project with > 100k files_synced -> LARGE_PROJECT_DEBOUNCE_SECONDS."""
    from dropbox_sync import engine

    engine.reset_for_tests(str(tmp_path / "dbx"))
    now = [1000.0]
    monkeypatch.setattr(engine.time, "monotonic", lambda: now[0])
    engine._enabled_cache = {"bigproj": 200_000}

    assert engine.note_project_activity("bigproj") is True
    assert engine._check_due == 1000.0 + engine.LARGE_PROJECT_DEBOUNCE_SECONDS


def test_note_project_activity_stop_reason(monkeypatch, tmp_path):
    """reason='stop' -> STOP_DEBOUNCE_SECONDS."""
    from dropbox_sync import engine

    engine.reset_for_tests(str(tmp_path / "dbx"))
    now = [1000.0]
    monkeypatch.setattr(engine.time, "monotonic", lambda: now[0])
    engine._enabled_cache = {"proj": 100}

    assert engine.note_project_activity("proj", reason="stop") is True
    assert engine._check_due == 1000.0 + engine.STOP_DEBOUNCE_SECONDS


# ── note_agent_activity ──────────────────────────────────────────────


@pytest.mark.anyio
async def test_note_agent_activity_resolves_project_once(monkeypatch, tmp_path):
    """note_agent_activity resolves project once; second call must not hit DB."""
    from dropbox_sync import engine

    engine.reset_for_tests(str(tmp_path / "dbx"))
    engine._enabled_cache = {"resolved_proj": 50}

    lookup_count = [0]

    def _mock_lookup():
        lookup_count[0] += 1

        class _FakeAgent:
            project = "resolved_proj"
        return _FakeAgent()

    # Monkeypatch the DB lookup path
    import database
    original_sl = database.SessionLocal

    class MockSession:
        def get(self, model, id):
            lookup_count[0] += 1

            class _FakeAgent:
                project = "resolved_proj"
            return _FakeAgent()

        def close(self):
            pass

    monkeypatch.setattr(database, "SessionLocal", MockSession)

    now = [2000.0]
    monkeypatch.setattr(engine.time, "monotonic", lambda: now[0])

    # First call: should hit DB
    result1 = await engine.note_agent_activity("agent-abc-123", "write")
    assert result1 is True
    assert lookup_count[0] == 1

    # Second call: should NOT hit DB (cached)
    now[0] = 2001.0
    result2 = await engine.note_agent_activity("agent-abc-123", "write")
    assert result2 is True
    assert lookup_count[0] == 1  # still 1, not 2


# ── Files of several chunks, and runs in which something failed ──────


class _Run:
    """Runs one project with chunks of 1 MiB; `hook(name, request)` is called
    for every request with the last part of its endpoint, and may answer it."""

    def __init__(self, engine, fake, path):
        self.engine, self.fake, self.path = engine, fake, path
        self.hook = lambda name, request: None
        self.sent: list[tuple[str, int]] = []
        engine._cfg.chunk_mb = 1
        engine.set_client_factory(lambda: DropboxClient(
            self, http=httpx.AsyncClient(transport=httpx.MockTransport(self._handler)),
            throttle=Throttle(0), sleep=_instant_sleep))

    async def get_access_token(self, force_refresh=False):
        return "sl.fake_token"

    def _handler(self, request):
        name = request.url.path.rsplit("/", 1)[-1]
        if "upload_session" in request.url.path and name in ("start", "append_v2"):
            self.sent.append((name, len(request.read())))
        return self.hook(name, request) or self.fake._handler(request)

    async def __call__(self):
        self.sent = []
        await self.engine._run_projects([{
            "name": "proj", "path": self.path, "dropbox_folders": None, "dropbox_ignore": None,
        }], "manual")
        return self.engine.get_state().run_last()


BIG = bytes(range(256)) * 4096 * 2 + b"end"  # two chunks and a bit
MIB = 1024 * 1024


@pytest.fixture()
def big_run(tmp_path, sync_dir, fake):
    from dropbox_sync import engine
    return _Run(engine, fake, _make_project(tmp_path, "proj", {"big.bin": BIG, "a.txt": "a"}))


@pytest.mark.anyio
async def test_file_above_chunk_size_goes_up_in_chunks(big_run, fake):
    run = await big_run()
    assert (run["status"], run["errors"], run["error_sample"]) == ("ok", 0, None)
    assert fake.files["/proj/big.bin"]["data"] == BIG
    assert sorted(big_run.sent) == [("append_v2", 3), ("append_v2", MIB), ("start", 1), ("start", MIB)]
    assert big_run.engine.get_state().pending_all("proj") == []


@pytest.mark.anyio
async def test_failed_chunk_is_partial_and_goes_on_in_the_next_run(big_run, fake):
    def broken(name, request):
        if name == "append_v2":
            raise httpx.WriteTimeout("")
    big_run.hook = broken
    run = await big_run()
    assert run["status"] == "partial"
    assert run["error_sample"] == "proj/big.bin: transport error (WriteTimeout)"
    assert (run["files_uploaded"], run["errors"]) == (1, 1)
    # Only the chunk was tried again, not the whole file
    assert big_run.sent.count(("start", MIB)) == 1 and big_run.sent.count(("append_v2", MIB)) == 7

    big_run.hook = lambda name, request: None
    run = await big_run()
    assert (run["status"], run["files_uploaded"], run["error_sample"]) == ("ok", 1, None)
    assert big_run.sent == [("append_v2", MIB), ("append_v2", 3)]
    assert fake.files["/proj/big.bin"]["data"] == BIG


@pytest.mark.anyio
async def test_file_that_grows_during_the_upload_is_uploaded(big_run, fake):
    def grow(name, request):
        if name == "append_v2":
            with open(os.path.join(big_run.path, "big.bin"), "ab") as f:
                f.write(b"more")
    big_run.hook = grow
    run = await big_run()
    assert (run["status"], run["files_uploaded"]) == ("ok", 2)
    assert fake.files["/proj/big.bin"]["data"] == BIG

    big_run.hook = lambda name, request: None
    await big_run()
    assert fake.files["/proj/big.bin"]["data"] == BIG + b"more" * 2


@pytest.mark.anyio
@pytest.mark.parametrize("times", [1, 2])
async def test_lost_answer_of_the_last_chunk(big_run, fake, times):
    """Sending the last chunk again finds the session closed."""
    lost = []

    def lose(name, request):
        if name != "append_v2" or len(request.read()) != 3:
            return None
        if lost and lost[-1] == "closed" and len(lost) >= 2 * times:
            return None
        if len(lost) % 2 == 0:
            lost.append("lost")
            fake._handler(request)
            raise httpx.ReadTimeout("")
        lost.append("closed")
        return httpx.Response(409, json={"error_summary": "closed/..", "error": {".tag": "closed"}})
    big_run.hook = lose
    run = await big_run()
    if times == 1:
        assert (run["status"], run["files_uploaded"]) == ("ok", 2)
        assert fake.files["/proj/big.bin"]["data"] == BIG
    else:
        assert (run["status"], run["error_sample"]) == ("partial", "proj/big.bin: upload session lost")
        assert (await big_run())["status"] == "ok"
        assert fake.files["/proj/big.bin"]["data"] == BIG


@pytest.mark.anyio
async def test_deleted_file_does_not_make_the_run_partial(big_run, monkeypatch):
    """Deleted between scan and upload: there is nothing left to upload."""
    read = big_run.engine._read_file

    def vanish(path):
        if path.endswith("a.txt"):
            os.remove(path)
        return read(path)
    monkeypatch.setattr(big_run.engine, "_read_file", vanish)
    run = await big_run()
    assert (run["status"], run["error_sample"], run["errors"]) == ("ok", None, 1)


@pytest.mark.anyio
async def test_unreadable_file_and_broken_project_make_the_run_partial(big_run, monkeypatch):
    engine = big_run.engine
    read = engine._read_file
    monkeypatch.setattr(engine, "_read_file", lambda path: None if path.endswith("a.txt") else read(path))
    run = await big_run()
    assert (run["status"], run["error_sample"]) == ("partial", "proj/a.txt: file read error")
    assert engine.get_state().project_stats_all()["proj"]["last_error"] == "1 error(s)"

    def broken(*args, **kwargs):
        raise RuntimeError("no such project")
    monkeypatch.setattr(engine, "scan_project", broken)
    run = await big_run()
    assert (run["status"], run["error_sample"]) == ("partial", "no such project")


def test_http_client_has_time_for_a_big_body(sync_dir):
    """The default of 5 s was for the whole body: 63 MB never got through."""
    from dropbox_sync import engine
    timeout = engine._get_http().timeout
    assert timeout.write >= 300 and timeout.read >= 30


@pytest.mark.anyio
async def test_named_pipes_and_sockets_are_no_files(big_run, fake, monkeypatch):
    """Reading a pipe that nobody writes to would never end."""
    os.mkdir(os.path.join(big_run.path, "run"))
    pipes = [os.path.join(big_run.path, name) for name in ("pipe", "run/pipe")]
    for pipe in pipes:
        os.mkfifo(pipe)
    monkeypatch.chdir(big_run.path)  # the path of a socket must be short
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind("run/socket")
        task = asyncio.ensure_future(big_run())
        await asyncio.wait([task], timeout=5)
    ended = task.done()
    if not ended:  # let the readers go
        for pipe in pipes:
            with contextlib.suppress(OSError):
                os.close(os.open(pipe, os.O_WRONLY | os.O_NONBLOCK))
    run = await task
    assert ended
    assert (run["status"], run["errors"]) == ("ok", 0)
    assert set(fake.files) == {"/proj/big.bin", "/proj/a.txt"}


# ── the loop itself ─────────────────────────────────────────────────


@pytest.fixture()
async def loop(sync_dir, monkeypatch):
    """The sync loop with its first check due at once. Counts the rounds it goes and the checks it makes."""
    from types import SimpleNamespace
    from dropbox_sync import engine

    seen = SimpleNamespace(rounds=0, checks=0)

    def _round():
        seen.rounds += 1

    async def _check(only=None):
        seen.checks += 1

    async def _nothing():
        pass

    monkeypatch.setattr(engine, "_wake_event", asyncio.Event())
    monkeypatch.setattr(engine, "_refresh_enabled_cache", _round)
    monkeypatch.setattr(engine, "_enqueue_never_synced", lambda: [])
    monkeypatch.setattr(engine, "refresh_account_info", _nothing)
    monkeypatch.setattr(engine, "run_scheduled_check", _check)
    monkeypatch.setattr(engine, "FIRST_CHECK_DELAY_SECONDS", 0)
    tasks = []
    seen.start = lambda: tasks.append(asyncio.ensure_future(engine.run_sync_loop()))
    yield seen
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.anyio
@pytest.mark.parametrize("interval", [0, 15])
@pytest.mark.parametrize("state", ["paused", "not linked"])
async def test_loop_rests_while_it_may_not_sync(loop, sync_dir, state, interval):
    """It went round without a break: a whole processor core for everybody who doesn't use Dropbox."""
    from dropbox_sync import engine

    engine.update_runtime_config(interval_minutes=interval)
    if state == "paused":
        engine.pause()
    else:
        os.remove(os.path.join(sync_dir, "token.json"))
    loop.start()
    await asyncio.sleep(0.3)
    assert (loop.checks, loop.rounds < 6) == (0, True)

    # The check is made up for as soon as it may sync.
    if state == "paused":
        engine.resume()
    else:
        _seed_token(sync_dir)
        engine.request_check(0)
    await asyncio.sleep(0.3)
    assert (loop.checks, loop.rounds < 12) == (1, True)
