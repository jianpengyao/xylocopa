"""Database session management."""

import logging
import os

from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from config import CC_MODEL, DB_PATH, VALID_MODELS

logger = logging.getLogger(__name__)

# Ensure directory exists
os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)

engine = create_engine(
    f"sqlite:///{DB_PATH}",
    connect_args={"check_same_thread": False},
    echo=False,
    poolclass=NullPool,
)


# Enable WAL mode for better concurrent read performance
@event.listens_for(engine, "connect")
def _set_sqlite_pragma(dbapi_conn, connection_record):
    cursor = dbapi_conn.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db():
    """FastAPI dependency for DB session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _table_columns(conn, table_name: str) -> dict[str, str]:
    """Return the columns of a SQLite table: name -> type."""
    result = conn.execute(text(f"PRAGMA table_info({table_name})"))
    return {row[1]: row[2] for row in result}


def _add_columns(conn, table: str, columns: dict[str, str]) -> set[str]:
    """Add the *columns* (name -> definition) that the table doesn't have yet.
    Returns their names."""
    existing = _table_columns(conn, table)
    missing = {name: definition for name, definition in columns.items() if name not in existing}
    for name, definition in missing.items():
        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {definition}"))
    conn.commit()
    return set(missing)


def _drop_columns(conn, table: str, *names: str) -> None:
    existing = _table_columns(conn, table)
    for name in names:
        if name in existing:
            conn.execute(text(f"ALTER TABLE {table} DROP COLUMN {name}"))
    conn.commit()


def _fix_model_names(conn, table: str, column: str) -> None:
    valid = ", ".join(f"'{m}'" for m in VALID_MODELS)
    conn.execute(text(
        f"UPDATE {table} SET {column} = :fallback WHERE {column} NOT IN ({valid})"
    ), {"fallback": CC_MODEL})
    conn.commit()


def _migrate_projects(conn) -> None:
    _add_columns(conn, "projects", {
        "description": "TEXT",
        "archived": "BOOLEAN NOT NULL DEFAULT 0",
        "emoji": "VARCHAR(16)",
        # Resume hint (LLM-generated mood + recap)
        "resume_emoji": "VARCHAR(16)",
        "resume_hint": "VARCHAR(80)",
        "resume_hint_at": "DATETIME",
        "dropbox_sync": "BOOLEAN NOT NULL DEFAULT 0",
        "dropbox_folders": "TEXT",
        "dropbox_ignore": "TEXT",
    })
    # Programs from the project's own files that agents may start. NULL
    # marks the projects that already existed: project_programs.
    # allow_existing() records what those start now.
    if _add_columns(conn, "projects", {"allowed_programs": "TEXT DEFAULT '[]'"}):
        conn.execute(text("UPDATE projects SET allowed_programs = NULL"))
        conn.commit()
    _add_columns(conn, "projects", {
        "default_model": "VARCHAR(100) NOT NULL DEFAULT 'claude-opus-4-8'",
        "auto_progress_summary": "BOOLEAN NOT NULL DEFAULT 0",
        "ai_insights": "BOOLEAN NOT NULL DEFAULT 0",
    })
    _fix_model_names(conn, "projects", "default_model")


def _migrate_agents(conn) -> None:
    _add_columns(conn, "agents", {
        "session_id": "VARCHAR(100)",
        "worktree": "VARCHAR(200)",
        "effort": "VARCHAR(10)",
        "mode": "VARCHAR(9) NOT NULL DEFAULT 'AUTO'",
        "cli_sync": "BOOLEAN NOT NULL DEFAULT 0",
        "model": "VARCHAR(100)",
        "tmux_pane": "VARCHAR(100)",
        "skip_permissions": "BOOLEAN NOT NULL DEFAULT 1",
        "muted": "BOOLEAN NOT NULL DEFAULT 0",
        "deferred_to": "DATETIME",
        "parent_id": "VARCHAR(12)",
        # Sync pointer (persistent JSONL position)
        "sync_last_offset": "INTEGER NOT NULL DEFAULT 0",
        "sync_last_turn_count": "INTEGER NOT NULL DEFAULT 0",
        "sync_last_content_hash": "VARCHAR(64) NOT NULL DEFAULT ''",
        "task_id": "VARCHAR(12)",
        "is_subagent": "BOOLEAN NOT NULL DEFAULT 0",
        "claude_agent_id": "VARCHAR(30)",
        "generating_msg_id": "VARCHAR(36)",
        "has_pending_suggestions": "BOOLEAN NOT NULL DEFAULT 0",
        "insight_status": "VARCHAR(20)",
        # Persisted context-usage snapshot: avoid recomputing
        # get_context_breakdown on every chat-page open; emit_context_usage
        # writes these alongside its WS broadcast.
        "context_total": "INTEGER",
        "context_limit": "INTEGER",
        "context_percent": "REAL",
        "context_captured_at": "DATETIME",
        "context_breakdown": "TEXT",
        "sort_order": "INTEGER NOT NULL DEFAULT 0",
    })
    _drop_columns(conn, "agents", "priority", "plan_approved", "plan")

    # Backfill: any row with parent_id set is by definition a subagent.
    # The column itself only sets the default; legacy rows created before
    # it existed would otherwise leak into the top-level agent list
    # because list endpoints filter on is_subagent.
    conn.execute(text(
        "UPDATE agents SET is_subagent = 1 "
        "WHERE parent_id IS NOT NULL AND is_subagent = 0"
    ))
    conn.commit()
    _fix_model_names(conn, "agents", "model")

    # --- Unique index on agents.session_id ---
    # Enforces one-agent-per-session at the DB level, preventing
    # cross-agent session theft even if application logic races.
    agent_indexes = {r[1] for r in conn.execute(text(
        "PRAGMA index_list(agents)"
    )).fetchall()}
    if "uq_agents_session_id" not in agent_indexes:
        # Clean up duplicate session_ids before adding unique index.
        # Keep the most recently active agent for each session_id,
        # NULL out the rest.
        conn.execute(text("""
            UPDATE agents SET session_id = NULL
            WHERE session_id IS NOT NULL
              AND id NOT IN (
                SELECT id FROM (
                  SELECT id, ROW_NUMBER() OVER (
                    PARTITION BY session_id
                    ORDER BY last_message_at DESC NULLS LAST, created_at DESC
                  ) AS rn
                  FROM agents
                  WHERE session_id IS NOT NULL
                ) ranked WHERE rn = 1
              )
        """))
        conn.execute(text(
            "CREATE UNIQUE INDEX uq_agents_session_id "
            "ON agents(session_id) WHERE session_id IS NOT NULL"
        ))
        conn.commit()

    # --- Migrate SYNCING → IDLE agent status (tmux-only agents) ---
    migrated = conn.execute(text(
        "UPDATE agents SET status = 'IDLE' WHERE status = 'SYNCING'"
    )).rowcount
    conn.commit()
    if migrated:
        logger.info("migration: migrated %d agents from SYNCING to IDLE", migrated)


def _migrate_tasks(conn) -> None:
    # The first one was text (P0/P1/P2); the one added below is a number
    if _table_columns(conn, "tasks").get("priority", "INTEGER") != "INTEGER":
        _drop_columns(conn, "tasks", "priority")
    _drop_columns(conn, "tasks", "plan_approved", "plan")
    _add_columns(conn, "tasks", {
        "mode": "VARCHAR(9) NOT NULL DEFAULT 'AUTO'",
        "title": "VARCHAR(300) NOT NULL DEFAULT ''",
        "description": "TEXT",
        "project_name": "VARCHAR(100)",
        "priority": "INTEGER NOT NULL DEFAULT 0",
        "agent_id": "VARCHAR(12) REFERENCES agents(id)",
        "worktree_name": "VARCHAR(200)",
        "branch_name": "VARCHAR(200)",
        "attempt_number": "INTEGER NOT NULL DEFAULT 1",
        "retry_context": "TEXT",
        "review_artifacts": "TEXT",
        "agent_summary": "TEXT",
        "rejection_reason": "TEXT",
        "model": "VARCHAR(100)",
        "effort": "VARCHAR(10)",
        "sort_order": "INTEGER NOT NULL DEFAULT 0",
        "skip_permissions": "BOOLEAN NOT NULL DEFAULT 1",
        "sync_mode": "BOOLEAN NOT NULL DEFAULT 0",
        "notify_at": "DATETIME",
        "dispatch_at": "DATETIME",
        "deferred_to": "DATETIME",
        "try_base_commit": "VARCHAR(50)",
        "use_worktree": "BOOLEAN NOT NULL DEFAULT 1",
        "use_tmux": "BOOLEAN NOT NULL DEFAULT 0",
        "note": "TEXT",
    })

    # Backfill title from prompt, project_name from project
    conn.execute(text(
        "UPDATE tasks SET title = COALESCE(SUBSTR(prompt, 1, 300), '') "
        "WHERE title = '' AND prompt IS NOT NULL"
    ))
    conn.execute(text(
        "UPDATE tasks SET project_name = project "
        "WHERE project_name IS NULL AND project IN (SELECT name FROM projects)"
    ))
    # Migrate COMPLETED → COMPLETE
    conn.execute(text(
        "UPDATE tasks SET status = 'COMPLETE' WHERE status = 'COMPLETED'"
    ))
    conn.commit()

    # scheduled_at became notify_at + dispatch_at
    if "scheduled_at" in _table_columns(conn, "tasks"):
        # Data migration: INBOX → notify_at, PLANNING+project → dispatch_at
        conn.execute(text(
            "UPDATE tasks SET notify_at = scheduled_at "
            "WHERE scheduled_at IS NOT NULL AND status = 'INBOX'"
        ))
        conn.execute(text(
            "UPDATE tasks SET dispatch_at = scheduled_at "
            "WHERE scheduled_at IS NOT NULL AND status = 'PLANNING' "
            "AND project_name IS NOT NULL AND project_name != ''"
        ))
        conn.execute(text(
            "UPDATE tasks SET notify_at = scheduled_at "
            "WHERE scheduled_at IS NOT NULL AND status = 'PLANNING' "
            "AND (project_name IS NULL OR project_name = '')"
        ))
        conn.commit()
        conn.execute(text("ALTER TABLE tasks DROP COLUMN scheduled_at"))
        conn.commit()


def _migrate_messages(conn) -> None:
    added = _add_columns(conn, "messages", {
        "scheduled_at": "DATETIME",
        "source": "VARCHAR(20)",
        "metadata": "TEXT",
        "jsonl_uuid": "VARCHAR(50)",
        "delivered_at": "DATETIME",
        "dispatch_seq": "INTEGER",
        "tool_use_id": "VARCHAR(100)",
        "session_seq": "INTEGER",
    })
    for column, index in {
        "jsonl_uuid": "ix_messages_jsonl_uuid ON messages(jsonl_uuid)",
        "tool_use_id": "ix_messages_tool_use_id ON messages(agent_id, tool_use_id)",
        "session_seq": "ix_messages_agent_session_seq ON messages(agent_id, session_seq)",
    }.items():
        if column in added:
            conn.execute(text(f"CREATE INDEX IF NOT EXISTS {index} WHERE {column} IS NOT NULL"))
    conn.commit()

    # NOTE: deleted blind delivered_at backfill (was here, removed
    # 2026-04-30). It used to UPDATE messages SET delivered_at =
    # created_at WHERE delivered_at IS NULL AND status != 'PENDING'
    # on every startup, fabricating "delivered" timestamps for messages
    # that sync_engine had not yet confirmed via JSONL. Combined with
    # main._migrate_pre_sent_legacy's SENT→COMPLETED branch it produced
    # 12 ghost-delivered messages over an 8-day window. Verified zero
    # call rate via GHOST_PROBE telemetry across 52 restarts before
    # deletion. delivered_at is now exclusively written by sync_engine
    # (the original design intent).

    # One-shot data migration: rename legacy MessageStatus.QUEUED to SENT.
    # The QUEUED enum was renamed to SENT to match its actual semantic of
    # "sent via tmux send-keys, awaiting JSONL delivery confirmation".
    # Idempotent: a clean DB makes this a no-op.
    conn.execute(text(
        "UPDATE messages SET status='SENT' WHERE status='QUEUED'"
    ))

    # One-shot cleanup: legacy PENDING / TIMEOUT MessageStatus values were
    # removed from the enum (PENDING was never written under the Phase 2
    # pre_sent architecture; TIMEOUT was dead code with no writers).
    # Existing rows must be reconciled before SQLAlchemy enum loading.
    # PENDING rows: if delivered_at set → COMPLETED (was actually delivered);
    # otherwise delete (legacy stale, user can re-send).
    conn.execute(text(
        "UPDATE messages SET status='COMPLETED', "
        "completed_at=COALESCE(completed_at, delivered_at) "
        "WHERE status='PENDING' AND delivered_at IS NOT NULL"
    ))
    conn.execute(text(
        "DELETE FROM messages WHERE status='PENDING'"
    ))
    # TIMEOUT rows: collapse to FAILED (semantic equivalent — task didn't
    # complete successfully).
    conn.execute(text(
        "UPDATE messages SET status='FAILED' WHERE status='TIMEOUT'"
    ))
    conn.commit()

    # The two fixes below read every message, so they only run until the
    # unique index is in place. With it there can be no duplicates.
    _uq_sql = ("CREATE UNIQUE INDEX uq_messages_agent_jsonl_uuid "
               "ON messages(agent_id, jsonl_uuid) WHERE jsonl_uuid IS NOT NULL")
    _uq_now = conn.execute(text(
        "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = 'uq_messages_agent_jsonl_uuid'"
    )).scalar()
    _uq_missing = " ".join((_uq_now or "").split()) != _uq_sql

    # --- Fix 5: Deduplicate existing rows with same (agent_id, jsonl_uuid) ---
    # Keep the best row per group: prefer non-null metadata, longer content,
    # later timestamps, smaller id as tie-breaker.
    if _uq_missing:
        conn.execute(text("""
            DELETE FROM messages WHERE id IN (
                SELECT id FROM (
                    SELECT id,
                        ROW_NUMBER() OVER (
                            PARTITION BY agent_id, jsonl_uuid
                            ORDER BY
                                CASE WHEN metadata IS NOT NULL THEN 0 ELSE 1 END,
                                LENGTH(content) DESC,
                                completed_at DESC NULLS LAST,
                                delivered_at DESC NULLS LAST,
                                id ASC
                        ) AS rn
                    FROM messages
                    WHERE jsonl_uuid IS NOT NULL
                ) ranked WHERE rn > 1
            )
        """))
        conn.commit()

    # Clean up any remaining hook-* UUID messages (legacy from when
    # hooks created messages directly)
    conn.execute(text("""
        DELETE FROM messages WHERE jsonl_uuid LIKE 'hook-%'
    """))
    conn.commit()

    # --- Fix 2: Unique partial index on (agent_id, jsonl_uuid) ---
    # Prevents duplicate message rows even if application-level dedup fails.
    # Drop the old index (with hook-% exclusion) and create a simpler one.
    if _uq_missing:
        conn.execute(text("DROP INDEX IF EXISTS uq_messages_agent_jsonl_uuid"))
        conn.execute(text(_uq_sql))
        conn.commit()

    if _add_columns(conn, "messages", {"kind": "VARCHAR(20)"}):
        # One-time: clear legacy cli messages so sync reimports them
        # with fine-grained kind values. JSONL is source of truth.
        cleared = conn.execute(text("DELETE FROM messages WHERE source = 'cli'")).rowcount
        conn.commit()
        logger.info("migration: cleared %d legacy cli messages for fine-grained reimport", cleared)

    # --- Drop legacy tool_activities table (replaced by Message pipeline) ---
    conn.execute(text("DROP TABLE IF EXISTS tool_activities"))
    conn.commit()

    # --- Backfill tool_use_id from metadata JSON ---
    try:
        _unfilled_tid = conn.execute(text(
            "SELECT COUNT(*) FROM messages "
            "WHERE tool_use_id IS NULL AND metadata IS NOT NULL "
            "AND metadata LIKE '%tool_use_id%'"
        )).scalar()
        if _unfilled_tid:
            conn.execute(text("""
                UPDATE messages
                SET tool_use_id = json_extract(metadata, '$.interactive[0].tool_use_id')
                WHERE tool_use_id IS NULL
                  AND metadata IS NOT NULL
                  AND json_extract(metadata, '$.interactive[0].tool_use_id') IS NOT NULL
            """))
            conn.commit()
            logger.info("Backfilled tool_use_id for %d messages", _unfilled_tid)
    except OperationalError as e:
        logger.warning("Could not backfill tool_use_id (JSON1 unavailable?): %s", e)

    # --- Backfill session_seq from existing ordering ---
    # New messages of the web UI have none, so this runs at every start:
    # only number the agents that have such messages.
    _unfilled_seq = conn.execute(text(
        "SELECT COUNT(*) FROM messages WHERE session_seq IS NULL"
    )).scalar()
    if _unfilled_seq:
        # Not as UPDATE ... FROM, which SQLite before 3.33 doesn't know.
        _numbers = conn.execute(text("""
            SELECT ROW_NUMBER() OVER (
                       PARTITION BY agent_id
                       ORDER BY COALESCE(delivered_at, '9999-12-31'), created_at
                   ) - 1 AS seq, id
            FROM messages
            WHERE agent_id IN (SELECT agent_id FROM messages WHERE session_seq IS NULL)
        """)).fetchall()
        conn.execute(text("UPDATE messages SET session_seq = :seq WHERE id = :id"),
                     [{"seq": seq, "id": id_} for seq, id_ in _numbers])
        conn.commit()
        logger.info("Backfilled session_seq for %d messages", _unfilled_seq)

    if _add_columns(conn, "messages", {"display_seq": "INTEGER"}):
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_messages_display_seq "
            "ON messages(agent_id, display_seq)"
        ))
        # Backfill: assign display_seq from row number ordered by created_at
        conn.execute(text("""
            UPDATE messages SET display_seq = sub.rn
            FROM (
                SELECT id,
                       ROW_NUMBER() OVER (
                           PARTITION BY agent_id
                           ORDER BY created_at ASC
                       ) AS rn
                FROM messages
            ) sub
            WHERE messages.id = sub.id
        """))
        conn.commit()


def _migrate_progress_insights(conn) -> None:
    _add_columns(conn, "progress_insights", {
        "agent_id": "VARCHAR(12) REFERENCES agents(id) ON DELETE SET NULL",
    })
    conn.execute(text(
        "CREATE INDEX IF NOT EXISTS ix_progress_project_date "
        "ON progress_insights(project, date)"
    ))
    conn.commit()

    # --- progress_insights FTS5 ---
    tables = [r[0] for r in conn.execute(text(
        "SELECT name FROM sqlite_master WHERE type='table'"
    )).fetchall()]
    if "progress_insights_fts" not in tables:
        conn.execute(text(
            "CREATE VIRTUAL TABLE IF NOT EXISTS progress_insights_fts "
            "USING fts5(content, content_rowid='id', tokenize='porter unicode61')"
        ))
        # Backfill existing rows if the table was just created
        conn.execute(text(
            "INSERT INTO progress_insights_fts(rowid, content) "
            "SELECT id, content FROM progress_insights"
        ))
        conn.commit()


def _migrate_attention_jobs(conn) -> None:
    # Rows written by the first build had no notification cooldown.
    _add_columns(conn, "attention_jobs", {"min_interval_seconds": "INTEGER"})
    # Backfill existing condition-driven jobs, which are the ones that
    # could spam. 300s matches DEFAULT_SIGNAL_COOLDOWN_SECONDS.
    conn.execute(text(
        "UPDATE attention_jobs SET min_interval_seconds = 300 "
        "WHERE trigger_type = 'signal' AND min_interval_seconds IS NULL"
    ))
    conn.commit()


def _migrate_push_subscriptions(conn) -> None:
    _add_columns(conn, "push_subscriptions", {"last_ack_at": "DATETIME"})

    # --- Per-device notification switches on push_subscriptions ---
    # The bell used to flip global SystemConfig flags for every device.
    # Seed existing rows from those flags (stored "0"/"1", missing =
    # enabled) so a device muted through the old switch stays muted.
    # ALTER + seed run in one explicit transaction: pysqlite autocommits
    # bare DDL, so a failed seed (SQLITE_BUSY, kill) would otherwise
    # leave the column at DEFAULT 1 and the next startup skip seeding.
    push_cols = _table_columns(conn, "push_subscriptions")
    for col, key in (("agents_enabled", "notifications_agents_enabled"),
                     ("tasks_enabled", "notifications_tasks_enabled")):
        if col not in push_cols:
            conn.commit()  # end the implicit read txn before BEGIN
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            try:
                conn.execute(text(
                    f"ALTER TABLE push_subscriptions ADD COLUMN {col} "
                    "BOOLEAN NOT NULL DEFAULT 1"
                ))
                row = conn.execute(text(
                    "SELECT value FROM system_config WHERE key = :k"
                ), {"k": key}).first()
                enabled = row is None or row[0] != "0"
                conn.execute(text(
                    f"UPDATE push_subscriptions SET {col} = :v"
                ), {"v": 1 if enabled else 0})
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
            logger.info("migration: push_subscriptions.%s seeded from %s=%s",
                        col, key, enabled)

    if "device_id" in _add_columns(conn, "push_subscriptions", {
        "device_label": "VARCHAR(60)",
        "last_seen_at": "DATETIME",
        "unacked_sends": "INTEGER NOT NULL DEFAULT 0",
        "device_id": "VARCHAR(64)",
    }):
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_push_subscriptions_device_id "
            "ON push_subscriptions (device_id)"
        ))
        conn.commit()


def _migrate_cc_sessions(conn) -> None:
    # Anthropic charges 1h ephemeral cache writes at 2× input vs 1.25×
    # for 5m. JSONL exposes the split via cache_creation.ephemeral_*_input_tokens.
    _add_columns(conn, "cc_sessions", {
        "total_cache_creation_5m_tokens": "INTEGER NOT NULL DEFAULT 0",
        "total_cache_creation_1h_tokens": "INTEGER NOT NULL DEFAULT 0",
    })


def _migrate_probes(conn) -> None:
    # Probe responses now notify via the standard agent stop hook (message
    # channel, respects per-agent mute and per-device switches) instead of
    # the dedicated probe channel that bypassed all gates.
    _drop_columns(conn, "probes", "notify_user")

    # --- Auto-expire probes when their target agent transitions to
    # STOPPED or ERROR.
    #
    # A probe to a stopped agent has no useful path (Claude isn't running,
    # tmux send-keys is a no-op, no stop hook to fire notify). Tying probe
    # lifecycle to agent liveness via SQL trigger covers ALL paths that
    # set agent.status — application code (5+ sites) doesn't need to know
    # about probes at all.
    #
    # Drop-and-recreate is idempotent and lets us evolve the trigger body
    # without a separate migration.
    conn.execute(text("DROP TRIGGER IF EXISTS expire_probes_on_agent_stop"))
    conn.execute(text("""
        CREATE TRIGGER expire_probes_on_agent_stop
        AFTER UPDATE OF status ON agents
        WHEN NEW.status IN ('STOPPED', 'ERROR')
         AND OLD.status NOT IN ('STOPPED', 'ERROR')
        BEGIN
            UPDATE probes
            SET expires_at = datetime('now')
            WHERE agent_id = NEW.id
              AND fired_at IS NULL
              AND expires_at > datetime('now');
        END
    """))
    conn.commit()


def init_db():
    """Create all tables if they don't exist, and run lightweight migrations."""
    from models import Base
    Base.metadata.create_all(bind=engine)

    # Lightweight migrations for existing databases. Within a table the order
    # matters: a step may read what an earlier one added.
    with engine.connect() as conn:
        _migrate_projects(conn)
        _migrate_agents(conn)
        _migrate_tasks(conn)
        _migrate_messages(conn)
        _migrate_progress_insights(conn)
        _migrate_attention_jobs(conn)
        _migrate_push_subscriptions(conn)
        _migrate_cc_sessions(conn)
        _migrate_probes(conn)

    # Ensure jwt_secret exists in SystemConfig
    from auth import get_jwt_secret
    db = SessionLocal()
    try:
        get_jwt_secret(db)
    finally:
        db.close()
