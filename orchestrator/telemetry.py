"""Tidier telemetry — privacy-first, anonymous, opt-out.

Sends ONE event type only: `daily_heartbeat`. The Worker dedupes by day for
Discord, so the client just fires unconditionally — every restart and every
24h tick produces one POST.

Payload (anonymous — exactly these 5 fields, nothing else):
    { "event", "install_id" (UUID v4), "version", "platform" (sys.platform),
      "timestamp" (ISO8601) }

Disable: env TIDIER_TELEMETRY=0 OR ~/.tidier/config.yaml with telemetry: false.
Whoever turned it off under a former name of the app gets none either, until
they turn it on here.

All calls are fire-and-forget with a 2s socket timeout in a daemon thread.
Errors are swallowed — telemetry must never crash or block the app.

Endpoint: defaults to the public Worker URL below. Override via
TIDIER_TELEMETRY_ENDPOINT. Empty string → skip sends (kill switch).
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import brand

logger = logging.getLogger("tidier.telemetry")

# ---- Paths ----

TELEMETRY_DIR = Path(os.path.expanduser(f"~/{brand.NOW.folder}"))
INSTALL_ID_FILE = TELEMETRY_DIR / "install_id"
CONFIG_FILE = TELEMETRY_DIR / "config.yaml"

# ---- Constants ----

REQUEST_TIMEOUT_SECONDS = 2.0
ENV_ENABLED = "TIDIER_TELEMETRY"
ENV_ENDPOINT = "TIDIER_TELEMETRY_ENDPOINT"
DEFAULT_ENDPOINT = "https://xylocopa-telemetry.jyao073.workers.dev/v1/event"

FIRST_RUN_NOTICE = """\
----------------------------------------------------------------
Tidier sends an anonymous ping when it starts and once a day, so
I know somebody uses it. In it: a random id, the version, the kind
of system, the time. No prompts, no code, no file names.
Turn it off on the Monitor page, with TIDIER_TELEMETRY=0 in .env,
or with `telemetry: false` in ~/.tidier/config.yaml.
See: https://github.com/jianpengyao/xylocopa#telemetry
----------------------------------------------------------------
"""


# ---- Version ----

def _load_version() -> str:
    # Read frontend/package.json — release process bumps this on every tag,
    # so it's the single source of truth. Root package.json is the npm
    # installer's own version and can drift independently.
    # encoding pinned: locale-default open() on CJK-locale Windows (cp936/cp932)
    # chokes on the em-dash in "description" → version reported as "unknown".
    try:
        pkg = Path(__file__).resolve().parent.parent / "frontend" / "package.json"
        with open(pkg, encoding="utf-8") as f:
            return json.load(f).get("version", "unknown")
    except Exception:
        return "unknown"


_VERSION = _load_version()


# ---- Enablement ----

_OFF = ("0", "false", "no", "off")


def _env_disable() -> bool:
    """True if env var explicitly disables. None/unset → False."""
    return os.environ.get(ENV_ENABLED, "").strip().lower() in _OFF


def _config_files() -> list[Path]:
    """Ours, then those of the app under its former names."""
    return [CONFIG_FILE, *(TELEMETRY_DIR.parent / b.folder / CONFIG_FILE.name for b in brand.PREVIOUS)]


def _read_config(path: Path) -> dict:
    """What config.yaml says. An error if nobody can tell what it says."""
    import yaml
    if not path.exists():
        return {}
    # encoding pinned: the locale must not decide whether an opt-out is read.
    # The first-run notice once told users to write "telemetry=false".
    text = re.sub(r"^(\s*telemetry\s*)=", r"\1: ", path.read_text(encoding="utf-8"), flags=re.M)
    cfg = yaml.safe_load(text) or {}
    if not isinstance(cfg, dict):
        raise ValueError("config.yaml has no settings")
    return cfg


def _config_disable() -> bool:
    """True if config.yaml turns it off, or can't be read: it may hold an opt-out."""
    try:
        for path in _config_files():
            if (value := _read_config(path).get("telemetry")) is not None:
                return str(value).strip().lower() in _OFF
        return False
    except Exception as e:
        logger.debug("No telemetry, config.yaml can't be read: %s", e)
        return True


def _is_enabled() -> bool:
    return not (_env_disable() or _config_disable())


def _endpoint_url() -> str:
    val = os.environ.get(ENV_ENDPOINT)
    if val is None:
        return DEFAULT_ENDPOINT
    return val.strip()


# ---- Filesystem helpers ----

def _ensure_dirs() -> None:
    TELEMETRY_DIR.mkdir(parents=True, exist_ok=True)


def _read_install_id() -> Optional[str]:
    try:
        val = INSTALL_ID_FILE.read_text(encoding="utf-8").strip()
        return val or None
    except (OSError, ValueError):
        return None


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ensure_install_id() -> Optional[str]:
    """Get or create the local install_id. Prints first-run notice on creation.
    Returns None if telemetry is disabled (no file is created in that case)."""
    if not _is_enabled():
        return None
    existing = _read_install_id()
    if existing:
        return existing
    new_id = str(uuid.uuid4())
    try:
        _ensure_dirs()
        INSTALL_ID_FILE.write_text(new_id, encoding="utf-8")
    except Exception:
        logger.debug("install_id write failed", exc_info=True)
        return None
    try:
        print(FIRST_RUN_NOTICE, flush=True)
    except Exception:
        pass
    logger.info("Telemetry: first-run notice printed; install_id created")
    return new_id


# ---- Send ----

def _send(event: str, install_id: str) -> None:
    """Fire-and-forget POST of structured JSON to the Worker relay. Never raises."""
    url = _endpoint_url()
    if not url:
        return

    payload = {
        "event": event,
        "install_id": install_id,
        "version": _VERSION,
        "platform": sys.platform,
        "timestamp": _now_iso(),
    }

    def _worker() -> None:
        try:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "User-Agent": f"Tidier/{_VERSION}",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_SECONDS):
                pass
        except Exception:
            pass

    try:
        threading.Thread(target=_worker, daemon=True, name="tidier-telemetry").start()
    except Exception:
        pass


# ---- Public API ----

def record_heartbeat() -> None:
    """Send daily_heartbeat. Creates install_id on first call.

    No client-side gating: the Worker dedupes per-day for Discord, and D1
    keeps the full event stream. Caller is responsible for cadence (startup
    + a 24h loop in main.py lifespan).
    """
    if not _is_enabled():
        return
    try:
        install_id = _ensure_install_id()
        if not install_id:
            return
        _send("daily_heartbeat", install_id)
    except Exception:
        logger.debug("record_heartbeat failed", exc_info=True)


def get_status() -> dict:
    """Return current telemetry config, for the Monitor UI toggle."""
    env_locked = _env_disable()
    config_disabled = _config_disable()
    return {
        "enabled": not (env_locked or config_disabled),
        "env_locked": env_locked,
        "install_id": _read_install_id(),
        "version": _VERSION,
    }


def set_enabled(enabled: bool) -> dict:
    """Toggle via config.yaml. Returns the new status."""
    try:
        import yaml
        _ensure_dirs()
        try:
            cfg = _read_config(CONFIG_FILE)
        except (ValueError, yaml.YAMLError):  # only telemetry reads this file
            cfg = {}
        cfg["telemetry"] = bool(enabled)
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            yaml.safe_dump(cfg, f)
    except Exception:
        logger.exception("set_enabled failed")
    return get_status()
