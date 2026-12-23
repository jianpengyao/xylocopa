"""Taking over a Claude that the user has started in a terminal without tmux:
its process ends, and the session goes on as an agent. Nothing else may end.

The code under test ends processes of this computer. So these tests let it see only
those they have started, and their session id is a new one each time.
"""

import asyncio
import json
import os
import subprocess
import threading
import uuid
from unittest.mock import MagicMock

import pytest

import agent_dispatcher
import main
import session_cache
from agent_dispatcher import AgentDispatcher, _write_rejected_unlinked_entry
from models import Agent, Project
from tests.fake_claude import FakeClaude

SID = str(uuid.uuid4())


@pytest.fixture()
async def app(db_session, tmp_path, launches, monkeypatch):
    """The folder of the project "app", in which a session was found."""
    monkeypatch.setattr("routers.agents._UNLINKED_DIR", str(tmp_path / "backups" / "unlinked-sessions"))
    monkeypatch.setattr("config.BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.setattr("routers.agents.require_allowed", lambda *args, **kwargs: asyncio.sleep(0))
    monkeypatch.setattr("websocket.emit_context_usage", lambda agent_id: asyncio.sleep(0))
    folder = tmp_path / "app"
    folder.mkdir()
    db_session.add(Project(name="app", display_name="App", path=str(folder)))
    db_session.commit()
    d = AgentDispatcher(MagicMock())
    monkeypatch.setattr(main.app.state, "agent_dispatcher", d, raising=False)
    monkeypatch.setattr(main.app.state, "permission_manager", None, raising=False)
    _write_rejected_unlinked_entry(SID, str(folder), "app", "missing_tmux_pane")
    yield folder
    tasks = list(d._sync_tasks.values())
    for agent_id in list(d._sync_tasks):
        d._cancel_sync_task(agent_id)
    await asyncio.gather(*tasks, return_exceptions=True)


@pytest.fixture()
def claude(tmp_path, monkeypatch):
    """Starts what counts as the user's processes; the others of the computer are hidden."""
    fake = FakeClaude(tmp_path)
    find, end = agent_dispatcher._platform.find_pids_by_name, agent_dispatcher._terminate_pid

    def _find(name):
        return [pid for pid in find(name) if pid in {p.pid for p in fake.processes}]

    def _end(pid, timeout):
        process, = [p for p in fake.processes if p.pid == pid]
        # A child of the tests would be left as a zombie, which counts as alive.
        threading.Thread(target=process.wait, daemon=True).start()
        return end(pid, timeout / 10)

    monkeypatch.setattr(agent_dispatcher._platform, "find_pids_by_name", _find)
    monkeypatch.setattr(agent_dispatcher, "_terminate_pid", _end)
    yield fake
    for process in fake.processes:
        process.kill()
        process.wait()


@pytest.fixture()
def bystander(app, claude):
    """A program in the project's folder that has nothing to do with Claude, but
    a file of it as its argument: it follows the transcript, as `tail -f` does."""
    path = os.path.join(session_cache.session_source_dir(str(app)), f"{SID}.jsonl")
    os.makedirs(os.path.dirname(path))
    with open(path, "w") as f:
        f.write(json.dumps({"type": "user", "uuid": "u1", "message": {"role": "user", "content": "hi"}}) + "\n")
    assert "claude" in path
    process = subprocess.Popen(["tail", "-f", path], cwd=str(app), stdout=subprocess.DEVNULL)
    claude.processes.append(process)
    return process


async def _take_over(client):
    return await client.post(f"/api/unlinked-sessions/rejected-{SID[:32]}/convert-and-adopt")


@pytest.mark.anyio
@pytest.mark.parametrize("args", [("--resume", SID), (), ("stubborn",)], ids=["resumed", "plain", "stubborn"])
async def test_only_the_claude_of_the_session_ends(client, db_session, app, claude, bystander, launches, args):
    process = claude.in_a_terminal(app, *args)
    elsewhere = claude.in_a_terminal(app.parent)
    answer = await _take_over(client)
    assert answer.status_code == 200, answer.text
    assert process.wait(5) != 0
    assert (bystander.poll(), elsewhere.poll()) == (None, None)

    agent = db_session.query(Agent).one()
    assert (agent.session_id, f"td-{agent.id[:8]}" in launches.sessions()) == (SID, True)
    assert f"--resume {SID}" in launches.commands[0]
    assert (await client.get("/api/unlinked-sessions")).json() == []


@pytest.mark.anyio
async def test_a_session_that_never_ran_or_has_ended(client, db_session, app, claude, launches):
    """Without a transcript there is nothing to resume: the new Claude gets the id."""
    assert (await _take_over(client)).status_code == 200
    assert f"--session-id {SID}" in launches.commands[0]


@pytest.mark.anyio
async def test_a_session_of_an_agent_is_not_taken(client, db_session, app, claude, launches):
    process = claude.in_a_terminal(app, "--resume", SID)
    db_session.add(Agent(id="aaaa11112222", project="app", name="a", session_id=SID))
    db_session.commit()
    assert (await _take_over(client)).status_code == 409
    assert process.poll() is None and launches.commands == []
