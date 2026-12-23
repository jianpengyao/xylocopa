"""Programs that a project's own files start, and the user's permission for them.

A repository can make Claude Code run programs the moment an agent starts:
MCP servers in .mcp.json, hooks and other commands in .claude/settings.json,
plugins in .claude/skills. Claude Code has dialogs for some of these, but an
agent started from the web app has nobody at its terminal, so the launch
preflight (routers/agents.py) accepts them in advance. And with
--dangerously-skip-permissions, Claude Code starts MCP servers without asking.

Xylocopa asks instead. require_allowed() runs before every launch and lists
these programs. If the user has not allowed one of them, the launch fails with
ProgramsNotAllowed. The web app then shows the list, and launches again once
the user agrees (frontend/src/lib/projectPrograms.js).

Permission is per program (projects.allowed_programs), so one that is added or
changed later, for example by a git pull, is asked about again. Only the entry
in the configuration file counts: the script behind it can change without a
question.

What starts on its own was checked with Claude Code 2.1.354.
"""

import asyncio
import contextlib
import hashlib
import json
import logging
import math
import os
import re
import shlex
import subprocess
import threading
import time
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import asdict, dataclass

import yaml
from fastapi import HTTPException
from sqlalchemy.orm import Session

import brand
from config import CLAUDE_HOME, PORT
from models import Project
from outside_changes import HOOK_ARGUMENTS
from project_scaffolder import link_out_of_project

logger = logging.getLogger("orchestrator.project_programs")

# Our own folder, and the one of the installation whose data was moved here.
OWN_ROOTS = [root for root in (brand.ROOT, brand.FORMER_ROOT) if root]
_SERVER = "orchestrator/mcp_server.py"

# The file in a project that Xylocopa puts its hooks in.
AGENT_SETTINGS = ".claude/settings.local.json"

# Settings that name a command. Others are recognised by their shape: a name
# ending in "Helper", or an object with a "command".
_COMMAND_SETTINGS = {"awsAuthRefresh", "awsCredentialExport", "gcpAuthRefresh"}
# Settings that can switch off Xylocopa's approval and safety hooks.
_HOOK_SETTINGS = {"disableAllHooks", "allowedHttpHookUrls", "httpHookAllowedEnvVars"}

_MAX_FILE = 2 * 1024 * 1024
_MAX_FRONT_MATTER = 10_000
_MAX_DETAIL = 2000
_MAX_MARKDOWN_FILES = 2000
_MAX_MARKDOWN_DEPTH = 10

# `claude --worktree` fetches first when the last fetch is this old.
_CLAUDE_FETCHES_AFTER = 24 * 3600
_GIT_TIMEOUT = 5
_fetch_locks: defaultdict[str, threading.Lock] = defaultdict(threading.Lock)


@dataclass(frozen=True)
class Program:
    key: str     # identifies this exact entry in projects.allowed_programs
    title: str   # "Hook on SessionStart"
    detail: str  # the command line, address or value
    file: str    # ".claude/settings.json"


class ProgramsNotAllowed(HTTPException):
    """The launch would start programs that the user has not allowed."""

    def __init__(self, project: str, programs: list[Program]):
        self.message = (
            f"Not started: {project} brings programs that run on their own, and you "
            "have not allowed them yet. Start it from the web app to review them."
        )
        super().__init__(409, detail={
            "reason": "programs_not_allowed",
            "message": self.message,
            "project": project,
            "programs": [asdict(p) for p in programs],
        })


# ---- Where the files are ----

class _CannotCheck(Exception):
    """The file is there, but what it starts is unknown."""


class _Folder:
    """A checkout on disk."""

    def __init__(self, path: str):
        self._path = path

    def close(self):
        pass

    def read(self, rel: str) -> str | None:
        path = os.path.join(self._path, rel)
        if not os.path.isfile(path):
            return None
        try:
            with open(path, "rb") as f:
                return _decode(f.read(_MAX_FILE + 1))
        except OSError:
            return None  # Claude Code runs as the same user and can't read it either

    def names(self, rel: str) -> list[tuple[str, bool]]:
        """(name, is a folder) of everything in a folder."""
        try:
            with os.scandir(os.path.join(self._path, rel)) as entries:
                return sorted((e.name, e.is_dir()) for e in entries)
        except OSError:
            return []


class _Commit:
    """A commit, as a checkout of it would look (links are followed)."""

    def __init__(self, repo: str, commit: str):
        self._commit = commit
        self._git = subprocess.Popen(
            ["git", "cat-file", "--batch", "--follow-symlinks"], cwd=repo,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )

    def close(self):
        self._git.stdin.close()
        self._git.stdout.close()
        self._git.wait()

    def _object(self, rel: str) -> tuple[str, bytes, int]:
        """Type and content of a path, and the length of an object id in bytes."""
        if "\n" in rel:
            raise _CannotCheck("Its name has a line break.")
        self._git.stdin.write(os.fsencode(f"{self._commit}:{rel}\n"))
        self._git.stdin.flush()
        head = os.fsdecode(self._git.stdout.readline()).rstrip("\n")
        if not head or head.endswith(" missing"):
            return "missing", b"", 0
        # "<id> <type> <size>", or "<problem> <size>" for a link that leads
        # out of the commit or nowhere.
        *what, size = head.split(" ")
        data = self._git.stdout.read(int(size))
        self._git.stdout.read(1)
        if what == ["symlink"]:
            raise _CannotCheck(f"It is a link to {os.fsdecode(data)}, outside the project.")
        return what[-1], data, len(what[0]) // 2

    def read(self, rel: str) -> str | None:
        kind, data, _ = self._object(rel)
        return _decode(data) if kind == "blob" else None

    def names(self, rel: str) -> list[tuple[str, bool]]:
        kind, data, id_length = self._object(rel)
        found, at = [], 0
        while kind == "tree" and at < len(data):
            space, end = data.index(b" ", at), data.index(b"\0", at)
            mode, name = data[at:space], os.fsdecode(data[space + 1:end])
            found.append((name, mode in (b"40000", b"120000")))  # a folder, or a link that may lead to one
            at = end + 1 + id_length
        return found


def _decode(data: bytes) -> str:
    if len(data) > _MAX_FILE:
        raise _CannotCheck("It is larger than 2 MB. Allowing it covers whatever it starts.")
    return data.decode("utf-8-sig", errors="replace")


# ---- What the files start ----

class _Scan:
    def __init__(self, files: _Folder | _Commit, project_path: str):
        self.files = files
        self.project_path = project_path
        self.found: list[Program] = []

    def run(self) -> list[Program]:
        self.mcp_file(".mcp.json")
        self.settings(".claude/settings.json")
        self.settings(".claude/settings.local.json")
        for name, _ in self.names(".claude/skills"):
            self.skill(f".claude/skills/{name}")
        for folder in (".claude/agents", ".claude/commands"):
            for file in self.markdown(folder):
                self.front_matter(file)
        return self.found

    def add(self, title: str, detail: str, file: str, content):
        raw = json.dumps([title, file, content], sort_keys=True)
        if len(detail) > _MAX_DETAIL:
            detail = f"{detail[:_MAX_DETAIL]}… ({len(detail) - _MAX_DETAIL} more characters)"
        self.found.append(Program(
            key=hashlib.sha256(raw.encode()).hexdigest()[:32],
            title=_printable(title), detail=_printable(detail), file=_printable(file),
        ))

    def text(self, file: str) -> str | None:
        try:
            return self.files.read(file)
        except _CannotCheck as e:
            self.add("Unchecked file", str(e), file, str(e))
            return None

    def names(self, folder: str) -> list[tuple[str, bool]]:
        try:
            return self.files.names(folder)
        except _CannotCheck as e:
            self.add("Unchecked folder", str(e), folder, str(e))
            return []

    def json(self, file: str) -> dict:
        text = self.text(file)
        if not (text or "").strip():
            return {}
        try:
            data = json.loads(text)
        except (ValueError, RecursionError):
            self.add("Unchecked file", f"It is not valid JSON:\n{text}", file, text)
            return {}
        return data if isinstance(data, dict) else {}

    def mcp_file(self, file: str):
        self.mcp_servers(self.json(file).get("mcpServers"), file)

    def mcp_servers(self, servers, file: str):
        for name, server in servers.items() if isinstance(servers, dict) else ():
            if not self.is_own_server(server):
                self.add(f"MCP server {name}", _what_runs(server), file, server)

    def is_own_server(self, server) -> bool:
        """The entry that _write_mcp_config adds, or the one in our own repository."""
        own = [own_server(root) for root in OWN_ROOTS]
        if is_own_repository(self.project_path):
            own.append(own_server(""))
        return server in own

    def settings(self, file: str):
        for key, value in self.json(file).items():
            if key == "hooks":
                self.hooks(value, file)
            elif key == "env":
                for name, setting in value.items() if isinstance(value, dict) else ():
                    self.add(f"Environment variable {name}", str(setting), file, setting)
            elif key in ("enabledPlugins", "extraKnownMarketplaces"):
                title = "Plugin" if key == "enabledPlugins" else "Plugin source"
                for name, setting in value.items() if isinstance(value, dict) else ():
                    if setting:
                        self.add(f"{title} {name}", "" if setting is True else json.dumps(setting), file, setting)
            elif key in _HOOK_SETTINGS:
                if value is not False:
                    self.add(f"Setting {key}", f"{json.dumps(value)} (can switch off Xylocopa's own checks)", file, value)
            elif value and (key in _COMMAND_SETTINGS or key.endswith("Helper")
                            or isinstance(value, dict) and "command" in value):
                self.add(f"Setting {key}", _what_runs(value), file, value)

    def hooks(self, hooks, file: str):
        for event, groups in hooks.items() if isinstance(hooks, dict) else ():
            for group in groups if isinstance(groups, list) else [groups]:
                entries = group.get("hooks") if isinstance(group, dict) else None
                foreign = [h for h in (entries if isinstance(entries, list) else [group]) if not _is_own_hook(h)]
                if foreign and not _is_template_group(event, group):
                    for hook in foreign:
                        self.add(f"Hook on {event}", _what_runs(hook), file, hook)

    def skill(self, folder: str):
        """A skill, which is also a plugin if it has a manifest."""
        self.front_matter(f"{folder}/SKILL.md")
        manifest = f"{folder}/.claude-plugin/plugin.json"
        text = self.text(manifest)
        if text is not None:
            self.add(f"Plugin {folder.rsplit('/', 1)[1]}", "Can add hooks, MCP servers and commands.", manifest, text)
            hooks_file = f"{folder}/hooks/hooks.json"
            self.hooks(self.json(hooks_file).get("hooks"), hooks_file)
            self.mcp_file(f"{folder}/.mcp.json")

    def markdown(self, folder: str) -> list[str]:
        """Markdown files in a folder and its subfolders."""
        files, todo = [], [(folder, 1)]
        while todo:
            path, depth = todo.pop()
            if depth > _MAX_MARKDOWN_DEPTH or len(files) > _MAX_MARKDOWN_FILES:
                self.add("Unchecked folder", "It has too many files or subfolders to check. "
                         "Allowing it covers whatever they start.", folder, None)
                break
            for name, is_folder in self.names(path):
                if name.endswith(".md"):
                    files.append(f"{path}/{name}")
                if is_folder:
                    todo.append((f"{path}/{name}", depth + 1))
        return files

    def front_matter(self, file: str):
        """Hooks and MCP servers that a skill, subagent or command brings along."""
        first, _, rest = (self.text(file) or "").partition("\n")
        head, end, _ = rest.partition("---")
        if first.replace("\ufeff", "").rstrip() != "---" or not end:
            return
        try:
            if len(head) > _MAX_FRONT_MATTER:
                raise ValueError("too long")
            data = yaml.load(head, _FrontMatterLoader)
        except (yaml.YAMLError, ValueError, RecursionError):
            # Claude Code repairs some broken YAML. A backslash can spell a key.
            if re.search(r"hooks|mcpServers|\\", head):
                self.add("Unchecked file", f"Its front matter may have hooks or MCP servers:\n{head}", file, head)
            return
        if isinstance(data, dict):
            self.hooks(data.get("hooks"), file)
            servers = data.get("mcpServers")
            for some in servers if isinstance(servers, list) else [servers]:
                self.mcp_servers(some, file)


class _FrontMatterLoader(yaml.BaseLoader):
    """Every value is text, and there are no aliases: a few of them can stand
    for gigabytes."""

    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise yaml.YAMLError("alias")
        return super().compose_node(parent, index)


def is_own_repository(path: str) -> bool:
    return os.path.realpath(path) in [os.path.realpath(root) for root in OWN_ROOTS]


def own_server(root: str = brand.ROOT) -> dict:
    """The entry of our MCP server in .mcp.json."""
    return {"command": "python3", "args": [os.path.join(root, _SERVER)]}


def is_former_server(name: str, server) -> bool:
    """An entry of ours, or of an installation that is gone, under a former name of
    the app. One that is still there may run beside this one, and keeps its entry."""
    if name not in [b.slug for b in brand.PREVIOUS] or not isinstance(server, dict):
        return False
    path = next((str(arg) for arg in server.get("args") or [] if str(arg).endswith("/" + _SERVER)), None)
    return path is not None and (path in [os.path.join(root, _SERVER) for root in OWN_ROOTS] or not os.path.exists(path))


def _what_runs(entry) -> str:
    """How a hook, server or helper starts, for people to read."""
    if not isinstance(entry, dict):
        return entry if isinstance(entry, str) else json.dumps(entry)
    env, args = entry.get("env"), entry.get("args")
    words = [f"{name}=…" for name in env] if isinstance(env, dict) else []
    words += [str(entry[k]) for k in ("command", "url", "prompt") if entry.get(k)]
    words += [shlex.quote(str(a)) for a in args] if isinstance(args, list) else []
    if entry.get("headersHelper"):
        words.append(f"(headers from: {entry['headersHelper']})")
    return " ".join(words) or json.dumps(entry)


def _printable(text: str) -> str:
    """Show characters that could hide or reorder part of a command."""
    return "".join(c if c.isprintable() or c in "\n\t" else ascii(c)[1:-1] for c in text)


def _is_own_hook(hook) -> bool:
    """A hook that Xylocopa puts into settings.local.json (_agent_hooks)."""
    if not isinstance(hook, dict):
        return not hook
    if hook.get("type") == "http":
        return bool(re.fullmatch(rf"http://localhost:{PORT}/api/hooks/[\w-]+", str(hook.get("url"))))
    scripts = [os.path.join(root, "orchestrator", "hooks", "pretooluse-safety.py") for root in OWN_ROOTS]
    command = str(hook.get("command")).removesuffix(HOOK_ARGUMENTS)
    return hook.get("type") == "command" and os.path.normpath(command) in scripts


def _is_template_group(event: str, group) -> bool:
    """A hook that the user added to the template for all projects."""
    from routers.agents import _agent_hooks
    return group in _agent_hooks().get(event, [])


def find_programs(project_path: str, folders: Iterable[str] = (), commits: Iterable[str] = ()) -> list[Program]:
    """Programs started by the files of a project, of other checkouts of it, and of commits."""
    found: dict[str, Program] = {}

    def scan(files: _Folder | _Commit):
        with contextlib.closing(files):
            for program in _Scan(files, project_path).run():
                found.setdefault(program.key, program)

    for path in (project_path, *folders):
        scan(_Folder(path))
    for commit in commits:
        scan(_Commit(project_path, commit))
    return list(found.values())


# ---- What a launch reads ----

def _launch_programs(project_path: str, worktree: str | None, cwd: str | None) -> list[Program]:
    start, commits = cwd or project_path, set()
    if worktree:
        start = os.path.join(project_path, ".claude", "worktrees", worktree.replace("/", "+"))
        # Even if the folder exists: Claude Code makes a new worktree when git
        # no longer knows the old one.
        commits = _worktree_commits(project_path, fetch=True)
    return find_programs(project_path, _folders_up_to(project_path, start), commits)


def _folders_up_to(project_path: str, start: str) -> list[str]:
    """`start` and the folders above it, below the project. Claude Code looks
    for .mcp.json and .claude/agents in all of them, also from a worktree."""
    root, folder = os.path.realpath(project_path), os.path.realpath(start)
    if not folder.startswith(root + os.sep):
        return [] if folder == root else [folder]
    folders = []
    while folder != root:
        folders.append(folder)
        folder = os.path.dirname(folder)
    return folders


def _worktree_commits(repo: str, fetch: bool) -> set[str]:
    """Commits that `claude --worktree` may check out: the remote's default
    branch, or HEAD (without a remote, or with worktree.baseRef "head").
    `fetch` gets the newest one first, as Claude Code does for a new worktree.
    """
    if not _git(repo, "rev-parse", "--git-dir"):
        return set()
    remote = "refs/remotes/origin/"
    head = _git(repo, "symbolic-ref", "-q", f"{remote}HEAD")
    branch = head.removeprefix(remote) if head else next(
        (b for b in ("main", "master") if _git(repo, "rev-parse", "-q", "--verify", remote + b)), "main")
    if fetch and _git(repo, "config", "remote.origin.url"):
        _fetch(repo, branch)
    commits = {_git(repo, "rev-parse", "-q", "--verify", ref + "^{commit}") for ref in (remote + branch, "HEAD")}
    return commits - {None}


def _fetch(repo: str, branch: str):
    """Fetch unless that happened today, and keep Claude Code from fetching
    again: it would check out a commit that was not checked here."""
    fetch_head = os.path.join(repo, _git(repo, "rev-parse", "--git-path", "FETCH_HEAD") or ".git/FETCH_HEAD")
    with _fetch_locks[repo]:
        try:
            age = time.time() - os.path.getmtime(fetch_head)
        except OSError:
            age = math.inf
        if age < _CLAUDE_FETCHES_AFTER - 3600 or _git(repo, "fetch", "-q", "origin", branch) is not None:
            return
        # It failed. Five minutes without a fetch are enough for this launch,
        # and the next one tries again.
        logger.warning("Could not fetch %s in %s; new worktrees start from the last known commit", branch, repo)
        looks_like = time.time() - _CLAUDE_FETCHES_AFTER + 300
        with contextlib.suppress(OSError):
            open(fetch_head, "a").close()
            os.utime(fetch_head, (looks_like, looks_like))


def _git(repo: str, *args: str) -> str | None:
    """Output of a git command, None if it fails. Never waits for a password."""
    try:
        done = subprocess.run(
            ["git", *args], cwd=repo, stdin=subprocess.DEVNULL, capture_output=True,
            text=True, timeout=_GIT_TIMEOUT,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "SSH_ASKPASS_REQUIRE": "never"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


# ---- Permission ----

def settings_not_its_own(project_path: str) -> bool:
    """Whether Xylocopa's hooks for this project would land in a file that is
    not the project's: behind a link that came with the repository, or that
    leads to the settings of every project. A link that the user made, for a
    .claude folder kept somewhere else, is fine."""
    if not link_out_of_project(project_path, AGENT_SETTINGS):
        return False
    if os.path.realpath(os.path.join(project_path, AGENT_SETTINGS)).startswith(os.path.realpath(CLAUDE_HOME) + os.sep):
        return True
    tracked = _git(project_path, "ls-files", "--", ".claude", AGENT_SETTINGS)
    return bool({".claude", AGENT_SETTINGS} & set((tracked or "").splitlines()))


def _update_own_entries(project_path: str):
    """If the project was moved or synced, Xylocopa's hooks and MCP server in it
    can be those of another installation. Replace them instead of asking."""
    from routers.agents import _write_agent_hooks_config, _write_mcp_config
    _write_agent_hooks_config(project_path)
    _write_mcp_config(project_path)


async def require_allowed(project: Project, worktree: str | None = None, cwd: str | None = None):
    """Refuse a launch that would start a program the user has not allowed.

    `cwd` is where the session starts if that is not the project or `worktree`.
    """
    if worktree and (worktree.startswith("#") or "://" in worktree):
        # Claude Code would check out the pull request, whoever opened it.
        raise HTTPException(400, "A pull request can't be used as a worktree name.")
    if await asyncio.to_thread(settings_not_its_own, project.path):
        # Xylocopa doesn't write its hooks there, and an agent needs them.
        raise HTTPException(400, f"No agent can start in this project: {AGENT_SETTINGS} leads out of it. "
                                 "Replace the link by a file or folder of its own.")
    _update_own_entries(project.path)
    allowed = set(json.loads(project.allowed_programs or "[]"))
    programs = await asyncio.to_thread(_launch_programs, project.path, worktree, cwd)
    missing = [p for p in programs if p.key not in allowed]
    if missing:
        logger.info("Launch in %s held back: %s", project.name, ", ".join(p.title for p in missing))
        raise ProgramsNotAllowed(project.name, missing)


def allow(db: Session, project: Project, keys: list[str]):
    known = json.loads(project.allowed_programs or "[]")
    project.allowed_programs = json.dumps(list(dict.fromkeys(known + keys)))
    db.commit()
    logger.info("Programs allowed in %s: %d", project.name, len(keys))


def allow_existing(db: Session) -> list[Project]:
    """Let projects from before this check keep starting what they start now.

    Only those have NULL in allowed_programs (see init_db). Returns them.
    """
    projects = db.query(Project).filter(Project.allowed_programs.is_(None)).all()
    for project in projects:
        if os.path.isdir(project.path):
            _update_own_entries(project.path)
        worktrees = os.path.join(project.path, ".claude", "worktrees")
        starts = [worktrees] + [os.path.join(worktrees, name) for name, _ in _Folder(worktrees).names("")]
        folders = {f for start in starts for f in _folders_up_to(project.path, start)}
        programs = find_programs(project.path, sorted(folders), _worktree_commits(project.path, fetch=False))
        project.allowed_programs = json.dumps([p.key for p in programs])
        if programs:
            logger.info("%s keeps starting: %s", project.name, ", ".join(sorted({p.title for p in programs})))
    db.commit()
    return projects
