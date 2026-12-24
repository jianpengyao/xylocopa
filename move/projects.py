"""./tidier move projects check | run | back

After a move the projects are still in the folder with the old name. This gives it
the name that a new installation has, and leaves the old name as a link: agents at
work, scripts and old chats go on finding their files.

Both names lead to the projects all the time, so nothing breaks if the computer goes
off in between: the command goes on where it was. Nothing is deleted.
"""

import contextlib
import ctypes
import glob
import itertools
import json
import os
import re

import convert
import journal
import look
import steps
from cli import Log, ask, carry_out, refuse, show  # cli.py itself runs as __main__
from convert import NOW, OLD
from steps import read

COMMAND = f"./{NOW.slug} move projects"
USAGE = f"""Usage: {COMMAND} <command>

  check       Shows what would happen. Only reads.
  run         Gives the folder with your projects the name {NOW.projects_folder}. The old name
              leads there, too. {NOW.name} stops for some seconds, your agents go on.
  back        Undoes that.

  --yes       Don't ask before run and back"""
JOURNAL = "projects.json"
FORMER = [b.projects_folder for b in convert.brand.PREVIOUS]
COLUMNS = (("projects", "path"), ("cc_sessions", "project_path"))  # chats keep their text: the link leads on


# ── two names for one folder ─────────────────────────────────────────

def exchange(one: str, other: str) -> bool:
    """Two names change places in one go. False where the system can't do that."""
    try:
        rename_both = ctypes.CDLL(None).renameat2
    except AttributeError:  # macOS
        return False
    from_here, exchanged = -100, 2  # AT_FDCWD, RENAME_EXCHANGE
    return rename_both(from_here, os.fsencode(one), from_here, os.fsencode(other), exchanged) == 0


def leads(link: str, path: str) -> bool:
    return os.path.islink(link) and os.readlink(link) == path


def point(link: str, path: str):
    """A link, also in the place of another one."""
    temporary = f"{link}.move-tmp"
    with contextlib.suppress(FileNotFoundError):
        os.remove(temporary)
    os.symlink(path, temporary)
    os.replace(temporary, link)


def is_empty(path: str) -> bool:
    return os.path.isdir(path) and not os.path.islink(path) and not os.listdir(path)


def is_free(name: str, source: str, target: str) -> bool:
    """Nothing is there, or only a link that we made."""
    return not os.path.lexists(name) or leads(name, source) or leads(name, target)


def rename(ctx, source: str, target: str):
    """`source` gets the name `target`, and its own name becomes a link to that: in one
    go, so an agent that writes there just now finds the one or the other. (On the way
    back, `target` leads nowhere for some microseconds.) Broken off anywhere, it goes on
    from what it finds."""
    if not is_free(source, source, target):  # else it has its new name already
        if not is_free(target, source, target):
            if is_empty(target):
                os.rmdir(target)
            else:
                steps.set_aside(ctx, target)
        point(target, target)
        if exchange(source, target):
            return
        os.remove(target)
        os.rename(source, target)
    point(source, target)


def forget(ctx, link: str):
    """Nobody has used the new name yet: it goes, and what had it before comes back."""
    if os.path.islink(link):
        os.remove(link)
        if os.path.lexists(ctx.aside(link)):
            os.rename(ctx.aside(link), link)


def real(path: str) -> str:
    """Its place without links on the way there. The folder itself may be one."""
    return os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))


def pairs(source: str, target: str) -> list:
    return list(dict.fromkeys([(source, target), (real(source), real(target))]))


def rewrite(text: str, source: str, target: str, home: str) -> str:
    """The folder in a text, also as ~/..., but not ~/<folder>-2 or /mnt/~/<folder>."""
    ways = pairs(source, target)
    if source.startswith(home + "/"):
        ways.append((f"~{source[len(home):]}", f"~{target[len(home):]}"))
    for old, new in ways:
        text = re.sub(rf"(?<![\w.~/-]){re.escape(old)}(?![\w.-])", lambda _: new, text)
    return text


# ── the folders that Claude Code names after a path ──────────────────

def claude_name(path: str) -> str:
    """As session_cache.encode_project_path. Longer ones are cut and end in a number, so
    they stay as they are."""
    return re.sub(r"[^a-zA-Z0-9]", "-", path)


def is_from(folder: str, source: str) -> bool:
    """~/a-projects/b and ~/a/projects/b get the same name. The chats say which one it was."""
    for chat in itertools.islice(glob.iglob(os.path.join(glob.escape(folder), "*.jsonl")), 50):
        with contextlib.suppress(OSError, ValueError), open(chat, encoding="utf-8", errors="replace") as f:
            for line in itertools.islice(f, 50):
                found = re.search(r'"cwd":\s*("(?:[^"\\]|\\.)*")', line)
                path = json.loads(found[1]) if found else ""
                if claude_name(path) == os.path.basename(folder):
                    return f"{path}/".startswith(f"{source}/")
    return True


def chat_folders(root: str, source: str, target: str) -> list:
    """[(path now, path with the new name)] of the folders for projects in `source`."""
    source, target = real(source), real(target)
    beginning, found = claude_name(source), []
    for name in sorted(os.listdir(root)) if os.path.isdir(root) else ():
        path = os.path.join(root, name)
        if (f"{name}-".startswith(f"{beginning}-") and name == claude_name(name) and len(name) <= 200
                and os.path.isdir(path) and not os.path.islink(path) and is_from(path, source)):
            found.append((path, os.path.join(root, claude_name(target) + name[len(beginning):])))
    return found


# ── the steps ────────────────────────────────────────────────────────

class Rename(steps.Step):
    """The way back is the same with the two names exchanged."""

    def change(self, ctx, source: str, target: str):
        raise NotImplementedError

    def clear(self, ctx):
        """After a run that failed: links with the new name that nobody has used."""

    def do(self, ctx):
        self.change(ctx, ctx.source, ctx.target)

    def undo(self, ctx):
        self.change(ctx, ctx.target, ctx.source)
        if not ctx.journal.data.get("complete"):
            self.clear(ctx)


class Save(steps.SaveFiles):
    def paths(self, ctx):
        found = [*Settings().paths(ctx), *Worktrees().paths(ctx), Trust().path(ctx)]
        return [os.path.realpath(path) for path in found if os.path.isfile(path)]


class Chats(Rename):
    """Before the folder itself: until that has its new name, the old one leads here."""
    name, text = "chats", "Give the folders where Claude Code keeps the chats their new names"

    def root(self, ctx):
        return os.path.join(ctx.home, ".claude", "projects")

    def done(self, ctx):
        return not chat_folders(self.root(ctx), ctx.source, ctx.target)

    def change(self, ctx, source, target):
        for old, new in chat_folders(self.root(ctx), source, target):
            rename(ctx, old, new)

    def clear(self, ctx):
        root, (old, new) = self.root(ctx), (claude_name(real(path)) for path in (ctx.source, ctx.target))
        for name in os.listdir(root) if os.path.isdir(root) else ():
            path = os.path.join(root, name)
            if f"{name}-".startswith(f"{new}-") and is_free(path, os.path.join(root, old + name[len(new):]), path):
                forget(ctx, path)


class Folder(Rename):
    name, text = "folder", "Give the folder with the projects its new name, and leave the old one as a link"

    def done(self, ctx):
        return leads(ctx.source, ctx.target) and os.path.isdir(ctx.target)

    def change(self, ctx, source, target):
        rename(ctx, source, target)

    def clear(self, ctx):
        forget(ctx, ctx.target)


class Backups(Chats):
    """Nobody but the app looks there, so they need no links."""
    name, text = "backups", "The same for the backups of the chats"

    def root(self, ctx):
        return os.path.join(ctx.new, "backups", "session-cache")

    def change(self, ctx, source, target):
        for old, new in chat_folders(self.root(ctx), source, target):
            if os.path.lexists(new):
                steps.set_aside(ctx, new)
            os.rename(old, new)

    def clear(self, ctx):
        pass


class Database(Rename):
    name, text = "database", "Write the new paths into the database"

    def done(self, ctx):
        with contextlib.closing(steps.open_database(ctx.database)) as db:
            return not any(count(db, table, column, path) for table, column in COLUMNS for path, _ in pairs(ctx.source, ctx.target))

    def change(self, ctx, source, target):
        with contextlib.closing(steps.open_database(ctx.database, write_too=True)) as db, db:
            for table, column in COLUMNS:
                for old, new in pairs(source, target):
                    db.execute(f"UPDATE {table} SET {column} = ? || substr({column}, ?) WHERE {column} = ? OR substr({column}, 1, ?) = ?",
                               (new, len(old) + 1, old, len(old) + 1, f"{old}/"))


def count(db, table: str, column: str, path: str) -> int:
    """How many rows name this folder or something in it."""
    return db.execute(f"SELECT count(*) FROM {table} WHERE {column} = ? OR substr({column}, 1, ?) = ?",
                      (path, len(path) + 1, f"{path}/")).fetchone()[0]


class Texts(Rename):
    """Files with the path in their text."""

    def paths(self, ctx) -> list:
        raise NotImplementedError

    def changes(self, ctx, source, target) -> dict:
        texts = {os.path.realpath(path): read(path) for path in self.paths(ctx) if os.path.isfile(path)}
        wanted = {path: rewrite(text, source, target, ctx.home) for path, text in texts.items()}
        return {path: text for path, text in wanted.items() if text != texts[path]}

    def done(self, ctx):
        return not self.changes(ctx, ctx.source, ctx.target)

    def change(self, ctx, source, target):
        for path, text in self.changes(ctx, source, target).items():
            journal.write(path, text, os.stat(path).st_mode & 0o777)


class Settings(Texts):
    name, text = "settings", "Write the new path into .env and into the list of projects"

    def paths(self, ctx):
        return [os.path.join(ctx.new, ".env"), os.path.join(ctx.new, "project-configs", "registry.yaml")]


class Worktrees(Texts):
    """A repository and its worktrees name each other by path. The old paths still lead
    there, but git shows them."""
    name, text = "worktrees", "Write the new paths into the worktrees of git"
    soft = True

    def paths(self, ctx):
        found = []
        for folder, in steps.query(ctx.database, "SELECT path FROM projects ORDER BY path"):
            git = os.path.join(folder, ".git")
            records = glob.glob(os.path.join(glob.escape(git), "worktrees", "*", "gitdir"))
            if os.path.isfile(git):  # the project is a worktree itself
                records.append(os.path.join(folder, read(git).removeprefix("gitdir:").strip(), "gitdir"))
            for record in filter(os.path.isfile, records):
                found += [record, os.path.join(os.path.dirname(record), read(record).strip())]
        return found


class Trust(Rename):
    """Claude Code notes by path which folders you trust, and what it may do there. The old
    notes stay: agents at work use them until they end."""
    name, text = "trust", "Take along which projects you trust in Claude Code"
    soft = True

    def path(self, ctx):
        return os.path.join(ctx.home, ".claude.json")

    def done(self, ctx):
        return self.name in ctx.journal.data

    def undo(self, ctx):
        if ctx.journal.data.get("complete"):  # else nobody has used the new notes
            super().undo(ctx)

    def change(self, ctx, source, target):
        path = os.path.realpath(self.path(ctx))
        data = json.loads(read(path) or "{}")
        notes = data.get("projects") or {}  # not dumped with the letters as they are: half an emoji can't be written
        copies = {new + folder[len(old):]: note for old, new in pairs(source, target)
                  for folder, note in notes.items() if f"{folder}/".startswith(f"{old}/")}
        if copies:
            data["projects"] = {**notes, **copies}
            journal.write(path, json.dumps(data, indent=2), os.stat(path).st_mode & 0o777)
        ctx.journal.set(**{self.name: len(copies)})


class SavePm2(steps.SavePm2):
    text = "Start with the new path when the computer starts"

    def done(self, ctx):
        return "saved" in ctx.journal.data

    def do(self, ctx):
        super().do(ctx)
        ctx.journal.set(saved=True)


STEPS = [
    steps.Snapshot(),
    Save(),
    steps.Stop(NOW.slug, f"Stop {NOW.name} (your agents go on)", lambda ctx: ctx.new,
               lambda ctx: [ctx.ports["backend"], ctx.ports["page"]]),
    Chats(),
    Folder(),
    Backups(),
    Database(),
    Settings(),
    Worktrees(),
    Trust(),
    steps.Start(),
    SavePm2(),
]


# ── what stands in the way ───────────────────────────────────────────

def programs(ctx) -> list:
    """Command lines of what works in the folder, without Claude Code and open shells."""
    found = []
    for process in look.processes(ctx):
        args = process["args"]
        name = os.path.basename(args[0]) if args else ""
        idle = len(args) < 2 and re.fullmatch(r"-?\w*sh", name)
        if (name and not idle and name not in ("claude", "tmux") and "mcp_server.py" not in " ".join(args[:3])
                and process["cwd"] and steps.inside(process["cwd"], ctx.source)):
            found.append(" ".join(args))
    return sorted(found)


def contents(path: str) -> list:
    """What somebody put there. A trial of Tidier leaves its own hidden project and an empty one."""
    names = sorted(os.listdir(path)) if os.path.isdir(path) else [path]
    return [name for name in names if name != NOW.internal_project and not is_empty(os.path.join(path, name))]


def report(ctx) -> dict:
    """{"facts", "blockers"}, as look.report. Only reads."""
    source, target = ctx.source, ctx.target
    facts = [f"{source} gets the name {target}. The old name stays as a link, so agents at work, scripts and old chats still find their files."]
    blockers = []
    if not os.path.isdir(source):
        return {"facts": [], "blockers": [f"{source} isn't there."]}
    if os.path.ismount(source):
        blockers.append(f"{source} is a disk of its own, and its name comes from the settings of your system.")
    if not os.access(os.path.dirname(source), os.W_OK):
        blockers.append(f"You can't change names in {os.path.dirname(source)}.")
    if not is_free(target, source, target):
        if names := contents(target):
            blockers.append(f"{target} is there already, with {', '.join(names[:5])}{' and more' * (len(names) > 5)}. "
                            f"Move that to {source}, or give {target} another name.")
        else:
            facts.append(f"What a trial of {NOW.name} left in {target} is set aside, not deleted.")
    if steps.inside(ctx.new, source):
        blockers.append(f"{NOW.name} itself is in that folder.")
    moved = os.path.exists(os.path.join(ctx.new, "data", "moved-from.json"))
    if journal.Journal(ctx.new).load().get("state") in (journal.RUNNING, journal.GOING_BACK) or not moved and look.find_old(ctx.home):
        blockers.append(f"{OLD.name} has not moved to {NOW.name} yet, or only half. ./{NOW.slug} move check says more.")
    if command := look._command_at_work(ctx):
        blockers.append(f"{command} is at work. Wait until it is done.")

    with contextlib.closing(look.open_db(ctx.database)) as db:
        number = count(db, *COLUMNS[0], source)
        asking = [name for name, in db.execute(f"SELECT name FROM agents WHERE status IN {look.LIVE} AND NOT is_subagent AND NOT skip_permissions")]
    chats = chat_folders(Chats().root(ctx), source, target)
    facts.append(f"Projects in it: {number}. Folders where Claude Code keeps their chats: {len(chats)}. Those get new names, too.")
    if asking:
        facts.append(f"Running agents with Auto off: {'; '.join(asking)}. They will ask you more often, until you stop and resume them.")
    if running := programs(ctx):
        facts.append(f"Programs at work in it: {len(running)}. They go on, but one that compares paths may stumble. If it matters, wait until it is done.")
        facts += [f"  {line if len(line) <= 100 else line[:99] + '…'}" for line in running[:10]]
    return {"facts": facts, "blockers": blockers}


# ── the commands ─────────────────────────────────────────────────────

def half_done(state: str) -> str:
    if state == journal.RUNNING:
        return f"This was broken off in the middle. Both names work. {COMMAND} run finishes it, {COMMAND} back undoes it."
    return f"The way back was broken off in the middle. Both names work. {COMMAND} back finishes it."


def check(ctx) -> int:
    state = ctx.journal.load().get("state")
    if state == journal.MOVED:
        print(f"Your projects are in {ctx.target}, and {ctx.source} leads there. {COMMAND} back undoes that.")
        return 0
    if state:
        return refuse(half_done(state))
    found = report(ctx)
    return show(found["facts"], found["blockers"], STEPS, f"{COMMAND} run")


def run(ctx, options) -> int:
    ctx.journal.lock()
    state = ctx.journal.load().get("state")
    if state == journal.MOVED:
        return refuse(f"Your projects are already in {ctx.target}.")
    if state == journal.GOING_BACK:
        return refuse(half_done(state))
    if state == journal.RUNNING:
        if not ask("This was broken off in the middle. Finish it now?", options):
            return refuse("Nothing was changed.")
    else:
        found = report(ctx)
        if found["blockers"]:
            return refuse("Nothing was changed, because this stands in the way:", *(f"  - {b}" for b in found["blockers"]))
        print(*found["facts"], sep="\n")
        if not ask(f"{NOW.name} stops for some seconds. Start now?", options):
            return refuse("Nothing was changed.")
        ctx.journal.begin(source=ctx.source, target=ctx.target)
    ctx.log = Log(ctx)
    try:
        journal.forward(ctx, STEPS)
    except Exception as e:
        ctx.log(f"\n{e if isinstance(e, steps.Trouble) else repr(e)}\nSo everything goes back to the old name.")
        go_back(ctx)
        return 1
    ctx.log(f"\nDone. Your projects are in {ctx.target}, and {ctx.source} leads there.")
    for trouble in ctx.troubles:
        ctx.log(f"This didn't work: {trouble}")
    ctx.log(f"If something is wrong, {COMMAND} back undoes it. The log is in {ctx.journal.folder}.")
    return 0


def go_back(ctx):
    try:
        journal.backward(ctx, STEPS)
    except Exception as e:
        ctx.log(f"\nThe way back stopped: {e if isinstance(e, steps.Trouble) else repr(e)}\n"
                f"Nothing is lost, and both names work. {COMMAND} back tries again. The log is in {ctx.journal.folder}.")
        raise SystemExit(1) from None
    if ctx.journal.data.get(f"{NOW.slug} ran") and not steps.wait_until(ctx.answers, ctx.patience):
        ctx.log(f"\nYour projects are in {ctx.source} again, and {NOW.name} was started, but it doesn't answer yet. ./{NOW.slug} check says why.")
        raise SystemExit(1)
    ctx.log(f"\nYour projects are in {ctx.source} again.")


def back(ctx, options) -> int:
    ctx.journal.lock()
    state = ctx.journal.load().get("state")
    if not state:
        return refuse("The folder has no new name, so there is no way back to go.")
    if not ask(f"{NOW.name} stops for some seconds. Give the folder its old name again?", options):
        return refuse("Nothing was changed.")
    if state == journal.MOVED:
        ctx.journal.set(complete=True)
    ctx.log = Log(ctx)
    go_back(ctx)
    return 0


def context(home: str, root: str, dry: bool) -> steps.Context:
    now = look.describe(root, home, NOW)
    ctx = steps.Context(home, root, now, dry=dry)
    ctx.journal = journal.Journal(root, JOURNAL)
    begun = ctx.journal.load()
    ctx.source = begun.get("source") or os.path.normpath(now["projects"])
    ctx.target = begun.get("target") or os.path.join(os.path.dirname(ctx.source), NOW.projects_folder)
    return ctx


def main(words: list, home: str, root: str) -> int:
    """It may run inside an agent, as ./tidier update does: only the app stops, and nothing
    happens without --yes."""
    command, options = (words or [""])[0], words[1:]
    if command not in ("check", "run", "back") or set(options) - {"--yes"}:
        print(USAGE)
        return 2
    ctx = context(home, root, dry=command == "check")
    if not ctx.journal.state and os.path.basename(ctx.source) not in FORMER:
        print(f"Your projects are in {ctx.source}. That is no name from before, so there is nothing to do.")
        return 0
    if command == "check":
        return check(ctx)
    return carry_out({"run": run, "back": back}[command], ctx, options, half_done)
