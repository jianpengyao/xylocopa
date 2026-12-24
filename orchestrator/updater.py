"""Starts tools/update.py, which installs new versions, and says if it is at work.

Only the standard library: main.py needs this before all its other imports.
"""

import fcntl
import json
import os
import subprocess
import sys
import time
import traceback

import brand


def _path(*parts: str) -> str:
    return os.path.join(brand.ROOT, *parts)


def _commit() -> str:
    try:
        asked = subprocess.run(["git", "rev-parse", "HEAD"], cwd=brand.ROOT, capture_output=True, text=True, timeout=5)
        return "" if asked.returncode else asked.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


RUNS = _commit()  # the code of this server. After a git pull by hand the folder has another one


def read(*parts: str) -> dict:
    """What it has written into a file. Nothing if there is none."""
    try:
        with open(_path(*parts), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def at_work() -> bool:
    """tools/update.py holds this lock as long as it runs."""
    try:
        with open(_path(".update", "lock")) as f:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return False
    except FileNotFoundError:
        return False
    except BlockingIOError:
        return True


def start(command: str, by: str, version: str = "") -> None:
    """tools/update.py must not be a child of this server: pm2 stops a process together with
    its children, and this one stops us."""
    options = ["--by", by, *(["--to", version] if version else []), *(["--from", RUNS] if RUNS else [])]
    # Not the python of .venv, which may be replaced. The packages there aren't needed.
    python = os.path.realpath(sys.executable)
    subprocess.run(["sh", "-c", '"$0" "$@" >/dev/null 2>&1 &', python, "-I", _path("tools", "update.py"), command, *options],
                   cwd=brand.ROOT, start_new_session=True, check=True)
    end = time.monotonic() + 3
    while not at_work() and time.monotonic() < end:
        time.sleep(0.05)


def arrived() -> None:
    """This version has been up for a while. If an update has just brought it, the database now has what the
    copy of before doesn't have, and tools/update.py keeps it, also if it was broken off right after the start."""
    if os.path.exists(_path(".update", "switch.json")):
        open(_path(".update", "before", "answered"), "a").close()


def mend() -> None:
    """After a power cut in the middle of an update: back to the version before. Not if that was tried
    to its end and didn't work, because it would stop this server again and again."""
    try:
        if os.path.exists(_path(".update", "switch.json")) and not at_work() and read("data", "update.json").get("state") == "working":
            print("The last update was broken off in the middle. Going back to the version before.", file=sys.stderr, flush=True)
            start("mend", "itself")
    except Exception:  # this version may work all the same
        traceback.print_exc()
