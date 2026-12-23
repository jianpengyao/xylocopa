"""Asking whether the claude CLI is there must not stop the server."""

import asyncio
import threading

import pytest

import worker_manager
from tests.background import until
from worker_manager import WorkerManager


@pytest.fixture()
def manager(monkeypatch):
    monkeypatch.setattr(WorkerManager, "_verify_claude", lambda self: None)
    return WorkerManager()


@pytest.mark.anyio
async def test_health_neither_stops_the_server_nor_starts_many_processes(client, manager, monkeypatch):
    """/api/health needs no login, and each request held everything up."""
    import main
    asked, go_on = [], threading.Event()

    def ping():
        asked.append(1)
        return go_on.wait(3)  # False if the event loop can't let it go on

    monkeypatch.setattr(manager, "ping", ping)
    monkeypatch.setattr(main.app.state, "worker_manager", manager, raising=False)

    requests = asyncio.gather(*(client.get("/api/health") for _ in range(10)))
    await until(lambda: asked)
    go_on.set()

    assert [answer.json()["claude_cli"] for answer in await requests] == ["ok"] * 10
    assert len(asked) == 1


@pytest.mark.anyio
async def test_a_good_answer_holds_longer_than_a_bad_one(manager, monkeypatch):
    now, works = 0, False
    monkeypatch.setattr(worker_manager, "time", type("Clock", (), {"monotonic": lambda: now}))
    monkeypatch.setattr(manager, "ping", lambda: works)
    assert not await manager.claude_answers()

    now, works = 6, True
    assert await manager.claude_answers()
    now, works = 60, False
    assert await manager.claude_answers()
    now = 70
    assert not await manager.claude_answers()
