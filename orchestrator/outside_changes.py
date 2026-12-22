"""Changes in XY_SAFETY_ASK_DIRS: directories outside an agent's project in which
the user confirms each edit and each `rm -rf`, on a card that shows the change.

The safety hook (hooks/pretooluse-safety.py) finds such a change, asks Xylocopa
(routers/hooks.py, hook_agent_outside_change) and waits. It blocks the call
unless the answer is "allow". After the call, PostToolUse writes into the card
what became of it.

What was allowed is kept in memory only: after a restart the user is asked again.
"""

import difflib
import functools
import glob
import importlib.util
import os
import time
from dataclasses import dataclass, field

import env_file
from config import PORT

_HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hooks", "pretooluse-safety.py")
_ASK_DIRS_KEY = "XY_SAFETY_ASK_DIRS"
EDITS = ("Edit", "Write", "MultiEdit")

# Tells the hook that it may ask, and where. Its entry needs a long timeout.
HOOK_ARGUMENTS = f" --ask http://localhost:{PORT}/api/hooks/agent-outside-change"

# A card holds a short review, not the whole change.
_MAX_TEXT = 1_000_000      # characters of a file that is compared
_MAX_COMPARED = 6_000      # changed lines beyond which old and new aren't matched up
_MAX_FILE_LINES = 80       # diff lines shown per file
_MAX_CARD_LINES = 400      # and per card
_MAX_LINE = 300
_MAX_TARGETS = 10
_MAX_COMMAND = 10_000
_COUNT_SECONDS = 1.5       # for counting what a delete would remove


@functools.lru_cache(maxsize=None)
def _rules():
    spec = importlib.util.spec_from_file_location("pretooluse_safety", _HOOK)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def from_hook(changes: list) -> list:
    return [_rules().Change(*change) for change in changes]


def hook_asks(tool_name: str, tool_input: dict, cwd: str, root: str) -> bool:
    """Whether the safety hook has the user confirm this call of an agent that
    works in `root`."""
    if tool_name not in (*EDITS, "Bash") or not env_file.read_key(env_file.ENV_PATH, _ASK_DIRS_KEY):
        return False
    asked = []
    return not _rules().problem_with(tool_name, tool_input, cwd, asked, root) and bool(asked)


# ---------------------------------------------------------------------------
# What the user has allowed
# ---------------------------------------------------------------------------

@dataclass
class FolderGrant:
    """The user's "Allow all edits in this folder". Its card lists the edits."""
    folder: str
    request_id: str
    before: dict = field(default_factory=dict)   # path -> text before the agent's first edit
    changed: dict = field(default_factory=dict)  # path -> its entry on the card

    def remember_before(self, path: str):
        if path not in self.before:
            self.before[path] = _read(path)

    def note_edit(self, path: str):
        """After an edit: all edits of this file so far as one diff."""
        before, comparable = self.before.get(path, ("", False))
        after, readable = _read(path)
        entry = _entry(path, before, after or "", new=before is None) if comparable and readable else _no_diff(path)
        entry["edits"] = self.changed.pop(path, {}).get("edits", 0) + 1
        self.changed[path] = entry

    def listed(self) -> list:
        """The changed files for the card, the latest first. The diffs of older
        ones are left out when it gets too long."""
        entries, lines = [], 0
        for entry in reversed(list(self.changed.values())):
            lines += len(entry["diff"])
            entries.append(entry if lines <= _MAX_CARD_LINES
                           else {**entry, "diff": [], "cut": entry["cut"] + len(entry["diff"])})
        return entries


class Allowed:
    def __init__(self):
        self._calls: set[tuple[str, str]] = set()        # (agent, tool_use_id), while the call runs
        self._grants: dict[str, list[FolderGrant]] = {}  # agent -> its folders

    def active(self, agent_id: str) -> bool:
        return agent_id in self._grants or any(agent == agent_id for agent, _ in self._calls)

    def add_call(self, agent_id: str, tool_use_id: str):
        self._calls.add((agent_id, tool_use_id))

    def end_call(self, agent_id: str, tool_use_id: str) -> bool:
        """Whether this call, which is over now, was one the user had allowed."""
        allowed = (agent_id, tool_use_id) in self._calls
        self._calls.discard((agent_id, tool_use_id))
        return allowed

    def add_folder(self, agent_id: str, folder: str, request_id: str):
        self._grants.setdefault(agent_id, []).append(FolderGrant(folder, request_id))

    def folder_for(self, agent_id: str, path: str) -> FolderGrant | None:
        """The folder in which the user allowed all edits and that holds `path`."""
        for grant in self._grants.get(agent_id, []):
            if path == grant.folder or path.startswith(grant.folder + "/"):
                return grant
        return None

    def clear_agent(self, agent_id: str):
        self._grants.pop(agent_id, None)
        self._calls = {call for call in self._calls if call[0] != agent_id}


def folder_of(change) -> str | None:
    """The folder "Allow all edits in ..." is about: the top one below the listed
    directory, or a smaller one if that would include the user's home."""
    if change.kind != "edit":
        return None
    home = os.path.realpath(os.path.expanduser("~")) + "/"
    listed = change.ask_dir.rstrip("/") + "/"
    top = listed + change.path[len(listed):].split("/")[0]
    for folder in (top, os.path.dirname(change.path)):
        if not home.startswith(folder.rstrip("/") + "/"):
            return folder
    return None


# ---------------------------------------------------------------------------
# The review on the card
# ---------------------------------------------------------------------------

def review(tool_name: str, tool_input: dict, changes: list) -> dict:
    """What the call is about to change:
    {"title", "summary", "files": [...]} or {"title", "summary", "targets": [...], "command"}."""
    if changes[0].kind == "edit":
        path = changes[0].path
        entry = _proposed(path, tool_name, tool_input)
        title = f"{'Create' if entry['new'] else 'Edit'} {_name_in(_short(path))}?"
        counts = "" if entry["added"] is None else f" (+{entry['added']} −{entry['removed']})"
        return {"title": title, "summary": title + counts, "files": [entry]}
    deadline = time.monotonic() + _COUNT_SECONDS
    targets = [_target(change, deadline) for change in changes[:_MAX_TARGETS]]
    known = [t["size"] for t in targets if t.get("size")]
    if len(changes) == 1:
        title = f"Delete {_name_in(targets[0]['path'])}?"
    else:
        places = dict.fromkeys(_short(change.ask_dir) for change in changes)
        title = f"Delete {len(changes)} items in {' and '.join(places)}?"
    return {
        "title": title,
        "summary": f"{title} ({known[0]})" if len(changes) == 1 and known else title,
        "targets": targets,
        "more_targets": len(changes) - len(targets),
        "command": tool_input.get("command", "")[:_MAX_COMMAND],
    }


def _short(path: str) -> str:
    home = os.path.realpath(os.path.expanduser("~"))
    return "~" + path[len(home):] if path == home or path.startswith(home + "/") else path


def _name_in(path: str) -> str:
    directory, _, name = path.rpartition("/")
    return f"{name} in {directory or '/'}"


def _read(path: str) -> tuple:
    """(text, None if there is no such file; whether it can be compared)."""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read(_MAX_TEXT + 1)
        return text, len(text) <= _MAX_TEXT
    except FileNotFoundError:
        return None, True
    except (OSError, ValueError):
        return "", False


def _proposed(path: str, tool_name: str, tool_input: dict) -> dict:
    before, comparable = _read(path)
    if tool_name == "Write":
        return (_entry(path, before, tool_input.get("content") or "", new=before is None) if comparable
                else _no_diff(path))
    edits = tool_input.get("edits") or [tool_input]
    after = before or ""
    for edit in edits:
        old, new = edit.get("old_string") or "", edit.get("new_string") or ""
        if not comparable or (old not in after):
            # Can't place it in the file: show the two texts themselves.
            old, new = ("\n".join(e.get(key) or "" for e in edits) for key in ("old_string", "new_string"))
            return _entry(path, old, new, numbered=False)
        after = after.replace(old, new, -1 if edit.get("replace_all") else 1) if old else new
    return _entry(path, before, after, new=before is None)


def _entry(path: str, before: str | None, after: str, new: bool = False, numbered: bool = True) -> dict:
    """One changed file: counts and the start of its diff."""
    old, now = (before or "").splitlines(), after.splitlines()
    head = 0
    while head < min(len(old), len(now)) and old[head] == now[head]:
        head += 1
    tail = 0
    while tail < min(len(old), len(now)) - head and old[-1 - tail] == now[-1 - tail]:
        tail += 1
    start, rest = max(0, head - 2), max(0, tail - 2)
    old, now = old[start:len(old) - rest], now[start:len(now) - rest]
    if len(old) + len(now) > _MAX_COMPARED:
        groups = [[("replace", 0, len(old), 0, len(now))]]
    else:
        groups = difflib.SequenceMatcher(None, old, now).get_grouped_opcodes(2)
    lines, added, removed = [], 0, 0
    for group in groups:
        if numbered and not new:
            lines.append(f"@@ line {start + group[0][3] + 1}")
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                lines += [" " + line for line in old[i1:i2]]
                continue
            removed, added = removed + i2 - i1, added + j2 - j1
            lines += ["-" + line for line in old[i1:i2]] + ["+" + line for line in now[j1:j2]]
    return {
        "path": _short(path), "new": new, "added": added, "removed": removed,
        "diff": [line[:_MAX_LINE] for line in lines[:_MAX_FILE_LINES]],
        "cut": max(0, len(lines) - _MAX_FILE_LINES),
    }


def _no_diff(path: str) -> dict:
    return {"path": _short(path), "new": False, "added": None, "removed": None, "diff": [], "cut": 0,
            "note": "too large or not text, so no comparison"}


def _target(change, deadline: float) -> dict:
    """What a delete removes, as far as it can be told before it runs."""
    if change.host:
        return {"path": f"{change.host}:{change.path}", "note": "on another machine, contents not checked"}
    shown = {"path": _short(change.path)}
    if "$?" in change.path or "{}" in change.path:
        return {**shown, "note": "depends on what the command finds when it runs"}
    found = [change.path] if os.path.lexists(change.path) else glob.glob(change.path)
    if not found:
        return {**shown, "note": "doesn't exist"}
    if all(os.path.islink(p) for p in found):
        return {**shown, "note": "only a link, what it points to stays"}
    files, size, newest, complete = _count(found, deadline)
    return {**shown, "changed": newest,
            "size": f"{'' if complete else 'more than '}{files:,} file{'' if files == 1 else 's'}, {_size(size)}"}


def _count(paths: list, deadline: float) -> tuple:
    """(files, bytes, newest change, whether that is everything)."""
    files = size = newest = 0
    left = list(paths)
    while left:
        if time.monotonic() > deadline:
            return files, size, int(newest), False
        path = left.pop()
        try:
            stat = os.lstat(path)
            newest = max(newest, stat.st_mtime)
            if os.path.isdir(path) and not os.path.islink(path):
                left.extend(entry.path for entry in os.scandir(path))
                continue
        except OSError:
            continue
        files, size = files + 1, size + stat.st_size
    return files, size, int(newest), True


def _size(number: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if number < 1000 or unit == "TB":
            return f"{number:.1f} {unit}" if number < 10 and unit != "B" else f"{number:.0f} {unit}"
        number /= 1000
