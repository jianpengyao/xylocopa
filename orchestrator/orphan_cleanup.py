"""Scan and delete orphaned session JSONL files, output logs, and stale agents."""

import glob
import json
import logging
import os
import shutil
import tempfile
import subprocess
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session as SASession

logger = logging.getLogger("orchestrator.orphan_cleanup")

import brand
import other_install
from config import CLAUDE_HOME
from database import engine
from session_cache import CACHE_DIR, encode_project_path

# Default retention: agents not used for this long are eligible for cleanup
STALE_AGENT_DAYS = 30


def _folder_is_gone(path: str) -> bool:
    """Whether a project folder was deleted. A link whose target is missing, or a
    missing parent folder, points to a disk that isn't mounted."""
    return not os.path.lexists(path) and os.path.isdir(os.path.dirname(path.rstrip("/")))


def _is_ours(transcript: str) -> bool:
    """Whether an agent of this installation wrote it. Marks without a folder are
    of a former name of the app: ours after its data was moved here."""
    try:
        with open(transcript.removesuffix(".jsonl") + ".owner") as f:
            root = json.load(f).get("root")
    except (OSError, ValueError, AttributeError):
        root = None
    return root in brand.OWN_ROOTS if root else len(brand.OWN) > 1


def _scan_sessions(projects_dir: str, agent_ids: set[str], live_sessions: set[str]) -> list[dict]:
    """Transcripts of agents that were deleted, with the subagents' files below them.

    Claude Code keeps ``<folder>/<session>.jsonl`` and everything that belongs to it
    in ``<folder>/<session>/``. A session counts only if its ``.owner`` file names an
    agent of ours that is no longer in the database: other transcripts are the user's
    own, or those of another installation.
    """
    from cc_session_discovery import find_owner_for_top_session

    orphans, live = [], 0
    for transcript in glob.glob(os.path.join(glob.escape(projects_dir), "*", "*.jsonl")):
        base = transcript.removesuffix(".jsonl")
        folder, session_id = os.path.split(base)
        if os.path.islink(folder):  # its former name (./tidier move projects)
            continue
        owner = find_owner_for_top_session(session_id, folder)
        if session_id in live_sessions or owner in agent_ids:
            live += 1
        elif owner and _is_ours(transcript):
            below = glob.glob(glob.escape(base) + "/**/*.jsonl", recursive=True)
            orphans += [
                {"path": path, "size": os.path.getsize(path), "session_id": session_id}
                for path in [transcript, *below] if os.path.isfile(path)
            ]

    count = len({f["session_id"] for f in orphans})
    if count > live:
        # An empty, new or foreign database knows none of the agents.
        logger.warning(
            "Orphan scan: %d sessions without an agent, but only %d with one. "
            "This database doesn't belong to %s, so no session is an orphan.",
            count, live, projects_dir,
        )
        return []
    return orphans


def scan_orphans() -> dict:
    """Walk ~/.claude/projects/ and tempdir/claude-output-*.log, return orphan
    file list with sizes.  Does NOT delete anything."""
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT id, session_id FROM agents")).fetchall()
        agent_ids = {r[0] for r in rows}
        # cc_sessions: the earlier sessions of an agent, before a /clear
        live_sessions = {r[1] for r in rows if r[1]} | {
            r[0] for r in conn.execute(text("SELECT session_id FROM cc_sessions"))
        }

        rows = conn.execute(text("SELECT id FROM messages")).fetchall()
        live_msg_ids = {r[0] for r in rows}

        # Orphan = DB row whose folder is gone, regardless of archived state.
        # The Projects page (active or inactive view) only shows rows whose
        # folder exists on disk, so a missing-folder row is invisible everywhere.
        rows = conn.execute(text("SELECT name, path FROM projects")).fetchall()
        orphan_projects = [
            {"name": r[0], "path": r[1]} for r in rows if _folder_is_gone(r[1])
        ]
        own_folders = tuple(encode_project_path(os.path.realpath(r[1])) for r in rows)
    # Nobody can say whose a log or an empty folder is: with another app here, they stay.
    alone = other_install.find() is None

    # 1. Session JSONL files
    projects_dir = os.path.join(CLAUDE_HOME, "projects")
    orphan_sessions = _scan_sessions(projects_dir, agent_ids, live_sessions)

    # 2. Output log files in system temp dir
    orphan_logs = []
    for log_path in glob.glob(os.path.join(tempfile.gettempdir(), "claude-output-*.log")):
        basename = os.path.basename(log_path)
        msg_id = basename.replace("claude-output-", "").replace(".log", "")
        if alone and msg_id not in live_msg_ids:
            try:
                sz = os.path.getsize(log_path)
            except OSError:
                sz = 0
            orphan_logs.append({"path": log_path, "size": sz})

    # 3. Empty directories
    empty_dirs = []
    if os.path.isdir(projects_dir):
        for entry in os.listdir(projects_dir):
            d = os.path.join(projects_dir, entry)
            if os.path.isdir(d) and not os.path.islink(d) and not os.listdir(d) and (
                    alone or entry.partition("--claude-worktrees-")[0] in own_folders):
                empty_dirs.append(d)

    session_bytes = sum(f["size"] for f in orphan_sessions)
    log_bytes = sum(f["size"] for f in orphan_logs)

    return {
        "orphan_sessions": orphan_sessions,
        "orphan_logs": orphan_logs,
        "empty_dirs": empty_dirs,
        "orphan_projects": orphan_projects,
        "orphan_session_count": len(orphan_sessions),
        "orphan_session_bytes": session_bytes,
        "orphan_log_count": len(orphan_logs),
        "orphan_log_bytes": log_bytes,
        "empty_dir_count": len(empty_dirs),
        "orphan_project_count": len(orphan_projects),
        "total_files": len(orphan_sessions) + len(orphan_logs),
        "total_bytes": session_bytes + log_bytes,
    }


def delete_orphans(scan_result: dict) -> dict:
    """Delete files from a scan result.  Returns counts + freed bytes."""
    deleted_sessions = 0
    deleted_logs = 0
    deleted_dirs = 0
    freed = 0

    for f in scan_result.get("orphan_sessions", []):
        try:
            os.remove(f["path"])
            freed += f["size"]
            deleted_sessions += 1
        except OSError as e:
            logger.warning("Failed to remove orphan session %s: %s", f["path"], e)

    for f in scan_result.get("orphan_logs", []):
        try:
            os.remove(f["path"])
            freed += f["size"]
            deleted_logs += 1
        except OSError as e:
            logger.warning("Failed to remove orphan log %s: %s", f["path"], e)

    # Evict orphan sessions from session cache (mirrors ~/.claude/projects/ layout)
    evicted_cache = 0
    orphan_sids = {f["session_id"] for f in scan_result.get("orphan_sessions", [])}
    if orphan_sids and os.path.isdir(CACHE_DIR):
        for dirpath, _, filenames in os.walk(CACHE_DIR):
            for fname in filenames:
                if not fname.endswith(".jsonl"):
                    continue
                sid = fname[:-6]
                if sid in orphan_sids:
                    cache_path = os.path.join(dirpath, fname)
                    try:
                        os.remove(cache_path)
                        evicted_cache += 1
                    except OSError as e:
                        logger.warning("Failed to evict cached session %s: %s", cache_path, e)
        # Also remove orphan session subdirectories (chunked cache)
        for dirpath, dirnames, _ in os.walk(CACHE_DIR):
            for dname in dirnames:
                if dname in orphan_sids:
                    subdir = os.path.join(dirpath, dname)
                    try:
                        shutil.rmtree(subdir)
                        evicted_cache += 1
                    except OSError as e:
                        logger.warning("Failed to evict cached session dir %s: %s", subdir, e)
    if evicted_cache:
        logger.info("Evicted %d orphan entries from session cache", evicted_cache)

    for d in scan_result.get("empty_dirs", []):
        try:
            os.rmdir(d)
            deleted_dirs += 1
        except OSError as e:
            logger.warning("Failed to remove empty dir %s: %s", d, e)

    # Hard-delete project rows whose folder is gone.  Models declare
    # ON DELETE CASCADE on the FKs, but historical SQLite tables were created
    # before those constraints landed and SQLite doesn't backfill them — so
    # cascade is unreliable in practice.  Wipe related rows explicitly; tasks
    # before agents, because old tables refuse to delete an agent with a task.
    deleted_projects = 0
    for p in scan_result.get("orphan_projects", []):
        try:
            with engine.begin() as conn:  # one for each project: all of it goes, or nothing
                for delete in (
                    "messages WHERE agent_id IN (SELECT id FROM agents WHERE project = :n)",
                    "tasks WHERE project_name = :n",
                    "agents WHERE project = :n",
                    "starred_sessions WHERE project = :n",
                    "progress_insights WHERE project = :n",
                    "session_view_events WHERE project = :n",
                    "asset_refs WHERE project = :n",
                    "asset_marks WHERE project = :n",
                    "projects WHERE name = :n",
                ):
                    conn.execute(text(f"DELETE FROM {delete}"), {"n": p["name"]})
            deleted_projects += 1
        except SQLAlchemyError as e:
            logger.warning("Failed to hard-delete project %s: %s", p["name"], e)

    return {
        "deleted_sessions": deleted_sessions,
        "deleted_logs": deleted_logs,
        "deleted_dirs": deleted_dirs,
        "deleted_projects": deleted_projects,
        "evicted_cache": evicted_cache,
        "freed_bytes": freed,
    }


# ---------------------------------------------------------------------------
# Stale agent cleanup — removes old stopped/error agents and their subagents
# ---------------------------------------------------------------------------

def _active_tmux_sessions() -> set[str] | None:
    """Return set of active orchestrator-managed tmux session names.
    None if tmux doesn't answer."""
    from route_helpers import is_managed_tmux_session
    try:
        result = subprocess.run(
            ["tmux", "list-sessions", "-F", "#{session_name}"],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode == 0:
            return {
                s.strip() for s in result.stdout.splitlines()
                if s.strip() and is_managed_tmux_session(s.strip())
            }
    except FileNotFoundError:
        logger.debug("No tmux, no sessions")
    except (subprocess.SubprocessError, OSError) as e:
        logger.warning("Failed to list tmux sessions: %s", e)
        return None
    return set()


def scan_stale_agents(db: SASession, *, max_age_days: int = STALE_AGENT_DAYS) -> dict:
    """Find parent agents eligible for cleanup (stopped/error, not used for max_age_days).

    Skips:
    - Agents with starred sessions
    - Agents with active tmux sessions
    - Subagents (they cascade with their parent)

    Returns scan result with agent IDs and subagent counts.
    """
    from models import Agent, AgentStatus, StarredSession

    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=max_age_days)

    # Find starred session_ids and agent_ids
    starred_sids = {
        row[0] for row in db.query(StarredSession.session_id).all()
    }

    # Active tmux sessions → protected agent ID prefixes
    from route_helpers import tmux_session_to_agent_prefix
    active_tmux = _active_tmux_sessions()
    protected_prefixes = {
        prefix for s in active_tmux or ()
        if (prefix := tmux_session_to_agent_prefix(s)) is not None
    }

    # Query stale parent agents (not subagents)
    candidates = (
        db.query(Agent)
        .filter(
            Agent.status.in_([AgentStatus.STOPPED, AgentStatus.ERROR]),
            Agent.is_subagent == False,  # noqa: E712
            func.coalesce(Agent.last_message_at, Agent.created_at) < cutoff,
        )
        .all()
    )

    eligible = []
    skipped_starred = 0
    skipped_tmux = 0

    for agent in candidates:
        # Skip starred agents
        if agent.session_id and agent.session_id in starred_sids:
            skipped_starred += 1
            continue
        if agent.id in starred_sids:
            skipped_starred += 1
            continue

        # Skip agents with active tmux sessions, or all if nobody knows which are active
        if active_tmux is None or agent.id[:8] in protected_prefixes:
            skipped_tmux += 1
            continue

        # Count subagents that will cascade
        sub_count = (
            db.query(Agent.id)
            .filter(Agent.parent_id == agent.id, Agent.is_subagent == True)  # noqa: E712
            .count()
        )
        eligible.append({
            "agent_id": agent.id,
            "name": agent.name,
            "project": agent.project,
            "status": agent.status.value,
            "created_at": agent.created_at.isoformat() if agent.created_at else None,
            "subagent_count": sub_count,
        })

    # Also find orphan subagents (parent deleted or missing)
    orphan_subs = (
        db.query(Agent)
        .filter(
            Agent.is_subagent == True,  # noqa: E712
            Agent.status.in_([AgentStatus.STOPPED, AgentStatus.ERROR]),
        )
        .all()
    )
    # A subagent is orphaned if its parent_id is None or points to a non-existent agent
    live_agent_ids = {row[0] for row in db.query(Agent.id).all()}
    orphan_sub_ids = []
    for sub in orphan_subs:
        if not sub.parent_id or sub.parent_id not in live_agent_ids:
            orphan_sub_ids.append(sub.id)

    total_subagents = sum(e["subagent_count"] for e in eligible)

    return {
        "eligible_agents": eligible,
        "orphan_subagent_ids": orphan_sub_ids,
        "eligible_count": len(eligible),
        "total_subagents": total_subagents,
        "orphan_subagent_count": len(orphan_sub_ids),
        "skipped_starred": skipped_starred,
        "skipped_tmux": skipped_tmux,
    }


def delete_stale_agents(db: SASession, scan_result: dict) -> dict:
    """Delete stale parent agents with their subagents, messages and files.

    Also cleans up orphan subagents whose parents no longer exist.
    """
    from display_writer import delete_agent as delete_display_file
    from models import Agent, Message, Project, Task
    from session_cache import cleanup_source_session, evict_session
    from session_history import remove_history

    # Each agent goes together with its subagents.
    groups = [
        [parent, *(row[0] for row in db.query(Agent.id).filter(
            Agent.parent_id == parent, Agent.is_subagent == True))]  # noqa: E712
        for parent in (entry["agent_id"] for entry in scan_result.get("eligible_agents", []))
    ] + [[sub_id] for sub_id in scan_result.get("orphan_subagent_ids", [])]

    deleted = []  # (agent id, whether it is a subagent, session id, worktree, project path)
    deleted_messages = 0
    for ids in groups:
        deleted += (
            db.query(Agent.id, Agent.is_subagent, Agent.session_id, Agent.worktree, Project.path)
            .outerjoin(Project, Agent.project == Project.name)
            .filter(Agent.id.in_(ids))
        )
        deleted_messages += db.query(Message).filter(
            Message.agent_id.in_(ids)
        ).delete(synchronize_session=False)
        db.query(Task).filter(Task.agent_id.in_(ids)).update(
            {Task.agent_id: None}, synchronize_session=False
        )
        db.query(Agent).filter(Agent.id.in_(ids)).delete(synchronize_session=False)

    try:
        db.commit()
    except Exception:
        db.rollback()
        logger.error("Failed to commit stale agent cleanup", exc_info=True)
        return {"error": "commit failed"}

    # The files last: they must stay if the database keeps the agents.
    cleaned_files = 0
    for agent_id, _, session_id, worktree, project_path in deleted:
        if session_id and project_path:
            cleaned_files += cleanup_source_session(session_id, project_path, worktree)
            evict_session(session_id, project_path, worktree)
        delete_display_file(agent_id)
        remove_history(agent_id)

    deleted_subagents = sum(1 for _, is_subagent, *_ in deleted if is_subagent)
    result = {
        "deleted_agents": len(deleted) - deleted_subagents,
        "deleted_subagents": deleted_subagents,
        "deleted_messages": deleted_messages,
        "cleaned_files": cleaned_files,
    }
    logger.info("Stale agent cleanup: %s", result)
    return result
