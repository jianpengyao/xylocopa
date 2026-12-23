"""Go on from an earlier message in a new agent, with a copy of the conversation up to it."""

import json
import os
from unittest.mock import AsyncMock, MagicMock

import pytest

import main
from models import Agent, AgentStatus, CCSession, Message, MessageRole, Project, Task, TaskStatus
from session_cache import session_source_dir

SID, OLDER = "11111111-1111-4111-8111-111111111111", "00000000-0000-4000-8000-000000000000"


def _uuid(n):
    return f"22222222-2222-4222-8222-{n:012}"


def _transcript(folder, session, texts):
    """User and assistant take turns; the text n is the entry _uuid(n)."""
    os.makedirs(session_source_dir(str(folder)), exist_ok=True)
    with open(os.path.join(session_source_dir(str(folder)), f"{session}.jsonl"), "w") as f:
        for n, text in texts:
            role = "user" if n % 2 else "assistant"
            f.write(json.dumps({"type": role, "uuid": _uuid(n), "sessionId": session,
                                "message": {"role": role, "content": [{"type": "text", "text": text}]}}) + "\n")


@pytest.fixture()
def agent(db_session, tmp_path, launches, monkeypatch):
    """An agent after a /compact: two messages in its older session, two in the current one."""
    ad = MagicMock(_drain_session_sync=AsyncMock(return_value=True))
    monkeypatch.setattr(main.app.state, "agent_dispatcher", ad, raising=False)
    (tmp_path / "app").mkdir()
    db_session.add(Project(name="app", display_name="App", path=str(tmp_path / "app")))
    db_session.flush()
    agent = Agent(id="aaaa11112222", project="app", name="Fix tables", status=AgentStatus.EXECUTING, session_id=SID,
                  model="claude-opus-5", effort="high")
    db_session.add(agent)
    db_session.flush()
    db_session.add(CCSession(session_id=OLDER, agent_id=agent.id, project_path=str(tmp_path / "app")))
    db_session.add_all(Message(id=f"m{n}", agent_id=agent.id, content=str(n), jsonl_uuid=_uuid(n),
                               role=MessageRole.USER if n % 2 else MessageRole.AGENT) for n in range(1, 5))
    db_session.commit()
    _transcript(tmp_path / "app", OLDER, [(1, "one"), (2, "two")])
    _transcript(tmp_path / "app", SID, [(3, "three"), (4, "four")])
    agent.dispatcher = ad
    return agent


def _diverge(client, message, **body):
    return client.post(f"/api/agents/aaaa11112222/messages/{message}/diverge", json=body)


def _said(folder, session):
    with open(os.path.join(session_source_dir(str(folder)), f"{session}.jsonl")) as f:
        entries = [json.loads(line) for line in f]
    assert {e["sessionId"] for e in entries} == {session}
    return [e["message"]["content"][0]["text"] for e in entries]


@pytest.mark.anyio
@pytest.mark.parametrize("message, kept", [
    ("m4", ["three", "four"]),  # the answer stays
    ("m2", ["one", "two"]),     # before the /compact
])
async def test_the_copy_ends_at_the_message(client, db_session, agent, launches, tmp_path, message, kept):
    new = (await _diverge(client, message)).json()
    assert (new["status"], new["model"], new["effort"], new["name"]) == ("IDLE", "claude-opus-5", "high", "Diverge: Fix tables")
    assert _said(tmp_path / "app", new["session_id"]) == [*kept, "[Request interrupted by user]"]
    assert f"--resume {new['session_id']}" in launches.commands[0] and launches.sessions() == [f"td-{new['id'][:8]}"]
    with open(os.path.join(session_source_dir(str(tmp_path / "app")), f"{new['session_id']}.owner")) as f:
        assert json.load(f)["agent_id"] == new["id"]
    agent.dispatcher.start_session_sync.assert_called_once()
    # The first agent goes on as before
    assert _said(tmp_path / "app", SID) == ["three", "four"]
    db_session.expire_all()
    assert (agent.status, agent.session_id) == (AgentStatus.EXECUTING, SID)
    assert db_session.query(Task).count() == 0


@pytest.mark.anyio
async def test_before_a_message_of_the_user(client, db_session, agent, tmp_path):
    """The user writes it again in other words."""
    _transcript(tmp_path / "app", SID, [(1, "one"), (2, "two"), (3, "three"), (4, "four")])
    new = (await _diverge(client, "m3")).json()
    assert _said(tmp_path / "app", new["session_id"]) == ["one", "two", "[Request interrupted by user]"]


@pytest.mark.anyio
@pytest.mark.parametrize("purpose, title", [(" Try flexbox ", "Try flexbox"), (None, "Diverge: Tables")])
async def test_the_new_agent_has_a_task_of_its_own(client, db_session, agent, purpose, title):
    db_session.add(Task(id="task1", title="Tables", project_name="app", status=TaskStatus.EXECUTING, priority=1, agent_id=agent.id))
    db_session.flush()
    agent.task_id = "task1"
    db_session.commit()
    new = (await _diverge(client, "m4", purpose=purpose)).json()
    db_session.expire_all()
    task = db_session.query(Task).filter(Task.id != "task1").one()
    assert (task.title, task.agent_id, task.status, task.priority, task.model) == (
        title, new["id"], TaskStatus.EXECUTING, 1, "claude-opus-5")
    assert new["task_id"] == task.id and new["name"] == (title if purpose else "Diverge: Fix tables")
    assert db_session.get(Task, "task1").agent_id == agent.id


@pytest.mark.anyio
async def test_in_a_worktree(client, db_session, agent, tmp_path, monkeypatch, launches):
    """Claude starts in the folder of the worktree, where its sessions are."""
    worktree = tmp_path / "app" / ".claude" / "worktrees" / "fix"
    worktree.mkdir(parents=True)
    agent.worktree = "fix"
    db_session.commit()
    _transcript(worktree, SID, [(3, "three"), (4, "in the worktree")])
    os.unlink(os.path.join(session_source_dir(str(tmp_path / "app")), f"{SID}.jsonl"))
    folders = []
    monkeypatch.setattr("routers.agents._create_tmux_claude_session",
                        lambda name, folder, *args: folders.append(folder) or launches._create(name, folder, *args))
    new = (await _diverge(client, "m4")).json()
    assert folders == [str(worktree)] and _said(worktree, new["session_id"])[1] == "in the worktree"


@pytest.mark.anyio
@pytest.mark.parametrize("change, code, detail", [
    ({"role": MessageRole.SYSTEM}, 400, "can only start from your message"),
    ({"jsonl_uuid": None}, 400, "isn't in the session"),
    ({"jsonl_uuid": "tool-toolu_1"}, 400, "isn't in the session"),
    ({"jsonl_uuid": _uuid(99)}, 404, "Couldn't find this message"),
    ({"id": "other"}, 404, "Message not found"),
])
async def test_not_from_here(client, db_session, agent, launches, change, code, detail):
    message = db_session.get(Message, "m4")
    for column, value in change.items():
        setattr(message, column, value)
    db_session.commit()
    answer = await _diverge(client, "m4")
    assert answer.status_code == code and detail in answer.json()["detail"]
    assert launches.commands == [] and db_session.query(Agent).count() == 1


@pytest.mark.anyio
@pytest.mark.parametrize("fails", ["tmux", "database"])
async def test_a_failure_leaves_nothing_behind(client, db_session, agent, launches, tmp_path, monkeypatch, fails):
    def fail(*args, **kwargs):
        raise RuntimeError("no space left")
    if fails == "tmux":
        launches.before = fail
    else:
        monkeypatch.setattr("routers.agents.Task", fail)
    folder = session_source_dir(str(tmp_path / "app"))
    before = sorted(os.listdir(folder))
    assert (await _diverge(client, "m4", purpose="Try it")).status_code == 500
    assert db_session.query(Agent).count() == 1 and db_session.query(Task).count() == 0
    assert launches.sessions() == []
    assert sorted(os.listdir(folder)) == before
