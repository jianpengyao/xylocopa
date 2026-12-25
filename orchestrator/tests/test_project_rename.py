"""Renaming a project takes everything along that names it."""

import os
import subprocess
from unittest.mock import MagicMock

import pytest
import yaml

from models import AttentionJob, Base, Project, Task, WebApp
from tests.background import until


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


async def found(client, project, path):
    """Whether the chat shows this file, by the address that the page builds for it."""
    answer = await client.get(f"/api/files/{project}/{path}")
    batch = await client.post("/api/files/exists-batch", json={"items": [{"project": project, "path": path}]})
    assert batch.json()["results"][0]["exists"] == (answer.status_code == 200)
    return answer.text if answer.status_code == 200 else None


@pytest.fixture()
def nothing_kept(monkeypatch):
    import routers.files
    monkeypatch.setattr(routers.files, "_EXISTS_CACHE_TTL", 0)


@pytest.mark.anyio
@pytest.mark.parametrize("linked", [False, True], ids=["folder", "link"])
async def test_old_chats_still_show_their_files(client, db_session, project, nothing_kept, tmp_path_factory, linked):
    if linked:  # the project's files are somewhere else
        (project / "old").rmdir()
        elsewhere = tmp_path_factory.mktemp("elsewhere") / "work"
        elsewhere.mkdir()
        (project / "old").symlink_to(elsewhere)
    (project / "old" / "plots").mkdir()
    (project / "old" / "plots" / "loss.txt").write_text("mine")
    before = str(project / "old" / "plots" / "loss.txt").lstrip("/")
    real = os.path.realpath(project / "old" / "plots" / "loss.txt").lstrip("/")
    (project / "all").symlink_to(project)
    through = str(project / "all" / "old" / "plots" / "loss.txt").lstrip("/")
    assert await found(client, "old", real) == await found(client, "old", through) == "mine"

    for old, new in (("old", "new"), ("new", "newer")):
        r = await client.put(f"/api/projects/{old}/rename", json={"new_name": new})
        assert r.status_code == 200, r.text
        assert await found(client, new, "plots/loss.txt") == "mine"
        assert await found(client, "old", "plots/loss.txt") == "mine"
        assert await found(client, new, before) == "mine"  # the whole path, as the chat has it
        assert await found(client, new, through) == "mine"
        if linked:  # its agents work in the real folder and name their files by it
            assert await found(client, new, real) == "mine"
        assert await found(client, new, "old/plots/loss.txt") == "mine"
    assert await found(client, "new", "plots/loss.txt") == "mine"
    assert await found(client, "never", "plots/loss.txt") is None

    # The name goes back, or to another project: that is the one it means then.
    r = await client.put("/api/projects/newer/rename", json={"new_name": "new"})
    assert r.status_code == 200, r.text
    (project / "old").mkdir()
    (project / "old" / "plots").mkdir()
    (project / "old" / "plots" / "loss.txt").write_text("another")
    db_session.add(Project(name="old", display_name="old", path=str(project / "old")))
    db_session.commit()
    assert await found(client, "new", "plots/loss.txt") == "mine"
    assert await found(client, "newer", "plots/loss.txt") == "mine"
    assert await found(client, "old", "plots/loss.txt") == "another"


@pytest.mark.anyio
async def test_another_folder_with_the_new_name_is_not_the_project(client, db_session, project, nothing_kept, monkeypatch):
    """The user renames "old" to "new", and there is a ~/new already."""
    monkeypatch.setenv("HOME", str(project))
    for path in ("home/old", "home/new", "work"):
        (project / path).mkdir(parents=True)
    (project / "old").rmdir()
    (project / "old").symlink_to(project / "home" / "old")
    for name in ("old", "new"):
        (project / "home" / name / "main.txt").write_text(f"the {name} one")
    assert (await client.put("/api/projects/old/rename", json={"new_name": "new"})).status_code == 200
    assert await found(client, "new", "~/home/old/main.txt") == "the old one"
    assert await found(client, "new", "~/home/new/main.txt") is None
    assert await found(client, "new", "new/main.txt") == await found(client, "new", "old/main.txt") == "the old one"


@pytest.mark.anyio
async def test_the_page_hears_of_a_former_name(client, db_session, project, monkeypatch):
    """It moves its settings and drafts, and an old address leads to the project."""
    async def names():
        return {f["name"]: f["former_names"] for f in (await client.get("/api/projects/folders")).json()}

    told = []

    async def tell(name):
        told.append(name)

    monkeypatch.setattr("websocket.emit_project_update", tell)
    assert await names() == {"old": []}
    for old, new in (("old", "new"), ("new", "newer")):
        assert (await client.put(f"/api/projects/{old}/rename", json={"new_name": new})).status_code == 200
    assert await names() == {"newer": ["old", "new"]} and told == ["new", "newer"]
    (project / "old").mkdir()  # the name means this one now
    assert await names() == {"newer": ["new"], "old": []}


@pytest.mark.anyio
async def test_waiting_tasks_keep_their_files(client, db_session, project):
    """The agent that starts on it later reads the path in the description."""
    text = f"Look [Attached file: {project}/%s/.tidier/uploads/a.png] and at {project}/old-2/b.png"
    db_session.add_all([Task(title="mine", project_name="old", description=text % "old"),
                        Task(title="another's", description=text % "old"), Task(title="none", project_name="old")])
    db_session.commit()
    r = await client.put("/api/projects/old/rename", json={"new_name": "new"})
    assert r.status_code == 200, r.text
    db_session.expire_all()
    assert {t.title: t.description for t in db_session.query(Task)} == {
        "mine": text % "new", "another's": text % "new", "none": None}


@pytest.mark.anyio
async def test_a_draft_from_before_is_started_with_its_files(client, db_session, project, launches, monkeypatch):
    """Another device can have it, or a page that was open all the time."""
    import main
    from agent_dispatcher import AgentDispatcher
    from worker_manager import WorkerManager
    dispatcher = AgentDispatcher(MagicMock(spec=WorkerManager))
    monkeypatch.setattr(dispatcher, "_emit", lambda message: message.close())
    monkeypatch.setattr("agent_dispatcher._query_insights_threadsafe", lambda *args: [])
    monkeypatch.setattr(main.app.state, "agent_dispatcher", dispatcher, raising=False)
    (project / "old" / ".tidier" / "uploads").mkdir(parents=True)
    (project / "old" / ".tidier" / "uploads" / "a1b2_a.png").touch()
    assert (await client.put("/api/projects/old/rename", json={"new_name": "new"})).status_code == 200
    draft = f"Look [Attached file: {project}/%s/.tidier/uploads/a1b2_a.png]"
    task = (await client.post("/api/v2/tasks", json={"description": draft % "old", "project_name": "new"})).json()
    assert (await client.post(f"/api/v2/tasks/{task['id']}/dispatch")).status_code == 200
    assert (await client.post("/api/agents", json={"project": "new", "prompt": draft % "old"})).status_code == 201
    await until(lambda: len(launches.prompts) == 2)
    assert all(draft % "new" in prompt and draft % "old" not in prompt for prompt in launches.prompts)


@pytest.mark.anyio
async def test_only_files_are_found_by_a_former_name(client, db_session, project):
    """Whoever deletes or changes a project has to name it as it is called now."""
    assert (await client.put("/api/projects/old/rename", json={"new_name": "new"})).status_code == 200
    assert (await client.get("/api/projects/old/file", params={"path": "PROGRESS.md"})).status_code == 404
    assert (await client.put("/api/projects/old/rename", json={"new_name": "other"})).status_code == 404
    assert (await client.post("/api/projects/old/archive")).status_code == 404
    assert (await client.delete("/api/projects/old")).status_code == 404
    assert (project / "new").is_dir()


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
