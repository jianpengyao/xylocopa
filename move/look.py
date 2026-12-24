"""Finds the old installation and says what a move would do. Only reads: no file
is made or changed, not even beside the database.
"""

import contextlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
from urllib.parse import quote

import convert
from convert import FOLDERS, NOW, OLD

import card_text  # of the app: the standard library is enough for it

PORTS = {"page": 3000, "backend": 8080, "remote": 8092}  # defaults of the old version
OLDEST = (0, 21, 0)  # the version whose data this one understands
LIVE = ("STARTING", "IDLE", "EXECUTING")
MARGIN = 500 * 1024 ** 2
_COMMANDS = ("run.sh", "upgrade.sh", "setup.sh", "install.js", "cleanup_orphans.py", "reset_password.py")


# --- The old installation ---

def read(path) -> str | None:
    try:
        with open(path, encoding="utf-8", errors="surrogateescape") as f:
            return f.read()
    except OSError:
        return None


def _json(path):
    try:
        return json.loads(read(path) or "null")
    except ValueError:
        return None


def env_values(text: str) -> dict:
    """The settings in a .env as ecosystem.config.cjs reads them. Never show them."""
    values = {}
    for line in text.splitlines():
        name, equals, value = line.strip().removeprefix("export ").partition("=")
        if equals and not name.startswith("#"):
            value = value.strip()
            if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            else:
                value = re.sub(r"(^|\s)\s*#.*$", "", value)
            values[name.strip()] = value.strip()
    return values


def _is_old(root) -> bool:
    if not os.path.isfile(os.path.join(root, "orchestrator", "main.py")):
        return False
    names = _json(os.path.join(root, "brand.json"))  # the old version has none
    return not isinstance(names, dict) or names.get("slug") == OLD.slug


def find_old(home) -> dict | None:
    """The old installation of this user, or None: the one that pm2 starts, else the
    one that Claude Code's hook names, else the one in the usual place."""
    home = os.fspath(home)
    found = []
    entries = _json(os.path.join(home, ".pm2", "dump.pm2"))
    for entry in entries if isinstance(entries, list) else ():
        if isinstance(entry, dict) and entry.get("name") == f"{OLD.slug}-backend":
            found.append(os.path.dirname(os.path.normpath(str(entry.get("pm_cwd") or "/"))))
    hook = re.search(r'"([^"]+?)/orchestrator/(?:routers/\.\./)?hooks/session-start\.sh',
                     read(os.path.join(home, ".claude", "settings.json")) or "")
    if hook:
        found.append(hook[1])
    found += [os.path.join(home, OLD.slug), os.path.join(home, f"{OLD.slug}-main")]
    root = next((path for path in found if _is_old(path)), None)
    return describe(root, home) if root else None


def describe(root, home) -> dict:
    root, home = os.path.realpath(root), os.fspath(home)
    values = env_values(read(os.path.join(root, ".env")) or "")

    def port(name, default):
        value = values.get(name, "")
        return int(value) if value.isdigit() else default

    projects = values.get("HOST_PROJECTS_DIR") or os.path.join(home, OLD.projects_folder)
    if projects.startswith("~/"):
        projects = os.path.join(home, projects[2:])
    package = _json(os.path.join(root, "package.json"))
    return {
        "name": OLD.name, "slug": OLD.slug, "root": root,
        "version": str(package.get("version") or "") if isinstance(package, dict) else "",
        "user": os.path.join(home, OLD.folder),
        "db": os.path.join(root, "data", "orchestrator.db"),
        "projects": projects,
        "ports": {"page": port("FRONTEND_PORT", PORTS["page"]), "backend": port("PORT", PORTS["backend"]),
                  "remote": port(f"{OLD.env[-1]}_REMOTE_MCP_PORT", PORTS["remote"])},
    }


# --- The database ---

def open_db(path) -> sqlite3.Connection:
    """The database, only to read, without a trace. An ordinary mode=ro would make the
    files -wal and -shm if they aren't there, and write marks into -shm if they are."""
    path = os.path.realpath(path)
    wal = path + "-wal"
    if not os.path.exists(wal) or not os.path.getsize(wal) and not os.path.exists(path + "-shm"):
        how = "immutable=1"  # nobody has it open
    elif os.path.exists(path + "-shm"):
        how = "readonly_shm=1"
    else:
        raise sqlite3.OperationalError(f"it was not closed properly. Start {OLD.name} once, then try again")
    db = sqlite3.connect(f"file:{quote(path)}?mode=ro&{how}", uri=True, timeout=10)
    db.row_factory = sqlite3.Row
    return db


def _count(db, table: str, where: str = "1") -> int:
    try:
        return db.execute(f"SELECT count(*) FROM {table} WHERE {where}").fetchone()[0]
    except sqlite3.OperationalError:
        return 0  # a version without this table


def open_cards(db) -> list[str]:
    """Names of the running agents that wait for an answer (mcp_remote._pending_cards)."""
    names, seen = [], set()
    for row in db.execute(
            "SELECT a.name, m.tool_use_id, m.metadata FROM messages m JOIN agents a ON a.id = m.agent_id "
            f"WHERE a.status IN {LIVE} AND a.project NOT LIKE '.%' AND m.metadata LIKE '%\"interactive\"%' "
            "AND m.created_at >= datetime('now', '-3 days') ORDER BY m.created_at DESC"):
        try:
            cards = json.loads(row["metadata"]).get("interactive") or []
        except (ValueError, AttributeError):
            continue
        for card in cards:
            call = card.get("tool_use_id") or row["tool_use_id"]
            if call not in seen:
                seen.add(call)
                waits = card.get("answer") in (None, "") or card_text.open_questions(card)
                if waits and row["name"] not in names:
                    names.append(row["name"])
    return names


def approved_at_work(db) -> list[str]:
    """Names of the agents at work whose steps the user approves. While no app runs, the
    hook that asks gets no answer, and Claude Code goes on without asking."""
    return [row["name"] for row in db.execute(
        f"SELECT name FROM agents WHERE status IN {LIVE} AND status != 'IDLE' AND NOT is_subagent AND NOT skip_permissions")]


NOBODY_ASKS = ("Agents at work whose steps you approve: {}. For some seconds nobody would ask you. "
               "Wait until they are done, or stop them.")


def counts(db) -> dict:
    """To show, and to compare before and after."""
    live = f"status IN {LIVE} AND NOT is_subagent"
    return {
        "projects": _count(db, "projects", "name NOT LIKE '.%'"),
        "archived": _count(db, "projects", "name NOT LIKE '.%' AND archived"),
        "chats": _count(db, "agents", "NOT is_subagent"),
        "messages": _count(db, "messages"),
        "tasks": _count(db, "tasks"),
        "running": _count(db, "agents", live),
        "working": _count(db, "agents", f"{live} AND status != 'IDLE'"),
    }


def project_folders(db) -> list[str]:
    """The folders of all projects, archived ones too, each once."""
    paths = [row[0] for row in db.execute("SELECT path FROM projects ORDER BY name") if row[0]]
    folders = {os.path.realpath(path): path for path in reversed(paths) if os.path.isdir(path)}
    return list(reversed(folders.values()))


# --- Files and processes ---

def git(folder, *words) -> str | None:
    """Output of a git command that only reads, or None if it fails."""
    done = subprocess.run(["git", "--no-optional-locks", "-C", folder, *words], capture_output=True, text=True,
                          errors="replace", stdin=subprocess.DEVNULL)
    return done.stdout if done.returncode == 0 else None


def changed_files(ctx, folders) -> list[dict]:
    """The files of projects that a move changes: {"path", "kind", "tracked"}."""
    files = []
    for folder in folders:
        for name, change in ((".mcp.json", convert.mcp), (".claude/settings.local.json", convert.settings)):
            path = os.path.join(folder, name)
            text = read(path)
            if text and change(text, ctx) is not None:
                files.append({"path": path, "kind": change.__name__, "tracked": bool(git(folder, "ls-files", "--", name))})
    return files


def processes(ctx) -> list[dict]:
    """All processes of this machine that can be read: {"pid", "cwd", "args"}."""
    proc = getattr(ctx, "proc", "/proc")
    if not os.path.isdir(proc):  # macOS
        done = subprocess.run(["ps", "-axwwo", "pid=,command="], capture_output=True, text=True, errors="replace")
        lines = [line.split(None, 1) for line in done.stdout.splitlines()]
        return [{"pid": int(line[0]), "cwd": "", "args": line[1].split()} for line in lines if len(line) == 2]
    found = []
    for pid in os.listdir(proc):
        if pid.isdigit():
            folder = os.path.join(proc, pid)
            with contextlib.suppress(OSError):  # ended meanwhile, or of another user
                args = (read(os.path.join(folder, "cmdline")) or "").split("\0")
                found.append({"pid": int(pid), "cwd": os.readlink(os.path.join(folder, "cwd")), "args": args[:-1]})
    return found


def _command_at_work(ctx) -> str | None:
    """A command that changes one of the two installations just now."""
    roots = [os.path.realpath(ctx.old), os.path.realpath(ctx.new)]
    for process in processes(ctx):
        args = process["args"]
        if args and re.match(r"(ba|z|da)?sh$|node|[Pp]ython", os.path.basename(args[0])):
            args = [arg for arg in args[1:] if not arg.startswith("-")]  # an editor with such a file open doesn't count
        for arg in args[:1]:
            path = os.path.normpath(os.path.join(process["cwd"], arg))
            if os.path.basename(path) in _COMMANDS and path.startswith(tuple(f"{root}/" for root in roots)):
                return path
    return next((path for root in roots if os.path.exists(path := os.path.join(root, ".git", "index.lock"))), None)


def _size(path) -> int:
    if os.path.isfile(path):
        return os.path.getsize(path)
    total = 0
    for folder, _, files in os.walk(path):
        for name in files:
            with contextlib.suppress(OSError):
                total += os.lstat(os.path.join(folder, name)).st_size
    return total


def _big(size: float) -> str:
    return f"{size / 1024 ** 3:.1f} GB" if size >= 1024 ** 3 / 10 else f"{size / 1024 ** 2:.0f} MB"


def _many(number: int, thing: str) -> str:
    return f"{number:,} {thing}{'' if number == 1 else 's'}"


def _version(text: str) -> tuple:
    return tuple(int(part) for part in re.findall(r"\d+", text)[:3])


# --- The report ---

def report(ctx) -> dict:
    """{"facts", "blockers"}: sentences for people. A move starts only without blockers."""
    facts, blockers = [], []
    env = getattr(ctx, "env", os.environ)
    if any(env.get(b.var("AGENT_ID")) for b in convert.brand.ALL) or env.get("CLAUDECODE"):
        blockers.append("This was started inside an agent. Open a terminal of your own and start it there.")
    if not ctx.old or not _is_old(ctx.old):
        blockers.append(f"There is no {OLD.name} here that could move.")
        return {"facts": facts, "blockers": blockers}
    old, root, new = describe(ctx.old, ctx.home), os.path.realpath(ctx.old), os.path.realpath(ctx.new)
    if os.path.exists(os.path.join(new, "data", "moved-from.json")):
        blockers.append(f"{OLD.name} has already moved to {new}.")
        return {"facts": facts, "blockers": blockers}

    facts.append(f"{OLD.name} {old['version']} is in {root}. {NOW.name} is in {new}.")
    if _version(old["version"]) < OLDEST:
        blockers.append(f"{OLD.name} is older than {'.'.join(map(str, OLDEST))}. Start ./upgrade.sh in {root} first.")
    if {os.stat(root).st_uid, os.stat(new).st_uid} != {os.getuid()}:
        blockers.append(f"{OLD.name} or {NOW.name} belongs to another user. Start this as the user who installed both.")
    if command := _command_at_work(ctx):
        blockers.append(f"{command} is at work. Wait until it is done.")

    _folders(ctx, old, new, facts, blockers)
    _data(ctx, old, new, facts, blockers)
    _settings(old, new, facts, blockers)
    return {"facts": facts, "blockers": blockers}


def _folders(ctx, old, new, facts, blockers):
    home = os.fspath(ctx.home)
    pairs = [(os.path.join(old["root"], name), new) for name in FOLDERS] + [(old["user"], home)]
    for path, target in pairs:
        if os.path.islink(path) and os.path.isdir(path):
            facts.append(f"{path} is a link to {os.path.realpath(path)}. That stays, and {NOW.name} gets a link to it too.")
        elif os.path.lexists(path) and not os.path.isdir(path):
            blockers.append(f"{path} is not a folder that can be opened.")
        elif not os.path.isdir(path):
            facts.append(f"{path} is not there, so there is nothing to move.")
        elif os.stat(path).st_dev != os.stat(target).st_dev:
            blockers.append(f"{path} is on another disk than {target}. The move only works on one disk.")
        else:
            facts.append(f"{path} moves ({_big(_size(path))}, on the same disk). A link stays in its place.")
    facts.append(f"The projects stay in {old['projects']}. That folder keeps its name.")

    free, needed = shutil.disk_usage(new).free, 0
    for end in ("", "-wal"):
        if os.path.exists(old["db"] + end):
            needed += os.path.getsize(old["db"] + end)
    facts.append(f"{_big(free)} are free. The copy of the database that is made first needs {_big(needed)}.")
    if free < needed + MARGIN:
        blockers.append(f"There is too little space: {_big(needed + MARGIN)} are needed, {_big(free)} are free.")


def _data(ctx, old, new, facts, blockers):
    try:
        with contextlib.closing(open_db(old["db"])) as db:
            n = counts(db)
            cards, approved = open_cards(db), approved_at_work(db)
            folders = project_folders(db)
    except (sqlite3.Error, OSError) as e:
        blockers.append(f"The database {old['db']} can't be read: {e}.")
        return
    facts.append(f"{_many(n['projects'], 'project')} ({n['archived']:,} archived), {_many(n['chats'], 'chat')} with "
                 f"{_many(n['messages'], 'message')}, and {_many(n['tasks'], 'task')} come along.")
    facts.append(f"Running agents: {n['running']}, of them at work: {n['working']}. They go on during the move.")
    if cards:
        blockers.append(f"Cards that wait for your answer: {len(cards)} ({'; '.join(cards)}). Answer them first.")
    else:
        facts.append("No card is waiting for your answer.")
    if approved:
        blockers.append(NOBODY_ASKS.format("; ".join(approved)))

    files = changed_files(ctx, folders)
    home_settings = os.path.join(ctx.home, ".claude", "settings.json")
    text = read(home_settings)
    if text and convert.settings(text, ctx) is not None:
        files.insert(0, {"path": home_settings, "tracked": False})
    facts.append(f"Files that change because they name hooks or tools of {OLD.name}: {len(files)}. Each is saved first.")
    facts += [f"  {file['path']}{' (in git, so git will show a change)' if file['tracked'] else ''}" for file in files]

    trial = os.path.join(new, "data", "orchestrator.db")
    if os.path.exists(trial):
        try:
            with contextlib.closing(open_db(trial)) as db:
                n = counts(db)
        except (sqlite3.Error, OSError) as e:
            facts.append(f"{NOW.name} has data of its own that can't be read ({e}). It is set aside, not deleted.")
            return
        facts.append(f"What {NOW.name} has from the trial is set aside, not deleted: {_many(n['projects'], 'project')}, "
                     f"{_many(n['chats'], 'chat')} and {_many(n['tasks'], 'task')}. The project folders stay where they are.")


def _settings(old, new, facts, blockers):
    text = read(os.path.join(old["root"], ".env"))
    if text is None:
        blockers.append(f"The settings {old['root']}/.env can't be read.")
        return
    converted, unknown = convert.env(text, old["ports"], old["projects"])
    if unknown:
        blockers.append(f"{old['root']}/.env has settings that {NOW.name} doesn't know: {', '.join(unknown)}. "
                        "Remove them or correct their names.")
    own = [name for name in env_values(text) if name.startswith(tuple(f"{b}_" for b in OLD.env)) and name not in unknown]
    if own:
        facts.append(f"Settings that get a new name and keep their value: {', '.join(own)}.")
    ports = old["ports"]
    facts.append(f"{NOW.name} takes over the ports: {ports['page']} for the page, {ports['backend']} for the backend, "
                 f"{ports['remote']} for Claude Duet. So your phone stays logged in.")
    linked = os.path.exists(os.path.join(old["root"], "data", "dropbox", "token.json"))
    facts.append("Dropbox is linked, and the link moves along." if linked else "Dropbox is not linked.")
