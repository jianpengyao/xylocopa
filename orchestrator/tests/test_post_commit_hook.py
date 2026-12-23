"""tools/git-hooks/post-commit: a commit that changes the page builds it again."""

import os
import subprocess
import time

import pytest

HOOK = os.path.join(os.path.dirname(__file__), "..", "..", "tools", "git-hooks", "post-commit")


@pytest.mark.parametrize("file, builds", [
    ("frontend/src/a.js", True), ("brand.json", True),
    ("frontend/dist/index.html", False), ("docs/brand.json", False), ("README.md", False),
])
def test_what_builds_the_page(tmp_path, monkeypatch, file, builds):
    for name in [name for name in os.environ if name.startswith("GIT_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    git = ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@localhost"]
    subprocess.run([*git, "init", "-q"], check=True)
    os.symlink(os.path.abspath(HOOK), tmp_path / ".git" / "hooks" / "post-commit")
    run = tmp_path / "run.sh"
    run.write_text('#!/bin/sh\necho "$*" > "$(dirname "$0")/called"\n')
    run.chmod(0o755)
    (tmp_path / file).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / file).write_text("x")
    subprocess.run([*git, "add", file], check=True)
    done = subprocess.run([*git, "commit", "-q", "-m", "x"], check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    assert ("rebuild triggered" in done.stdout) is builds
    end = time.monotonic() + 10
    while builds and not (tmp_path / "called").exists() and time.monotonic() < end:
        time.sleep(0.05)
    assert (tmp_path / "called").exists() is builds
