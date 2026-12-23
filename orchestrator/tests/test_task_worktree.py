"""Dropping a task removes the worktree that the task made, and no other one."""

import os
import shutil
import subprocess
import time
from datetime import datetime, timedelta, timezone

import pytest

from models import Agent, AgentStatus, Project, Task, TaskStatus


def git(cwd, *args):
    done = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@localhost", *args],
                          cwd=cwd, check=True, capture_output=True, text=True)
    return done.stdout


@pytest.fixture()
def repo(db_session, tmp_path):
    folder = tmp_path / "app"
    folder.mkdir()
    git(folder, "init", "-q")
    (folder / ".gitignore").write_text(".claude/\n*.log\n")
    git(folder, "add", "-A")
    git(folder, "commit", "-qm", "first")
    db_session.add(Project(name="app", display_name="app", path=str(folder)))
    db_session.commit()
    return folder


@pytest.fixture()
def worktree(repo):
    """The worktree "feat", as `claude --worktree feat` makes it."""
    git(repo, "worktree", "add", "-q", "-b", "worktree-feat", ".claude/worktrees/feat")
    return repo / ".claude" / "worktrees" / "feat"


@pytest.fixture()
def add(db_session):
    def add(task_id, agent=None, status=TaskStatus.EXECUTING, **task):
        """A task that was created a minute ago, and its agent in the worktree."""
        db_session.add(Task(id=task_id, title=task_id, project_name="app", status=status, worktree_name="feat",
                            created_at=datetime.now(timezone.utc) - timedelta(minutes=1),
                            branch_name="worktree-feat" if agent else None, **task))
        db_session.flush()
        if agent:
            db_session.add(Agent(id=agent, project="app", name=agent, status=AgentStatus.STOPPED,
                                 worktree="feat", task_id=task_id))
            db_session.flush()
            db_session.get(Task, task_id).agent_id = agent
        db_session.commit()
    return add


def branches(repo):
    return git(repo, "branch", "--list", "worktree-feat").strip(" *+\n")


async def drop(client, task_id):
    r = await client.post(f"/api/v2/tasks/{task_id}/cancel")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "CANCELLED"
    return r.json()["worktree_kept"]


@pytest.mark.anyio
async def test_own_worktree_goes_with_the_task(client, repo, worktree, add):
    add("t1", "a1")
    (worktree / "code.py").write_text("x = 1\n")
    git(worktree, "add", "-A")
    git(worktree, "commit", "-qm", "work")
    (worktree / "run.log").write_text("ignored by git")
    assert await drop(client, "t1") is None
    assert not worktree.exists() and not branches(repo)


@pytest.mark.anyio
async def test_worktree_of_another_agent_stays(client, repo, worktree, add):
    """A diverged agent works in the same worktree, and has a task of its own."""
    add("t1", "a1")
    add("t2", "a2")
    (worktree / "unsaved.py").write_text("x = 1\n")
    kept = await drop(client, "t2")
    assert (worktree / "unsaved.py").exists() and branches(repo)
    assert "other agents" in kept


@pytest.mark.anyio
async def test_task_that_never_ran_has_no_worktree(client, repo, worktree, add):
    add("t1", status=TaskStatus.INBOX)
    assert await drop(client, "t1") is None
    assert worktree.exists() and branches(repo)


@pytest.mark.anyio
async def test_uncommitted_work_stays(client, repo, worktree, add):
    add("t1", "a1")
    (worktree / "unsaved.py").write_text("x = 1\n")
    kept = await drop(client, "t1")
    assert (worktree / "unsaved.py").exists() and branches(repo)
    assert "feat" in kept and "modified or untracked files" in kept


@pytest.mark.anyio
@pytest.mark.parametrize("renamed", [False, True])
async def test_worktree_that_was_there_before_the_task_stays(client, repo, worktree, add, renamed):
    (worktree / "code.py").write_text("x = 1\n")
    git(worktree, "add", "-A")
    git(worktree, "commit", "-qm", "work of the user")
    an_hour_ago = time.time() - 3600
    os.utime(repo / ".git" / "worktrees" / "feat" / "commondir", (an_hour_ago, an_hour_ago))
    os.utime(worktree / ".git", (an_hour_ago, an_hour_ago))
    add("t1", "a1")
    if renamed:  # git writes the file .git in the worktree again
        assert (await client.put("/api/projects/app/rename", json={"new_name": "shop"})).status_code == 200
        repo = repo.parent / "shop"
        worktree = repo / ".claude" / "worktrees" / "feat"
        assert (worktree / ".git").stat().st_mtime > an_hour_ago + 60
    kept = await drop(client, "t1")
    assert (worktree / "code.py").exists() and branches(repo)
    assert "older than the task" in kept


@pytest.mark.anyio
@pytest.mark.parametrize("remove", [
    lambda repo, worktree: git(repo, "worktree", "remove", str(worktree)),
    lambda repo, worktree: shutil.rmtree(worktree),
], ids=["with git", "by hand"])
async def test_branch_goes_if_the_worktree_is_gone_already(client, repo, worktree, add, remove):
    add("t1", "a1")
    remove(repo, worktree)
    assert await drop(client, "t1") is None
    assert not branches(repo)
