"""git can take long, with a large folder or a slow disk. The server answers meanwhile."""

import subprocess
import time

import pytest

from git_manager import GitManager
from main import app
from tests.test_project_lifecycle import longest_pause  # noqa: F401
from tests.test_task_worktree import add, repo, worktree  # noqa: F401


@pytest.mark.anyio
@pytest.mark.parametrize("method, path, command", [
    ("POST", "/api/v2/tasks/t1/cancel", ["worktree", "remove"]),
    ("GET", "/api/projects/app/worktrees", ["worktree", "list"]),
    ("GET", "/api/git/app/worktrees", ["worktree", "list"]),
    ("POST", "/api/git/app/merge/worktree-feat", ["merge", "worktree-feat"]),
])
async def test_other_requests_go_on(client, repo, worktree, add, longest_pause, monkeypatch, method, path, command):
    add("t1", "a1")
    monkeypatch.setattr(app.state, "git_manager", GitManager(), raising=False)
    run = subprocess.run

    def slow(args, **kw):
        if args[1:3] == command:
            time.sleep(2)
        return run(args, **kw)

    monkeypatch.setattr(subprocess, "run", slow)
    answer = await client.request(method, path)
    assert answer.status_code == 200, answer.text
    assert longest_pause() < 1.5
