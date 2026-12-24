"""./tidier update: gets the newest release and restarts Tidier with it.

What takes long happens beside the running app, in .update/next: the code, its packages,
the page, and a try with a copy of the database. Then the app stops for some seconds and
starts again as the new version. If something that worked before doesn't work any more,
all of it goes back to the version before, the database too.

  .update/next         the new version, a worktree of this git repository
  .update/ready.json   it is complete, and what it was made from
  .update/before       what the new version replaces, until that one has shown that it works.
                       With the file "answered" in it the database isn't put back any more
  .update/switch.json  there while they change places. After a crash the next start goes back,
                       and the update.py that reads it then can be the new version's
  data/update.json     how it went. The page shows it (orchestrator/updates.py)
  logs/update.log      all that the commands said

Needs nothing but python3 and git: the app's own packages may be what is broken.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import contextlib  # noqa: E402
import fcntl  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import signal  # noqa: E402
import socket  # noqa: E402
import sqlite3  # noqa: E402
import subprocess  # noqa: E402
import time  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "tools"), os.path.join(ROOT, "orchestrator")]  # python3 -I leaves them out

import own_env  # noqa: E402
import releases  # noqa: E402
from brand import NOW, PORTS  # noqa: E402
from check import fetch, last_errors, pm2_apps, setting, text_of  # noqa: E402

USAGE = f"""Usage: ./{NOW.slug} update [check]

  update        Gets the newest version and restarts {NOW.name}. Your agents go on working
  update check  Only says if there is one"""

UPDATE = os.path.join(ROOT, ".update")
NEXT, TRIAL, BEFORE = (os.path.join(UPDATE, name) for name in ("next", "trial", "before"))
READY, SWITCH = os.path.join(UPDATE, "ready.json"), os.path.join(UPDATE, "switch.json")
REPORT = os.path.join(ROOT, "data", "update.json")
LOG = os.path.join(ROOT, "logs", "update.log")
ANSWERED = os.path.join(BEFORE, "answered")  # the new server makes it, too: orchestrator/updater.py
DATABASE = os.path.realpath(os.path.join(ROOT, "data", "orchestrator.db"))
PAGE = os.path.join("frontend", "dist", "index.html")
LOCK_FILE = os.path.join("frontend", "package-lock.json")  # npm's

AT_WORK = 3  # exit code: an update is at work already
STEADY, PAUSE, PATIENCE = 10, 2, 60  # so many looks in a row have to be good, so many seconds apart, and how long it waits for that

# Without the keys in .env: npm and pip run programs of strangers, and run.sh reads .env itself.
_KEYS = {name for name in re.findall(r"^\s*(?:export\s+)?(\w+)\s*=", text_of(os.path.join(ROOT, ".env")), re.M)
         if re.search("KEY|TOKEN|SECRET|PASSW|PRIVATE|CREDENTIAL|URL", name)}
ENV = {name: value for name, value in os.environ.items() if name not in _KEYS | own_env.FROM_PM2 and not own_env.is_setting(name)}
# Nobody is there to answer. Only for git here: what run.sh starts hands its environment on to the agents.
GIT_ENV = {**ENV, "GIT_TERMINAL_PROMPT": "0", "GIT_SSH_COMMAND": "ssh -oBatchMode=yes"}


class Stop(Exception):
    """Why there is no update. Its text is a sentence for people."""


class AtWork(Stop):
    pass


# ── What it says ─────────────────────────────────────────────────────

doing = ""  # the step it is at


def log(text: str):
    if text := text.rstrip():
        with contextlib.suppress(OSError), open(LOG, "a", encoding="utf-8", errors="replace") as f:  # the disk may be full
            f.write(text + "\n")


def say(text: str):
    log(text)
    with contextlib.suppress(OSError):  # the terminal may be gone
        print(text and f"  {text}", flush=True)


def step(text: str):
    global doing
    doing = text
    log(f"\n== {time.strftime('%H:%M:%S')} {text}")
    with contextlib.suppress(OSError):
        print(f"  {text}…", flush=True)
    report(step=text)


def read(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def write(path: str, data: dict):
    """In one go: after a power cut it is the old or the new one."""
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".tmp", path)


def report(**facts):
    with contextlib.suppress(OSError):
        write(REPORT, {**read(REPORT), "at": time.time(), **facts})


def keep():
    """All that was written so far is still there if the power goes off now."""
    with contextlib.suppress(OSError):
        subprocess.run(["sync", "-f", ROOT], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ── Commands ─────────────────────────────────────────────────────────

def call(*command, cwd=ROOT, minutes=20, **env) -> str:
    """What a command says. The log has it, too."""
    log(f"$ {' '.join(command)}")
    try:
        process = subprocess.Popen(command, cwd=cwd, env={**ENV, **env}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True, errors="replace", start_new_session=True)
    except OSError as e:
        raise Stop(f"{doing} didn't work: {e}") from None
    with process:
        try:
            said = process.communicate(timeout=minutes * 60)[0]
        except (subprocess.TimeoutExpired, KeyboardInterrupt) as e:
            os.killpg(process.pid, signal.SIGKILL)  # what it has started, too
            log(process.communicate()[0])
            if isinstance(e, KeyboardInterrupt):
                raise
            raise Stop(f"{doing} took longer than {minutes} minutes.") from None
    log(said)
    if process.returncode:
        raise Stop(f"{doing} didn't work: {last_line(said) or f'{command[0]} ended with {process.returncode}'}")
    return said


def last_line(text: str) -> str:
    return next((line.strip()[:300] for line in reversed(text.splitlines()) if line.strip()), "")


def git(*arguments, fine=(0,)) -> str:
    # No hooks of the user, no cleaning up that goes on in the background, and no endless wait for a slow network.
    options = ("core.hooksPath=/dev/null", "gc.auto=0", "maintenance.auto=false", "http.lowSpeedLimit=1000", "http.lowSpeedTime=60")
    done = subprocess.run(["git", *(part for option in options for part in ("-c", option)), *arguments], cwd=ROOT, env=GIT_ENV,
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="surrogateescape")
    if done.returncode not in fine:
        log(f"$ git {' '.join(arguments)}\n{done.stderr}")
        raise Stop(f"git {arguments[0]} didn't work: {last_line(done.stderr)}")
    return done.stdout


# ── What stands in the way ───────────────────────────────────────────

def own_changes() -> list:
    """[(state, path)] of what the user has changed in this folder. The lock file doesn't
    count: npm rewrites it, and nobody changes it by hand."""
    entries = git("status", "--porcelain", "-z", "--no-renames", "--untracked-files=all").split("\0")
    return [(entry[:2], entry[3:]) for entry in entries if entry and entry[3:] != LOCK_FILE and not entry.endswith("/")]


def belongs_to_the_app(state: str, path: str) -> bool:
    return state != "??" or path.startswith(("frontend/", "orchestrator/"))


def fingerprint() -> str:
    """Of this folder: something prepared from another state is of no use."""
    found = hashlib.sha256(git("rev-parse", "HEAD").encode())
    found.update(git("diff", "HEAD", "--binary", "--", ".", f":(exclude){LOCK_FILE}").encode("utf-8", "surrogateescape"))
    for state, path in own_changes():
        if state == "??" and belongs_to_the_app(state, path):
            facts = os.lstat(os.path.join(ROOT, path))
            found.update(f"{path}\0{facts.st_size}\0{facts.st_mtime_ns}\0".encode("utf-8", "surrogateescape"))
    return found.hexdigest()


def look_at_this_copy():
    """Is it one that can be updated at all?"""
    try:
        here = git("rev-parse", "--show-toplevel").strip()
    except Stop:
        here = ""
    if not here or os.path.realpath(here) != ROOT:
        raise Stop("This copy wasn't made with git, so it can't be updated. Install it again beside this one.")
    if not os.path.exists(os.path.join(ROOT, ".venv", "bin", "python")):
        raise Stop("Run ./setup.sh first.")
    branch = git("symbolic-ref", "-q", "--short", "HEAD", fine=(0, 1)).strip()
    if branch != NOW.branch:
        raise Stop(f"This copy is on {f'the branch {branch}' if branch else 'no branch'}, and new versions come to {NOW.branch}. "
                   f"Run git checkout {NOW.branch} first.")
    for name in ("journal.json", "projects.json"):
        if read(os.path.join(ROOT, ".move", name)).get("state") in ("running", "going back"):
            raise Stop("Your data are half moved. ./tidier move check says how to go on.")


def get(release: dict) -> str:
    """Fetches a release, and returns its commit if this copy can go on to it."""
    name = f"v{release['version']}"
    wanted = [f"refs/tags/{name}:refs/tags/{name}"]
    if re.search(rf"[:/]{re.escape(NOW.repo)}(\.git)?/?$", follow_the_repository()):
        wanted.append(f"+refs/heads/{NOW.branch}:refs/remotes/origin/{NOW.branch}")  # as git pull does
    git("fetch", "--quiet", "--no-tags", f"https://github.com/{NOW.repo}.git", *wanted)
    commit = git("rev-parse", f"{name}^{{commit}}").strip()
    if json.loads(git("show", f"{commit}:frontend/package.json"))["version"] != release["version"]:
        raise Stop(f"The release {name} has another version in it. That is a mistake of mine, not of yours.")
    if git("rev-list", "--max-count=1", f"{commit}..HEAD"):
        raise Stop(f"This copy has commits of its own, so it can't just go on to {name}. "
                   f"Merge that with git, then run ./{NOW.slug} restart.")
    theirs = set(git("diff", "--name-only", "-z", "--no-renames", "HEAD", commit).split("\0"))
    both = [path for _state, path in own_changes() if path in theirs]
    if both:
        raise Stop(f"You have changed {', '.join(both[:3])}{' and more' if both[3:] else ''}, and the new version changes that, too. "
                   "Put your change away with git stash, or undo it. Then update again.")
    git("checkout", "-q", "--", LOCK_FILE)
    git("read-tree", "-n", "-m", "-u", "HEAD", commit)  # only tries it, and says what else is in the way
    return commit


def what_runs(commit: str) -> str:
    """The commit to go back to: the one of the server that runs. After a git pull by hand this folder
    is ahead of it. Then it's the one of the folder only if going back would undo a change of the user's."""
    here = git("rev-parse", "HEAD").strip()
    if commit and commit != here:
        with contextlib.suppress(Stop):
            git("merge-base", "--is-ancestor", commit, here)
            changed = git("diff", "--name-only", "-z", "--no-renames", commit, here).split("\0")
            if not any(path in changed for _state, path in own_changes()):
                return commit
    return here


def version_of(commit: str) -> str:
    with contextlib.suppress(Stop, ValueError, KeyError):
        if commit:
            return json.loads(git("show", f"{commit}:frontend/package.json"))["version"]
    return releases.installed()


def follow_the_repository() -> str:
    """GitHub redirects its old addresses only until somebody else takes those names."""
    old = git("config", "--get", "remote.origin.url", fine=(0, 1)).strip()
    new = re.sub(r"(github\.com[:/])(jyao97|jianpengyao)/(agenthive|xylocopa)(\.git)?/?$", rf"\1{NOW.repo}\4", old, flags=re.I)
    if new != old:
        git("remote", "set-url", "origin", new)
        say(f"The repository has moved: origin is {NOW.repo} on GitHub now.")
    return new


# ── The new version, beside the one that runs ────────────────────────

def size(path: str) -> int:
    return sum(os.lstat(os.path.join(folder, name)).st_size for folder, _, names in os.walk(path) for name in names)


def packages(text: str) -> dict:
    """What a lock file asks for, without the version of Tidier in it."""
    lock = json.loads(text)
    lock.pop("version", None)
    lock.get("packages", {}).get("", {}).pop("version", None)
    return lock


def same(path: str) -> bool:
    with open(os.path.join(ROOT, path), "rb") as here, open(os.path.join(NEXT, path), "rb") as there:
        return here.read() == there.read()


def make_room(python: bool, node: bool):
    needed = 0.3e9 + 2 * sum(os.path.getsize(DATABASE + end) for end in ("", "-wal") if os.path.exists(DATABASE + end))
    needed += python * size(os.path.join(ROOT, ".venv")) + node * size(os.path.join(ROOT, "frontend", "node_modules"))
    free = shutil.disk_usage(ROOT).free
    if free < needed:
        raise Stop(f"The disk is too full. For a moment the update needs {needed / 1e9:.1f} GB, and {free / 1e9:.1f} GB are free.")


def copy_database(path: str):
    """As it is at one moment, also while the app writes into it. Under this name it is always complete."""
    part = f"{path}.part"
    source, copy = sqlite3.connect(DATABASE, timeout=30), sqlite3.connect(part)
    try:
        os.chmod(part, 0o600)
        source.backup(copy)
    finally:
        copy.close()
        source.close()
    os.rename(part, path)


def clear():
    """Nothing is prepared any more."""
    with contextlib.suppress(FileNotFoundError):
        os.remove(READY)
    for folder in (NEXT, TRIAL, BEFORE):
        shutil.rmtree(folder, ignore_errors=True)
    with contextlib.suppress(Stop):
        git("worktree", "prune")


def pulled(version: str) -> bool:
    """The user was quicker with git: the code is here, but the app still runs the one before."""
    return releases.number(version) <= releases.number(releases.installed())


def prepare(release: dict) -> dict:
    """Everything that takes long. Changes nothing of the app that runs."""
    look_at_this_copy()
    ready, state = read(READY), fingerprint()
    if ready.get("version") == release["version"] and ready.get("state") == state and os.path.isdir(NEXT):
        return ready
    clear()
    step(f"Getting {release['version']}")
    by_hand = pulled(release["version"])
    commit = git("rev-parse", "HEAD").strip() if by_hand else get(release)
    git("worktree", "add", "-f", "-f", "--quiet", "--detach", NEXT, commit)  # also over one that was broken off
    for changed, path in own_changes():
        if not belongs_to_the_app(changed, path):
            continue
        with contextlib.suppress(FileNotFoundError):
            os.remove(os.path.join(NEXT, path))
        if os.path.lexists(os.path.join(ROOT, path)):
            os.makedirs(os.path.dirname(os.path.join(NEXT, path)), exist_ok=True)
            shutil.copy2(os.path.join(ROOT, path), os.path.join(NEXT, path), follow_symlinks=False)

    new_python = by_hand or not same(os.path.join("orchestrator", "requirements.txt"))
    new_node = by_hand or packages(git("show", f"HEAD:{LOCK_FILE}")) != packages(text_of(os.path.join(NEXT, LOCK_FILE)))
    make_room(new_python, new_node)
    swaps = [os.path.join("frontend", "dist")]
    python = os.path.join(ROOT, ".venv", "bin", "python")
    if new_python:
        step("Getting packages for the server")
        shutil.copytree(os.path.join(ROOT, ".venv"), os.path.join(NEXT, ".venv"), symlinks=True)
        call("./heal-venv.sh", cwd=NEXT)  # its programs have the folder in them
        python = os.path.join(NEXT, ".venv", "bin", "python")
        call("nice", python, "-m", "pip", "install", "-q", "--disable-pip-version-check",
             "-r", os.path.join("orchestrator", "requirements.txt"), cwd=NEXT)
        swaps.append(".venv")
    modules = os.path.join("frontend", "node_modules")
    if new_node:
        step("Getting packages for the page")
        # Without --no-save a newer npm rewrites the lock file.
        call("nice", "npm", "install", "--no-save", "--no-audit", "--no-fund", "--loglevel=error", cwd=os.path.join(NEXT, "frontend"))
        swaps.append(modules)
    else:
        os.symlink(os.path.join(ROOT, modules), os.path.join(NEXT, modules))
    step("Building the page")
    call("nice", "./run.sh", "build-frontend-if-stale", cwd=NEXT)
    if not os.path.exists(os.path.join(NEXT, PAGE)):
        raise Stop("Building the page didn't work: there is none.")
    took = rehearse(python)
    ready = {"version": release["version"], "url": release["url"], "commit": commit, "state": state, "swaps": swaps, "took": took, "at": time.time()}
    keep()
    write(READY, ready)
    return ready


def rehearse(python: str) -> float:
    """The new server loads with the settings that are here, and changes the database to what
    it needs: a copy. It doesn't run: a second one would talk to the same agents. Returns how
    long it took."""
    step("Trying it with a copy of your data")
    settings = os.path.join(NEXT, ".env")
    places = {name: os.path.join(TRIAL, name.lower()) for name in own_env.PLACES if name.endswith(("DIR", "PATH"))}
    os.makedirs(TRIAL)
    try:
        if os.path.exists(DATABASE):
            copy_database(places["DB_PATH"])
        if os.path.exists(os.path.join(ROOT, ".env")):
            shutil.copy(os.path.join(ROOT, ".env"), settings)  # a copy: some settings get written
            os.chmod(settings, 0o600)
        start = time.monotonic()
        call("nice", python, "-c", "import main, database; database.init_db()", cwd=os.path.join(NEXT, "orchestrator"),
             PYTHONDONTWRITEBYTECODE="1", **places)
        return time.monotonic() - start
    finally:
        shutil.rmtree(TRIAL, ignore_errors=True)
        with contextlib.suppress(FileNotFoundError):
            os.remove(settings)


# ── The switch ───────────────────────────────────────────────────────

def what_works() -> list:
    """The parts of the app that answer right now."""
    found = []
    health = fetch(f"http://127.0.0.1:{setting('PORT', PORTS['backend'])}/api/health", patience=30)  # it waits for claude
    if isinstance(health, dict) and health.get("service") == NOW.slug and health.get("db") == "ok":
        found.append("The server")
        found += [name for part, name in (("dispatcher", "The part that starts agents"), ("claude_cli", "Claude Code"))
                  if health.get(part) == "ok"]
    page = f"127.0.0.1:{setting('FRONTEND_PORT', PORTS['page'])}/"
    if "<html" in str(fetch(f"https://{page}") or fetch(f"http://{page}")):
        found.append("The page")
    if setting("TIDIER_REMOTE_MCP_PUBLIC_HOST"):
        with socket.socket() as s:
            s.settimeout(5)
            if s.connect_ex(("127.0.0.1", int(setting("TIDIER_REMOTE_MCP_PORT", PORTS["remote"])))) == 0:
                found.append("The connector for Claude Duet")
    return found


def keeps_stopping() -> bool:
    return any(app.get("restart_time", 0) > 2 for name, app in (pm2_apps() or {}).items() if name.startswith(f"{NOW.slug}-"))


def wait_for(wanted: list, patience: float, new: bool = False) -> str:
    """Until all of it has worked for a while. Returns what doesn't, "" if all is well."""
    end, good = time.monotonic() + patience, 0
    while True:
        works = what_works()
        if new and "The server" in works:  # from now on it has written what the version before doesn't know
            with contextlib.suppress(OSError):
                open(ANSWERED, "a").close()
        missing = next((name for name in wanted if name not in works), "")
        good = 0 if missing else good + 1
        if good == STEADY:
            return ""
        if missing and (time.monotonic() > end or keeps_stopping()):
            return missing
        time.sleep(PAUSE)


def what_worked() -> list:
    """What the new version has to do as well. If the app is stopped, it gets started first:
    else nobody could say later if the new version is the worse one."""
    for _ in range(3):  # one look can come at a bad moment
        if {"The server", "The page"} <= set(found := what_works()):
            return found
        time.sleep(PAUSE)
    step(f"Starting {releases.installed()}, to see what works")
    with contextlib.suppress(Stop):
        call("./run.sh", "restart", "update")
    wait_for(["The server", "The page"], PATIENCE)
    return what_works()


def move(source: str, target: str):
    os.makedirs(os.path.dirname(target), exist_ok=True)
    os.rename(source, target)


def switch(ready: dict, worked: list, runs: str) -> bool:
    """The new version takes the place of the old one, which comes back if that doesn't work."""
    version, before = ready["version"], version_of(runs)
    log(f"What works before: {', '.join(worked) or 'nothing'}")
    shutil.rmtree(BEFORE, ignore_errors=True)
    os.makedirs(BEFORE)
    begin = {"version": version, "before": before, "from": runs, "to": ready["commit"],
             "swaps": ready["swaps"], "took": ready["took"]}
    write(SWITCH, begin)
    told_to_end = []
    for name in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
        signal.signal(name, lambda number, _: told_to_end.append(number))  # half a minute, and stopping in the middle helps nobody
    started, missing = False, ""
    try:
        step(f"Restarting as {version}")
        call("./run.sh", "kill")
        if os.path.exists(DATABASE):
            copy_database(os.path.join(BEFORE, "orchestrator.db"))
        git("checkout", "-q", "--", LOCK_FILE)
        git("merge", "--quiet", "--ff-only", begin["to"])
        for name in begin["swaps"]:
            if os.path.lexists(os.path.join(ROOT, name)):
                move(os.path.join(ROOT, name), os.path.join(BEFORE, name))
            move(os.path.join(NEXT, name), os.path.join(ROOT, name))
        os.utime(os.path.join(ROOT, PAGE))  # git has just written the code: run.sh would build the page again
        started = True
        call("./run.sh", "restart", "update")
        step("Checking that everything works")
        missing = wait_for(worked or ["The server", "The page"], PATIENCE + 3 * begin["took"], new=True)
        why = missing and f"{missing} didn't answer."
    except (Stop, OSError, sqlite3.Error) as e:
        why = str(e)
    if why and (worked or not missing):  # else it didn't work before either, and the newer one is the better one
        log(last_errors("backend-pm2-error.log") + last_errors("frontend-pm2-error.log"))
        go_back(begin, why, its_fault=started and signal.SIGTERM not in told_to_end)  # that is how a computer shuts down
        return False
    keep()
    os.remove(SWITCH)
    clear()
    report(state="done", version=version, before=before, url=ready["url"], step="", why="",
           bad=[bad for bad in read(REPORT).get("bad", []) if bad != version])
    if why:
        say(f"{version} is installed, but {why[0].lower()}{why[1:]} It didn't before either. ./{NOW.slug} check says why.")
    return True


def go_back(begin: dict, why: str, its_fault: bool):
    """Can be repeated after a crash at any point: it looks at what is there."""
    say(f"{why} Going back to {begin['before']}.")
    step(f"Going back to {begin['before']}")
    copy, troubles = os.path.join(BEFORE, "orchestrator.db"), []

    def folders():
        for name in begin["swaps"]:
            old = os.path.join(BEFORE, name)
            if os.path.lexists(old):
                shutil.rmtree(f"{old}.new", ignore_errors=True)
                if os.path.lexists(os.path.join(ROOT, name)):
                    os.rename(os.path.join(ROOT, name), f"{old}.new")
                os.rename(old, os.path.join(ROOT, name))

    def code():
        # File by file, because git may have been stopped halfway. git reset --keep would take
        # that for changes of the user. Theirs are in other files: get() has looked.
        for name in ("index", "HEAD", "ORIG_HEAD", f"refs/heads/{NOW.branch}"):
            with contextlib.suppress(FileNotFoundError):  # of a git that was killed. Nobody else works here now
                os.remove(os.path.join(ROOT, git("rev-parse", "--git-path", f"{name}.lock").rstrip("\n")))
        git("update-ref", "HEAD", begin["from"])
        new, others = (git("diff", "--name-only", "-z", "--no-renames", f"--diff-filter={kind}", begin["from"], begin["to"]).split("\0")[:-1]
                       for kind in "Aa")
        if new:
            git("rm", "--quiet", "--cached", "--force", "--ignore-unmatch", "--", *new)
        for path in new:
            with contextlib.suppress(OSError):
                os.remove(os.path.join(ROOT, path))
                os.removedirs(os.path.dirname(os.path.join(ROOT, path)))  # those that are empty now
        if others:
            git("checkout", "--quiet", begin["from"], "--", *others)
        if os.path.exists(os.path.join(ROOT, PAGE)):
            os.utime(os.path.join(ROOT, PAGE))

    def data():
        # Once the new version has answered, the database may have messages and agents that the
        # copy doesn't have. A version only adds to it what it needs, so the one before can read it.
        if not os.path.exists(ANSWERED):
            put_back(copy)

    def start():
        call("./run.sh", "restart", "update")

    # One after the other, whatever happens: the app has to come back.
    for part in (lambda: call("./run.sh", "kill"), folders, code, data, start):
        try:
            part()
        except (Stop, OSError) as e:
            troubles.append(str(e))
            log(f"!! {e}")
    patience = PATIENCE + 3 * begin["took"]
    missing = wait_for(["The server"], patience)
    if missing and os.path.exists(ANSWERED) and os.path.exists(copy):
        with contextlib.suppress(Stop, OSError):
            os.remove(ANSWERED)
            call("./run.sh", "kill")
            data()
            start()
        missing = wait_for(["The server"], patience)
    if not (missing and troubles):  # else .update stays as it is: the next ./tidier start tries it again
        keep()
        os.remove(SWITCH)
        clear()
    bad = {*read(REPORT).get("bad", []), *([begin["version"]] if its_fault else [])}
    report(state="back" if its_fault else "failed", version=begin["version"], before=begin["before"], why=why, step="", bad=sorted(bad))
    if missing:
        raise Stop(f"{begin['before']} doesn't answer yet. {' '.join(troubles)} ./{NOW.slug} check says more.")
    say(f"All is as it was before, and {begin['before']} runs. logs/update.log has the rest.")


def put_back(copy: str):
    if os.path.exists(copy):
        for end in ("-wal", "-shm"):  # of the database that it replaces
            with contextlib.suppress(FileNotFoundError):
                os.remove(DATABASE + end)
        shutil.copyfile(copy, DATABASE + ".back")  # data/ may be on another disk
        os.chmod(DATABASE + ".back", os.stat(DATABASE).st_mode if os.path.exists(DATABASE) else 0o600)
        with open(DATABASE + ".back", "rb+") as f:
            os.fsync(f.fileno())
        os.replace(DATABASE + ".back", DATABASE)
        os.remove(copy)  # only once: the version before writes into it again from now on


# ── The command ──────────────────────────────────────────────────────

def lock(patient: bool) -> list:
    """One at a time, and not together with ./tidier move. Held until this process ends."""
    held = []
    for folder, what in ((UPDATE, "An update"), (os.path.join(ROOT, ".move"), "A move of your data")):
        if folder == UPDATE:
            os.makedirs(folder, mode=0o700, exist_ok=True)
        elif not os.path.isdir(folder):
            continue
        held.append(open(os.path.join(folder, "lock"), "w"))  # programs that it starts don't get it
        for attempt in reversed(range(20 if patient else 3)):  # the server has it for a moment when it looks
            try:
                fcntl.flock(held[-1], fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if not attempt:
                    raise AtWork(f"{what} is at work already.") from None
                time.sleep(0.1)
    return held


def news(version: str = "") -> dict | None:
    """The newest release, or that one, if it is newer than what is here."""
    try:
        found = releases.newer(releases.installed())
    except releases.NoAnswer as e:
        raise Stop(f"GitHub doesn't say if there is a new version: {e}") from None
    return next((release for release in found if version in ("", release["version"])), None)


def update(command: str, by: str, version: str, runs: str) -> int:
    here = version_of(runs)
    if version:  # the page waits for it
        report(state="working", version=version, before=here, by=by, step="Asking GitHub", why="")
    try:
        if version and pulled(version):
            version = releases.installed()
            release = {"version": version, "url": f"https://github.com/{NOW.repo}/releases/tag/v{version}"}
        elif release := news(version):
            version = release["version"]
        elif version:
            raise Stop(f"There is no {version} any more.")
        else:
            say(f"{NOW.name} {here} is the newest version.")
            return 0
        report(state="working", version=release["version"], before=here, url=release["url"], by=by, step="", why="")
        prepared = read(READY)
        ready = prepare(release)
        if command == "prepare" or (by == "itself" and ready != prepared):  # that took a while. By now somebody may use the app
            report(state="ready", step="")
            return 0
        make_room(False, False)
        worked, runs = what_worked(), what_runs(runs)
    except (Stop, OSError, sqlite3.Error, ValueError, KeyboardInterrupt) as e:
        why = str(e) or "Broken off."
        clear()
        if version:  # else it hasn't even begun
            report(state="failed", step="", why=why)
        raise Stop(f"{why}\n  Nothing was changed, and {here} goes on.") from None
    if not switch(ready, worked, runs):
        return 1
    say(f"{NOW.name} {release['version']} is here. What's new: {release['url']}")
    return 0


def main(arguments: list) -> int:
    options = {"--by": "you", "--to": "", "--from": ""}  # the server uses these
    for name in options:
        if name in arguments:
            at = arguments.index(name)
            options[name] = arguments[at + 1]
            del arguments[at:at + 2]
    by = options["--by"]
    command = arguments[0] if arguments else "run"
    if len(arguments) > 1 or command not in ("run", "check", "prepare", "mend"):
        print(USAGE)
        return int(command not in ("help", "--help", "-h"))
    for path in (REPORT, LOG):
        os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        if command == "check":
            release = news()
            print(f"  {NOW.name} {releases.installed()} is here, and {release['version']} is the newest.\n  What's new: {release['url']}\n"
                  f"  Get it: ./{NOW.slug} update" if release else f"  {NOW.name} {releases.installed()} is the newest version.")
            return 0
        held = lock(patient=command != "mend")  # noqa: F841  as long as this function runs
        if os.path.exists(LOG) and os.path.getsize(LOG) > 1_000_000:
            os.remove(LOG)
        log(f"\n######## {time.strftime('%Y-%m-%d %H:%M:%S')} {command}, by {by}")
        if begin := read(SWITCH):
            if by == "itself":  # the computer has just started, and pm2 still starts what it had before
                time.sleep(3 * PAUSE)
            go_back(begin, "The last update was broken off in the middle.", its_fault=False)
            return 0
        return 0 if command == "mend" else update(command, by, options["--to"], options["--from"])
    except AtWork as e:
        print(f"  {e}", file=sys.stderr)
        return AT_WORK
    except Stop as e:
        log(str(e))
        print(f"  {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
