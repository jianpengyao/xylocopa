"""Adding, renaming, scanning and deleting projects, with real folders and repositories."""

import asyncio
import errno
import os
import socket
import subprocess
import time
from datetime import datetime, timezone
from unittest import mock

import pytest
from sqlalchemy.exc import OperationalError

import session_cache
from models import Agent, AgentStatus, Message, MessageRole, Project, Task, TaskStatus
from tests.background import until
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
    ours = (home / "projects" / "app" / "CLAUDE.md").read_text()
    assert "## Universal Rules" in ours and RULES.strip() in ours  # README.md can't take the long rules


@pytest.mark.anyio
async def test_a_shared_readme_does_not_keep_a_project_from_its_files(client, home, register):
    """The package of a monorepo links to the README.md one folder up."""
    (home / "README.md").write_text("# All packages\n")
    folder = register("app")
    (folder / "README.md").symlink_to("../../README.md")
    r = await client.put("/api/projects/app/file", json={"path": "CLAUDE.md", "content": ""})
    assert r.status_code == 200 and "## Universal Rules" in r.json()["content"]
    assert (folder / "PROGRESS.md").exists()
    assert (home / "README.md").read_text() == "# All packages\n"


@pytest.mark.anyio
async def test_a_readme_that_is_also_the_claude_md_stays(client, register):
    """Its text was moved to README.md, which is the same file, and then replaced."""
    text = "# My app\n" + "how to use it\n" * 60
    folder = register("app", **{"README.md": text})
    (folder / "CLAUDE.md").symlink_to("README.md")
    r = await client.get("/api/projects/app/file", params={"path": "PROGRESS.md"})
    assert r.json()["exists"] is True
    assert (folder / "README.md").read_text() == text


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


# ---- Deleting ----

@pytest.fixture()
def old_tasks_table(db_engine):
    """Databases of older versions have a tasks table without ON DELETE."""
    with db_engine.connect() as conn:
        create = conn.exec_driver_sql("SELECT sql FROM sqlite_master WHERE name = 'tasks'").scalar()
        assert "ON DELETE" in create
        conn.exec_driver_sql("DROP TABLE tasks")
        conn.exec_driver_sql(create.replace(" ON DELETE SET NULL", "").replace(" ON DELETE CASCADE", ""))
        conn.commit()


@pytest.fixture()
def finished(home, register, db_session):
    """A project with a finished task and the transcript of its agent."""
    folder = register("app", **{"code.py": "x = 1\n"})
    transcript = home / ".claude" / "projects" / session_cache.encode_project_path(str(folder)) / "s1.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text("{}\n")
    db_session.add(Agent(id="a1", project="app", name="a", status=AgentStatus.STOPPED, session_id="s1"))
    db_session.flush()
    db_session.add(Message(agent_id="a1", role=MessageRole.USER, content="hi"))
    db_session.add(Task(id="t1", title="t", project_name="app", status=TaskStatus.COMPLETE, agent_id="a1"))
    db_session.commit()
    return transcript


@pytest.mark.anyio
async def test_delete_with_a_task_in_an_older_database(client, home, old_tasks_table, finished, db_session):
    db_session.add_all([Project(name="other", display_name="other", path="/nowhere"),
                        Task(id="t2", title="moved there", project="app", project_name="other")])
    db_session.commit()
    r = await client.delete("/api/projects/app")
    assert r.status_code == 200, r.text
    db_session.expire_all()
    assert [p.name for p in db_session.query(Project)] == ["other"]
    assert [t.id for t in db_session.query(Task)] == ["t2"]
    assert db_session.query(Agent).count() == db_session.query(Message).count() == 0
    assert not finished.exists()
    assert (home / "projects" / ".trash" / "app" / "code.py").exists()


@pytest.mark.anyio
async def test_transcripts_stay_if_the_project_stays(client, home, finished, db_session, monkeypatch):
    def fail(self):
        raise OperationalError("COMMIT", {}, Exception("database is locked"))

    with monkeypatch.context() as patch, pytest.raises(OperationalError):
        patch.setattr("sqlalchemy.orm.Session.commit", fail)
        await client.delete("/api/projects/app")
    db_session.expire_all()
    assert db_session.query(Project).count() == db_session.query(Agent).count() == 1
    assert finished.exists()


@pytest.mark.anyio
async def test_older_folder_in_the_trash_is_kept(client, home, register):
    for text in ("first", "second", "third"):
        register("app", **{"notes.txt": text})
        r = await client.delete("/api/projects/app")
        assert r.status_code == 200, r.text
    listed = [f["name"] for f in (await client.get("/api/projects/trash")).json()]
    assert listed == ["app", "app-2", "app-3"]
    trash = home / "projects" / ".trash"
    assert [(trash / name / "notes.txt").read_text() for name in listed] == ["first", "second", "third"]
    assert "app-3" in r.json()["detail"]


# ---- registry.yaml ----

@pytest.mark.parametrize("text", ["", "# no projects yet\n", "projects:\n"])
def test_start_with_an_empty_registry(home, db_session, text):
    from main import load_registry
    (home / "config" / "registry.yaml").write_text(text)
    load_registry(db_session)
    assert db_session.query(Project).count() == 0


@pytest.mark.anyio
@pytest.mark.parametrize("change", [
    lambda client: client.post("/api/projects", json={"name": "new"}),
    lambda client: client.put("/api/projects/app/rename", json={"new_name": "new"}),
    lambda client: client.post("/api/projects/app/archive"),
], ids=["create", "rename", "archive"])
async def test_registry_survives_a_failed_write(client, home, register, monkeypatch, change):
    register("app")
    registry = home / "config" / "registry.yaml"
    registry.write_text("projects:\n- name: app\n  default_model: claude-opus-5-6\n")
    before = registry.read_text()

    real_open = open

    def open_on_full_disk(file, mode="r", *args, **kwargs):
        opened = real_open(file, mode, *args, **kwargs)
        if "w" in mode and "registry.yaml" in str(file):
            opened.close()  # emptied, and nothing can be written
            raise OSError(errno.ENOSPC, "No space left on device")
        return opened

    monkeypatch.setattr("builtins.open", open_on_full_disk)
    with pytest.raises(OSError):
        await change(client)
    assert registry.read_text() == before
    assert os.listdir(home / "config") == ["registry.yaml"]


# ---- Cloning ----

@pytest.fixture()
def silent_remote():
    """The URL of a git server that accepts a connection and never answers."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        yield f"git://127.0.0.1:{server.getsockname()[1]}/app"


@pytest.fixture()
async def longest_pause():
    """How long the event loop has stood still at most, in seconds."""
    longest = [0.0]

    async def watch():
        while True:
            before = time.monotonic()
            await asyncio.sleep(0.01)
            longest[0] = max(longest[0], time.monotonic() - before)

    watching = asyncio.create_task(watch())
    yield lambda: longest[0]
    watching.cancel()


@pytest.mark.anyio
async def test_unfinished_clone_is_no_project(client, home, db_session, silent_remote, longest_pause, monkeypatch):
    run = subprocess.run
    monkeypatch.setattr(subprocess, "run", lambda *args, **kw: run(*args, **{**kw, "timeout": 2}))
    for _ in range(2):  # the second try must not take what is left of the first for the project
        creating = asyncio.create_task(client.post("/api/projects", json={"name": "app", "git_url": silent_remote}))
        await until(lambda: os.listdir(home / "projects"))
        assert (await client.get("/api/projects")).json() == []
        assert (await client.get("/api/projects/folders")).json() == []
        r = await creating
        assert r.status_code == 400, r.text
        assert "timed out" in r.json()["detail"]
        assert os.listdir(home / "projects") == []
        assert db_session.query(Project).count() == 0
    assert longest_pause() < 1.5


@pytest.mark.anyio
async def test_first_commit_of_a_large_folder_holds_nothing_up(client, home, longest_pause, monkeypatch):
    run = subprocess.run

    def slow_add(args, **kw):
        if args[:2] == ["git", "add"]:
            time.sleep(2)
        return run(args, **kw)

    monkeypatch.setattr(subprocess, "run", slow_add)
    (home / "projects" / "data").mkdir()
    (home / "projects" / "data" / "big.bin").write_text("x")
    r = await client.post("/api/projects", json={"name": "data"})
    assert r.status_code == 201, r.text
    assert "big.bin" in git(home / "projects" / "data", "ls-files")
    assert longest_pause() < 1.5


# ---- Files that are not what they should be ----

@pytest.mark.anyio
@pytest.mark.parametrize("name, content", [
    (".gitignore", "gebäude/\n".encode("latin-1")),
    ("requirements.txt", "torch==2.0\n".encode("utf-16")),
    ("pyproject.toml", "# gebäude\n".encode("latin-1")),
    ("Gemfile", "# gebäude\n".encode("latin-1")),
    ("Makefile", "# gebäude\nbuild:\n".encode("latin-1")),
    ("package.json", b'{"dependencies": null, "scripts": null}'),
    ("package.json", b'["a", "list"]'),
    ("package.json", b'{"scripts": ["a", "list"], "dependencies": "text"}'),
    ("package.json", b'{ half written'),
    ("package.json", b"[" * 100_000),
    ("package.json", '{"name": "gebäude"}'.encode("latin-1")),
], ids=lambda value: value if isinstance(value, str) else "")
async def test_scan_gets_past_a_file_it_cannot_read(client, home, name, content):
    for folder in ("aaa", "bbb"):
        (home / "projects" / folder).mkdir()
    (home / "projects" / "aaa" / name).write_bytes(content)
    r = await client.post("/api/projects/scan")
    assert r.status_code == 200, r.text
    for folder in ("aaa", "bbb"):
        for made in ("CLAUDE.md", "PROGRESS.md", ".gitignore"):
            assert (home / "projects" / folder / made).exists()
    assert (home / "projects" / "aaa" / name).read_bytes().startswith(content)


@pytest.mark.anyio
async def test_scan_gets_past_a_folder_it_cannot_open(client, home):
    for folder in ("aaa", "bbb"):
        (home / "projects" / folder).mkdir()
    (home / "projects" / "aaa").chmod(0)
    r = await client.post("/api/projects/scan")
    (home / "projects" / "aaa").chmod(0o755)
    assert r.status_code == 200, r.text
    assert (home / "projects" / "bbb" / "CLAUDE.md").exists()


@pytest.mark.parametrize("name", ["CLAUDE.md", "PROGRESS.md"])
def test_generated_file_with_notes_above_its_header_is_left_alone(home, name):
    from project_scaffolder import scaffold_project
    folder = home / "projects"
    scaffold_project("app", str(folder))
    text = "Note of mine\n" * 6 + (folder / name).read_text() + "- A rule of mine\n"
    (folder / name).write_text(text)
    scaffold_project("app", str(folder))
    assert (folder / name).read_text() == text


def test_only_regular_files_are_read(tmp_path):
    from project_scaffolder import _detect_commands
    (tmp_path / "Makefile").symlink_to("/dev/null")  # /dev/zero would never end
    with mock.patch("builtins.open", side_effect=AssertionError("opened")):
        assert _detect_commands(str(tmp_path))["build"] == "N/A"


def test_tech_stack_and_commands(tmp_path):
    from project_scaffolder import _detect_commands, _detect_tech_stack
    (tmp_path / "package.json").write_text(
        '{"dependencies": {"react": "19"}, "devDependencies": {"vite": "7"}, "scripts": {"build": "vite build"}}')
    (tmp_path / "requirements.txt").write_text("FastAPI\ntorch\n")
    (tmp_path / "Makefile").write_text("test:\n\tpytest\n")
    (tmp_path / "pyproject.toml").write_text("[tool.ruff]\n")
    assert _detect_tech_stack(str(tmp_path)) == "React, Vite, Python, PyTorch, FastAPI"
    assert _detect_commands(str(tmp_path)) == {"build": "`npm run build`", "test": "`make test`", "lint": "`ruff check .`"}


def test_progress_notes_of_the_user_are_kept_whole(home):
    from project_scaffolder import scaffold_project
    progress = home / "projects" / "PROGRESS.md"
    progress.write_text("# Roadmap\n\nImportant plan: ship in May\n\n## 2026-01-02\nDid x\n")
    scaffold_project("app", str(home / "projects"))
    text = progress.read_text()
    assert text.index("Lessons Learned") < text.index("Important plan: ship in May") < text.index("Did x")


# ---- PROGRESS.md summary ----

@pytest.mark.anyio
async def test_progress_summary_ends(client, home, register, db_session, monkeypatch):
    import routers.projects as rp
    register("app", **{"PROGRESS.md": "# Notes\n\n## 2026-01-02\n1. The cache key is the file path (`cache.py`)\n"})
    db_session.add(Agent(id="a1", project="app", name="a", status=AgentStatus.STOPPED))
    db_session.flush()
    db_session.add(Message(agent_id="a1", role=MessageRole.USER, content="hi"))
    db_session.commit()
    entry = "1. The cache key also has the size (`cache.py`)"
    answers = [entry, "NONE"]  # the summary, then which of its items are duplicates
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: subprocess.CompletedProcess(args, 0, answers.pop(0), ""))
    try:
        r = await client.post("/api/projects/app/summarize-progress")
        assert r.json() == {"status": "started"}
        await until(lambda: rp._progress_job_get("app")["status"] != "running")
        r = await client.get("/api/projects/app/summarize-progress/status")
        section = f"## {datetime.now(timezone.utc).date()} — Daily Insights\n{entry}"
        assert r.json() == {"status": "complete", "data": {"proposed": section, "is_append": True}}
        assert answers == []
    finally:
        rp._progress_job_clear("app")
