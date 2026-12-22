"""Changes that need the user's consent, on a card that shows them: edits in
XY_SAFETY_ASK_DIRS, and commands in which the agent says why, in a comment
`# ask user: <reason>`. A whole cleanup is one such command: its card lists what
would be deleted, grouped by reason.

The safety hook (hooks/pretooluse-safety.py) finds such a change, asks Xylocopa
(routers/hooks.py, hook_agent_outside_change) and waits. It blocks the call
unless the answer is "allow". After the call, PostToolUse writes into the card
what became of it.

What was allowed is kept in memory only: after a restart the user is asked again.
"""

import contextlib
import difflib
import functools
import glob
import importlib.util
import os
import stat
import subprocess
import time
from dataclasses import dataclass, field

from config import PORT

_HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hooks", "pretooluse-safety.py")
EDITS = ("Edit", "Write", "MultiEdit")

# Tells the hook that it may ask, and where. Its entry needs a long timeout.
HOOK_ARGUMENTS = f" --ask http://localhost:{PORT}/api/hooks/agent-outside-change"

# A card holds a short review, not the whole change.
_MAX_TEXT = 1_000_000      # characters of a file that is compared
_MAX_COMPARED = 6_000      # changed lines beyond which old and new aren't matched up
_MAX_FILE_LINES = 80       # diff lines shown per file
_MAX_CARD_LINES = 400      # and per card
_MAX_LINE = 300
_MAX_TARGETS = 200         # listed per reason
_MAX_REASON = 2_000
_MAX_COMMAND = 20_000
_MAX_SECOND_LOOK = 8_000   # of a list that goes back to the agent
_MEASURE_SECONDS = 10      # for everything that a command would delete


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
    if tool_name not in (*EDITS, "Bash"):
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
        self._calls: dict[tuple[str, str], list] = {}    # (agent, tool_use_id) -> its changes, while the call runs
        self._grants: dict[str, list[FolderGrant]] = {}  # agent -> its folders
        self._checked: dict[str, set] = {}               # agent -> deletes it was told to check again

    def active(self, agent_id: str) -> bool:
        return agent_id in self._grants or any(agent == agent_id for agent, _ in self._calls)

    def check_again(self, agent_id: str, changes: list) -> bool:
        """Whether the agent should go through this list once more before the user
        gets it: if it has several deletes and any of them is new."""
        deletes = {(change.host, change.path) for change in changes if change.kind == "delete"}
        checked = self._checked.setdefault(agent_id, set())
        new = len(deletes) > 1 and not deletes <= checked
        checked |= deletes
        return new

    def add_call(self, agent_id: str, tool_use_id: str, changes: list):
        self._calls[agent_id, tool_use_id] = changes

    def end_call(self, agent_id: str, tool_use_id: str) -> list | None:
        """The changes of this call, which is over now, if the user had allowed it."""
        return self._calls.pop((agent_id, tool_use_id), None)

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
        self._checked.pop(agent_id, None)
        self._calls = {call: changes for call, changes in self._calls.items() if call[0] != agent_id}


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
    """What the call is about to change: {"header", "title", "summary"} and, for an
    edit, "files", for a command "groups" and "command"."""
    if changes[0].kind != "edit":
        return _review_command(tool_input.get("command", ""), changes)
    path = changes[0].path
    entry = _proposed(path, tool_name, tool_input)
    title = f"{'Create' if entry['new'] else 'Edit'} {_name_in(_short(path))}?"
    counts = "" if entry["added"] is None else f" (+{entry['added']} −{entry['removed']})"
    return {"header": "Outside the project", "title": title, "summary": title + counts, "files": [entry]}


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


# ---- commands ----

@dataclass
class _Found:
    """What a delete would remove, as far as it can be told before it runs."""
    note: str = ""         # instead of the numbers
    known: bool = True     # that nothing is missing in the numbers
    files: int = 0
    size: int = 0
    newest: float = 0      # when something in it was last changed

    def numbers(self) -> str:
        if not self.known and not self.files:
            return ""
        return f"{'' if self.known else 'more than '}{_files(self.files)}, {_size(self.size)}"


def _review_command(command: str, changes: list) -> dict:
    """"groups": what it does by reason, [{"reason", "total", "targets": [{"path",
    "note" or "size" and "changed"}], "more"}]. "show_command": whether they don't
    tell everything, because it does more or finds its targets when it runs."""
    shown = [change for change in changes if change.kind != "run" or change.reason]
    found = _measure([change for change in shown if change.kind == "delete"])
    reasons = dict.fromkeys(change.reason for change in shown)
    groups = [_group(reason, [change for change in shown if change.reason == reason], found) for reason in reasons]

    others = len(shown) - len(found)
    title = f"Run {shown[0].kind}?" if len(shown) == 1 and shown[0].kind != "run" else "Run this command?"
    summary = title
    if found:
        places, total = [_place(change) for change in found], _together(found.values()).numbers()
        if len(found) == 1:
            what = _name_in(places[0])
        else:
            folder = _common_folder(places)
            what = f"{len(found)} items" + (f" in {folder}" if folder else "")
        what += " and more" if others else ""
        summary = f"Delete {what} ({total})?" if total else f"Delete {what}?"
        title = summary if len(found) > 1 else f"Delete {what}?"
    return {
        "header": "Needs your OK" if others else "Delete", "title": title, "summary": summary, "groups": groups,
        "command": _cut(command, _MAX_COMMAND),
        "show_command": len(changes) > len(found) or any(map(_found_later, found)),
    }


def _group(reason: str, changes: list, found: dict) -> dict:
    deletes = [change for change in changes if change in found]
    several, total, shared = len(deletes) > 1, "", ""
    folder = _common_folder([_place(change) for change in deletes]) if several else ""
    if several:
        notes = {found[change].note for change in deletes}
        shared = notes.pop() if len(notes) == 1 else ""
        total = ", ".join(filter(None, [f"{len(deletes)} items" + (f" in {folder}" if folder else ""),
                                        shared or _together(found[change] for change in deletes).numbers()]))
    targets = []
    for change in changes[:_MAX_TARGETS]:
        if change in found:
            what = found[change]
            entry = {"path": _place(change)[len(folder) + 1 if folder else 0:]}
            if what.numbers() and not what.note:
                entry.update(size=what.numbers(), changed=int(what.newest))
            elif not shared:
                entry["note"] = what.note or "too much to measure"
            targets.append(entry)
        elif change.kind != "run":
            targets.append({"path": change.kind, "note": _in_repository(change)})
    return {"reason": _cut(reason, _MAX_REASON), "total": total, "targets": targets,
            "more": max(0, len(changes) - _MAX_TARGETS)}


def second_look(shown: dict) -> str:
    """What the agent is told about its list of deletes before the user gets it."""
    lines = []
    for group in shown["groups"]:
        lines.append(f"{group['reason']} ({group['total'] or 'one item'})")
        for target in group["targets"]:
            what = target.get("note") or "not measured"
            if "size" in target:
                changed = time.strftime("%Y-%m-%d %H:%M", time.localtime(target["changed"]))
                what = f"{target['size']}, last changed {changed}"
            lines.append(f"  {target['path']}: {what}")
    return ("the user hasn't seen this list yet. First go through it once more and look for mistakes: is each item "
            "really unused, also by other projects and running jobs? Can it really be made again, or is there another "
            "copy? Is the reason true for everything below it?\n"
            + _cut("\n".join(lines), _MAX_SECOND_LOOK) +
            "\nTake out what you aren't sure about. Then run the command again, changed or not, and the user gets it.")


def still_there(changes: list) -> list:
    """After a command: which of its deletes on this machine left something."""
    paths = [change.path for change in changes if change.kind == "delete" and not change.host]
    return [_short(path) for path in paths if os.path.lexists(path) or glob.glob(path)][:_MAX_TARGETS]


def _place(change) -> str:
    return f"{change.host}:{change.path}" if change.host else _short(change.path)


def _common_folder(places: list) -> str:
    """The folder that holds all of these, "" if it says nothing (~, / or none)."""
    common = os.path.commonprefix([place.split("/")[:-1] for place in places])
    return "/".join(common) if len(common) > 1 else ""


def _in_repository(change) -> str:
    """What `git reset --hard` and the like may discard."""
    if not change.path or change.host:
        return f"in {_place(change)}, not checked" if change.path else ""
    try:
        done = subprocess.run(["git", "status", "--porcelain"], cwd=change.path, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return f"in {_place(change)}"
    lines = done.stdout.splitlines()
    untracked = sum(line.startswith("??") for line in lines)
    return f"in {_place(change)}: {_files(len(lines) - untracked)} with uncommitted changes, {untracked} untracked"


def _measure(deletes: list) -> dict:
    end, found = time.monotonic() + _MEASURE_SECONDS, {}
    for index, change in enumerate(deletes):
        now = time.monotonic()
        found[change] = _find(change, now + (end - now) / (len(deletes) - index))
    return found


def _found_later(change) -> bool:
    return "$?" in change.path or "{}" in change.path


def _find(change, deadline: float) -> _Found:
    if change.host:
        return _Found("on another machine, contents not checked", known=False)
    if _found_later(change):
        return _Found("depends on what the command finds when it runs", known=False)
    paths = [change.path] if os.path.lexists(change.path) else glob.glob(change.path)
    if not paths:
        return _Found("doesn't exist")
    if all(os.path.islink(path) for path in paths):
        return _Found("only a link, what it points to stays")
    return _count(paths, deadline)


def _together(found) -> _Found:
    found = list(found)
    return _Found("", all(f.known for f in found), sum(f.files for f in found), sum(f.size for f in found))


def _count(paths: list, deadline: float) -> _Found:
    found, folders = _Found(), []

    def add(path: str, status: os.stat_result):
        found.newest = max(found.newest, status.st_mtime)
        if stat.S_ISDIR(status.st_mode):
            folders.append(path)
        else:
            found.files, found.size = found.files + 1, found.size + status.st_size

    for path in paths:
        with contextlib.suppress(OSError):
            add(path, os.lstat(path))
    while folders:
        with contextlib.suppress(OSError):
            for entry in os.scandir(folders.pop()):
                if time.monotonic() > deadline:
                    found.known = False
                    return found
                with contextlib.suppress(OSError):
                    add(entry.path, entry.stat(follow_symlinks=False))
    return found


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else f"{text[:limit]}\n… {len(text) - limit:,} more characters"


def _files(number: int) -> str:
    return f"{number:,} file{'' if number == 1 else 's'}"


def _size(number: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if number < 1000 or unit == "TB":
            return f"{number:.1f} {unit}" if number < 10 and unit != "B" else f"{number:.0f} {unit}"
        number /= 1000
