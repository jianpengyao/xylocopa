"""Approval requests of supervised agents: every answer of the PreToolUse
permission hook must be one Claude Code accepts.

Claude Code drops a hookSpecificOutput without hookEventName and goes on by its
own rules, as it does after an error or an empty reply. An unanswered request
(timeout) used to run the command that way.
"""

import asyncio

import pytest
from sqlalchemy.exc import OperationalError

import brand
import database
import main
from models import Agent, AgentMode, AgentStatus, Project
from permissions import PermissionManager
from tests.auth_helpers import call, make_auth_db

AGENT_ID = "supervised0001"


@pytest.fixture
def manager(tmp_path, monkeypatch):
    Session, _engine = make_auth_db(tmp_path)
    monkeypatch.setattr(database, "SessionLocal", Session)
    monkeypatch.setattr("routers.hooks.SessionLocal", Session)
    monkeypatch.setattr("routers.hooks._resolve_agent_for_hook", lambda request, body: AGENT_ID)
    monkeypatch.setattr("routers.hooks._is_subprocess_session", lambda *a: False)
    monkeypatch.setattr("display_writer.flush_agent", lambda *a, **k: None)
    monkeypatch.setattr("display_writer.update_after_metadata_change", lambda *a, **k: None)
    monkeypatch.setattr("notify.notify", lambda *a, **k: None)
    db = Session()
    db.add(Project(name="p", display_name="p", path=str(tmp_path)))
    db.commit()
    db.add(Agent(id=AGENT_ID, project="p", name="a", mode=AgentMode.AUTO,
                 status=AgentStatus.EXECUTING, skip_permissions=False))
    db.commit()
    db.close()
    pm = PermissionManager()
    monkeypatch.setattr(main.app.state, "permission_manager", pm, raising=False)
    monkeypatch.setattr(main.app.state, "agent_dispatcher", None, raising=False)
    return pm


CALL = {"tool_name": "Bash", "tool_input": {"command": "make deploy"}, "tool_use_id": "toolu_1"}


async def _hook(name, event, agent_header=AGENT_ID, pane="", **body):
    _status, _headers, reply = await call("POST", f"/api/hooks/{name}", ip="127.0.0.1",
                                          headers=[("x-agent-id", agent_header), ("x-tmux-pane", pane)],
                                          json={"hook_event_name": event, **CALL, **body})
    return reply


async def _ask(**body):
    return (await _hook("agent-permission", "PreToolUse", **body))["hookSpecificOutput"]


async def _claude_code_asks(**body):
    """What Claude Code does with a call that no PreToolUse hook has decided."""
    reply = await _hook("agent-permission-request", "PermissionRequest", **body)
    return reply["hookSpecificOutput"]["decision"]


async def _answer(manager, asked, decision):
    while not manager.get_pending(AGENT_ID):
        assert not asked.done(), asked.result()
        await asyncio.sleep(0.01)
    manager.respond(manager.get_pending(AGENT_ID)[0]["request_id"], decision)
    return await asked


@pytest.mark.anyio
async def test_unanswered_request_is_denied(manager, monkeypatch):
    monkeypatch.setenv("TIDIER_PERMISSION_TIMEOUT", "0")
    assert await _ask() == {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                            "permissionDecisionReason": "Permission request timed out"}


@pytest.mark.anyio
@pytest.mark.parametrize("decision", ["allow", "deny"])
async def test_answered_request(manager, monkeypatch, decision):
    monkeypatch.setenv("TIDIER_PERMISSION_TIMEOUT", "20")
    reply = await _answer(manager, asyncio.create_task(_ask()), decision)
    assert (reply["hookEventName"], reply["permissionDecision"]) == ("PreToolUse", decision)


@pytest.fixture(params=["finding the agent", "reading the agent"])
def locked_database(manager, monkeypatch, request):
    def _locked(*args):
        raise OperationalError("SELECT", {}, Exception("database is locked"))
    target = "routers.hooks._resolve_agent_for_hook" if request.param == "finding the agent" else "database.SessionLocal"
    monkeypatch.setattr(target, _locked)


@pytest.mark.anyio
async def test_locked_database_does_not_let_the_call_run(locked_database):
    reply = await _ask()
    assert reply["permissionDecision"] == "deny"
    assert "try again" in reply["permissionDecisionReason"]


@pytest.mark.anyio
async def test_locked_database_does_not_stop_others(locked_database):
    """Agents that may do everything, and the user's own sessions in the project."""
    assert await _hook("agent-permission", "PreToolUse", permission_mode="bypassPermissions") == {}
    assert await _hook("agent-permission", "PreToolUse", agent_header="") == {}


@pytest.mark.anyio
@pytest.mark.parametrize("session, asks", [
    *((f"{b.prefix}0a1b2c3d", True) for b in brand.OWN), ("work", False), (None, False)])
async def test_locked_database_and_an_agent_from_before_the_move(locked_database, monkeypatch, session, asks):
    """Its hooks don't name it any more. The name of its tmux session still says that it is one."""
    monkeypatch.setattr("route_helpers.tmux_session_of_pane", lambda pane: session if pane == "%3" else None)
    reply = await _hook("agent-permission", "PreToolUse", agent_header="", pane="%3")
    assert (reply != {} and reply["hookSpecificOutput"]["permissionDecision"] == "deny") is asks


@pytest.mark.anyio
async def test_claude_codes_own_question_is_answered_once_the_user_has_agreed(manager, monkeypatch):
    monkeypatch.setenv("TIDIER_PERMISSION_TIMEOUT", "20")
    await _answer(manager, asyncio.create_task(_ask()), "allow")
    assert await _claude_code_asks(tool_use_id=None) == {"behavior": "allow"}
    assert manager.get_pending(AGENT_ID) == []


@pytest.mark.anyio
@pytest.mark.parametrize("decision, answer", [
    ("allow", {"behavior": "allow"}), ("deny", {"behavior": "deny", "message": "Denied by user"}),
])
async def test_claude_codes_own_question_goes_to_the_user(manager, monkeypatch, decision, answer):
    """The permission hook did not get through, or the call it allowed has ended."""
    monkeypatch.setenv("TIDIER_PERMISSION_TIMEOUT", "20")
    asked = asyncio.create_task(_claude_code_asks())
    assert await _answer(manager, asked, decision) == answer

    await _answer(manager, asyncio.create_task(_ask()), "allow")
    await _hook("agent-tool-activity", "PostToolUse")
    asked = asyncio.create_task(_claude_code_asks())
    assert await _answer(manager, asked, decision) == answer


@pytest.mark.anyio
async def test_claude_codes_own_question_about_a_harmless_tool(manager):
    manager.add_always_allow(AGENT_ID, "Edit")
    for tool in ("Read", "Edit"):
        assert await _claude_code_asks(tool_name=tool) == {"behavior": "allow"}


@pytest.mark.anyio
async def test_claude_codes_own_question_of_an_agent_that_may_do_everything(manager):
    db = database.SessionLocal()
    db.get(Agent, AGENT_ID).skip_permissions = True
    db.commit()
    db.close()
    assert await _claude_code_asks() == {"behavior": "allow"}
