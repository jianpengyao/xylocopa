"""Automatic backup — periodic DB and config snapshots."""

import asyncio
import contextlib
import glob
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import zipfile
from contextlib import suppress
from datetime import datetime, timezone

from config import BACKUP_DIR, BACKUP_ENABLED, BACKUP_INTERVAL_HOURS, DB_PATH, MAX_BACKUPS

logger = logging.getLogger("orchestrator.backup")

# ── Runtime-mutable config (updated by PUT /api/system/backup/config) ──
_rt_enabled = BACKUP_ENABLED
_rt_interval_hours = BACKUP_INTERVAL_HOURS
_rt_max_backups = MAX_BACKUPS

# Event to wake the backup loop early (manual backup / config change)
_wake_event = asyncio.Event()

# One at a time: both the loop and the user can start one, each in its own thread.
_copying = threading.Lock()

# With a backup overdue at startup, let the backend settle first (seconds)
_OVERDUE_DELAY = 300


def get_runtime_config():
    """Return current runtime backup config."""
    return {
        "enabled": _rt_enabled,
        "interval_hours": _rt_interval_hours,
        "max_backups": _rt_max_backups,
    }


def update_runtime_config(*, enabled=None, interval_hours=None, max_backups=None):
    """Update runtime config and wake the loop so the new interval takes effect."""
    global _rt_enabled, _rt_interval_hours, _rt_max_backups
    if enabled is not None:
        _rt_enabled = enabled
    if interval_hours is not None:
        _rt_interval_hours = interval_hours
    if max_backups is not None:
        _rt_max_backups = max_backups
    _wake_event.set()
    logger.info("Backup config updated: enabled=%s interval=%dh max=%d",
                _rt_enabled, _rt_interval_hours, _rt_max_backups)


def _first_wait() -> float:
    """Seconds from startup to the first backup.

    Counted from the newest backup on disk: counted from startup, a backend that
    is restarted every day would never make one.
    """
    now, ages = datetime.now(timezone.utc), []
    for path in glob.glob(os.path.join(BACKUP_DIR, "backup_*", "orchestrator.db")):
        ts = re.fullmatch(r"backup_(\d{8}_\d{6})", os.path.basename(os.path.dirname(path)))
        try:
            made = datetime.strptime(ts[1] if ts else "", "%Y%m%d_%H%M%S").replace(tzinfo=timezone.utc)
            if made <= now and os.path.getsize(path):  # the clock was wrong, or it was broken off
                ages.append((now - made).total_seconds())
        except (ValueError, OSError):
            continue  # imported, or not one of ours
    interval = _rt_interval_hours * 3600
    age = min(ages, default=interval)
    return min(max(interval - age, _OVERDUE_DELAY), interval)


async def run_backup_loop():
    """Run periodic backups on a schedule.  Respects runtime config changes."""
    global _rt_enabled
    if not _rt_enabled:
        logger.info("Backup disabled (BACKUP_ENABLED=0)")
    logger.info(
        "Backup loop started (interval=%dh, max_backups=%d, dir=%s)",
        _rt_interval_hours, _rt_max_backups, BACKUP_DIR,
    )
    wait = _first_wait()
    try:
        while True:
            with suppress(asyncio.TimeoutError):  # none: woken early, the config was changed
                await asyncio.wait_for(_wake_event.wait(), timeout=wait)
            if _rt_enabled:
                try:
                    await asyncio.to_thread(do_backup)  # seconds for a large database
                except Exception:
                    logger.exception("Backup failed")
            _wake_event.clear()
            wait = _rt_interval_hours * 3600  # read last: it may have been changed meanwhile
    except asyncio.CancelledError:
        logger.info("Backup loop cancelled")


def _copy_database(source: str, dest: str):
    """Use sqlite3 backup API for WAL-safe copy."""
    src_conn = sqlite3.connect(source)
    dst_conn = sqlite3.connect(dest)
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()


def _copy_state(folder: str) -> int:
    """Copy what a restore replaces: the database and registry.yaml.
    Returns the number of files."""
    files = 0
    if os.path.exists(DB_PATH):
        _copy_database(DB_PATH, os.path.join(folder, "orchestrator.db"))
        files += 1
        logger.debug("Backed up database")

    from config import PROJECT_CONFIGS_PATH
    registry = os.path.join(PROJECT_CONFIGS_PATH, "registry.yaml")
    if os.path.isfile(registry):
        shutil.copy2(registry, os.path.join(folder, "registry.yaml"))
        files += 1
    return files


def _unfinished_folder() -> str:
    """An empty folder for a new backup. It is renamed when all is in it: one
    that was broken off must not count as a backup."""
    folder = os.path.join(BACKUP_DIR, "unfinished")
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(folder)
    return folder


def do_backup():
    """Perform a single backup. Returns the backup directory name."""
    with _copying:
        return _do_backup()


def _do_backup():
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    name = f"backup_{ts}"
    backup_subdir = _unfinished_folder()

    # 1. SQLite database and registry.yaml
    files_backed = _copy_state(backup_subdir)

    # 2. All PROGRESS.md files from projects (keyed by DB project name, not folder)
    from database import SessionLocal
    from routers.projects import active_projects
    db = SessionLocal()
    try:
        projects = active_projects(db)
    finally:
        db.close()
    if projects:
        progress_dir = os.path.join(backup_subdir, "progress")
        os.makedirs(progress_dir, exist_ok=True)
        for proj in projects:
            pm = os.path.join(proj.path, "PROGRESS.md")
            if os.path.isfile(pm):
                try:
                    shutil.copy2(pm, os.path.join(progress_dir, f"{proj.name}_PROGRESS.md"))
                except OSError as e:  # one file, for example of root, must not cost the whole backup
                    logger.warning("Not in the backup: %s", e)
                else:
                    files_backed += 1

    path = os.path.join(BACKUP_DIR, name)
    shutil.rmtree(path, ignore_errors=True)  # one of the same second
    os.rename(backup_subdir, path)
    logger.info("Backup complete: %s (%d files)", path, files_backed)

    # 3. Prune old backups
    _prune_old_backups()

    return name


def _prune_old_backups():
    """Remove oldest backups beyond max_backups."""
    if not os.path.isdir(BACKUP_DIR):
        return

    # Only folders: older versions left the zip of each download here
    backups = sorted(filter(os.path.isdir, glob.glob(os.path.join(BACKUP_DIR, "backup_*"))))
    while len(backups) > _rt_max_backups:
        oldest = backups.pop(0)
        shutil.rmtree(oldest, ignore_errors=True)
        logger.info("Pruned old backup: %s", oldest)


# ── List / inspect ──

def list_backups():
    """Return list of backup snapshots with metadata."""
    if not os.path.isdir(BACKUP_DIR):
        return []

    result = []
    for d in sorted(glob.glob(os.path.join(BACKUP_DIR, "backup_*")), reverse=True):
        name = os.path.basename(d)
        # Parse timestamp from name: backup_YYYYMMDD_HHMMSS, maybe with _imported or _before_restore
        m = re.match(r"backup_(\d{8})_(\d{6})(_imported|_before_restore)?$", name)
        if not m:
            continue
        ts_str = f"{m.group(1)}_{m.group(2)}"
        try:
            ts = datetime.strptime(ts_str, "%Y%m%d_%H%M%S").replace(tzinfo=timezone.utc)
        except ValueError:
            logger.debug("Skipped backup with unparseable timestamp: %s", name)
            continue

        # Calculate size
        total_bytes = 0
        file_count = 0
        has_db = False
        has_registry = False
        progress_count = 0
        for dp, _, files in os.walk(d):
            for f in files:
                total_bytes += os.path.getsize(os.path.join(dp, f))
                file_count += 1
                if f == "orchestrator.db":
                    has_db = True
                elif f == "registry.yaml":
                    has_registry = True
                elif f.endswith("_PROGRESS.md"):
                    progress_count += 1

        result.append({
            "name": name,
            "timestamp": ts.isoformat(),
            "total_bytes": total_bytes,
            "file_count": file_count,
            "has_db": has_db,
            "has_registry": has_registry,
            "progress_count": progress_count,
        })

    return result


def delete_backup(name: str):
    """Delete a single backup by name. Returns bytes freed."""
    path = os.path.join(BACKUP_DIR, name)
    if not os.path.isdir(path) or not name.startswith("backup_"):
        return 0
    sz = 0
    for dp, _, files in os.walk(path):
        for f in files:
            sz += os.path.getsize(os.path.join(dp, f))
    shutil.rmtree(path, ignore_errors=True)
    logger.info("Deleted backup: %s (%d bytes)", name, sz)
    return sz


# ── Restore ──

def _check_database(path: str):
    """Raise ValueError unless this is a whole database of Xylocopa."""
    problem = "the tables of projects, agents, messages and tasks are missing"
    with contextlib.closing(sqlite3.connect(path)) as conn:
        try:
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            if tables >= {"projects", "agents", "messages", "tasks"}:
                problem = conn.execute("PRAGMA quick_check(1)").fetchone()[0]
        except sqlite3.DatabaseError as e:
            problem = str(e)
    if problem != "ok":
        raise ValueError(f"The backup has no whole Xylocopa database: {problem}")


def _keep_present_state(name: str):
    with _copying:
        unfinished = _unfinished_folder()
        _copy_state(unfinished)
        os.rename(unfinished, os.path.join(BACKUP_DIR, name))


async def restore_backup(name: str):
    """Restore database and registry from a backup snapshot.

    Returns dict with what was restored, and in "before" the name of a new
    backup with what was replaced. Caller should restart the server after this
    completes.
    """
    path = os.path.join(BACKUP_DIR, name)
    if not os.path.isdir(path) or not name.startswith("backup_"):
        raise FileNotFoundError(f"Backup not found: {name}")

    backup_db = os.path.join(path, "orchestrator.db")
    has_db = os.path.isfile(backup_db)
    if has_db:
        await asyncio.to_thread(_check_database, backup_db)  # a minute for 1 GB

    # Without pruning, which could remove the backup that is wanted
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    before = f"backup_{ts}_before_restore"
    await asyncio.to_thread(_keep_present_state, before)

    restored = []

    # 1. Restore database
    if has_db:
        _copy_database(backup_db, DB_PATH)
        restored.append("database")
        logger.info("Restored database from %s", name)

    # 2. Restore registry.yaml
    backup_reg = os.path.join(path, "registry.yaml")
    if os.path.isfile(backup_reg):
        from config import PROJECT_CONFIGS_PATH
        dest = os.path.join(PROJECT_CONFIGS_PATH, "registry.yaml")
        shutil.copy2(backup_reg, dest)
        restored.append("registry")
        logger.info("Restored registry from %s", name)

    return {"name": name, "restored": restored, "before": before}


# ── Import (upload zip) ──

def import_backup(zip_path: str):
    """Import a backup from a zip file. Extracts to backup dir.

    The zip should contain orchestrator.db and optionally registry.yaml
    and a progress/ directory.

    Returns the name of the imported backup.
    """
    # Validate zip
    if not zipfile.is_zipfile(zip_path):
        raise ValueError("Not a valid zip file")

    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    backup_name = f"backup_{ts}_imported"
    backup_path = os.path.join(BACKUP_DIR, backup_name)
    os.makedirs(backup_path, exist_ok=True)

    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            # Security: reject paths with .. or absolute paths
            for info in zf.infolist():
                if info.filename.startswith("/") or ".." in info.filename:
                    raise ValueError(f"Unsafe path in zip: {info.filename}")

            names = zf.namelist()

            # Detect if files are in a subdirectory (e.g. backup_xxx/orchestrator.db)
            prefix = ""
            if not any(n == "orchestrator.db" for n in names):
                # Check for files inside a single top-level directory
                dirs = set()
                for n in names:
                    parts = n.split("/")
                    if len(parts) > 1:
                        dirs.add(parts[0])
                if len(dirs) == 1:
                    prefix = dirs.pop() + "/"

            # Extract relevant files
            for info in zf.infolist():
                if info.is_dir():
                    continue
                rel = info.filename
                if prefix and rel.startswith(prefix):
                    rel = rel[len(prefix):]
                if not rel:
                    continue

                dest = os.path.join(backup_path, rel)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with zf.open(info) as src, open(dest, "wb") as dst:
                    shutil.copyfileobj(src, dst)

        # Verify at least a database exists
        if not os.path.isfile(os.path.join(backup_path, "orchestrator.db")):
            shutil.rmtree(backup_path, ignore_errors=True)
            raise ValueError("Zip must contain orchestrator.db")
        _check_database(os.path.join(backup_path, "orchestrator.db"))

        logger.info("Imported backup: %s from %s", backup_name, zip_path)
        return backup_name

    except Exception:
        # Clean up on failure
        if os.path.isdir(backup_path):
            shutil.rmtree(backup_path, ignore_errors=True)
        raise


# ── Export (download as zip) ──

def export_backup(name: str):
    """Create a zip of a backup snapshot. Returns it as an open file without a
    name, which is gone when it is closed."""
    path = os.path.join(BACKUP_DIR, name)
    if not os.path.isdir(path) or not name.startswith("backup_"):
        raise FileNotFoundError(f"Backup not found: {name}")

    zipped = tempfile.TemporaryFile(dir=BACKUP_DIR)
    with zipfile.ZipFile(zipped, "w", zipfile.ZIP_DEFLATED) as zf:
        for dp, _, files in os.walk(path):
            for f in files:
                fp = os.path.join(dp, f)
                arcname = os.path.join(name, os.path.relpath(fp, path))
                zf.write(fp, arcname)

    logger.info("Exported backup: %s", name)
    return zipped


# ── .env persistence ──

def persist_env_config(enabled: bool, interval_hours: int, max_backups: int):
    """Update backup-related values in .env file."""
    from config import _PROJECT_ROOT
    env_path = os.path.join(_PROJECT_ROOT, ".env")

    if not os.path.isfile(env_path):
        logger.warning("Cannot persist backup config: .env not found")
        return

    content = open(env_path, "r").read()

    def _replace_or_add(text, key, value):
        pattern = rf"^{re.escape(key)}=.*$"
        replacement = f"{key}={value}"
        if re.search(pattern, text, re.MULTILINE):
            return re.sub(pattern, replacement, text, flags=re.MULTILINE)
        # Add before the first blank line after === Backup === section
        return text  # Key should already exist

    content = _replace_or_add(content, "BACKUP_ENABLED", "1" if enabled else "0")
    content = _replace_or_add(content, "BACKUP_INTERVAL_HOURS", str(interval_hours))
    content = _replace_or_add(content, "MAX_BACKUPS", str(max_backups))

    with open(env_path, "w") as f:
        f.write(content)

    logger.info("Persisted backup config to .env")
