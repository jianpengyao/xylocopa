"""Approval requests of supervised agents: every answer of the PreToolUse
permission hook must be one Claude Code accepts.

Claude Code drops a hookSpecificOutput without hookEventName and goes on; the
PermissionRequest hook then allows the call. An unanswered request (timeout)
used to run the command that way.
"""

import asyncio

import pytest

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


async def _ask():
    _status, _headers, reply = await call("POST", "/api/hooks/agent-permission", ip="127.0.0.1", json={
        "hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "make deploy"}})
    return reply["hookSpecificOutput"]


@pytest.mark.anyio
async def test_unanswered_request_is_denied(manager, monkeypatch):
    monkeypatch.setenv("XY_PERMISSION_TIMEOUT", "0")
    assert await _ask() == {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                            "permissionDecisionReason": "Permission request timed out"}


@pytest.mark.anyio
@pytest.mark.parametrize("decision", ["allow", "deny"])
async def test_answered_request(manager, monkeypatch, decision):
    monkeypatch.setenv("XY_PERMISSION_TIMEOUT", "20")
    asked = asyncio.create_task(_ask())
    while not manager.get_pending(AGENT_ID):
        await asyncio.sleep(0.01)
    manager.respond(manager.get_pending(AGENT_ID)[0]["request_id"], decision)
    reply = await asked
    assert (reply["hookEventName"], reply["permissionDecision"]) == ("PreToolUse", decision)
