"""Session Cache — incremental backup and restore of Claude Code session files.

Prevents session loss on orchestrator restart by:
1. Disabling Claude Code's auto-cleanup (cleanupPeriodDays -> 36500)
2. Incrementally caching active session JSONL files (append-only, like git packfiles)
3. Keeping the files of subagents under a second name (hard link): they are most
   of the data, and this takes no room
4. Evicting old cached sessions when Claude assigns a new session_id (the new
   file already contains the full conversation — old one is redundant)
5. Restoring from cache when --resume fails with stale session
6. Repairing truncated JSONL lines from process kills
"""

import asyncio
import filecmp
import glob
import hashlib
import itertools
import json
import logging
import os
import re
import shutil
import time
from typing import Callable

from config import BACKUP_DIR, CLAUDE_HOME, SESSION_CACHE_INTERVAL
from settings_file import update_claude_settings

logger = logging.getLogger("orchestrator.session_cache")

CACHE_DIR = os.path.join(BACKUP_DIR, "session-cache")

# Process-level cache: project_path -> resolved encoded dir name.
# Only populated when a matching directory is confirmed on disk.
_encoded_name_cache: dict[str, str] = {}


_CWD_RE = re.compile(r'"cwd"\s*:\s*("(?:[^"\\]|\\.)*")')


def _alnum(name: str) -> str:
    """Letters and digits only: equal for one path in every encoding Claude Code has used."""
    return re.sub(r"[^a-zA-Z0-9]", "", name).lower()


def encode_project_path(path: str) -> str:
    """Predict Claude CLI's encoded directory name for a project path.

    Best-effort: replaces all non-alphanumeric characters with hyphens,
    matching Claude Code's actual encoding (``/[^a-zA-Z0-9]/g`` → ``-``).
    If the result exceeds 200 chars it is truncated and a hash suffix is
    appended.  Use _resolve_session_dir_name() for actual lookups — it
    verifies against the filesystem and handles encoding differences.
    """
    # NFC-normalize to match Claude Code's .normalize('NFC') — macOS APFS
    # returns NFD (decomposed) form which produces a different encoding.
    import unicodedata
    encoded = re.sub(r'[^a-zA-Z0-9]', '-', unicodedata.normalize('NFC', path))
    if len(encoded) <= 200:
        return encoded
    h = hashlib.md5(path.encode()).hexdigest()[:8]
    return f"{encoded[:200]}-{h}"


def _resolve_session_dir_name(project_path: str) -> str:
    """Resolve the actual encoded directory name for a project path.

    1. Check process-level cache
    2. Try predicted encoding (fast path)
    3. Scan ~/.claude/projects/ for a directory whose alphanumeric content
       matches the project path (handles unknown/changed encodings)
    4. Fall back to predicted encoding for new projects without a dir yet

    Negative results (no dir found) are NOT cached so subsequent calls
    can discover newly created directories.

    Project paths are realpath-normalized first so symlinked projects
    (e.g. Tidier self-hosting via ``~/tidier-projects/tidier →
    /home/.../tidier``) resolve to the same directory Claude Code itself
    writes to.  Without this, ``.owner`` sidecars and successor-session
    JSONL lookups land in symlink-form encoding while Claude CLI writes
    JSONLs under realpath-form encoding, silently breaking
    ``/clear``-induced session rotation.
    """
    project_path = os.path.realpath(project_path)
    if project_path in _encoded_name_cache:
        return _encoded_name_cache[project_path]

    predicted = encode_project_path(project_path)
    projects_root = os.path.join(CLAUDE_HOME, "projects")

    # Fast path: predicted directory exists
    if os.path.isdir(os.path.join(projects_root, predicted)):
        _encoded_name_cache[project_path] = predicted
        return predicted

    # Scan for matching directory by stripping all non-alphanumeric chars
    path_norm = _alnum(project_path)
    try:
        for entry in os.listdir(projects_root):
            if _alnum(entry) == path_norm:
                if os.path.isdir(os.path.join(projects_root, entry)):
                    logger.info(
                        "Discovered session dir for %s: %s (predicted: %s)",
                        project_path, entry, predicted,
                    )
                    _encoded_name_cache[project_path] = entry
                    return entry
    except OSError:
        logger.warning(
            "Failed to scan projects root %s for project path %s",
            projects_root, project_path,
        )

    # No existing directory — return predicted, don't cache
    return predicted


def invalidate_path_cache(project_path: str) -> None:
    """Clear the cached directory name for a project path."""
    _encoded_name_cache.pop(os.path.realpath(project_path), None)
    # Also pop the un-realpath'd key in case anything pre-fix slipped in.
    _encoded_name_cache.pop(project_path, None)


def session_source_dir(project_path: str) -> str:
    """Return the Claude projects directory for a given project path."""
    name = _resolve_session_dir_name(project_path)
    return os.path.join(CLAUDE_HOME, "projects", name)


def session_cache_dir(project_path: str) -> str:
    """Return the cache directory for a given project path."""
    name = _resolve_session_dir_name(project_path)
    return os.path.join(CACHE_DIR, name)


def _recorded_path(session_dir: str) -> str | None:
    """The project path that a Claude session folder belongs to, read from its
    transcripts. The folder name alone is ambiguous: ``/`` and ``-`` both become ``-``."""
    name = os.path.basename(session_dir)
    for transcript in glob.glob(os.path.join(glob.escape(session_dir), "*.jsonl")):
        if not os.access(transcript, os.R_OK):
            continue  # for example written by root in a container
        with open(transcript, encoding="utf-8", errors="replace") as f:
            for line in itertools.islice(f, 200):
                match = _CWD_RE.search(line)
                cwd = json.loads(match[1]) if match else ""
                # After a `cd` the recorded path can be another one.
                if cwd and _alnum(encode_project_path(cwd)) == _alnum(name):
                    return cwd
    return None


def migrate_session_dirs(project_path: str) -> bool:
    """Take over the Claude session folder of a project that was moved.

    When a project is registered at a new path (e.g. moved from
    ~/Work/mast3r to ~/tidier-projects/mast3r), the old session
    directory under ~/.claude/projects/ still uses the old path encoding.

    A folder qualifies only if its transcripts name a path with the same last part
    ('mast3r'), and that path is gone or leads to this project. With several such
    folders none is taken, because nothing says which one is right.

    Returns True if a migration was performed.
    """
    target_dir = session_source_dir(project_path)
    if os.path.isdir(target_dir):
        return False  # Already exists, nothing to do

    project_basename = os.path.basename(project_path.rstrip("/"))
    projects_root = os.path.join(CLAUDE_HOME, "projects")
    if not project_basename or not os.path.isdir(projects_root):
        return False

    # The name only narrows the choice; e.g. "google_map_fusion" -> "-google-map-fusion"
    suffix = re.sub(r"[^a-zA-Z0-9]", "-", "/" + project_basename)
    candidates = set()
    for entry in os.listdir(projects_root):
        folder = os.path.join(projects_root, entry)
        if not re.sub(r"[^a-zA-Z0-9]", "-", entry).endswith(suffix) or not os.path.isdir(folder):
            continue
        old_path = _recorded_path(folder)
        if old_path and os.path.basename(old_path) == project_basename and (
            not os.path.isdir(old_path) or os.path.realpath(old_path) == os.path.realpath(project_path)
        ):
            # The former name of a folder is a link beside it (./tidier move projects).
            beside, name = os.path.split(os.path.realpath(folder))
            candidates.add(name if beside == os.path.realpath(projects_root) else entry)
    if len(candidates) != 1:
        if candidates:
            logger.warning("Several old session dirs for %s, none taken: %s", project_path, sorted(candidates))
        return False

    entry = candidates.pop()
    try:
        os.rename(os.path.join(projects_root, entry), target_dir)
    except OSError:
        logger.warning("Failed to migrate session dir %s → %s", entry, target_dir)
        return False
    logger.info("Migrated session dir for %s: %s → %s", project_basename, entry, target_dir)

    # Also migrate the corresponding session cache dir
    old_cache = os.path.join(CACHE_DIR, entry)
    target_cache = os.path.join(CACHE_DIR, os.path.basename(target_dir))
    if os.path.isdir(old_cache) and not os.path.exists(target_cache):
        try:
            os.rename(old_cache, target_cache)
            logger.info("Migrated session cache: %s → %s", entry, target_cache)
        except OSError:
            logger.warning("Failed to migrate session cache %s", entry)

    # Invalidate cache so next lookup picks up the new name
    invalidate_path_cache(project_path)
    return True


def ensure_cleanup_disabled() -> None:
    """Set cleanupPeriodDays to 36500 in ~/.claude/settings.json.

    This prevents Claude Code from auto-deleting old session files.
    """
    def change(settings: dict):
        before = settings.get("cleanupPeriodDays")
        settings["cleanupPeriodDays"] = 36500
        return before != 36500

    update_claude_settings(change)


def _copy_new_bytes(src: str, dst: str) -> bool:
    """Bring the copy *dst* of a file that grows at its end up to date.
    False if there was nothing new."""
    size = os.path.getsize(dst) if os.path.exists(dst) else 0
    if os.path.getsize(src) <= size:
        return False
    if size:
        overlap = min(size, 4096)
        with open(src, "rb") as new, open(dst, "r+b") as copy:
            new.seek(size - overlap)
            copy.seek(size - overlap)
            if new.read(overlap) == copy.read():
                shutil.copyfileobj(new, copy)
                return True
    # The first copy, or the file was written anew (compaction)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp_path = dst + ".tmp"
    try:
        shutil.copy2(src, tmp_path)
        os.replace(tmp_path, dst)
    except OSError:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise
    return True


def _link(src: str, dst: str) -> bool:
    """Make the backup *dst* a second name of the file *src*. That takes no room, grows
    with the file, and stays when Claude Code deletes its own. A backup that has more
    than the file, or other text of the same length, is left as it is.

    False if there was nothing to do. Raises OSError where links aren't possible,
    for example because the backups are on another disk.
    """
    had = os.path.getsize(dst) if os.path.exists(dst) else -1
    size = os.path.getsize(src)
    if size < had or (had >= 0 and os.path.samefile(src, dst)):
        return False
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp_path = dst + ".tmp"
    if os.path.lexists(tmp_path):
        os.unlink(tmp_path)  # left over from a crash
    os.link(src, tmp_path)
    try:
        if size == had and not filecmp.cmp(tmp_path, dst, shallow=False):
            return False
        os.replace(tmp_path, dst)
        return True
    finally:
        if os.path.lexists(tmp_path):
            os.unlink(tmp_path)


def _back_up(src: str, dst: str, of_subagent: bool) -> bool:
    if of_subagent and not os.path.islink(src):
        try:
            return _link(src, dst)
        except OSError:
            pass
    return _copy_new_bytes(src, dst)


def _old_subagent_copies() -> list[str]:
    """Backups of subagents' files that have only one name: earlier versions copied them."""
    found = glob.glob(os.path.join(glob.escape(CACHE_DIR), "*", "*", "subagents", "**"), recursive=True)
    return [path for path in found if os.path.isfile(path) and os.stat(path).st_nlink == 1]


def _link_old_copies(waiting: list[str], seconds: float = 5) -> int:
    """Turn copies into links, for a few seconds. Returns how many bytes that gave back."""
    until = time.monotonic() + seconds
    freed = 0
    while waiting and time.monotonic() < until:
        copy = waiting.pop()
        original = os.path.join(CLAUDE_HOME, "projects", os.path.relpath(copy, CACHE_DIR))
        try:
            size = os.path.getsize(copy)
            if os.path.isfile(original) and not os.path.islink(original) and _link(original, copy):
                freed += size
        except OSError as e:
            logger.debug("%s stays a copy: %s", copy, e)
    return freed


def cache_session(session_id: str, project_path: str) -> bool:
    """Bring the backup of a session up to date: its JSONL file and its folder
    (subagents, tool-results). Only what is new gets written.

    Returns True if anything was written, False if already up-to-date.
    """
    source_dir = session_source_dir(project_path)
    cache_dir = session_cache_dir(project_path)
    transcript = os.path.join(source_dir, f"{session_id}.jsonl")
    if not os.path.exists(transcript):
        return False

    files = [transcript]
    for folder, _, names in os.walk(os.path.join(source_dir, session_id)):
        files += [os.path.join(folder, name) for name in names]
    written = False
    for path in files:
        name = os.path.relpath(path, source_dir)
        try:
            written |= _back_up(path, os.path.join(cache_dir, name), name.split(os.sep)[1:2] == ["subagents"])
        except OSError as e:
            logger.warning("Failed to back up %s: %s", path, e)
    return written


def cleanup_source_session(
    session_id: str,
    project_path: str,
    worktree: str | None = None,
) -> bool:
    """Delete a session JSONL and its subdirectory from the source directory.

    Called when a session is no longer referenced by any agent.
    Checks both the project root and worktree session dirs.
    Returns True if anything was removed.
    """
    removed = False
    dirs_to_check = [session_source_dir(project_path)]
    if worktree:
        wt_path = os.path.join(project_path, ".claude", "worktrees", worktree)
        dirs_to_check.append(session_source_dir(wt_path))

    for src_dir in dirs_to_check:
        jsonl_path = os.path.join(src_dir, f"{session_id}.jsonl")
        subdir_path = os.path.join(src_dir, session_id)

        if os.path.exists(jsonl_path):
            try:
                os.unlink(jsonl_path)
                removed = True
                logger.info("Removed orphan source session %s from %s", session_id, src_dir)
            except OSError as e:
                logger.warning("Failed to remove source JSONL %s: %s", jsonl_path, e)

        if os.path.isdir(subdir_path):
            try:
                shutil.rmtree(subdir_path)
                removed = True
            except OSError as e:
                logger.warning("Failed to remove source subdir %s: %s", subdir_path, e)

    return removed


def evict_session(session_id: str, project_path: str, worktree: str | None = None) -> None:
    """Remove a cached session that has been superseded.

    When Claude assigns a new session_id on --resume, the new file contains
    the full conversation.  The old cached file is a strict subset and can be
    safely deleted.  Also cleans the worktree cache directory if provided.
    """
    dirs_to_check = [session_cache_dir(project_path)]
    if worktree:
        wt_path = os.path.join(project_path, ".claude", "worktrees", worktree)
        dirs_to_check.append(session_cache_dir(wt_path))

    removed = False
    for cache_dir in dirs_to_check:
        jsonl_path = os.path.join(cache_dir, f"{session_id}.jsonl")
        subdir_path = os.path.join(cache_dir, session_id)

        if os.path.exists(jsonl_path):
            try:
                os.unlink(jsonl_path)
                removed = True
            except OSError as e:
                logger.warning("Failed to evict cached JSONL %s: %s", jsonl_path, e)
        if os.path.isdir(subdir_path):
            try:
                shutil.rmtree(subdir_path)
                removed = True
            except OSError as e:
                logger.warning("Failed to evict cached subdir %s: %s", subdir_path, e)

    if removed:
        logger.info("Evicted superseded cache for session %s", session_id)


def restore_session(session_id: str, project_path: str) -> bool:
    """Restore a cached session back to ~/.claude/projects/.

    Returns True if restored successfully, False if no cache found.
    """
    cache_dir = session_cache_dir(project_path)
    source_dir = session_source_dir(project_path)

    jsonl_cached = os.path.join(cache_dir, f"{session_id}.jsonl")
    if not os.path.exists(jsonl_cached):
        logger.debug("No cached session %s for project %s", session_id, project_path)
        return False

    os.makedirs(source_dir, exist_ok=True)

    # Restore JSONL
    jsonl_dst = os.path.join(source_dir, f"{session_id}.jsonl")
    try:
        shutil.copy2(jsonl_cached, jsonl_dst)
    except OSError as e:
        logger.warning("Failed to restore session JSONL %s: %s", session_id, e)
        return False

    # Restore subdirectory if cached
    subdir_cached = os.path.join(cache_dir, session_id)
    if os.path.isdir(subdir_cached):
        subdir_dst = os.path.join(source_dir, session_id)
        try:
            if os.path.exists(subdir_dst):
                shutil.rmtree(subdir_dst)
            shutil.copytree(subdir_cached, subdir_dst)
        except OSError as e:
            logger.warning(
                "Failed to restore session subdir %s: %s", session_id, e
            )

    logger.info(
        "Restored session %s for project %s from cache", session_id, project_path
    )
    return True


def repair_session_jsonl(session_id: str, project_path: str) -> bool:
    """Remove truncated/invalid last lines from a session JSONL file.

    When a process is killed mid-write, the last line(s) of the JSONL may be
    incomplete JSON or a tool_use without a matching tool_result. This removes
    those broken trailing lines.

    Returns True if any lines were removed, False otherwise.
    """
    source_dir = session_source_dir(project_path)
    jsonl_path = os.path.join(source_dir, f"{session_id}.jsonl")

    if not os.path.exists(jsonl_path):
        return False

    try:
        with open(jsonl_path, "r", errors="replace") as f:
            lines = f.readlines()
    except OSError as e:
        logger.warning("Failed to read session JSONL for repair: %s", e)
        return False

    if not lines:
        return False

    # Remove trailing lines that aren't valid JSON
    original_count = len(lines)
    while lines:
        last = lines[-1].strip()
        if not last:
            lines.pop()
            continue
        try:
            json.loads(last)
            break  # Valid JSON — stop
        except json.JSONDecodeError:
            logger.debug("Removing truncated line from %s", jsonl_path)
            lines.pop()

    if len(lines) == original_count:
        return False

    removed = original_count - len(lines)
    logger.info(
        "Repaired session %s: removed %d truncated line(s)", session_id, removed
    )

    # Write back atomically
    try:
        tmp_path = jsonl_path + ".repair.tmp"
        with open(tmp_path, "w") as f:
            f.writelines(lines)
        os.replace(tmp_path, jsonl_path)
    except OSError as e:
        logger.warning("Failed to write repaired JSONL: %s", e)
        try:
            os.unlink(tmp_path)
        except OSError as _cleanup_err:
            logger.debug("Cleanup of %s failed: %s", tmp_path, _cleanup_err)
        return False

    return True


async def run_session_cache_loop(
    get_active_sessions: Callable[[], list[tuple[str, str]]],
) -> None:
    """Periodically cache all active agent sessions.

    Args:
        get_active_sessions: callable returning list of (session_id, project_path)
            for all agents with active sessions.
    """
    logger.info("Session cache loop started (interval=%ds)", SESSION_CACHE_INTERVAL)
    old_copies = None
    freed = 0
    while True:
        try:
            await asyncio.sleep(SESSION_CACHE_INTERVAL)
            sessions = get_active_sessions()
            cached = 0
            for session_id, project_path in sessions:
                cached += await asyncio.to_thread(cache_session, session_id, project_path)
            if cached:
                logger.info("Cached %d/%d active sessions", cached, len(sessions))
            if old_copies is None:
                old_copies = await asyncio.to_thread(_old_subagent_copies)
            if old_copies:
                freed += await asyncio.to_thread(_link_old_copies, old_copies)
                if not old_copies and freed:
                    logger.info("Backups of subagents are links now, %.1f GB are free again", freed / 1e9)
        except asyncio.CancelledError:
            logger.info("Session cache loop stopped")
            raise
        except Exception:
            logger.exception("Session cache loop error")
