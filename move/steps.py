"""The steps of `./tidier move run`, in their order.

Each step can be repeated after a crash at any point: done() looks at the real
state, do() and undo() go on from whatever they find. Nothing is ever deleted:
what is in the way gets a dated name, and only links that we made go.
"""

import json
import os
import re
import socket
import sqlite3
import ssl
import subprocess
import time
import urllib.parse
import urllib.request

import convert
from convert import NOW, OLD
from journal import Journal, write

PARTS = ("backend", "frontend", "remote-mcp")
COUNTED = ("projects", "agents", "tasks", "messages")
# Everything else in the environment may come from the old installation.
KEPT_VARIABLES = ("HOME", "USER", "LOGNAME", "PATH", "LANG", "LC_ALL", "SHELL", "TERM", "PM2_HOME",
                  "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "TMUX_TMPDIR", "NVM_DIR")


class Trouble(Exception):
    """Its text is a sentence for people."""


def read(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8", errors="surrogateescape", newline="") as f:
            return f.read()
    except FileNotFoundError:
        return None


def clean(env: dict) -> dict:
    return {name: env[name] for name in KEPT_VARIABLES if name in env}


class Context:
    """The world that the steps work in. Tests put an invented one here."""

    def __init__(self, home: str, new: str, found: dict, dry: bool = False, log=print):
        """`found` is what look.find_old() says about the old installation."""
        self.home, self.new, self.dry, self.log = home, new, dry, log
        self.old, self.projects, self.ports = found["root"], found["projects"], found["ports"]
        self.env = dict(os.environ)
        self.journal = Journal(new)
        self.troubles: list = []
        self.patience = 90  # seconds until Tidier has to answer

    def run(self, command: list) -> subprocess.CompletedProcess:
        env = clean(self.env)
        try:
            return subprocess.run(command, env={**env, "HOME": self.home}, cwd=self.home, text=True, timeout=120,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except FileNotFoundError:
            return subprocess.CompletedProcess(command, 127, "", f"{command[0]} is not installed")

    def must(self, command: list) -> str:
        result = self.run(command)
        if result.returncode:
            raise Trouble(f"{' '.join(command)} failed: {(result.stderr or result.stdout).strip()[-300:]}")
        return result.stdout

    def port_in_use(self, port) -> bool:
        with socket.socket() as s:
            s.settimeout(1)
            return s.connect_ex(("127.0.0.1", port)) == 0

    def get(self, url: str) -> str:
        """The answer of our own server on this computer, whatever its certificate says."""
        with urllib.request.urlopen(url, timeout=5, context=ssl._create_unverified_context()) as answer:
            return answer.read().decode("utf-8", "replace")

    # ── what several steps need ──────────────────────────────────────

    def answers(self) -> bool:
        """The installation that runs on our ports answers, its page too."""
        try:
            health = json.loads(self.get(f"http://127.0.0.1:{self.ports['backend']}/api/health"))
            page = f"127.0.0.1:{self.ports['page']}/"
            try:
                self.get(f"https://{page}")
            except (OSError, ValueError):
                self.get(f"http://{page}")
        except (OSError, ValueError):
            return False
        return health.get("db") != "error"

    @property
    def database(self) -> str:
        """The same file before and after the move: afterwards the path leads through the
        link. Only between the two, after a power cut, there is no link yet."""
        old, new = (os.path.join(root, "data", "orchestrator.db") for root in (self.old, self.new))
        return new if os.path.exists(new) and not os.path.exists(old) else old

    def aside(self, path: str) -> str:
        return f"{path}.trial-{self.journal.data['stamp']}"

    def pm2(self) -> dict:
        """{name: (status, folder)} of all pm2 processes."""
        pm2_home = self.env.get("PM2_HOME") or os.path.join(self.home, ".pm2")
        if self.dry and not os.path.exists(os.path.join(pm2_home, "rpc.sock")):
            return {}  # asking would start pm2
        out = self.must(["pm2", "jlist"])
        for line in out.splitlines():
            if line.startswith("[{") or line.strip() == "[]":
                return {p["name"]: (p["pm2_env"]["status"], p["pm2_env"].get("pm_cwd") or "") for p in json.loads(line)}
        raise Trouble("pm2 didn't say what is running (pm2 jlist)")

    def ours(self, slug: str, root: str) -> list:
        """The names of an installation's processes that pm2 knows."""
        running = self.pm2()
        return [name for name in (f"{slug}-{part}" for part in PARTS)
                if name in running and inside(running[name][1], root)]

    @property
    def boot_list(self) -> str:
        return os.path.join(self.env.get("PM2_HOME") or os.path.join(self.home, ".pm2"), "dump.pm2")

    def boots(self, slug: str, root: str) -> bool:
        """pm2 starts this installation when the computer starts."""
        try:
            entries = json.loads(read(self.boot_list) or "[]")
        except ValueError:
            return False
        return any(p.get("name") in [f"{slug}-{part}" for part in PARTS] and inside(p.get("pm_cwd") or "/", root)
                   for p in entries)

    def trial_agents(self) -> list:
        """tmux sessions of agents that Tidier started."""
        sessions = self.run(["tmux", "list-sessions", "-F", "#{session_name}"]).stdout.split()
        return [s for s in sessions if re.fullmatch(rf"{NOW.prefix}[0-9a-f]{{8}}", s)]


def inside(path: str, root: str) -> bool:
    path, root = os.path.realpath(path), os.path.realpath(root)
    return path == root or path.startswith(root + "/")


def open_database(path: str, write_too: bool = False) -> sqlite3.Connection:
    if not os.path.exists(path):
        raise Trouble(f"There is no database at {path}")
    mode = "rw" if write_too else "ro"
    return sqlite3.connect(f"file:{urllib.parse.quote(path)}?mode={mode}", uri=True, timeout=30)


def query(path: str, sql: str) -> list:
    db = open_database(path)
    try:
        return db.execute(sql).fetchall()
    finally:
        db.close()


def count(path: str) -> dict:
    return {table: query(path, f"SELECT count(*) FROM {table}")[0][0] for table in COUNTED}


def structure(path: str) -> list:
    """The tables and columns: while they are the same, the old app can read the data."""
    tables = query(path, "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")
    return [[name, sorted(c[1] for c in query(path, f"PRAGMA table_info('{name}')"))] for name, in tables]


def wait_until(condition, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            return False
        time.sleep(0.5)
    return True


# ── the steps ────────────────────────────────────────────────────────

class Step:
    name = text = ""
    soft = False  # when it fails, the move goes on and says so at the end

    def done(self, ctx) -> bool:
        raise NotImplementedError

    def do(self, ctx):
        raise NotImplementedError

    def undo(self, ctx):
        pass


class Snapshot(Step):
    name, text = "snapshot", "Copy the database and check the copy"

    def path(self, ctx):
        return os.path.join(ctx.journal.folder, "orchestrator.db")

    def done(self, ctx):
        return os.path.exists(self.path(ctx))

    def do(self, ctx):
        unfinished = self.path(ctx) + ".unfinished"
        if os.path.exists(unfinished):
            os.remove(unfinished)  # our own, broken off
        source, copy = open_database(ctx.database), sqlite3.connect(unfinished)
        os.chmod(unfinished, 0o600)
        try:
            source.backup(copy)
            answer = copy.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            copy.close()
            source.close()
        if answer != "ok":
            raise Trouble(f"The database has a fault, so nothing was moved: {answer[:200]}")
        os.replace(unfinished, self.path(ctx))


class SaveFiles(Step):
    """Every file that later steps, or Tidier when it starts, will change."""
    name, text = "save files", "Save the settings files that will change"

    def paths(self, ctx) -> list:
        found = [os.path.join(ctx.home, ".claude", "settings.json")]
        for folder, in query(ctx.database, "SELECT path FROM projects ORDER BY path"):
            for name in (".mcp.json", ".claude/settings.local.json", ".claude/settings.json"):
                path = os.path.join(folder, name)
                if inside(path, folder):  # not a link out of the project
                    found.append(path)
        found = [os.path.realpath(path) for path in found]
        return list(dict.fromkeys(path for path in found if os.path.isfile(path)))

    def done(self, ctx):
        return "files" in ctx.journal.data

    def do(self, ctx):
        saved = {}
        os.makedirs(os.path.join(ctx.journal.folder, "files"), mode=0o700, exist_ok=True)
        for number, path in enumerate(self.paths(ctx)):
            copy = os.path.join("files", f"{number:03d}-{os.path.basename(path)}")
            write(os.path.join(ctx.journal.folder, copy), read(path))
            saved[path] = copy
        ctx.journal.set(files=saved)


class Stop(Step):
    """pm2 delete, not stop: a stopped process may come back. tmux and all agents go on."""

    def __init__(self, slug: str, text: str, root, ports):
        self.name, self.slug, self.text, self.root, self.ports = f"stop {slug}", slug, text, root, ports

    def done(self, ctx):
        return not ctx.ours(self.slug, self.root(ctx))

    def do(self, ctx):
        names = ctx.ours(self.slug, self.root(ctx))
        key = f"{self.slug} ran"
        if key not in ctx.journal.data:
            ctx.journal.set(**{key: names})
        for name in names:
            ctx.must(["pm2", "delete", name])
        busy = [port for port in self.ports(ctx) if not wait_until(lambda: not ctx.port_in_use(port), 30)]
        if busy:
            raise Trouble(f"Something still uses port {busy[0]}")

    def undo(self, ctx):
        before = ctx.journal.data.get(f"{self.slug} ran")
        if not before:
            return
        left = ctx.ours(self.slug, self.root(ctx))
        if left != before:
            for name in left:  # broken off between two of them
                ctx.must(["pm2", "delete", name])
            if self.slug == OLD.slug:
                hand_over_notes(ctx)
            ctx.must(["pm2", "start", os.path.join(self.root(ctx), "ecosystem.config.cjs")])
        ctx.must(["pm2", "save", "--force"])


NOTES = "/tmp"  # where the hooks of both apps note the sessions that begin


def hand_over_notes(ctx):
    """On the way back: agents that went over to another session (/clear) after Tidier's
    last look. The old app looks for such notes under its own name. It takes over
    whatever it finds, so `claude -p` that an agent ran (startup) must not get there."""
    def noted(*parts) -> str:
        return read(os.path.join(NOTES, NOW.prefix + os.path.join(*parts))) or ""

    for agent, pane in query(ctx.database, "SELECT id, tmux_pane FROM agents WHERE status NOT IN ('STOPPED', 'ERROR')"):
        session = noted(f"{agent}.newsession").strip()
        event = json.loads(noted("pending-unlinked", f"pane-{(pane or '').strip('%')}.json") or "{}")
        if event.get("source") in ("clear", "resume"):
            session = event["session_id"]
        if session:
            write(os.path.join(NOTES, f"{OLD.prefix}{agent}.newsession"), session)


class StopTrial(Stop):
    """Not at the next boot either: after a power cut it would start on data that
    are half moved. The old app would start too, and it can work with links."""

    def done(self, ctx):
        return super().done(ctx) and not ctx.boots(self.slug, self.root(ctx))

    def do(self, ctx):
        super().do(ctx)
        ctx.must(["pm2", "save", "--force"])


class Move(Step):
    """old/data becomes new/data, and old/data a link to it. A folder that is a
    link already stays, and Tidier gets a link to the same place.

    For a moment there is no old/data. After a power cut right then the old app
    starts with an empty one, so the journal knows which is the real one."""

    def __init__(self, name: str, old, new):
        self.name, self.text, self._old, self._new = f"move {name}", f"Move {name}", old, new

    def places(self, ctx):
        return self._old(ctx), self._new(ctx)

    def identity(self, path) -> list:
        info = os.stat(path)
        return [self.name, info.st_dev, info.st_ino]

    def is_real(self, ctx, path) -> bool:
        return os.path.exists(path) and ctx.journal.data.get("on its way") == self.identity(path)

    def done(self, ctx):
        old, new = self.places(ctx)
        if self.name not in ctx.journal.data["there"]:
            return True
        return os.path.exists(new) and os.path.realpath(old) == os.path.realpath(new)

    def do(self, ctx):
        old, new = self.places(ctx)
        if self.is_real(ctx, new):
            if os.path.lexists(old):
                set_aside(ctx, old)
        elif os.path.lexists(old):
            if os.path.islink(old) and not os.path.exists(old):
                raise Trouble(f"{old} is a link that leads nowhere")
            if os.path.lexists(new):
                set_aside(ctx, new)
            if os.path.islink(old):
                os.symlink(os.path.realpath(old), new)
                return
            ctx.journal.set(**{"on its way": self.identity(old)})
            os.rename(old, new)
        os.symlink(new, old)

    def undo(self, ctx):
        if self.name not in ctx.journal.data["there"]:
            return
        old, new = self.places(ctx)
        trial = ctx.aside(new)
        linked = os.path.realpath(old) == os.path.realpath(new)
        if os.path.islink(new) and linked:
            os.remove(new)
        elif os.path.exists(new) and (self.is_real(ctx, new) or not os.path.lexists(old) or os.path.islink(old) and linked):
            ctx.journal.set(**{"on its way": self.identity(new)})
            if os.path.islink(old):
                os.remove(old)
            elif os.path.lexists(old):
                set_aside(ctx, old)
            os.rename(new, old)
        if os.path.lexists(trial) and not os.path.lexists(new):
            os.rename(trial, new)


def set_aside(ctx, path: str):
    target, number = ctx.aside(path), 1
    while os.path.lexists(target):
        number += 1
        target = f"{ctx.aside(path)}-{number}"
    os.rename(path, target)


class Exclude(Step):
    """'data/' in .gitignore doesn't cover a link with that name: git would show
    the links as new files, and `git stash -u` would remove them."""
    name, text = "git exclude", "Tell git in the old folder to leave the links alone"

    def path(self, ctx):
        return os.path.join(ctx.old, ".git", "info", "exclude")

    def done(self, ctx):
        if not os.path.isdir(os.path.join(ctx.old, ".git")):
            return True
        text = read(self.path(ctx)) or ""
        return convert.exclude(text) == text

    def do(self, ctx):
        os.makedirs(os.path.dirname(self.path(ctx)), exist_ok=True)
        write(self.path(ctx), convert.exclude(read(self.path(ctx)) or ""), 0o644)
    # The lines do no harm after the way back.


class Marker(Step):
    """From now on Tidier takes the agents and the MCP server of the old one for its own (brand.py)."""
    name, text = "marker", "Note in the data where it came from"

    def path(self, ctx):
        return os.path.join(ctx.new, "data", "moved-from.json")

    def done(self, ctx):
        return os.path.exists(self.path(ctx))

    def do(self, ctx):
        write(self.path(ctx), json.dumps({"root": ctx.old, "time": ctx.journal.data["stamp"]}))

    def undo(self, ctx):
        if self.done(ctx):
            os.replace(self.path(ctx), os.path.join(ctx.journal.folder, "moved-from.json"))


class Settings(Step):
    """The old .env stays as it is."""
    name, text = "settings", "Write Tidier's settings (.env) from the old ones"

    def path(self, ctx):
        return os.path.join(ctx.new, ".env")

    def wanted(self, ctx) -> str:
        text, unknown = convert.env(read(os.path.join(ctx.old, ".env")) or "", ctx.ports, ctx.projects)
        if unknown:
            raise Trouble(f"I don't know these settings in the old .env: {', '.join(unknown)}")
        return text

    def done(self, ctx):
        return read(self.path(ctx)) == self.wanted(ctx)

    def do(self, ctx):
        text = self.wanted(ctx)
        if os.path.lexists(self.path(ctx)):
            set_aside(ctx, self.path(ctx))
        write(self.path(ctx), text)

    def undo(self, ctx):
        trial = ctx.aside(self.path(ctx))
        if os.path.lexists(self.path(ctx)) and (os.path.lexists(trial) or not ctx.journal.data["had .env"]):
            os.replace(self.path(ctx), os.path.join(ctx.journal.folder, "env-of-tidier"))
        if os.path.lexists(trial):
            os.rename(trial, self.path(ctx))


class ProjectFiles(Step):
    """The entries of the old app in Claude Code's settings and in the projects."""
    name, text = "project files", "Replace the old entries in the projects' settings"

    def changes(self, ctx) -> dict:
        found = {}
        for path in ctx.journal.data["files"]:
            text = read(path)
            change = convert.mcp if path.endswith(".mcp.json") else convert.settings
            wanted = None if text is None else change(text, ctx)
            if wanted is not None and wanted != text:
                found[path] = wanted
        return found

    def done(self, ctx):
        return not self.changes(ctx)

    def do(self, ctx):
        for path, text in self.changes(ctx).items():
            write(path, text, os.stat(path).st_mode & 0o777)

    def undo(self, ctx):
        """The saved entries come back. What else was changed since stays."""
        saved = ctx.journal.data.get("files", {})
        for path in dict.fromkeys([*saved, *SaveFiles().paths(ctx)]):
            now = read(path)
            original = read(os.path.join(ctx.journal.folder, saved[path])) if path in saved else None
            if now is None or now == original:
                continue
            try:
                text = without_tidier(now, original, ctx)
            except ValueError:
                ctx.log(f"    {path} isn't valid JSON, so it stays as it is")
                continue
            if text != now:
                write(path, text, os.stat(path).st_mode & 0o777)


def without_tidier(now: str, original: str | None, ctx) -> str:
    data, before = json.loads(now), json.loads(original or "{}")
    if not isinstance(data, dict) or not isinstance(before, dict):
        raise ValueError
    changed = json.loads(convert.settings(original or "{}", ctx) or original or "{}")
    for key in before:
        if key in data and data[key] == changed.get(key):
            data[key] = before[key]  # for example the rules for the old app's tools
    marks = (f"{ctx.new}/orchestrator/", "/api/hooks/", "TIDIER_")

    def is_own(entry) -> bool:
        return any(mark in json.dumps(entry) for mark in marks)

    if "mcpServers" in data or "mcpServers" in before:
        others = {k: v for k, v in (data.get("mcpServers") or {}).items() if not is_own(v)}
        data["mcpServers"] = {**(before.get("mcpServers") or {}), **others}
    if "hooks" in data or "hooks" in before:
        hooks, former = data.get("hooks") or {}, before.get("hooks") or {}
        merged = {}
        for event in dict.fromkeys([*former, *hooks]):
            old = former.get(event, [])
            groups = [*old, *(g for g in hooks.get(event, []) if g not in old and not is_own(g))]
            if groups or event in former:
                merged[event] = groups
        data["hooks"] = merged
        if not merged and "hooks" not in before:
            del data["hooks"]
    if original is not None and data == before:
        return original
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


class Nonces(Step):
    """The running agents have a proof from the old app that Tidier's hooks don't
    send. Without a row they count as agents from before that check."""
    name, text = "agents", "Let the running agents report to Tidier"

    def done(self, ctx):
        return not query(ctx.database, "SELECT 1 FROM agent_hook_nonces LIMIT 1")

    def do(self, ctx):
        db = open_database(ctx.database, write_too=True)
        try:
            with db:
                db.execute("DELETE FROM agent_hook_nonces")
        finally:
            db.close()

    undo = do  # the same in the other direction


class OldStartFile(Step):
    """Without it an old ./run.sh has nothing to start. git is told that the file is
    missing on purpose: else an agent that stashes its changes would bring it back."""
    name, text = "old start file", "Make sure that the old app isn't started by mistake"

    def places(self, ctx):
        path = os.path.join(ctx.old, convert.START_FILE)
        return path, f"{path}.moved"

    def tell_git(self, ctx, word: str):
        ctx.run(["git", "-C", ctx.old, "update-index", word, convert.START_FILE])  # it need not be a repository

    def done(self, ctx):
        return not os.path.exists(self.places(ctx)[0])

    def do(self, ctx):
        self.tell_git(ctx, "--skip-worktree")
        os.replace(*self.places(ctx))

    def undo(self, ctx):
        path, moved = self.places(ctx)
        if os.path.exists(moved) and not os.path.exists(path):
            os.rename(moved, path)
        self.tell_git(ctx, "--no-skip-worktree")


class Start(Step):
    name, text = "start", "Start Tidier with your data"

    def done(self, ctx):
        return "structure" in ctx.journal.data and len(ctx.ours(NOW.slug, ctx.new)) >= 2 and ctx.answers()

    def do(self, ctx):
        before = count(ctx.database)
        for name in ctx.ours(NOW.slug, ctx.new):
            ctx.must(["pm2", "delete", name])
        ctx.must(["pm2", "start", os.path.join(ctx.new, "ecosystem.config.cjs")])
        if not wait_until(ctx.answers, ctx.patience):
            raise Trouble("Tidier doesn't answer")
        after = count(ctx.database)
        for table in ("projects", "agents", "tasks"):
            if after[table] < before[table]:
                raise Trouble(f"Tidier shows {after[table]} {table}, but there were {before[table]}")
        ctx.journal.set(structure=structure(ctx.database))

    def undo(self, ctx):
        """The old app runs only if somebody started it after a way back that was broken
        off. It is started again when its data are back."""
        for name in ctx.ours(NOW.slug, ctx.new) + ctx.ours(OLD.slug, ctx.old):
            ctx.must(["pm2", "delete", name])
        if ctx.boots(NOW.slug, ctx.new):
            ctx.must(["pm2", "save", "--force"])  # after a power cut it must not start on data that are half back
        wait_until(lambda: not ctx.port_in_use(ctx.ports["backend"]), 30)


class SavePm2(Step):
    """Only now: until Tidier answers, a restart of the computer brings back the old app."""
    name, text = "start at boot", "Start Tidier instead of the old app when the computer starts"
    soft = True

    def done(self, ctx):
        return ctx.boots(NOW.slug, ctx.new) and not ctx.boots(OLD.slug, ctx.old)

    def do(self, ctx):
        ctx.must(["pm2", "save"])
        os.chmod(ctx.boot_list, 0o600)  # it holds the values of .env
    # The way back saves the list again when it starts the old app.


class TmuxUnit(Step):
    """The old service is only switched off for the next start: stopping it now
    could end the tmux server with all agents."""
    name, text = "tmux service", "Use Tidier's tmux service from the next start of the computer"
    soft = True

    def paths(self, ctx):
        folder = os.path.join(ctx.home, ".config", "systemd", "user")
        return [os.path.join(folder, f"{b.slug}-tmux.service") for b in (OLD, NOW)]

    def enabled(self, ctx, path) -> bool:
        return ctx.run(["systemctl", "--user", "is-enabled", os.path.basename(path)]).stdout.strip() == "enabled"

    def done(self, ctx):
        old, new = self.paths(ctx)
        return not os.path.exists(old) or self.enabled(ctx, new) and not self.enabled(ctx, old)

    def do(self, ctx):
        old, new = self.paths(ctx)
        if "tmux service was on" not in ctx.journal.data:
            ctx.journal.set(**{"tmux service was on": self.enabled(ctx, new)})
        if not os.path.exists(new):
            write(new, read(old).replace(OLD.name, NOW.name).replace(OLD.slug, NOW.slug), 0o644)
        ctx.must(["systemctl", "--user", "daemon-reload"])
        ctx.must(["systemctl", "--user", "enable", os.path.basename(new)])
        ctx.must(["systemctl", "--user", "disable", os.path.basename(old)])

    def undo(self, ctx):
        old, new = self.paths(ctx)
        if os.path.exists(old):
            ctx.run(["systemctl", "--user", "enable", os.path.basename(old)])
        if os.path.exists(new) and not ctx.journal.data.get("tmux service was on"):
            ctx.run(["systemctl", "--user", "disable", os.path.basename(new)])


def in_both(*parts) -> dict:
    return {"old": lambda ctx: os.path.join(ctx.old, *parts), "new": lambda ctx: os.path.join(ctx.new, *parts)}


MOVES = [
    Move("data", **in_both("data")),
    Move("backups", **in_both("backups")),
    Move("certs", **in_both("certs")),
    Move("logs", **in_both("logs")),
    Move("project-configs/registry.yaml", **in_both("project-configs", "registry.yaml")),
    Move(f"~/{OLD.folder}", lambda ctx: os.path.join(ctx.home, OLD.folder), lambda ctx: os.path.join(ctx.home, NOW.folder)),
]

STEPS = [
    Snapshot(),
    SaveFiles(),
    StopTrial(NOW.slug, f"Stop the trial of {NOW.name}", lambda ctx: ctx.new, lambda ctx: []),
    Stop(OLD.slug, f"Stop {OLD.name} (your agents go on)", lambda ctx: ctx.old,
         lambda ctx: [ctx.ports["backend"], ctx.ports["page"]]),
    Exclude(),
    *MOVES,
    Marker(),
    Settings(),
    ProjectFiles(),
    Nonces(),
    OldStartFile(),
    Start(),
    SavePm2(),
    TmuxUnit(),
]


def first_look(ctx) -> dict:
    """What the way back has to know about the state before the first change."""
    return {
        "old": ctx.old, "projects": ctx.projects, "ports": ctx.ports,
        "there": [move.name for move in MOVES if os.path.lexists(move.places(ctx)[0])],
        "had .env": os.path.lexists(os.path.join(ctx.new, ".env")),
    }


def old_is_there(ctx) -> bool:
    """Whether the old folder still holds the old app. Without it there is no way back."""
    path = os.path.join(ctx.old, convert.START_FILE)
    return os.path.exists(path) or os.path.exists(f"{path}.moved")


def obstacles(ctx) -> list:
    """What stands in the way, beside what look.report() finds."""
    found = []
    for path, missing in ((".venv/bin/python", "Python packages are"), ("frontend/dist/index.html", "page is")):
        if not os.path.exists(os.path.join(ctx.new, path)):
            found.append(f"{NOW.name} isn't fully installed yet: its {missing} missing. Start it once with ./tidier start.")
    if not os.path.exists(os.path.join(ctx.old, convert.START_FILE)):
        found.append(f"{ctx.old}/{convert.START_FILE} is missing, so there would be no way back.")
    if agents := ctx.trial_agents():
        found.append(f"Agents that you started in {NOW.name} are still running: {', '.join(agents)}. "
                     "Stop them first, because the data of the trial is set aside.")
    return found
