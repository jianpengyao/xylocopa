"""Shared helpers and constants used across multiple routers."""

import asyncio
import json
import logging
import os
import shlex
import subprocess as _sp
import tempfile

from dotenv import dotenv_values
from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

import re

import brand
import env_file
import hook_auth
import own_env
from agent_dispatcher import ACTIVE_STATUSES
from config import CLAUDE_BIN, PORT
from models import Agent, Project, StarredSession, Task
from schemas import AgentBrief

logger = logging.getLogger("orchestrator")

# Serialize tmux agent launches so only one proceeds at a time.
tmux_launch_sem = asyncio.Semaphore(1)

# ---- Module-level constants (extracted from inline magic numbers) ----

# tmux command timeout (seconds) — used for send-keys, kill-pane, etc.
TMUX_CMD_TIMEOUT = 5

# Maximum seconds to wait for Claude TUI to start / initialize
TUI_STARTUP_TIMEOUT = 30

# Seconds to settle after TUI REPL mount before sending prompt.
# The status bar detection in _launch_tmux_background is the
# "REPL fully mounted" signal; the React input handler wires up
# in the next 1-2 frames after status-bar render, so this buffer
# only needs to cover that gap.  Larger values just pad first-prompt
# latency.  Was 3.0 → 0.5 (commit 03285cb) → 0.3 here.  If prompts
# start dropping characters or Enter doesn't fire onSubmit, raise
# back to 0.5.
TUI_SETTLE_DELAY = 0.3

# Max file size for project browser (bytes)
BROWSE_MAX_FILE_SIZE = 512 * 1024  # 512 KB

# Max concurrent agent launches allowed in STARTING state
MAX_STARTING_AGENTS = 10

# Pre-flight import check timeout (seconds)
IMPORT_CHECK_TIMEOUT = 15

# Anthropic API request timeout (seconds)
API_REQUEST_TIMEOUT = 10

# Env vars stripped from claude -p subprocesses to prevent false session
# rotation signals: the agent id, and the per-agent hook nonce (hook_auth.py),
# which must not leak to other processes. Under all names of the app, because an
# agent of an older installation may have started this one.
SUBPROCESS_STRIP_VARS = {"TMUX", "TMUX_PANE", *(b.var(name) for b in brand.ALL for name in ("AGENT_ID", "HOOK_NONCE"))}

# Claude Code sets these for its child processes. The backend has them when an
# agent restarted it; to a new session they'd describe (and give a messaging
# token for) a session it doesn't belong to.
_CLAUDE_SESSION_VARS = {
    "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_EXECPATH", "CLAUDE_CODE_SESSION_ID",
    "CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_CHILD_NOTES_DIR",
    "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN",
    "CLAUDE_CODE_STARTER_READS_FOLDER_SETTINGS", "CLAUDE_EFFORT", "CLAUDE_PID",
}
# pm2 talks to the backend over a file that its children don't have: node ends at
# once when it finds the number of it. The other one is for the backend's memory.
_PM2_VARS = {"NODE_CHANNEL_FD", "NODE_CHANNEL_SERIALIZATION_MODE", "MALLOC_ARENA_MAX"}
_SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSW|PRIVATE|CREDENTIAL|PROBE_URL")
_CLAUDE_LOGIN = ("ANTHROPIC_", "CLAUDE_", "AWS_", "GOOGLE_", "AZURE_")


def private_env_vars() -> set[str]:
    """Names agents and `claude -p` helpers must not inherit from the backend:
    per-session variables, the places of an installation (own_env.py) and the
    secrets in .env (OpenAI, push keys, ...). What Claude Code itself logs in
    with stays."""
    secrets = {name for name in dotenv_values(env_file.ENV_PATH)
               if _SECRET_NAME.search(name) and not name.startswith(_CLAUDE_LOGIN)}
    return SUBPROCESS_STRIP_VARS | _CLAUDE_SESSION_VARS | _PM2_VARS | own_env.PLACES | secrets


def subprocess_clean_env() -> dict[str, str]:
    """os.environ without private_env_vars() and any other setting."""
    private = private_env_vars()
    return {k: v for k, v in os.environ.items() if k not in private and not own_env.is_setting(k)}


def _agents_settings() -> dict[str, str]:
    """What agents get from .env: above all what Claude Code logs in with."""
    clean = subprocess_clean_env()
    return {name: clean[name] for name in dotenv_values(env_file.ENV_PATH) if name in clean}


def tmux_start_env() -> dict[str, str]:
    """For a command that may start the tmux server. Nothing from .env, because the
    agents of another installation inherit it, too."""
    ours = _agents_settings()
    return {k: v for k, v in subprocess_clean_env().items() if k not in ours}


def _tmux_server_env() -> dict[str, str]:
    """What every new pane inherits. Empty if no server runs."""
    shown = _sp.run(["tmux", "show-environment", "-g"], capture_output=True, text=True, timeout=TMUX_CMD_TIMEOUT)
    return dict(line.split("=", 1) for line in shown.stdout.splitlines() if "=" in line)


def clean_tmux_server_env() -> None:
    """Drop what is ours and private from the running tmux server's environment.

    An earlier backend may have started the server with all of its own, and
    the agents of an installation beside this one inherit it. What that one
    left there is not ours: new_tmux_session keeps it out of our sessions.
    Called at startup; from then on a server is only ever started with
    tmux_start_env()."""
    private = private_env_vars()
    names = [name for name, value in _tmux_server_env().items()
             if name.startswith(tuple(f"{prefix}_" for prefix in brand.NOW.env))
             or (name in private and value == os.environ.get(name))]
    if names:
        drop = [arg for name in names for arg in ("set-environment", "-gu", name, ";")]
        _sp.run(["tmux", *drop[:-1]], capture_output=True, timeout=TMUX_CMD_TIMEOUT)


def new_tmux_session(name: str, folder: str, check: bool = False) -> _sp.CompletedProcess:
    """Start a detached session with a shell, for an agent or the web terminal.

    The server's environment belongs to everybody, so what must not get in is
    taken out of this session alone, and what agents get from .env is set in it,
    over stdin: everybody can read a command line. That counts for processes
    started after it, hence the second start of the shell, at once."""
    ours = "".join(f"set-environment -t ={name} {var} '" + value.replace("'", "'\\''") + "'\n"
                   for var, value in _agents_settings().items())
    unset = private_env_vars() | {n for n in _tmux_server_env() if own_env.is_setting(n)}
    return _sp.run(
        ["tmux", "new-session", "-d", "-s", name, "-c", folder,
         *(arg for var in sorted(unset) for arg in (";", "set-environment", "-t", f"={name}", "-r", var)),
         *([";", "source-file", "-"] if ours else []),
         ";", "respawn-pane", "-k", "-t", f"={name}:", "-c", folder],
        input=ours, check=check, capture_output=True, text=True, timeout=TMUX_CMD_TIMEOUT, env=tmux_start_env())


def session_signal_path(agent_id: str) -> str:
    """The SessionStart signal file of an agent, written by the SessionStart
    hook (hooks/tidier-session-start.sh names it, too) and consumed by the dispatcher."""
    return os.path.join(tempfile.gettempdir(), f"{brand.NOW.prefix}{agent_id}.newsession")


def find_session_signal(agent_id: str) -> str | None:
    """Return the path of an existing signal file, or None."""
    path = session_signal_path(agent_id)
    return path if os.path.exists(path) else None


def announced_session(agent_id: str) -> str:
    """The session id in the signal file of an agent, or ""."""
    try:
        with open(session_signal_path(agent_id)) as f:
            return f.read().strip()
    except FileNotFoundError:
        return ""


def unlink_session_signals(agent_id: str) -> None:
    """Remove the signal file (no-op if missing)."""
    try:
        os.unlink(session_signal_path(agent_id))
    except FileNotFoundError:
        pass


# Pending-session entries for unmanaged CLI sessions awaiting user adoption.
PENDING_SESSIONS_DIR = f"/tmp/{brand.NOW.prefix}pending-sessions"


def check_project_capacity(db, project_name: str) -> tuple[int, int]:
    """Return (active_count, max_concurrent) for a project.

    Raises HTTPException 429 if at capacity.
    """
    proj = db.get(Project, project_name)
    if not proj:
        return (0, 8)
    active = (
        db.query(func.count(Agent.id))
        .filter(Agent.project == project_name, Agent.status.in_(ACTIVE_STATUSES))
        .scalar() or 0
    )
    # max_concurrent enforcement removed — all agents launch immediately
    return (active, proj.max_concurrent)


def get_agent_or_404(db: Session, agent_id: str) -> Agent:
    """Return the Agent row or raise HTTP 404."""
    agent = db.get(Agent, agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    return agent


def get_project_or_404(db: Session, name: str) -> Project:
    """Return the Project row or raise HTTP 404."""
    proj = db.get(Project, name)
    if not proj:
        raise HTTPException(status_code=404, detail=f"Project '{name}' not found")
    return proj


def get_task_or_404(db: Session, task_id: str) -> Task:
    """Return the Task row or raise HTTP 404."""
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


def resolve_project_path(name: str, db) -> str:
    """Return the project's absolute path. Checks DB first, then PROJECTS_DIR."""
    proj = db.get(Project, name)
    if proj:
        return proj.path
    # Fallback: project exists on disk but not registered in DB
    from config import PROJECTS_DIR
    projects_dir = PROJECTS_DIR or "/projects"
    candidate = os.path.join(projects_dir, name)
    if os.path.isdir(candidate):
        return candidate
    raise HTTPException(status_code=404, detail=f"Project '{name}' not found")


def compute_successor_id(agent_id: str, db: Session) -> str | None:
    """Return the ID of the most recent successor (non-subagent) agent, if any."""
    successor = db.query(Agent).filter(
        Agent.parent_id == agent_id,
        Agent.is_subagent == False,
    ).order_by(Agent.created_at.desc()).first()
    return successor.id if successor else None


_MODEL_TO_ALIAS = {
    "claude-opus-4-6": "opus",
    "claude-sonnet-5": "sonnet",
}


def _model_for_cli(model: str) -> str:
    """Use alias for 1M-capable models so ANTHROPIC_DEFAULT_*_MODEL env var takes effect."""
    return _MODEL_TO_ALIAS.get(model, model)


def _approval_settings() -> str:
    """For an agent that isn't on Auto: one more hook that asks before each step. The
    http hook of the project gets no answer while Tidier restarts, and then the step
    would run. After an error of this one it would, too, except for exit code 2."""
    from outside_changes import HOOK
    from permissions import SAFE_TOOLS
    command = shlex.join([HOOK, "--approve", f"http://localhost:{PORT}/api/hooks/agent-permission",
                          "AskUserQuestion", *sorted(SAFE_TOOLS)]) + " || exit 2"
    hook = {"type": "command", "command": command, "timeout": 86400}
    return json.dumps({"hooks": {"PreToolUse": [{"hooks": [hook]}]}})


def claude_command(
    *, model: str | None, effort: str | None = None, worktree: str | None = None,
    skip_permissions: bool = True, session_id: str | None = None, resume: str | None = None,
) -> str:
    """The shell command of every agent: Claude in interactive mode, so that the
    user can attach to its tmux pane. *session_id* names a new session,
    *resume* the one to go on with."""
    words = [CLAUDE_BIN]
    if session_id:
        words += ["--session-id", session_id]
    words += ["--output-format", "stream-json", "--verbose"]
    if skip_permissions:
        words.append("--dangerously-skip-permissions")
    else:
        words += ["--settings", _approval_settings()]
    if model:
        words += ["--model", _model_for_cli(model)]
    if effort:
        words += ["--effort", effort]
    if worktree:
        words += ["--worktree", worktree]
    if resume:
        words += ["--resume", resume]
    return shlex.join(words)


def create_tmux_claude_session(
    session_name: str, project_path: str, claude_cmd: str,
    agent_id: str | None = None,
) -> str:
    """Create a tmux session running Claude. Returns pane_id."""
    # tmux would start in the home folder instead, without a word.
    if not os.path.isdir(project_path):
        raise HTTPException(status_code=409, detail=f"Project folder not found: {project_path}")
    # Another installation may have written its own list over ours.
    from routers.agents import _write_global_session_hook
    _write_global_session_hook()
    # Kill any stale session with same name
    _sp.run(["tmux", "kill-session", "-t", session_name],
            capture_output=True, timeout=TMUX_CMD_TIMEOUT)
    # Create new detached session.
    new_tmux_session(session_name, project_path, check=True)
    # Get pane ID. If display-message fails or returns empty (e.g. a
    # concurrent kill-session wiped the new session between create and
    # query), raise a clean error so callers don't blindly run
    # `send-keys -t ''` and surface a misleading subprocess 500.
    pane_result = _sp.run(["tmux", "display-message", "-p", "-t", session_name, "#{pane_id}"],
                          capture_output=True, text=True, timeout=TMUX_CMD_TIMEOUT)
    pane_id = pane_result.stdout.strip()
    if pane_result.returncode != 0 or not pane_id:
        raise HTTPException(
            status_code=500,
            detail=f"tmux session {session_name} disappeared after create "
                   f"(rc={pane_result.returncode}, stderr={pane_result.stderr.strip()!r})",
        )
    # Unset problematic env vars, export the agent id for hooks, and disable
    # prompt suggestions so tmux send-keys Enter always reaches onSubmit
    # (avoids autocomplete intercepting Enter).
    env_setup = "unset CLAUDECODE CLAUDE_CODE_ENTRYPOINT CLAUDE_CODE_OAUTH_TOKEN"
    env_setup += " && export CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION=false"
    # Suppress CC's "Resume from summary?" interactive menu on resume of old/large
    # sessions. The menu's default ("1. Resume from summary") triggers /compact, and
    # any tmux send-keys Enter from tidier's dispatch path lands on it instead of
    # the input box — silently losing the queued message and rewriting the session.
    # AND-gated: breaking either threshold suppresses the menu; we set both for
    # defense in depth against env name churn.
    env_setup += " && export CLAUDE_CODE_RESUME_TOKEN_THRESHOLD=999999999"
    env_setup += " && export CLAUDE_CODE_RESUME_THRESHOLD_MINUTES=999999"
    # Back the bare "opus"/"sonnet" aliases that _model_for_cli emits for the
    # models that still need one (--model drops a [1m] suffix, but the suffix
    # survives when it arrives through these env vars).
    # Opus 4.6 is a 200K model that opts into 1M via the suffix, so it keeps it.
    # Sonnet 5 needs no suffix: CC 2.1.280 lists it as native-1M (window 1e6,
    # native_1m, no supports_1m_suffix), so the bare id already gets the full
    # window. This retires the old "Usage credits required for 1M context"
    # workaround that pinned Sonnet to 200K.
    # Only when the launch actually uses the alias: exporting these
    # unconditionally pinned every session's "opus" alias (and CC's
    # /model default) to Opus 4.6, so newer Opus releases were never picked
    # up automatically. Without the export CC resolves "opus" to its
    # current default Opus.
    if "--model opus" in claude_cmd:
        env_setup += ' && export ANTHROPIC_DEFAULT_OPUS_MODEL="claude-opus-4-6[1m]"'
    if "--model sonnet" in claude_cmd:
        env_setup += ' && export ANTHROPIC_DEFAULT_SONNET_MODEL="claude-sonnet-5"'
    if agent_id:
        # Also under the last name if its projects were moved here: their
        # CLAUDE.md files name that variable.
        env_setup += "".join(f" && export {b.var('AGENT_ID')}={agent_id}" for b in brand.OWN)
        # Per-launch hook nonce (hook_auth.py): the shell reads it from a
        # 0600 file and deletes the file, so the value never appears in the
        # tmux command line, scrollback or history. None = fail-open (legacy).
        registered = hook_auth.register_nonce(agent_id)
        if registered is not None:
            env_setup += hook_auth.shell_export(registered[1])
    # Leading space: kept out of shell history (HISTCONTROL=ignoreboth).
    _sp.run(["tmux", "send-keys", "-t", pane_id, " " + env_setup, "Enter"],
            check=True, capture_output=True, timeout=TMUX_CMD_TIMEOUT)
    # Launch Claude
    _sp.run(["tmux", "send-keys", "-t", pane_id, claude_cmd, "Enter"],
            check=True, capture_output=True, timeout=TMUX_CMD_TIMEOUT)
    return pane_id


def graceful_kill_tmux(pane_id: str, session_name: str):
    """Send Ctrl-C to interrupt Claude, then kill the pane and session."""
    try:
        _sp.run(["tmux", "send-keys", "-t", pane_id, "C-c"], capture_output=True, timeout=TMUX_CMD_TIMEOUT)
        _sp.run(["tmux", "send-keys", "-t", pane_id, "C-c"], capture_output=True, timeout=TMUX_CMD_TIMEOUT)
        _sp.run(["tmux", "kill-pane", "-t", pane_id], capture_output=True, timeout=TMUX_CMD_TIMEOUT)
    except (OSError, _sp.TimeoutExpired):
        logger.warning("Failed graceful tmux kill for pane %s", pane_id, exc_info=True)
    try:
        _sp.run(["tmux", "kill-session", "-t", session_name], capture_output=True, timeout=TMUX_CMD_TIMEOUT)
    except (OSError, _sp.TimeoutExpired):
        logger.debug("tmux kill-session %s failed (may already be dead)", session_name)


# ---- Tmux session naming -----------------------------------------------------
# The prefix and the first 8 characters of the agent's id. An installation under
# a former name can use the same tmux server: its agents are not the user's own
# sessions, but ours only after it was moved here (brand.OWN).

def tmux_session_name(agent_id: str) -> str:
    """Canonical tmux session name for new agents."""
    return f"{brand.NOW.prefix}{agent_id[:8]}"


def tmux_session_candidates(agent_id: str) -> list[str]:
    """All tmux session names that could belong to this agent, the present one first."""
    return [f"{b.prefix}{agent_id[:8]}" for b in brand.OWN]


def is_managed_tmux_session(name: str) -> bool:
    """True if this tmux session was launched for an agent, ours or not."""
    return name.startswith(tuple(b.prefix for b in brand.ALL))


def tmux_session_to_agent_prefix(name: str) -> str | None:
    """Extract agent_id prefix from the tmux session name of an agent of ours, or None."""
    return next((name[len(b.prefix):] for b in brand.OWN if name.startswith(b.prefix)), None)


def is_foreign_tmux_session(name: str | None, db: Session) -> bool:
    """True for an agent of an installation under a former name that our database
    doesn't know. After a move of its data that can still be one of another copy.
    Never offer, adopt or stop it."""
    if not name or not name.startswith(tuple(b.prefix for b in brand.PREVIOUS)):
        return False
    prefix = tmux_session_to_agent_prefix(name)
    return not prefix or not db.query(Agent.id).filter(Agent.id.startswith(prefix, autoescape=True)).first()


def tmux_session_of_pane(pane_id: str | None) -> str | None:
    """Name of the tmux session that the pane is in, or None."""
    if not pane_id:  # tmux would take the pane that was used last
        return None
    try:
        return _sp.run(
            ["tmux", "display-message", "-t", pane_id, "-p", "#{session_name}"],
            capture_output=True, text=True, timeout=TMUX_CMD_TIMEOUT,
        ).stdout.strip() or None
    except (OSError, _sp.TimeoutExpired):
        return None


def agent_id_in_environ(environ: bytes) -> str | None:
    """The agent that started a process, from the /proc/<pid>/environ of it:
    all that an agent starts inherits its id. None: no agent did. It can be one
    of an installation under a former name, too."""
    names = tuple(f"{b.var('AGENT_ID')}=".encode() for b in brand.ALL)
    for entry in environ.split(b"\0"):
        if entry.startswith(names):
            return entry.partition(b"=")[2].decode("utf-8", "ignore").strip()
    return None


def graceful_kill_tmux_agent(pane_id: str | None, agent_id: str):
    """Kill the agent's tmux pane (if given) and ALL session candidates."""
    # A new tmux server counts its panes from %0 again: by now this number can be
    # that of an agent of another installation.
    if pane_id and tmux_session_to_agent_prefix(name := tmux_session_of_pane(pane_id) or "") is None \
            and is_managed_tmux_session(name):
        logger.warning("Pane %s is now in the session %s, it goes on running", pane_id, name)
    elif pane_id:
        try:
            _sp.run(["tmux", "send-keys", "-t", pane_id, "C-c"], capture_output=True, timeout=TMUX_CMD_TIMEOUT)
            _sp.run(["tmux", "send-keys", "-t", pane_id, "C-c"], capture_output=True, timeout=TMUX_CMD_TIMEOUT)
            _sp.run(["tmux", "kill-pane", "-t", pane_id], capture_output=True, timeout=TMUX_CMD_TIMEOUT)
        except (OSError, _sp.TimeoutExpired):
            logger.warning("Failed graceful tmux kill for pane %s", pane_id, exc_info=True)
    for session_name in tmux_session_candidates(agent_id):
        try:
            _sp.run(["tmux", "kill-session", "-t", session_name], capture_output=True, timeout=TMUX_CMD_TIMEOUT)
        except (OSError, _sp.TimeoutExpired):
            logger.debug("tmux kill-session %s failed (may already be dead)", session_name)


# Claude Code's `--worktree` flag hard-rejects names longer than this
# ("Invalid worktree name: must be 64 characters or fewer"), which makes the
# CLI exit before the TUI starts and the agent launch fail.
MAX_WORKTREE_NAME_LEN = 64


def sanitize_worktree_name(name: str) -> str:
    """Normalize a worktree name so `claude --worktree <name>` never rejects it.

    LLM- or user-supplied names can carry invalid chars, repeated tokens, or
    run past Claude Code's 64-char limit. Collapse to kebab-case, drop adjacent
    duplicate tokens, and cap length on a token boundary (no dangling word).
    """
    name = re.sub(r"[^a-z0-9-]", "-", (name or "").lower())
    name = re.sub(r"-+", "-", name).strip("-")
    if not name:
        return "task"
    # Drop adjacent duplicate tokens: "active-tidier-tidier-3dgs" -> "active-tidier-3dgs".
    tokens: list[str] = []
    for tok in name.split("-"):
        if tok and (not tokens or tokens[-1] != tok):
            tokens.append(tok)
    name = "-".join(tokens)
    if len(name) > MAX_WORKTREE_NAME_LEN:
        head = name[:MAX_WORKTREE_NAME_LEN]
        name = (head.rsplit("-", 1)[0] if "-" in head else head).strip("-")
    return name or "task"


def can_have_worktree(project_path: str) -> bool:
    """`claude --worktree` ends at once in a folder without git, or without a first commit."""
    return _sp.run(["git", "-C", project_path, "rev-parse", "-q", "--verify", "HEAD"],
                   capture_output=True, timeout=5).returncode == 0


def generate_worktree_name_local(prompt: str) -> str:
    """Generate a short branch-style worktree name from the prompt (no API)."""
    words = re.sub(r"[^a-zA-Z0-9\s]", "", prompt).lower().split()
    skip = {"the", "a", "an", "to", "in", "on", "for", "and", "or", "is", "it", "of", "with", "my", "me", "i", "this", "that", "please", "can", "you", "do", "make", "let"}
    words = [w for w in words if w not in skip][:4]
    return sanitize_worktree_name("-".join(words) if words else "task")


def enrich_agent_briefs(rows, request, db: Session | None = None) -> list[AgentBrief]:
    """Convert Agent ORM rows to AgentBrief.

    is_generating is derived from the status via property.
    starred is set when the agent's session_id (or legacy agent.id) appears in
    starred_sessions — requires `db` to be passed.
    """
    starred_ids: set[str] = set()
    if db is not None and rows:
        ids_to_check = []
        for r in rows:
            if r.session_id:
                ids_to_check.append(r.session_id)
            ids_to_check.append(r.id)
        if ids_to_check:
            starred_ids = {
                row[0] for row in db.query(StarredSession.session_id)
                .filter(StarredSession.session_id.in_(ids_to_check))
                .all()
            }

    briefs: list[AgentBrief] = []
    for row in rows:
        brief = AgentBrief.model_validate(row)
        if starred_ids and (
            (row.session_id and row.session_id in starred_ids)
            or row.id in starred_ids
        ):
            brief.starred = True
        briefs.append(brief)
    return briefs
