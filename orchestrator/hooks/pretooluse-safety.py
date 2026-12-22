#!/usr/bin/env python3
"""PreToolUse safety hook: deterministic guardrails for Xylocopa agents.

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
  - directories in XY_SAFETY_ALLOW_DIRS in Xylocopa's .env (comma-separated;
    host:/dir allows `ssh host "rm -rf /dir/a/b"`)

In XY_SAFETY_ASK_DIRS (written the same way) the user confirms each change: this
script tells Xylocopa what the call would change and waits. Xylocopa shows it in
the agent's chat (outside_changes.py) and answers when the user has. The call is
blocked unless that answer says "allow", also when Xylocopa can't be reached.
Claude Code's own "ask" isn't used: --dangerously-skip-permissions ignores it for
everything below a .claude folder, such as ~/.claude/skills.

Commands inside script files and other languages aren't read.
"""

from __future__ import annotations  # runs on whatever python3 the agent has

import fnmatch
import json
import os
import re
import sys
import time
from collections import namedtuple

_HERE = os.path.dirname(os.path.realpath(__file__))
sys.path[:0] = [_HERE, os.path.dirname(_HERE)]

import env_file  # noqa: E402
from shell_parse import GLOB_CHARS, UNKNOWN, Scope, show  # noqa: E402

ALLOW_DIRS_KEY = "XY_SAFETY_ALLOW_DIRS"
ASK_DIRS_KEY = "XY_SAFETY_ASK_DIRS"
TEMP_DIRS = ("/tmp", "/var/tmp")  # and $TMPDIR
ASK_USER = "If it is really needed, ask the user to do it"
ASK_ALLOW = f"{ASK_USER}, or to add the directory to {ASK_DIRS_KEY} or {ALLOW_DIRS_KEY} in Xylocopa's .env"
# Has to end before the timeout of the hook entry (routers/agents.py), a day:
# Claude Code runs the call when a hook times out.
WAIT_SECONDS = 86_400 - 600
RECONNECTS = 60  # one a second, while Xylocopa restarts

SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
# Programs that run the command given in their arguments.
WRAPPERS = {"sudo", "doas", "env", "nohup", "nice", "ionice", "timeout", "time", "stdbuf", "setsid",
            "exec", "command", "builtin", "xargs", "parallel", "watch", "flock", "srun"}
CONTAINERS = {"docker", "podman", "kubectl", "singularity", "apptainer"}
DATABASE_CLIENTS = {"sqlite3", "psql", "mysql", "mariadb", "duckdb"}
# Their argument or stdin is a script, checked command by command.
SCRIPTED = SHELLS | {"eval", "ssh", "tmux", "trap", "sbatch"}
CHECKED = SCRIPTED | WRAPPERS | CONTAINERS | DATABASE_CLIENTS | {"rm", "git", "find"}
SSH_OPTIONS_WITH_VALUE = set("BbcDEeFIiJLlmOoPpQRSWw")
# Programs that only store, print or search text: SQL in their arguments is
# not being run.
TEXT_ONLY = {"cat", "tee", "echo", "printf", "grep", "egrep", "fgrep", "rg", "sed", "awk", "head", "tail",
             "less", "wc", "sort", "uniq", "diff", "ls", "git", "gh", "find", "xargs", "cp", "mv", "mkdir",
             "touch", "chmod", "test", "[", "[[", "true", "false", ":", "cut", "tr", "jq", "set", "trap"}
NO_SQL = "destructive database operations (DROP TABLE / TRUNCATE) are prohibited."
SQL = re.compile(r"\b(DROP\s+TABLE|TRUNCATE\s+(?:TABLE|ONLY))\b", re.IGNORECASE)


class Blocked(Exception):
    pass


# A change the user has to confirm. kind: "edit" or "delete". path: absolute, on
# `host` if that is set; for a delete as the command has it, so it may contain a
# glob, "$?" (a variable) or "{}" (what find finds). ask_dir: the listed
# directory it is in.
Change = namedtuple("Change", "kind path ask_dir host")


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

    def __init__(self, cwd: str, asked: list | None = None, root: str = ""):
        home = os.path.expanduser("~")
        self.root = os.path.realpath(root or os.environ.get("CLAUDE_PROJECT_DIR") or cwd)
        self.asked = [] if asked is None else asked
        temp = [*TEMP_DIRS, *filter(None, [os.environ.get("TMPDIR")])]
        self.temp = {t for t in map(os.path.realpath, temp) if t != "/" and not _inside(home + "/", t)}
        self.allowed, self.ask = _listed(ALLOW_DIRS_KEY), _listed(ASK_DIRS_KEY)
        claude = os.path.realpath(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(home, ".claude"))
        # Files Claude Code itself keeps through Write/Edit: plan mode, memory.
        self.claude_files = re.compile(re.escape(claude) + r"/(plans|projects/[^/]+/memory)/")

    def edit_problem(self, path: str) -> str | None:
        """Why Write/Edit may not touch `path`, or None."""
        real = os.path.realpath(path)
        own = self.root if _inside(real, self.root) else None
        if self.claude_files.match(real) or (not own and self._shared_with_worktrees(real)):
            return None
        if self._ask_first("edit", real, real, own):
            return None
        if own or any(_inside(real, d) for d in self.temp | self.allowed):
            return None
        return f"{path} is outside this project ({self.root}). {ASK_ALLOW}."

    def _ask_first(self, kind: str, path: str, written: str, own: str | None = None, host: str = "") -> bool:
        """Note the change in `asked` if the user has to confirm it. Among the
        directories that hold `path` the innermost decides: the agent's `own`
        project or worktree, temp, allowed or ask."""
        place = f"{host}:{path}" if host else path
        around = {d for d in self.temp | self.allowed | self.ask if _inside(place, d)} | ({own} if own else set())
        inner = max(around, key=len, default=None)
        if inner not in self.ask or inner == own:
            return False
        change = Change(kind, written, inner, host)
        if change not in self.asked:
            self.asked.append(change)
        return True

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

    def delete_problem(self, target: str, whole_dir: bool, written: str) -> str | None:
        """Why `rm -rf` may not remove `target` (absolute), or None.
        whole_dir: follow a symlink at the end (`link/`, `link/*`).
        written: the target as the user should see it."""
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
        if self._ask_first("delete", real, written, top):
            return None
        if top:
            relative = real[len(top) + 1:]
            if relative == ".git" or relative.startswith(".git/"):
                return f"that is the repository's history. {ASK_USER}"
            if re.fullmatch(r"\.claude(/worktrees(/[^/]+)?)?", relative):
                return "other agents may be working there. Use `git worktree remove` for a finished worktree"
            return None
        if any(re.fullmatch(re.escape(t) + r"(/claude-[^/]+(/[^/]+)?)?", real) for t in self.temp):
            return "that holds every agent's scratchpad"
        if any(_inside(real, t) for t in self.temp) or any(_two_levels_below(real, d) for d in self.allowed):
            return None
        if real in self.ask:
            return f"that is the whole directory, not something in it. {ASK_USER}"
        for root in self.allowed:
            if real == root or _inside(real, root):
                return f"only folders at least two levels below {root} may be removed. {ASK_USER}"
        return f"it is outside this project, temp and the allowed directories. {ASK_ALLOW}"

    def remote_delete_problem(self, host: str, target: str, written: str) -> str | None:
        """The same for an absolute path on another machine."""
        if re.match(r"/(var/)?tmp/.", target) or self._ask_first("delete", target, written, host=host):
            return None
        if any(_two_levels_below(f"{host}:{target}", d) for d in self.allowed):
            return None
        return (f"it is on another machine. {ASK_USER}, or to add {host}:/its/parent/dir to {ASK_DIRS_KEY} or "
                f"{ALLOW_DIRS_KEY} in Xylocopa's .env")

    def in_temp(self, directory: str | None) -> bool:
        return bool(directory) and any(_inside(os.path.realpath(directory), t) for t in self.temp)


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
        self.programs: set = set()

    def check(self, script: str, cwd: str):
        Scope(self.visit, [cwd]).run_text(script)
        if SQL.search(script) and self.programs & DATABASE_CLIENTS:
            raise Blocked(NO_SQL)

    def visit(self, command, piped: bool = False):
        """`piped`: more arguments arrive on stdin (xargs)."""
        name = command.name()
        self.programs.add(name)
        if name not in TEXT_ONLY | SCRIPTED and any(SQL.search(show(t)) for t in command.texts(1) + command.bodies):
            raise Blocked(NO_SQL)
        if name == "rm":
            self._rm(command, piped)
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

    # -- rm -rf --------------------------------------------------------------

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
        if not ("r" in flags and "f" in flags):
            return
        if piped:
            raise Blocked("rm -rf gets its targets from a pipe, so they can't be checked. "
                          "List the paths in the rm command.")
        for target in targets:
            for directory in command.scope.directories:
                self._delete(target, directory, command.scope.remote)

    def _delete(self, target: str, directory: str | None, remote: str):
        shown = show(target)
        # An unknown part may turn out empty: judge what would be deleted then.
        path = target.replace(UNKNOWN, "")
        if target.startswith(UNKNOWN) or not path:
            raise Blocked(f"can't tell what `rm -rf {shown}` deletes: the path starts with a variable or "
                          "command output. Write the path out literally.")
        if not os.path.isabs(path):
            if directory is None:
                raise Blocked(f"can't tell what `rm -rf {shown}` deletes: the directory it runs in is "
                              "unknown. Use an absolute path.")
            path = os.path.join(directory, path)
        head, glob, rest = _split_at_glob(path)
        if glob and ".." in rest.split("/"):
            raise Blocked(f"can't tell what `rm -rf {shown}` deletes. Write the path out literally.")
        if glob and not rest.strip("/") and not re.sub(f"[.{GLOB_CHARS}]", "", glob):
            path, whole = head, True      # dir/* empties dir
        elif glob:
            name = next((n for n in (".git", ".claude") if fnmatch.fnmatchcase(n, show(glob))),
                        re.sub(f"[{GLOB_CHARS}]", "x", glob))
            path, whole = os.path.join(head, name, rest.strip("/")), False
        else:
            whole = path.endswith("/")
        path = os.path.normpath(path)
        written = os.path.normpath(os.path.join(directory or "/", shown))
        problem = (self.area.remote_delete_problem(remote, path, written) if remote
                   else self.area.delete_problem(path, whole, written))
        if problem:
            raise Blocked(f"rm -rf {shown} (in {directory}): {problem}." if not os.path.isabs(target)
                          else f"rm -rf {shown}: {problem}.")

    def _find(self, command):
        """`find ROOT... -exec COMMAND {} +` works on things below its roots."""
        words = command.texts(1)
        start = next((i for i, w in enumerate(words) if w in ("-exec", "-execdir", "-ok", "-okdir")), len(words))
        inner = [show_unknown(w) for w in words[start + 1:]]
        inner = inner[:next((i for i, w in enumerate(inner) if w in (";", "+")), len(inner))]
        roots = []
        for word in words[:start]:
            if word[0] not in "-(!":
                roots.append(word)
            elif roots or word not in ("-H", "-L", "-P"):
                break
        for root in roots or ["."] if inner else []:
            run = command.tail(0)
            run.argv = [[w.replace("{}", os.path.join(root, "{}"))] for w in inner]
            if run.name() in CHECKED:
                self.visit(run)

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
        if command.scope.remote:
            directories = [self.area.root]  # which checkout can't be told: go by the session
        elif all(self.area.in_temp(d) for d in directories):
            return
        if verb == "reset" and "--hard" in options and not all("/.claude/worktrees/" in f"{d}/" for d in directories):
            raise Blocked("git reset --hard is prohibited outside worktrees. Use a worktree for destructive resets.")
        if verb == "clean" and has("f", "--force") and not has("n", "--dry-run"):
            raise Blocked("git clean -f permanently deletes untracked files.")
        unstages = verb == "restore" and has("S", "--staged") and not has("W", "--worktree")
        if verb in ("checkout", "restore") and "." in plain and not unstages:
            raise Blocked(f"git {verb} . discards all uncommitted changes.")

    # -- commands inside commands ---------------------------------------------

    def _wrapper(self, command, name: str):
        """Programs that run the command in their arguments."""
        for index in range(1, len(command.argv)):
            inner = command.tail(index)
            if inner.name() not in CHECKED:
                continue
            if name in CONTAINERS:
                inner.scope = command.scope.child(remote=name)
            piped = name in ("xargs", "parallel")
            if piped:  # xargs -I{} rm -rf dir/{}
                options = [show(values[0]) for values in command.argv[1:index]] + [""]
                mark = next((o[2:] or after for o, after in zip(options, options[1:]) if o.startswith("-I")), "{}")
                plain = [[show_unknown(v) for v in values] for values in inner.argv]
                if any(mark in v for values in plain for v in values):
                    inner.argv = [[v.replace(mark, UNKNOWN) for v in values] for values in plain]
                    piped = False
            self.visit(inner, piped)
            return

    def _shell(self, command):
        """bash -c SCRIPT, or a script on stdin; `bash file.sh` isn't read."""
        for index, values in enumerate(command.argv[1:], 1):
            option = values[0]
            if option.startswith("--"):
                continue
            if option.startswith("-") and "c" in option:
                for script in command.argv[index + 1] if index + 1 < len(command.argv) else []:
                    command.scope.child().run_text(show_unknown(script))
                return
            if option.startswith("-") and "s" in option:
                break  # -s: stdin is the script, what follows are its arguments
            if not option.startswith(("-", "+")):
                return
        for body in command.bodies:
            command.scope.child().run_text(body)

    def _ssh(self, command):
        index = 1
        while index < len(command.argv) and command.argv[index][0].startswith("-"):
            option = command.argv[index][0]
            index += 2 if len(option) == 2 and option[1] in SSH_OPTIONS_WITH_VALUE else 1
        host = command.argv[index][0] if index < len(command.argv) else ""
        remote = command.scope.child(remote=host.rpartition("@")[2] or "ssh")
        if index + 1 < len(command.argv):
            for script in _joined(command.argv[index + 1:]):
                remote.run_text(script, command.bodies)
        else:
            for body in command.bodies:
                remote.run_text(body)


def show_unknown(script: str) -> str:
    """A script taken from an argument: glob markers back to text, UNKNOWN kept."""
    return UNKNOWN.join(show(piece) for piece in script.split(UNKNOWN))


def _joined(argv: list) -> list:
    """The words as the one script eval/ssh would run (first value of each)."""
    return [show_unknown(" ".join(values[0] for values in argv))] if argv else []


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
    (re.compile(r"\brm\s+(-[a-zA-Z]*r[a-zA-Z]*f|-[a-zA-Z]*f[a-zA-Z]*r)\b"), "rm -rf"),
    (re.compile(r"git\s+push\s[^;&|\n]*(\s-f\b|--force)"), "a forced git push"),
    (re.compile(r"git\s+reset\s+--hard"), "git reset --hard"),
    (re.compile(r"git\s+clean\s+[^;&|\n]*-[a-zA-Z]*f"), "git clean -f"),
    (re.compile(r"git\s+(checkout\s+--\s+\.|restore\s+\.)"), "discarding all uncommitted changes"),
    (SQL, "DROP TABLE / TRUNCATE"),
)


def problem_with(tool_name: str, tool_input: dict, cwd: str, asked: list | None = None, root: str = "") -> str | None:
    """Why this tool call must not run, or None. Changes that the user has to
    confirm first are added to `asked`. `root`: the project, if not CLAUDE_PROJECT_DIR."""
    if tool_name == "Bash":
        script = tool_input.get("command") or ""
        try:
            CommandCheck(WorkArea(cwd, asked, root)).check(script, cwd)
        except Blocked as blocked:
            return str(blocked)
        except Exception:  # unreadable command line: judge it by its text
            for pattern, what in _FALLBACK:
                if pattern.search(script):
                    return f"{what} in a command line that can't be parsed. Split it into simpler commands."
    elif tool_name in ("Write", "Edit", "MultiEdit"):
        path = tool_input.get("file_path") or ""
        if path and cwd:
            return WorkArea(cwd, asked, root).edit_problem(os.path.join(cwd, path))
    return None


def ask_user(data: dict, changes: list) -> str:
    """Wait for the user's answer. Returns why the call must not run, or "" if it may."""
    places = ", ".join(dict.fromkeys(c.ask_dir for c in changes))
    if sys.argv[1:2] != ["--ask"]:
        return (f"the user confirms changes in {places}, but this session has older hooks and can't ask. "
                "Ask the user to restart it.")
    import http.client
    import socket
    from urllib.parse import urlsplit

    url, body = urlsplit(sys.argv[2]), json.dumps({**data, "changes": changes})
    headers = {
        "Content-Type": "application/json",
        "X-Agent-Id": os.environ.get("XY_AGENT_ID") or "",
        "X-Tmux-Pane": os.environ.get("TMUX_PANE") or "",
        "X-Xy-Hook-Nonce": os.environ.get("XY_HOOK_NONCE") or "",
    }
    end = time.monotonic() + WAIT_SECONDS
    for _ in range(RECONNECTS):
        connection = http.client.HTTPConnection(url.hostname, url.port, timeout=max(0.1, end - time.monotonic()))
        try:
            connection.request("POST", url.path, body, headers)
            response = connection.getresponse()
            answer = response.read()
        except socket.timeout:
            return "the user hasn't answered. Nothing was changed."
        except (OSError, http.client.HTTPException):
            time.sleep(1)
            continue
        if response.status != 200:
            return f"Xylocopa couldn't ask the user (HTTP {response.status}). Nothing was changed."
        answer = json.loads(answer)
        return "" if answer["allow"] is True else answer["reason"]
    return (f"the user confirms changes in {places} in Xylocopa, which can't be reached. Nothing was changed. "
            "Try again later, or ask the user to do it.")


def main() -> int:
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return 0
    asked = []
    problem = problem_with(data.get("tool_name") or "", data.get("tool_input") or {}, data.get("cwd") or "", asked)
    if asked and not problem:
        try:
            problem = ask_user(data, asked)
        except Exception as e:  # an uncaught one would let the call run
            problem = f"couldn't ask the user: {e!r}. Nothing was changed."
    if problem:
        print(f"BLOCKED: {problem}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
