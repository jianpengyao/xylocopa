"""./tidier move projects: ~/xylocopa-projects becomes ~/tidier-projects, and the old name a link
to it. In the invented world of test_move_steps, after its move."""

import json
import os
import shutil
import sqlite3
import subprocess
import sys

import pytest

from . import test_move_steps
from .test_move_steps import Crash, World, cut_off, move, text, world  # noqa: F401

import projects  # noqa: E402  (move/, test_move_steps put it on the path)
import steps  # noqa: E402

NOTES = {"projects": {"{home}/xylocopa-projects/paper": {"hasTrustDialogAccepted": True, "allowedTools": ["Bash(ls)"]},
                      "{home}/elsewhere": {"hasTrustDialogAccepted": True, "lastPrompt": "half an emoji \ud83d"}}, "userID": "x"}


@pytest.fixture(autouse=True)
def no_waiting_for_the_disk(monkeypatch):
    connect = sqlite3.connect

    def quick(*args, **kwargs):
        db = connect(*args, **kwargs)
        db.execute("PRAGMA synchronous=OFF")
        return db

    monkeypatch.setattr(sqlite3, "connect", quick)
    monkeypatch.setattr(os, "fsync", lambda fd: None)


def chat(world, root, path, line="{}"):
    """What Claude Code wrote for a session in this folder."""
    path = path.replace("~", world.home)
    name = projects.claude_name(path)
    world.write(f"{root}/{name}/s1.jsonl", f'{{"type":"mode"}}\n{{"cwd":{json.dumps(path)}}}\n{line}\n')
    return name


def fill(world):
    """Tidier as it is after `./tidier move run`, with projects, chats and notes in the old folder."""
    assert move(world, "run", "--yes") == 0
    db = sqlite3.connect(f"{world.new}/data/orchestrator.db")
    db.execute("CREATE TABLE cc_sessions (session_id TEXT, project_path TEXT)")
    home = world.home
    db.executemany("INSERT INTO cc_sessions VALUES (?, ?)", [
        ("a", f"{home}/xylocopa-projects/paper"), ("b", f"{home}/xylocopa-projects/paper/.claude/worktrees/x"), ("c", f"{home}/elsewhere"), ("d", None)])
    db.executemany("INSERT INTO projects (name, path) VALUES (?, ?)", [
        ("elsewhere", f"{home}/elsewhere"), ("second", f"{home}/xylocopa-projects-2/second"), ("linked", f"{home}/xylocopa-projects/linked")])
    db.commit()
    db.close()
    for path in ("~/xylocopa-projects/paper", "~/xylocopa-projects/paper/.claude/worktrees/x", "~/xylocopa-projects-2/second", "~/elsewhere"):
        chat(world, ".claude/projects", path)
        chat(world, "tidier/backups/session-cache", path)
    chat(world, ".claude/projects", "~/xylocopa/projects/b")  # the same name as one in ~/xylocopa-projects
    world.write("elsewhere/linked/a.txt", "a")
    os.symlink(f"{home}/elsewhere/linked", f"{home}/xylocopa-projects/linked")
    world.write("xylocopa-projects/paper/.git/worktrees/x/gitdir", f"{home}/xylocopa-projects/paper/.claude/worktrees/x/.git\n")
    world.write("xylocopa-projects/paper/.claude/worktrees/x/.git", f"gitdir: {home}/xylocopa-projects/paper/.git/worktrees/x\n")
    world.write("tidier/project-configs/registry.yaml", f"projects:\n- name: paper\n  path: {home}/xylocopa-projects/paper\n- name: second\n  path: {home}/xylocopa-projects-2/second\n")
    world.write(".claude.json", json.dumps(NOTES).replace("{home}", home))
    world.saved.clear()
    return world


@pytest.fixture
def moved(world):  # noqa: F811
    return fill(world)


def paths(world, table="projects", column="path"):
    return [path and path.replace(world.home, "~") for path, in
            steps.query(f"{world.new}/data/orchestrator.db", f"SELECT {column} FROM {table} ORDER BY rowid")]


def without_notes(world):
    """All files, links and processes. The notes for the new path do no harm if they stay."""
    files, *rest = world.state()
    files.pop(".claude.json")
    paths(world)
    return files, paths(world), paths(world, "cc_sessions", "project_path"), *rest


def differs(one, other):
    """What is not the same in two of these."""
    (files, *rest), (other_files, *other_rest) = one, other
    return ({path: (files.get(path), other_files.get(path)) for path in {*files, *other_files} if files.get(path) != other_files.get(path)},
            [pair for pair in zip(rest, other_rest) if pair[0] != pair[1]])


def test_the_folder_gets_its_new_name_and_everything_knows_it(moved):
    home = moved.home
    assert move(moved, "projects", "run", "--yes") == 0

    assert os.readlink(f"{home}/xylocopa-projects") == f"{home}/tidier-projects" and not os.path.islink(f"{home}/tidier-projects")
    assert os.path.isfile(f"{home}/xylocopa-projects/paper/.mcp.json") and text(moved, "tidier-projects/linked/a.txt") == "a"
    assert paths(moved) == ["~/tidier-projects/paper", "~/tidier-projects/gone", "~/elsewhere", "~/xylocopa-projects-2/second", "~/tidier-projects/linked"]
    assert paths(moved, "cc_sessions", "project_path") == ["~/tidier-projects/paper", "~/tidier-projects/paper/.claude/worktrees/x", "~/elsewhere", None]
    assert f"\nHOST_PROJECTS_DIR={home}/tidier-projects\n" in text(moved, "tidier/.env")
    assert os.stat(f"{moved.new}/.env").st_mode & 0o777 == 0o600
    assert text(moved, "tidier/project-configs/registry.yaml").replace(home, "~").split()[5::5] == ["~/tidier-projects/paper", "~/xylocopa-projects-2/second"]

    assert text(moved, "tidier-projects/paper/.git/worktrees/x/gitdir") == f"{home}/tidier-projects/paper/.claude/worktrees/x/.git\n"
    assert text(moved, "tidier-projects/paper/.claude/worktrees/x/.git") == f"gitdir: {home}/tidier-projects/paper/.git/worktrees/x\n"

    chats, start = f"{home}/.claude/projects", projects.claude_name(home)
    for end in ("paper", "paper--claude-worktrees-x"):
        assert os.path.isfile(f"{chats}/{start}-tidier-projects-{end}/s1.jsonl")
        assert os.readlink(f"{chats}/{start}-xylocopa-projects-{end}") == f"{chats}/{start}-tidier-projects-{end}"
    backups = os.listdir(f"{moved.new}/backups/session-cache")
    # Another folder with a name that only begins or looks the same keeps its own.
    for end in ("xylocopa-projects-2-second", "xylocopa-projects-b", "elsewhere"):
        assert os.path.isfile(f"{chats}/{start}-{end}/s1.jsonl") and not os.path.islink(f"{chats}/{start}-{end}")
    assert sorted(name.removeprefix(start) for name in backups if name.startswith(start)) == [
        "-elsewhere", "-tidier-projects-paper", "-tidier-projects-paper--claude-worktrees-x", "-xylocopa-projects-2-second"]

    notes = json.loads(text(moved, ".claude.json"))
    assert notes["projects"][f"{home}/tidier-projects/paper"] == notes["projects"][f"{home}/xylocopa-projects/paper"]
    assert len(notes["projects"]) == 3 and notes["projects"][f"{home}/elsewhere"]["lastPrompt"].endswith("\ud83d")
    assert sorted(moved.processes) == ["tidier-backend", "tidier-frontend"] == moved.saved[-1]


def test_back_also_brings_what_was_made_under_the_new_name(moved, capsys):
    before = without_notes(moved)
    assert move(moved, "projects", "run", "--yes") == 0
    assert move(moved, "back", "--yes") == 1  # to the old app: not as long as the folder has its new name
    assert "./tidier move projects back" in capsys.readouterr().err
    assert move(moved, "projects", "run", "--yes") == 1
    moved.write("tidier-projects/later/a.txt", "later")
    chat(moved, ".claude/projects", "~/tidier-projects/later")
    db = sqlite3.connect(f"{moved.new}/data/orchestrator.db")
    db.execute("INSERT INTO projects (name, path) VALUES ('later', ?)", (f"{moved.home}/tidier-projects/later",))
    db.commit()
    db.close()

    assert move(moved, "projects", "back", "--yes") == 0
    files, projects_, *rest = without_notes(moved)
    assert files.pop("xylocopa-projects/later/a.txt") and projects_.pop() == "~/xylocopa-projects/later"
    assert "later" in files.pop("tidier/data/orchestrator.db") and before[0].pop("tidier/data/orchestrator.db")
    # Agents that were started in between know the new name.
    start = projects.claude_name(moved.home)
    assert files.pop("tidier-projects") == "-> xylocopa-projects"
    assert files.pop(f".claude/projects/{start}-xylocopa-projects-later/s1.jsonl")
    for end in ("paper", "paper--claude-worktrees-x", "later"):
        assert files.pop(f".claude/projects/{start}-tidier-projects-{end}") == f"-> .claude/projects/{start}-xylocopa-projects-{end}"
    assert differs((files, projects_, *rest), before) == ({}, [])

    assert move(moved, "projects", "back", "--yes") == 1  # nothing to undo any more
    assert move(moved, "projects", "run", "--yes") == 0  # and once more
    assert paths(moved)[-1] == "~/tidier-projects/later" and os.path.isfile(f"{moved.home}/tidier-projects/later/a.txt")


@pytest.mark.parametrize("in_one_go", [True, False])
def test_all_goes_back_if_tidier_does_not_answer(moved, monkeypatch, capsys, in_one_go):
    if not in_one_go:  # macOS
        monkeypatch.setattr(projects, "exchange", lambda one, other: False)
    if in_one_go:  # left over from a trial, and not in the way
        moved.write("tidier-projects/.tidier-internal/a.txt", "a")
        os.mkdir(f"{moved.home}/tidier-projects/random-things")
        chat(moved, ".claude/projects", "~/tidier-projects/paper")
    else:
        os.mkdir(f"{moved.home}/tidier-projects")
    before = without_notes(moved)
    get = moved.get

    def get_unless_renamed(url):
        if f"{moved.home}/tidier-projects" in text(moved, "tidier/.env"):
            raise OSError("refused")
        return get(url)

    with monkeypatch.context() as patch:
        patch.setattr(moved, "get", get_unless_renamed)
        assert move(moved, "projects", "run", "--yes") == 1
    assert "Tidier doesn't answer" in capsys.readouterr().out
    if not in_one_go:
        assert not os.path.lexists(f"{moved.home}/tidier-projects")
    assert differs(without_notes(moved), before) == ({}, [])
    assert move(moved, "projects", "run", "--yes") == 0
    assert os.path.isfile(f"{moved.home}/tidier-projects/paper/.mcp.json")
    if in_one_go:
        aside, = (name for name in os.listdir(moved.home) if name.startswith("tidier-projects.trial-"))
        assert sorted(os.listdir(f"{moved.home}/{aside}")) == [".tidier-internal", "random-things"]


@pytest.mark.parametrize("in_one_go", [True, False])
@pytest.mark.parametrize("command", ["run", "back"])
def test_cut_off_anywhere(world, tmp_path, monkeypatch, command, in_one_go):  # noqa: F811
    """A power cut before each change. Then it goes on, or back."""
    if not in_one_go:
        monkeypatch.setattr(projects, "exchange", lambda one, other: False)
    monkeypatch.setattr(test_move_steps, "CHANGES", [*test_move_steps.CHANGES, (projects, "exchange")])
    number, done = 0, False
    while not done:
        for then in ("run", "back") if command == "run" else ("back",):
            where = f"{command}, before change {number}, then {then}"
            shutil.rmtree(tmp_path / "home")
            invented = World(tmp_path)
            with monkeypatch.context() as patch:
                patch.setattr(steps.Context, "run", lambda ctx, words: invented.run(words))
                patch.setattr(steps.Context, "get", lambda ctx, url: invented.get(url))
                fill(invented)
                before = without_notes(invented)
                if command == "back":
                    assert move(invented, "projects", "run", "--yes") == 0
                with patch.context() as cut:
                    cut_off(cut, invented, number)
                    try:
                        assert move(invented, "projects", command, "--yes") == 0
                        done = True
                    except Crash:
                        pass
                if in_one_go:  # agents, scripts and Tidier itself find the projects, whatever happened
                    assert os.path.isfile(f"{invented.home}/xylocopa-projects/paper/.mcp.json") or command == "back", where
                    assert os.path.isfile(f"{paths(invented)[0].replace('~', invented.home)}/.mcp.json") or command == "back", where
                invented.boot()
                if os.path.exists(f"{invented.new}/.move/projects.json") and not (done and then == "run"):
                    assert move(invented, "projects", then, "--yes") == 0, where
                if then == "run" and os.path.exists(f"{invented.new}/.move/projects.json"):
                    assert paths(invented)[0] == "~/tidier-projects/paper", where
                    assert os.path.isfile(f"{invented.home}/tidier-projects/paper/.mcp.json"), where
                    assert sorted(invented.processes) == ["tidier-backend", "tidier-frontend"], where
                    assert move(invented, "projects", "back", "--yes") == 0, where
                files, *rest = without_notes(invented)
                # Links that lead back do no harm, and neither does one that was just being made.
                files = {path: what for path, what in files.items() if not (what.startswith("-> ") and "tidier-projects" in path) and not path.endswith(".move-tmp")}
                assert differs((files, *rest), before) == ({}, []), where
        number += 1
    assert number > 15


def test_an_agent_that_writes_all_the_time_loses_nothing(moved, tmp_path):
    if not projects.exchange(tmp_path, tmp_path):
        pytest.skip("this system can't exchange two names in one go")
    name = projects.claude_name(f"{moved.home}/xylocopa-projects/paper")
    places = [f"{moved.home}/xylocopa-projects/paper/log.txt", f"{moved.home}/.claude/projects/{name}/s1.jsonl"]
    script = ("import os, sys\nn = 0\n"
              "while not os.path.exists(sys.argv[3]):\n    n += 1\n    for path in sys.argv[1:3]:\n        with open(path, 'a') as f: f.write(f'line {n}\\n')\n"
              "    if n == 1: print('begun', flush=True)\nprint(n)")
    agent = subprocess.Popen([sys.executable, "-c", script, *places, str(tmp_path / "enough")], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    assert agent.stdout.readline() == "begun\n"
    try:
        assert move(moved, "projects", "run", "--yes") == 0
    finally:
        (tmp_path / "enough").touch()
        out, trouble = agent.communicate(timeout=30)
    assert not trouble
    for path in places:
        assert open(path).read().count("line ") == int(out)
    assert open(f"{moved.home}/tidier-projects/paper/log.txt").read().count("line ") == int(out)


def test_check_only_reads_and_says_what_is_in_the_way(moved, monkeypatch, capsys):
    before = moved.state()
    monkeypatch.setattr(projects.look, "processes", lambda ctx: [
        {"pid": 1, "cwd": f"{moved.home}/xylocopa-projects/paper", "args": ["python", "train.py"]},
        {"pid": 2, "cwd": f"{moved.home}/xylocopa-projects/paper", "args": ["-bash"]},
        {"pid": 3, "cwd": f"{moved.home}/xylocopa-projects/paper", "args": ["claude", "--resume", "x"]},
        {"pid": 4, "cwd": f"{moved.home}/elsewhere", "args": ["python", "other.py"]}])
    assert move(moved, "projects", "check") == 0
    out = capsys.readouterr().out
    assert "Projects in it: 3." in out and "keeps their chats: 2." in out and "Nothing stands in the way" in out
    assert "Programs at work in it: 1." in out and "  python train.py\n" in out

    moved.write("tidier-projects/mine/a.txt", "a")
    assert move(moved, "projects", "check") == 1 == move(moved, "projects", "run", "--yes")
    assert "tidier-projects is there already, with mine. Move that to " in capsys.readouterr().err
    shutil.rmtree(f"{moved.home}/tidier-projects")
    assert moved.state() == before and moved.saved == []

    # Nothing happens without a yes, and nobody is there to say it.
    monkeypatch.setattr("builtins.input", lambda question: "")
    assert move(moved, "projects", "run") == 1
    assert moved.state() == before


def test_not_before_the_old_app_has_moved(world, capsys):  # noqa: F811
    env = text(world, "tidier/.env")
    world.write("tidier/.env", f"{env}HOST_PROJECTS_DIR={world.home}/xylocopa-projects\n")
    assert move(world, "projects", "run", "--yes") == 1
    assert "Xylocopa has not moved to Tidier yet" in capsys.readouterr().err

    for folder in ("tidier-projects", "Work"):  # nothing to do for the usual name, nor for one of the user's own
        world.write("tidier/.env", f"{env}HOST_PROJECTS_DIR={world.home}/{folder}\n")
        assert move(world, "projects", "run", "--yes") == 0 == move(world, "projects", "check")
        assert "nothing to do" in capsys.readouterr().out
    assert os.path.isdir(f"{world.home}/xylocopa-projects") and not os.path.islink(f"{world.home}/xylocopa-projects")


def test_an_agent_may_run_it_when_the_user_said_yes(moved, monkeypatch):
    """As ./tidier update. The big move is only for the user."""
    monkeypatch.setenv("CLAUDECODE", "1")
    assert move(moved, "projects", "run", "--yes") == 0 == move(moved, "projects", "back", "--yes")


@pytest.mark.parametrize("line, wanted", [
    ("HOST_PROJECTS_DIR=/home/me/xylocopa-projects", "HOST_PROJECTS_DIR=/home/me/tidier-projects"),
    ("HOST_PROJECTS_DIR='/home/me/xylocopa-projects/'  # mine", "HOST_PROJECTS_DIR='/home/me/tidier-projects/'  # mine"),
    ("A=~/xylocopa-projects:/home/me/xylocopa-projects/a b", "A=~/tidier-projects:/home/me/tidier-projects/a b"),
    ("path: /home/me/xylocopa-projects/\u00fc", "path: /home/me/tidier-projects/\u00fc"),
    ("A=/home/me/xylocopa-projects-2", None), ("A=/home/me/xylocopa-projects.old/x", None),
    ("A=/mnt/home/me/xylocopa-projects", None), ("A=/srv/~/xylocopa-projects", None), ("A=/home/me/my-xylocopa-projects", None),
])
def test_the_folder_in_a_text(line, wanted):
    old, new = "/home/me/xylocopa-projects", "/home/me/tidier-projects"
    assert projects.rewrite(line, old, new, "/home/me") == (wanted or line)
    if wanted:
        assert projects.rewrite(wanted, new, old, "/home/me") == line


def test_git_shows_the_worktrees_where_they_are(tmp_path, monkeypatch):
    home = str(tmp_path)
    paper = f"{home}/xylocopa-projects/paper"
    for name in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(name, "a@example.com")

    def git(*words):
        return subprocess.run(["git", *words], capture_output=True, text=True, check=True).stdout

    git("init", "-q", paper)
    git("-C", paper, "commit", "-q", "--allow-empty", "-m", "first")
    git("-C", paper, "worktree", "add", "-q", f"{paper}/.claude/worktrees/x")
    os.makedirs(f"{home}/tidier/data")
    db = sqlite3.connect(f"{home}/tidier/data/orchestrator.db")
    db.execute("CREATE TABLE projects (name TEXT, path TEXT)")
    db.execute("INSERT INTO projects VALUES ('paper', ?)", (f"{home}/tidier-projects/paper",))
    db.commit()
    db.close()
    ctx = projects.context(home, f"{home}/tidier", dry=False)
    ctx.source, ctx.target = f"{home}/xylocopa-projects", f"{home}/tidier-projects"
    ctx.journal.begin()
    projects.Folder().do(ctx)
    projects.Worktrees().do(ctx)
    shown = git("-C", f"{home}/tidier-projects/paper", "worktree", "list", "--porcelain")
    assert shown.count(f"worktree {home}/tidier-projects/paper") == 2 and "xylocopa" not in shown and "prunable" not in shown
    assert "xylocopa" not in open(f"{home}/tidier-projects/paper/.claude/worktrees/x/.git").read()
