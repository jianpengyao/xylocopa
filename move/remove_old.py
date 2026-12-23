"""The end of a move: the folder of the old installation goes to the trash. Only
when nothing needs it any more, and only after the user has typed its name.

The projects folder and the link ~/.<old name> stay for good: old chats lead there.
"""

import contextlib
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from urllib.parse import quote

import look
from convert import FOLDERS, NOW, OLD, is_pm2_entry

# Made by programs, and made again when they are missing.
_GENERATED = {"node_modules", ".venv", "venv", "__pycache__", "dist", "dev-dist", ".pytest_cache", ".vite", *FOLDERS}


def _inside(path, root) -> bool:
    path, root = os.path.realpath(path), os.path.realpath(root)
    return path == root or path.startswith(root + "/")


def mentions(text: str, ctx) -> bool:
    """Whether a text names the old folder. ~/<old>-projects is another one."""
    old, home = os.path.normpath(os.fspath(ctx.old)), os.path.normpath(os.fspath(ctx.home))
    ways = {old, os.path.realpath(old)}
    if old.startswith(home + "/"):
        ways |= {beginning + old[len(home):] for beginning in ("~", "$HOME", "${HOME}")}
    return bool(re.search(rf"(?<![\w.-])(?:{'|'.join(map(re.escape, ways))})(?![\w-]|\.\w)", text))


def _worktrees(folder) -> list[str]:
    """Checkouts of a repository beside its main one, as far as they still exist."""
    lines = (look.git(folder, "worktree", "list", "--porcelain") or "").splitlines()
    paths = [line.removeprefix("worktree ") for line in lines if line.startswith("worktree ")]
    return [path for path in paths[1:] if os.path.isdir(path)]


def _output(*command) -> str:
    if not shutil.which(command[0]):
        return ""
    return subprocess.run(command, capture_output=True, text=True, errors="replace", stdin=subprocess.DEVNULL).stdout


def check(ctx) -> dict:
    """{"facts", "blockers"}, as look.report. Only reads."""
    facts, blockers = [], []
    old, new, home = os.path.normpath(os.fspath(ctx.old)), os.path.realpath(ctx.new), os.fspath(ctx.home)
    moved = look._json(os.path.join(new, "data", "moved-from.json"))
    if not isinstance(moved, dict) or os.path.realpath(moved.get("root") or "/") != os.path.realpath(old):
        return {"facts": facts, "blockers": [f"{OLD.name} has not moved to {NOW.name} yet. Start ./{NOW.slug} move run first."]}
    if os.path.islink(old) or not os.path.isdir(old):
        return {"facts": facts, "blockers": [f"{old} is not a folder, so there is nothing to remove."]}

    _data(old, new, home, blockers)
    _users(ctx, old, new, home, facts, blockers)
    _git(old, facts, blockers)
    if not blockers:
        facts.append(f"Nothing uses {old} any more, and all commits in it are on GitHub too.")
    return {"facts": facts, "blockers": blockers}


def _data(old, new, home, blockers):
    user = os.path.join(home, OLD.folder)
    for path in [*(os.path.join(old, name) for name in FOLDERS), user]:
        if os.path.lexists(path) and not os.path.islink(path):
            blockers.append(f"{path} is still a real folder and not a link. It may hold data that is nowhere else.")
    registry = os.path.join(old, "project-configs", "registry.yaml")
    if os.path.lexists(registry) and not os.path.islink(registry):
        blockers.append(f"{registry} is still here. It belongs to {NOW.name} now.")
    for path in [*(os.path.join(new, name) for name in (*FOLDERS, ".env", "project-configs")), user]:
        if os.path.lexists(path) and _inside(path, old):
            blockers.append(f"{path} leads into {old}, so {NOW.name} still needs that folder.")


def _name(program: str) -> str:
    return "pm2" if program.startswith("PM2 ") else os.path.basename(program)


def _users(ctx, old, new, home, facts, blockers):
    used = [p for p in look.processes(ctx) if p["pid"] != os.getpid()
            and (p["cwd"] and _inside(p["cwd"], old) or any(mentions(arg, ctx) for arg in p["args"]))]
    if used:
        names = sorted({_name((p["args"] or ["?"])[0]) for p in used})
        blockers.append(f"Processes that use {old}: {len(used)} ({', '.join(names)}). Stop and resume each agent that was "
                        "running during the move. The rest, such as tmux and pm2, lets go of the folder when the computer "
                        "starts again.")

    files = [os.path.join(home, *path.split("/")) for path in
             (".claude/settings.json", ".claude/settings.local.json", ".claude.json", ".mcp.json")]
    try:
        with contextlib.closing(look.open_db(os.path.join(new, "data", "orchestrator.db"))) as db:
            folders = look.project_folders(db)
    except (sqlite3.Error, OSError) as e:
        blockers.append(f"The projects can't be checked, because the database can't be read: {e}.")
        folders = []
    committed = []
    for folder in folders:
        if os.path.realpath(folder) == os.path.realpath(old):
            blockers.append(f"It is also your project {os.path.basename(folder)}, and the chats there need it. "
                            f"You can keep it, it does no harm. Or delete that project in {NOW.name} first.")
            continue
        if _inside(folder, old):
            blockers.append(f"The project {folder} lies in {old}. Move it first.")
            continue
        if mentions(look.git(folder, "show", "HEAD:./.mcp.json") or "", ctx):
            committed.append(folder)
        for checkout in [folder, *_worktrees(folder)]:
            files += [os.path.join(checkout, name) for name in
                      (".mcp.json", ".claude/settings.json", ".claude/settings.local.json")]
    if committed:
        facts.append(f"The last commit of these projects still names {old} in .mcp.json, and new worktrees get that. "
                     f"Commit the changed file there: {', '.join(committed)}.")
    units = os.path.join(home, ".config", "systemd", "user")
    agents = os.path.join(home, "Library", "LaunchAgents")
    for place in (units, agents):
        if os.path.isdir(place):
            files += [os.path.join(place, name) for name in sorted(os.listdir(place))]
    hits = [path for path in files if mentions(look.read(path) or "", ctx)]
    # Claude Code's own list of folders in ~/.claude.json does no harm.
    state = os.path.join(home, ".claude.json")
    if state in hits and not _servers_mention(look._json(state), ctx):
        hits.remove(state)
    if hits:
        blockers.append(f"Files that still name {old}: {', '.join(hits)}.")

    names = [name for name, value in look.env_values(look.read(os.path.join(new, ".env")) or "").items()
             if mentions(value, ctx)]
    if names:
        blockers.append(f"Settings in {new}/.env that still name {old}: {', '.join(names)}.")

    entries = look._json(os.path.join(home, ".pm2", "dump.pm2"))
    if isinstance(entries, list) and any(is_pm2_entry(entry, old) for entry in entries):
        blockers.append(f"pm2 would start {OLD.name} again at the next boot. Start {NOW.name} once with ./run.sh, which saves its list.")
    if mentions(_output(getattr(ctx, "crontab", "crontab"), "-l"), ctx):
        blockers.append(f"A line in your crontab (crontab -l) still names {old}.")

    for place in (os.path.join(home, ".local", "bin"), os.path.join(home, "bin")):
        for name in sorted(os.listdir(place)) if os.path.isdir(place) else ():
            path = os.path.join(place, name)
            if os.path.islink(path) and _inside(path, old):
                facts.append(f"The link {path} will lead nowhere. You can delete it.")


def _servers_mention(state, ctx) -> bool:
    if not isinstance(state, dict):
        return True
    projects = state.get("projects")
    places = [state, *(projects.values() if isinstance(projects, dict) else ())]
    return any(mentions(str(place.get("mcpServers")), ctx) for place in places if isinstance(place, dict))


def _git(old, facts, blockers):
    if look.git(old, "rev-parse", "--git-dir") is None:
        facts.append(f"{old} is not a git repository, so changes of your own in it can't be found.")
        return
    commits = (look.git(old, "log", "--branches", "HEAD", "--not", "--remotes", "--format=%h") or "").split()
    if commits:
        blockers.append(f"Commits in {old} that are nowhere else: {len(commits)}. Push them, or fetch them into {NOW.name}.")
    if stashes := (look.git(old, "stash", "list", "--format=%gd") or "").split():
        blockers.append(f"Stashed changes in {old}: {len(stashes)}. Use or drop them (git stash list).")
    if worktrees := _worktrees(old):
        blockers.append(f"Worktrees that belong to {old}: {', '.join(worktrees)}. They stop working without it.")

    changes, own = [], []
    for entry in (look.git(old, "status", "--porcelain", "--ignored", "-z", "--no-renames") or "").split("\0"):
        path = entry[3:]
        if not path or path.startswith("ecosystem.config.cjs"):  # the move renames this one
            continue
        if entry.startswith("!!"):
            if not _GENERATED & set(path.strip("/").split("/")) and not path.endswith((".pyc", ".log")):
                own.append(path)
        elif path.strip("/") not in FOLDERS:
            changes.append(path)
    if changes:
        blockers.append(f"Changes in {old} that are in no commit: {', '.join(changes[:10])}"
                        f"{f' and {len(changes) - 10} more' if len(changes) > 10 else ''}.")
    if own:
        facts.append(f"Files that git ignores and that go to the trash too: {', '.join(own[:20])}"
                     f"{f' and {len(own) - 20} more' if len(own) > 20 else ''}. Copy what you want to keep.")


def to_trash(path, home, env) -> str:
    """Moves a folder to the trash of this user, and says where it is there."""
    if sys.platform == "darwin":
        files = info = os.path.join(home, ".Trash")
    else:
        trash = os.path.join(env.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share"), "Trash")
        files, info = os.path.join(trash, "files"), os.path.join(trash, "info")
        os.makedirs(info, mode=0o700, exist_ok=True)
        os.makedirs(files, mode=0o700, exist_ok=True)
    if os.stat(files).st_dev != os.stat(path).st_dev:
        raise OSError(f"the trash {files} is on another disk than {path}")
    name = base = os.path.basename(path)
    number = 1
    while os.path.lexists(os.path.join(files, name)) or os.path.lexists(os.path.join(info, name + ".trashinfo")):
        number += 1
        name = f"{base}.{number}"
    target = os.path.join(files, name)
    if files != info:
        note = os.path.join(info, name + ".trashinfo")
        with open(note, "x", encoding="utf-8") as f:
            f.write(f"[Trash Info]\nPath={quote(path)}\nDeletionDate={time.strftime('%Y-%m-%dT%H:%M:%S')}\n")
        try:
            os.rename(path, target)
        except OSError:
            os.unlink(note)
            raise
    else:
        os.rename(path, target)
    return target


def main(ctx, options=(), ask=input, say=print) -> int:
    """The command remove-old. Returns its exit code. --yes doesn't count here."""
    result = check(ctx)
    for fact in result["facts"]:
        say(fact)
    if result["blockers"]:
        say(f"{ctx.old} stays, because:")
        for blocker in result["blockers"]:
            say(f"  {blocker}")
        return 1
    path = os.path.normpath(os.fspath(ctx.old))
    word = os.path.basename(path)
    say(f"{path} goes to the trash. After that ./{NOW.slug} move back is no longer possible.")
    try:
        answer = ask(f"Type {word} to go on: ").strip()
    except EOFError:  # nobody there to type
        answer = ""
    if answer != word:
        say("Nothing was changed.")
        return 1
    try:
        target = to_trash(path, os.fspath(ctx.home), getattr(ctx, "env", os.environ))
    except OSError as e:
        say(f"Nothing was removed: {e}.")
        return 1
    say(f"{path} is in the trash now: {target}")
    return 0
