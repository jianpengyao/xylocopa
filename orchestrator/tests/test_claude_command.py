"""The command line that each way to an agent starts Claude with."""

import json
import os
import re
import shlex
import subprocess
from unittest.mock import AsyncMock, MagicMock

import pytest

import main
import route_helpers
from models import Agent, AgentStatus, Message, MessageRole, Project, Task, TaskStatus
from routers.agents import _agent_hooks
from session_cache import session_source_dir

SID = "11111111-1111-4111-8111-111111111111"
LINE = "22222222-2222-4222-8222-222222222222"

FLAGS = "--output-format stream-json --verbose"
FREE = "--dangerously-skip-permissions"
ASKS = "--settings APPROVE"
NEW = f"claude --session-id NEW {FLAGS}"

RESUME = "/api/agents/aaaa11112222/resume"
DIVERGE = "/api/agents/aaaa11112222/messages/msg1/diverge"
CONVERT = "/api/unlinked-sessions/rejected-1/convert-and-adopt"


@pytest.fixture()
def project(db_session, tmp_path, launches, monkeypatch):
    """A project with a model of its own, and a running dispatcher that does nothing."""
    db_session.add(Project(name="app", display_name="App", path=str(tmp_path / "app"), default_model="claude-opus-4-8"))
    (tmp_path / "app").mkdir()
    db_session.commit()
    ad = MagicMock(_prepare_dispatch=AsyncMock(side_effect=lambda db, agent, *a, **k: (MagicMock(), "prompt", [])))
    monkeypatch.setattr(main.app.state, "agent_dispatcher", ad, raising=False)
    monkeypatch.setattr(main.app.state, "worker_manager", MagicMock(), raising=False)
    monkeypatch.setattr("route_helpers.CLAUDE_BIN", "claude")
    monkeypatch.setattr("routers.tasks.can_have_worktree", lambda path: True)
    monkeypatch.setattr("agent_dispatcher._find_claude_pid_for_session", lambda *a, **k: None)
    monkeypatch.setattr("routers.agents._UNLINKED_DIR", str(tmp_path))
    (tmp_path / "rejected-1.json").write_text(json.dumps(
        {"rejected": True, "session_id": SID, "project_name": "app", "cwd": str(tmp_path / "app")}))
    return db_session.get(Project, "app")


def _transcript(project):
    folder = session_source_dir(project.path)
    lines = [{"type": "user", "uuid": LINE[:-1] + "0", "sessionId": SID, "message": {"role": "user", "content": "Hi"}},
             {"type": "assistant", "uuid": LINE, "parentUuid": LINE[:-1] + "0", "sessionId": SID,
              "message": {"role": "assistant", "content": [{"type": "text", "text": "Hello"}]}}]
    import os
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, f"{SID}.jsonl"), "w") as f:
        f.writelines(json.dumps(line) + "\n" for line in lines)


@pytest.mark.anyio
@pytest.mark.parametrize("url, body, row, command", [
    # A new agent
    ("/api/agents", {}, {}, f"{NEW} {FREE} --model claude-opus-4-8"),
    ("/api/agents", {"model": "claude-opus-4-6", "effort": "high", "worktree": "fix-it", "skip_permissions": False}, {},
     f"{NEW} {ASKS} --model opus --effort high --worktree fix-it"),
    # An agent of the Git page: it names no model, and Claude's own default ran
    # while the agent was shown with the one of the project.
    ("/api/agents/launch-tmux", {}, {}, f"{NEW} {FREE} --model claude-opus-4-8"),
    ("/api/agents/launch-tmux", {"model": "gone", "effort": "max", "worktree": "it's", "skip_permissions": False}, {},
     f"{NEW} {ASKS} --model claude-opus-4-7 --effort max --worktree 'it'\"'\"'s'"),
    # A task
    ("/api/v2/tasks/task1/dispatch", None, {}, f"{NEW} {FREE} --model claude-opus-4-8 --effort xhigh"),
    ("/api/v2/tasks/task1/dispatch", None,
     {"model": "claude-sonnet-5", "effort": "low", "use_worktree": True, "worktree_name": "fix-it", "skip_permissions": False},
     f"{NEW} {ASKS} --model sonnet --effort low --worktree fix-it"),
    # A stopped agent goes on: its effort was forgotten
    (RESUME, {"mode": "tmux"}, {}, f"claude {FLAGS} {FREE} --model claude-opus-5 --resume {SID}"),
    (RESUME, {"mode": "tmux"}, {"effort": "xhigh", "worktree": "fix-it", "skip_permissions": False},
     f"claude {FLAGS} {ASKS} --model claude-opus-5 --effort xhigh --worktree fix-it --resume {SID}"),
    (RESUME, {"mode": "tmux"}, {"session_id": None}, f"claude {FLAGS} {FREE} --model claude-opus-5"),
    # A copy of a conversation up to one message
    (DIVERGE, {}, {}, f"claude {FLAGS} {FREE} --model claude-opus-5 --resume NEW"),
    (DIVERGE, {}, {"effort": "xhigh", "worktree": "fix-it", "skip_permissions": False},
     f"claude {FLAGS} {ASKS} --model claude-opus-5 --effort xhigh --worktree fix-it --resume NEW"),
    # A session of a terminal moves to tmux
    (CONVERT, {}, {}, f"claude {FLAGS} {FREE} --model claude-opus-4-8 --resume {SID}"),
    (CONVERT, {}, {"transcript": False}, f"claude --session-id {SID} {FLAGS} {FREE} --model claude-opus-4-8"),
])
async def test_command(client, db_session, project, launches, monkeypatch, url, body, row, command):
    monkeypatch.setattr("routers.agents.CC_MODEL", "claude-opus-4-7")
    row = dict(row)
    if row.pop("transcript", True):
        _transcript(project)
    if url in (RESUME, DIVERGE):
        db_session.add(Agent(**{"id": "aaaa11112222", "project": "app", "name": "a", "model": "claude-opus-5",
                                "status": AgentStatus.STOPPED, "session_id": SID, **row}))
        db_session.flush()
        db_session.add(Message(id="msg1", agent_id="aaaa11112222", role=MessageRole.AGENT, content="Hello", jsonl_uuid=LINE))
    if "tasks" in url:
        db_session.add(Task(**{"id": "task1", "title": "t", "project_name": "app", "status": TaskStatus.INBOX,
                               "use_worktree": False, **row}))
    db_session.commit()
    if url.startswith("/api/agents") and url not in (RESUME, DIVERGE):
        body = {"project": "app", "prompt": "Fix it", **body}

    answer = await client.post(url, json=body)

    assert answer.status_code in (200, 201), answer.text
    launched = launches.commands[0].replace(shlex.quote(route_helpers._approval_settings()), "APPROVE")
    assert len(launches.commands) == 1
    new_id = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
    assert new_id.sub(lambda found: SID if found[0] == SID else "NEW", launched) == command


def _approve_hook():
    """The one hook that an agent gets on its command line if it isn't on Auto."""
    words = shlex.split(route_helpers.claude_command(model=None, skip_permissions=False))
    settings = json.loads(words[words.index("--settings") + 1])
    [group] = settings["hooks"].pop("PreToolUse")
    assert settings == {"hooks": {}} and set(group) == {"hooks"}  # for every tool
    [hook] = group["hooks"]
    return hook


def _run(hook, call):
    """As Claude Code does."""
    return subprocess.run(hook["command"], shell=True, input=json.dumps(call), capture_output=True, text=True).returncode


def test_a_step_that_needs_no_approval_does_not_wait():
    assert [_run(_approve_hook(), {"tool_name": tool}) for tool in ("Read", "AskUserQuestion")] == [0, 0]


def test_the_step_does_not_run_if_its_hook_cannot(monkeypatch):
    """Claude Code goes on after every exit code but 2."""
    assert _run(_approve_hook(), None) == 2
    monkeypatch.setattr("outside_changes.HOOK", "/gone/pretooluse-safety.py")
    assert _run(_approve_hook(), {"tool_name": "Read"}) == 2


def test_both_hooks_ask_at_the_same_address():
    addresses = [hook.get("url") for group in _agent_hooks()["PreToolUse"] for hook in group["hooks"]]
    assert shlex.split(_approve_hook()["command"])[2] in addresses
    assert _approve_hook()["timeout"] == 86400


def test_no_two_agents_share_a_tmux_session(db_session, project, monkeypatch):
    """The session is named after the first 8 characters of the agent's id."""
    from routers.agents import _allocate_agent_id
    db_session.add(Agent(id="aaaa11112222", project="app", name="a"))
    db_session.commit()
    ids = iter(["aaaa11112222", "aaaa1111bbbb", "cccc11112222"])
    monkeypatch.setattr("secrets.token_hex", lambda size: next(ids))
    assert _allocate_agent_id(db_session) == "cccc11112222"
