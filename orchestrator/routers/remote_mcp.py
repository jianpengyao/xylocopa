"""Set up the connector for Claude Duet and claude.ai from the web UI
(Monitor & Settings > Claude Duet). docs/remote-mcp.md has the same steps by hand.

.env stays the one source of truth: ecosystem.config.cjs starts mcp_remote.py if
it has a public host there. Only that process is (re)started here, never the
backend, so nothing that the user or an agent is doing gets interrupted.
"""

import asyncio
import http.client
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

import brand
import env_file
from auth import normalize_ip

logger = logging.getLogger("orchestrator")
router = APIRouter(prefix="/api/remote-mcp", tags=["remote-mcp"])

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PROCESS = f"{brand.NOW.slug}-remote-mcp"  # in ecosystem.config.cjs
# As in mcp_remote.py, which takes 50 MB to import.
TIERS = ("read", "inbox", "dispatch", "act")
DEFAULT_TIER = "inbox"
DEFAULT_PORT = brand.PORTS["remote"]
STATE_DIR = os.environ.get("TIDIER_REMOTE_MCP_STATE_DIR") or os.path.join(ROOT, "data", "remote_mcp")
MAC_APP = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"

_HOST = re.compile(r"(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]*[a-z0-9]")
_TOKEN = re.compile(rf"\b(?:{'|'.join(b.duet_token for b in brand.ALL)})[\w-]{{20,}}")
_change = asyncio.Lock()


def _setting(name: str) -> str:
    value = (env_file.read_key(env_file.ENV_PATH, f"TIDIER_REMOTE_MCP_{name}") or "").strip()
    return "" if value.startswith("#") else value  # only a comment, as in ecosystem.config.cjs


def _tier() -> str:
    tier = _setting("TIER")
    return tier if tier in TIERS else DEFAULT_TIER


def _port() -> int:
    value = _setting("PORT")
    return int(value) if value.isdigit() else DEFAULT_PORT


def _serving(port: int) -> dict | None:
    """The settings that the process on the port really runs with; None: it isn't there."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1) as answer:
            health = json.load(answer)
    except (OSError, ValueError, http.client.HTTPException):
        return None
    return health if isinstance(health, dict) and health.get("ok") is True else None


def _as_set(serving: dict | None) -> bool:
    """Whether what runs is what .env says."""
    host = _setting("PUBLIC_HOST")
    if not host or serving is None:
        return not host and serving is None
    return serving.get("public_host") == host and serving.get("tier") == _tier()


def _tailscale(port: int) -> dict:
    """Whether Tailscale can publish the port, whether it does, and what else it
    has at the same address: Funnel makes a port public with everything on it."""
    state = {"installed": False, "command": "sudo tailscale", "host": "", "published": False, "in_the_way": "", "others": []}
    program = shutil.which("tailscale")
    if sys.platform == "darwin" and os.path.exists(MAC_APP):
        program = state["command"] = MAC_APP  # works without the CLI integration, and without sudo
    if not program:
        return state

    def ask(*arguments) -> dict:
        try:
            done = subprocess.run([program, *arguments, "--json"], stdin=subprocess.DEVNULL, capture_output=True, timeout=4)
            answer = json.loads(done.stdout or b"{}")
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return {}
        return answer if isinstance(answer, dict) else {}

    state["installed"] = True
    myself = ask("status", "--peers=false")
    if myself.get("BackendState") == "Running":
        state["host"] = ((myself.get("Self") or {}).get("DNSName") or "").rstrip(".").lower()
    if state["host"]:
        served = ask("funnel", "status")
        address = f"{state['host']}:443"
        for path, handler in (((served.get("Web") or {}).get(address) or {}).get("Handlers") or {}).items():
            target = handler.get("Proxy") or handler.get("Path") or "something else"
            if path != "/":
                state["others"].append(f"{path} → {target}")
            elif re.fullmatch(rf"http://(127\.0\.0\.1|localhost):{port}/?", target):
                state["published"] = (served.get("AllowFunnel") or {}).get(address) is True
            else:
                state["in_the_way"] = target
    return state


def _time_of(name: str) -> str | None:
    """When the file in the state directory was last written."""
    try:
        return datetime.fromtimestamp(os.stat(os.path.join(STATE_DIR, name)).st_mtime, timezone.utc).isoformat()
    except OSError:
        return None


def _status() -> dict:
    port, host = _port(), _setting("PUBLIC_HOST")
    serving = _serving(port)
    return {
        "enabled": bool(host),
        "running": serving is not None,
        "applied": _as_set(serving),
        "running_tier": (serving or {}).get("tier"),  # what Claude may do now, applied or not
        "public_host": host,
        "url": f"https://{host}/mcp" if host else "",
        "tier": _tier(),
        "port": port,
        "token_created_at": _time_of("token.sha256"),
        "last_used_at": _time_of("last-used"),  # both written by mcp_remote.py
        "last_refused_at": _time_of("last-refused"),
        "tailscale": _tailscale(port),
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


def _apply(host: str, tier: str) -> bool:
    """Write it to .env, then have pm2 start, restart or stop the process."""
    try:
        if host:
            env_file.set_key(env_file.ENV_PATH, "TIDIER_REMOTE_MCP_TIER", tier)
        if host or _setting("PUBLIC_HOST"):
            env_file.set_key(env_file.ENV_PATH, "TIDIER_REMOTE_MCP_PUBLIC_HOST", host)
    except OSError as error:
        logger.error("REMOTE_MCP can't write .env: %s", error)
        raise HTTPException(status_code=500, detail="Can't write the .env file") from error
    if host:
        done = _pm2("startOrRestart", os.path.join(ROOT, "ecosystem.config.cjs"), "--only", PROCESS, "--update-env")
    else:
        done = _pm2("delete", PROCESS)
    return done and _pm2("save")  # for the next boot


async def _applied(patience: int) -> dict:
    """The status, as soon as the process runs with the new settings or has ended (about 2 s)."""
    port = _port()
    for left in range(patience, -1, -1):
        serving = await asyncio.to_thread(_serving, port)
        if _as_set(serving):
            return await asyncio.to_thread(_status)
        if left:
            await asyncio.sleep(0.25)
    if serving is None:
        raise HTTPException(status_code=503, detail="Saved, but it didn't start. Restart Tidier to apply it. "
                                                    "If that doesn't help, see logs/mcp-remote-error.log.")
    raise HTTPException(status_code=503, detail=f"Saved, but what runs on port {port} didn't change. Restart Tidier to "
                                                "apply it. If you started that process by hand, stop it.")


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
        done = await asyncio.to_thread(_apply, host, tier)
        logger.info("REMOTE_MCP %s ip=%s", f"on host={host} tier={tier}" if host else "off", _caller(request))
        return await _applied(patience=50 if done else 0)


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
