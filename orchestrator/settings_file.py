"""Changes to JSON settings that Xylocopa shares with Claude Code and the user."""

import errno
import json
import logging
import os
import threading
import time
from typing import Callable

import config

logger = logging.getLogger("orchestrator.settings_file")


def update_claude_settings(change: Callable[[dict], object]) -> bool:
    """The user's settings of Claude Code. Without our hook in them no agent
    starts, so they are written also if the file is read-only."""
    return update_json(os.path.join(config.CLAUDE_HOME, "settings.json"), change, read_only_too=True)


# The folder is read-only, or the file is mounted by itself (Docker).
_CANT_REPLACE = (errno.EACCES, errno.EPERM, errno.EROFS, errno.EBUSY)


def update_json(path: str, change: Callable[[dict], object], attempts: int = 1,
                read_only_too: bool = False) -> bool:
    """Let `change` edit the JSON object in the file at `path`, and save it if it returns true.

    Claude Code and the agents read these files at any time, so the new file
    replaces the old one whole. A file that can't be read, that isn't built as
    expected, or that the user made read-only, stays as it is. Returns whether
    the file was written.
    """
    target = os.path.realpath(path)
    if os.access(os.path.dirname(target), os.W_OK):
        path = target  # a link stays a link, unless it leads into a read-only folder
    for attempt in range(attempts):
        try:
            data, mode = {}, None
            if os.path.exists(path):
                with open(path, encoding="utf-8-sig") as f:
                    data = json.loads(f.read().strip() or "{}")
                    mode = os.fstat(f.fileno()).st_mode & 0o777
            if not change(data):
                return False
            if mode is not None and not mode & 0o200:
                if not read_only_too:
                    logger.warning("%s is read-only, not updated", path)
                    return False
                mode |= 0o200
            content = json.dumps(data, indent=2) + "\n"
            try:
                replace_file(path, content, mode)
            except OSError as e:
                if e.errno not in _CANT_REPLACE or not os.access(path, os.W_OK):
                    raise
                with open(path, "w", encoding="utf-8") as f:
                    f.write(content)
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
