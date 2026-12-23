"""Per-agent session history — file-backed.

Each xylo agent owns multiple CC sessions over its lifetime (rotated
on /compact, /clear, manual restart). Anthropic's `usage` block is
per-turn within one CLI session; to compute xylo lifetime spend we
must persist a summary of each completed session before it gets GC'd.

Storage layout:
  ~/.xylocopa/agent-sessions/<agent_id>.jsonl
    {"session_id": "...", "project_path": "...", "worktree": "...",
     "started_at": "...", "ended_at": "...", "end_reason": "compact|clear|stopped",
     "model": "claude-opus-4-7", "usage": {input, output, cache_create, cache_read},
     "turn_count": N}

One file per agent — easy enumeration, easy cleanup on agent delete,
append-only so no locking concerns. The CURRENT session is NOT in the
file; lifetime = sum(history) + current session running total.

This is independent of Claude Code's `~/.claude/history.jsonl` (which
is project-keyed, not agent-keyed) and the `.owner` sidecar mechanism
(which only tracks the current session — old sidecars get GC'd).
"""
from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timezone
from typing import Any

from growing_file import GrowingFile

logger = logging.getLogger(__name__)


XYLOCOPA_DATA_DIR = os.path.expanduser(
    os.environ.get("XYLOCOPA_DATA_DIR", "~/.xylocopa")
)
HISTORY_DIR = os.path.join(XYLOCOPA_DATA_DIR, "agent-sessions")


def _history_file(agent_id: str) -> str:
    return os.path.join(HISTORY_DIR, f"{agent_id}.jsonl")


# ---------------------------------------------------------------------------
# Writes
# ---------------------------------------------------------------------------
def append_ended_session(
    agent_id: str,
    session_id: str,
    project_path: str,
    worktree: str | None,
    end_reason: str,
    model: str | None,
    usage: dict[str, int],
    turn_count: int = 0,
    started_at: str | None = None,
) -> bool:
    """Append one session-ended record to the agent's history file.

    Called from `_rotate_agent_session` (compact/clear/manual rotate)
    BEFORE the agent.session_id field is overwritten. An agent that comes
    back to a session ends it again: the last record of a session counts.
    """
    try:
        os.makedirs(HISTORY_DIR, exist_ok=True)
    except OSError as e:
        logger.warning("session_history: mkdir failed: %s", e)
        return False

    record = {
        "session_id": session_id,
        "project_path": project_path,
        "worktree": worktree,
        "started_at": started_at,
        "ended_at": datetime.now(timezone.utc).isoformat(),
        "end_reason": end_reason,
        "model": model,
        "usage": usage,
        "turn_count": turn_count,
    }
    try:
        with open(_history_file(agent_id), "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return True
    except OSError as e:
        logger.warning("session_history.append failed for %s: %s",
                       agent_id[:8], e)
        return False


def remove_history(agent_id: str) -> bool:
    """Delete an agent's history file (called on agent removal).

    Best-effort — missing file is not an error.
    """
    path = _history_file(agent_id)
    try:
        os.unlink(path)
        return True
    except FileNotFoundError:
        return True
    except OSError as e:
        logger.warning("session_history.remove failed for %s: %s",
                       agent_id[:8], e)
        return False


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------
_USAGE_KEYS = (
    "input_tokens", "output_tokens",
    "cache_creation_input_tokens", "cache_read_input_tokens",
)


def read_history(agent_id: str) -> list[dict[str, Any]]:
    """Read all ended-session records for an agent, oldest-first."""
    path = _history_file(agent_id)
    if not os.path.isfile(path):
        return []
    out: list[dict[str, Any]] = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except (json.JSONDecodeError, ValueError):
                    continue
    except OSError as e:
        logger.warning("session_history.read failed for %s: %s",
                       agent_id[:8], e)
    return out


def sum_history_usage(agent_id: str) -> dict[str, int]:
    """Aggregate usage across an agent's entire ended-session history.

    Returns a dict with the four usage keys plus `sessions` (count),
    `turn_count` (total assistant turns), and the 5m/1h cache_creation
    split. Zero-init if no history.
    """
    cum: dict[str, int] = {k: 0 for k in _USAGE_KEYS}
    cum["sessions"] = 0
    cum["turn_count"] = 0
    cum["cache_creation_5m_tokens"] = 0
    cum["cache_creation_1h_tokens"] = 0
    sessions = {rec.get("session_id") or number: rec for number, rec in enumerate(read_history(agent_id))}
    for rec in sessions.values():
        u = rec.get("usage", {}) or {}
        if not isinstance(u, dict):
            continue
        for k in _USAGE_KEYS:
            cum[k] += int(u.get(k, 0) or 0)
        # Split cache fields may live either at top level (newer) or
        # not at all (legacy records). Legacy records → assume all
        # cache_creation was 5m (cheaper rate, preserves history).
        if "cache_creation_5m_tokens" in u or "cache_creation_1h_tokens" in u:
            cum["cache_creation_5m_tokens"] += int(u.get("cache_creation_5m_tokens", 0) or 0)
            cum["cache_creation_1h_tokens"] += int(u.get("cache_creation_1h_tokens", 0) or 0)
        else:
            cum["cache_creation_5m_tokens"] += int(u.get("cache_creation_input_tokens", 0) or 0)
        cum["sessions"] += 1
        cum["turn_count"] += int(rec.get("turn_count", 0) or 0)
    return cum


def sum_jsonl_usage(jsonl_path: str) -> dict[str, int]:
    """Sum every assistant message's `usage` block in a JSONL file.

    Critical: dedupes by `message.id` because CC writes ONE assistant API
    response across N JSONL entries — one per content block (thinking /
    text / tool_use). Each entry carries the SAME `usage` block (it's the
    one response). Naively summing every entry would inflate totals by
    1.5–2× depending on how many tool calls a turn produced.

    Also surfaces `cache_creation.ephemeral_5m_input_tokens` and
    `ephemeral_1h_input_tokens` separately so cost calculation can apply
    the correct rate (5m = 1.25× input, 1h = 2× input).

    Used for the CURRENT session running total — it is NOT yet in the
    history file (we only write on rotation). Per-call cost is one
    sequential read, about a second for a long session with hundreds of MB:
    from the event loop, call sync_engine.count_usage instead.
    """
    return UsageCount().totals(jsonl_path or "")


class UsageCount:
    """The sum of sum_jsonl_usage for a transcript that grows: each look at it
    reads only what is new."""

    def __init__(self):
        self._file = GrowingFile()
        self._lock = threading.Lock()
        self._start_over()

    def _start_over(self):
        self._cum = dict.fromkeys(
            (*_USAGE_KEYS, "turn_count", "cache_creation_5m_tokens", "cache_creation_1h_tokens"), 0)
        self._seen_msg_ids: set[str] = set()

    def totals(self, jsonl_path: str) -> dict[str, int]:
        with self._lock:
            try:
                lines, from_the_start = self._file.new_lines(jsonl_path)
            except OSError as e:
                logger.debug("UsageCount: read failed for %s: %s", jsonl_path, e)
                return dict.fromkeys(self._cum, 0)
            if from_the_start:
                self._start_over()
            for line in lines:
                self._add(line)
            self._file.done(lines)
            return dict(self._cum)

    def _add(self, line: bytes):
        try:
            entry = json.loads(line.decode("utf-8", "replace"))
        except ValueError:
            return
        msg = entry.get("message") if isinstance(entry, dict) and entry.get("type") == "assistant" else None
        usage = msg.get("usage") if isinstance(msg, dict) else None
        if not isinstance(usage, dict):
            return
        # Dedupe: one message.id == one billable API response, even though CC
        # may emit it as multiple JSONL lines (one per content block).
        msg_id = msg.get("id")
        if msg_id:
            if msg_id in self._seen_msg_ids:
                return
            self._seen_msg_ids.add(msg_id)

        def add(total: str, source: dict, key: str):
            self._cum[total] += int(source.get(key, 0) or 0)

        self._cum["turn_count"] += 1
        for key in _USAGE_KEYS:
            add(key, usage, key)
        split = usage.get("cache_creation")
        if isinstance(split, dict):
            add("cache_creation_5m_tokens", split, "ephemeral_5m_input_tokens")
            add("cache_creation_1h_tokens", split, "ephemeral_1h_input_tokens")
        else:
            # Legacy: no nested split. Treat all cache_creation as 5m (cheaper
            # rate — preserves prior behaviour when split data is unavailable).
            add("cache_creation_5m_tokens", usage, "cache_creation_input_tokens")
