"""Claude sessions that the user started in a terminal: how they are found, shown,
taken over as an agent, or dismissed. The processes named "claude" are copies of `sleep`."""

import asyncio
import json
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import brand
import main
import route_helpers
from agent_dispatcher import AgentDispatcher
from models import Agent, AgentStatus, Project
from plat import platform
from session_cache import session_source_dir
from tests.background import until
from worker_manager import WorkerManager

# Random: "convert" ends a process that has the id in its command line.
SID, OTHER = str(uuid.uuid4()), str(uuid.uuid4())


@pytest.fixture()
def synced(db_session, tmp_path, launches, monkeypatch):
    """A project "app" and a running dispatcher. Returns the sessions it follows: [(agent, session, folder)]."""
    for folder in ("app/sub", "elsewhere", "unlinked", "stash", "signals"):
        (tmp_path / folder).mkdir(parents=True)
    db_session.add(Project(name="app", display_name="App", path=str(tmp_path / "app")))
    db_session.commit()
    monkeypatch.setattr("routers.agents._UNLINKED_DIR", None)
    monkeypatch.setattr("config.BACKUP_DIR", str(tmp_path / "backup"))
    monkeypatch.setattr("routers.agents.PENDING_UNLINKED_DIR", str(tmp_path / "stash"))
    monkeypatch.setattr("route_helpers.session_signal_path", lambda agent_id: str(tmp_path / "signals" / agent_id))
    monkeypatch.setattr("route_helpers.PENDING_SESSIONS_DIR", str(tmp_path / "pending"))
    followed, d = [], AgentDispatcher(MagicMock(spec=WorkerManager))

    def follow(agent, session, path, cwd=None):
        followed.append((agent, session, cwd or path))
        d._sync_wake[agent] = asyncio.Event()

    monkeypatch.setattr(d, "start_session_sync", follow)
    monkeypatch.setattr(main.app.state, "agent_dispatcher", d, raising=False)
    return followed


@pytest.fixture()
async def terminal(tmp_path, launches):
    """Starts "claude" in a folder, in a tmux pane of its own. Returns {"pane", "pid"}."""
    names = iter(range(100))

    async def start(folder="app", env="", program="claude", argument="100"):
        path = tmp_path / "bin" / program
        path.parent.mkdir(exist_ok=True)
        if not path.exists():
            shutil.copy(shutil.which("sleep" if program == "claude" else program), path)
        name = f"term{next(names)}"
        (tmp_path / name).write_text(f"env {env} {path} {argument}\ntrue\n")
        pane = subprocess.run(
            ["tmux", "new-session", "-dP", "-F", "#{pane_id} #{pane_pid}", "-s", name,
             "-c", str(tmp_path / folder), f"exec sh {tmp_path / name}"],
            check=True, capture_output=True, text=True).stdout.split()
        pids = []
        await until(lambda: pids.extend(
            pid for pid, name in platform.get_child_pids(int(pane[1])) if name == program) or pids)
        return SimpleNamespace(pane=pane[0], pid=pids[0])
    return start


async def _found(client, folder, session=SID, pane=""):
    """Claude Code's SessionStart hook says that a session has started."""
    answer = await client.post("/api/hooks/agent-session-start", json={"session_id": session},
                               headers={"X-Session-Cwd": str(folder), "X-Tmux-Pane": pane})
    assert answer.status_code == 200


async def _shown(client):
    return (await client.get("/api/unlinked-sessions")).json()


async def _press(client, entry, button, **body):
    return await client.post(f"/api/unlinked-sessions/{entry['file'][:-5]}/{button}", json=body)


# ---- In tmux: adopt ----

@pytest.mark.anyio
async def test_adopt_a_session(client, db_session, tmp_path, synced, terminal):
    claude = await terminal("app/sub")
    await _found(client, tmp_path / "app/sub", pane=claude.pane)
    entry, = await _shown(client)
    assert (entry["session_id"], entry["project_name"], entry["tmux_session"]) == (SID, "app", "term0")

    answer = await _press(client, entry, "adopt", project="app")
    assert answer.status_code == 200
    agent = db_session.query(Agent).one()
    assert (agent.id, agent.session_id, agent.tmux_pane, agent.status, agent.name) == (
        answer.json()["id"], SID, claude.pane, AgentStatus.IDLE, "Detected: term0")
    assert synced == [(agent.id, SID, str(tmp_path / "app/sub"))]
    assert await _shown(client) == []
    assert platform.pid_exists(claude.pid)


@pytest.mark.anyio
@pytest.mark.parametrize("status", [AgentStatus.STOPPED, AgentStatus.IDLE])
async def test_a_session_has_one_agent(client, db_session, tmp_path, synced, terminal, status):
    """An agent that ended gives its session away, one that works keeps it."""
    claude = await terminal()
    await _found(client, tmp_path / "app", pane=claude.pane)
    entry, = await _shown(client)
    db_session.add(Agent(id="old000000000", project="app", name="old", status=status, session_id=SID))
    db_session.commit()

    answer = await _press(client, entry, "adopt", project="app")

    owner = db_session.query(Agent).filter(Agent.session_id == SID).one()
    if status == AgentStatus.IDLE:
        assert answer.status_code == 409 and "old000000000" in answer.json()["detail"]
        assert owner.id == "old000000000" and synced == []
    else:
        assert answer.status_code == 200 and owner.id == answer.json()["id"] != "old000000000"
    assert await _shown(client) == []


@pytest.mark.anyio
async def test_adopt_into_an_agent_that_ended(client, db_session, tmp_path, synced, terminal):
    db_session.add(Agent(id="old000000000", project="app", name="old", status=AgentStatus.STOPPED, session_id=OTHER))
    db_session.commit()
    claude = await terminal()
    await _found(client, tmp_path / "app", pane=claude.pane)
    entry, = await _shown(client)
    assert (await _press(client, entry, "adopt", project="app", agent_id="old000000000")).status_code == 200
    agent = db_session.query(Agent).one()
    assert (agent.session_id, agent.tmux_pane, agent.status) == (SID, claude.pane, AgentStatus.IDLE)


@pytest.mark.anyio
async def test_an_entry_without_a_session_id(client, db_session, tmp_path, synced, terminal):
    """The id comes from what the hook left behind for this pane. Without one there is no agent."""
    claude = await terminal()
    await _found(client, tmp_path / "app", pane=claude.pane)
    entry, = await _shown(client)
    file = tmp_path / "backup" / "unlinked-sessions" / entry["file"]
    file.write_text(json.dumps({**entry, "session_id": ""}))
    answer = await _press(client, entry, "adopt", project="app")
    assert answer.status_code == 400 and "find the session" in answer.json()["detail"]
    assert db_session.query(Agent).count() == 0

    (tmp_path / "pending").mkdir()
    (tmp_path / "pending" / "broken.json").write_text("{")
    (tmp_path / "pending" / "other.json").write_text(json.dumps({"tmux_pane": "%9999", "session_id": OTHER}))
    (tmp_path / "pending" / "this.json").write_text(json.dumps({"tmux_pane": claude.pane, "session_id": SID}))
    assert (await _press(client, entry, "adopt", project="app")).status_code == 200
    assert db_session.query(Agent).one().session_id == SID


@pytest.mark.anyio
@pytest.mark.parametrize("button", ["adopt", "drop", "convert-and-adopt"])
async def test_an_entry_that_is_gone_or_broken(client, tmp_path, synced, button):
    folder = tmp_path / "backup" / "unlinked-sessions"
    assert (await _press(client, {"file": "pane-1.json"}, button)).status_code == 404
    (folder / "pane-1.json").write_text("{")
    assert (await _press(client, {"file": "pane-1.json"}, button)).status_code == 500
    assert await _shown(client) == [] and not (folder / "pane-1.json").exists()


# ---- The list ----

@pytest.mark.anyio
async def test_a_dismissed_session_does_not_come_back(client, tmp_path, synced, terminal):
    claude = await terminal()
    await _found(client, tmp_path / "app", pane=claude.pane)
    entry, = await _shown(client)
    assert (await _press(client, entry, "drop")).status_code == 200
    assert await _shown(client) == []
    await _found(client, tmp_path / "app", pane=claude.pane)
    assert await _shown(client) == []
    # /clear in the same terminal is a new session
    await _found(client, tmp_path / "app", session=OTHER, pane=claude.pane)
    assert [entry["session_id"] for entry in await _shown(client)] == [OTHER]


@pytest.mark.anyio
async def test_a_session_whose_terminal_is_closed_goes_from_the_list(client, tmp_path, synced, terminal):
    claude = await terminal()
    await _found(client, tmp_path / "app", pane=claude.pane)
    file = tmp_path / "backup" / "unlinked-sessions" / (await _shown(client))[0]["file"]
    subprocess.run(["tmux", "kill-pane", "-t", claude.pane], check=True)

    # Its conversation was written a moment ago
    transcript = tmp_path / "session.jsonl"
    transcript.write_text("{}")
    file.write_text(json.dumps({**json.loads(file.read_text()), "transcript_path": str(transcript)}))
    assert len(await _shown(client)) == 1
    os.utime(transcript, (0, 0))
    assert await _shown(client) == [] and not file.exists()


@pytest.mark.anyio
async def test_a_session_that_got_an_agent_goes_from_the_list(client, db_session, tmp_path, synced, terminal):
    claude = await terminal()
    await _found(client, tmp_path / "app", pane=claude.pane)
    agent = Agent(id="new000000000", project="app", name="new", status=AgentStatus.ERROR, session_id=SID)
    db_session.add(agent)
    db_session.commit()
    assert len(await _shown(client)) == 1  # that agent has ended
    agent.status = AgentStatus.EXECUTING
    db_session.commit()
    assert await _shown(client) == []


# ---- Not in tmux: convert ----

def _an_hour_ago(tmp_path):
    for file in (tmp_path / "backup" / "unlinked-sessions").iterdir():
        file.write_text(json.dumps({**json.loads(file.read_text()), "timestamp": time.time() - 3600}))


@pytest.mark.anyio
@pytest.mark.parametrize("has_talked", [True, False])
async def test_convert_moves_the_session_into_tmux(
        client, db_session, tmp_path, synced, terminal, launches, has_talked):
    claude = await terminal("app/sub")
    await _found(client, tmp_path / "app/sub")
    _an_hour_ago(tmp_path)
    entry, = await _shown(client)
    assert entry["rejected"] and entry["project_name"] == "app"
    transcripts = session_source_dir(str(tmp_path / "app/sub"))
    if has_talked:
        os.makedirs(transcripts)
        with open(os.path.join(transcripts, f"{SID}.jsonl"), "w") as f:
            f.write("{}\n")

    assert (await _press(client, entry, "convert-and-adopt")).status_code == 200

    assert not platform.pid_exists(claude.pid)
    agent = db_session.query(Agent).one()
    assert (agent.session_id, agent.status) == (SID, AgentStatus.IDLE)
    assert f"td-{agent.id[:8]}" in launches.sessions()
    # `--resume` fails for a session without a message
    assert (f"--resume {SID}" if has_talked else f"--session-id {SID}") in launches.commands[0]
    assert synced == [(agent.id, SID, str(tmp_path / "app/sub"))]
    with open(os.path.join(transcripts, f"{SID}.owner")) as f:
        assert json.load(f) == {"agent_id": agent.id, "root": brand.ROOT}
    assert await _shown(client) == []


@pytest.mark.anyio
@pytest.mark.parametrize("other", [
    dict(env="TIDIER_AGENT_ID=aaaa11112222"),                      # an agent of Tidier
    dict(program="tail", argument="-F .claude/settings.json"),  # just has "claude" in its command line
])
async def test_convert_ends_no_other_program_of_the_project(client, db_session, tmp_path, synced, terminal, other):
    """The user's Claude had ended. The only other candidate in the folder was
    taken for it, and killed."""
    await _found(client, tmp_path / "app")
    entry, = await _shown(client)
    bystander = await terminal(**other)
    assert (await _press(client, entry, "convert-and-adopt")).status_code == 200
    assert platform.pid_exists(bystander.pid)
    assert db_session.query(Agent).one().session_id == SID


@pytest.mark.anyio
async def test_convert_finds_the_users_claude_next_to_an_agent(client, tmp_path, synced, terminal):
    agent, users = await terminal(env="TIDIER_AGENT_ID=aaaa11112222"), await terminal()
    await _found(client, tmp_path / "app")
    entry, = await _shown(client)
    assert (await _press(client, entry, "convert-and-adopt")).status_code == 200
    assert (platform.pid_exists(agent.pid), platform.pid_exists(users.pid)) == (True, False)


@pytest.mark.anyio
async def test_a_session_outside_tmux_is_shown_as_long_as_it_runs(client, tmp_path, synced, terminal):
    claude = await terminal()
    await _found(client, tmp_path / "app")
    _an_hour_ago(tmp_path)
    assert len(await _shown(client)) == 1
    subprocess.run(["tmux", "kill-pane", "-t", claude.pane], check=True)
    await until(lambda: not platform.pid_exists(claude.pid))
    assert await _shown(client) == []


@pytest.mark.anyio
async def test_convert_refuses(client, db_session, tmp_path, synced, terminal, launches):
    claude = await terminal()
    folder = tmp_path / "backup" / "unlinked-sessions"
    await _found(client, tmp_path / "app")
    entry, = await _shown(client)
    file, whole = folder / entry["file"], json.loads((folder / entry["file"]).read_text())
    for change, code in [({"rejected": False}, 400), ({"session_id": " "}, 400), ({"project_name": "none"}, 404)]:
        file.write_text(json.dumps({**whole, **change}))
        assert (await _press(client, entry, "convert-and-adopt")).status_code == code
    file.write_text(json.dumps(whole))
    db_session.add(Agent(id="old000000000", project="app", name="old", status=AgentStatus.IDLE, session_id=SID))
    db_session.commit()
    assert (await _press(client, entry, "convert-and-adopt")).status_code == 409
    assert platform.pid_exists(claude.pid) and launches.commands == [] and not file.exists()


@pytest.mark.anyio
async def test_convert_when_tmux_fails(client, db_session, tmp_path, synced, launches):
    """The entry stays, so that the user can try again."""
    def fail():
        raise RuntimeError("no space left")
    await _found(client, tmp_path / "app")
    entry, = await _shown(client)
    launches.before = fail
    answer = await _press(client, entry, "convert-and-adopt")
    assert answer.status_code == 500 and "no space left" in answer.json()["detail"]
    assert db_session.query(Agent).count() == 0 and len(await _shown(client)) == 1


# ---- Found while Tidier was not running ----

@pytest.fixture()
def stash(tmp_path):
    """What the hook left behind, by the name of the file."""
    def write(name, folder, session=SID, pane="", **more):
        (tmp_path / "stash" / f"{name}.json").write_text(json.dumps(
            {"session_id": session, "cwd": str(tmp_path / folder), "tmux_pane": pane, **more}))
    return write


async def _replay(client, tmp_path):
    answer = (await client.post("/api/unlinked-sessions/replay")).json()
    assert list((tmp_path / "stash").glob("*.json")) == []  # each is looked at once
    assert answer.pop("ok") is True
    return {name: count for name, count in answer.items() if count}


@pytest.mark.anyio
async def test_replay_shows_sessions_that_still_run(client, tmp_path, synced, terminal, stash):
    claude = await terminal("app/sub")
    stash("a", "app/sub", pane=claude.pane, tmux_session="term0")
    stash("b", "app", session=OTHER)  # outside tmux
    (tmp_path / "stash" / "c.json").write_text("{")
    stash("d", "app", session="")
    (tmp_path / "stash" / "readme.txt").write_text("x")
    assert await _replay(client, tmp_path) == {"replayed": 1, "rejected": 1}
    shown = {entry["session_id"]: entry for entry in await _shown(client)}
    assert shown[SID]["tmux_pane"] == claude.pane and shown[SID]["project_name"] == "app"
    assert shown[OTHER]["rejected"] is True
    assert await _replay(client, tmp_path) == {}


@pytest.mark.anyio
@pytest.mark.parametrize("why", ["pane is gone", "another folder", "no project", "has an agent", "no project, no pane"])
async def test_replay_leaves_out(client, db_session, tmp_path, synced, terminal, stash, why):
    folder = "elsewhere" if "no project" in why else "app"
    claude = await terminal(folder)
    if why == "has an agent":
        db_session.add(Agent(id="old000000000", project="app", name="old", status=AgentStatus.STOPPED, session_id=SID))
        db_session.commit()
    stash("a", "app/sub" if why == "another folder" else folder,
          pane={"pane is gone": "%9999", "no project, no pane": ""}.get(why, claude.pane))
    assert await _replay(client, tmp_path) == {"skipped": 1}
    assert await _shown(client) == []


@pytest.mark.anyio
async def test_replay_of_a_new_session_in_an_agents_pane(client, db_session, tmp_path, synced, terminal, stash):
    """The agent goes on in it, for example after /clear: its sync loop reads the signal."""
    claude = await terminal()
    db_session.add(Agent(id="aaaa11112222", project="app", name="a", status=AgentStatus.IDLE, tmux_pane=claude.pane))
    db_session.commit()
    stash("a", "app", pane=claude.pane)
    assert await _replay(client, tmp_path) == {"rotated": 1}
    assert (tmp_path / "signals" / "aaaa11112222").read_text() == SID
    assert await _shown(client) == []


@pytest.mark.anyio
@pytest.mark.parametrize("source, result", [("clear", "rotated"), ("resume", "rotated"), ("startup", "skipped")])
async def test_replay_knows_the_agent_from_what_it_runs(
        client, db_session, tmp_path, synced, terminal, stash, source, result):
    """`claude -p` in a command of the agent has its pane. The chat stays where it is."""
    claude = await terminal()
    db_session.add(Agent(id="aaaa11112222", project="app", name="a", status=AgentStatus.EXECUTING,
                         tmux_pane=claude.pane, session_id=OTHER))
    db_session.commit()
    stash("a", "app", pane=claude.pane, source=source)
    assert await _replay(client, tmp_path) == {result: 1}
    assert (tmp_path / "signals" / "aaaa11112222").exists() == (result == "rotated")
    assert await _shown(client) == []


@pytest.mark.parametrize("source", ["clear", "resume", "startup"])
def test_what_an_agent_runs_leaves_no_signal_while_the_server_is_off(tmp_path, source):
    script = (Path(__file__).parents[1] / "hooks" / "tidier-session-start.sh").read_text()
    (tmp_path / "hook.sh").write_text(script.replace("/tmp/td-", f"{tmp_path}/td-"))
    subprocess.run(["bash", str(tmp_path / "hook.sh")], input=json.dumps({"session_id": SID, "source": source}),
                   env={"PATH": os.environ["PATH"], "HOME": str(tmp_path), "TIDIER_PORT": "1", "TMUX_PANE": "%7",
                        "TIDIER_AGENT_ID": "aaaa11112222", "TMUX_TMPDIR": str(tmp_path)},
                   cwd=tmp_path, text=True, timeout=20, check=True)
    left, = tmp_path.glob("td-*")
    if source == "startup":
        event = json.loads((left / "pane-7.json").read_text())
        assert (event["session_id"], event["source"], event["tmux_pane"]) == (SID, source, "%7")
    else:
        assert (left.name, left.read_text().strip()) == ("td-aaaa11112222.newsession", SID)


@pytest.mark.anyio
async def test_replay_with_nothing_left_behind(client, tmp_path, synced):
    (tmp_path / "stash").rmdir()
    assert (await client.post("/api/unlinked-sessions/replay")).json()["replayed"] == 0


def test_sessions_outside_tmux_are_all_kept_while_the_server_is_off(tmp_path):
    """All had the same file, so only the last one was found at the next start."""
    script = (Path(__file__).parents[1] / "hooks" / "tidier-session-start.sh").read_text()
    (tmp_path / "hook.sh").write_text(script.replace("/tmp/td-pending-unlinked", str(tmp_path / "stash")))
    for session, pane in (("s-1", ""), ("s-2", ""), ("s-3", "%7"), ("s-4", "%7")):
        env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "TIDIER_PORT": "1", "TMUX_TMPDIR": str(tmp_path)}
        subprocess.run(["bash", str(tmp_path / "hook.sh")], input=json.dumps({"session_id": session, "source": "startup"}),
                       env={**env, "TMUX_PANE": pane} if pane else env, cwd=tmp_path, text=True, timeout=20, check=True)
    kept = [json.loads(file.read_text())["session_id"] for file in (tmp_path / "stash").iterdir()]
    assert sorted(kept) == ["s-1", "s-2", "s-4"]


# ---- Agents of an installation under a former name that work in a folder of ours ----

THEIRS = "xy-aaaaaaaa"  # rename_brand: keep


@pytest.mark.anyio
@pytest.mark.parametrize("moved", [False, True])
async def test_agents_of_another_installation_are_not_offered(client, db_session, tmp_path, synced, terminal, monkeypatch, moved):
    if moved:
        monkeypatch.setattr("brand.OWN", brand.ALL[:2])
    claude = await terminal()
    await _found(client, tmp_path / "app", pane=claude.pane)
    entry, = await _shown(client)
    subprocess.run(["tmux", "rename-session", "-t", "term0", THEIRS], check=True)
    try:
        # Found before anybody knew whose it is
        answer = await _press(client, entry, "adopt", project="app")
        assert answer.status_code == 409 and not db_session.query(Agent).count()
        await _found(client, tmp_path / "app", pane=claude.pane)
        assert await _shown(client) == []

        stash = tmp_path / "stash" / "a.json"
        stash.parent.mkdir(exist_ok=True)
        stash.write_text(json.dumps({"session_id": SID, "cwd": str(tmp_path / "app"), "tmux_pane": claude.pane}))
        assert (await client.post("/api/unlinked-sessions/replay")).json()["skipped"] == 1
        assert await _shown(client) == []

        # An agent of ours had this pane number on an earlier tmux server
        if not moved:
            route_helpers.graceful_kill_tmux_agent(claude.pane, "bbbbbbbb0000")
            assert platform.pid_exists(claude.pid)
        else:
            db_session.add(Agent(id="aaaaaaaa0000", project="app", name="a", status=AgentStatus.STOPPED))
            db_session.commit()
            assert not route_helpers.is_foreign_tmux_session(THEIRS, db_session)
    finally:
        subprocess.run(["tmux", "kill-session", "-t", THEIRS])
