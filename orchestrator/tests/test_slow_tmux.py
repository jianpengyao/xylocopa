"""A tmux that takes its time holds up what waits for it, not the whole server."""

import asyncio
import subprocess
import threading
from unittest.mock import MagicMock

import pytest
from sqlalchemy.orm import sessionmaker

import agent_dispatcher
from agent_dispatcher import AgentDispatcher
from models import Agent, AgentStatus, Project
from routers.agents import _launch_tmux_background
from worker_manager import WorkerManager


@pytest.fixture()
async def slow(db_engine, monkeypatch):
    """slow(name, answer) replaces a function by one that answers only after the
    server had time for something else. slow.held_up lists those it had none for."""
    monkeypatch.setattr("agent_dispatcher.SessionLocal", sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False))
    loop = asyncio.get_running_loop()
    held_up = []

    def replace(target, name, answer):
        def answer_later(*args, **kwargs):
            served = threading.Event()
            loop.call_soon_threadsafe(served.set)
            if not served.wait(1):
                held_up.append(name)
            return answer
        monkeypatch.setattr(target, name, answer_later)

    replace.held_up = held_up
    return replace


@pytest.mark.anyio
async def test_each_tick_asks_tmux_in_the_background(db_session, slow, monkeypatch):
    d = AgentDispatcher(MagicMock(spec=WorkerManager))
    monkeypatch.setattr(d, "_run_attention_jobs", lambda: asyncio.sleep(0))
    slow(subprocess, "run", MagicMock(returncode=0, stdout="%1 1 1 1\n"))

    await d._tick(db_session)

    assert slow.held_up == []
    assert d._pane_attached == {"%1": True}


@pytest.mark.anyio
async def test_a_launch_watches_its_pane_in_the_background(db_session, slow, tmp_path, monkeypatch):
    """It looks at the pane five times a second, for up to a minute."""
    d = AgentDispatcher(MagicMock(spec=WorkerManager))
    db_session.add(Project(name="app", display_name="App", path=str(tmp_path)))
    db_session.flush()
    db_session.add(Agent(id="aaaa11112222", project="app", name="a", status=AgentStatus.STARTING, tmux_pane="%1"))
    db_session.commit()
    slow(agent_dispatcher, "_build_tmux_claude_map", {"%1": {"is_orchestrator": False}})
    slow(agent_dispatcher, "capture_tmux_pane", "? for shortcuts")
    monkeypatch.setattr("routers.agents.subprocess.run", lambda *args, **kwargs: MagicMock(returncode=1))

    await _launch_tmux_background(d, "aaaa11112222", "%1", None, str(tmp_path))

    assert slow.held_up == []
