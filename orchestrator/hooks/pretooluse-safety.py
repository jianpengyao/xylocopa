#!/usr/bin/env python3
"""PreToolUse safety hook: deterministic guardrails for Tidier agents.

Blocks destructive shell commands and file edits outside the agent's work area
BEFORE they run, also under --dangerously-skip-permissions. It catches
accidents; it is not a sandbox (an agent has other ways to delete files).

Exit 2 with the reason on stderr -> the call is blocked, the agent sees why
Exit 0                           -> no objection

Exit 2 rather than a JSON "deny": Claude Code drops JSON that fails its schema
and runs the call anyway, which silently disabled this hook until v0.20.1.

Work area:
  - the project (CLAUDE_PROJECT_DIR; in a worktree session, that worktree)
  - temp directories
  - directories in TIDIER_SAFETY_ALLOW_DIRS in Tidier's .env (comma-separated;
    host:/dir allows `ssh host "rm -rf /dir/a/b"`)
  - for edits also TIDIER_SAFETY_ASK_DIRS (written the same way)

The user is asked as little as possible: only before something gets lost that
isn't the agent's own work. That is
  - a delete in TIDIER_SAFETY_ASK_DIRS or outside the work area, and one of more
    than 10 GB in the project, unless the agent made all of it in this session
    (CommandCheck.check_unsure). On another machine, an `rm` without -r only
    counts in TIDIER_SAFETY_ASK_DIRS
  - `git reset --hard` and the like if it discards uncommitted changes or
    commits, `git clean -f`, `DROP TABLE`
Such a command is blocked, and the agent is told to put a comment `# ask user:
<reason>` above it. A command with that comment waits for the user's answer to
a card in the agent's chat (outside_changes.py). Every delete below the comment
is on the card, wherever it is, so one command is a whole cleanup.

To ask, this script tells Tidier what the command would do and waits. The
call is blocked unless the answer says "allow", also when Tidier can't be
reached. Claude Code's own "ask" isn't used: --dangerously-skip-permissions
ignores it for everything below a .claude folder, such as ~/.claude/skills.

With `--approve` it does something else: see approve().

Commands inside script files and other languages aren't read. An `rm` without -r
runs if its files come from a pipe or their path begins with something unknown.
"""

from __future__ import annotations  # runs on whatever python3 the agent has

import contextlib
import fnmatch
import glob
import itertools
import json
import os
import re
import shlex
import stat
import subprocess
import sys
import time
from collections import namedtuple
from datetime import datetime

_HERE = os.path.dirname(os.path.realpath(__file__))
sys.path[:0] = [_HERE, os.path.dirname(_HERE)]

import env_file  # noqa: E402
from shell_parse import GLOB_CHARS, UNKNOWN, WILD, Scope, reasons_in, show, unquoted  # noqa: E402

ALLOW_DIRS_KEY = "TIDIER_SAFETY_ALLOW_DIRS"
ASK_DIRS_KEY = "TIDIER_SAFETY_ASK_DIRS"
TEMP_DIRS = ("/tmp", "/var/tmp")  # and $TMPDIR
# On another machine:
HOME_OR_TOP = r"/[^/]*|/(home|Users)/[^/]+|/var/tmp"
IN_TEMP = r"/(var/)?tmp/.+"
ASK_USER = "If it is really needed, ask the user to do it"
HOW_TO_EDIT = f"""If it is really needed, make the change with a Bash command below a comment `# ask user: <reason>`: the \
user gets a card, and it runs if they agree. They can also add the directory to {ASK_DIRS_KEY} in Tidier's .env"""
HOW_TO_ASK = """It was there before this session first mentioned it, or that can't be checked, so the user has to agree \
first. Don't ask in the chat: they get your list on a card if the command has comments that begin with `# ask user:`.
1. Collect everything you want to delete, not only this, and go through it yourself. Is each item really unused, also \
by other projects and running jobs? Can it be made again, or is there another copy? Leave out what you aren't sure about.
2. Delete it all in one command, with the paths written out and grouped by the reason why they can go. Above each \
group, give that reason in such a comment, in the user's language (on another machine also how big it is):
# ask user: intermediate checkpoints, the final models are kept
rm -rf /data/run1/ckpt_1000 /data/run2/ckpt_1000
# ask user: caches, the next run builds them again, 5 GB
ssh host 'rm -rf /scratch/cache'
If it is too much for one command, put the comments above the script that deletes it. The command waits for the user \
and runs if they agree"""
HOW_TO_CONFIRM = """If it is really needed, run it again below a comment that tells the user, in their language, why:
# ask user: <reason>
They get a card, and it runs if they agree."""
LARGE = 10 * 10**9  # bytes that one command may delete in the project, whoever made them
IF_LARGE = f"""with this, the command deletes more than 10 GB of the project, or it can't be told. Where a path has a \
variable, everything counts that it could stand for. {HOW_TO_ASK}"""
# Has to end before the timeout of the hook entry (routers/agents.py), a day:
# Claude Code runs the call when a hook times out.
WAIT_SECONDS = 86_400 - 600
RECONNECTS = 300  # one a second, each time that Tidier restarts and maybe builds its page
LOOK_SECONDS = 60     # for a look at files, also on another machine
CLOCK_MARGIN = 600    # between the clocks of this machine, another one and its file server

SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
# Programs that run the command given in their arguments.
WRAPPERS = {"sudo", "doas", "env", "nohup", "nice", "ionice", "timeout", "time", "stdbuf", "setsid",
            "exec", "command", "builtin", "xargs", "parallel", "watch", "flock", "srun"}
CONTAINERS = {"docker", "podman", "kubectl", "singularity", "apptainer"}
DATABASE_CLIENTS = {"sqlite3", "psql", "mysql", "mariadb", "duckdb"}
# Their argument or stdin is a script, checked command by command.
SCRIPTED = SHELLS | {"eval", "ssh", "tmux", "trap", "sbatch"}
CHECKED = SCRIPTED | WRAPPERS | CONTAINERS | DATABASE_CLIENTS | {"rm", "mv", "git", "find"}
SSH_OPTIONS_WITH_VALUE = set("BbcDEeFIiJLlmOoPpQRSWw")
# Programs that only store, print or search text: SQL in their arguments is
# not being run.
TEXT_ONLY = {"cat", "tee", "echo", "printf", "grep", "egrep", "fgrep", "rg", "sed", "awk", "head", "tail",
             "less", "wc", "sort", "uniq", "diff", "ls", "git", "gh", "find", "xargs", "cp", "mv", "mkdir",
             "touch", "chmod", "test", "[", "[[", "true", "false", ":", "cut", "tr", "jq", "set", "trap"}
# Beside deletes, a command with only these does nothing the user has to know.
QUIET = SCRIPTED | {"rm", "find", "echo", "printf", "ls", "du", "df", "stat", "date", "sleep", "wait", "grep", "sort",
                    "uniq", "head", "tail", "cut", "tr", "wc", "test", "[", "[[", "true", "false", ":", "set"}
NO_SQL = "destructive database operations (DROP TABLE / TRUNCATE) are prohibited."
SQL = re.compile(r"\b(DROP\s+TABLE|TRUNCATE\s+(?:TABLE|ONLY))\b", re.IGNORECASE)
# SQL in a script for one of these may be just text, as in an edit of a README.
# It counts if anything there has to do with a database.
INTERPRETER = re.compile(r"(python|pypy|node|perl|ruby|php|lua|Rscript)[\d.]*")
DATABASE = re.compile(
    r"execute|query|prepare\s*\(|sql\s*[(`]|\.(exec|raw)\b|dbshell|sqlite|mysql|mssql|mariadb|psql|postgres|psycopg|asyncpg|"
    r"\bpg(8000)?\b|pgcli|mycli|sqlcmd|cqlsh|sqlalchemy|duckdb|oracle|odbc|clickhouse|snowflake|bigquery|libsql|sequel|knex|"
    r"DBI\b|dbh\b|PDO\b|dbSend|subprocess|popen|os\.system|child_process|requests\.|httpx|urlopen|fetch\(|"
    r"->\s*(exec|do)\b|\b(db|conn|connection|cur|cursor|engine|session)(\.|->)\$?\w", re.IGNORECASE)
# What it loads may do that as well, except for these.
TEXT_MODULES = {"argparse", "ast", "base64", "collections", "copy", "csv", "datetime", "difflib", "fs", "functools", "glob", "hashlib",
                "html", "io", "itertools", "json", "math", "os", "path", "pathlib", "pprint", "random", "re", "shutil", "statistics",
                "string", "sys", "tempfile", "textwrap", "time", "tokenize", "tomllib", "typing", "unicodedata", "util", "yaml"}
LOADS = re.compile(r"(?:^|[;\n:])\s*(?:from\s+([\w.]+)\s+import\b|import\s+([\w., \t]+))"
                   r"|\brequire\s*\(\s*['\"](?:node:)?([^'\"]*)['\"]\s*\)"
                   r"|(\b(?:require|require_relative|import|load|include|do|use|source|dofile|loadfile)\b\s*\(?\s*[\w'\"$.])"
                   r"|(\bexec\s*\(|\beval\b|__import__|importlib|runpy|(?:^|\n)-[rM]\w)")
FOUND = re.compile(r"{}|" + re.escape(unquoted("{}")))  # what `find -exec` puts in
# Actions of `find`, beside those that run a command, with the number of their arguments.
FIND_ACTIONS = {"-delete": 0, "-print": 0, "-print0": 0, "-ls": 0,
                "-printf": 1, "-fprint": 1, "-fprint0": 1, "-fls": 1, "-fprintf": 2}


class Blocked(Exception):
    pass


# Something the user has to confirm.
#   kind     "delete", "run" (a command whose effect isn't known here), or the
#            operation itself: "git reset --hard", "DROP TABLE users"
#   path     absolute, on `host` if that is set. For a delete as the command has
#            it, so it may contain a glob, "$?" (a variable) or "{}" (what find
#            finds). For a git operation the directory it runs in.
#   reason   the agent's, from `# ask user:`
#   pattern  what `glob` finds a delete on this machine with, if not with `path`:
#            that has a literal [, or it is the folder behind a link
Change = namedtuple("Change", "kind path host reason pattern", defaults=("", "", "", ""))
# A delete that needs the user's consent if it hits something that isn't the
# agent's own work. `places`: what may be deleted, as absolute paths with the
# markers of shell_parse; `problem`: what to say then; `hits`: in the project,
# where only large ones matter, the files and folders that are there now.
Unsure = namedtuple("Unsure", "host places problem hits", defaults=(None,))


def _inside(path: str, root: str) -> bool:
    return path.startswith(root.rstrip("/") + "/")


# ---------------------------------------------------------------------------
# Work area
# ---------------------------------------------------------------------------

def _listed(key: str) -> set:
    """The directories in a setting: absolute paths and host:/dir."""
    entries = [e.strip() for e in (env_file.read_key(env_file.ENV_PATH, key) or "").split(",") if e.strip()]
    return {os.path.realpath(os.path.expanduser(e)) if e[0] in "/~" else e.rstrip("/") for e in entries}


def _two_levels_below(path: str, root: str) -> bool:
    """Folders directly in an allowed directory are whole datasets or projects."""
    return _inside(path, root) and "/" in path[len(root.rstrip("/")) + 1:]


class WorkArea:
    """`asked` collects the Changes that the user has to confirm."""

    def __init__(self, cwd: str, asked: list | None = None, root: str = "", transcript: str = ""):
        home = os.path.expanduser("~")
        self.root = os.path.realpath(root or os.environ.get("CLAUDE_PROJECT_DIR") or cwd)
        self.asked = [] if asked is None else asked
        self.transcript = transcript
        temp = [*TEMP_DIRS, *filter(None, [os.environ.get("TMPDIR")])]
        self.temp = {t for t in map(os.path.realpath, temp) if t != "/" and not _inside(home + "/", t)}
        self.allowed, self.ask_dirs = _listed(ALLOW_DIRS_KEY), _listed(ASK_DIRS_KEY)
        self.home = os.path.realpath(home)
        claude = os.path.realpath(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(home, ".claude"))
        # Files Claude Code itself keeps through Write/Edit: plan mode, memory.
        self.claude_files = re.compile(re.escape(claude) + r"/(plans|projects/[^/]+/memory)/")

    def edit_problem(self, path: str) -> str | None:
        """Why Write/Edit may not touch `path`, or None."""
        real = os.path.realpath(path)
        if (any(_inside(real, d) for d in self.temp | self.allowed | self.ask_dirs | {self.root})
                or self.claude_files.match(real) or self._shared_with_worktrees(real)):
            return None
        return f"{path} is outside this project ({self.root}). {HOW_TO_EDIT}."

    def listed_dir(self, path: str) -> str | None:
        """The directory of TIDIER_SAFETY_ASK_DIRS in which an edit of `path` is, if any."""
        real = os.path.realpath(path)
        own = self.root if _inside(real, self.root) else None
        if self.claude_files.match(real) or (not own and self._shared_with_worktrees(real)):
            return None
        return self._ask_dir(real, own)

    def ask(self, *change):
        """The user has to confirm this Change."""
        if Change(*change) not in self.asked:
            self.asked.append(Change(*change))

    def _ask_dir(self, place: str, own: str | None = None) -> str | None:
        """The directory of TIDIER_SAFETY_ASK_DIRS that decides about `place`: the
        innermost of those that hold it, which are the agent's `own` project or
        worktree, temp, allowed and ask directories."""
        around = {d for d in self.temp | self.allowed | self.ask_dirs if _inside(place, d)} | ({own} if own else set())
        inner = max(around, key=len, default=None)
        return inner if inner in self.ask_dirs and inner != own else None

    def _holds_listed(self, place: str) -> bool:
        return any(place == d or _inside(d, place) for d in self.allowed | self.ask_dirs)

    def _shared_with_worktrees(self, real: str) -> bool:
        """Another worktree of the same repository, or the repository's shared
        working_logs/. The main checkout stays off limits from a worktree."""
        if self._sibling_worktree(real):
            return True
        repo, _ = _git_repo(self.root)
        return bool(repo) and _inside(real, os.path.join(os.path.dirname(repo), "working_logs"))

    def _sibling_worktree(self, real: str) -> str | None:
        """Top directory of the linked worktree of this repository holding `real`."""
        repo, _ = _git_repo(self.root)
        target_repo, top = _git_repo(os.path.dirname(real))
        return top if repo and target_repo == repo else None

    def delete_problem(self, target: str, whole_dir: bool, written: str, reason: str | None = None,
                       pattern: str = "") -> str | None:
        """Why `target` (absolute) may not be deleted, or None.
        whole_dir: follow a symlink at the end (`link/`, `link/*`).
        written, pattern: the target as the user should see it, and as `glob` finds it.
        reason: the agent's. With one, the user decides about all but the first few."""
        name = os.path.basename(target)
        if whole_dir or name in ("", ".", ".."):
            real = os.path.realpath(target)
        else:
            real = os.path.join(os.path.realpath(os.path.dirname(target)), name)
        if real == self.root:
            return f"that is the whole project. {ASK_USER}"
        if _inside(self.root, real) or real == "/":
            return f"this project is inside it. {ASK_USER}"
        top = self.root if _inside(real, self.root) else self._sibling_worktree(real)
        if top:
            relative = real[len(top) + 1:]
            if relative == ".git" or relative.startswith(".git/"):
                return f"that is the repository's history. {ASK_USER}"
            if re.fullmatch(r"\.claude(/worktrees(/[^/]+)?)?", relative):
                return "other agents may be working there. Use `git worktree remove` for a finished worktree"
        elif any(re.fullmatch(re.escape(t) + r"(/claude-[^/]+(/[^/]+)?)?", real) for t in self.temp):
            return "that holds every agent's scratchpad"
        elif _inside(self.home + "/", real) or os.path.dirname(real) == "/":
            return f"that is a home or top-level folder. {ASK_USER}"
        elif self._holds_listed(real):
            return f"that is a whole directory from Tidier's settings, not something in it. {ASK_USER}"
        listed = self._ask_dir(real, top)
        if reason:
            self.ask("delete", written, "", reason, pattern)
            return None
        if listed:
            return HOW_TO_ASK
        if any(_inside(real, t) for t in self.temp) or any(_two_levels_below(real, d) for d in self.allowed):
            return None
        if top:
            return IF_LARGE
        for root in self.allowed:
            if _inside(real, root):
                return f"without asking, only folders at least two levels below {root} may be removed. {HOW_TO_ASK}"
        return f"it is outside this project, temp and the allowed directories. {HOW_TO_ASK}"

    def remote_delete_problem(self, host: str, target: str, written: str, reason: str | None = None) -> str | None:
        """The same for an absolute path on another machine."""
        place = f"{host}:{target}"
        if re.fullmatch(HOME_OR_TOP, target):
            return f"that is a home or top-level folder. {ASK_USER}"
        if self._holds_listed(place):
            return f"that is a whole directory from Tidier's settings, not something in it. {ASK_USER}"
        if reason:
            self.ask("delete", written, host, reason)
            return None
        if re.fullmatch(IN_TEMP, target) or not self._ask_dir(place) and any(_two_levels_below(place, d) for d in self.allowed):
            return None
        return f"it is on another machine. {HOW_TO_ASK}"

    def plain_rm_matters(self, place: str, host: str) -> bool:
        """Whether an `rm` without -r is judged there. On another machine that takes a
        look over ssh, so only in the directories in TIDIER_SAFETY_ASK_DIRS. In temp,
        `rm /tmp/$NAME` is one file, whatever it is."""
        return bool(self._ask_dir(f"{host}:{place}")) if host else UNKNOWN not in place or not self.in_temp(place)

    def folders_around(self, place: str, host: str) -> list:
        """`place` and the folders above it, up to the first one that can't be
        the work of one agent."""
        found = []
        while place.count("/") > 1 and not (
                re.fullmatch(HOME_OR_TOP, place) or self._holds_listed(f"{host}:{place}") if host else
                self._holds_listed(place) or _inside(self.home + "/", place) or _inside(self.root + "/", place)):
            found.append(place)
            place = os.path.dirname(place)
        return found

    def first_mentioned(self, folders: set) -> dict:
        """When the session, with its subagents, first had each of these in a
        command, a result or a message: as `runs/run1`, or the names of the folder,
        of the one it is in and of the one around that (`run1` alone could be
        anything, and so could `run1` and `runs` in a long text). Now, if never or
        if one of the first two names isn't known."""
        found, names = dict.fromkeys(folders, time.time()), {}  # names: parent -> {folder: (name, tests...)}
        for folder in folders:
            around, parent, name = ["", *folder.split("/")][-3:]
            if os.path.dirname(folder) == self.root or re.fullmatch(HOME_OR_TOP, os.path.dirname(os.path.dirname(folder))):
                around = ""  # two names are enough directly in the project, and for what `~/runs/run1` can stand for
            (name, is_name), (parent, is_parent), (_, is_path), (_, is_around) = map(
                _known, (name, parent, f"{parent}/{name}", around))
            if name and parent:
                names.setdefault(parent, {})[folder] = name, is_name, is_parent, is_path, is_around
        subagents = glob.escape(self.transcript.removesuffix(".jsonl")) + "/subagents/**/*.jsonl"
        for file in [self.transcript, *glob.glob(subagents, recursive=True)]:
            with contextlib.suppress(OSError), open(file, "rb") as lines:
                begin = _time_of(lines.readline()) or 0  # nothing in there is older, so it can't tell more about these
                missing = {parent: {folder: tests for folder, tests in inner.items() if found[folder] > begin}
                           for parent, inner in names.items()}
                missing = {parent: inner for parent, inner in missing.items() if inner}
                lines.seek(0)
                for line in lines if missing else ():
                    for parent in [parent for parent in missing if parent in line]:
                        for folder in [folder for folder, tests in missing[parent].items() if _mentions(line, *tests)]:
                            when = _time_of(line)
                            if when is not None:
                                found[folder] = min(found[folder], when)
                                del missing[parent][folder]
                        if not missing[parent]:
                            del missing[parent]
                    if not missing:
                        break
        return found

    def in_temp(self, directory: str | None) -> bool:
        return bool(directory) and any(_inside(os.path.realpath(directory), t) for t in self.temp)


def _time_of(line: bytes) -> float | None:
    """When this entry of a transcript was written."""
    try:
        return datetime.fromisoformat(str(json.loads(line)["timestamp"]).replace("Z", "+00:00")).timestamp()
    except (ValueError, KeyError, TypeError):
        return None


def _git_repo(directory: str) -> tuple:
    """(shared .git directory, top directory if a linked worktree) around `directory`."""
    while True:
        dot_git = os.path.join(directory, ".git")
        if os.path.isdir(dot_git):
            return os.path.realpath(dot_git), None
        if os.path.isfile(dot_git):
            try:
                with open(dot_git) as f:
                    match = re.match(r"gitdir:\s*(.+?)/worktrees/[^/]+/?\s*$", f.read())
            except OSError:
                match = None
            return (os.path.realpath(match.group(1)), directory) if match else (None, None)
        parent = os.path.dirname(directory)
        if parent == directory:
            return None, None
        directory = parent


# ---------------------------------------------------------------------------
# Shell commands
# ---------------------------------------------------------------------------

class CommandCheck:
    def __init__(self, area: WorkArea):
        self.area = area
        self.programs: set = set()  # that run, without the wrappers of commands checked here
        self.reasons: dict = {}  # those given in the command, in its order
        self.moves: list = []  # what `mv` did so far: (host, targets, sources)
        self.finds: dict = {}  # "ROOT/{}" -> a `find` command that lists what the one in the script deletes there
        self.unsure: list = []
        self.printable: tuple = ()  # SQL that is only text in a script: (text, host, reason)
        self.database = False  # whether another command may run what that prints
        self.hosts: dict = {}  # other machines it reaches: name -> ssh and its arguments up to the host

    def check(self, script: str, cwd: str):
        Scope(self.visit, [cwd]).run_text(script)
        asked = self.area.asked
        if "" in self.reasons:
            raise Blocked("write the reason behind `# ask user:`, it is for the user.")
        self.check_unsure()
        # Piped into a client: echo 'DROP TABLE ...' | psql
        if self.programs & DATABASE_CLIENTS and not any(SQL.match(change.kind) for change in asked):
            self._sql(script, "", next(iter(self.reasons), None))
        # and a script that prints it: python3 -c "print('DROP TABLE ...')" | ./manage.py dbshell
        elif self.printable and self.database:
            self._sql(*self.printable)
        # A command with a reason never runs without the user's answer, whatever it does.
        for reason in self.reasons:
            if reason not in {change.reason for change in asked}:
                self.area.ask("run", "", "", reason)
        if asked and self.programs - QUIET:
            self.area.ask("run")

    def visit(self, command, piped: bool = False):
        """`piped`: more arguments arrive on stdin (xargs)."""
        name, reason = command.name(), command.scope.reason
        if name not in WRAPPERS | CONTAINERS:
            self.programs.add(name)
        if reason is not None:
            self.reasons[reason] = None
        if name not in TEXT_ONLY | SCRIPTED:
            words = command.texts(1)
            texts = list(map(show, words + command.bodies))
            only_text = _only_text(name, words, command.bodies)
            for text in filter(SQL.search, texts):
                if only_text:
                    self.printable = self.printable or (text, command.scope.remote, reason)
                else:
                    self._sql(text, command.scope.remote, reason)
            if not only_text and DATABASE.search(" ".join([name, *texts[:len(words)]])):
                self.database = True
            # Comments in a script for another program: its stdin, or behind an option such as -c.
            for script in command.bodies + [word for option, word in zip(words, words[1:]) if option.startswith("-")]:
                self.reasons.update(dict.fromkeys(reasons_in(show(script))))
        if name == "rm":
            self._rm(command, piped)
        elif name == "mv":
            self._mv(command)
        elif name == "git":
            self._git(command)
        elif name in SHELLS:
            self._shell(command)
        elif name == "eval":
            for script in _joined(command.argv[1:]):
                command.scope.run_text(script)
        elif name == "ssh":
            self._ssh(command)
        elif name == "find":
            self._find(command)
        elif name == "tmux":  # send-keys / new-session "command line"
            for values in command.argv[2:]:
                if " " in values[0].strip():
                    command.scope.child().run_text(show_unknown(values[0]))
        elif name == "trap":
            for script in _joined(command.argv[1:2]):
                command.scope.child().run_text(script)
        elif name == "sbatch":  # the job runs on a compute node
            for index, values in enumerate(command.argv):
                if values[0].startswith("--wrap"):
                    script = values[0].partition("=")[2] or " ".join(v[0] for v in command.argv[index + 1:index + 2])
                    command.scope.child(remote=command.scope.remote or "sbatch").run_text(show_unknown(script))
        elif not name or name in WRAPPERS | CONTAINERS:  # $SUDO rm ...
            self._wrapper(command, name)

    def _confirm(self, operation: str, directory: str | None, host: str, reason: str | None, problem: str):
        """Something dangerous that only the user can agree to."""
        if not reason:
            raise Blocked(f"{problem} {HOW_TO_CONFIRM}")
        self.area.ask(operation, directory or "", host, reason)

    def _sql(self, text: str, host: str, reason: str | None):
        statement = re.search(SQL.pattern + r"[^;'\"\n]*", text, SQL.flags)
        if statement:
            self._confirm(" ".join(statement.group().split()), "", host, reason, NO_SQL)

    # -- looking at what is there --------------------------------------------

    def _look(self, script: str, host: str) -> str:
        """Output of a shell script that only reads, "" if it can't run there."""
        if host and host not in self.hosts:
            return ""
        argv = ["sh", "-c", script]
        if host:
            ssh, *arguments = self.hosts[host]
            argv = [ssh, "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", *arguments, f"sh -c {shlex.quote(script)}"]
        try:
            return subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  text=True, errors="replace", timeout=LOOK_SECONDS).stdout
        except (OSError, subprocess.TimeoutExpired):
            return ""

    def check_unsure(self):
        """An agent may delete what it made itself, and in the project also what
        others made, if one command doesn't delete more than LARGE of that."""
        elsewhere = [delete for delete in self.unsure if delete.hits is None]
        in_project = [delete for delete in self.unsure if delete.hits is not None]
        blocked = next(self._not_own(elsewhere), None)
        if not blocked and _large(in_project):
            others = list(self._not_own(in_project))
            blocked = others[0] if others == in_project or _large(others) else None
        if blocked:
            raise Blocked(blocked.problem)

    def _not_own(self, unsure: list):
        """Those of these deletes that hit something which the agent didn't make
        itself. It did if the thing, or a folder around it, has nothing in it that
        is older than its first mention in the session: what an agent finds, by
        `ls` or in a message, was there before that. What doesn't exist is fine, too.

        Older means last changed: not every file system tells when a file was
        made, and `chmod -R` renews the ctime of old ones. If it does tell, the
        thing itself must have been made since then, too. Edit replaces files, so
        a folder with one edited file has nothing old in it."""
        # The transcripts can have gigabytes, so not for what isn't there.
        around = {(delete.host, place): [] if _missing(place, delete.host) else
                  self.area.folders_around(place.rstrip("/"), delete.host)
                  for delete in unsure for place in delete.places}
        folders = {folder for inner in around.values() for folder in inner}
        mentioned = self.area.first_mentioned(folders) if folders else {}
        for host in {delete.host for delete in unsure}:
            deletes = [delete for delete in unsure if delete.host == host]
            script = ['there() { [ -e "$1" ] || [ -L "$1" ]; }',
                      'link() { for path; do [ ! -L "$path" ] || return 0; done; return 1; }',
                      'new() { from=$1 since=$2; shift 2; [ -z "$(stat -c %W "$@" 2>/dev/null | '
                      'awk "\\$1 > 0 && \\$1 < $from"; find "$@" ! -newermt "$since" -print -quit 2>&1)" ]; }']
            for index, place in ((i, place) for i, delete in enumerate(deletes) for place in delete.places):
                tests, no_link = [f"! there {_for_shell(place)}"], ""
                for folder in around[host, place]:
                    start = int(mentioned[folder] - CLOCK_MARGIN)
                    since = f"{start} '{time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime(start))}'"
                    # With a slash, find goes to what a link points to. It doesn't follow the links
                    # in there, so a folder above one says nothing about the place.
                    path = place if folder == place.rstrip("/") else folder + "/"
                    tests.append(f"{{ {no_link}new {since} {_for_shell(path)}; }}")
                    if path.endswith("/"):
                        no_link += f"! link {_for_shell(folder)} && "
                script.append(" || ".join([*tests, f"echo old {index}"]))
            seen = self._look("\n".join([*script, "echo end"]), host).splitlines()
            for index, delete in enumerate(deletes):
                if f"old {index}" in seen or "end" not in seen:
                    yield delete

    def _loses_work(self, checkouts: list, host: str, target: str = "HEAD") -> bool:
        """Whether one of these repositories may have uncommitted changes, or
        commits that aren't in `target`."""
        tests = []
        for checkout in dict.fromkeys(checkouts):
            git = f"git --no-optional-locks -C {shlex.quote(checkout or '/')}"
            tests += [f'[ -z "$({git} {look} 2>&1)" ]' for look in (
                "status --porcelain -uno", f"rev-list -n 1 HEAD --not {shlex.quote(show(target))} --")]
        return "fine" not in self._look(" && ".join([*tests, "echo fine"]), host).splitlines()

    # -- deletes -------------------------------------------------------------

    def _rm(self, command, piped: bool):
        words, flags, targets, options_done = command.texts(1), "", [], False
        for word in words:
            if word == "--" and not options_done:
                options_done = True
            elif word.startswith("--") and not options_done:
                flags += {"--recursive": "r", "--force": "f"}.get(word, "")
            elif word.startswith("-") and len(word) > 1 and not options_done:
                flags += word[1:].lower()
            else:
                targets.append(word)
        scope, verb = command.scope, "rm" if "r" not in flags else "rm -rf" if "f" in flags else "rm -r"
        plain = verb == "rm" and not scope.reason
        if piped and not plain:
            raise Blocked("rm gets its targets from a pipe, so they can't be checked. "
                          "List the paths in the rm command.")
        for target in targets:
            for directory in scope.directories:
                if not plain or "{}" in target:
                    self._delete(verb, target, directory, scope)
                elif (not target.startswith(UNKNOWN) and (directory or os.path.isabs(target)) and
                      self.area.plain_rm_matters(_normal(os.path.join(directory or "/", target), scope.remote), scope.remote)):
                    self._delete(verb, target, directory, scope, only_files=True)

    def _delete(self, verb: str, target: str, directory: str | None, scope: Scope, only_files: bool = False):
        """only_files: a plain `rm`, which can't remove a folder. In the project
        only the size matters then (.git/index.lock is fine), elsewhere the age."""
        shown = show(target)
        # An unknown part may turn out empty: judge what would be deleted then. A plain
        # `rm` deletes nothing if that leaves a folder, so there it has a name.
        path = target.replace(UNKNOWN, "x" if only_files else "")
        home = " Write out the home folder of the other machine, too, instead of ~ or $HOME." if scope.remote else ""
        if target.startswith(UNKNOWN) or not path:
            raise Blocked(f"can't tell what `{verb} {shown}` deletes: the path starts with a variable or "
                          f"command output. Write the path out literally.{home}")
        if not os.path.isabs(path):
            if directory is None:
                raise Blocked(f"can't tell what `{verb} {shown}` deletes: the directory it runs in is "
                              f"unknown. Use an absolute path.{home}")
            path = os.path.join(directory, path)
        head, glob, rest = _split_at_glob(path)
        # Only a pattern that begins with a dot finds names that do. `.*` finds `..`, too.
        hidden = show(glob) if glob[:1] == "." else ""
        folders = [part for part in (glob, *rest.split("/")) if part][:-1]
        if glob and (".." in rest.split("/")
                     or any(part[:1] == "." and fnmatch.fnmatchcase("..", show(part)) for part in folders)):
            raise Blocked(f"can't tell what `{verb} {shown}` deletes. Write the path out literally.")
        if not scope.remote and not scope.reason:  # with a reason, the user gets a list of what the globs find
            for place in _behind_links(os.path.join(directory or "/", target)):
                self._delete(verb, place, None, scope, only_files)
        if glob and not rest.strip("/") and not re.sub(f"[.{GLOB_CHARS}]", "", glob):
            path, whole = head, True      # dir/* empties dir
        elif glob:
            name = next((n for n in (".git", ".claude") if fnmatch.fnmatchcase(n, hidden)),
                        re.sub(f"[{GLOB_CHARS}]", "x", glob))
            path, whole = os.path.join(head, name, rest.strip("/")), False
        else:
            whole = path.endswith("/")
        path = _normal(path, scope.remote)
        written = _normal(os.path.join(directory or "/", shown), scope.remote)
        pattern = ""
        if not scope.remote and UNKNOWN not in target and unquoted("{") not in target:  # {1..9}: `glob` can't
            pattern = _pattern(_normal(os.path.join(directory or "/", target)))
        if target.endswith("/") and not scope.remote and (glob or os.path.islink(written)):
            # `rm -r link/` empties the folder behind the link
            written, pattern = written + "/" if glob else os.path.realpath(written), pattern and pattern + "/"
        problem = (self.area.remote_delete_problem(scope.remote, path, written, scope.reason) if scope.remote
                   else self.area.delete_problem(path, whole, written, scope.reason, pattern if pattern != written else ""))
        if not problem:
            return
        if HOW_TO_ASK not in problem and only_files:
            in_project = not scope.remote and _inside(os.path.realpath(written), self.area.root)
            problem = IF_LARGE if in_project else HOW_TO_ASK
        message = f"{verb} {shown}{'' if os.path.isabs(target) else f' (in {directory})'}: {problem}."
        if HOW_TO_ASK not in problem:
            unset = " and ".join(f"${name}" for name, values in scope.variables.items() if "" in values[1:])
            raise Blocked(f"if {unset} isn't set, {message}" if unset else message)
        behind_link = target.endswith("/")
        if glob and whole and not behind_link:
            places = [path + "/"]
        else:  # an unknown part may be anything or empty
            full, by_find, _ = os.path.join(directory or "/", target).partition("/{}")
            empty = full.replace(UNKNOWN, "")
            if only_files and empty.endswith("/"):
                empty = full  # X/$f: without a name there it is the folder X, which a plain `rm` leaves
            places = [_normal(p, scope.remote) + ("/" if whole or behind_link else "")
                      for p in dict.fromkeys([full, empty])]
            if by_find:  # the root of `find` and what it finds in there
                places += [place + "/" for place in places]
        moved = len(places)
        for place in places:  # mv data old; rm -rf old
            for host, moved_to, sources in self.moves:
                if host == scope.remote and any(_may_overlap(place, to) for to in moved_to):
                    places += [source for source in sources if source not in places]
        hits = self._hits(target, directory, verb.startswith("rm -r"), places[moved:]) if problem == IF_LARGE else None
        self.unsure.append(Unsure(scope.remote, places, message, hits))

    def _hits(self, target: str, directory: str | None, trees: bool, moved: list) -> list:
        """The files and folders on this machine that a delete hits. `trees`: folders
        go with what is in them. `moved`: what `mv` puts there before."""
        base, (root, by_find, _) = directory or "/", target.partition("/{}")
        search = self.finds.get(root + by_find)
        *found, end = self._look(f"cd {shlex.quote(base)} && {search}; echo end", "").split("\0") if search else [""]
        if end.strip() != "end":  # all that `find` could find
            literal = show(os.path.join(base, root))  # a glob that finds nothing stands for itself, as in the shell
            found = glob.glob(_pattern(os.path.join(base, root))) or [literal] * os.path.lexists(literal)
            trees = trees or bool(by_find)
        found = [os.path.join(base, path) for path in found]
        if not trees:
            found = [path for path in found if os.path.islink(path) or not os.path.isdir(path)]
        return found + [path for source in moved if source != "/" for path in glob.glob(_pattern(source))]

    def _mv(self, command):
        words = command.texts(1)
        paths = [word for word in words if word and not word.startswith("-")]
        for directory in command.scope.directories:
            # "/" stands for a place that isn't known. It isn't the agent's own.
            places = [_normal(os.path.join(directory or "/", path), command.scope.remote)
                      if path[0] != UNKNOWN and (directory or os.path.isabs(path)) else "/" for path in paths]
            targets = places if any(word.startswith(("-t", "--target")) for word in words) else places[-1:]
            self.moves.append((command.scope.remote, [to for to in targets if to != "/"], places))

    def _find(self, command):
        """`find ROOT... -exec COMMAND {} +` and `-delete` work on things below its roots."""
        words = command.texts(1)
        first = next((i for i, w in enumerate(words) if w[0] in "-(!" and w not in ("-H", "-L", "-P")), len(words))
        links, roots = ([w for w in words[:first] if (w[0] == "-") is option] for option in (True, False))
        deletes, runs, rest = False, [], iter(words[first:])
        listing, known = [], True  # the same expression, but it does nothing with what it finds
        for word in rest:
            if word in ("-exec", "-execdir", "-ok", "-okdir"):
                runs.append(list(itertools.takewhile(lambda w: w not in (";", "+"), rest)))
                listing.append("-print0")
                if any(re.match(r"-[a-zA-Z]*[rR]|--recursive", w) for w in runs[-1]):
                    listing.append("-prune")  # what is in a folder that `rm -r` removes isn't listed again
            elif word in FIND_ACTIONS:
                deletes |= word == "-delete"
                listing.append("-print0" if word == "-delete" else "-true")
                for _ in range(FIND_ACTIONS[word]):
                    next(rest, None)
            else:
                known &= UNKNOWN not in word
                listing.append(shlex.quote(show(word)))
        for root in roots or ["."]:
            found = os.path.join(root, "{}")
            self.finds[found] = " ".join(["find", *links, _for_shell(root), *listing]) if known else ""
            if deletes:
                for directory in command.scope.directories:
                    self._delete("find -delete", found, directory, command.scope)
            for argv in filter(None, runs):
                run = command.tail(0)
                run.argv = [[FOUND.sub(lambda _: found, w)] for w in argv]
                if run.name() in CHECKED:
                    self.visit(run)
                else:
                    self.programs.add(run.name())

    # -- git -----------------------------------------------------------------

    def _git(self, command):
        words, directories = command.texts(1), command.scope.directories
        while words and words[0].startswith("-"):
            option = words.pop(0)
            if option in ("-C", "-c", "--git-dir", "--work-tree", "--namespace") and words:
                value = words.pop(0)
                if option == "-C":
                    directories = [os.path.normpath(os.path.join(d or "/", value))
                                   if UNKNOWN not in value and (os.path.isabs(value) or d) else None
                                   for d in directories]
        if not words:
            return
        verb, args = words[0], words[1:]
        options = [a for a in args if a.startswith("-")]
        plain = [a for a in args if not a.startswith("-")]

        def has(letter: str, *long: str) -> bool:
            return any(o.startswith(long) if o.startswith("--") else letter in o[1:] for o in options)

        if verb == "push" and (has("f", "--force") or any(a.startswith("+") for a in plain)):
            raise Blocked("a forced git push can overwrite remote history. Ask the user to run it.")

        host, reason, checkouts = command.scope.remote, command.scope.reason, directories
        if host:
            directories = [self.area.root]  # a worktree session may reset its checkouts elsewhere, too
        elif all(self.area.in_temp(d) for d in directories):
            return

        def confirm(problem: str):
            self._confirm(show(" ".join(["git", *words])), checkouts[0], host, reason, problem)

        def discard(target: str = "HEAD"):
            if reason or self._loses_work(checkouts, host, target):
                confirm("that discards uncommitted changes or commits, and some may not be yours. "
                        "Take back only your own files, or use a worktree.")

        if verb == "reset" and "--hard" in options and not all("/.claude/worktrees/" in f"{d}/" for d in directories):
            discard(*plain[:1])
        if verb == "clean" and has("f", "--force") and not has("n", "--dry-run"):
            confirm("git clean -f permanently deletes untracked files.")
        unstages = verb == "restore" and has("S", "--staged") and not has("W", "--worktree")
        if verb in ("checkout", "restore") and "." in plain and not unstages:
            discard()

    # -- commands inside commands ---------------------------------------------

    def _wrapper(self, command, name: str):
        """Programs that run the command in their arguments."""
        for index in range(1, len(command.argv)):
            inner = command.tail(index)
            if inner.name() not in CHECKED:
                continue
            if name in CONTAINERS:
                inner.scope = command.scope.child(remote=f"{command.scope.remote} {name}".strip())
            piped = name in ("xargs", "parallel")
            if piped:  # xargs -I{} rm -rf dir/{}
                options = [show(values[0]) for values in command.argv[1:index]] + [""]
                mark = next((o[2:] or after for o, after in zip(options, options[1:]) if o.startswith("-I")), "{}")
                filled = [[v.replace(unquoted(mark), UNKNOWN).replace(mark, UNKNOWN) for v in values] for values in inner.argv]
                piped = filled == inner.argv
                inner.argv = filled
            self.visit(inner, piped)
            return
        self.programs.add(name)

    def _shell(self, command):
        """bash -c SCRIPT, or a script on stdin; `bash file.sh` isn't read."""
        for index, values in enumerate(command.argv[1:], 1):
            option = values[0]
            if option.startswith("--"):
                continue
            if option.startswith("-") and "c" in option:
                for script in command.argv[index + 1] if index + 1 < len(command.argv) else []:
                    command.scope.child(process=True).run_text(show_unknown(script))
                return
            if option.startswith("-") and "s" in option:
                break  # -s: stdin is the script, what follows are its arguments
            if not option.startswith(("-", "+")):
                self.programs.add(option)
                return
        for body in command.bodies:
            command.scope.child(process=True).run_text(body)

    def _ssh(self, command):
        """ssh [OPTIONS] HOST [OPTIONS] [COMMAND...]"""
        host, index = "", 1
        while index < len(command.argv):
            word = command.argv[index][0]
            if word.startswith("-"):
                index += 2 if len(word) == 2 and word[1] in SSH_OPTIONS_WITH_VALUE else 1
            elif not host:
                host, index = word, index + 1
            else:
                break
        remote, connect = command.scope.child(remote=host.rpartition("@")[2] or "ssh"), command.argv[:index]
        if host and not command.scope.remote and all(len(v) == 1 and UNKNOWN not in v[0] for v in connect):
            self.hosts[remote.remote] = [show(values[0]) for values in connect]
        if index < len(command.argv):
            for script in _joined(command.argv[index:]):
                remote.run_text(script, command.bodies)
        else:
            for body in command.bodies:
                remote.run_text(body)


def _missing(place: str, host: str) -> bool:
    """Whether there is surely nothing at this place."""
    return not host and not WILD.search(place) and not os.path.lexists(place.rstrip("/") or "/")


def _only_text(name: str, arguments: list, bodies: list) -> bool:
    """Whether a program with these arguments and stdin runs a script in another
    language that is in the command (`-c`, `-e`, stdin) and uses no database."""
    if any(UNKNOWN in word for word in arguments):
        return False
    arguments, inline = list(map(show, arguments)), False
    words = [name, *(arguments if name in WRAPPERS | CONTAINERS else [])]
    start = next((index for index, word in enumerate(words) if INTERPRETER.fullmatch(os.path.basename(word))), None)
    if start is None:
        return False
    for word in arguments[start:]:
        if re.fullmatch(r"-|-[a-zA-Z]*[ce]|--eval", word):
            inline = word != "-"
            break
        if not word.startswith("-"):
            return False  # a file, which isn't read
    script = "\n".join([*arguments, *map(show, bodies)])
    return (inline or bool(bodies)) and not DATABASE.search(script) and _loaded(script) <= TEXT_MODULES


def _loaded(script: str) -> set:
    """The modules that a script loads, as far as its text tells. Something that isn't
    the name of one stands for a file."""
    names = set()
    for package, modules, required, other, runs in LOADS.findall(script):
        names |= {name.split()[0].split(".")[0] for name in modules.split(",") if name.strip()}
        names |= {name for name in (package.split(".")[0], required, other, runs) if name}
    return names


def show_unknown(script: str) -> str:
    """A script taken from an argument: glob markers back to text, UNKNOWN kept."""
    return UNKNOWN.join(show(piece) for piece in script.split(UNKNOWN))


def _joined(argv: list) -> list:
    """The words as the one script eval/ssh would run (first value of each)."""
    return [show_unknown(" ".join(values[0] for values in argv))] if argv else []


def _normal(path: str, remote: str = "") -> str:
    """Without `..`. Behind a symlink that is the parent of what the link points
    to, which can only be seen on this machine."""
    if remote:
        return os.path.normpath(path)
    place = "/"
    for part in path.split("/"):
        if part == "..":
            place = os.path.dirname(os.path.realpath(place))
        elif part not in ("", "."):
            place = os.path.join(place, part)
    return place


def _large(deletes: list) -> bool:
    """Whether these hit more than LARGE, or too many files to add up in time."""
    end, size = time.monotonic() + LOOK_SECONDS, 0
    paths = list(dict.fromkeys(path for delete in deletes for path in delete.hits))
    while paths:
        path = paths.pop()
        with contextlib.suppress(OSError):
            status = os.lstat(path)
            if stat.S_ISDIR(status.st_mode):
                paths += [entry.path for entry in os.scandir(path)]
            else:
                size += status.st_size
        if size > LARGE or time.monotonic() > end:
            return True
    return False


def _behind_links(path: str) -> list:
    """The places behind symlinks to which a path leads whose folders aren't all
    known: other/x for */x if there is a link to other/."""
    folder, _, name = path.rpartition("/")
    known = WILD.split(folder)[0].rpartition("/")[0]
    really = os.path.realpath(known or "/").rstrip("/")
    found = []
    for match in glob.iglob(_pattern(folder)) if WILD.search(folder) else ():
        real = os.path.realpath(match)
        if real != really + match[len(known):] and os.path.isdir(real):
            found.append(os.path.join(real, name))
    return found


def _pattern(path: str) -> str:
    """A path with markers as a pattern for `glob` that matches at least the same."""
    # Every second piece is a wild one.
    return "".join((show(piece) if re.match(r"[*?[][^$]*$", show(piece)) else "*") if index % 2 else glob.escape(piece)
                   for index, piece in enumerate(re.split(f"({WILD.pattern})", path)))


def _for_shell(path: str) -> str:
    """A path with markers as a word of a shell script that matches at least the same."""
    return "*".join(map(shlex.quote, WILD.split(path)))


def _known(name: str) -> tuple:
    """The part of a file name, or of `folder/name`, that is known ("run_" for run_*),
    and a search for it in a transcript that doesn't find it in a longer name: run1
    isn't run10."""
    parts = WILD.split(name)
    known = max(parts, key=lambda part: ("/" in part, len(part)))
    text = re.escape(known.encode())
    # A line break is \n in there. What stands before the text is checked last: that is much faster.
    before = rb"(?:(?<![\w.-]%s)|(?<=\\[nrt]%s))" % (text, text) if known == parts[0] else b""
    after = rb"(?![\w-]|\.\w)" if known == parts[-1] else b""
    return known.encode(), re.compile(text + before + after).search


def _mentions(line: bytes, name: bytes, is_name, is_parent, is_path, is_around) -> bool:
    """See WorkArea.first_mentioned."""
    return name in line and bool(is_name(line) and is_parent(line) and (is_path(line) or is_around(line)))


def _may_overlap(a: str, b: str) -> bool:
    """Whether one of these paths with markers can be the other or in it."""
    a, b = (WILD.split(path)[0] if WILD.search(path) else path.rstrip("/") + "/" for path in (a, b))
    return a.startswith(b) or b.startswith(a)


def _split_at_glob(path: str) -> tuple:
    """("/a/b", "c*", "d") for /a/b/c*/d; (path, "", "") without a glob."""
    parts = path.split("/")
    for index, part in enumerate(parts):
        if any(g in part for g in GLOB_CHARS):
            return "/".join(parts[:index]) or "/", part, "/".join(parts[index + 1:])
    return path, "", ""


# Text rules for command lines the reader can't tokenize (unbalanced quotes):
# cruder, so they are only the fallback.
_FALLBACK = (
    (re.compile(r"\brm\s+-[a-zA-Z]*[rR]"), "rm -r"),
    (re.compile(r"git\s+push\s[^;&|\n]*(\s-f\b|--force)"), "a forced git push"),
    (re.compile(r"git\s+reset\s+--hard"), "git reset --hard"),
    (re.compile(r"git\s+clean\s+[^;&|\n]*-[a-zA-Z]*f"), "git clean -f"),
    (re.compile(r"git\s+(checkout\s+--\s+\.|restore\s+\.)"), "discarding all uncommitted changes"),
    (SQL, "DROP TABLE / TRUNCATE"),
)


def problem_with(tool_name: str, tool_input: dict, cwd: str, asked: list | None = None, root: str = "",
                 transcript: str = "") -> str | None:
    """Why this tool call must not run, or None. Changes that the user has to
    confirm first are added to `asked`. `root`: the project, if not CLAUDE_PROJECT_DIR.
    `transcript`: file of the session."""
    if tool_name == "Bash":
        script = tool_input.get("command") or ""
        try:
            CommandCheck(WorkArea(cwd, asked, root, transcript)).check(script, cwd)
        except Blocked as blocked:
            return str(blocked)
        except Exception:  # unreadable command line: judge it by its text
            found = [what for pattern, what in _FALLBACK if pattern.search(script)]
            if found or reasons_in(script):
                return (f"{(found or ['a question to the user'])[0]} in a command line that can't be parsed. "
                        "Split it into simpler commands.")
    elif tool_name in ("Write", "Edit", "MultiEdit"):
        path = tool_input.get("file_path") or ""
        if path and cwd:
            return WorkArea(cwd, asked, root).edit_problem(os.path.join(cwd, path))
    return None


def tell_tidier(data: dict) -> dict:
    """Its reply, which comes once the user has answered. Asks again after a restart."""
    import http.client
    import socket
    from urllib.parse import urlsplit

    url, body = urlsplit(sys.argv[2]), json.dumps(data)
    headers = {
        "Content-Type": "application/json",
        "X-Agent-Id": os.environ.get("TIDIER_AGENT_ID") or "",
        "X-Tmux-Pane": os.environ.get("TMUX_PANE") or "",
        "X-Hook-Nonce": os.environ.get("TIDIER_HOOK_NONCE") or "",
    }
    end = time.monotonic() + WAIT_SECONDS
    failed = 0
    while failed < RECONNECTS:
        start = time.monotonic()
        connection = http.client.HTTPConnection(url.hostname, url.port, timeout=max(0.1, end - start))
        try:
            connection.request("POST", url.path, body, headers)
            response = connection.getresponse()
            answer = response.read()
        except socket.timeout:
            raise Blocked("the user hasn't answered. Nothing was changed.")
        except (OSError, http.client.HTTPException):
            failed = 1 if time.monotonic() > start + 5 else failed + 1  # until now it was there
            time.sleep(1)
            continue
        if response.status != 200:
            raise Blocked(f"Tidier couldn't ask the user (HTTP {response.status}). Nothing was changed.")
        return json.loads(answer)
    raise Blocked("the user has to agree to this in Tidier, which can't be reached. Nothing was changed. "
                  "Try again later, or ask the user to do it.")


def ask_user(data: dict, changes: list) -> str:
    """Wait for the user's answer. Returns why the call must not run, or "" if it may."""
    if sys.argv[1:2] != ["--ask"]:
        return "the user has to agree to this, but this session has older hooks and can't ask. " \
               "Ask the user to restart Tidier, and this session if that doesn't help."
    changes = [change if change.pattern else change[:-1] for change in changes]
    answer = tell_tidier({**data, "changes": changes})
    return "" if answer["allow"] is True else answer["reason"]


def approve() -> str:
    """`--approve <url> <tool>...`: the card before each step of an agent that isn't on
    Auto, except for these tools (route_helpers.claude_command). The http hook asks for
    it, too, and both get the answer of one card. But Claude Code takes a hook that gets
    no answer for "no objection", so while Tidier restarts only this one holds the call."""
    data = json.load(sys.stdin)
    if data["tool_name"] in sys.argv[3:]:
        return ""
    said = tell_tidier(data).get("hookSpecificOutput") or {}
    if said.get("permissionDecision") not in ("allow", "deny"):
        return "Tidier doesn't know this session, so it couldn't ask the user. Nothing was changed."
    # Claude Code drops a reply with anything that it doesn't expect, and then the call runs.
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": said["permissionDecision"],
        "permissionDecisionReason": str(said.get("permissionDecisionReason") or "")}}))
    return ""


def _answer(question, *arguments) -> str:
    """Why the call must not run. An uncaught exception would let it run."""
    try:
        return question(*arguments)
    except Blocked as blocked:
        return str(blocked)
    except Exception as e:
        return f"couldn't ask the user: {e!r}. Nothing was changed."


def main() -> int:
    if sys.argv[1:2] == ["--approve"]:
        problem = _answer(approve)
    else:
        try:
            data = json.load(sys.stdin)
        except ValueError:
            return 0
        asked = []
        problem = problem_with(data.get("tool_name") or "", data.get("tool_input") or {}, data.get("cwd") or "", asked,
                               transcript=data.get("transcript_path") or "")
        if asked and not problem:
            problem = _answer(ask_user, data, asked)
    if problem:
        print(f"BLOCKED: {problem}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
