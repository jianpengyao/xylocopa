#!/usr/bin/env python3
"""Remote MCP endpoint for Tidier — lets Claude Duet / claude.ai custom
connectors read (and optionally queue) Tidier work over the internet.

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

Tool tiers (--tier): read < inbox < dispatch < act. Nothing at any tier
can delete, stop or archive anything. `act` adds agent_send / agent_answer,
which call Tidier's own HTTP API on loopback as a dedicated session
("Claude Duet (remote MCP)" in the web UI's session list — sign it out
there to cut them off).

With TIDIER_REMOTE_MCP_PUBLIC_HOST in .env, run.sh starts it together with the
backend (docs/remote-mcp.md). By hand, from the repo root:
    .venv/bin/python orchestrator/mcp_remote.py new-token
    .venv/bin/python orchestrator/mcp_remote.py serve --public-host HOST [--port 8441] [--tier inbox]
    .venv/bin/python orchestrator/mcp_remote.py revoke
    .venv/bin/python orchestrator/mcp_remote.py bridge-reset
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
import re
import secrets
import sys
import time
import urllib.error
import urllib.request
from collections import deque

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _SCRIPT_DIR)

import anyio  # noqa: E402
from mcp.server.fastmcp import FastMCP  # noqa: E402
from mcp.server.transport_security import TransportSecuritySettings  # noqa: E402
from mcp.types import ToolAnnotations  # noqa: E402

import brand  # noqa: E402
import card_text  # noqa: E402
import mcp_server as base  # noqa: E402

# ---------------------------------------------------------------------------
# Paths and defaults
# ---------------------------------------------------------------------------

STATE_DIR = (os.environ.get("TIDIER_REMOTE_MCP_STATE_DIR")
             or os.path.join(base.TIDIER_ROOT, "data", "remote_mcp"))
LOG_DIR = os.path.join(base.TIDIER_ROOT, os.environ.get("LOG_DIR", "logs"))  # as in log_config.py
MCP_PATH = "/mcp"
DEFAULT_PORT = brand.PORTS["remote"]
TOKEN_PREFIX = brand.NOW.duet_token  # an older token stays valid, only its hash counts

# Anthropic outbound ranges for connectors (platform.claude.com/docs/en/api/ip-addresses).
ANTHROPIC_OUTBOUND_CIDRS = ("160.79.104.0/21", "153.61.208.0/20")

# Bad-token throttle: this many 401s from one IP inside the window → 429.
AUTH_FAIL_LIMIT = 10
AUTH_FAIL_WINDOW_S = 600
_AUTH_FAIL_MAX_IPS = 10_000
_TRACE_REQ_BYTES = 64 * 1024   # enough request body to find the JSON-RPC method(s)
_TRACE_ERR_BYTES = 300         # start of an error response, for the log
_RPC_METHOD_RE = re.compile(r'"method"\s*:\s*"([^"]{1,64})"')

TIERS = ("read", "inbox", "dispatch", "act")

# The `act` tools drive agents through Tidier's own HTTP API (loopback),
# signed in with a dedicated session that shows up — and can be signed
# out — in the web UI's session list like any other device.
BACKEND_URL = (os.environ.get("TIDIER_BACKEND_URL")
               or f"http://127.0.0.1:{os.environ.get('PORT', brand.PORTS['backend'])}")
BRIDGE_LABEL = "Claude Duet (remote MCP)"
BRIDGE_USER_AGENT = "tidier-remote-mcp"
SEND_PREFIX = "[via Claude Duet] "
MAX_SEND_CHARS = 4000
MAX_CARD_CHARS = 6000  # of an approval card; the web UI shows all of it
MAX_TEXT_CHARS = 1000  # of a question, or of an option's label or description

logger = logging.getLogger("tidier.mcp_remote")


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


def _mark(name: str) -> None:
    """Note in the state directory that a request got in ("last-used") or came with
    a wrong token ("last-refused"). The web UI shows when: the time of the file."""
    path = os.path.join(STATE_DIR, name)
    try:
        with open(path, "a"):
            os.utime(path)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Bridge session — how the `act` tools reach the backend
# ---------------------------------------------------------------------------

class BridgeError(Exception):
    """The backend can't be reached or refused the bridge session."""


def _bridge_file() -> str:
    return os.path.join(STATE_DIR, "backend_session.json")


def _load_bridge() -> dict | None:
    try:
        with open(_bridge_file()) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if data.get("token") and data.get("session_id") else None


def _save_bridge(token: str, session_id: str) -> None:
    os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
    tmp = _bridge_file() + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"token": token, "session_id": session_id}, f)
    os.replace(tmp, _bridge_file())


def _create_bridge_session() -> dict:
    import auth_store
    db = base._get_write_session()
    try:
        token, row = auth_store.create_session(
            db, user_agent=BRIDGE_USER_AGENT, device_label=BRIDGE_LABEL)
        session_id = row.id
    finally:
        db.close()
    _save_bridge(token, session_id)
    logger.info("bridge session %s created", session_id)
    return {"token": token, "session_id": session_id}


def revoke_bridge(reason: str = "remote-mcp revoke") -> bool:
    """Sign the bridge session out and forget it locally."""
    state = _load_bridge()
    if state is None:
        return False
    import auth_store
    db = base._get_write_session()
    try:
        auth_store.revoke_session(db, state["session_id"], reason)
    finally:
        db.close()
    try:
        os.remove(_bridge_file())
    except FileNotFoundError:
        pass
    return True


def _http(method: str, path: str, body: dict | None, token: str):
    """One loopback call. Returns (status, headers, parsed JSON or {})."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BACKEND_URL + path, data=data, method=method, headers={
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        # Each call is an action the user asked Duet for (and Claude asked
        # them to approve), so it counts as activity for the idle lock.
        "X-User-Activity": "1",
    })
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            status, headers, raw = resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as e:
        status, headers, raw = e.code, e.headers, e.read()
    except (urllib.error.URLError, OSError) as e:
        raise BridgeError(f"Tidier backend unreachable at {BACKEND_URL}: {e}") from e
    try:
        parsed = json.loads(raw) if raw else {}
    except ValueError:
        parsed = {"detail": raw[:200].decode("utf-8", "replace")}
    return status, {k.lower(): v for k, v in headers.items()}, parsed


def _backend_down() -> str:
    """What to say if the backend doesn't answer, else "". Most tools here read
    the database, so without this nothing shows that it is down. Any answer will
    do; /api/health can take seconds."""
    try:
        urllib.request.urlopen(f"{BACKEND_URL}/api/auth/check", data=b"", timeout=5).close()
    except urllib.error.HTTPError:
        pass
    except OSError as e:
        return (f"The Tidier backend doesn't answer at {BACKEND_URL} ({e}): agents get no "
                "messages, and queued tasks start only once it is back.")
    return ""


def backend_call(method: str, path: str, body: dict | None = None):
    """Call the backend as the bridge session. Returns (status, JSON).

    An idle-locked or expired bridge session is replaced (the old one is
    signed out). A session the user signed out in the web UI stays out:
    `mcp_remote.py bridge-reset` is the way back. "invalid" means signed out,
    too: Tidier forgets a session 30 days after that (auth_store.purge_stale).
    """
    state = _load_bridge() or _create_bridge_session()
    reason = ""
    for attempt in range(2):
        status, headers, data = _http(method, path, body, state["token"])
        if status != 401:
            return status, data
        reason = headers.get("x-auth-reason", "")
        if reason in ("revoked", "invalid"):
            raise BridgeError(
                "The Claude Duet session was signed out in Tidier or is no longer "
                "known there. To allow it again, run `mcp_remote.py bridge-reset` on "
                "the workstation.")
        if attempt == 0 and reason in ("idle", "expired", "missing"):
            if reason in ("idle", "expired"):
                try:
                    revoke_bridge(reason=f"superseded ({reason})")
                except Exception:  # noqa: BLE001 — replacing it matters more
                    logger.exception("could not sign out the %s bridge session", reason)
            state = _create_bridge_session()
            continue
        break
    raise BridgeError(f"Tidier refused the bridge session ({reason or status}).")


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

    def __init__(self, app, allowed_nets, mcp_path: str = MCP_PATH, serving: dict | None = None):
        self.app = app
        self.serving = serving or {}  # for /healthz: with which settings this process runs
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
            return await self._reply(send, 200, {"ok": True, **self.serving})

        if path.rstrip("/") != self.mcp_path:
            if via_proxy:
                logger.info("404 ip=%s %s %s", ip, method, path)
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
            if token and via_proxy:
                _mark("last-refused")
            logger.warning("unauthorized ip=%s %s %s (%s)", ip, method, path,
                           "bad token" if token else "no token")
            return await self._reply(send, 401, {"error": "unauthorized"},
                                     [(b"www-authenticate", b'Bearer realm="%s"' % brand.NOW.slug.encode())])

        return await self._traced(scope, receive, send, ip, method, path)

    async def _traced(self, scope, receive, send, ip, method, path):
        """Pass an authenticated request through, logging the JSON-RPC method,
        the response status and the time taken (and the start of any error body)."""
        t0 = time.monotonic()
        req = bytearray()
        state = {"status": None, "err": bytearray()}

        async def recv():
            msg = await receive()
            if msg.get("type") == "http.request" and len(req) < _TRACE_REQ_BYTES:
                req.extend(msg.get("body", b"")[:_TRACE_REQ_BYTES - len(req)])
            return msg

        async def snd(msg):
            if msg["type"] == "http.response.start":
                state["status"] = msg["status"]
            elif (msg["type"] == "http.response.body" and (state["status"] or 0) >= 400
                  and len(state["err"]) < _TRACE_ERR_BYTES):
                state["err"].extend(msg.get("body", b"")[:_TRACE_ERR_BYTES - len(state["err"])])
            await send(msg)

        try:
            await self.app(scope, recv, snd)
        finally:
            if 200 <= (state["status"] or 0) < 300 and self.client_ip(scope)[1]:
                _mark("last-used")
            rpc = ",".join(_RPC_METHOD_RE.findall(req.decode("utf-8", "replace"))) or "-"
            extra = ""
            if rpc.startswith("initialize"):
                extra = " ua=%s" % (_header(scope, b"user-agent") or "-")
            if state["err"]:
                extra += " body=%s" % bytes(state["err"]).decode("utf-8", "replace")
            logger.info("ok ip=%s %s %s rpc=%s status=%s ms=%d%s", ip, method, path, rpc,
                        state["status"], (time.monotonic() - t0) * 1000, extra)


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


_LIVE_STATUSES = ("STARTING", "IDLE", "EXECUTING")


def _pending_cards(db, project: str = "", agent_id: str = "") -> list[dict]:
    """Unanswered interactive cards (AskUserQuestion, plan approval,
    permission prompt) of live agents from the last 3 days, newest first,
    one entry per tool_use_id. "open" has the questions still to answer."""
    sql = (
        f"SELECT m.agent_id, a.name, {base._shown_project('a.project')}, m.tool_use_id, m.metadata, m.created_at "
        "FROM messages m JOIN agents a ON a.id = m.agent_id "
        "WHERE a.status IN ('STARTING', 'IDLE', 'EXECUTING') AND a.project NOT LIKE '.%' "
        "  AND m.metadata LIKE '%\"interactive\"%' "
        "  AND m.created_at >= datetime('now', '-3 days')"
    )
    args: list = []
    if project:
        sql += " AND a.project = ?"
        args.append(base._folder_name(project))
    if agent_id:
        sql += " AND a.id = ?"
        args.append(agent_id)
    sql += " ORDER BY m.created_at DESC LIMIT 50"
    cards, seen = [], set()
    for r in db.execute(sql, args).fetchall():
        try:
            items = json.loads(r["metadata"] or "{}").get("interactive") or []
        except ValueError:
            continue
        for it in items:
            tuid = it.get("tool_use_id") or r["tool_use_id"]
            if not tuid or tuid in seen:
                continue
            seen.add(tuid)
            still_open = card_text.open_questions(it)
            if it.get("answer") not in (None, "") and not still_open:
                continue
            cards.append({"agent_id": r["agent_id"], "agent_name": r["name"],
                          "project": r["project"], "asked_at": r["created_at"],
                          "tool_use_id": tuid, "type": it.get("type"), "item": it, "open": still_open})
    return cards


def _one_line(value, limit: int = MAX_TEXT_CHARS) -> str:
    """On one line. The user decides on what Claude reads out, so a cut has to show."""
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[:limit] + "… (cut; full text in the web UI)"


def _card_lines(card: dict) -> list[str]:
    it = card["item"]
    head = (f"- **{card['agent_name']}** · {card['project']} · agent `{card['agent_id']}`"
            f" · asked {str(card['asked_at'])[:16]}")
    if card["type"] == "ask_user_question":
        questions = it.get("questions") or []
        which = "question" if len(card["open"]) == len(questions) else "question that is still open"
        lines = [head, f"  question card `{card['tool_use_id']}`: reply with agent_answer "
                       f"(one option number per {which}), or in the Tidier web UI"]
        for qi, q in enumerate(questions):
            if qi not in card["open"]:
                chosen, options = it["selected_indices"][str(qi)], q.get("options") or []
                label = options[chosen].get("label") if chosen < len(options) else chosen
                lines.append(f"  Q{qi + 1} [{q.get('header', '')}] {_one_line(q.get('question'))}"
                             f" (already answered: {_one_line(label)})")
                continue
            multi = " (multi-select: answer in the web UI)" if q.get("multiSelect") else ""
            lines.append(f"  Q{qi + 1} [{q.get('header', '')}] {_one_line(q.get('question'))}{multi}")
            for oi, opt in enumerate(q.get("options") or []):
                desc = _one_line(opt.get("description"))
                lines.append(f"     {oi}. {_one_line(opt.get('label'))}" + (f": {desc}" if desc else ""))
        return lines
    if card["type"] == "exit_plan_mode":
        return [head, "  wants its plan approved. The user can do that in the Tidier web UI"]
    review = it.get("review") or {}
    asked = review.get("title") or ": ".join(filter(None, [it.get("tool_name") or "a tool", it.get("summary")]))
    asked = " ".join(asked.split())
    lines = card_text.listed(review)
    if review.get("show_command"):
        lines += ["The whole command:", *(f"  {line}" for line in review["command"].splitlines())]
    text = "\n".join(f"  {line}" for line in [f"approval card: {asked}", *lines])
    if len(text) > MAX_CARD_CHARS:
        text = f"{text[:MAX_CARD_CHARS]}\n  … the rest is on the card"
    return [head, text, "  Only the user can answer this card, with Allow or Deny in the Tidier web UI"]


def attention_summary(project: str = "") -> str:
    """What needs the user's attention in Tidier right now.

    Lists agents waiting for an answer (each question with its numbered
    options, each approval card with what would be deleted and why), live
    agents (finished with unread replies first, then running), agents that
    errored in the last 24h, and tasks waiting on the user (FAILED or
    TIMEOUT in the last 7 days, and INBOX tasks that could not start, with
    the reason), plus INBOX / queued counts. Start here, then
    use session_tail on an agent to read what it said. Approval cards can only
    be answered by the user, in Tidier.

    Args:
        project: Limit to one project (optional).
    """
    db = base._get_db()
    if db is None:
        return "Tidier database not found. Is Tidier running?"

    proj_sql, proj_args = ("", ())
    if project:
        proj_sql, proj_args = (" AND project = ?", (base._folder_name(project),))
    try:
        cards = _pending_cards(db, project)
        agents = db.execute(
            f"SELECT id, name, {base._shown_project('project')}, status, unread_count, muted, "
            "       last_message_preview, last_message_at, created_at "
            "FROM agents WHERE project NOT LIKE '.%' "
            "  AND COALESCE(is_subagent, 0) = 0 "
            "  AND status IN ('STARTING', 'IDLE', 'EXECUTING')" + proj_sql +
            " ORDER BY COALESCE(last_message_at, created_at) DESC LIMIT 60",
            proj_args,
        ).fetchall()
        errored = db.execute(
            f"SELECT id, name, {base._shown_project('project')}, last_message_preview, last_message_at "
            "FROM agents WHERE project NOT LIKE '.%' AND status = 'ERROR' "
            "  AND COALESCE(last_message_at, created_at) >= datetime('now', '-1 day')"
            + proj_sql + " ORDER BY last_message_at DESC LIMIT 20",
            proj_args,
        ).fetchall()
        task_proj_sql = " AND project_name = ?" if project else ""
        waiting = db.execute(
            f"SELECT id, title, {base._shown_project('project_name')}, status, error_message, "
            "       COALESCE(completed_at, started_at, created_at) AS ts "
            "FROM tasks WHERE (status IN ('REVIEW', 'CONFLICT', 'FAILED', 'TIMEOUT') "
            "  AND COALESCE(completed_at, started_at, created_at) >= datetime('now', '-7 days')"
            # Queued, but not started (project_programs.py). Nothing says when, so whatever its age.
            "  OR status = 'INBOX' AND error_message != '')"
            + task_proj_sql + " ORDER BY status = 'INBOX' DESC, ts DESC LIMIT 30",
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
        return (f"- **{r['name']}** · {r['project']} · id `{r['id']}` · {ts}{muted}\n"
                f"  {preview}")

    unread = [r for r in agents if r["status"] == "IDLE" and (r["unread_count"] or 0) > 0]
    running = [r for r in agents if r["status"] in ("EXECUTING", "STARTING")]
    idle = [r for r in agents if r["status"] == "IDLE" and not (r["unread_count"] or 0)]

    out = ["# Tidier: needs you" + (f" ({project})" if project else "")]
    out.append(f"\n## Waiting for your answer ({len(cards)})")
    for card in cards:
        out += _card_lines(card)
    if not cards:
        out.append("- none")
    out.append(f"\n## Finished, unread replies ({len(unread)})")
    out += [_agent_line(r) for r in unread] or ["- none"]
    out.append(f"\n## Running now ({len(running)})")
    out += [_agent_line(r) for r in running] or ["- none"]
    if errored:
        out.append(f"\n## Errored in the last 24h ({len(errored)})")
        out += [f"- **{r['name']}** · {r['project']} · id `{r['id']}`" for r in errored]
    out.append(f"\n## Tasks waiting on the user, last 7 days ({len(waiting)})")
    out += [
        f"- [{r['status']}] {r['title'] or '(untitled)'} · {r['project_name']} · id `{r['id']}`"
        + (f"\n  error: {_one_line(r['error_message'], 300)}" if r["error_message"] else "")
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
    """Create a task in a project's Tidier INBOX.

    The task does not run: it waits in the INBOX until the user queues it
    in the Tidier web UI (or task_dispatch is called, if that tool is
    available). Use project_list to find project names.

    Args:
        title: Short task title (required, max 300 chars).
        project: Project name (required).
        description: Task body, markdown (optional). Put the full request
            here: the agent that eventually runs it sees only this task.
        model: Claude model id, if the user names a model, e.g.
            claude-opus-5-6 or claude-sonnet-5-6. Empty = the project's default.
        effort: low | medium | high | xhigh | max | ultracode, if the user
            asks for one. Empty = Claude Code's default for the model.
        priority: 0 normal, 1 high. Only a note: it doesn't change when the
            task starts.
    """
    if not project.strip():
        return "`project` is required. Use project_list to see project names."
    return base.task_create(title=title, project=project.strip(), description=description,
                            model=model, effort=effort, priority=priority)


@functools.wraps(base.task_dispatch)
def task_dispatch(task_id: str) -> str:
    text, down = base.task_dispatch(task_id), _backend_down()
    return f"{text.replace(base.STARTS_SOON, '').rstrip()} {down}" if down else text


def system_health() -> str:
    """Lightweight check whether Tidier runs.

    Asks the backend for a sign of life, verifies that the database file exists
    and is readable and the registry file is parseable, and reports total counts
    for projects/tasks/agents. Use this before queuing work to confirm that
    Tidier is up.
    """
    title, checks = base.system_health().split("\n", 1)
    down = _backend_down()
    return f"{title}\n- backend: {f'DOWN. {down}' if down else 'OK'}\n{checks}"


def _resolve_live_agent(identifier: str):
    """Exact agent id, or a prefix of 6+ chars matching exactly one agent.
    Returns (row, error)."""
    ident = (identifier or "").strip()
    if len(ident) < 6:
        return None, "Give the agent id (at least 6 characters). See attention_summary or agent_list."
    db = base._get_db()
    if db is None:
        return None, "Tidier database not found."
    try:
        rows = db.execute(
            f"SELECT id, name, {base._shown_project('project')}, status FROM agents "
            "WHERE substr(id, 1, ?) = ? LIMIT 3",
            (len(ident), ident),
        ).fetchall()
    finally:
        db.close()
    exact = [r for r in rows if r["id"] == ident]
    if exact:
        rows = exact
    if not rows:
        return None, f"No agent with id `{ident}`."
    if len(rows) > 1:
        return None, (f"`{ident}` matches several agents ("
                      + ", ".join(f"`{r['id']}` {r['name']}" for r in rows) + "); use the full id.")
    row = rows[0]
    if row["status"] not in _LIVE_STATUSES:
        return None, (f"Agent **{row['name']}** is {row['status']}; it can't take messages. "
                      "Resume it in the Tidier web UI first.")
    return row, None


def _clean_text(text: str) -> str:
    return "".join(c for c in (text or "") if c in "\n\t" or c.isprintable()).strip()


def agent_send(agent_id: str, message: str) -> str:
    """Send a message to a running Tidier agent, as if the user typed it in
    that agent's chat. The agent sees it prefixed with "[via Claude Duet]".

    Agents run with full permissions on the user's workstation, so a message
    is an instruction they will act on. Only send what the user asked you to
    send, to the agent they meant; when unsure which agent, ask first.

    If the agent is busy, the message queues and is delivered when its
    current turn ends. Read the reply later with session_tail(agent_id).

    Args:
        agent_id: Agent id (from attention_summary / agent_list); a unique
            prefix of 6+ characters works.
        message: The text to send (max 4000 characters).
    """
    text = _clean_text(message)
    if not text:
        return "The message is empty."
    if len(text) > MAX_SEND_CHARS:
        return f"The message is {len(text)} characters; the limit is {MAX_SEND_CHARS}."
    row, err = _resolve_live_agent(agent_id)
    if err:
        return err
    try:
        status, data = backend_call("POST", f"/api/agents/{row['id']}/messages",
                                    {"content": SEND_PREFIX + text})
    except BridgeError as e:
        return str(e)
    if status >= 400:
        return f"Tidier did not accept the message ({status}): {data.get('detail', data)}"
    when = ("queued: it is at work and will read this when its turn ends"
            if row["status"] == "EXECUTING" else "delivered")
    return (f"Message to **{row['name']}** ({row['project']}, `{row['id']}`) {when}. "
            f"Read the reply later with session_tail(\"{row['id']}\").")


def agent_answer(agent_id: str, tool_use_id: str, choices: list[int]) -> str:
    """Answer an agent's pending multiple-choice question card
    (AskUserQuestion), exactly as tapping the options in Tidier would.

    attention_summary lists pending cards with their tool_use_id, questions
    and numbered options. Pass one 0-based option number per question, in
    question order. If the card has some answers already, pass numbers only for
    the questions that are still open. Multi-select questions, plans and approval
    cards are answered by the user in the Tidier web UI.

    Args:
        agent_id: Agent id (or a unique prefix of 6+ characters).
        tool_use_id: The card's id, as listed by attention_summary.
        choices: Option number for each open question, e.g. [0] or [2, 0].
    """
    row, err = _resolve_live_agent(agent_id)
    if err:
        return err
    db = base._get_db()
    if db is None:
        return "Tidier database not found."
    try:
        cards = [c for c in _pending_cards(db, agent_id=row["id"])
                 if c["tool_use_id"] == tool_use_id]
    finally:
        db.close()
    if not cards:
        return (f"No unanswered card `{tool_use_id}` on agent `{row['id']}`. It may "
                "already be answered. Check attention_summary.")
    card = cards[0]
    if card["type"] != "ask_user_question":
        return ("Only the user can answer this card, in the Tidier web UI. "
                "Telling the agent that they agree doesn't answer it either.")
    questions, still_open = card["item"].get("questions") or [], card["open"]
    if not isinstance(choices, list) or len(choices) != len(still_open):
        what = "question(s)" if len(still_open) == len(questions) else (
            f"open question(s), {', '.join(f'Q{qi + 1}' for qi in still_open)}")
        return f"This card has {len(still_open)} {what}; pass exactly that many choices."
    picked = []
    for qi, sel in zip(still_open, choices):
        q = questions[qi]
        options = q.get("options") or []
        if q.get("multiSelect"):
            return f"Q{qi + 1} is multi-select; answer this card in the Tidier web UI."
        if not isinstance(sel, int) or not 0 <= sel < len(options):
            return f"Q{qi + 1} has options 0 to {len(options) - 1}; got {sel!r}."
        picked.append(f"Q{qi + 1} → {options[sel].get('label', str(sel))}")
    if len(still_open) < len(questions):
        # The agent may have moved on since the first answer. The last one would
        # then send an Escape into its turn, so look for the hook that waits.
        try:
            status, waiting = backend_call("GET", f"/api/agents/{row['id']}/permissions/pending")
        except BridgeError as e:
            return str(e)
        if status >= 400 or card["item"].get("request_id") not in [w["request_id"] for w in waiting]:
            return (f"**{row['name']}** no longer waits for this card: it has moved on, or "
                    "Tidier was restarted. Nothing was sent.")
    for qi, sel in zip(still_open, choices):
        try:
            status, data = backend_call("POST", f"/api/agents/{row['id']}/answer", {
                "tool_use_id": tool_use_id, "type": "ask_user_question",
                "selected_index": sel, "question_index": qi,
            })
        except BridgeError as e:
            return str(e) + (f" (questions 1 to {qi} were already answered)" if qi else "")
        if status >= 400:
            done = f" Questions 1 to {qi} were answered." if qi else ""
            return f"Tidier refused the answer to Q{qi + 1} ({status}): {data.get('detail', data)}.{done}"
    return f"Answered **{row['name']}**: {'; '.join(picked)}."


_RO = ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                      idempotentHint=True, openWorldHint=False)
_WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False,
                         idempotentHint=False, openWorldHint=False)
_WRITE_IDEMPOTENT = ToolAnnotations(readOnlyHint=False, destructiveHint=False,
                                    idempotentHint=True, openWorldHint=False)
# destructiveHint: an agent acts on what it is told, with full permissions —
# clients that honour the hint ask the user before each call.
_ACT = ToolAnnotations(readOnlyHint=False, destructiveHint=True,
                       idempotentHint=False, openWorldHint=False)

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
    ("system_health", system_health, _RO, "read"),
    ("task_create", task_create, _WRITE, "inbox"),
    ("task_update", base.task_update, _WRITE_IDEMPOTENT, "inbox"),
    ("task_dispatch", task_dispatch, _WRITE_IDEMPOTENT, "dispatch"),
    ("agent_send", agent_send, _ACT, "act"),
    ("agent_answer", agent_answer, _ACT, "act"),
)


def tools_for_tier(tier: str) -> list[str]:
    level = TIERS.index(tier)
    return [name for name, _fn, _ann, need in TOOL_TABLE if TIERS.index(need) <= level]


def _instructions(tier: str) -> str:
    write_note = {
        "read": "This connector is read-only.",
        "inbox": ("task_create / task_update put work in a project's INBOX; "
                  "nothing runs until the user queues it in the Tidier web UI."),
        "dispatch": ("task_create / task_update put work in a project's INBOX; "
                     "task_dispatch queues a task and Tidier starts a Claude Code "
                     "agent for it within seconds. Dispatch only when the user asked "
                     "for the task to run."),
        "act": ("task_create / task_update put work in a project's INBOX; "
                "task_dispatch queues a task and Tidier starts an agent for it "
                "within seconds. Dispatch only when the user asked for the task to run. "
                "agent_send relays the user's words to a running agent and "
                "agent_answer picks options on an agent's question card. Agents run "
                "with full permissions on the user's workstation: send or answer only "
                "what the user asked for, to the agent they meant."),
    }[tier]
    return (
        "Tidier is the user's self-hosted manager for Claude Code agents running "
        "on their workstation: each agent is a Claude Code session in a project, and "
        "tasks are queued work that Tidier turns into agents. Start with "
        "attention_summary to see what needs the user (finished agents with unread "
        "replies, questions and failed tasks); use agent_get or session_tail to read what "
        "an agent said. " + write_note + " An approval card asks whether an agent may "
        "delete something: tell the user what it lists and why, and that only they can "
        "answer it, in the Tidier web UI. No tool here can delete, stop or archive "
        "anything; for those, the user uses the Tidier web UI, too."
    )


def build_server(tier: str, public_host: str | None, port: int) -> FastMCP:
    hosts = [f"127.0.0.1:{port}", f"localhost:{port}"]
    origins = [f"http://127.0.0.1:{port}", f"http://localhost:{port}",
               "https://claude.ai", "https://claude.com"]
    if public_host:
        hosts += [public_host, f"{public_host}:443"]
        origins.append(f"https://{public_host}")
    mcp = FastMCP(
        brand.NOW.slug,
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
    return RemoteGuard(mcp.streamable_http_app(), _parse_cidrs(allow_cidrs),
                       serving={"tier": tier, "public_host": public_host or ""})


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

_NO_SECRETS = "TIDIER_REMOTE_MCP_NO_SECRETS"  # set in the environment made below


def _without_secrets() -> dict[str, str]:
    """The environment to serve in. This process can be reached from the internet
    and needs no keys: neither those in .env nor what the shell or the agent that
    started it has. Those in .env stay as empty values, or config.py would load
    them again."""
    from dotenv import dotenv_values

    import env_file
    from route_helpers import _SECRET_NAME, private_env_vars
    private = private_env_vars()
    kept = {k: v for k, v in os.environ.items() if k not in private and not _SECRET_NAME.search(k)}
    return {**kept, **{k: "" for k in dotenv_values(env_file.ENV_PATH) if _SECRET_NAME.search(k)}, _NO_SECRETS: "1"}


class _OneLine(logging.Formatter):
    """Strangers choose the path that gets logged: a line break in it (%0a) would
    let them write lines of their own into the log."""

    def formatMessage(self, record):
        return re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]", lambda m: repr(m[0])[1:-1], super().formatMessage(record))


def _setup_logging() -> None:
    fmt = _OneLine("%(asctime)s %(levelname)s %(message)s")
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
    p = argparse.ArgumentParser(description="Tidier remote MCP endpoint (Claude connectors)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("new-token", help="create a bearer token (replaces any existing one)")
    sub.add_parser("revoke", help="delete the token (every request is refused until "
                   "new-token) and sign out the bridge session")
    sub.add_parser("bridge-reset", help="sign out the bridge session the act tools use; "
                   "the next act call signs in a fresh one")
    s = sub.add_parser("serve", help="serve MCP on 127.0.0.1")
    s.add_argument("--port", type=int, default=int(os.environ.get("TIDIER_REMOTE_MCP_PORT") or DEFAULT_PORT))
    s.add_argument("--public-host", default=os.environ.get("TIDIER_REMOTE_MCP_PUBLIC_HOST", ""),
                   help="public hostname the proxy serves (Host header allowlist)")
    s.add_argument("--tier", choices=TIERS, default=os.environ.get("TIDIER_REMOTE_MCP_TIER") or "inbox")
    s.add_argument("--allow-cidrs", default=os.environ.get("TIDIER_REMOTE_MCP_ALLOW_CIDRS") or "anthropic",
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
        if revoke_bridge():
            print("Bridge session signed out.")
        return 0
    if args.cmd == "bridge-reset":
        print("Bridge session signed out." if revoke_bridge(reason="bridge-reset")
              else "No bridge session was active.")
        try:
            os.remove(_bridge_file())
        except FileNotFoundError:
            pass
        return 0

    if _NO_SECRETS not in os.environ:  # start over: /proc/<pid>/environ keeps what a process began with
        os.execve(sys.executable, [sys.executable, os.path.abspath(__file__), *(sys.argv[1:] if argv is None else argv)],
                  _without_secrets())

    import uvicorn

    _setup_logging()
    if not _stored_hash():
        logger.warning("no token set, so every request will be refused (run new-token)")
    app = build_app(args.tier, args.public_host or None, args.port, args.allow_cidrs)
    logger.info("serving tier=%s tools=%s on 127.0.0.1:%d%s allow=%s",
                args.tier, ",".join(tools_for_tier(args.tier)), args.port, MCP_PATH,
                args.allow_cidrs)
    uvicorn.run(app, host="127.0.0.1", port=args.port, proxy_headers=False,
                server_header=False, access_log=False, limit_concurrency=32)
    return 0


if __name__ == "__main__":
    sys.exit(main())
