"""move/look.py and move/remove_old.py in an invented home folder."""

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import brand
from models import Agent, AgentStatus, Message, MessageRole, Project, Task

sys.path.append(os.path.join(brand.ROOT, "move"))

import look  # noqa: E402
import remove_old  # noqa: E402

GIT = ["git", "-c", "user.name=a", "-c", "user.email=a@example.com", "-c", "init.defaultBranch=master"]


def put(path, text=""):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text if isinstance(text, str) else json.dumps(text, indent=2))
    return path


def git(folder, *words):
    subprocess.run([*GIT, "-C", str(folder), *words], check=True, capture_output=True)


def make_db(path, projects=(), agents=0):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(f"sqlite:///{path}")
    Agent.metadata.create_all(engine)
    with Session(engine) as db:
        for name, folder, archived in projects:
            db.add(Project(name=name, display_name=name, path=str(folder), archived=archived))
        db.flush()
        for i in range(agents):
            status = [AgentStatus.EXECUTING, AgentStatus.IDLE, AgentStatus.STOPPED][min(i, 2)]
            db.add(Agent(id=f"agent{i}", project=projects[0][0], name=f"Agent {i}", status=status))
        db.commit()
    engine.dispose()
    db = sqlite3.connect(path)
    db.execute("PRAGMA journal_mode=WAL")
    db.close()


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    home = tmp_path / "home"
    old, new, projects = home / "xylocopa", home / "tidier", home / "xylocopa-projects"
    put(old / "orchestrator" / "main.py")
    put(old / "package.json", {"version": "0.21.0"})
    put(old / "ecosystem.config.cjs")
    put(old / ".gitignore", "data/\nbackups/\ncerts/\nlogs/\n.env\nnotes/\n__pycache__/\nproject-configs/registry.yaml\n")
    git(home, "init", "-q", str(old))
    git(old, "add", "-A")
    git(old, "commit", "-qm", "one")
    git(home, "clone", "-q", "--bare", str(old), str(tmp_path / "github.git"))
    git(old, "remote", "add", "origin", str(tmp_path / "github.git"))
    git(old, "fetch", "-q", "origin")
    put(old / ".env", "OPENAI_API_KEY=very-secret\nXY_SAFETY_ASK_DIRS=/secret-place\n")
    for name in ("backups", "certs", "logs"):
        put(old / name / "file", "x" * 1000)
    put(old / "data" / "dropbox" / "token.json", "very-secret")
    put(home / ".xylocopa" / "uploads" / "a.png", "x")
    new.mkdir()
    put(new / "orchestrator" / "main.py")
    put(new / "brand.json", {"slug": "tidier"})
    server = {"command": "python3", "args": [f"{old}/orchestrator/mcp_server.py"]}
    for name in ("one", "two"):
        put(projects / name / ".mcp.json", {"mcpServers": {"xylocopa": server}})
        put(projects / name / ".claude" / "settings.local.json", {"hooks": {}})
    git(home, "init", "-q", str(projects / "one"))
    git(projects / "one", "add", ".mcp.json")
    hook = {"type": "command", "command": f"{old}/orchestrator/routers/../hooks/session-start.sh"}
    put(home / ".claude" / "settings.json", {"hooks": {"SessionStart": [{"hooks": [hook]}]}})
    make_db(old / "data" / "orchestrator.db",
            [("one", projects / "one", False), ("two", projects / "two", True), ("gone", projects / "gone", True)], agents=4)
    (tmp_path / "proc").mkdir()
    return SimpleNamespace(home=str(home), old=str(old), new=str(new), env={}, proc=str(tmp_path / "proc"),
                           crontab="no-such-command", projects=str(projects))


def state(folder) -> dict:
    """Everything about every file and folder in it."""
    found = {}
    for place, folders, files in os.walk(folder):
        for name in [".", *folders, *files]:
            path = os.path.join(place, name)
            s = os.lstat(path)
            content = hashlib.sha256(Path(path).read_bytes()).hexdigest() if os.path.isfile(path) else None
            found[path] = (s.st_mode, s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_ino, content)
    return found


# --- Finding it ---

def test_finds_the_old_installation_and_its_places(ctx):
    found = look.find_old(ctx.home)
    assert found["root"] == ctx.old and found["version"] == "0.21.0"
    assert found["ports"] == {"page": 3000, "backend": 8080, "remote": 8092}
    assert found["projects"] == ctx.projects and found["user"] == f"{ctx.home}/.xylocopa"

    put(f"{ctx.old}/.env", "PORT = '9000'  \nFRONTEND_PORT=9001 # page\nXY_REMOTE_MCP_PORT=\nHOST_PROJECTS_DIR=~/work\n")
    found = look.find_old(ctx.home)
    assert found["ports"] == {"page": 9001, "backend": 9000, "remote": 8092}
    assert found["projects"] == f"{ctx.home}/work"


def test_finds_it_in_another_folder(ctx, tmp_path):
    other = tmp_path / "home" / "apps" / "xy"
    shutil.move(ctx.old, other)
    assert look.find_old(ctx.home) is None
    settings = Path(ctx.home, ".claude", "settings.json")
    settings.write_text(settings.read_text().replace(ctx.old, str(other)))
    assert look.find_old(ctx.home)["root"] == str(other)
    settings.unlink()
    put(f"{ctx.home}/.pm2/dump.pm2", [{"name": "xylocopa-backend", "pm_cwd": f"{other}/orchestrator"}])
    assert look.find_old(ctx.home)["root"] == str(other)


def test_the_new_app_is_not_the_old_one(ctx):
    put(f"{ctx.old}/brand.json", {"slug": "tidier"})
    assert look.find_old(ctx.home) is None


# --- Only reading ---

@pytest.mark.parametrize("kind", ["closed", "in use", "in use, nothing new"])
def test_the_report_leaves_no_trace(ctx, tmp_path, kind):
    path = f"{ctx.old}/data/orchestrator.db"
    writer = None
    if kind != "closed":
        # Another process, as in real life: it has the database open and wrote to it.
        work = "db.execute('PRAGMA wal_checkpoint(TRUNCATE)')" if kind.endswith("new") else "0"
        writer = subprocess.Popen(
            [sys.executable, "-c", "import sqlite3, sys\ndb = sqlite3.connect(sys.argv[1])\n"
             "db.execute(\"UPDATE projects SET archived = 0 WHERE name = 'two'\")\ndb.commit()\n"
             f"{work}\nprint('ready', flush=True)\nsys.stdin.read()", path],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        assert writer.stdout.readline() == "ready\n"
    try:
        assert os.path.exists(path + "-wal") == (writer is not None)
        before = state(tmp_path)
        result = look.report(ctx)
        assert look.find_old(ctx.home)
        assert state(tmp_path) == before
        assert result["blockers"] == []
        archived = 2 if kind == "closed" else 1  # it sees what is still in the -wal file
        assert f"3 projects ({archived} archived), 4 chats with 0 messages, and 0 tasks come along." in result["facts"]
    finally:
        if writer:
            writer.communicate()


# --- What it says ---

def test_the_facts(ctx):
    make_db(f"{ctx.new}/data/orchestrator.db", [("trial", ctx.projects, False)], agents=1)
    text = "\n".join(look.report(ctx)["facts"])
    for part in (f"Xylocopa 0.21.0 is in {ctx.old}", "Running agents: 2, of them at work: 1.", "No card is waiting",
                 f"{ctx.old}/data moves", f"{ctx.home}/.xylocopa moves", "are free",
                 "Files that change because they name hooks or tools of Xylocopa: 3.",
                 f"  {ctx.projects}/one/.mcp.json (in git, so git will show a change)", f"  {ctx.projects}/two/.mcp.json",
                 f"  {ctx.home}/.claude/settings.json", "Settings that get a new name and keep their value: XY_SAFETY_ASK_DIRS.",
                 "3000 for the page, 8080 for the backend", "Dropbox is linked", "the trial is set aside, not deleted: 1 project, 1 chat"):
        assert part in text
    assert "secret" not in text


def _card(ctx, hours=0, **card):
    engine = create_engine(f"sqlite:///{ctx.old}/data/orchestrator.db")
    with Session(engine) as db:
        meta = {"interactive": [{"type": "ask_user_question", "questions": [{"question": "a?"}, {"question": "b?"}], **card}]}
        db.add(Message(agent_id="agent1", role=MessageRole.AGENT, content="", tool_use_id="t1", meta_json=json.dumps(meta),
                       created_at=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=hours)))
        db.commit()
    engine.dispose()


@pytest.mark.parametrize("card, waits", [
    ({}, True),
    ({"answer": '"a?"="x"', "selected_indices": {"0": 1}}, True),
    ({"answer": '"a?"="x", "b?"="y"', "selected_indices": {"0": 1, "1": 0}}, False),
    ({"answer": "dismissed"}, False),
    ({"hours": 100}, False),
])
def test_open_cards(ctx, card, waits):
    _card(ctx, **card)
    expected = ["Cards that wait for your answer: 1 (Agent 1). Answer them first."] if waits else []
    assert look.report(ctx)["blockers"] == expected


def test_an_agent_at_work_whose_steps_the_user_approves(ctx):
    db = sqlite3.connect(f"{ctx.old}/data/orchestrator.db")
    db.execute("UPDATE agents SET skip_permissions = 0")  # of these, only Agent 0 is at work
    db.commit()
    db.close()
    assert look.report(ctx)["blockers"] == [look.NOBODY_ASKS.format("Agent 0")]


def _process(ctx, pid, cwd, *args):
    folder = Path(ctx.proc, str(pid))
    put(folder / "cmdline", "".join(f"{arg}\0" for arg in args))
    (folder / "cwd").symlink_to(cwd)


def _too_little_space(ctx, monkeypatch):
    monkeypatch.setattr(look.shutil, "disk_usage", lambda path: SimpleNamespace(free=1000))


def _another_disk(ctx, monkeypatch):
    real = os.stat
    other = lambda path, *a, **k: SimpleNamespace(st_dev=-1, st_uid=os.getuid())  # noqa: E731
    monkeypatch.setattr(look.os, "stat", lambda path, *a, **k: (other if path == f"{ctx.old}/backups" else real)(path, *a, **k))
    monkeypatch.setattr(look.os.path, "isdir", lambda path, real=os.path.isdir: path == f"{ctx.old}/backups" or real(path))


@pytest.mark.parametrize("change, sentence", [
    (lambda ctx, m: ctx.env.update(XY_AGENT_ID="1"), "started inside an agent"),
    (lambda ctx, m: ctx.env.update(CLAUDECODE="1"), "started inside an agent"),
    (lambda ctx, m: put(f"{ctx.old}/package.json", {"version": "0.20.2"}), "is older than 0.21.0"),
    (lambda ctx, m: m.setattr(look.os, "getuid", lambda: 12345), "belongs to another user"),
    (lambda ctx, m: _process(ctx, 7, ctx.old, "bash", "./upgrade.sh"), "xylocopa/upgrade.sh is at work"),
    (lambda ctx, m: put(f"{ctx.old}/.git/index.lock"), "index.lock is at work"),
    (_too_little_space, "too little space"),
    (_another_disk, "backups is on another disk"),
    (lambda ctx, m: put(f"{ctx.old}/.env", "XY_FOO=very-secret\n"), "doesn't know: XY_FOO."),
    (lambda ctx, m: os.unlink(f"{ctx.old}/.env"), ".env can't be read"),
    (lambda ctx, m: put(f"{ctx.old}/data/orchestrator.db", "no database" * 100), "can't be read"),
    (lambda ctx, m: os.unlink(f"{ctx.old}/orchestrator/main.py"), "no Xylocopa here"),
    (lambda ctx, m: put(f"{ctx.new}/data/moved-from.json", {"root": ctx.old}), "has already moved"),
])
def test_what_stands_in_the_way(ctx, monkeypatch, change, sentence):
    assert look.report(ctx)["blockers"] == []
    change(ctx, monkeypatch)
    blockers = look.report(ctx)["blockers"]
    assert len(blockers) == 1 and sentence in blockers[0] and "very-secret" not in blockers[0]


def test_commands_of_others_are_not_in_the_way(ctx):
    _process(ctx, 7, "/", "bash", "/srv/upgrade.sh")
    _process(ctx, 8, ctx.old, "vim", "upgrade.sh")
    assert look.report(ctx)["blockers"] == []


# --- remove-old ---

@pytest.fixture
def moved(ctx):
    """As a move leaves it."""
    old, new = Path(ctx.old), Path(ctx.new)
    for name in look.FOLDERS:
        os.rename(old / name, new / name)
        (old / name).symlink_to(new / name)
    os.rename(f"{ctx.home}/.xylocopa", f"{ctx.home}/.tidier")
    os.symlink(f"{ctx.home}/.tidier", f"{ctx.home}/.xylocopa")
    os.rename(old / "ecosystem.config.cjs", old / "ecosystem.config.cjs.moved")
    exclude = old / ".git" / "info" / "exclude"
    exclude.write_text(look.convert.exclude(exclude.read_text()))
    put(new / "data" / "moved-from.json", {"root": ctx.old})
    put(new / ".env", f"HOST_PROJECTS_DIR={ctx.projects}\n")
    for file in look.changed_files(ctx, [f"{ctx.projects}/one", f"{ctx.projects}/two"]):
        put(file["path"], look.convert.mcp(look.read(file["path"]), ctx))
    settings = f"{ctx.home}/.claude/settings.json"
    put(settings, look.convert.settings(look.read(settings), ctx))
    return ctx


def test_remove_old_puts_the_folder_into_the_trash(moved, tmp_path):
    put(f"{moved.old}/notes/mine.txt")
    said = []
    assert remove_old.check(moved)["blockers"] == []
    before = state(tmp_path)
    assert remove_old.main(moved, ["--yes"], ask=lambda question: "yes", say=said.append) == 1
    assert state(tmp_path) == before and said[-1] == "Nothing was changed."
    assert any("notes/" in line for line in said)

    assert remove_old.main(moved, ask=lambda question: "xylocopa", say=said.append) == 0
    trash = Path(moved.home, ".local", "share", "Trash")
    assert not os.path.lexists(moved.old)
    assert (trash / "files" / "xylocopa" / "notes" / "mine.txt").exists()
    assert f"Path={moved.old}\n" in (trash / "info" / "xylocopa.trashinfo").read_text()
    assert Path(moved.new, "backups", "file").exists() and Path(moved.home, ".xylocopa", "uploads", "a.png").exists()
    assert Path(moved.projects, "one", ".mcp.json").exists()


def test_remove_old_changes_nothing_when_nobody_types(moved, tmp_path):
    def nobody(question):
        raise EOFError

    before, said = state(tmp_path), []
    assert remove_old.main(moved, ask=nobody, say=said.append) == 1
    assert state(tmp_path) == before and said[-1] == "Nothing was changed."


def test_remove_old_says_how_tmux_and_pm2_let_go(moved):
    """Nobody should end tmux for it: all agents live there."""
    _process(moved, 7, f"{moved.old}/orchestrator", "tmux", "new-session")
    _process(moved, 8, moved.old, f"PM2 v6.0.14: God Daemon ({moved.home}/.pm2)")
    [blocker] = remove_old.check(moved)["blockers"]
    assert ": 2 (pm2, tmux)." in blocker and "when the computer starts again" in blocker


def test_remove_old_names_commits_with_the_old_folder(moved):
    one = f"{moved.projects}/one"
    git(one, "commit", "-qm", "still the old entry")
    result = remove_old.check(moved)
    assert result["blockers"] == [] and any(".mcp.json" in fact and fact.endswith(f"there: {one}.") for fact in result["facts"])
    git(one, "commit", "-qam", "the new one")
    assert not any(".mcp.json" in fact for fact in remove_old.check(moved)["facts"])


def test_the_trash_keeps_what_has_the_same_name(moved):
    put(f"{moved.home}/.local/share/Trash/files/xylocopa/old.txt")
    assert remove_old.main(moved, ask=lambda question: "xylocopa", say=lambda text: None) == 0
    assert sorted(os.listdir(f"{moved.home}/.local/share/Trash/files")) == ["xylocopa", "xylocopa.2"]


def _real_backups(ctx):
    os.unlink(f"{ctx.old}/backups")
    put(f"{ctx.old}/backups/file")


def _data_leads_back(ctx):
    os.rename(f"{ctx.new}/certs", f"{ctx.old}/real-certs")
    os.symlink(f"{ctx.old}/real-certs", f"{ctx.new}/certs")
    put(f"{ctx.old}/.git/info/exclude", "/real-certs\n/data\n/logs\n/backups\n/certs\n")


def _commit(ctx):
    git(ctx.old, "commit", "-q", "--allow-empty", "-m", "two")


def _stash(ctx):
    put(f"{ctx.old}/package.json", "{}")
    git(ctx.old, "stash")
    os.path.exists(f"{ctx.old}/ecosystem.config.cjs") and os.unlink(f"{ctx.old}/ecosystem.config.cjs")


def _link_to_project(ctx, inside=""):
    os.symlink(ctx.old + inside, f"{ctx.projects}/gone")


def _worktree_entry(ctx):
    git(f"{ctx.projects}/one", "commit", "-qm", "one")
    git(f"{ctx.projects}/one", "worktree", "add", "-q", f"{ctx.projects}/one/.claude/worktrees/w")
    put(f"{ctx.projects}/one/.claude/worktrees/w/.mcp.json", f'{{"x": "{ctx.old}/orchestrator/mcp_server.py"}}')


@pytest.mark.parametrize("change, sentence", [
    (lambda ctx: os.unlink(f"{ctx.new}/data/moved-from.json"), "has not moved"),
    (lambda ctx: put(f"{ctx.new}/data/moved-from.json", {"root": "/srv/xylocopa"}), "has not moved"),
    (_real_backups, "backups is still a real folder"),
    (_data_leads_back, "certs leads into"),
    (lambda ctx: _process(ctx, 7, "/", "python3", f"{ctx.old}/orchestrator/mcp_server.py"), "Processes that use"),
    (lambda ctx: _process(ctx, 7, f"{ctx.old}/orchestrator", "sleep"), "Processes that use"),
    (_commit, "nowhere else: 1."),
    (_stash, "Stashed changes"),
    (lambda ctx: put(f"{ctx.old}/new.py"), "in no commit: new.py."),
    (lambda ctx: git(ctx.old, "worktree", "add", "-q", "--detach", f"{ctx.home}/w"), "Worktrees that belong to"),
    (_link_to_project, "also your project gone, "),
    (lambda ctx: _link_to_project(ctx, "/orchestrator"), "gone lies in"),
    (_worktree_entry, "worktrees/w/.mcp.json"),
    (lambda ctx: put(f"{ctx.projects}/two/.claude/settings.json", '{"a": "~/xylocopa/x.py"}'), "two/.claude/settings.json"),
    (lambda ctx: put(f"{ctx.home}/.config/systemd/user/a.service", f"ExecStart={ctx.old}/run.sh"), "a.service"),
    (lambda ctx: put(f"{ctx.home}/.claude.json", {"mcpServers": {"a": {"args": [f"{ctx.old}/a"]}}}), ".claude.json"),
    (lambda ctx: put(f"{ctx.new}/.env", f"DB_PATH={ctx.old}/data/x.db"), "still name"),
    (lambda ctx: put(f"{ctx.home}/.pm2/dump.pm2", [{"name": "xylocopa-backend", "pm_cwd": f"{ctx.old}/orchestrator"}]), "pm2 would"),
])
def test_remove_old_refuses(moved, change, sentence):
    assert remove_old.check(moved)["blockers"] == []
    change(moved)
    blockers = remove_old.check(moved)["blockers"]
    assert len(blockers) == 1 and sentence in blockers[0]
    assert remove_old.main(moved, ask=None, say=lambda text: None) == 1
    assert os.path.isdir(moved.old)


def test_names_that_only_look_like_the_old_folder(moved):
    for text in (f"{moved.old}-projects/one", f"{moved.old}2", f"/mnt{moved.old}", "~/xylocopa-main", f"{moved.old}.bak"):
        assert not remove_old.mentions(text, moved), text
    for text in (moved.old, f"'{moved.old}'", f"cd {moved.old}.", f"PATH=/bin:{moved.old}/bin", "$HOME/xylocopa/run.sh"):
        assert remove_old.mentions(text, moved), text
    put(f"{moved.home}/.claude.json", {"projects": {moved.old: {"hasTrustDialogAccepted": True}}})
    assert remove_old.check(moved)["blockers"] == []
