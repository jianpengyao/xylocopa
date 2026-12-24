"""./tidier update, with real git, on a small app that stands in for Tidier: it has a
server, a page and a database, and new versions of it can be good or broken."""

import contextlib
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

import brand
from tests.test_installer import free_ports

ROOT = Path(brand.ROOT)
LOCK = "frontend/package-lock.json"

RUN_SH = r"""#!/bin/bash
cd "$(dirname "$0")"
echo "run.sh $1" >> "$HOME/calls"
stop() { [ ! -e "$HOME/pid" ] || kill -9 "$(cat "$HOME/pid")" 2>/dev/null; rm -f "$HOME/pid"; }
case "$1" in
    kill) stop ;;
    restart)
        [ ! -e "$HOME/cut-the-power" ] || { rm "$HOME/cut-the-power"; kill -9 $PPID; exit 1; }
        stop
        env > "$HOME/run-env"
        DB_PATH="$PWD/data/orchestrator.db" "$PYTHON" orchestrator/server.py > "$HOME/server.log" 2>&1 &
        echo $! > "$HOME/pid"; sleep 0.4
        [ ! -e "$HOME/kill-the-update" ] || { rm "$HOME/kill-the-update"; kill -9 $PPID; } ;;
    build-frontend-if-stale)
        [ ! -e frontend/broken ] || { echo "The build failed."; exit 1; }
        mkdir -p frontend/dist && cp frontend/src/page.html frontend/dist/index.html ;;
esac
"""
SERVER = """
import updater
updater.mend()
import http.server, json, os, sqlite3, threading
import database, main

if os.path.exists(os.path.expanduser("~/broken")):
    raise SystemExit("something is wrong with this computer")
database.init_db()
if main.WRITES:
    db = sqlite3.connect(os.environ["DB_PATH"])
    db.execute("INSERT INTO messages (text) VALUES (?)", (main.WRITES,))
    db.commit()
looks = 0

class Answer(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        global looks
        page = self.path == "/"
        looks += not page
        if not page and os.path.exists(os.path.expanduser("~/slow")):
            os.remove(os.path.expanduser("~/slow"))
            return self.send_error(503)
        if not page and main.ANSWERS is not None and looks > main.ANSWERS:
            return self.send_error(500)
        said = open("frontend/dist/index.html").read() if page else json.dumps(
            {"service": "tidier", "db": "ok", "claude_cli": "ok", "dispatcher": main.DISPATCHER})
        self.send_response(200); self.end_headers(); self.wfile.write(said.encode())
    def log_message(self, *_): pass

ports = [int(line.split("=")[1]) for line in open(".env") if "PORT=" in line]
page = http.server.ThreadingHTTPServer(("127.0.0.1", ports[1]), Answer)
threading.Thread(target=page.serve_forever, daemon=True).start()
threading.Timer(0.2, updater.arrived).start()
http.server.ThreadingHTTPServer(("127.0.0.1", ports[0]), Answer).serve_forever()
"""
MAIN = 'ANSWERS, WRITES, DISPATCHER = None, "", "ok"\n'
DATABASE = 'import os, sqlite3\ndef init_db():\n    db = sqlite3.connect(os.environ["DB_PATH"])\n'
MIGRATES = DATABASE + """    if not any(c[1] == "seen" for c in db.execute("PRAGMA table_info(messages)")):
        db.execute("ALTER TABLE messages ADD COLUMN seen")
        db.commit()
"""


class World:
    def __init__(self, base: Path):
        self.home, self.origin, self.here = base / "home", base / "origin", base / "home" / "tidier"
        bin_dir = base / "bin"
        for folder in (self.home, self.origin, bin_dir):
            folder.mkdir()
        self.env = {"HOME": str(self.home), "PATH": f"{bin_dir}:{os.environ['PATH']}", "PYTHON": sys.executable, "LANG": "C.UTF-8",
                    "GIT_CONFIG_GLOBAL": str(self.home / ".gitconfig"), "PYTHONDONTWRITEBYTECODE": "1"}
        (self.home / ".gitconfig").write_text(f'[url "file://{self.origin}"]\n\tinsteadOf = https://github.com/{brand.NOW.repo}.git\n')
        for name, script in {"curl": 'cat "$HOME/releases.json"', "pm2": 'cat "$HOME/pm2.json"',
                             "npm": 'echo "npm $*" >> "$HOME/calls"; mkdir -p node_modules && cp package-lock.json node_modules/made-from'}.items():
            (bin_dir / name).write_text(f"#!/bin/bash\n{script}\n")
            (bin_dir / name).chmod(0o755)
        (self.home / "pm2.json").write_text("[]")

        for name in ("upgrade.sh", "heal-venv.sh", "brand.json", ".gitignore", "tools/check.py", "tools/ports.sh",
                     *(f"orchestrator/{name}.py" for name in ("brand", "releases", "updater", "own_env", "env_file"))):
            (self.origin / name).parent.mkdir(exist_ok=True)
            shutil.copy(ROOT / name, self.origin / name)
        update = (ROOT / "tools" / "update.py").read_text()
        quick = update.replace("STEADY, PAUSE, PATIENCE = 10, 2, 60", "STEADY, PAUSE, PATIENCE = 3, 0.05, 2")
        assert quick != update
        self.origin_files({"tools/update.py": quick,
                           "run.sh": RUN_SH, "orchestrator/server.py": SERVER, "orchestrator/main.py": MAIN, "orchestrator/database.py": DATABASE,
                           "orchestrator/requirements.txt": "", "frontend/src/notes.txt": "notes"})
        (self.origin / "run.sh").chmod(0o755)
        self.git("init", "-q", "-b", "main", ".")
        self.releases = []
        self.release("1.0.0")

        self.git("clone", "-q", f"https://github.com/{brand.NOW.repo}.git", str(self.here), cwd=base)
        self.ports = free_ports(2)
        (self.here / ".env").write_text(f"PORT={self.ports[0]}\nFRONTEND_PORT={self.ports[1]}\nMY_KEY=secret\n")
        python = self.here / ".venv" / "bin" / "python"
        python.parent.mkdir(parents=True)
        python.write_text(f'#!/bin/sh\n[ "$1" != -m ] || {{ echo "$*" >> "$HOME/calls"; exit 0; }}\nexec {sys.executable} "$@"\n')
        python.chmod(0o755)
        (python.parent / "python3").symlink_to("python")
        (self.here / "frontend" / "node_modules").mkdir()
        for folder in ("data", "logs"):
            (self.here / folder).mkdir()
        with sqlite3.connect(self.here / "data" / "orchestrator.db") as db:
            db.execute("CREATE TABLE messages (text)")
            db.execute("INSERT INTO messages VALUES ('hello')")
        self.run_sh("build-frontend-if-stale")
        self.run_sh("restart")
        (self.home / "calls").unlink()

    def git(self, *command, cwd=None):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *command], cwd=cwd or self.origin, env=self.env,
                              check=True, capture_output=True, text=True).stdout.strip()

    def origin_files(self, files: dict):
        for name, text in files.items():
            (self.origin / name).parent.mkdir(parents=True, exist_ok=True)
            (self.origin / name).write_text(text)

    def release(self, version: str, files: dict | None = None, number: str | None = None):
        self.origin_files({"frontend/package.json": json.dumps({"version": number or version}),
                           LOCK: json.dumps({"version": version, "packages": {"": {"version": version}, "react": {}}}),
                           "frontend/src/page.html": f"<html>{version}", **(files or {})})
        self.git("add", "-A")
        self.git("commit", "-qm", version)
        self.git("tag", f"v{version}")
        self.releases.append({"tag_name": f"v{version}", "draft": False, "prerelease": False, "published_at": "2026-12-24T00:00:00Z",
                              "html_url": f"https://example.com/v{version}", "body": f"What is new in {version}"})
        (self.home / "releases.json").write_text(json.dumps(self.releases))

    def run_sh(self, command):
        subprocess.run([str(self.here / "run.sh"), command], env=self.env, check=True, stdout=subprocess.DEVNULL)

    def update(self, *arguments) -> str:
        """What it says. `code` has how it ended."""
        done = subprocess.run([str(self.here / "upgrade.sh"), *arguments], env=self.env, capture_output=True, text=True, timeout=60)
        self.code = done.returncode
        return done.stdout + done.stderr

    def version(self) -> str:
        """The one that runs, and it has to be the one of the files, too."""
        import urllib.request
        with urllib.request.urlopen(f"http://127.0.0.1:{self.ports[1]}/", timeout=5) as page:
            shown = page.read().decode().removeprefix("<html>")
        files = json.loads((self.here / "frontend" / "package.json").read_text())["version"]
        assert files == shown and (self.here / LOCK).read_text().count(shown) == 2
        return shown

    def messages(self) -> list:
        with sqlite3.connect(self.here / "data" / "orchestrator.db") as db:
            return [tuple(row) for row in db.execute("SELECT * FROM messages")]

    def report(self) -> dict:
        return json.loads((self.here / "data" / "update.json").read_text())

    def calls(self) -> list:
        path = self.home / "calls"
        return path.read_text().splitlines() if path.exists() else []

    def left_over(self) -> list:
        """What an update leaves behind."""
        return sorted(p.name for p in (self.here / ".update").iterdir()) + self.git("worktree", "list", cwd=self.here).splitlines()[1:]

    def pid(self) -> str:
        return (self.home / "pid").read_text()


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path)
    yield w
    if (w.home / "pid").exists():
        with contextlib.suppress(ProcessLookupError):  # a broken one ends by itself
            os.kill(int(w.pid()), signal.SIGKILL)


def test_the_newest_release_takes_over(world):
    world.release("1.1.0", {"orchestrator/database.py": MIGRATES})
    world.release("1.2.0")
    world.release("1.3.0", {"orchestrator/main.py": "not even released"})
    world.releases.pop()
    world.releases[0:0] = [{**world.releases[0], "tag_name": "v9.0.0", "draft": True}, {**world.releases[0], "tag_name": "v9.0.0-beta"},
                           {**world.releases[0], "tag_name": "v8.0.0", "prerelease": True}]
    (world.home / "releases.json").write_text(json.dumps(world.releases))

    said = world.update()
    assert world.code == 0 and "Tidier 1.2.0 is here" in said and "https://example.com/v1.2.0" in said, said
    assert world.version() == "1.2.0" and world.messages() == [("hello", None)]
    report = world.report()
    assert (report["state"], report["version"], report["before"], report["by"], report["bad"]) == ("done", "1.2.0", "1.0.0", "you", [])
    # It stops only once all is ready, and what hasn't changed isn't fetched again.
    assert world.calls() == ["run.sh build-frontend-if-stale", "run.sh kill", "run.sh restart"]
    assert world.left_over() == ["lock"]
    assert world.git("rev-parse", "origin/main", "HEAD", cwd=world.here).split() == [world.git("rev-parse", v) for v in ("main", "v1.2.0")]

    assert "Tidier 1.2.0 is the newest version" in world.update() and world.code == 0
    assert len(world.calls()) == 3


def test_new_packages(world):
    """They are fetched beside those in use, and change places with them."""
    lock = json.dumps({"version": "1.1.0", "packages": {"": {"version": "1.1.0"}, "react": {}, "vue": {}}})
    world.release("1.1.0", {"orchestrator/requirements.txt": "fastapi", LOCK: lock})
    (world.here / ".venv" / "mine").touch()
    said = world.update()
    assert world.code == 0 and world.version() == "1.1.0", said
    pip, npm = [call for call in world.calls() if "run.sh" not in call]
    assert pip.startswith("-m pip install") and pip.endswith("-r orchestrator/requirements.txt")
    assert npm.startswith("npm install") and "--no-save" in npm.split()  # else npm rewrites the lock file
    assert (world.here / "frontend" / "node_modules" / "made-from").read_text() == lock
    assert (world.here / ".venv" / "mine").exists() and world.left_over() == ["lock"]


def test_an_update_after_npm_changed_the_lock_file(world):
    """A newer npm rewrites frontend/package-lock.json. git would not get a next version over that."""
    lock = json.dumps({"version": "1.0.1", "packages": {"": {"version": "1.0.1"}, "vue": {}}})
    world.release("1.0.1", {LOCK: lock})
    (world.here / LOCK).write_text("1.0.0, as npm likes it\n")
    said = world.update()
    assert world.code == 0, said
    assert (world.here / LOCK).read_text() == lock and world.calls()[-1] == "run.sh restart"
    assert "--no-save" in next(call for call in world.calls() if call.startswith("npm")).split()


def test_changes_of_the_user(world):
    """They stay, and the page is built with them. npm changes the lock file, that one is no change."""
    page = "<html>1.1.0"
    world.release("1.1.0")
    (world.here / LOCK).write_text("as npm likes it")
    (world.here / "frontend" / "src" / "notes.txt").write_text("my notes")
    (world.here / "frontend" / "src" / "new.txt").write_text("mine")
    (world.here / "holiday.mp4").write_text("a film")
    said = world.update("prepare")
    ready = world.here / ".update" / "next"
    assert world.code == 0 and (ready / "frontend" / "src" / "notes.txt").read_text() == "my notes", said
    assert (ready / "frontend" / "src" / "new.txt").exists() and not (ready / "holiday.mp4").exists()
    assert (ready / "frontend" / "dist" / "index.html").read_text() == page
    world.update()
    assert world.code == 0 and world.version() == "1.1.0"
    assert (world.here / "frontend" / "src" / "notes.txt").read_text() == "my notes" and (world.here / "holiday.mp4").exists()


def test_prepared_before(world):
    """The app only prepares it as long as somebody uses it. Later the switch takes seconds."""
    world.release("1.1.0")
    pid = world.pid()
    world.update("prepare", "--by", "itself")
    assert world.code == 0 and world.pid() == pid and world.version() == "1.0.0"
    assert (world.report()["state"], world.report()["by"]) == ("ready", "itself")
    world.update()
    assert world.version() == "1.1.0" and world.calls().count("run.sh build-frontend-if-stale") == 1


def test_the_one_that_was_tapped(world):
    """The page names a version, and by now there may be a newer one, or it was taken back."""
    world.release("1.1.0")
    world.release("1.2.0")
    world.update("--by", "you", "--to", "1.1.0")
    assert world.code == 0 and world.version() == "1.1.0" and world.report()["state"] == "done"
    assert "There is no 1.1.5 any more" in world.update("--to", "1.1.5") and world.code == 1
    report = world.report()
    assert (report["state"], report["version"], report["why"]) == ("failed", "1.1.5", "There is no 1.1.5 any more.")
    assert world.version() == "1.1.0"


def test_after_a_git_pull_by_hand(world):
    """The code is here already, but the app still runs as 1.0.0, with the packages of 1.0.0."""
    world.release("1.1.0", {"orchestrator/requirements.txt": "fastapi", "orchestrator/database.py": MIGRATES})
    world.git("pull", "-q", cwd=world.here)
    said = world.update("--to", "1.1.0")
    assert world.code == 0 and world.version() == "1.1.0", said
    assert [call.split()[0] for call in world.calls()] == ["-m", "npm", "run.sh", "run.sh", "run.sh"]
    assert world.report()["state"] == "done" and world.left_over() == ["lock"]


def test_after_a_git_pull_by_hand_of_a_broken_one(world):
    """The server says which commit it runs, because the folder doesn't know it any more."""
    runs = world.git("rev-parse", "HEAD", cwd=world.here)
    world.release("1.1.0", {"orchestrator/server.py": "raise SystemExit('broken')", "orchestrator/database.py": MIGRATES, "frontend/src/new.txt": "new"})
    world.git("pull", "-q", cwd=world.here)
    (world.here / "frontend" / "src" / "notes.txt").write_text("my notes")
    said = world.update("--to", "1.1.0", "--from", runs)
    assert world.code == 1 and "All is as it was before, and 1.0.0 runs" in said, said
    assert world.version() == "1.0.0" and world.messages() == [("hello",)] and world.git("rev-parse", "HEAD", cwd=world.here) == runs
    assert world.git("status", "--porcelain", cwd=world.here) == "M frontend/src/notes.txt" and world.report()["before"] == "1.0.0"


def test_a_change_of_the_user_since_a_git_pull_by_hand(world):
    """Going back to the commit that ran would undo it. So there is no way back, but nothing of theirs is lost."""
    runs = world.git("rev-parse", "HEAD", cwd=world.here)
    world.release("1.1.0", {"orchestrator/server.py": "raise SystemExit('broken')"})
    world.git("pull", "-q", cwd=world.here)
    page = world.here / "frontend" / "src" / "page.html"
    page.write_text("<html>1.1.0, and mine")
    said = world.update("--to", "1.1.0", "--from", runs)
    assert world.code == 1 and "1.1.0 doesn't answer yet" in said and page.read_text() == "<html>1.1.0, and mine", said


def test_prepared_again_by_itself(world):
    """That takes a while, and by then somebody may use the app. The server asks again when it's quiet."""
    world.release("1.1.0")
    world.update("prepare", "--by", "itself")
    (world.here / "frontend" / "src" / "notes.txt").write_text("changed since then")
    world.update("run", "--by", "itself", "--to", "1.1.0")
    assert world.code == 0 and world.version() == "1.0.0" and world.report()["state"] == "ready"
    world.update("run", "--by", "itself", "--to", "1.1.0")
    assert world.version() == "1.1.0" and world.report()["state"] == "done"


def test_prepared_from_another_state(world):
    world.release("1.1.0")
    world.update("prepare")
    (world.here / "frontend" / "src" / "notes.txt").write_text("changed since then")
    world.update()
    assert world.version() == "1.1.0" and world.calls().count("run.sh build-frontend-if-stale") == 2


@pytest.mark.parametrize("broken", [
    {"orchestrator/server.py": "raise SystemExit('broken')"},
    {"orchestrator/main.py": MAIN.replace('"ok"', '"error"')},
], ids=["the server doesn't start", "it starts no agents"])
def test_a_broken_version_goes_away_again(world, broken):
    world.release("1.1.0", {**broken, "orchestrator/requirements.txt": "fastapi", "orchestrator/database.py": MIGRATES,
                            LOCK: json.dumps({"version": "1.1.0", "packages": {"": {"version": "1.1.0"}, "vue": {}}})})
    (world.here / "frontend" / "node_modules" / "old").touch()
    (world.here / ".venv" / "old").touch()
    (world.here / "frontend" / "src" / "notes.txt").write_text("my notes")
    before = world.git("rev-parse", "HEAD", cwd=world.here)
    said = world.update()
    assert world.code == 1 and "All is as it was before, and 1.0.0 runs" in said, said
    assert world.version() == "1.0.0" and world.git("rev-parse", "HEAD", cwd=world.here) == before
    assert os.listdir(world.here / "frontend" / "node_modules") == ["old"] and (world.here / ".venv" / "old").exists()
    assert (world.here / "frontend" / "src" / "notes.txt").read_text() == "my notes"
    report = world.report()
    assert (report["state"], report["bad"]) == ("back", ["1.1.0"]) and report["why"].endswith("didn't answer.")
    assert world.left_over() == ["lock"]

    world.release("1.1.1", {"orchestrator/server.py": SERVER, "orchestrator/main.py": MAIN})
    world.update()
    assert world.code == 0 and world.version() == "1.1.1" and world.report()["bad"] == ["1.1.0"]


def test_the_database_goes_back_too(world):
    """The new version changed it and never answered: nobody has written anything into it since."""
    world.release("1.1.0", {"orchestrator/database.py": MIGRATES, "orchestrator/server.py": "import database; database.init_db()"})
    world.update()
    assert world.version() == "1.0.0" and world.messages() == [("hello",)]


def test_what_was_written_meanwhile_stays(world):
    """The new version answered for a while, so there may be messages that the copy doesn't have."""
    world.release("1.1.0", {"orchestrator/database.py": MIGRATES, "orchestrator/main.py": 'ANSWERS, WRITES, DISPATCHER = 2, "from an agent", "ok"\n'})
    world.update()
    assert world.version() == "1.0.0" and world.messages() == [("hello", None), ("from an agent", None)]


@pytest.mark.parametrize("files, why", [
    ({"orchestrator/main.py": "import a_library_that_is_missing"}, "No module named 'a_library_that_is_missing'"),
    ({"orchestrator/database.py": DATABASE + '    db.execute("ALTER TABLE other ADD COLUMN x")\n'}, "no such table: other"),
    ({"frontend/broken": ""}, "Building the page didn't work: The build failed."),
])
def test_what_shows_before_the_switch(world, files, why):
    """The app never stops for it, and the version may be tried again: the cause can be on this computer."""
    world.release("1.1.0", files)
    pid = world.pid()
    said = world.update()
    assert world.code == 1 and why in said and "Nothing was changed, and 1.0.0 goes on" in said, said
    assert world.pid() == pid and world.version() == "1.0.0" and world.messages() == [("hello",)]
    assert world.report()["state"] == "failed" and why in world.report()["why"] and not world.report().get("bad")
    assert world.left_over() == ["lock"]


def test_only_the_update_ends(world):
    """Somebody kills it while the new version starts. That one runs on for days, and then comes a restart."""
    world.release("1.1.0", {"orchestrator/database.py": MIGRATES})
    (world.home / "kill-the-update").touch()
    world.update()
    assert world.code == -signal.SIGKILL and world.version() == "1.1.0" and "switch.json" in world.left_over()
    with sqlite3.connect(world.here / "data" / "orchestrator.db") as db:
        db.execute("INSERT INTO messages (text) VALUES ('three days of work')")
    world.update("mend")
    assert world.code == 0 and world.version() == "1.0.0" and world.left_over() == ["lock"]
    assert world.messages() == [("hello", None), ("three days of work", None)]


def test_nothing_can_be_written_down(world):
    """The app comes back all the same. A disk can be full."""
    for name in ("data/update.json.tmp", "logs/update.log"):
        (world.here / name).mkdir()
    world.release("1.1.0", {"orchestrator/server.py": "raise SystemExit('broken')"})
    said = world.update()
    assert world.code == 1 and "All is as it was before, and 1.0.0 runs" in said and world.version() == "1.0.0", said


def test_the_disk_got_full_since_it_was_prepared(world, monkeypatch):
    world.release("1.1.0")
    world.update("prepare")
    update = world.here / "tools" / "update.py"
    update.write_text(update.read_text().replace("shutil.disk_usage(ROOT).free", "1e6"))
    monkeypatch.setattr(world, "calls", lambda: (world.home / "calls").read_text().splitlines()[1:])  # after the preparation
    ready = json.loads((world.here / ".update" / "ready.json").read_text())
    state = subprocess.run([sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(world.here / 'tools')!r}); import update; print(update.fingerprint())"],
                           env=world.env, capture_output=True, text=True, check=True).stdout.strip()
    (world.here / ".update" / "ready.json").write_text(json.dumps({**ready, "state": state}))
    pid = world.pid()
    said = world.update()
    assert world.code == 1 and "The disk is too full" in said and "Nothing was changed" in said, said
    assert world.calls() == [] and world.pid() == pid and world.version() == "1.0.0"


def test_the_power_goes_off_in_the_middle(world):
    """The next start goes back: run.sh asks for it before all else, and so does the server."""
    world.release("1.1.0", {"orchestrator/database.py": MIGRATES})
    (world.home / "cut-the-power").touch()
    world.update()
    assert world.code == -signal.SIGKILL and "switch.json" in world.left_over()
    assert (world.here / "frontend" / "package.json").read_text() == '{"version": "1.1.0"}'
    world.update("mend")
    assert world.code == 0 and world.version() == "1.0.0" and world.messages() == [("hello",)]
    assert (world.report()["state"], world.report()["bad"]) == ("failed", []) and world.left_over() == ["lock"]  # not the fault of 1.1.0
    world.update("mend")  # nothing to do any more
    assert world.code == 0 and world.version() == "1.0.0"


def test_the_power_goes_off_and_the_new_version_is_broken(world):
    """pm2 starts what is there, without run.sh, and that can't even be imported."""
    world.release("1.1.0", {"orchestrator/server.py": "import updater\nupdater.mend()\nimport a_missing_library"})
    (world.home / "cut-the-power").touch()
    world.update()
    assert world.code == -signal.SIGKILL and world.report()["state"] == "working"
    world.run_sh("restart")
    end = time.monotonic() + 20
    while world.report()["state"] == "working" and time.monotonic() < end:
        time.sleep(0.1)
    assert world.version() == "1.0.0" and world.report()["state"] == "failed" and world.left_over() == ["lock"]


def test_the_power_goes_off_while_git_works(world):
    """Some files are the new ones already, some are empty because the disk had no time for them, and git's
    own lists are still the old ones."""
    world.release("1.1.0", {"orchestrator/server.py": SERVER + "# new", "frontend/src/more/new.txt": "new"})
    (world.here / "frontend" / "src" / "notes.txt").write_text("my notes")
    (world.home / "cut-the-power").touch()
    world.update()
    assert world.code == -signal.SIGKILL
    begin = json.loads((world.here / ".update" / "switch.json").read_text())
    world.git("update-ref", "HEAD", begin["from"], cwd=world.here)
    world.git("read-tree", begin["from"], cwd=world.here)
    (world.here / "orchestrator" / "server.py").write_text("")
    for name in ("index.lock", "HEAD.lock", "refs/heads/main.lock"):
        (world.here / ".git" / name).touch()
    world.update("mend")
    assert world.code == 0 and world.version() == "1.0.0" and world.left_over() == ["lock"]
    assert world.git("status", "--porcelain", cwd=world.here) == "M frontend/src/notes.txt"  # as before


def test_the_power_goes_off_while_the_database_is_copied(world):
    """Half a copy must not take the place of the database."""
    world.release("1.1.0")
    world.update("prepare")
    before = world.here / ".update" / "before"
    before.mkdir()
    (before / "orchestrator.db.part").write_text("half of")
    head = world.git("rev-parse", "HEAD", cwd=world.here)
    (world.here / ".update" / "switch.json").write_text(json.dumps(
        {"version": "1.1.0", "before": "1.0.0", "from": head, "to": head, "swaps": ["frontend/dist"], "took": 1}))
    world.update("mend")
    assert world.code == 0 and world.version() == "1.0.0" and world.messages() == [("hello",)]


def test_the_computer_shuts_down_meanwhile(world):
    """The new version doesn't answer then, but it may be a good one."""
    world.release("1.1.0", {"orchestrator/server.py": "import os, signal\n" + "os.kill(int(open(os.path.expanduser('~/update')).read()), signal.SIGTERM)"})
    upgrade = world.here / "upgrade.sh"
    upgrade.write_text(upgrade.read_text().replace("exec ", 'echo $$ > "$HOME/update"; exec '))
    world.update()
    assert world.code == 1 and world.version() == "1.0.0"
    assert (world.report()["state"], world.report()["bad"]) == ("failed", [])


def test_trouble_before_the_new_version_starts(world):
    """That can't be its fault, so it is tried again another day."""
    world.release("1.1.0")
    run = world.here / "run.sh"
    run.write_text(run.read_text().replace("    kill) ", '    kill) [ ! -e "$HOME/full" ] || { rm "$HOME/full"; echo "The disk is full"; exit 1; }; '))
    (world.home / "full").touch()
    said = world.update()
    assert world.code == 1 and "The disk is full" in said and world.version() == "1.0.0", said
    assert (world.report()["state"], world.report()["bad"]) == ("failed", [])


def test_a_linked_worktree(world):
    """There .git is a file, and git's own files are elsewhere."""
    world.git("checkout", "-q", "--detach", cwd=world.here)
    other = world.home / "other place"
    world.git("worktree", "add", "-q", str(other), "main", cwd=world.here)
    for name in (".env", ".venv", "data", "logs", "frontend/node_modules", "frontend/dist"):
        shutil.move(world.here / name, other / name)
    world.run_sh("kill")
    world.here = other
    world.run_sh("restart")
    world.release("1.1.0", {"orchestrator/server.py": "raise SystemExit('broken')"})
    world.update()
    assert world.code == 1 and world.version() == "1.0.0"
    world.release("1.1.1", {"orchestrator/server.py": SERVER})
    said = world.update()
    assert world.code == 0 and world.version() == "1.1.1", said


def test_nothing_big_stays_after_a_crash(world):
    """The try has a copy of all the data."""
    world.release("1.1.0", {"orchestrator/main.py": "import os, signal; os.kill(os.getppid(), signal.SIGKILL)"})
    world.update("prepare")
    assert world.code == -signal.SIGKILL and list((world.here / ".update").rglob("db_path"))
    shutil.rmtree(world.here / ".update" / "next")  # as if git itself had been stopped while it made this folder
    (world.here / ".git" / "worktrees" / "next" / "locked").write_text("initializing")
    world.release("1.2.0", {"orchestrator/main.py": MAIN})
    world.update()
    assert world.version() == "1.2.0" and world.left_over() == ["lock"]


@pytest.mark.parametrize("before", ["stopped", "slow"])
def test_what_worked_before(world, before):
    """It has to know that, or a broken version would stay. If the app is stopped, it starts it to see."""
    world.release("1.1.0", {"orchestrator/main.py": 'ANSWERS, WRITES, DISPATCHER = 0, "", "ok"\n'})
    if before == "stopped":
        world.run_sh("kill")
    else:
        (world.home / "slow").touch()  # one look goes wrong
    said = world.update()
    assert world.code == 1 and "All is as it was before, and 1.0.0 runs" in said and world.version() == "1.0.0", said


def test_it_did_not_work_before_either(world):
    """Then the newer version is the better one: it may be what repairs it."""
    (world.home / "broken").touch()
    world.run_sh("restart")
    world.release("1.1.0")
    said = world.update()
    assert world.code == 0 and "1.1.0 is installed, but the server didn't answer. It didn't before either." in said, said
    assert (world.here / "frontend" / "dist" / "index.html").read_text() == "<html>1.1.0" and world.report()["state"] == "done"


def _another_branch(w):
    w.git("checkout", "-q", "-b", "mine", cwd=w.here)


def _own_commit(w):
    (w.here / "frontend" / "src" / "notes.txt").write_text("mine")
    w.git("commit", "-qam", "mine", cwd=w.here)


def _same_file(w):
    (w.here / "frontend" / "src" / "page.html").write_text("mine")


def _half_moved(w):
    (w.here / ".move").mkdir()
    (w.here / ".move" / "journal.json").write_text('{"state": "running"}')


def _no_git(w):
    shutil.rmtree(w.here / ".git")


@pytest.mark.parametrize("prepare, why", [
    (_another_branch, "This copy is on the branch mine, and new versions come to main"),
    (_own_commit, "This copy has commits of its own"),
    (_same_file, "You have changed frontend/src/page.html, and the new version changes that, too"),
    (_half_moved, "Your data are half moved"),
    (_no_git, "This copy wasn't made with git"),
])
def test_what_stands_in_the_way(world, prepare, why):
    world.release("1.1.0")
    prepare(world)
    pid = world.pid()
    said = world.update()
    assert world.code == 1 and why in said, said
    assert world.pid() == pid and world.calls() == [] and world.report()["state"] == "failed"


def test_a_release_with_the_wrong_number(world):
    """Else it would be installed again every day."""
    world.release("1.1.0", number="1.0.0")
    assert "has another version in it" in world.update() and world.code == 1


def test_no_answer_from_github(world):
    (world.home / "releases.json").write_text('{"message": "API rate limit exceeded"}')
    for command in ((), ("check",)):
        said = world.update(*command)
        assert world.code == 1 and "GitHub doesn't say if there is a new version" in said and "Traceback" not in said


def test_only_looking(world):
    assert "Tidier 1.0.0 is the newest version" in world.update("check")
    world.release("1.1.0")
    said = world.update("check")
    assert world.code == 0 and "1.1.0 is the newest" in said and not (world.here / ".update").exists()
    assert world.version() == "1.0.0"


def test_one_at_a_time(world):
    import fcntl
    world.release("1.1.0")
    for folder, what in ((".update", "An update"), (".move", "A move of your data")):
        (world.here / folder).mkdir()
        with open(world.here / folder / "lock", "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            for command in ((), ("mend",)):
                assert f"{what} is at work already" in world.update(*command) and world.code == 3
    assert world.version() == "1.0.0"


def test_keys_stay_out_of_it(world, monkeypatch):
    """npm and pip run programs of strangers."""
    world.release("1.1.0", {LOCK: '{"packages": {}}'})
    npm = Path(world.env["PATH"].split(":")[0]) / "npm"
    npm.write_text(npm.read_text() + 'env > "$HOME/npm-env"\n')
    world.env.update(MY_KEY="secret", TIDIER_ALLOWED_HOSTS="x", https_proxy="http://proxy:1", NODE_CHANNEL_FD="3")
    world.update("prepare")
    names = {line.split("=")[0] for line in (world.home / "npm-env").read_text().splitlines()}
    assert "https_proxy" in names and not names & {"MY_KEY", "TIDIER_ALLOWED_HOSTS"}
    assert "NODE_CHANNEL_FD" not in names  # from pm2, if the server starts the update. With it npm ends at once


def test_the_app_starts_as_it_did_before(world):
    """pm2 and then the agents get the environment of run.sh. What is only meant for the update, such as
    a git that never asks for a password, would stay with them from then on."""
    def names():
        return {line.split("=")[0] for line in (world.home / "run-env").read_text().splitlines() if "=" in line}
    before = names()
    world.release("1.1.0")
    world.update()
    assert world.version() == "1.1.0" and names() - before <= {"SHLVL", "OLDPWD", "_"}, names() - before


def test_the_repository_has_moved(world):
    """The addresses of the former names lead on only until somebody else takes the names."""
    world.release("1.1.0")
    for old, new in (("https://github.com/jyao97/AgentHive.git", "https://github.com/jianpengyao/tidier.git"),
                     ("git@github.com:jianpengyao/xylocopa.git", "git@github.com:jianpengyao/tidier.git"),
                     ("https://github.com/somebody/tidier.git", "https://github.com/somebody/tidier.git")):
        world.git("remote", "set-url", "origin", old, cwd=world.here)
        world.update("prepare")
        assert world.git("config", "remote.origin.url", cwd=world.here) == new
        shutil.rmtree(world.here / ".update")
        world.git("worktree", "prune", cwd=world.here)


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_run_sh_goes_back_first(tmp_path):
    """The real run.sh, with a switch that was broken off."""
    app = tmp_path / "app"
    (app / "tools").mkdir(parents=True)
    (app / ".update").mkdir()
    for name in ("run.sh", "brand.json", ".env.example"):
        shutil.copy(ROOT / name, app)
    (app / ".update" / "switch.json").write_text("{}")
    (tmp_path / "pm2").write_text("#!/bin/sh\nexit 0\n")
    (tmp_path / "pm2").chmod(0o755)
    (tmp_path / "python3").write_text("#!/bin/sh\necho 'python3 of this computer is too old' >&2; exit 1\n")
    (tmp_path / "python3").chmod(0o755)
    (app / ".venv" / "bin").mkdir(parents=True)
    (app / ".venv" / "bin" / "python").symlink_to(sys.executable)

    def restart(*more):
        return subprocess.run([str(app / "run.sh"), "restart", *more], capture_output=True, text=True, timeout=60,
                              env={"HOME": str(tmp_path), "PATH": f"{tmp_path}:{os.environ['PATH']}"})
    for code in (0, 1, 3):
        (app / "tools" / "update.py").write_text(f"import sys; print('update.py', *sys.argv[1:]); sys.exit({code})")
        done = restart()
        assert (done.returncode, done.stdout, done.stderr) == (code, "update.py mend\n", "")
    assert restart("update").stdout.startswith("Starting Tidier")  # the update itself calls it
    (app / ".venv").rename(app / ".update" / "before")  # it stopped just when they changed places
    (app / ".update" / "before").rename(app / ".update" / "x")
    (app / ".update" / "before").mkdir()
    (app / ".update" / "x").rename(app / ".update" / "before" / ".venv")
    assert restart().stdout == "update.py mend\n"


def test_what_it_needs():
    """Any python3 can run it: only the standard library, and what this repository has for that."""
    source = (ROOT / "tools" / "update.py").read_text()
    names = set(re.findall(r"^(?:import|from) (\w+)", source, re.M)) - {"__future__"}
    assert names - sys.stdlib_module_names == {"brand", "check", "own_env", "releases"}
