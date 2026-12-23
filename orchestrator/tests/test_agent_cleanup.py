"""How an agent ends: as stopped or as failed. Both do the same steps, and each
caller chooses some of them."""

import asyncio
from unittest.mock import MagicMock

import pytest
from sqlalchemy.orm import sessionmaker

from agent_dispatcher import AgentDispatcher
from models import Agent, AgentStatus, Message, MessageRole, MessageStatus, Project, Task, TaskStatus
from permissions import PermissionManager
from worker_manager import WorkerManager

# What the defaults of both do.
ALL = {"tmux killed", "told the pages", "said why", "prompt failed", "sync ended", "request denied"}


@pytest.fixture()
def dispatcher(db_engine, monkeypatch):
    session = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr("agent_dispatcher.SessionLocal", session)
    monkeypatch.setattr("database.SessionLocal", session)
    monkeypatch.setattr("main.app.state.permission_manager", PermissionManager(), raising=False)
    d = AgentDispatcher(MagicMock(spec=WorkerManager))
    d.events = []
    monkeypatch.setattr(d, "_emit", lambda message: (d.events.append(message.__name__), message.close()))
    return d


def _agent(db, launches, tmp_path, agent_id, **fields):
    """An agent at work, in its tmux session."""
    agent = Agent(id=agent_id, project="app", name="a", status=AgentStatus.EXECUTING, session_id=f"sid-{agent_id}",
                  tmux_pane=launches._create(f"td-{agent_id[:8]}", str(tmp_path), "claude"), **fields)
    db.add(agent)
    db.flush()
    db.add(Message(agent_id=agent_id, role=MessageRole.USER, content="Fix it", status=MessageStatus.EXECUTING))
    db.commit()
    return agent


@pytest.fixture()
def agent(db_session, tmp_path, launches, dispatcher):
    import main
    db_session.add(Project(name="app", display_name="App", path=str(tmp_path)))
    task = Task(id="task1", title="Tables", project_name="app", status=TaskStatus.EXECUTING)
    db_session.add(task)
    db_session.flush()
    agent = _agent(db_session, launches, tmp_path, "aaaa11112222", task_id="task1")
    task.agent_id = agent.id
    db_session.commit()
    agent.request = main.app.state.permission_manager.create_request(agent.id, "Bash", {"command": "make"}, "make")
    dispatcher._generating_agents.add(agent.id)
    return agent


def _done(db, dispatcher, launches, agent, sync) -> set:
    """What happened to the agent."""
    prompt, = db.query(Message).filter(Message.agent_id == agent.id, Message.role == MessageRole.USER)
    reasons = [m.content for m in db.query(Message).filter(
        Message.agent_id == agent.id, Message.role == MessageRole.SYSTEM)]
    assert reasons in ([], ["It broke"])
    done = {
        "tmux killed": f"td-{agent.id[:8]}" not in launches.sessions(),
        "told the pages": "emit_agent_update" in dispatcher.events,
        "said why": bool(reasons),
        "prompt failed": prompt.status == MessageStatus.FAILED,
        "sync ended": sync.cancelled(),
        "request denied": agent.request.decision == "deny",
    }
    return {name for name, happened in done.items() if happened}


@pytest.mark.anyio
@pytest.mark.parametrize("end, options, done, task", [
    ("stop", {}, ALL - {"prompt failed"}, TaskStatus.COMPLETE),
    ("stop", {"kill_tmux": False}, ALL - {"tmux killed", "prompt failed"}, TaskStatus.COMPLETE),
    ("stop", {"emit": False}, ALL - {"told the pages", "prompt failed"}, TaskStatus.COMPLETE),
    ("stop", {"add_message": False}, ALL - {"said why", "prompt failed"}, TaskStatus.COMPLETE),
    ("stop", {"fail_executing": True}, ALL, TaskStatus.COMPLETE),
    ("stop", {"cancel_tasks": False}, ALL - {"sync ended", "request denied", "prompt failed"}, TaskStatus.COMPLETE),
    ("stop", {"skip_task_transition": True}, ALL - {"prompt failed"}, TaskStatus.EXECUTING),
    ("error", {}, ALL - {"tmux killed"}, TaskStatus.FAILED),
    ("error", {"kill_tmux": True}, ALL, TaskStatus.FAILED),
    ("error", {"emit": False}, ALL - {"told the pages", "tmux killed"}, TaskStatus.FAILED),
    ("error", {"add_message": False}, ALL - {"said why", "tmux killed"}, TaskStatus.FAILED),
    ("error", {"fail_executing": False}, ALL - {"prompt failed", "tmux killed"}, TaskStatus.FAILED),
    # The sync broke, but Claude goes on: the user can still answer its card.
    ("error", {"cancel_tasks": False}, ALL - {"sync ended", "request denied", "tmux killed"}, TaskStatus.FAILED),
])
async def test_what_each_way_to_end_does(db_session, dispatcher, launches, agent, end, options, done, task):
    sync = dispatcher._sync_tasks[agent.id] = asyncio.ensure_future(asyncio.sleep(100))
    cleanup = getattr(dispatcher, f"{end}_agent_cleanup")

    assert cleanup(db_session, agent, "It broke", **options) is True
    assert db_session.in_transaction()  # the caller commits
    db_session.commit()
    await asyncio.gather(sync, return_exceptions=True) if sync.cancelling() else None

    assert _done(db_session, dispatcher, launches, agent, sync) == done
    assert agent.status == (AgentStatus.STOPPED if end == "stop" else AgentStatus.ERROR)
    assert agent.tmux_pane is None
    assert db_session.get(Task, "task1").status == task
    assert agent.id not in dispatcher._generating_agents
    sync.cancel()

    # It has ended once.
    messages = db_session.query(Message).count()
    assert dispatcher.stop_agent_cleanup(db_session, agent, "Again") is False
    assert dispatcher.error_agent_cleanup(db_session, agent, "Again") is False
    db_session.commit()
    assert db_session.query(Message).count() == messages


@pytest.mark.anyio
@pytest.mark.parametrize("cascade", [True, False])
async def test_subagents_end_with_their_agent(db_session, dispatcher, launches, agent, tmp_path, cascade):
    sub = _agent(db_session, launches, tmp_path, "bbbb11112222", parent_id=agent.id, is_subagent=True)
    dispatcher.stop_agent_cleanup(db_session, agent, "It broke", fail_executing=True, fail_reason="Agent stopped by user",
                                  cascade_subagents=cascade)
    db_session.commit()
    assert sub.status == (AgentStatus.STOPPED if cascade else AgentStatus.EXECUTING)
    prompts = db_session.query(Message).filter(Message.role == MessageRole.USER).order_by(Message.agent_id)
    assert [m.error_message for m in prompts] == ["Agent stopped by user", "Agent stopped by user" if cascade else None]
    assert db_session.query(Message).filter(Message.role == MessageRole.SYSTEM).count() == 1


@pytest.mark.anyio
@pytest.mark.parametrize("end", ["stop", "error"])
async def test_the_end_of_an_old_agent_leaves_the_task_of_a_newer_one(db_session, dispatcher, agent, end):
    """The task was started again, and the agent of the first try ends later."""
    db_session.add(Agent(id="cccc11112222", project="app", name="b", status=AgentStatus.EXECUTING, task_id="task1"))
    db_session.flush()
    db_session.get(Task, "task1").agent_id = "cccc11112222"
    db_session.commit()
    getattr(dispatcher, f"{end}_agent_cleanup")(db_session, agent, "It broke")
    db_session.commit()
    assert db_session.get(Task, "task1").status == TaskStatus.EXECUTING
