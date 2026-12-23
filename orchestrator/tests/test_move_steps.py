"""./tidier move run and back in an invented world: a home folder in tmp_path, and
stand-ins for pm2, tmux, systemctl and the web servers. The old names stand here as they are."""

import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
from subprocess import CompletedProcess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.append(os.path.join(ROOT, "move"))

import cli  # noqa: E402
import journal  # noqa: E402
import look  # noqa: E402
import steps  # noqa: E402

AGENT = "xy-0a1b2c3d"
UNIT = "[Unit]\nDescription=Xylocopa tmux server\n"


class Crash(BaseException):
    """A power cut: no handler runs."""


class World:
    """Everything that is not a file: it goes on while the command is cut off."""

    def __init__(self, tmp_path):
        self.home = str(tmp_path / "home")
        self.old, self.new = f"{self.home}/xylocopa", f"{self.home}/tidier"
        self.processes = {}
        self.sessions = [AGENT, "xylocopa-shell"]
        self.enabled = {"xylocopa-tmux.service"}
        self.commands = []
        self.broken = False  # Tidier starts, but does not answer
        self.build()
        self.start(self.old)
        self.start(self.new)
        self.save()

    def write(self, path, text):
        path = os.path.join(self.home, path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def build(self):
        for slug, version, prefix in (("xylocopa", "0.21.0", "XY"), ("tidier", "1.0.0", "TIDIER")):
            self.write(f"{slug}/orchestrator/main.py", "")
            self.write(f"{slug}/package.json", json.dumps({"version": version}))
            self.write(f"{slug}/ecosystem.config.cjs", slug)
            self.write(f"{slug}/.venv/bin/python", "")
            self.write(f"{slug}/frontend/dist/index.html", "")
            self.write(f"{slug}/certs/selfsigned.crt", f"certificate of {slug}")
            self.write(f"{slug}/logs/server.log", slug)
            self.write(f"{slug}/project-configs/registry.yaml", slug)
            self.write(f"{slug}/project-configs/registry.example.yaml", "example")
            self.write(f".{slug}/uploads/a.png", slug)
            self.write(f"{slug}/data/display/a.jsonl", slug)
            self.write(f"{slug}/.env", f"# {slug}\n{prefix}_ALLOWED_HOSTS=phone\nOPENAI_API_KEY=\n")
        self.write("xylocopa/backups/session-cache/a.jsonl", "only here")
        self.write("xylocopa/.git/info/exclude", "# git\n")
        self.write(".config/systemd/user/xylocopa-tmux.service", UNIT)
        projects = [("paper", f"{self.home}/xylocopa-projects/paper"), ("gone", f"{self.home}/xylocopa-projects/gone")]
        self.database(self.old, projects, 3)
        self.database(self.new, [("trial", f"{self.home}/tidier-projects/trial")], 1)

        def hooks(root, script, header):
            return {"SessionStart": [{"hooks": [{"type": "command", "command": "mine.sh"}]},
                                     {"hooks": [{"type": "command", "command": f"{root}/orchestrator/hooks/{script}"}]}],
                    "Stop": [{"hooks": [{"type": "http", "url": "http://localhost:8080/api/hooks/stop",
                                         "headers": {header: "$XY_HOOK_NONCE"}, "allowedEnvVars": ["XY_HOOK_NONCE"]}]}]}

        self.write(".claude/settings.json",
                   json.dumps({"hooks": hooks(self.old, "session-start.sh", "X-Xy-Hook-Nonce"), "theme": "dark"}, indent=4))
        self.write("xylocopa-projects/paper/.mcp.json", json.dumps({"mcpServers": {
            "own": {"command": "own"},
            "xylocopa": {"command": "python", "args": [f"{self.old}/orchestrator/mcp_server.py"]}}}, indent=2))
        self.write("xylocopa-projects/paper/.claude/settings.local.json", json.dumps(
            {"hooks": hooks(self.old, "session-start.sh", "X-Xy-Hook-Nonce"), "permissions": {"allow": ["mcp__xylocopa__task_list"]}}))

    def database(self, root, projects, agents):
        db = sqlite3.connect(f"{root}/data/orchestrator.db")
        db.executescript("PRAGMA journal_mode=WAL;"
                         "CREATE TABLE projects (name TEXT, path TEXT, archived INT DEFAULT 0);"
                         "CREATE TABLE agents (id TEXT, name TEXT, project TEXT, status TEXT, is_subagent INT DEFAULT 0);"
                         "CREATE TABLE tasks (id TEXT);"
                         "CREATE TABLE messages (id TEXT, agent_id TEXT, metadata TEXT, tool_use_id TEXT, created_at TEXT);"
                         "CREATE TABLE agent_hook_nonces (agent_id TEXT);")
        db.executemany("INSERT INTO projects (name, path) VALUES (?, ?)", projects)
        db.executemany("INSERT INTO agents (id, name, project, status) VALUES (?, 'a', 'paper', 'STOPPED')", [(str(i),) for i in range(agents)])
        db.execute("INSERT INTO agent_hook_nonces VALUES ('0')")
        db.commit()
        db.close()

    # --- stand-ins ---

    def start(self, root):
        slug = open(f"{root}/ecosystem.config.cjs").read()
        for part in ("backend", "frontend"):
            self.processes[f"{slug}-{part}"] = ("online", f"{root}/{'orchestrator' if part == 'backend' else part}")
        # The app makes its folders when it starts, and Tidier writes its own hooks.
        assert os.path.exists(f"{root}/data/orchestrator.db")

    def save(self):
        self.write(".pm2/dump.pm2", json.dumps([{"name": n, "pm_cwd": p[1]} for n, p in self.processes.items()]))

    def run(self, command):
        self.commands.append(" ".join(command).replace(self.home, "~"))
        out, (program, *words) = "", command
        if program == "pm2" and words[0] == "jlist":
            out = "a notice of pm2\n" + json.dumps(
                [{"name": n, "pm2_env": {"status": s, "pm_cwd": c}} for n, (s, c) in self.processes.items()])
        elif program == "pm2" and words[0] == "delete":
            del self.processes[words[1]]
        elif program == "pm2" and words[0] == "start":
            self.start(os.path.dirname(words[1]))
        elif program == "pm2":
            assert words[0] == "save"
            self.save()
        elif program == "tmux":
            assert words[0] == "list-sessions"  # nothing else touches tmux
            out = "\n".join(self.sessions)
        elif words[1] == "is-enabled":
            out = "enabled\n" if words[2] in self.enabled else "disabled\n"
        elif words[1] in ("enable", "disable"):
            assert os.path.exists(f"{self.home}/.config/systemd/user/{words[2]}")
            (self.enabled.add if words[1] == "enable" else self.enabled.discard)(words[2])
        else:
            assert words[1] == "daemon-reload"
        return CompletedProcess(command, 0, out, "")

    def get(self, url):
        slug = "tidier" if "tidier-backend" in self.processes else "xylocopa"
        if self.broken and slug == "tidier" or f"{slug}-backend" not in self.processes:
            raise OSError("no answer")
        env = open(f"{self.home}/{slug}/.env").read()
        assert "PORT=8080\n" in env and "FRONTEND_PORT=3000\n" in env
        return '{"status": "ok", "db": "ok"}'

    # --- what the tests compare ---

    def state(self):
        """All files and links of the home folder, without what the move keeps for itself."""
        found = {}
        for folder, folders, files in os.walk(self.home):
            folders[:] = [name for name in folders if name != ".move"]
            for name in [*folders, *files]:
                path = os.path.join(folder, name)
                short = os.path.relpath(path, self.home)
                if os.path.islink(path):
                    found[short] = f"-> {os.path.relpath(os.readlink(path), self.home)}"
                elif os.path.isfile(path) and not name.endswith(("-shm", "-wal")):
                    if name == "orchestrator.db":
                        db = sqlite3.connect(path)
                        found[short] = str(list(db.execute("SELECT name FROM projects")))
                        db.close()
                    else:
                        found[short] = hashlib.sha256(open(path, "rb").read()).hexdigest()
        return found, sorted(self.processes), sorted(self.enabled)


@pytest.fixture
def world(tmp_path, monkeypatch):
    world = World(tmp_path)
    monkeypatch.setattr(steps.Context, "run", lambda ctx, command: world.run(command))
    monkeypatch.setattr(steps.Context, "get", lambda ctx, url: world.get(url))
    monkeypatch.setattr(steps.Context, "port_in_use", lambda ctx, port: False)
    monkeypatch.setattr(steps, "wait_until", lambda condition, seconds: condition())
    monkeypatch.setattr(look, "processes", lambda ctx: [])
    monkeypatch.setattr(cli.signal, "signal", lambda *args: None)
    monkeypatch.setattr(journal.os, "fsync", lambda fd: None)  # slow, and hundreds of moves here
    for name in ("CLAUDECODE", "XY_AGENT_ID", "TIDIER_AGENT_ID", "AHIVE_AGENT_ID", "PM2_HOME"):
        monkeypatch.delenv(name, raising=False)
    return world


def move(world, *words):
    return cli.main([*words], home=world.home, root=world.new)


def text(world, path):
    with open(os.path.join(world.home, path)) as f:
        return f.read()


def without_exclude(state):
    """The lines for git stay after the way back."""
    files, *rest = state
    return {path: value for path, value in files.items() if path != "xylocopa/.git/info/exclude"}, *rest


def test_run_moves_everything_and_leaves_links(world):
    assert move(world, "run", "--yes") == 0

    for name in ("data", "backups", "certs", "logs", "project-configs/registry.yaml"):
        assert os.path.islink(f"{world.old}/{name}") and not os.path.islink(f"{world.new}/{name}")
        assert os.path.realpath(f"{world.old}/{name}") == os.path.realpath(f"{world.new}/{name}")
    assert os.readlink(f"{world.home}/.xylocopa") == f"{world.home}/.tidier"
    assert text(world, "tidier/certs/selfsigned.crt") == "certificate of xylocopa"
    assert text(world, "tidier/project-configs/registry.example.yaml") == "example"
    assert json.loads(text(world, "tidier/data/moved-from.json"))["root"] == world.old
    assert len(steps.query(f"{world.new}/data/orchestrator.db", "SELECT * FROM agents")) == 3
    assert not steps.query(f"{world.new}/data/orchestrator.db", "SELECT * FROM agent_hook_nonces")

    env = text(world, "tidier/.env")
    assert "TIDIER_ALLOWED_HOSTS=phone\n" in env and f"HOST_PROJECTS_DIR={world.home}/xylocopa-projects\n" in env
    assert "\nPORT=8080\n" in env and "\nFRONTEND_PORT=3000\n" in env
    assert os.stat(f"{world.new}/.env").st_mode & 0o777 == 0o600
    assert "XY_ALLOWED_HOSTS=phone" in text(world, "xylocopa/.env")

    assert list(json.loads(text(world, "xylocopa-projects/paper/.mcp.json"))["mcpServers"]) == ["own", "tidier"]
    assert "xylocopa/orchestrator" not in text(world, ".claude/settings.json")
    assert "/data" in text(world, "xylocopa/.git/info/exclude").splitlines()

    assert sorted(world.processes) == ["tidier-backend", "tidier-frontend"]
    assert "xylocopa" not in re.sub("-projects", "", text(world, ".pm2/dump.pm2"))
    assert world.enabled == {"tidier-tmux.service"}
    assert AGENT in world.sessions
    assert not os.path.exists(f"{world.old}/ecosystem.config.cjs")


def test_the_data_of_the_trial_is_set_aside(world):
    assert move(world, "run", "--yes") == 0
    stamp = json.loads(text(world, "tidier/.move/journal.json"))["stamp"]
    assert text(world, f"tidier/certs.trial-{stamp}/selfsigned.crt") == "certificate of tidier"
    assert text(world, f".tidier.trial-{stamp}/uploads/a.png") == "tidier"
    assert "TIDIER_ALLOWED_HOSTS" in text(world, f"tidier/.env.trial-{stamp}")
    assert steps.query(f"{world.new}/data.trial-{stamp}/orchestrator.db", "SELECT name FROM projects") == [("trial",)]


def test_back_brings_the_old_state_and_what_was_done_meanwhile(world):
    before = world.state()
    assert move(world, "run", "--yes") == 0
    db = sqlite3.connect(f"{world.new}/data/orchestrator.db")
    db.execute("INSERT INTO tasks VALUES ('made in Tidier')")
    db.commit()
    db.close()
    world.write("tidier/data/display/new.jsonl", "a new chat")
    # Tidier writes its entry into a new project, and the user adds a server of his own.
    path = "xylocopa-projects/paper/.mcp.json"
    config = json.loads(text(world, path))
    config["mcpServers"]["later"] = {"command": "later"}
    world.write(path, json.dumps(config))

    assert move(world, "back", "--yes") == 0
    files, *rest = without_exclude(world.state())
    expected, *expected_rest = without_exclude(before)
    assert files.pop("xylocopa/data/display/new.jsonl")
    assert list(json.loads(text(world, path))["mcpServers"]) == ["own", "xylocopa", "later"]
    del files[path], expected[path]
    assert files.pop(".config/systemd/user/tidier-tmux.service")
    assert (files, rest) == (expected, expected_rest)
    assert steps.query(f"{world.old}/data/orchestrator.db", "SELECT * FROM tasks") == [("made in Tidier",)]

    assert move(world, "back", "--yes") == 1  # nothing to undo any more
    assert move(world, "run", "--yes") == 0  # and once more


def test_goes_back_by_itself_when_tidier_does_not_answer(world, capsys):
    before = world.state()
    world.broken = True
    assert move(world, "run", "--yes") == 1
    assert without_exclude(world.state()) == without_exclude(before)
    assert "Tidier doesn't answer" in capsys.readouterr().out
    # Until Tidier answers, the list for the next boot still has the old app.
    assert world.commands.index("pm2 save --force") > world.commands.index("pm2 start ~/xylocopa/ecosystem.config.cjs")


CHANGES = [(os, name) for name in ("rename", "replace", "symlink", "remove")]


def cut_off(monkeypatch, world, number):
    """A power cut right before the change with this number."""
    left = [number]

    def wrap(change):
        def wrapped(*args, **kwargs):
            left[0] -= 1
            if left[0] < 0:
                raise Crash
            return change(*args, **kwargs)
        return wrapped

    for module, name in CHANGES:
        monkeypatch.setattr(module, name, wrap(getattr(module, name)))
    run = world.run

    def run_or_crash(command):
        return (wrap(run) if "jlist" not in command and command[0] == "pm2" else run)(command)

    monkeypatch.setattr(world, "run", run_or_crash)


def crash_points(monkeypatch, tmp_path, command, check):
    number = 0
    while True:
        shutil.rmtree(tmp_path / "home")
        world = World(tmp_path)
        with monkeypatch.context() as patch:
            patch.setattr(steps.Context, "run", lambda ctx, words: world.run(words))
            patch.setattr(steps.Context, "get", lambda ctx, url: world.get(url))
            before = world.state()
            if command == "back":
                assert move(world, "run", "--yes") == 0
            with patch.context() as cut:
                cut_off(cut, world, number)
                try:
                    assert move(world, command, "--yes") == 0
                    return number
                except Crash:
                    pass
            check(world, before, f"before change {number}")
        number += 1


@pytest.mark.parametrize("then", ["run", "back"])
def test_a_run_that_is_cut_off_anywhere(world, tmp_path, monkeypatch, then):
    def check(world, before, where):
        if not os.path.exists(f"{world.new}/.move/journal.json"):
            assert world.state() == before, where
            return
        assert move(world, then, "--yes") == 0, where
        if then == "run":
            assert text(world, "tidier/data/display/a.jsonl") == "xylocopa", where
            assert os.path.islink(f"{world.old}/data"), where
            assert sorted(world.processes) == ["tidier-backend", "tidier-frontend"], where
            assert move(world, "back", "--yes") == 0, where
        files, *rest = without_exclude(world.state())
        files.pop(".config/systemd/user/tidier-tmux.service", None)
        expected, *expected_rest = without_exclude(before)
        files = {path: value for path, value in files.items() if not path.endswith(".move-tmp")}
        assert (files, rest) == (expected, expected_rest), where

    assert crash_points(monkeypatch, tmp_path, "run", check) > 40


def test_a_way_back_that_is_cut_off_anywhere(world, tmp_path, monkeypatch):
    def check(world, before, where):
        if os.path.exists(f"{world.new}/.move/journal.json"):
            assert move(world, "back", "--yes") == 0, where
        files, *rest = without_exclude(world.state())
        files.pop(".config/systemd/user/tidier-tmux.service", None)
        expected, *expected_rest = without_exclude(before)
        files = {path: value for path, value in files.items() if not path.endswith(".move-tmp")}
        assert (files, rest) == (expected, expected_rest), where

    assert crash_points(monkeypatch, tmp_path, "back", check) > 40


def test_check_changes_nothing(world, capsys):
    before = world.state()
    assert move(world, "check") == 0, capsys.readouterr()
    assert world.state() == before
    assert not os.path.exists(f"{world.new}/.move")
    assert set(world.commands) <= {"tmux list-sessions -F #{session_name}"}


def test_refusals_come_before_the_first_change(world, capsys, monkeypatch):
    def refused(sentence, *words):
        before = world.state()
        assert move(world, *(words or ("run", "--yes"))) == 1
        assert sentence in capsys.readouterr().err
        assert world.state() == before and not os.path.exists(f"{world.new}/.move/journal.json")

    world.sessions.append("td-0a1b2c3d")
    refused("Agents that you started in Tidier are still running: td-0a1b2c3d")
    world.sessions.pop()
    monkeypatch.setenv("XY_AGENT_ID", "0a1b2c3d")
    refused("inside an agent")
    monkeypatch.delenv("XY_AGENT_ID")
    monkeypatch.setattr("builtins.input", lambda question: "")
    refused("Nothing was changed", "run")
    refused("Nothing has moved", "back")
    refused("First comes ./tidier move run", "remove-old")
    world.write("xylocopa/.env", "XY_OF_MY_OWN=1\n")
    refused("XY_OF_MY_OWN")


def test_a_damaged_database_stops_the_move(world):
    before = world.processes.copy()
    with open(f"{world.old}/data/orchestrator.db", "r+b") as f:
        f.seek(4096)
        f.write(b"\xff" * 4096)
    assert move(world, "run", "--yes") == 1
    assert world.processes == before and not os.path.islink(f"{world.old}/data")


def test_two_moves_at_the_same_time(world, capsys):
    first = journal.Journal(world.new)
    first.lock()
    assert move(world, "run", "--yes") == 1
    assert "still at work" in capsys.readouterr().err


def test_back_refuses_what_the_old_app_cannot_read(world, capsys):
    assert move(world, "run", "--yes") == 0
    world.sessions.append("td-0a1b2c3d")
    assert move(world, "back", "--yes") == 1
    assert "td-0a1b2c3d" in capsys.readouterr().err
    world.sessions.pop()
    db = sqlite3.connect(f"{world.new}/data/orchestrator.db")
    db.execute("ALTER TABLE tasks ADD COLUMN later TEXT")
    db.close()
    assert move(world, "back", "--yes") == 1
    assert "in another form" in capsys.readouterr().err
    assert os.path.islink(f"{world.old}/data")
