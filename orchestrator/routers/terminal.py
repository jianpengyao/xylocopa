"""Interactive web terminal — attach to a tmux session over WebSocket.

``/ws/terminal/{agent_id}`` bridges a browser xterm.js client to a dedicated
``tmux attach-session`` client running in a server-side PTY. Closing the
socket just detaches that tmux client; the underlying session keeps running.

``/ws/terminal-shell`` does the same for a plain shell that is not tied to an
agent: the shared ``tidier-shell`` session, started on the first connect.

Protocol:
  client -> server (text/JSON):  {"type": "input",  "data": "<keys>"}
                                 {"type": "resize", "cols": N, "rows": M}
                                 {"type": "ping"}
  server -> client (binary):     raw PTY output bytes
  server -> client (text/JSON):  {"type": "exit"}   tmux client ended (detach/kill)
                                 {"type": "error", "message": "..."}
                                 {"type": "pong"}

Auth mirrors /ws/status (ws_auth.py): HTTP middleware does not cover
WebSocket handshakes, so a one-time ``?ticket=`` from POST /api/auth/ws-ticket
is checked in-endpoint (close 4001 + reason on failure), and a watchdog closes
the socket with 4001 when the session is revoked, expires or goes idle.
A socket accepted while protection was off is closed 4001 when it is
switched on (ws_auth.track_open).
"""

import asyncio
import fcntl
import json
import logging
import os
import pty
import struct
import subprocess
import termios

from fastapi import APIRouter
from starlette.websockets import WebSocket, WebSocketDisconnect

import brand
import ws_auth
from route_helpers import subprocess_clean_env, tmux_session_candidates

logger = logging.getLogger(__name__)

router = APIRouter()

_MAX_COLS = 500
_MAX_ROWS = 300

# Not with the prefix of agent sessions, which cleanup and reconcile look for
# (route_helpers.is_managed_tmux_session).
SHELL_SESSION = f"{brand.NOW.slug}-shell"


def _resolve_tmux_session(agent) -> str | None:
    """Find the live tmux session for an agent.

    Managed agents live in a session named after them. CLI-attached agents
    only have a recorded pane — resolve its owning session. ``=`` forces
    exact-match targets (no prefix matching).
    """
    for name in tmux_session_candidates(agent.id):
        r = subprocess.run(
            ["tmux", "has-session", "-t", f"={name}"],
            capture_output=True, timeout=5,
        )
        if r.returncode == 0:
            return name
    if agent.tmux_pane:
        r = subprocess.run(
            ["tmux", "display-message", "-p", "-t", agent.tmux_pane, "#{session_name}"],
            capture_output=True, text=True, timeout=5,
        )
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    return None


def _ensure_shell_session() -> str:
    """Start the shared shell session unless it is running; return its name.

    The shell starts in $HOME. Like the agent sessions, it gets the tmux
    server's environment, not the orchestrator's.

    One that still runs under a former name of ours goes on.
    """
    def _alive(name: str = SHELL_SESSION) -> bool:
        return subprocess.run(
            ["tmux", "has-session", "-t", f"={name}"],
            capture_output=True, timeout=5,
        ).returncode == 0

    for name in (f"{b.slug}-shell" for b in brand.OWN):
        if _alive(name):
            return name
    r = subprocess.run(
        ["tmux", "new-session", "-d", "-s", SHELL_SESSION, "-c", os.path.expanduser("~")],
        capture_output=True, text=True, timeout=5, env=subprocess_clean_env(),
    )
    # A concurrent connect may have created it first ("duplicate session").
    if r.returncode != 0 and not _alive():
        raise OSError(f"tmux new-session failed: {r.stderr.strip()}")
    return SHELL_SESSION


def _spawn_attach_client(session: str) -> tuple[subprocess.Popen, int]:
    """Spawn ``tmux attach`` on a fresh PTY; return (proc, master_fd)."""
    # Most-recently-active client drives the window size, so a small phone
    # client doesn't shrink the user's desktop tmux view. Window option on
    # the session's (single) window; best-effort. Window targets don't
    # accept the "=" exact prefix — "name:" targets the session's windows.
    subprocess.run(
        ["tmux", "set-option", "-w", "-t", f"{session}:", "window-size", "latest"],
        capture_output=True, timeout=5,
    )

    master, slave = pty.openpty()
    env = {k: v for k, v in os.environ.items() if k != "TMUX"}
    env["TERM"] = "xterm-256color"
    try:
        proc = subprocess.Popen(
            ["tmux", "attach-session", "-t", f"={session}"],
            preexec_fn=lambda: os.login_tty(slave),  # setsid + ctty + stdio on the PTY
            pass_fds=(slave,),
            env=env,
        )
    finally:
        os.close(slave)
    return proc, master


def _write_all(fd: int, data: bytes) -> None:
    """Blocking full write — runs in executor so a huge paste can't stall the loop."""
    while data:
        n = os.write(fd, data)
        data = data[n:]


def _detach(proc: subprocess.Popen, master: int) -> None:
    """Detach the tmux client and close its PTY (blocking; executor)."""
    _reap(proc)
    try:
        os.close(master)
    except OSError:
        pass


def _reap(proc: subprocess.Popen) -> None:
    """Terminate the tmux client (a detach, not a session kill) and reap it."""
    try:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
    except OSError:
        pass


@router.websocket("/ws/terminal/{agent_id}")
async def terminal_ws(ws: WebSocket, agent_id: str):
    # Refuses (accept + close 4001) on its own; on success the socket is
    # still unaccepted, so the accept below stays the only one.
    ctx = await ws_auth.authorize_ws(ws)
    if ctx is None:
        return

    from database import SessionLocal
    from models import Agent

    db = SessionLocal()
    try:
        agent = db.get(Agent, agent_id)
    finally:
        db.close()
    await ws.accept()
    if agent is None:
        await ws.send_text(json.dumps({"type": "error", "message": "Unknown agent"}))
        await ws.close(code=4404)
        return

    session = _resolve_tmux_session(agent)
    if session is None:
        await ws.send_text(json.dumps(
            {"type": "error", "message": "No live tmux session for this agent"}))
        await ws.close(code=4404)
        return

    await _bridge(ws, ctx, session, f"agent {agent_id[:8]}")


@router.websocket("/ws/terminal-shell")
async def shell_terminal_ws(ws: WebSocket):
    """A shell not tied to any agent: the shared ``tidier-shell`` session.

    It keeps running after the socket closes, like an agent's session.
    """
    ctx = await ws_auth.authorize_ws(ws)
    if ctx is None:
        return
    await ws.accept()
    try:
        session = await asyncio.to_thread(_ensure_shell_session)
    except (OSError, subprocess.SubprocessError) as e:
        logger.error("terminal: shell session start failed: %s", e)
        await ws.send_text(json.dumps(
            {"type": "error", "message": "Could not start the shell session"}))
        await ws.close(code=1011)
        return
    await _bridge(ws, ctx, session, "shell")


async def _bridge(ws: WebSocket, ctx, session: str, label: str) -> None:
    """Attach a tmux client to `session` on a PTY and pump it over `ws`
    (already accepted) until either side ends."""
    try:
        proc, master = _spawn_attach_client(session)
    except OSError as e:
        logger.error("terminal: PTY spawn failed for %s: %s", session, e)
        await ws.send_text(json.dumps({"type": "error", "message": "PTY spawn failed"}))
        await ws.close(code=1011)
        return

    logger.info("terminal: attached ws client to %s (%s, pid %d)",
                session, label, proc.pid)

    loop = asyncio.get_running_loop()
    out_q: asyncio.Queue[bytes] = asyncio.Queue()

    def _on_master_readable():
        try:
            data = os.read(master, 65536)
        except OSError:  # EIO — child exited, PTY torn down
            data = b""
        if data:
            out_q.put_nowait(data)
        else:
            loop.remove_reader(master)
            out_q.put_nowait(b"")  # EOF sentinel

    loop.add_reader(master, _on_master_readable)

    async def _pump_output():
        while True:
            chunk = await out_q.get()
            if not chunk:
                break
            await ws.send_bytes(chunk)
        # tmux client ended (user detached inside tmux, or session was killed)
        try:
            await ws.send_text(json.dumps({"type": "exit"}))
            await ws.close(code=1000)
        except Exception:
            pass

    pump = asyncio.create_task(_pump_output())
    # On a 4001 the pump stops first, so no output follows the close frame.
    wd = ws_auth.start_watchdog(ws, ctx, pump.cancel)
    # Accepted without a session: closed 4001 when protection is switched on.
    ws_auth.track_open(ws, ctx, pump.cancel)

    try:
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                break
            text = msg.get("text")
            if text is None:
                raw = msg.get("bytes")
                if raw:
                    await loop.run_in_executor(None, _write_all, master, raw)
                continue
            try:
                payload = json.loads(text)
            except ValueError:
                continue
            mtype = payload.get("type")
            if mtype == "input":
                data = str(payload.get("data", "")).encode("utf-8", "ignore")
                if data:
                    await loop.run_in_executor(None, _write_all, master, data)
            elif mtype == "resize":
                try:
                    cols = max(2, min(_MAX_COLS, int(payload.get("cols", 80))))
                    rows = max(2, min(_MAX_ROWS, int(payload.get("rows", 24))))
                    # TIOCSWINSZ delivers SIGWINCH to the tmux client for us
                    fcntl.ioctl(master, termios.TIOCSWINSZ,
                                struct.pack("HHHH", rows, cols, 0, 0))
                except (ValueError, OSError):
                    pass
            elif mtype == "ping":
                await ws.send_text('{"type": "pong"}')
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        if wd is not None:
            wd.cancel()
        ws_auth.untrack_open(ws)
        pump.cancel()
        try:
            loop.remove_reader(master)
        except Exception:
            pass
        # Shielded: when the handler itself is cancelled (server shutdown),
        # cancelling the await would also cancel the queued executor job, and
        # the tmux client and PTY would never be cleaned up.
        await asyncio.shield(loop.run_in_executor(None, _detach, proc, master))
        logger.info("terminal: detached ws client from %s (%s)", session, label)
