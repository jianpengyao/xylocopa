"""Renaming a project takes everything along that names it."""

import os
import subprocess

import pytest
import yaml

from models import AttentionJob, Base, Project, Task, WebApp


@pytest.fixture()
def project(db_session, tmp_path, monkeypatch):
    import dropbox_sync.engine as dbx
    import routers.projects as rp

    async def _nothing(*args):  # would build a real Dropbox HTTPS client
        return None

    monkeypatch.setattr(rp, "PROJECT_CONFIGS_PATH", str(tmp_path))
    monkeypatch.setattr(dbx, "on_project_renamed", _nothing)
    monkeypatch.setattr(dbx, "on_project_deleted", _nothing)
    monkeypatch.setattr("config.PROJECTS_DIR", str(tmp_path))
    (tmp_path / "old").mkdir()
    (tmp_path / "registry.yaml").write_text(yaml.dump({"projects": [{"name": "old", "path": str(tmp_path / "old")}]}))
    db_session.add(Project(name="old", display_name="old", path=str(tmp_path / "old")))
    db_session.commit()
    return tmp_path


def web_app(name):
    return WebApp(project=name, kind="static", target="viewer/index.html", title="Viewer")


@pytest.mark.anyio
async def test_web_apps_and_reminders_move_too(client, db_session, project):
    db_session.add_all([
        web_app("old"),
        AttentionJob(project_name="old", title="Look", trigger_type="at", action_type="notify"),
        Task(title="t", project="old", project_name="old"),
        web_app("other"),
    ])
    db_session.commit()

    r = await client.put("/api/projects/old/rename", json={"new_name": "new"})
    assert r.status_code == 200, r.text
    db_session.expire_all()
    assert sorted(w.project for w in db_session.query(WebApp)) == ["new", "other"]
    assert db_session.query(AttentionJob).one().project_name == "new"
    task = db_session.query(Task).one()
    assert (task.project, task.project_name) == ("new", "new")
    assert (project / "new").is_dir() and not (project / "old").exists()
    assert yaml.safe_load((project / "registry.yaml").read_text())["projects"][0]["name"] == "new"


@pytest.mark.anyio
async def test_leftover_web_app_of_a_deleted_project_is_no_obstacle(client, db_session, project):
    db_session.add_all([web_app("old"), web_app("new")])
    db_session.commit()
    r = await client.put("/api/projects/old/rename", json={"new_name": "new"})
    assert r.status_code == 200, r.text
    assert [w.project for w in db_session.query(WebApp)] == ["new"]


@pytest.mark.anyio
async def test_deleting_a_project_removes_its_web_apps(client, db_session, project):
    db_session.add_all([web_app("old"), web_app("other")])
    db_session.commit()
    r = await client.delete("/api/projects/old")
    assert r.status_code == 200, r.text
    assert [w.project for w in db_session.query(WebApp)] == ["other"]


def test_every_column_with_a_project_name_is_found():
    """The rename goes by these two column names. A new table must use one of them."""
    linked = {(t.name, c.name) for t in Base.metadata.sorted_tables for c in t.columns
              if any(f.target_fullname == "projects.name" for f in c.foreign_keys)}
    assert {column for _, column in linked} <= {"project", "project_name"}


@pytest.mark.anyio
async def test_folder_of_the_new_name_is_not_taken_over(client, db_session, project):
    (project / "old" / "mine.txt").write_text("mine")
    (project / "new").mkdir()
    (project / "new" / "other.txt").write_text("other")
    r = await client.put("/api/projects/old/rename", json={"new_name": "new"})
    assert r.status_code == 409, r.text
    assert "'new'" in r.json()["detail"]
    db_session.expire_all()
    assert [(p.name, p.path) for p in db_session.query(Project)] == [("old", str(project / "old"))]
    assert (project / "old" / "mine.txt").exists() and (project / "new" / "other.txt").exists()
    assert yaml.safe_load((project / "registry.yaml").read_text())["projects"][0]["name"] == "old"


@pytest.mark.anyio
async def test_nothing_changes_if_the_folder_cannot_be_renamed(client, db_session, project, monkeypatch):
    def fail(*args):
        raise PermissionError("not yours")

    monkeypatch.setattr("os.rename", fail)
    with pytest.raises(PermissionError):
        await client.put("/api/projects/old/rename", json={"new_name": "new"})
    db_session.expire_all()
    assert [p.name for p in db_session.query(Project)] == ["old"]
    assert yaml.safe_load((project / "registry.yaml").read_text())["projects"][0]["name"] == "old"


def git(folder, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=folder,
                          check=True, capture_output=True, text=True).stdout.strip()


@pytest.mark.anyio
async def test_worktrees_go_on_after_a_rename(client, db_session, project):
    from session_cache import session_source_dir
    old, tree = project / "old", project / "old" / ".claude" / "worktrees" / "try"
    git(old, "init", "-q")
    git(old, "commit", "-q", "--allow-empty", "-m", "first")
    git(old, "worktree", "add", "-q", "-b", "try", str(tree))
    (tree / "notes.txt").write_text("not committed yet")
    os.makedirs(session_source_dir(str(tree)))
    open(os.path.join(session_source_dir(str(tree)), "s1.jsonl"), "w").close()

    r = await client.put("/api/projects/old/rename", json={"new_name": "new"})
    assert r.status_code == 200, r.text
    tree = project / "new" / ".claude" / "worktrees" / "try"
    assert git(tree, "status", "--porcelain") == "?? notes.txt"
    assert str(tree) in git(project / "new", "worktree", "list")
    assert os.listdir(session_source_dir(str(tree))) == ["s1.jsonl"]


@pytest.mark.anyio
async def test_deleting_a_project_elsewhere_leaves_the_folder_of_its_name(client, db_session, project, tmp_path_factory):
    elsewhere = tmp_path_factory.mktemp("disk") / "work"
    elsewhere.mkdir()
    db_session.add(Project(name="work", display_name="work", path=str(elsewhere)))
    db_session.commit()
    (project / "work").mkdir()  # nobody's project
    r = await client.delete("/api/projects/work")
    assert r.status_code == 200, r.text
    assert (project / "work").is_dir() and elsewhere.is_dir()
    assert str(elsewhere) in r.json()["detail"]


@pytest.mark.anyio
async def test_work_in_a_worktree_is_not_committed_when_it_becomes_a_project(client, db_session, project):
    from main import app
    from worker_manager import WorkerManager
    git(project / "old", "init", "-q")
    git(project / "old", "commit", "-q", "--allow-empty", "-m", "first")
    git(project / "old", "worktree", "add", "-q", "-b", "side", str(project / "side"))
    (project / "side" / "draft.txt").write_text("mine")
    app.state.worker_manager = WorkerManager()
    try:
        r = await client.post("/api/projects", json={"name": "side"})
    finally:
        del app.state.worker_manager
    assert r.status_code == 201, r.text
    assert git(project / "side", "log", "--format=%s") == "first"
    assert "?? draft.txt" in git(project / "side", "status", "--porcelain")
