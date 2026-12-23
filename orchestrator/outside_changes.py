"""Cards about what an agent does outside its own work.

A command in which the agent says why, in a comment `# ask user: <reason>`,
needs the user's consent. The safety hook (hooks/pretooluse-safety.py) finds it,
asks Tidier (routers/hooks.py, hook_agent_outside_change) and waits. It blocks
the call unless the answer is "allow". A whole cleanup is one such command: its
card lists what would be deleted, grouped by reason. After the call, PostToolUse
writes into the card what became of it. If it stopped halfway, the agent can go on
without another card.

An edit in TIDIER_SAFETY_ASK_DIRS runs at once. For each folder in there that an
agent edits, a card in its chat shows what it has changed.
"""

import asyncio
import contextlib
import difflib
import functools
import glob
import importlib.util
import itertools
import os
import re
import stat
import subprocess
import time
from dataclasses import dataclass, field

import card_text
from config import PORT

_HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hooks", "pretooluse-safety.py")
EDITS = ("Edit", "Write", "MultiEdit")

# Tells the hook that it may ask, and where. Its entry needs a long timeout.
HOOK_ARGUMENTS = f" --ask http://localhost:{PORT}/api/hooks/agent-outside-change"

# A card holds a short review, not the whole change.
_MAX_TEXT = 1_000_000      # characters of a file that is compared
_MAX_COMPARED = 6_000      # changed lines beyond which old and new aren't matched up
_MAX_FILE_LINES = 80       # diff lines shown per file
_MAX_CARD_LINES = 200      # and per card
_MAX_LINE = 300
_MAX_TARGETS = 200         # listed per reason, and files per card
_MAX_REASON = 2_000
_MAX_COMMAND = 20_000
_MAX_SECOND_LOOK = 8_000   # of a list that goes back to the agent
_MEASURE_SECONDS = 10      # for everything that a command would delete
_ALLOWED_SECONDS = 86_400  # in which a cleanup that the user allowed can be finished

# {1..9}, [[:digit:]], [^a]: the shell finds something else with these than `glob`.
_SHELL_PATTERN = re.compile(r"\{[^{}/]*\.\.[^{}/]*\}|\[\^|\[:")


@functools.lru_cache(maxsize=None)
def _rules():
    spec = importlib.util.spec_from_file_location("pretooluse_safety", _HOOK)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def from_hook(changes: list) -> list:
    return [_rules().Change(*change) for change in changes]


def hook_asks(tool_name: str, tool_input: dict, cwd: str) -> bool:
    """Whether the user gets a card from the safety hook for this call."""
    script = tool_input.get("command") or ""
    if tool_name != "Bash" or "ask user:" not in script:
        return False
    rules = _rules()
    check = rules.CommandCheck(rules.WorkArea(cwd))
    with contextlib.suppress(Exception):  # it blocks what it can't read
        rules.Scope(check.visit, [cwd]).run_text(script)
    return bool(check.reasons)


# ---------------------------------------------------------------------------
# What the agents have done so far
# ---------------------------------------------------------------------------

@dataclass
class _Allowed:
    """A command that the user has allowed."""
    card: str      # its request_id
    command: str
    changes: list
    since: float   # when the user answered. For a day it can cover other calls
    ended: set = field(default_factory=set)  # deletes that need a new answer, unless nothing is there
    over: bool = False  # nothing on the card is left to do

    def covers(self, command: str, changes: list) -> bool:
        """Whether the user has agreed to all of this already: the same command, or
        one that only deletes some of the same paths. Not if it may hit something
        else this time, as `git reset --hard`, a path with a variable or a delete in
        another container can."""
        if self.over or time.time() >= self.since + _ALLOWED_SECONDS or any(map(self._is_over, changes)):
            return False
        if (command, changes) == (self.command, self.changes):
            return all(change.kind == "delete" and "$?" not in change.path
                       for change in changes if change.kind != "run" or change.reason)
        listed = _deletes(self.changes)
        return all(change.kind == "delete" and not _found_later(change) and not _in_container(change)
                   and _target(change) in listed for change in changes)

    def _is_over(self, change) -> bool:
        return _target(change) in self.ended and ("shopt" in self.command or not _nothing_there(change))

    def end(self, command: str, changes: list):
        """These deletes of a command need a new answer. The `x/{}` of a `find` doesn't
        say what it deletes there, so only the same command ends it."""
        self.ended |= _deletes(change for change in changes if not _found_later(change) or command == self.command)

    def finished(self, changes: list, done: bool) -> list:
        """Which of its deletes a call has done. That it succeeded doesn't tell, the
        status can be that of an `ls` after them, so what it left still can be
        deleted. Where nobody can look, all is done if it succeeded and left nothing here."""
        if not done:
            return list(filter(_nothing_there, changes))
        left = _leftovers(changes, self.since)
        return [change for change in changes if change not in left and not (left and _out_of_sight(change))]

    def result(self, done: bool) -> dict:
        """After a call: what the card shows then. When nothing is left to delete,
        what the user has agreed to is done."""
        left = still_there(self.changes, self.since)
        self.over |= done and not left
        return {"done": done, "left": left}


@dataclass
class _EditedFolder:
    path: str
    card: str                                    # its request_id
    before: dict = field(default_factory=dict)   # file -> (text before the agent's first edit, whether it is known)
    changed: dict = field(default_factory=dict)  # file -> its entry on the card

    def note(self, file: str, response: dict):
        """All edits of this file so far, as one diff."""
        text = response.get("originalFile")  # None: the file is new, or its text is too long
        before, known = self.before.setdefault(file, (text, text is not None or response.get("type") == "create"))
        after, readable = _read(file)
        name = os.path.relpath(file, self.path)
        entry = _entry(name, before, after) if known and readable else _no_diff(name)
        entry["edits"] = self.changed.pop(file, {}).get("edits", 0) + 1
        self.changed[file] = entry

    def listed(self) -> list:
        """The changed files for the card, the latest first. The diffs of older
        ones are left out when it gets too long."""
        entries, lines = [], 0
        for entry in list(reversed(self.changed.values()))[:_MAX_TARGETS]:
            lines += len(entry["diff"])
            entries.append(entry if lines <= _MAX_CARD_LINES
                           else {**entry, "diff": [], "cut": entry["cut"] + len(entry["diff"])})
        return entries


class Record:
    """What the cards need to know. In memory only: after a restart an agent goes
    through its next list once more, needs a new card for a cleanup that stopped
    halfway, and gets a new one for its next edit."""

    def __init__(self):
        self.lock = asyncio.Lock()  # for add_edit and its card: one edit after the other
        self._allowed: dict[str, list[_Allowed]] = {}
        # (agent, tool_use_id) -> what allows this call and what it changes, while it runs
        self._calls: dict[tuple[str, str], tuple[_Allowed, list]] = {}
        self._checked: dict[str, set] = {}  # agent -> deletes it was told to check again
        self._edited: dict[str, dict[str, _EditedFolder]] = {}  # agent -> folder -> its edits

    def check_again(self, agent_id: str, changes: list) -> bool:
        """Whether the agent should go through this list once more before the user
        gets it: if it has several deletes and any of them is new."""
        deletes = _deletes(changes)
        checked = self._checked.setdefault(agent_id, set())
        new = len(deletes) > 1 and not deletes <= checked
        checked |= deletes
        return new

    def allow(self, agent_id: str, tool_use_id: str, command: str, changes: list):
        """The user has allowed this call."""
        allowed = _Allowed(tool_use_id, command, changes, time.time())
        self._allowed.setdefault(agent_id, []).append(allowed)
        self._calls[agent_id, tool_use_id] = allowed, changes

    def allowed_before(self, agent_id: str, tool_use_id: str, command: str, changes: list) -> str | None:
        """The card on which the user has allowed all that this call does, if any."""
        for allowed in reversed(self._allowed.get(agent_id, [])):
            if allowed.covers(command, changes):
                self._calls[agent_id, tool_use_id] = allowed, changes
                return allowed.card
        return None

    def end_answers(self, agent_id: str, command: str, changes: list):
        """These deletes of a call are done, or the user has denied it. If there is
        something again, it needs a new card."""
        for allowed in self._allowed.get(agent_id, []):
            allowed.end(command, changes)

    def deny(self, agent_id: str, command: str, changes: list):
        """The user has denied this call, which counts more than an earlier answer for
        the same paths. If it does something else, too, the no may be about that."""
        if all(change.kind == "delete" and "$?" not in change.path for change in changes):
            self.end_answers(agent_id, command, changes)

    def take_back(self, agent_id: str):
        """The user has interrupted the agent, so it has to ask again."""
        self._allowed.pop(agent_id, None)

    def end_call(self, agent_id: str, tool_use_id: str) -> tuple:
        """What allowed this call, which is over now, if the user was asked, and what it changes."""
        return self._calls.pop((agent_id, tool_use_id), (None, []))

    def add_edit(self, agent_id: str, tool_use_id: str, path: str, project_dir: str, response: dict) -> dict | None:
        """After an edit: what the card for its folder shows, if there is one."""
        path = os.path.realpath(path)
        listed = _rules().WorkArea(project_dir, root=project_dir).listed_dir(path)
        if not listed:
            return None
        below = path[len(listed.rstrip("/")) + 1:].split("/")
        folder = os.path.join(listed, below[0]) if len(below) > 1 else listed
        edited = self._edited.setdefault(agent_id, {}).setdefault(folder, _EditedFolder(folder, tool_use_id))
        edited.note(path, response)
        return {"request_id": edited.card, "folder": _short(folder), "changed": edited.listed()}

    def clear_agent(self, agent_id: str):
        for known in (self._edited, self._checked, self._allowed):
            known.pop(agent_id, None)
        self._calls = {call: allowed for call, allowed in self._calls.items() if call[0] != agent_id}


# ---------------------------------------------------------------------------
# What an edit has changed
# ---------------------------------------------------------------------------

def _read(path: str) -> tuple:
    """(text, whether it can be compared)."""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read(_MAX_TEXT + 1)
        return text, len(text) <= _MAX_TEXT
    except (OSError, ValueError):
        return "", False


def _entry(name: str, before: str | None, after: str) -> dict:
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
        if before is not None:
            lines.append(f"@@ line {start + group[0][3] + 1}")
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                lines += [" " + line for line in old[i1:i2]]
                continue
            removed, added = removed + i2 - i1, added + j2 - j1
            lines += ["-" + line for line in old[i1:i2]] + ["+" + line for line in now[j1:j2]]
    return {
        "path": name, "new": before is None, "added": added, "removed": removed,
        "diff": [line[:_MAX_LINE] for line in lines[:_MAX_FILE_LINES]],
        "cut": max(0, len(lines) - _MAX_FILE_LINES),
    }


def _no_diff(name: str) -> dict:
    return {"path": name, "new": False, "added": None, "removed": None, "diff": [], "cut": 0,
            "note": "too large, not text or gone, so no comparison"}


# ---------------------------------------------------------------------------
# What a command would do
# ---------------------------------------------------------------------------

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


def review(command: str, changes: list) -> dict:
    """What the card shows: {"header", "title", "summary", "groups", "command",
    "show_command"}.
    groups: what it does by reason, [{"reason", "total", "targets": [{"path",
    "note" or "size" and "changed"}], "more"}].
    show_command: whether they don't tell everything, because it does more, finds
    its targets when it runs, or works in a container."""
    shown = list(dict.fromkeys(
        found for change in changes if change.kind != "run" or change.reason for found in _behind_links(change)))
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
        "show_command": any(
            change.kind != "delete" or _found_later(change) or _only_shell_knows(change) or _in_container(change)
            for change in changes),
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
    lines = card_text.listed(shown, lambda changed: time.strftime("%Y-%m-%d %H:%M", time.localtime(changed)))
    return ("the user hasn't seen this list yet. First go through it once more and look for mistakes: is each item "
            "really unused, also by other projects and running jobs? Can it really be made again, or is there another "
            "copy? Is the reason true for everything below it?\n"
            + _cut("\n".join(lines), _MAX_SECOND_LOOK) +
            "\nTake out what you aren't sure about. Then run the command again, changed or not, and the user gets it.")


def _deletes(changes: list) -> set:
    return {_target(change) for change in changes if change.kind == "delete"}


def still_there(changes: list, since: float) -> list:
    """After a command that the user allowed at `since`: which of its deletes on
    this machine left something."""
    return list(dict.fromkeys(map(_place, _leftovers(changes, since))))[:_MAX_TARGETS]


def _leftovers(changes: list, since: float) -> list:
    """Those of its deletes that left something that was made before that time, or the
    file system can't tell. `rm -rf x && mkdir x` left nothing, though there is an x."""
    left = {change: _left_by(change) for change in changes if change.kind == "delete" and not change.host}
    born = _born([path for paths in left.values() for path in paths])
    # their clock may be some milliseconds behind
    return [change for change, paths in left.items() if any(born.get(path, 0) < since - 0.01 for path in paths)]


def _left_by(change) -> list:
    """What is there now where the delete was. `rm -r link/` leaves the link and the
    folder behind it, so there it is what is in the folder."""
    paths = []
    behind = change.pattern.endswith("/") and not change.path.endswith("/")  # a `link/`, which may be gone now
    for path in [change.path] if behind else _hits(change):
        if behind or _is_link(path):
            with contextlib.suppress(OSError):
                paths += [entry.path for entry in itertools.islice(os.scandir(path), _MAX_TARGETS)]
        else:
            paths.append(path)
    return paths


def _born(paths: list) -> dict:
    """When each of these was made, as far as `stat` can tell."""
    born = {}
    for start in range(0, len(paths), _MAX_TARGETS):
        with contextlib.suppress(OSError, ValueError, subprocess.TimeoutExpired):
            done = subprocess.run(["stat", "--printf", r"%.9W %n\0", "--", *paths[start:start + _MAX_TARGETS]],
                                  stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="surrogateescape",
                                  timeout=5, env={**os.environ, "LC_ALL": "C"})
            for entry in done.stdout.split("\0")[:-1]:
                when, _, path = entry.partition(" ")
                born[path] = float(when)
    return born


def _short(path: str) -> str:
    home = os.path.realpath(os.path.expanduser("~"))
    return "~" + path[len(home):] if path == home or path.startswith(home + "/") else path


def _name_in(path: str) -> str:
    directory, _, name = path.rpartition("/")
    return f"{name} in {directory or '/'}"


def _place(change) -> str:
    return f"{change.host}:{change.path}" if change.host else _short(change.path.rstrip("/") or "/")


def _common_folder(places: list) -> str:
    """The folder that holds all of these, "" if it says nothing (~, / or none)."""
    common = os.path.commonprefix([place.split("/")[:-1] for place in places])
    return "/".join(common) if len(common) > 1 else ""


def _in_repository(change) -> str:
    """What `git reset --hard` and the like may discard."""
    if not change.path or change.host:
        return f"in {_place(change)}, not checked" if change.path else ""
    try:
        # Without a lock on the index: it would stay there if the time is up.
        done = subprocess.run(["git", "--no-optional-locks", "status", "--porcelain"], cwd=change.path,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5)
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


def _only_shell_knows(change) -> bool:
    """Whether only the shell can tell what this pattern finds, not `glob`."""
    return not change.host and bool(_SHELL_PATTERN.search(change.pattern or change.path))


def _out_of_sight(change) -> bool:
    return bool(change.host) or _found_later(change) or _only_shell_knows(change)


def _nothing_there(change) -> bool:
    """Whether it is certain that a delete finds nothing now."""
    return (change.kind == "delete" and not _out_of_sight(change) and _in_sight(change.path)
            and not _left_by(change))


def _target(change) -> tuple:
    """What a delete is for. `'run[1]'` in quotes is another folder than run[1]."""
    return change.host, change.path, change.pattern if glob.has_magic(change.path) else ""


def _in_container(change) -> bool:
    """In which one, only the command says: the host is "docker" or "nas docker"."""
    return change.host.rpartition(" ")[2] in _rules().CONTAINERS


def _hits(change) -> list:
    """What a delete finds on this machine. A pattern that finds nothing stands for itself."""
    return glob.glob(change.pattern or change.path) or [path for path in [change.path] if os.path.lexists(path)]


def _is_link(path: str) -> bool:
    """Whether this path with a slash at the end leads behind a link."""
    return path.endswith("/") and os.path.islink(path.rstrip("/"))


def _behind_links(change) -> list:
    """The deletes to list for one. `rm -r x*/` empties the folders behind the links
    that x* finds, so these are listed, and the pattern only if it finds others.
    One that it finds anyway, as with `latest -> run2`, is only listed there."""
    if change.kind != "delete" or change.host or _found_later(change):
        return [change]
    change, paths = change._replace(pattern=change.pattern or change.path), _hits(change)
    links = [path for path in paths if _is_link(path)]
    others = [change] if len(links) < len(paths) or not paths else []
    found = tuple(os.path.realpath(path) + "/" for path in paths if path not in links)
    return others + [change._replace(path=folder, pattern=glob.escape(folder))
                     for folder in map(os.path.realpath, links) if not f"{folder}/".startswith(found)]


def _find(change, deadline: float) -> _Found:
    if change.host:
        return _Found("on another machine, contents not checked", known=False)
    if _found_later(change) or _only_shell_knows(change) and not os.path.lexists(change.path):
        return _Found("depends on what the command finds when it runs", known=False)
    paths = _hits(change)
    if not paths:
        return _Found("doesn't exist") if _in_sight(change.path) else _Found("can't be read", known=False)
    paths = [path for path in paths if not _is_link(path)]  # what is behind these is listed, too
    if all(os.path.islink(path) for path in paths):
        return _Found("only a link, what it points to stays")
    return _count(paths, deadline)


def _in_sight(path: str) -> bool:
    """Whether the folder can be read in which this would be if it existed."""
    needs, folder = os.R_OK | os.X_OK if glob.has_magic(path) else os.X_OK, path.rstrip("/")
    while not os.path.lexists(folder):
        folder = os.path.dirname(folder) or "/"
    return not os.path.isdir(folder) or os.access(folder, needs)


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

    @contextlib.contextmanager
    def reading():
        """What is gone in the meantime doesn't count, but what can't be read isn't empty."""
        try:
            yield
        except FileNotFoundError:
            pass
        except OSError:
            found.known = False

    for path in paths:
        with reading():
            add(path, os.lstat(path))
    while folders:
        with reading():
            for entry in os.scandir(folders.pop()):
                if time.monotonic() > deadline:
                    found.known = False
                    return found
                with contextlib.suppress(FileNotFoundError):
                    add(entry.path, entry.stat(follow_symlinks=False))
    if not found.known and not found.files:
        found.note = "can't be read"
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
