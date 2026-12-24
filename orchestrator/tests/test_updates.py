"""The server and new versions: looking, the quiet moment for an update by itself, the
routes for the page. What an update does is in test_update.py."""

import fcntl
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

import brand
import config
import releases
import updater
import updates
from models import AgentStatus

ROOT = Path(brand.ROOT)
DAY = updates.DAY


def release(version, days=2.0):
    date = datetime.fromtimestamp(time.time() - days * DAY, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")  # as GitHub writes it
    return {"version": version, "date": date, "url": f"https://example.com/v{version}", "notes": f"What is new in {version}"}


class Here:
    """An installation of 1.0.0, and what GitHub says."""

    def __init__(self, root: Path):
        self.root, self.found, self.asked, self.started = root, [release("1.1.0")], 0, []
        for folder in ("data", ".update", "frontend"):
            (root / folder).mkdir()

    def newer(self, than):
        assert than == "1.0.0"
        self.asked += 1
        if isinstance(self.found, Exception):
            raise self.found
        return self.found

    def says(self, name, **facts):
        (self.root / name).write_text(json.dumps(facts))

    def ready(self, version="1.1.0", days=0.0):
        self.says(".update/ready.json", version=version, at=time.time() - days * DAY)


@pytest.fixture
def here(tmp_path, monkeypatch, db_engine):
    h = Here(tmp_path)
    monkeypatch.setattr(brand, "ROOT", str(tmp_path))
    monkeypatch.setattr(updates, "RUNNING", "1.0.0")
    monkeypatch.setattr(updates, "_last_used", time.monotonic() - DAY)
    monkeypatch.setattr(releases, "newer", h.newer)
    monkeypatch.setattr(updater, "start", lambda *command: h.started.append(command))
    return h


def test_it_looks_once_a_day(here):
    updates.tick()
    updates.tick()
    status = updates.status()
    assert here.asked == 1 and [r["version"] for r in status["releases"]] == ["1.1.0"]
    assert status["looked_at"] > time.time() - 60 and not status["auto"] and here.started == []

    here.found = releases.NoAnswer("Could not resolve host")
    updates.look()
    later = updates.status()  # what it knew is still true
    assert later["error"] == "Could not resolve host" and (later["releases"], later["looked_at"]) == (status["releases"], status["looked_at"])


def test_after_no_answer_it_asks_again_in_an_hour(here, monkeypatch):
    here.found = releases.NoAnswer("no network")
    updates.tick()
    updates.tick()
    assert here.asked == 1
    later = time.time() + updates.HOUR + 1
    monkeypatch.setattr(time, "time", lambda: later)
    updates.tick()
    assert here.asked == 2


def test_not_at_all(here, monkeypatch):
    """TIDIER_UPDATES=0 in .env"""
    updates.set_by_itself(True)
    monkeypatch.setattr(config, "UPDATES", False)
    updates.tick()
    status = updates.status()
    assert here.asked == 0 and here.started == [] and status["off"] and not status["auto"]


def test_by_itself(here):
    """First it gets all ready beside the app, then it waits for a quiet moment."""
    updates.set_by_itself(True)
    updates.tick()
    assert here.started == [("prepare", "itself", "1.1.0")]
    here.ready()
    updates.used()
    updates.tick()
    assert len(here.started) == 1
    updates._last_used -= updates.UNUSED + 1
    updates.tick()
    assert here.started[1:] == [("run", "itself", "1.1.0")]


@pytest.mark.parametrize("status, days, goes", [
    (AgentStatus.IDLE, 0, True), (AgentStatus.STOPPED, 0, True), (AgentStatus.EXECUTING, 2.9, False),
    (AgentStatus.EXECUTING, 3.1, True),  # they go on while the app restarts
    (AgentStatus.STARTING, 3.1, False),
])
def test_it_waits_for_agents(here, db_session, sample_agent, status, days, goes, monkeypatch):
    updates.set_by_itself(True)
    here.ready()
    sample_agent.status = status
    db_session.commit()
    later = time.time() + days * DAY
    monkeypatch.setattr(time, "time", lambda: later)
    updates.tick()
    assert here.started == ([("run", "itself", "1.1.0")] if goes else [])


def test_it_waits_from_the_switch_on(here, db_session, sample_agent):
    """Not from an update that was prepared weeks ago."""
    here.ready(days=30)
    sample_agent.status = AgentStatus.EXECUTING
    db_session.commit()
    updates.set_by_itself(True)
    updates.tick()
    assert here.started == []


def test_the_clock_was_wrong(here, monkeypatch):
    """Some computers start in another year. That must not be the last look for years."""
    real, wrong = time.time(), time.time() + 1000 * DAY
    monkeypatch.setattr(time, "time", lambda: wrong)
    updates.tick()
    monkeypatch.setattr(time, "time", lambda: real)
    updates.tick()
    updates.tick()
    assert here.asked == 2


@pytest.mark.parametrize("found, run, wanted", [
    ([release("1.1.0", days=0.9)], {}, None),  # it may be taken back
    ([release("1.2.0", days=0.1), release("1.1.0")], {}, "1.1.0"),
    ([release("2.0.0"), release("1.1.0")], {}, "1.1.0"),  # a big step is for the user
    ([release("2.0.0")], {}, None),
    ([release("1.2.0"), release("1.1.0")], {"state": "back", "version": "1.2.0", "bad": ["1.2.0"]}, "1.1.0"),
    ([release("1.2.0")], {"state": "back", "version": "1.1.0", "bad": ["1.1.0"]}, "1.2.0"),
    ([release("1.1.0")], {"state": "failed", "version": "1.1.0", "at": time.time() - DAY / 2}, None),  # no network, or no room
    ([release("1.1.0")], {"state": "failed", "version": "1.1.0", "at": time.time() - DAY * 2}, "1.1.0"),
    ([], {}, None),
])
def test_which_one_comes_by_itself(here, found, run, wanted):
    here.found = found
    if run:
        here.says("data/update.json", **run)
    updates.set_by_itself(True)
    updates.tick()
    assert here.started == ([("prepare", "itself", wanted)] if wanted else [])


def test_how_far_it_is(here):
    assert updates.last_run() is None
    with open(here.root / ".update" / "lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        here.says("data/update.json", state="done", version="1.0.0", why="")  # the one before; this one still asks GitHub
        assert (updates.last_run()["state"], updates.last_run()["version"]) == ("working", "")
        here.says("data/update.json", state="working", version="1.1.0", step="Building the page")
        assert (updates.last_run()["state"], updates.last_run()["step"]) == ("working", "Building the page")
        updates.set_by_itself(True)
        updates.tick()
        assert here.started == []
    run = updates.last_run()  # it ended without a word
    assert run["state"] == "failed" and run["why"] == "It was broken off in the middle."


def test_after_a_crash_in_the_middle(here):
    updater.mend()
    assert here.started == []
    here.says(".update/switch.json", version="1.1.0")
    here.says("data/update.json", version="1.1.0", state="back")
    updater.mend()  # it was tried to the end. Again and again it would only stop this server
    assert here.started == []
    here.says("data/update.json", version="1.1.0", state="working")
    with open(here.root / ".update" / "lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        updater.mend()  # this server is the new version, and the update looks if it works
        assert here.started == []
    updater.mend()
    assert here.started == [("mend", "itself")]


@pytest.mark.anyio
async def test_there_is_something_to_lose_now(here, monkeypatch):
    """Once it has been up for a moment, tools/update.py must not put back the database of before the update."""
    import asyncio
    pauses = []

    async def sleep(seconds):
        pauses.append((seconds, (here.root / ".update" / "before" / "answered").exists()))
        if len(pauses) == 4:
            raise asyncio.CancelledError
    monkeypatch.setattr(asyncio, "sleep", sleep)
    (here.root / ".update" / "before").mkdir()
    here.says(".update/switch.json", version="1.1.0")
    with pytest.raises(asyncio.CancelledError):
        await updates.run_loop()
    assert pauses == [(5, False), (updates.MINUTE, True), (10 * updates.MINUTE, True), (10 * updates.MINUTE, True)] and here.asked == 1
    shutil.rmtree(here.root / ".update")
    updater.arrived()  # as on most days
    assert not (here.root / ".update").exists()


def test_going_back_comes_first():
    """Else a version that can't be imported, say because a package is missing, could not go back."""
    import ast
    for statement in ast.parse((ROOT / "orchestrator" / "main.py").read_text()).body:
        if isinstance(statement, ast.Expr) and ast.unparse(statement) == "updater.mend()":
            break
        names = [alias.name for alias in statement.names] if isinstance(statement, ast.Import) else \
            [statement.module] if isinstance(statement, ast.ImportFrom) else []
        assert {name.split(".")[0] for name in names} <= {*sys.stdlib_module_names, "updater"}, names
    else:
        pytest.fail("main.py doesn't call updater.mend()")


@pytest.mark.anyio
async def test_the_page(here, client):
    assert (await client.get("/api/updates")).json() == {
        "version": "1.0.0", "releases": [], "looked_at": None, "error": "", "auto": False, "off": False, "run": None}
    assert (await client.post("/api/updates/look")).json()["releases"] == [{**r, "big": False} for r in here.found]
    assert (await client.post("/api/updates/auto", json={"enabled": True})).json()["auto"] is True
    assert (await client.get("/api/updates")).json()["auto"] is True
    assert (await client.post("/api/updates/auto", json={"enabled": False})).json()["auto"] is False

    assert (await client.post("/api/updates/install", json={"version": "6.6.6"})).status_code == 404
    assert (await client.post("/api/updates/install", json={"version": "1.1.0"})).status_code == 200
    assert here.started == [("run", "you", "1.1.0")]
    with open(here.root / ".update" / "lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert (await client.post("/api/updates/install", json={"version": "1.1.0"})).status_code == 409
    assert len(here.started) == 1


@pytest.mark.anyio
async def test_a_tap_counts_as_use(here, client):
    await client.get("/api/health")  # the page asks by itself
    assert time.monotonic() - updates._last_used > updates.UNUSED
    await client.get("/api/health", headers={"X-User-Activity": "1"})
    assert time.monotonic() - updates._last_used < 60


def test_it_outlives_the_server(tmp_path, monkeypatch):
    """pm2 stops the server together with its children."""
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "update.py").write_text(
        "import json, os, sys; f = open('said.tmp', 'w'); json.dump([os.getppid(), os.getsid(0), sys.argv[1:]], f); f.close()\n"
        "os.rename('said.tmp', 'said')")
    monkeypatch.setattr(brand, "ROOT", str(tmp_path))
    monkeypatch.setattr(updater, "at_work", lambda: True)
    monkeypatch.setattr(updater, "RUNS", "abc123")
    updater.start("run", "you", "1.1.0")
    end = time.monotonic() + 10
    while not (tmp_path / "said").exists() and time.monotonic() < end:
        time.sleep(0.05)
    parent, session, arguments = json.loads((tmp_path / "said").read_text())
    assert parent != os.getpid() and session != os.getsid(0) and arguments == ["run", "--by", "you", "--to", "1.1.0", "--from", "abc123"]


# ---- releases.py ----

@pytest.fixture
def github(tmp_path, monkeypatch):
    """curl gives what stands in this file."""
    (tmp_path / "curl").write_text(f'#!/bin/sh\necho "$*" > {tmp_path}/asked\ncat {tmp_path}/answer; exec sh {tmp_path}/end\n')
    (tmp_path / "curl").chmod(0o755)
    (tmp_path / "end").write_text("")
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    return tmp_path


def _entry(tag, **more):
    return {"tag_name": tag, "published_at": "2026-12-24T10:45:31Z", "html_url": f"https://example.com/{tag}", "body": None,
            "draft": False, "prerelease": False, **more}


def test_which_releases_are_newer(github):
    (github / "answer").write_text(json.dumps([
        _entry("v1.0.9"), _entry("v1.0.10", body="Notes"), _entry("v1.0.8"), _entry("v1.1.0", draft=True), _entry("v1.1.1", prerelease=True),
        _entry("v1.2.0-rc1"), _entry("nightly"), _entry("v0.21.2")]))
    found = releases.newer("1.0.8")
    assert [r["version"] for r in found] == ["1.0.10", "1.0.9"]  # as numbers: 10 comes after 9
    assert found[0] == {"version": "1.0.10", "date": "2026-12-24T10:45:31Z", "url": "https://example.com/v1.0.10", "notes": "Notes"}
    assert (github / "asked").read_text().split()[-1] == "https://api.github.com/repos/jianpengyao/tidier/releases?per_page=30"


@pytest.mark.parametrize("answer, end, why", [
    ("", 'echo "curl: (6) Could not resolve host: api.github.com" >&2; exit 6', "^Could not resolve host: api.github.com$"),
    ('{"message": "Not Found"}', "", "^the answer isn't a list of releases$"),
    ("<html>", "", "^the answer isn't a list of releases$"),
    ('[{"tag_name": "v1.1.0"}]', "", "^the answer isn't a list of releases$"),
])
def test_why_github_does_not_say(github, answer, end, why):
    (github / "answer").write_text(answer)
    (github / "end").write_text(end)
    with pytest.raises(releases.NoAnswer, match=why):
        releases.newer("1.0.0")


def test_the_version_here():
    assert releases.installed() == json.loads((ROOT / "frontend" / "package.json").read_text())["version"]
    assert releases.number("v1.2.3") == releases.number("1.2.3") == (1, 2, 3)
    assert [releases.number(v) for v in ("1.2", "v1.2.3-beta", "", None)] == [None] * 4


@pytest.mark.skipif(not shutil.which("python3"), reason="needs a python3")
def test_they_need_no_packages():
    """./tidier update runs on any python3, and updater.py helps a server whose packages are broken."""
    done = subprocess.run([sys.executable, "-I", "-S", "-c", f"import sys; sys.path.insert(0, {str(ROOT / 'orchestrator')!r}); import releases, updater"],
                          capture_output=True, text=True)
    assert (done.returncode, done.stderr) == (0, "")
