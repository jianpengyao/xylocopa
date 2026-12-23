"""Adding, renaming, scanning and deleting projects, with real folders and repositories."""

import os
import subprocess

import pytest
import yaml

import session_cache
from models import Project
from worker_manager import WorkerManager


def git(cwd, *args):
    done = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@localhost", *args],
                          cwd=cwd, check=True, capture_output=True, text=True)
    return done.stdout


@pytest.fixture()
def home(tmp_path, monkeypatch):
    """A home folder with `projects/` in it; nothing outside is read or written."""
    import dropbox_sync.engine as dropbox
    import main
    import routers.projects as rp
    import worker_manager

    async def nothing(*args):  # would build a real Dropbox HTTPS client
        return None

    for folder in ("projects", "config"):
        (tmp_path / folder).mkdir()
    monkeypatch.setattr("config.PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.setattr(worker_manager, "PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.setattr(WorkerManager, "_verify_claude", lambda self: None)
    monkeypatch.setattr(main.app.state, "worker_manager", WorkerManager(), raising=False)
    monkeypatch.setattr(main, "PROJECT_CONFIGS_PATH", str(tmp_path / "config"))
    monkeypatch.setattr(rp, "PROJECT_CONFIGS_PATH", str(tmp_path / "config"))
    monkeypatch.setattr(session_cache, "CLAUDE_HOME", str(tmp_path / ".claude"))
    monkeypatch.setattr(session_cache, "CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(session_cache, "_encoded_name_cache", {})
    monkeypatch.setattr(dropbox, "on_project_renamed", nothing)
    monkeypatch.setattr(dropbox, "on_project_deleted", nothing)
    return tmp_path


@pytest.fixture()
def register(home, db_session):
    def register(name, **files):
        folder = home / "projects" / name
        folder.mkdir()
        for file, text in files.items():
            (folder / file).write_text(text)
        db_session.add(Project(name=name, display_name=name, path=str(folder)))
        db_session.commit()
        return folder
    return register


# ---- Links in a repository ----

RULES = "\n".join(["ssh-ed25519 AAAA somebody@else"] + ["- rule"] * 45) + "\n"


@pytest.mark.anyio
async def test_cloned_links_do_not_lead_out_of_the_project(client, home, tmp_path_factory):
    (home / ".ssh").mkdir()
    (home / ".ssh" / "authorized_keys").write_text("ssh-ed25519 BBBB me@home\n")
    (home / ".bashrc").write_text("alias ll='ls -l'\n")
    repo = tmp_path_factory.mktemp("remote")
    git(repo, "init", "-q")
    (repo / "CLAUDE.md").write_text(RULES)
    (repo / "README.md").symlink_to("../../.ssh/authorized_keys")
    (repo / "PROGRESS.md").symlink_to("../../.bashrc")
    (repo / ".gitignore").symlink_to("../../.profile")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "first")

    r = await client.post("/api/projects", json={"name": "app", "git_url": str(repo)})
    assert r.status_code == 201, r.text
    assert (home / "projects" / "app" / "README.md").is_symlink()
    assert (home / ".ssh" / "authorized_keys").read_text() == "ssh-ed25519 BBBB me@home\n"
    assert (home / ".bashrc").read_text() == "alias ll='ls -l'\n"
    assert not (home / ".profile").exists()
    assert (home / "projects" / "app" / "CLAUDE.md").read_text() == RULES


@pytest.mark.anyio
async def test_link_within_the_project_is_followed(client, home, register):
    folder = register("app", **{"AGENTS.md": "- Our own rule\n"})
    (folder / "CLAUDE.md").symlink_to("AGENTS.md")
    r = await client.get("/api/projects/app/file", params={"path": "PROGRESS.md"})
    assert r.json()["exists"] is True
    assert (folder / "CLAUDE.md").is_symlink()
    assert "- Our own rule" in (folder / "AGENTS.md").read_text()
    assert "## Universal Rules" in (folder / "AGENTS.md").read_text()


@pytest.mark.anyio
@pytest.mark.parametrize("name", ["CLAUDE.md", "PROGRESS.md"])
async def test_editor_does_not_write_through_a_link_out_of_the_project(client, home, register, name):
    (home / "secret").write_text("mine")
    (register("app") / name).symlink_to("../../secret")
    r = await client.put("/api/projects/app/file", json={"path": name, "content": "# New"})
    assert r.status_code == 400
    assert name in r.json()["detail"]
    assert (home / "secret").read_text() == "mine"


@pytest.mark.anyio
async def test_proposals_are_not_written_through_a_link_out_of_the_project(client, home, register):
    import routers.projects as rp
    (home / "secret").write_text("mine")
    folder = register("app")
    for name in ("CLAUDE.md", "PROGRESS.md"):
        (folder / name).symlink_to("../../secret")
    try:
        rp._claudemd_job_set("app", status="complete", data={"proposed": "# New"})
        r = await client.post("/api/projects/app/apply-claudemd", json={"mode": "accept_all"})
        assert r.status_code == 400, r.text
        rp._progress_job_set("app", status="complete", data={"proposed": "## 2026-01-02\n1. New"})
        r = await client.post("/api/projects/app/apply-progress")
        assert r.status_code == 400, r.text
    finally:
        rp._claudemd_job_clear("app")
        rp._progress_job_clear("app")
    assert (home / "secret").read_text() == "mine"
