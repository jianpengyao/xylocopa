"""Set up the connector for Claude Duet and claude.ai from the web UI
(Monitor & Settings > Claude Duet). docs/remote-mcp.md has the same steps by hand.

.env stays the one source of truth: ecosystem.config.cjs starts mcp_remote.py if
it has a public host there. Only that process is (re)started here, never the
backend, so nothing that the user or an agent is doing gets interrupted.
"""

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

import env_file
from auth import normalize_ip
from config import LOG_DIR

logger = logging.getLogger("orchestrator")
router = APIRouter(prefix="/api/remote-mcp", tags=["remote-mcp"])

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PROCESS = "xylocopa-remote-mcp"  # in ecosystem.config.cjs
# As in mcp_remote.py, which takes 50 MB to import.
TIERS = ("read", "inbox", "dispatch", "act")
DEFAULT_TIER = "inbox"
DEFAULT_PORT = 8092
STATE_DIR = os.environ.get("XY_REMOTE_MCP_STATE_DIR") or os.path.join(ROOT, "data", "remote_mcp")

_HOST = re.compile(r"(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]*[a-z0-9]")
_TOKEN = re.compile(r"\bxyr_[\w-]{20,}")
_REQUEST = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ (?:INFO (ok) ip=(?!127\.|::1).* status=2"
                      r"|WARNING unauthorized ip=(?!127\.|::1))")
_LOG_TAIL = 512 * 1024  # strangers' scanners fill this log, too
_change = asyncio.Lock()


def _setting(name: str) -> str:
    return (env_file.read_key(env_file.ENV_PATH, f"XY_REMOTE_MCP_{name}") or "").strip()


def _port() -> int:
    value = _setting("PORT")
    return int(value) if value.isdigit() else DEFAULT_PORT


def _utc(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()


def _running(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1) as answer:
            return json.load(answer).get("ok") is True
    except (OSError, ValueError, AttributeError):
        return False


def _tailscale(port: int) -> dict:
    """Whether Tailscale can publish the port, and whether it does."""
    state = {"installed": False, "host": "", "published": False, "in_the_way": ""}
    program = shutil.which("tailscale") or "/Applications/Tailscale.app/Contents/MacOS/Tailscale"

    def ask(*arguments) -> dict:
        try:
            done = subprocess.run([program, *arguments, "--json"], stdin=subprocess.DEVNULL, capture_output=True, timeout=4)
            answer = json.loads(done.stdout or b"{}")
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return {}
        return answer if isinstance(answer, dict) else {}

    if not os.path.exists(program):
        return state
    state["installed"] = True
    myself = ask("status", "--peers=false")
    if myself.get("BackendState") == "Running":
        state["host"] = ((myself.get("Self") or {}).get("DNSName") or "").rstrip(".").lower()
    if state["host"]:
        served = ask("funnel", "status")
        address = f"{state['host']}:443"
        root = (((served.get("Web") or {}).get(address) or {}).get("Handlers") or {}).get("/")
        if root:
            target = root.get("Proxy") or root.get("Path") or "something else"
            if re.fullmatch(rf"http://(127\.0\.0\.1|localhost):{port}/?", target):
                state["published"] = (served.get("AllowFunnel") or {}).get(address) is True
            else:
                state["in_the_way"] = target
    return state


def _last_requests() -> dict:
    """When Claude last got in, and when it was last refused for its token."""
    found = {"last_used_at": None, "last_refused_at": None}
    try:
        with open(os.path.join(LOG_DIR, "mcp-remote.log"), "rb") as log:
            log.seek(max(0, os.fstat(log.fileno()).st_size - _LOG_TAIL))
            lines = log.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return found
    for line in reversed(lines):
        request = _REQUEST.match(line)
        if request:
            name = "last_used_at" if request[2] else "last_refused_at"
            if not found[name]:
                found[name] = _utc(datetime.strptime(request[1], "%Y-%m-%d %H:%M:%S").timestamp())
            if all(found.values()):
                break
    return found


def _status() -> dict:
    port, host, tier = _port(), _setting("PUBLIC_HOST"), _setting("TIER")
    try:
        token_created = _utc(os.stat(os.path.join(STATE_DIR, "token.sha256")).st_mtime)
    except OSError:
        token_created = None
    return {
        "enabled": bool(host),
        "running": _running(port),
        "public_host": host,
        "url": f"https://{host}/mcp" if host else "",
        "tier": tier if tier in TIERS else DEFAULT_TIER,
        "port": port,
        "token_created_at": token_created,
        "tailscale": _tailscale(port),
        **_last_requests(),
    }


def _pm2(*arguments) -> bool:
    # pm2 hands its own environment on to what it starts, and this process has the keys from .env.
    clean = {name: value for name, value in os.environ.items()
             if name in ("HOME", "PATH", "USER", "LOGNAME", "SHELL", "LANG", "TMPDIR", "PM2_HOME", "NVM_DIR", "NVM_BIN")}
    try:
        done = subprocess.run(["pm2", *arguments], cwd=ROOT, env=clean, stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


def _apply(host: str, tier: str) -> None:
    """Write it to .env, then start, restart or stop the process."""
    try:
        if host:
            env_file.set_key(env_file.ENV_PATH, "XY_REMOTE_MCP_TIER", tier)
        if host or _setting("PUBLIC_HOST"):
            env_file.set_key(env_file.ENV_PATH, "XY_REMOTE_MCP_PUBLIC_HOST", host)
    except OSError as error:
        logger.error("REMOTE_MCP can't write .env: %s", error)
        raise HTTPException(status_code=500, detail="Can't write the .env file") from error
    if host:
        done = _pm2("startOrRestart", os.path.join(ROOT, "ecosystem.config.cjs"), "--only", PROCESS, "--update-env")
    else:
        done = _pm2("delete", PROCESS) or not _running(_port())
    if not done:
        raise HTTPException(status_code=503, detail="Saved. Restart Xylocopa to apply it.")
    _pm2("save")  # for the next boot


async def _wait_for(running: bool) -> dict:
    """The status, as soon as the process has started or ended (about 2 s)."""
    port = _port()
    for _ in range(40):
        if await asyncio.to_thread(_running, port) is running:
            break
        await asyncio.sleep(0.25)
    return await asyncio.to_thread(_status)


def _caller(request: Request) -> str:
    return normalize_ip(request.client.host) if request.client else "?"


@router.get("")
async def remote_mcp_status():
    """What of the setup is done, for the steps in the web UI."""
    return await asyncio.to_thread(_status)


@router.put("")
async def change_remote_mcp(request: Request):
    """Body: {"enabled": true, "public_host": ..., "tier": ...} or {"enabled": false}.
    Off keeps the token, so that the connector in Claude works again once it is on."""
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict) or not isinstance(body.get("enabled"), bool):
        raise HTTPException(status_code=400, detail="enabled must be true or false")
    host = tier = ""
    if body["enabled"]:
        host, tier = str(body.get("public_host") or "").strip().lower(), body.get("tier")
        if not _HOST.fullmatch(host):
            raise HTTPException(status_code=400, detail="The address must be a host name, such as machine.tailnet.ts.net")
        if tier not in TIERS:
            raise HTTPException(status_code=400, detail=f"tier must be one of {', '.join(TIERS)}")
    async with _change:
        await asyncio.to_thread(_apply, host, tier)
        logger.info("REMOTE_MCP %s ip=%s", f"on host={host} tier={tier}" if host else "off", _caller(request))
        return await _wait_for(running=bool(host))


@router.post("/token")
async def create_remote_mcp_token(request: Request):
    """A new token, readable only in this answer. It replaces the one before."""
    def create() -> str:
        script = os.path.join(ROOT, "orchestrator", "mcp_remote.py")
        try:
            done = subprocess.run([sys.executable, script, "new-token"], stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            return ""
        token = _TOKEN.search(done.stdout)
        return token[0] if token and done.returncode == 0 else ""

    async with _change:
        token = await asyncio.to_thread(create)
    if not token:
        raise HTTPException(status_code=500, detail="Couldn't create a token")
    logger.info("REMOTE_MCP new token ip=%s", _caller(request))
    return JSONResponse({"token": token}, headers={"Cache-Control": "no-store"})
