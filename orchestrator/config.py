"""Xylocopa configuration — loaded from environment variables."""

import os

# Project root: one level up from this file (cc-orchestrator/)
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Load .env so the backend works regardless of how it's started
# (run.sh, bare uvicorn, systemd, etc.)
from dotenv import load_dotenv

load_dotenv(os.path.join(_PROJECT_ROOT, ".env"), override=False)

# run.sh maps HOST_PROJECTS_DIR → PROJECTS_DIR; replicate that here
# so direct starts work identically.
if not os.getenv("PROJECTS_DIR") and os.getenv("HOST_PROJECTS_DIR"):
    os.environ["PROJECTS_DIR"] = os.environ["HOST_PROJECTS_DIR"]


def _resolve(path: str) -> str:
    """Resolve a path: absolute paths stay as-is, relative paths are
    resolved against the project root (not the CWD)."""
    if os.path.isabs(path):
        return path
    return os.path.join(_PROJECT_ROOT, path)


# HTTP server port — shared by the FastAPI bind (main.py) and hook URL
# construction (routers/agents.py).  mcp_server.py reads the PORT env var
# itself by design (it avoids importing config.py).
PORT = int(os.getenv("PORT", "8080"))

# Interface uvicorn listens on — ecosystem.config.cjs passes the same .env
# key as --host, and main.py's single-instance port probe binds it too.
# Loopback by default: browsers reach the API through the HTTPS frontend
# proxy, and agents/hooks/MCP call http://localhost:PORT directly.
BACKEND_HOST = os.getenv("BACKEND_HOST", "").strip() or "127.0.0.1"

# Worker config
MAX_CONCURRENT_WORKERS = int(os.getenv("MAX_CONCURRENT_WORKERS", "5"))
TASK_TIMEOUT_SECONDS = int(os.getenv("TASK_TIMEOUT_SECONDS", "1800"))
MAX_RETRIES = int(os.getenv("MAX_RETRIES", "3"))
MAX_IDLE_AGENTS = int(os.getenv("MAX_IDLE_AGENTS", "20"))

# Default Claude model — single source of truth; also the
# Project.default_model column default (models.py) and the project
# schema default (schemas.py).
DEFAULT_CLAUDE_MODEL = "claude-opus-5-6"
CC_MODEL = os.getenv("CC_MODEL", DEFAULT_CLAUDE_MODEL)

# Model for internal claude -p summarization jobs (agent insights, retry
# summaries, PROGRESS.md summaries, insight dedup) and the digests of the
# attention assistant. Opus by explicit user preference (2026-09-01): summary
# quality over sonnet's small per-job saving. Keep an EXPLICIT model id here —
# never the bare "sonnet"/"opus" CLI alias: aliases resolve through the
# inherited ANTHROPIC_DEFAULT_*_MODEL env vars, which once mis-resolved to a
# 1M-context variant and failed insight generation with "Usage credits
# required for 1M context".
SUMMARY_MODEL = os.getenv("SUMMARY_MODEL", "claude-opus-5-6")

# Attention assistant's interactive turns (bubble chat + compile) — its own
# knob because the user is watching a spinner here, unlike the background
# digest jobs (run_prompt action) which stay on SUMMARY_MODEL. By MEASUREMENT,
# not tier intuition: on two real chat and two compile prompts (2026-12-23,
# low effort, one run each) sonnet-5-6 took 2.8s on average, haiku-5-5 2.9s
# and sonnet-5 3.2s, so speed doesn't decide. sonnet-5 answered a Chinese
# request with an English job. haiku-5-5 costs a twentieth. Re-benchmark
# before changing it "for speed".
ATTENTION_MODEL = os.getenv("ATTENTION_MODEL", "claude-sonnet-5-6")

# One-off orb character designs (user-invoked, quality over latency) —
# a strong model per explicit request; the fable id also works here.
ATTENTION_CHARGEN_MODEL = os.getenv("ATTENTION_CHARGEN_MODEL", "claude-opus-5-6")

# Asked instead when one of the models above can't be used, for example because
# the account has no access to it yet. Claude Code 2.1.152 or newer does that.
FALLBACK_MODEL = "claude-opus-5"

# Valid model names — keep in sync with frontend MODEL_OPTIONS
VALID_MODELS = {
    "claude-fable-5-2",
    "claude-fable-5-1",
    "claude-fable-5",
    "claude-opus-5-6",
    "claude-opus-5-5",
    "claude-opus-5",
    "claude-opus-4-8",
    "claude-opus-4-7",
    "claude-opus-4-6",
    "claude-sonnet-5-6",
    "claude-sonnet-5-5",
    "claude-sonnet-5",
    "claude-sonnet-4-6",
    "claude-haiku-5-5",
    "claude-haiku-4-5-20251001",
}

# Claude CLI binary
CLAUDE_BIN = os.getenv("CLAUDE_BIN", "claude")

# Claude home directory (single source of truth for all ~/.claude paths)
CLAUDE_HOME = os.path.expanduser(os.getenv("CLAUDE_HOME", "~/.claude"))

# Claude history file (all past conversations)
CLAUDE_HISTORY_PATH = os.getenv("CLAUDE_HISTORY_PATH", os.path.join(CLAUDE_HOME, "history.jsonl"))

# Claude credentials file (for OAuth token usage queries)
CLAUDE_CREDENTIALS_PATH = os.path.expanduser(
    os.getenv("CLAUDE_CREDENTIALS_PATH", os.path.join(CLAUDE_HOME, ".credentials.json"))
)

# Projects directory (host path)
PROJECTS_DIR = os.getenv("PROJECTS_DIR", os.getenv("HOST_PROJECTS_DIR", ""))

# Voice
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
# OpenAI ends gpt-4o-mini on 2027-01-14 and whisper-1 on 2027-02-26. It names
# gpt-6-luna and gpt-transcribe as successors:
# https://developers.openai.com/api/docs/deprecations
OPENAI_QUICK_MODEL = os.getenv("OPENAI_QUICK_MODEL") or "gpt-4o-mini"  # titles, hints, translation, ...
VOICE_REFINE_MODEL = os.getenv("VOICE_REFINE_MODEL") or OPENAI_QUICK_MODEL
WORKTREE_NAME_MODEL = os.getenv("TRIAGE_MODEL") or OPENAI_QUICK_MODEL
TRANSCRIBE_MODEL = os.getenv("TRANSCRIBE_MODEL") or "whisper-1"

# Backup
BACKUP_ENABLED = os.getenv("BACKUP_ENABLED", "0").strip().lower() in ("1", "true", "yes")
BACKUP_INTERVAL_HOURS = int(os.getenv("BACKUP_INTERVAL_HOURS", "24"))
MAX_BACKUPS = int(os.getenv("MAX_BACKUPS", "30"))

# Dropbox sync — token.json (0600), config.json and state.db live here.
DROPBOX_SYNC_DIR = _resolve(os.getenv("DROPBOX_SYNC_DIR", "data/dropbox"))

# Project-registered Dropbox app (PKCE public client; the key is not a secret).
# Filled in once the "xylocopa" app exists; empty means "not configured" until then.
DROPBOX_DEFAULT_APP_KEY = "zw5krsh35r7bxpr"
DROPBOX_APP_KEY = os.getenv("DROPBOX_APP_KEY", "") or DROPBOX_DEFAULT_APP_KEY
# Fixed return page registered on the project app. Users who bring their own app can
# self-host a copy and point this at it, or leave it empty to use direct redirects.
DROPBOX_RELAY_URL = os.getenv("DROPBOX_RELAY_URL", "https://jianpengyao.github.io/xylocopa/oauth/dropbox/")
DROPBOX_USING_DEFAULT_APP = not os.getenv("DROPBOX_APP_KEY", "")

# Auth
# Default idle lock (minutes) while SystemConfig auth_idle_timeout_minutes is
# absent; the Security settings / reset CLI store the owner's choice there.
AUTH_TIMEOUT_MINUTES = int(os.getenv("AUTH_TIMEOUT_MINUTES", "30"))
# Absolute lifetime of a server-side session (auth_store.py), from login.
AUTH_SESSION_MAX_DAYS = int(os.getenv("AUTH_SESSION_MAX_DAYS", "90"))
# Accepted idle-lock values (minutes); 0 = off.
AUTH_IDLE_CHOICES = (0, 5, 15, 30, 60, 120, 240, 480, 1440)
# ?token= media URLs (/api/files, /api/thumbs, /api/uploads): scope=media JWT
# bound to a session. Long enough for memoized URLs and <video> Range requests.
MEDIA_TOKEN_TTL_MINUTES = 720
# One-time WebSocket handshake tickets (in memory, single use).
WS_TICKET_TTL_S = 30
# How often an open WebSocket re-checks its session (revoked / expired / idle).
WS_AUTH_RECHECK_S = float(os.getenv("XY_WS_AUTH_RECHECK_S", "60"))
# Per-agent hook nonce check: "enforce" (403 on mismatch while auth is on),
# "log" (log only) or "off". enforce by default: Claude Code 2.1.306 was
# verified to interpolate $XY_HOOK_NONCE into HTTP-hook headers.
XY_HOOK_NONCE_MODE = os.getenv("XY_HOOK_NONCE_MODE", "enforce").strip().lower() or "enforce"
# Login / change-password limiter (auth.LoginRateLimiter): lock only the
# failing client after THRESHOLD failures, doubling from BASE up to MAX
# seconds; an entry is forgotten after FORGET quiet seconds.
AUTH_LIMIT_THRESHOLD = 5
AUTH_LIMIT_BASE_S = 60
AUTH_LIMIT_MAX_S = 900
AUTH_LIMIT_FORGET_S = 900
AUTH_LIMIT_MAX_ENTRIES = 4096
# Global backstop (auth.GlobalFailureMeter): above SOFT failures within
# WINDOW seconds every password check is delayed by STEP per extra failure,
# capped at MAX_DELAY. It only slows, never refuses.
AUTH_GLOBAL_WINDOW_S = 300
AUTH_GLOBAL_SOFT = 30
AUTH_GLOBAL_STEP_S = 0.1
AUTH_GLOBAL_MAX_DELAY_S = 2.0
# Session write throttles (seconds): last_active_at / last_seen_at+last_ip.
ACTIVITY_WRITE_S = 15
SEEN_WRITE_S = 60

# Database
DB_PATH = _resolve(os.getenv("DB_PATH", "data/orchestrator.db"))

# Logs and backups directories
LOG_DIR = _resolve(os.getenv("LOG_DIR", "logs"))
BACKUP_DIR = _resolve(os.getenv("BACKUP_DIR", "backups"))  # also configurable via .env BACKUP_DIR=/your/path

# Display files (per-agent JSONL for Phase 2 message sync)
DISPLAY_DIR = _resolve(os.getenv("DISPLAY_DIR", "data/display"))

# Delay (seconds) before waking sync after a hook returns, giving Claude
# time to flush the JSONL entry to disk.
JSONL_FLUSH_DELAY = float(os.getenv("JSONL_FLUSH_DELAY", "0.15"))

# Session cache
SESSION_CACHE_INTERVAL = int(os.getenv("SESSION_CACHE_INTERVAL", "30"))

# Project configs
PROJECT_CONFIGS_PATH = _resolve(os.getenv("PROJECT_CONFIGS_PATH", "project-configs"))

# VAPID (Web Push)
VAPID_PRIVATE_KEY = os.getenv("VAPID_PRIVATE_KEY", "")
VAPID_PUBLIC_KEY = os.getenv("VAPID_PUBLIC_KEY", "")
VAPID_SUBJECT = os.getenv("VAPID_SUBJECT", "mailto:xylocopa@example.com")

# Uploads — startup migration moves legacy ~/.agenthive/uploads to the new
# location (see migrate_legacy_paths() in main.py).
UPLOADS_DIR = os.path.expanduser(os.getenv("UPLOADS_DIR", "~/.xylocopa/uploads"))

# CORS
CORS_ORIGINS = [
    o.strip() for o in
    os.getenv("CORS_ORIGINS", "http://localhost:3000,http://localhost:8080").split(",")
    if o.strip()
]

# Request guard (request_guard.py): Host names accepted in addition to IP
# literals, localhost, this machine's hostname and *.ts.net. Comma-separated;
# an entry starting with "." matches that domain and its subdomains.
XY_ALLOWED_HOSTS = [
    h.strip() for h in os.getenv("XY_ALLOWED_HOSTS", "").split(",") if h.strip()
]
