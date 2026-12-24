"""What takes long doesn't hold up the app: the server answers other requests meanwhile."""

import asyncio
import glob
import os
import shutil
import subprocess
import tempfile
import time

import pytest

import session_cache
from models import Agent, AgentMode, AgentStatus, Message, MessageRole, Project
from routers import system
from tests.test_project_lifecycle import home, longest_pause, register  # noqa: F401


@pytest.fixture()
def slow(monkeypatch):
    """Lets a function take a second, and counts how many run at once."""
    running, most = [0], [0]

    def slow(where, name, is_meant=lambda *args: True):
        real = getattr(where, name)

        def wrapper(*args, **kw):
            if not is_meant(*args):
                return real(*args, **kw)
            running[0] += 1
            most[0] = max(most[0], running[0])
            time.sleep(1)
            running[0] -= 1
            return real(*args, **kw)
        monkeypatch.setattr(where, name, wrapper)
    slow.most_at_once = lambda: most[0]
    return slow


@pytest.fixture()
def programs(monkeypatch, tmp_path):
    """mkcert, the look at the code and the build of the page do nothing, and nothing restarts."""
    def run(args, *_, **kw):
        return subprocess.CompletedProcess(args, 1 if args[0] == "openssl" else 0, "", "")
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kw: None)


@pytest.mark.anyio
@pytest.mark.parametrize("path, body, program", [
    ("/api/cert/regenerate", {"ips": ["100.64.0.10"], "dns": []}, "mkcert"),
    ("/api/system/restart", None, "build-frontend-if-stale"),
])
async def test_programs(client, programs, slow, longest_pause, path, body, program):
    slow(subprocess, "run", lambda args, *_: program in args)
    answers = await asyncio.gather(*(client.post(path, json=body) for _ in range(2)))
    assert [r.status_code for r in answers] == [200, 200], answers[0].text
    assert longest_pause() < 0.5
    assert slow.most_at_once() == 1


@pytest.mark.anyio
async def test_emptying_the_trash(client, home, slow, longest_pause):
    folder = home / "projects" / ".trash" / "app"
    folder.mkdir(parents=True)
    (folder / "data.bin").write_text("large")
    slow(shutil, "rmtree")
    deleted = asyncio.create_task(client.delete("/api/projects/trash/app"))
    await asyncio.sleep(0.2)
    restored = await client.post("/api/projects/trash/app/restore")  # not half of it
    assert ((await deleted).status_code, restored.status_code) == (200, 404)
    assert os.listdir(home / "projects") == [".trash"] and not folder.exists()
    assert longest_pause() < 0.5


@pytest.mark.anyio
async def test_deleting_a_project_with_many_messages(client, home, register, db_session, slow, longest_pause, monkeypatch, tmp_path_factory):
    tmp = tmp_path_factory.mktemp("logs")
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp))
    register("app")
    db_session.add(Project(name="other", display_name="other", path="/nowhere"))
    for project in ("app", "other"):
        agent = Agent(project=project, name="a", mode=AgentMode.AUTO, status=AgentStatus.STOPPED, session_id=f"s-{project}")
        db_session.add(agent)
        db_session.flush()
        db_session.add_all([Message(id=f"{project}_{i}", agent_id=agent.id, role=MessageRole.USER, content="hi") for i in range(3000)])
    db_session.commit()
    logs = ["claude-output-app_7.log", "claude-output-x1-app_2999.log", "claude-output-other_7.log", "claude-output-app_3000.log", "other.log"]
    for log in logs:
        (tmp / log).touch()
    looks, look = [], glob.glob
    monkeypatch.setattr(glob, "glob", lambda pattern, **kw: looks.append(pattern) or look(pattern, **kw))
    slow(session_cache, "evict_session")
    twice = await asyncio.gather(*(client.delete("/api/projects/app") for _ in range(2)))
    assert [r.status_code for r in twice] == [200, 404], twice[0].text
    assert "files moved to .trash/app" in twice[0].json()["detail"]
    assert sorted(os.listdir(tmp)) == sorted(logs[2:])
    assert len([p for p in looks if "claude-output" in p]) == 1
    assert db_session.query(Message).count() == 3000
    assert longest_pause() < 0.5


@pytest.mark.anyio
async def test_deleting_all_backups(client, slow, longest_pause, monkeypatch, tmp_path):
    (tmp_path / "backup_20260101_000000").mkdir()
    monkeypatch.setattr(system, "BACKUP_DIR", str(tmp_path))
    slow(shutil, "rmtree")
    assert (await client.delete("/api/system/backup")).json()["deleted"] == 1
    assert os.listdir(tmp_path) == []
    assert longest_pause() < 0.5
