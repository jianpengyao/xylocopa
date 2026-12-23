"""Changes to JSON settings that Xylocopa shares with Claude Code and the user."""

import json
import logging
import os
import threading
import time
from typing import Callable

logger = logging.getLogger("orchestrator.settings_file")


def update_json(path: str, change: Callable[[dict], object], attempts: int = 1) -> bool:
    """Let `change` edit the JSON object in the file at `path`, and save it if it returns true.

    Claude Code and the agents read these files at any time, so the new file
    replaces the old one whole. A file that can't be read, or that isn't built
    as expected, stays as it is. Returns whether the file was written.
    """
    path = os.path.realpath(path)
    for attempt in range(attempts):
        try:
            data, mode = {}, None
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
                    mode = os.fstat(f.fileno()).st_mode & 0o777
            if not change(data):
                return False
            replace_file(path, json.dumps(data, indent=2) + "\n", mode)
            logger.info("Updated %s", path)
            return True
        except (ValueError, TypeError, AttributeError, OSError) as e:
            logger.warning("Could not update %s: %s", path, e)
            if attempt + 1 < attempts:
                time.sleep(0.1)
    return False


def replace_file(path: str, content: str, mode: int | None = None):
    """Write a new file and put it in place of the old one, which stays if that fails."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temp = f"{path}.{os.getpid()}-{threading.get_ident()}.tmp"
    try:
        with open(temp, "w", encoding="utf-8",
                  opener=lambda p, flags: os.open(p, flags, 0o666 if mode is None else mode)) as f:
            f.write(content)
        if mode is not None:
            os.chmod(temp, mode)  # os.open applied the umask
        os.replace(temp, path)
    except OSError:
        if os.path.exists(temp):
            os.unlink(temp)
        raise
