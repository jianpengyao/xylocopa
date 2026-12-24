"""./tidier check: goes from the programs to the phone and says what doesn't work, and what to do.

Only reads. Needs nothing but a python3: the app's own packages may be what is broken.
What depends on something broken isn't looked at, so the first x is the place to begin.
"""

import sys

sys.dont_write_bytecode = True

import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import socket  # noqa: E402
import ssl  # noqa: E402
import subprocess  # noqa: E402
import time  # noqa: E402
import urllib.request  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
HOME = os.path.expanduser("~")
sys.path.insert(0, os.path.join(ROOT, "orchestrator"))  # python3 -I leaves it out

from brand import NOW, PORTS  # noqa: E402
from env_file import read_key  # noqa: E402

NODE = (22, 12)
CERT = os.path.join(ROOT, "certs", "selfsigned.crt")
PM2_HOME = os.environ.get("PM2_HOME") or os.path.join(HOME, ".pm2")


class Wrong(Exception):
    """What is wrong, and what to do about it."""


class Note(Exception):
    """It works, but this is good to know."""


def setting(name, default=""):
    return read_key(os.path.join(ROOT, ".env"), name) or str(default)


def short(path):
    return "~" + path[len(HOME):] if path == HOME or path.startswith(HOME + "/") else path


def call(*command, **options):
    """What a command says, and its exit code. None if it can't be started or doesn't end."""
    try:
        return subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                              universal_newlines=True, timeout=20, **options)
    except (OSError, subprocess.TimeoutExpired):
        return None


def text_of(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def fetch(address, data=None, patience=10):
    """An answer of the app: its JSON, or its text. None without one."""
    trusting = ssl.create_default_context()
    trusting.check_hostname, trusting.verify_mode = False, ssl.CERT_NONE
    # Without the proxy of the shell: these are addresses of this computer.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=trusting))
    try:
        with opener.open(urllib.request.Request(address, data=data), timeout=patience) as answer:
            text = answer.read().decode("utf-8", "replace")
    except (OSError, ValueError):
        return None
    try:
        return json.loads(text)
    except ValueError:
        return text


ERROR = re.compile(r"\S.*\b([A-Z]*ERROR|CRITICAL|FATAL|[A-Za-z]*(Error|Exception)|EADDR\w+)\b|\w*[Ee]rror\b")


def last_errors(name):
    """The last errors in a log, to show below a message. Between an error and the end
    can be a hundred lines that only say where in the code it was."""
    path = os.path.join(ROOT, "logs", name)
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - 200_000))
            lines = [line.rstrip() for line in f.read().decode("utf-8", "replace").splitlines() if line.strip()]
    except OSError:
        return ""
    found = {}  # what is said again at every try is shown once
    for line in reversed([line for line in lines if ERROR.match(line)] or lines[-6:]):
        found.setdefault(re.sub(r"^[\d:,. TZ-]+", "", line), line[:300])
    shown = list(found.values())[:5][::-1]
    return f"\nThe last errors in {short(path)}, the newest at the end:\n" + "\n".join(f"  {line}" for line in shown) if shown else ""


def own(address):
    """Does this computer have that address right now?"""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.bind((address, 0))
        except OSError:
            return False
        return True


def address_now():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))  # sends nothing, only asks which way it would go
        except OSError:
            return None
        return s.getsockname()[0]


# ── What has to work, in this order ─────────────────────────────────

def programs():
    missing = [name for name in ("node", "npm", "git", "tmux", "openssl", "pm2", "claude") if not shutil.which(name)]
    if missing:
        raise Wrong(f"not found: {', '.join(missing)}",
                    "If it is installed, this terminal doesn't know where. With nvm, run this first: . ~/.nvm/nvm.sh\n"
                    "If it isn't, run ./setup.sh again.")
    version = call("node", "-p", "process.versions.node")
    node = version.stdout.strip() if version else ""
    if tuple(int(part) for part in re.findall(r"\d+", node)[:2]) < NODE:
        raise Wrong(f"Node.js {node or 'does not start'}", "Tidier needs 22.12 or newer: https://nodejs.org")
    sessions = call("tmux", "list-sessions")
    if sessions and "mismatch" in sessions.stderr:
        raise Wrong("tmux was updated, but the old one still runs, so no agent can start",
                    "Restart this computer when your agents are done.")
    return f"Node.js {node}, and all the others"


def files():
    for name, what in ((".env", "your settings"), (".venv", "what the server needs"), ("certs/selfsigned.crt", "the certificate"),
                       ("frontend/node_modules", "what the page needs"), ("frontend/dist/index.html", "the page")):
        if not os.path.exists(os.path.join(ROOT, name)):
            raise Wrong(f"{name} is missing: {what}", "Run ./setup.sh again. It makes what is missing and keeps the rest.")
    python = call(os.path.join(ROOT, ".venv", "bin", "python"), "-c", "import fastapi, sqlalchemy, uvicorn")
    if not python or python.returncode:
        why = python.stderr.strip().splitlines()[-1] if python and python.stderr.strip() else "the Python it was made with is gone"
        raise Wrong(f"the server's packages don't work: {why}", "Run: rm -rf .venv && ./setup.sh")
    return short(ROOT)


def settings():
    done = call("bash", "-c", "set -ea; . ./.env", cwd=ROOT)
    if not done or done.returncode or done.stderr:
        why = done.stderr.strip().split("\n")[0] if done else "it doesn't end"
        raise Wrong(f"there is a line in .env that can't be read: {why}",
                    "A value with a space or another special character needs quotes around it: NAME='my value'")
    host = setting("BACKEND_HOST")
    if host not in ("", "127.0.0.1", "localhost", "0.0.0.0", "::"):
        raise Wrong(f"BACKEND_HOST in .env is {host}, but the page looks for the server at 127.0.0.1", "Take that line out of .env. Then: ./tidier restart")
    projects = setting("HOST_PROJECTS_DIR", os.path.join(HOME, NOW.projects_folder))
    if not os.path.isdir(projects):
        raise Wrong(f"the folder of your projects isn't there: {short(projects)}",
                    "Is it on a disk that isn't connected? Else make it, or change HOST_PROJECTS_DIR in .env and run ./tidier restart.")
    if not os.access(projects, os.W_OK):
        raise Wrong(f"nothing can be written into the folder of your projects: {short(projects)}", "Look at its owner and rights: ls -ld")
    return f"your projects are in {short(projects)}"


def not_running(what, *ports):
    """Nobody has started it, or it can't start because another program has its port."""
    taken = call("bash", os.path.join(ROOT, "tools", "ports.sh"), *ports)
    if taken and taken.stdout.strip():
        return Wrong(f"{what}, and another program has its port", taken.stdout.strip() +
                     "\nStop that program if nobody needs it, or give Tidier another port in .env: PORT is only used inside this computer,"
                     "\nFRONTEND_PORT is part of the address on your phone. Then: ./tidier start")
    return Wrong(what, "Run: ./tidier start")


def pm2_apps():
    """{name: what pm2 knows about it}. None if it doesn't answer."""
    answer = call("pm2", "jlist")
    found = re.search(r"^\[(\{.*)?\]\s*$", answer.stdout, re.M) if answer else None
    return {app["name"]: app["pm2_env"] for app in json.loads(found[0])} if found else None


def running():
    ports = {"backend": setting("PORT", PORTS["backend"]), "frontend": setting("FRONTEND_PORT", PORTS["page"])}
    with socket.socket(socket.AF_UNIX) as s:  # else pm2 would start itself to answer
        try:
            s.connect(os.path.join(PM2_HOME, "rpc.sock"))
        except OSError:
            raise not_running("Tidier isn't running", *ports.values()) from None
    apps = pm2_apps()
    if apps is None:
        raise Wrong("pm2, which keeps Tidier running, doesn't answer", "Look at what it says: pm2 list")
    since = 0
    for part, what in (("backend", "the server"), ("frontend", "the page")):
        app = apps.get(f"{NOW.slug}-{part}")
        if not app:
            raise not_running("Tidier isn't running", ports[part])
        if os.path.dirname(app["pm_cwd"]) != ROOT:
            raise Wrong(f"{what} runs from another folder: {short(os.path.dirname(app['pm_cwd']))}", "Run ./tidier check there.")
        if app["status"] in ("stopped", "stopping"):
            raise not_running(f"{what} is stopped", ports[part])
        started = app.get("pm_uptime", 0) / 1000
        if app["status"] != "online" or (app.get("restart_time", 0) > 2 and time.time() - started < 60):
            raise Wrong(f"{what} keeps stopping", "Find out why, then run ./tidier restart." + last_errors(f"{part}-pm2-error.log"))
        since = max(since, started)
    return "since " + time.strftime("%d %b, %H:%M", time.localtime(since))


def server():
    port = setting("PORT", PORTS["backend"])
    health = fetch(f"http://127.0.0.1:{port}/api/health")
    if health is None:
        raise Wrong(f"no answer on port {port}", "Right after a start that's normal, for half a minute at most." + last_errors("backend-pm2-error.log"))
    if not isinstance(health, dict) or health.get("service") != NOW.slug:
        raise Wrong(f"another program answers on port {port}", f"Which one: tools/ports.sh {port}. Stop it, or set another PORT in .env. Then: ./tidier restart")
    if health["db"] != "ok":
        raise Wrong("it can't read its database, data/orchestrator.db", "Don't delete it, your tasks are in it." + last_errors("backend-pm2-error.log"))
    if health["claude_cli"] != "ok":
        raise Wrong("it can't start Claude Code", "Run ./tidier restart in a terminal where this works: claude --version")
    if health["dispatcher"] == "error":
        raise Wrong("the part that starts agents stands still", "Run ./tidier restart." + last_errors("backend-pm2-error.log"))
    return f"answers on port {port}"


def page():
    port = setting("FRONTEND_PORT", PORTS["page"])
    shown, health = fetch(f"https://localhost:{port}/"), fetch(f"https://localhost:{port}/api/health")
    if not isinstance(shown, str) or "<html" not in shown:
        raise Wrong(f"it doesn't open on port {port}", "Run ./tidier restart." + last_errors("frontend-pm2-error.log"))
    if not isinstance(health, dict):
        raise Wrong("it opens, but doesn't reach the server", "Run ./tidier restart." + last_errors("frontend-pm2-error.log"))
    return f"https://localhost:{port}"


def password():
    state = fetch(f"http://127.0.0.1:{setting('PORT', PORTS['backend'])}/api/auth/check", data=b"")
    if not isinstance(state, dict):
        raise Wrong("the server doesn't say if there is one", "Run ./tidier restart.")
    if state["needs_setup"]:
        raise Wrong("there is none yet, and whoever opens the page first picks it", "Open the page and pick one now, or run: ./tidier password")
    if state["auth_disabled"]:
        raise Note("switched off. Everybody who reaches this computer can use Tidier", "Monitor & Settings, Security switches it on.")
    return "there is one"


def network():
    shown = call("openssl", "x509", "-in", CERT, "-noout", "-text", "-enddate")
    end = re.search(r"^notAfter=(.+)$", shown.stdout, re.M) if shown else None
    if not end:
        raise Wrong("the certificate can't be read", "Make a new one: rm certs/selfsigned.* && ./setup.sh")
    addresses = [a for a in re.findall(r"IP Address:(\d+\.\d+\.\d+\.\d+)", shown.stdout) if a != "127.0.0.1"]
    now, port = address_now(), setting("FRONTEND_PORT", PORTS["page"])
    new = f"Make a new one: rm certs/selfsigned.* && TIDIER_ADDRESS={now or 'ADDRESS'} ./setup.sh\nThen every phone has to trust it once more: docs/phone.md"
    days = (ssl.cert_time_to_seconds(end[1]) - time.time()) / 86400
    if days < 0:
        raise Wrong("the certificate is over", new)
    here = [a for a in addresses if own(a)]
    if not here:
        tailscale = any(a.startswith("100.") for a in addresses)
        raise Wrong(f"the certificate is for {', '.join(addresses) or 'no address'}, but the address of this computer is {now or 'missing: it is in no network'}",
                    ("Is Tailscale on? Its addresses begin with 100.\n" if tailscale else "") + new)
    silent = [a for a in here if not isinstance(fetch(f"https://{a}:{port}/api/health"), dict)]
    if silent:
        raise Wrong(f"the page doesn't open under {silent[0]}, only on this computer itself", "Run ./tidier restart.")
    if days < 30:
        raise Note(f"works, but the certificate ends in {days:.0f} days", new)
    addresses = " and ".join(f"https://{a}:{port}" for a in here)
    if firewall():
        raise Note(f"{addresses}. This computer has a firewall", f"If a phone can't connect, let port {port} through it.")
    return addresses


def firewall():
    """Is one switched on? What it lets through, only root can see."""
    linux = call("systemctl", "is-active", "firewalld")
    mac = call("/usr/libexec/ApplicationFirewall/socketfilterfw", "--getglobalstate")
    return "ENABLED=yes" in text_of("/etc/ufw/ufw.conf") or bool(
        (linux and linux.stdout.strip() == "active") or (mac and re.search(r"State = [12]", mac.stdout)))


def claude():
    done = call("claude", "auth", "status")
    try:
        signed_in = json.loads(done.stdout)["loggedIn"]
    except (AttributeError, ValueError, KeyError):  # an older version doesn't know the question
        raise Note("it doesn't say if you are signed in", "See for yourself: claude") from None
    if not signed_in:
        raise Wrong("you aren't signed in, so no agent can work", "Run claude in a terminal and sign in.")
    return "signed in"


def room():
    free = shutil.disk_usage(ROOT).free / 1e9
    memory = re.search(r"MemAvailable:\s+(\d+)", text_of("/proc/meminfo"))
    if free < 1:
        raise Wrong(f"the disk is full, {free:.1f} GB are left", "Make room. Then: ./tidier restart")
    if memory and int(memory[1]) < 700_000:
        raise Note("less than 0.7 GB of memory are left", "Agents may be stopped without a word. Stop some, or close other programs.")
    return f"{free:.0f} GB on the disk" + (f", {int(memory[1]) / 1e6:.0f} GB of memory" if memory else "")


def comes_back():
    user = os.environ.get("USER") or os.path.basename(HOME)
    if os.path.exists(os.path.join(HOME, f"Library/LaunchAgents/pm2.{user}.plist")):
        return "Tidier starts with it"
    done = call("systemctl", "show", f"pm2-{user}", "-p", "UnitFileState", "-p", "Environment", "-p", "ExecStart")
    unit = done.stdout if done else ""
    program = re.search(r"^ExecStart=\{ path=(\S+)", unit, re.M)
    if "UnitFileState=enabled\n" not in unit or f"PM2_HOME={PM2_HOME}" not in unit or not program:
        raise Note("Tidier doesn't start with it", "Run: ./tidier startup")
    if not os.path.exists(program[1]):  # it names the pm2 of one Node.js
        raise Note(f"Tidier won't start with it any more, because {short(program[1])} is gone", "Run: ./tidier startup")
    return "Tidier starts with it"


CHECKS = (  # name, check, and what has to be right before it makes sense
    ("Programs", programs, ()),
    ("Files", files, ()),
    ("Settings", settings, ("Files",)),
    ("Running", running, ("Programs", "Files", "Settings")),
    ("Server", server, ("Running",)),
    ("Page", page, ("Server",)),
    ("Password", password, ("Server",)),
    ("Network", network, ("Page",)),
    ("Claude Code", claude, ("Programs",)),
    ("Room", room, ()),
    ("Restart of this computer", comes_back, ("Running",)),
)


def main():
    colors = {"+": 32, "!": 33, "x": 31, "-": 2} if sys.stdout.isatty() else {}
    bad = []

    def show(mark, name, text, more=""):
        print(f"\x1b[{colors[mark]}m{mark}\x1b[0m" if colors else mark, f"{name}: {text}", flush=True)
        if more:
            print("\n".join(f"    {line}" for line in more.splitlines()), flush=True)

    for name, check, needs in CHECKS:
        before = next((other for other in needs if other in bad), None)
        if before:
            bad.append(name)
            show("-", name, f"not looked at, because of {before}")
            continue
        try:
            show("+", name, check())
        except Note as note:
            show("!", name, *note.args)
        except Wrong as wrong:
            bad.append(name)
            show("x", name, *wrong.args)
    print("\nBegin with the first x. Then run this again." if bad else "\nAll is well.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
