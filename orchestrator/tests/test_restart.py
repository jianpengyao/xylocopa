"""A restart from the web UI (POST /api/system/restart) reaches every process."""

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

import brand
from routers import system


@pytest.fixture
def pm2(tmp_path, monkeypatch):
    """A stand-in that writes down how it was called, and by which process."""
    script = tmp_path / "pm2"
    script.write_text(f"""#!/bin/sh
parent=$(ps -o ppid= -p $PPID)
echo "$parent $*" >> {tmp_path}/called
""")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    run = subprocess.run
    # Neither the import check nor the build of the frontend.
    monkeypatch.setattr(subprocess, "run", lambda argv, **options: run(argv, **options) if argv[0] == "sh"
                        else subprocess.CompletedProcess(argv, 0, "", ""))
    return tmp_path / "called"


@pytest.mark.anyio
async def test_restart_outlives_the_backend(pm2):
    """pm2 stops the backend together with its children, so the command that
    restarts all of them can't be one."""
    assert await system.system_restart() == {"status": "restarting"}
    end = time.monotonic() + 10
    while (not pm2.exists() or pm2.read_text().count("\n") < 3) and time.monotonic() < end:
        time.sleep(0.05)
    calls = [line.split(maxsplit=1) for line in pm2.read_text().splitlines()]
    verbs = [arguments for _parent, arguments in calls]
    assert verbs[0] == "delete tidier-remote-mcp" and verbs[2] == "save"  # off is off, also after a boot
    assert verbs[1].startswith("restart /") and verbs[1].endswith("/ecosystem.config.cjs --update-env")
    assert str(os.getpid()) not in {parent for parent, _arguments in calls}


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_look_at_the_page_before_it(pm2, tmp_path):
    """The backend has the number of pm2's channel in its environment, but its
    commands don't have the channel. node ends with an error then."""
    app = tmp_path / "app"
    (app / "frontend" / "dist").mkdir(parents=True)
    for name in ("run.sh", "brand.json", ".env.example"):
        shutil.copy(Path(brand.ROOT, name), app)
    (app / "frontend" / "dist" / "index.html").touch()
    done = subprocess.run(["sh", "-c", 'exec "$0" build-frontend-if-stale 3>&-', str(app / "run.sh")], capture_output=True, text=True,
                          env={**os.environ, "NODE_CHANNEL_FD": "3", "NODE_CHANNEL_SERIALIZATION_MODE": "json"})
    assert (done.returncode, done.stderr) == (0, "")
