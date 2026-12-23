"""An agent does not go on in a session that belongs to somebody else."""

import os

import pytest

import database
from agent_dispatcher import _resolve_session_jsonl, _write_session_owner
from models import Agent, AgentMode, AgentStatus, Message, MessageRole
from route_helpers import find_session_signal
from tests.background import until
from tests.test_session_rotation import NEW, OLD, _hook, _stop, _switch, _text, _user, world  # noqa: F401 — fixture


@pytest.mark.anyio
@pytest.mark.parametrize("owner", ["another agent", "system"])
async def test_a_session_of_somebody_else_is_not_taken_over(world, owner):
    """The user picks with /resume what another agent said, or a program that
    Xylocopa started to write a summary reports its session."""
    await world.start()
    world.write(NEW, _user("u2", "other work", 10), _text("a2", "Other answer.", 11), _stop("s2", 12))
    if owner == "system":
        _write_session_owner(os.path.dirname(_resolve_session_jsonl(NEW, world.path, world.wt)), NEW, "system")
    else:
        with database.SessionLocal() as db:
            db.add(Agent(id="bbbb11112222", project="p", name="b", mode=AgentMode.AUTO, status=AgentStatus.STOPPED,
                         session_id=NEW, worktree=world.wt))
            db.commit()
    await _switch("resume")
    await _hook("agent-user-prompt", NEW)
    await _hook("agent-stop", NEW)
    agent = world.agent()
    assert (agent.session_id, agent.status) == (OLD, AgentStatus.IDLE)
    assert find_session_signal(world.id) is None

    world.write(OLD, _user("u3", "and this", 20), _text("a3", "Done, too.", 21), _stop("s3", 22))
    await _hook("agent-stop", OLD)
    await until(lambda: "Done, too." in world.chat())
    assert world.chat() == ["do it", "Done.", "and this", "Done, too."]
    with database.SessionLocal() as db:
        assert db.query(Message).filter(Message.agent_id != world.id, Message.role != MessageRole.SYSTEM).count() == 0
