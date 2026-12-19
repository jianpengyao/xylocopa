#!/usr/bin/env python3
"""Remote MCP endpoint for Xylocopa — lets Claude Duet / claude.ai custom
connectors read (and optionally queue) Xylocopa work over the internet.

This is a separate, opt-in process. It does not touch the backend: it
reuses the tool functions of the stdio server (mcp_server.py), which read
the SQLite database directly, and serves a curated subset over MCP
Streamable HTTP on 127.0.0.1 only. A reverse proxy that terminates TLS on
port 443 (e.g. Tailscale Funnel) publishes it.

Every request passes three gates before it reaches MCP:

1. Source IP — by default only Anthropic's published outbound ranges
   (connectors) are accepted. The client IP is the last X-Forwarded-For
   entry, which the local proxy sets; a request with no X-Forwarded-For
   is a direct loopback call from this machine.
2. Path — only the MCP path answers; anything else is 404.
3. Bearer token — `Authorization: Bearer <token>`. Only the SHA-256 of the
   token is stored (data/remote_mcp/token.sha256, mode 0600) and the file
   is re-read per request, so `revoke` takes effect immediately. Repeated
   bad tokens from one IP are answered 429 — except from the allowlisted
   ranges, which every Claude user shares: throttling those would let anyone
   who points their own connector at this URL lock out ours, and a 256-bit
   token needs no brute-force guard.

Tool tiers (--tier): read < inbox < dispatch. Nothing at any tier can
delete, stop, archive or message an agent.

Usage (from the repo root):
    .venv/bin/python orchestrator/mcp_remote.py new-token
    .venv/bin/python orchestrator/mcp_remote.py serve --public-host HOST [--port 8092] [--tier inbox]
    .venv/bin/python orchestrator/mcp_remote.py revoke
"""

import argparse
import functools
import hashlib
import hmac
import ipaddress
import json
import logging
import logging.handlers
import os
import secrets
import sys
import time
from collections import deque

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _SCRIPT_DIR)

import anyio  # noqa: E402
from mcp.server.fastmcp import FastMCP  # noqa: E402
from mcp.server.transport_security import TransportSecuritySettings  # noqa: E402
from mcp.types import ToolAnnotations  # noqa: E402

import mcp_server as base  # noqa: E402

# ---------------------------------------------------------------------------
# Paths and defaults
# ---------------------------------------------------------------------------

STATE_DIR = (os.environ.get("XY_REMOTE_MCP_STATE_DIR")
             or os.path.join(base.XYLOCOPA_ROOT, "data", "remote_mcp"))
LOG_DIR = os.path.join(base.XYLOCOPA_ROOT, "logs")
MCP_PATH = "/mcp"
DEFAULT_PORT = 8092
TOKEN_PREFIX = "xyr_"

# Anthropic outbound ranges for connectors (platform.claude.com/docs/en/api/ip-addresses).
ANTHROPIC_OUTBOUND_CIDRS = ("160.79.104.0/21", "153.61.208.0/20")

# Bad-token throttle: this many 401s from one IP inside the window → 429.
AUTH_FAIL_LIMIT = 10
AUTH_FAIL_WINDOW_S = 600
_AUTH_FAIL_MAX_IPS = 10_000

TIERS = ("read", "inbox", "dispatch")

logger = logging.getLogger("xylocopa.mcp_remote")


def _token_file() -> str:
    return os.path.join(STATE_DIR, "token.sha256")


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ---------------------------------------------------------------------------
# Token management
# ---------------------------------------------------------------------------

def new_token() -> str:
    """Generate a token, store only its hash (0600), return the plaintext."""
    os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    path = _token_file()
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(_hash_token(token) + "\n")
    os.replace(tmp, path)
    return token


def revoke_token() -> bool:
    try:
        os.remove(_token_file())
        return True
    except FileNotFoundError:
        return False


def _stored_hash() -> str | None:
    try:
        with open(_token_file()) as f:
            value = f.read().strip()
    except OSError:
        return None
    return value or None


def token_ok(presented: str) -> bool:
    stored = _stored_hash()
    if not stored or not presented:
        return False
    return hmac.compare_digest(_hash_token(presented), stored)


# ---------------------------------------------------------------------------
# Request guard (ASGI middleware)
# ---------------------------------------------------------------------------

def _header(scope, name: bytes) -> str | None:
    for k, v in scope.get("headers") or ():
        if k == name:
            return v.decode("latin-1")
    return None


def _parse_cidrs(spec: str | None):
    """'anthropic' (default) → Anthropic ranges; 'any' → None (no IP gate);
    otherwise a comma-separated CIDR list."""
    if spec is None or spec.strip().lower() == "anthropic":
        items = ANTHROPIC_OUTBOUND_CIDRS
    elif spec.strip().lower() == "any":
        return None
    else:
        items = [s.strip() for s in spec.split(",") if s.strip()]
    return tuple(ipaddress.ip_network(s, strict=False) for s in items)


class RemoteGuard:
    """IP allowlist → path → throttle → bearer token, before any MCP code runs."""

    def __init__(self, app, allowed_nets, mcp_path: str = MCP_PATH):
        self.app = app
        self.allowed_nets = allowed_nets
        self.mcp_path = mcp_path
        self._fails: dict[str, deque] = {}

    # -- helpers ---------------------------------------------------------
    @staticmethod
    def client_ip(scope) -> tuple[str, bool]:
        """(ip, via_proxy). Trust X-Forwarded-For only from a loopback peer
        (we bind 127.0.0.1, so the peer is the local TLS proxy)."""
        peer = (scope.get("client") or ("", 0))[0] or ""
        xff = _header(scope, b"x-forwarded-for")
        try:
            peer_loopback = ipaddress.ip_address(peer).is_loopback
        except ValueError:
            peer_loopback = False
        if xff and peer_loopback:
            return xff.split(",")[-1].strip(), True
        return peer, False

    def ip_allowed(self, ip: str, via_proxy: bool) -> bool:
        if self.allowed_nets is None:
            return True
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            return False
        if addr.is_loopback and not via_proxy:
            return True  # direct call from this machine (health checks, tests)
        return any(addr in net for net in self.allowed_nets)

    def _throttled(self, ip: str, now: float) -> bool:
        q = self._fails.get(ip)
        if not q:
            return False
        while q and now - q[0] > AUTH_FAIL_WINDOW_S:
            q.popleft()
        return len(q) >= AUTH_FAIL_LIMIT

    def _record_fail(self, ip: str, now: float) -> None:
        if ip not in self._fails and len(self._fails) >= _AUTH_FAIL_MAX_IPS:
            self._fails.clear()
        self._fails.setdefault(ip, deque()).append(now)

    @staticmethod
    async def _reply(send, status: int, body: dict, extra_headers=()):
        payload = json.dumps(body).encode()
        headers = [(b"content-type", b"application/json"),
                   (b"content-length", str(len(payload)).encode()),
                   (b"cache-control", b"no-store")]
        headers.extend(extra_headers)
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": payload})

    # -- ASGI ------------------------------------------------------------
    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            if scope["type"] == "lifespan":
                return await self.app(scope, receive, send)
            return  # no websockets
        ip, via_proxy = self.client_ip(scope)
        method = scope.get("method", "")
        path = scope.get("path", "")

        if not self.ip_allowed(ip, via_proxy):
            logger.warning("deny ip=%s %s %s host=%s (not in allowlist)", ip, method, path,
                           _header(scope, b"host"))
            return await self._reply(send, 403, {"error": "forbidden"})

        if path == "/healthz" and not via_proxy:
            return await self._reply(send, 200, {"ok": True})

        if path.rstrip("/") != self.mcp_path:
            return await self._reply(send, 404, {"error": "not found"})

        now = time.monotonic()
        throttle = self.allowed_nets is None or not self.ip_allowed(ip, True)
        if throttle and self._throttled(ip, now):
            logger.warning("throttle ip=%s %s %s", ip, method, path)
            return await self._reply(send, 429, {"error": "too many failed attempts"},
                                     [(b"retry-after", str(AUTH_FAIL_WINDOW_S).encode())])

        auth = _header(scope, b"authorization") or ""
        token = auth[7:].strip() if auth[:7].lower() == "bearer " else ""
        if not token_ok(token):
            if throttle:
                self._record_fail(ip, now)
            logger.warning("unauthorized ip=%s %s %s (%s)", ip, method, path,
                           "bad token" if token else "no token")
            return await self._reply(send, 401, {"error": "unauthorized"},
                                     [(b"www-authenticate", b'Bearer realm="xylocopa"')])

        logger.info("ok ip=%s %s %s", ip, method, path)
        return await self.app(scope, receive, send)


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

def _short(value, limit: int = 200) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "…"


def _audited(fn, name: str):
    """Run a sync tool in a worker thread and log each call."""
    @functools.wraps(fn)
    async def wrapper(**kwargs):
        t0 = time.monotonic()
        try:
            result = await anyio.to_thread.run_sync(functools.partial(fn, **kwargs))
        except Exception:
            logger.exception("tool=%s args=%s failed", name, _short(kwargs))
            raise
        logger.info("tool=%s args=%s %.0fms", name, _short(kwargs),
                    (time.monotonic() - t0) * 1000)
        return result
    return wrapper


def attention_summary(project: str = "") -> str:
    """What needs the user's attention in Xylocopa right now.

    Lists live agents (finished with unread replies first, then running,
    then idle), agents that errored in the last 24h, and tasks waiting on
    the user (REVIEW, CONFLICT, FAILED, TIMEOUT in the last 7 days), plus
    INBOX / queued counts. Start here, then use agent_get or session_tail
    on an agent to read what it said.

    Args:
        project: Limit to one project (optional).
    """
    db = base._get_db()
    if db is None:
        return "Xylocopa database not found. Is the orchestrator running?"

    proj_sql, proj_args = ("", ())
    if project:
        proj_sql, proj_args = (" AND project = ?", (project,))
    try:
        agents = db.execute(
            "SELECT id, name, project, status, unread_count, muted, "
            "       last_message_preview, last_message_at, created_at "
            "FROM agents WHERE project NOT LIKE '.%' "
            "  AND COALESCE(is_subagent, 0) = 0 "
            "  AND status IN ('STARTING', 'IDLE', 'EXECUTING')" + proj_sql +
            " ORDER BY COALESCE(last_message_at, created_at) DESC LIMIT 60",
            proj_args,
        ).fetchall()
        errored = db.execute(
            "SELECT id, name, project, last_message_preview, last_message_at "
            "FROM agents WHERE project NOT LIKE '.%' AND status = 'ERROR' "
            "  AND COALESCE(last_message_at, created_at) >= datetime('now', '-1 day')"
            + proj_sql + " ORDER BY last_message_at DESC LIMIT 20",
            proj_args,
        ).fetchall()
        task_proj_sql = " AND project_name = ?" if project else ""
        waiting = db.execute(
            "SELECT id, title, project_name, status, error_message, "
            "       COALESCE(completed_at, started_at, created_at) AS ts "
            "FROM tasks WHERE status IN ('REVIEW', 'CONFLICT', 'FAILED', 'TIMEOUT') "
            "  AND COALESCE(completed_at, started_at, created_at) >= datetime('now', '-7 days')"
            + task_proj_sql + " ORDER BY ts DESC LIMIT 30",
            proj_args,
        ).fetchall()
        counts = dict(db.execute(
            "SELECT status, COUNT(*) FROM tasks WHERE status IN "
            "('INBOX', 'PENDING', 'EXECUTING')" + task_proj_sql + " GROUP BY status",
            proj_args,
        ).fetchall())
    finally:
        db.close()

    def _agent_line(r) -> str:
        ts = (r["last_message_at"] or r["created_at"] or "")[:16]
        preview = " ".join((r["last_message_preview"] or "").split())[:160]
        muted = " (muted)" if r["muted"] else ""
        return (f"- **{r['name']}** — {r['project']} · id `{r['id']}` · {ts}{muted}\n"
                f"  {preview}")

    unread = [r for r in agents if r["status"] == "IDLE" and (r["unread_count"] or 0) > 0]
    running = [r for r in agents if r["status"] in ("EXECUTING", "STARTING")]
    idle = [r for r in agents if r["status"] == "IDLE" and not (r["unread_count"] or 0)]

    out = ["# Xylocopa — needs attention" + (f" ({project})" if project else "")]
    out.append(f"\n## Finished, unread replies ({len(unread)})")
    out += [_agent_line(r) for r in unread] or ["- none"]
    out.append(f"\n## Running now ({len(running)})")
    out += [_agent_line(r) for r in running] or ["- none"]
    if errored:
        out.append(f"\n## Errored in the last 24h ({len(errored)})")
        out += [f"- **{r['name']}** — {r['project']} · id `{r['id']}`" for r in errored]
    out.append(f"\n## Tasks waiting on the user, last 7 days ({len(waiting)})")
    out += [
        f"- [{r['status']}] {r['title'] or '(untitled)'} — {r['project_name']} · id `{r['id']}`"
        + (f"\n  error: {' '.join((r['error_message'] or '').split())[:160]}"
           if r["error_message"] else "")
        for r in waiting
    ] or ["- none"]
    out.append(
        f"\n## Counts\n- idle agents (read): {len(idle)}\n"
        f"- tasks INBOX: {counts.get('INBOX', 0)} · queued: {counts.get('PENDING', 0)}"
        f" · executing: {counts.get('EXECUTING', 0)}"
    )
    return "\n".join(out)


def task_create(
    title: str,
    project: str,
    description: str = "",
    model: str = "",
    effort: str = "",
    priority: int = 0,
) -> str:
    """Create a task in a project's Xylocopa INBOX.

    The task does not run: it waits in the INBOX until the user queues it
    in the Xylocopa web UI (or task_dispatch is called, if that tool is
    available). Use project_list to find project names.

    Args:
        title: Short task title (required, max 300 chars).
        project: Project name (required).
        description: Task body, markdown (optional). Put the full request
            here — the agent that eventually runs it sees only this task.
        model: Claude model id, e.g. claude-opus-5-5 or claude-sonnet-5.
            Empty = the project's default.
        effort: low | medium | high | xhigh | max. Empty = default.
        priority: 0 normal, 1 high.
    """
    if not project.strip():
        return "`project` is required. Use project_list to see project names."
    return base.task_create(title=title, project=project.strip(), description=description,
                            model=model, effort=effort, priority=priority)


_RO = ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                      idempotentHint=True, openWorldHint=False)
_WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False,
                         idempotentHint=False, openWorldHint=False)
_WRITE_IDEMPOTENT = ToolAnnotations(readOnlyHint=False, destructiveHint=False,
                                    idempotentHint=True, openWorldHint=False)

# (name, function, annotations, minimum tier)
TOOL_TABLE = (
    ("attention_summary", attention_summary, _RO, "read"),
    ("project_list", base.project_list, _RO, "read"),
    ("project_get", base.project_get, _RO, "read"),
    ("agent_list", base.agent_list, _RO, "read"),
    ("agent_get", base.agent_get, _RO, "read"),
    ("session_list", base.session_list, _RO, "read"),
    ("session_tail", base.session_tail, _RO, "read"),
    ("session_read", base.session_read, _RO, "read"),
    ("task_list", base.task_list, _RO, "read"),
    ("task_get", base.task_get, _RO, "read"),
    ("task_counts", base.task_counts, _RO, "read"),
    ("system_health", base.system_health, _RO, "read"),
    ("task_create", task_create, _WRITE, "inbox"),
    ("task_update", base.task_update, _WRITE_IDEMPOTENT, "inbox"),
    ("task_dispatch", base.task_dispatch, _WRITE_IDEMPOTENT, "dispatch"),
)


def tools_for_tier(tier: str) -> list[str]:
    level = TIERS.index(tier)
    return [name for name, _fn, _ann, need in TOOL_TABLE if TIERS.index(need) <= level]


def _instructions(tier: str) -> str:
    write_note = {
        "read": "This connector is read-only.",
        "inbox": ("task_create / task_update put work in a project's INBOX; "
                  "nothing runs until the user queues it in the Xylocopa web UI."),
        "dispatch": ("task_create / task_update put work in a project's INBOX; "
                     "task_dispatch queues a task and Xylocopa starts a Claude Code "
                     "agent for it within seconds — dispatch only when the user asked."),
    }[tier]
    return (
        "Xylocopa is the user's self-hosted manager for Claude Code agents running "
        "on their workstation: each agent is a Claude Code session in a project, and "
        "tasks are queued work that Xylocopa turns into agents. Start with "
        "attention_summary to see what needs the user (finished agents with unread "
        "replies, failed or review tasks); use agent_get or session_tail to read what "
        "an agent said. " + write_note + " No tool here can delete, stop, archive or "
        "message an agent; for those, the user uses the Xylocopa web UI."
    )


def build_server(tier: str, public_host: str | None, port: int) -> FastMCP:
    hosts = [f"127.0.0.1:{port}", f"localhost:{port}"]
    origins = [f"http://127.0.0.1:{port}", f"http://localhost:{port}",
               "https://claude.ai", "https://claude.com"]
    if public_host:
        hosts += [public_host, f"{public_host}:443"]
        origins.append(f"https://{public_host}")
    mcp = FastMCP(
        "xylocopa",
        instructions=_instructions(tier),
        host="127.0.0.1",
        port=port,
        streamable_http_path=MCP_PATH,
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=hosts,
            allowed_origins=origins,
        ),
    )
    enabled = set(tools_for_tier(tier))
    for name, fn, ann, _need in TOOL_TABLE:
        if name in enabled:
            mcp.add_tool(_audited(fn, name), name=name, annotations=ann)
    return mcp


def build_app(tier: str = "inbox", public_host: str | None = None,
              port: int = DEFAULT_PORT, allow_cidrs: str | None = None):
    if tier not in TIERS:
        raise ValueError(f"tier must be one of {TIERS}")
    mcp = build_server(tier, public_host, port)
    return RemoteGuard(mcp.streamable_http_app(), _parse_cidrs(allow_cidrs))


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _setup_logging() -> None:
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    os.makedirs(LOG_DIR, exist_ok=True)
    fh = logging.handlers.RotatingFileHandler(
        os.path.join(LOG_DIR, "mcp-remote.log"), maxBytes=5_000_000, backupCount=3)
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    logger.addHandler(fh)
    logger.addHandler(sh)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Xylocopa remote MCP endpoint (Claude connectors)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("new-token", help="create a bearer token (replaces any existing one)")
    sub.add_parser("revoke", help="delete the token; every request is refused until new-token")
    s = sub.add_parser("serve", help="serve MCP on 127.0.0.1")
    s.add_argument("--port", type=int, default=int(os.environ.get("XY_REMOTE_MCP_PORT", DEFAULT_PORT)))
    s.add_argument("--public-host", default=os.environ.get("XY_REMOTE_MCP_PUBLIC_HOST", ""),
                   help="public hostname the proxy serves (Host header allowlist)")
    s.add_argument("--tier", choices=TIERS, default=os.environ.get("XY_REMOTE_MCP_TIER", "inbox"))
    s.add_argument("--allow-cidrs", default=os.environ.get("XY_REMOTE_MCP_ALLOW_CIDRS", "anthropic"),
                   help="'anthropic' (default), 'any', or comma-separated CIDRs")
    args = p.parse_args(argv)

    if args.cmd == "new-token":
        token = new_token()
        print("New token (shown once; only its hash is stored):\n")
        print(f"  {token}\n")
        print("In Claude: Settings → Connectors → Add custom connector → "
              "sign-in method 'API key', sent as 'Authorization: Bearer'.")
        return 0
    if args.cmd == "revoke":
        print("Token revoked." if revoke_token() else "No token was set.")
        return 0

    import uvicorn

    _setup_logging()
    if not _stored_hash():
        logger.warning("no token set — every request will be refused (run new-token)")
    app = build_app(args.tier, args.public_host or None, args.port, args.allow_cidrs)
    logger.info("serving tier=%s tools=%s on 127.0.0.1:%d%s allow=%s",
                args.tier, ",".join(tools_for_tier(args.tier)), args.port, MCP_PATH,
                args.allow_cidrs)
    uvicorn.run(app, host="127.0.0.1", port=args.port, proxy_headers=False,
                server_header=False, access_log=False, limit_concurrency=32)
    return 0


if __name__ == "__main__":
    sys.exit(main())
