# Architecture

A contributor's map of the Xylocopa codebase. The goal is not to re-document
what the code already says, it's to surface the non-obvious invariants that
you need to know before making changes.

## Overview

Xylocopa is a web UI that orchestrates Claude Code processes running inside
tmux sessions. A FastAPI backend (`orchestrator/`) tracks agent state in
SQLite, wires hooks into each agent's `settings.local.json`, and serves a
React frontend (`frontend/`). Agents run in isolated git worktrees. Users
interact through the web UI; `tmux attach` still works in parallel on the
same session.

**Tech stack:** Python 3.11+ (FastAPI, SQLAlchemy), React 19 (Vite, TanStack
Query, Tailwind), SQLite, tmux.

## Backend layout (`orchestrator/`)

| File | Role |
|---|---|
| `main.py` | FastAPI entrypoint + lifespan (startup/shutdown, background tasks) |
| `agent_dispatcher.py` | Per-agent lifecycle: spawn tmux, sync loop, notifications, queued messages |
| `sync_engine.py` | JSONL → DB message sync (pointer-based, incremental) |
| `display_writer.py` | DB → per-agent display JSONL (what the frontend actually reads) |
| `routers/` | FastAPI routers, `agents.py`, `hooks.py`, `projects.py`, `tasks.py`, … |
| `hooks/pretooluse-safety.py` | Local safety hook, blocks deletions outside the work area, `git push --force`, `DROP TABLE`, etc., or has the user decide |
| `hooks/shell_parse.py` | Reads a command line for that hook: which commands run, with which arguments, in which directory |
| `outside_changes.py` | Cards about what an agent does outside its own work: commands that need the user's consent, edits in `XY_SAFETY_ASK_DIRS` |
| `project_programs.py` | Launch check: lists the programs that a project's own files start, and refuses until the user has allowed them |
| `hooks/session-start.sh` | Global SessionStart hook installed into `~/.claude/settings.json` |
| `models.py` | SQLAlchemy ORM (Agent, Message, Project, Task, …) |
| `schemas.py` | Pydantic request/response models |
| `permissions.py` | In-memory permission manager: requests of supervised (non-Auto) agents and of the safety hook |
| `notify.py` / `push.py` | Web Push (VAPID) notifications |
| `mcp_server.py` | MCP server exposing cross-session reference tool |
| `mcp_remote.py` | Optional process of its own: some of those tools as a connector for Claude Duet and claude.ai ([remote-mcp.md](remote-mcp.md)) |
| `card_text.py` | The cards of a chat as text, for the MCP tools |
| `routers/remote_mcp.py` | Setup of `mcp_remote.py` from the web UI: writes its settings to `.env`, starts and stops only that process, creates its token |
| `claude_call.py` | One-off questions through `claude -p` (summaries, insights, CLAUDE.md refresh, the assistant): without the user's tools, MCP servers, skills and hooks, but with the login from their settings |
| `routers/bookmarks.py` | Bookmarked-message CRUD; spawns an `OPENAI_QUICK_MODEL` summary + emoji per bookmark and caches media refs from ±2 neighboring turns |

## Message sync pipeline

Content flows through **four distinct layers**. Understanding this pipeline
is the single most important thing before touching anything in
`sync_engine.py`, `display_writer.py`, or `routers/hooks.py`.

```
┌──────────┐   hook calls     ┌────────────┐   flush_agent    ┌──────────────┐   HTTP fetch    ┌─────────┐
│  JSONL   │───wake_sync─────▶│     DB     │─────────────────▶│ display file │────────────────▶│  WebUI  │
│ (source) │                  │ (messages) │                  │ (per-agent)  │                 │         │
└──────────┘                  └────────────┘                  └──────────────┘                 └─────────┘
 ~/.claude/projects/           SQLite                           data/display/                    AgentChatPage
  <proj>/<session>.jsonl                                        {agent_id}.jsonl
```

### Layer 1, JSONL (source of truth)

Claude Code writes a session log at
`~/.claude/projects/<project>/<session>.jsonl`. **Never edit this directly.**
For worktree sessions, always use
`AgentDispatcher._resolve_session_jsonl()` (`agent_dispatcher.py:915`), bare
`session_source_dir()` misses worktree-specific paths.

### Layer 2, DB (parsed messages)

`orchestrator/sync_engine.py` imports JSONL turns into the DB **incrementally**,
tracking position with `Agent.last_turn_count`. Three public entry points:

- **`sync_import_new_turns`** (line 396), the **sole** JSONL→message creation
  path. Produces USER / AGENT / SYSTEM messages via internal helpers
  `_promote_or_create_user_msg`, `_create_agent_msg`, `_create_system_msg`.
- **`sync_full_scan`** (line 677), **read-only** audit. Never creates or
  updates regular messages; only deletes orphaned messages on compact.
- **`trigger_sync`** (line 829), public wake-up that calls
  `AgentDispatcher.wake_sync(agent_id)`.

> **Exception to the "sole path" rule:** permission request/grant cards at
> `routers/hooks.py:708–722` and `908–922` create `Message(role=AGENT)`
> directly. These are synthetic UI widgets, not JSONL-sourced content, and
> are flushed immediately after insertion. **Don't extend this pattern for
> regular content, if it came from Claude, it goes through `sync_engine`.**

### Layer 3, display file (frontend-readable)

`orchestrator/display_writer.py` writes per-agent JSONL files to
`data/display/{agent_id}.jsonl`. Append-only, ordered by
`Message.display_seq`. **The file write happens before the DB commit**: if
the DB fails, `display_seq` stays NULL and the next flush retries (frontend
deduplicates by message id). Public API:

- `flush_agent` (line 162), append undisplayed messages
- `update_last` (line 249), append replacement line for streaming updates
  (dedup via `_replace`)
- `rebuild_agent` (line 286), reset `display_seq`, truncate, re-flush all
  (used after compact)
- `delete_agent` (line 319), remove the file

### Layer 4, WebUI

`GET /api/agents/{agent_id}/display` (`routers/agents.py:2379`) streams the
display file with `offset` / `tailBytes` params for incremental fetch. The
frontend `fetchDisplay(agentId, ...)` (`frontend/src/lib/api.js:290`) is
called from `AgentChatPage.jsx` for initial load and refresh. WebSocket is
used for **signaling only** ("something changed for agent X"); chat content
is always re-fetched from the display file, **never pushed as WS payload**.

### Sync pipeline invariants (critical)

1. **`wake_sync` is the single content-sync entry point.** All hooks funnel
   through `AgentDispatcher.wake_sync(agent_id)` (`agent_dispatcher.py:2452`),
   which wakes the per-agent sync loop (or restarts it via
   `_ensure_sync_running` if it died). Hook handlers never create JSONL-sourced
   messages directly. Hooks themselves only `wake_sync`, never write status
   directly.
2. **Incremental, pointer-based — and the pointer is persisted.**
   `Agent.last_turn_count` tracks where the sync left off and is written back
   to the DB after each tick, so an orchestrator restart resumes from the last
   synced turn instead of replaying full session history. Only
   compact/clear/new-conversation events trigger `sync_full_scan`, which
   resets the pointer. **On the initial / pointer-reset scan, `sync_engine`
   skips status inference and stop-hook / interrupt / rate-limit side effects**
   (otherwise replayed history would re-fire those signals).
3. **Display file is downstream of DB, and the frontend is downstream of the
   display file.** Don't short-circuit either edge. New message kinds need
   to flush through `display_writer` before they're visible in the UI.
4. **WebSocket is signal-only for chat content.** Seven chat-message events
   (`pre_sent_created`, `pre_sent_updated`, `message_sent`, `message_executed`,
   `message_delivered`, `message_update`, `metadata_update`) carry no payload —
   the frontend hears "something changed for agent X" and re-fetches the
   display file tail. Don't push message bodies as WS payloads.

## MCP server, cross-session reference

`orchestrator/mcp_server.py` runs as a stdio MCP server per-agent (spawned
via `.mcp.json`). It exposes the agent control plane — project, task,
session, agent, probe, webapp, and system tools; the full list and safety
model are in [agent-mcp-tools.md](agent-mcp-tools.md).

### Which layer does the MCP server read?

The MCP `read_session` tool reads **Layer 1 (raw JSONL)**: it locates the
Claude Code session file directly, parses turns via `jsonl_parser.py`, and
returns formatted markdown. It does **not** read the display file or DB.

### Reading chat history, which layer to use

External consumers (MCP tools, analysis scripts, other agents) that need
chat history should pick the right layer based on use case:

| Layer | Size | Access | Best for |
|---|---|---|---|
| **L3, display file** | ~6–12% of L1 | File read (`data/display/{agent_id}.jsonl`) | **Recommended default.** Complete, curated, self-contained. No DB access needed. Already stripped of thinking blocks and tool noise. |
| **L2, DB** | ~1–4% of L1 | SQLite query (`data/orchestrator.db`, table `messages`) | Structured queries, filter by role, time range, status. Smallest, but requires SQLite access. |
| **L1, JSONL** | 100% (baseline) | File read (`~/.claude/projects/<encoded>/<session>.jsonl`) | Full fidelity, includes thinking, tool I/O, raw API payloads. What `read_session` currently uses. Too large and noisy for most consumers. |
| **L4, WebUI** | last ~50 KB | HTTP (`/api/agents/{id}/display?tail_bytes=50000`) | Live UI only. Truncated by default, **do not use for complete history.** |

**Rule of thumb:** if you need the full conversation in a readable form,
**read the display file**: it's one self-contained JSONL file per agent,
typically 6–12% of the raw JSONL size, with role/timestamp/metadata on
every line. The WebUI endpoint tails the same file with a 50 KB byte
window; don't rely on it for completeness.

### Display file format

Each line in `data/display/{agent_id}.jsonl` is a JSON object:

```json
{"id": "...", "seq": 42, "role": "agent", "kind": "text", "content": "...",
 "source": "jsonl", "status": "completed", "metadata": {...},
 "created_at": "...", "completed_at": "...", "delivered_at": "..."}
```

Last-occurrence-wins by `id`, streaming updates and delivery-status
changes append replacement lines with `_replace: true`. Consumers should
dedup by `id` (keep last).

## Hooks

Each agent's `settings.local.json` is written by
`routers/agents.py:_write_agent_hooks_config` (line 160) on agent start.
Most hooks are HTTP calls into `routers/hooks.py`; one is a local script.

| Event | Type | Target | Purpose |
|---|---|---|---|
| `PreToolUse` (`Bash\|Write\|Edit`) | command | `hooks/pretooluse-safety.py` | Block destructive ops, or wait for the user's consent (24h timeout) |
| `PreToolUse` (all) | http | `/api/hooks/agent-tool-activity` | Broadcast tool activity → UI |
| `PreToolUse` (all) | http | `/api/hooks/agent-permission` | Supervised-mode permission gate (24h timeout) |
| `PostToolUse` / `PostToolUseFailure` | http | `/api/hooks/agent-tool-activity` | Tool completion / failure |
| `SubagentStart` / `SubagentStop` | http | `/api/hooks/agent-tool-activity` | Subagent lifecycle |
| `Notification` (`permission_prompt`) | http | `/api/hooks/agent-tool-activity` | Native CC permission prompts |
| `PreCompact` / `PostCompact` | http | `/api/hooks/agent-tool-activity`, `/agent-post-compact` | Compact lifecycle, not of subagents (`agent_id` in the body) |
| `PermissionRequest` | http | `/api/hooks/agent-permission-request` | Answer native CC prompts: allow, or for a supervised agent a card unless the tool is safe or this call was allowed already (24h timeout) |
| `Stop` | http | `/api/hooks/agent-stop` | Wake sync loop at turn end |
| `SessionEnd` | http | `/api/hooks/agent-session-end` | Mark loop completed, wake sync |
| `UserPromptSubmit` | http | `/api/hooks/agent-user-prompt` | Mark queued message delivered |

**Global `SessionStart` hook** is separate: written to
`~/.claude/settings.json` (not project-level) by `_write_global_session_hook`
(`routers/agents.py:359`), installed during lifespan (`main.py:198`). Fires
for **every** Claude Code process on the host, that's how the orchestrator
discovers sessions it didn't spawn.

**`pretooluse-safety.py`** (local `command` hook, enforced even when an agent
runs with `--dangerously-skip-permissions`) blocks a call with exit code 2 and
the reason on stderr. The *work area* is the project (`CLAUDE_PROJECT_DIR`),
temp directories, and the directories in `XY_SAFETY_ALLOW_DIRS`, which it reads
from `.env` on every call. Blocked:

- `rm -r`, `rm -rf`, `find -delete` and a plain `rm` outside the work area or in
  `XY_SAFETY_ASK_DIRS`, unless the agent made all of it itself. In an
  `XY_SAFETY_ALLOW_DIRS` directory that also holds for the folders directly in
  it. A plain `rm` isn't checked on another machine outside the directories that
  `XY_SAFETY_ASK_DIRS` lists for it, or if its files come from a pipe or from a
  path whose beginning the command doesn't show (`ls | xargs rm`, `rm $f`)
- A command that deletes more than 10 GB of the project (or of another worktree
  of the same repository) which the agent didn't make itself
- Deleting the project itself, its `.git`, a `.claude/worktrees/` entry, or a
  path that starts with a variable whose value the command doesn't show
- `git push --force` / `-f` / `+ref`
- `git reset --hard`, `git checkout -- .` and `git restore .` if there are
  uncommitted changes, or commits that the target of the reset doesn't have. A
  reset inside `.claude/worktrees/` is always allowed
- `git clean -f`. This and the rule above don't hold in temp directories
- `DROP TABLE` / `TRUNCATE` (case-insensitive), unless only printed or searched,
  or text in a script for Python, Node or the like that shows no sign of a
  database
- `Write` / `Edit` outside the work area and `XY_SAFETY_ASK_DIRS`. Other
  worktrees of the same repository, its `working_logs/`, and Claude's plan and
  memory files are fine

An agent made something itself if it, or a folder around it, holds nothing that
was last changed before the session first mentioned it
(`CommandCheck.check_unsure`). What an agent finds, by `ls` or in a message, was
there before that.

- The mention comes from the transcripts of the session and its subagents: the
  first entry that has the path (`runs/run1`), or the names of the folder and of
  the two around it. For a folder directly in the project, or in a folder directly
  in a home folder, its name and that of the folder around it are enough. Only
  whole names count: `run10` doesn't mention `run1`
- The dates come from one read-only `find` script. On another machine it runs
  through the agent's own ssh arguments, which takes a second or two. If the
  look fails or takes longer than a minute, the user decides
- It goes by the time of the last change, because NFS has no creation times and
  `chmod -R` renews the ctime. Where the file system has one, the folder itself
  must be new as well: `Edit` replaces files, so a skill whose only file was
  edited would look new otherwise
- So files unpacked with their old dates aren't the agent's, while a single file
  that it edited and what others put into its folder later are

In the project the size decides first (`_large`), as nearly every delete there is
small: all deletes of the command are added up from what is on the disk at that
moment, which stops at 10 GB. For `find` with `-delete` or `-exec rm` the hook
runs the same `find` with its actions replaced by `-print0`. Where a path has a
variable, everything counts that it could stand for, and what takes longer than a
minute counts as large.

It parses the command line (`shell_parse.py`) rather than matching its text, and
follows `cd`, variables, links, `bash -c`, `ssh`, `xargs` and `find -exec`. It
expects that things go wrong: in `cd a && make; rm -rf *` there may be no `a`,
and in `make && D=/x; rm -rf $D/*` D may not be set. Script files and other
languages aren't read, so it prevents accidents, not intent.

Everything else runs without a question. The user decides, on a card in the
agent's chat, about each command with a comment `# ask user: <reason>`, whatever
it does. The comment holds for the commands below it, up to the next one, so a
single command is a whole cleanup, grouped by reason. Every command blocked
above can be asked for this way, except a forced push and the deletion of whole
places: the project, its `.git`, other worktrees, home, temp, a directory from
the settings. Agents learn about it from the message of a blocked call and from
the instructions of the MCP server.

The script posts the call to `/api/hooks/agent-outside-change`, which shows the
card with a short review (`outside_changes.py`) and answers when the user has. A
list of several deletions first goes back to the agent, once, with what was
measured (size, last change, doesn't exist), so that it checks each item again.
`PostToolUse` then writes the result into the card, unless the command goes on in
the background.

One answer is enough for a cleanup, also if it stops halfway: until everything is
gone, but at most for a day, the agent can run the same command again, or one that
only deletes some of the same paths (`_Allowed.covers`). Once a call has
deleted a path, whatever is made there later needs a new answer, as after `rm -rf x
&& mkdir x`. A call that ends with status 0 can have left something, if it was the
status of an `ls` after the `rm`. So Xylocopa looks when the folder that is there now
was made. One that was made earlier and moved there counts as left over. The agent
has to ask again for what may hit something else the next time, a `git reset --hard`
or a path with a variable in it, and after the user has interrupted it. A delete in a
container is only covered by the same command: nothing else says in which one. A
"Deny" takes back earlier answers for the same paths, unless that command does more
than delete them: the no may be about the rest. An agent without Auto always asks.

- Everything but `{"allow": true}` blocks the call: no answer, an error, a
  session that Xylocopa doesn't manage, a hook entry without `--ask`. While
  Xylocopa restarts, the script tries again for a minute; the card stays and
  its buttons work again
- Claude Code's own `"ask"` decision isn't used, because
  `--dangerously-skip-permissions` ignores it below every `.claude` folder
- When a hook reaches the `timeout` of its entry, Claude Code runs the call. The
  script ends ten minutes earlier

After a `Write` or `Edit` in `XY_SAFETY_ASK_DIRS`, `PostToolUse` puts the change
on a card without buttons, one for each agent and folder. It shows a diff from
the text before the agent's first edit to the current one. Of the listed
directories, project and temp directories around a path, the innermost decides
whether that applies. The card's data is kept in memory: after a restart the
next edit begins a new one.

## Programs that a project starts

Claude Code runs some programs from a repository as soon as a session starts:
MCP servers, hooks, commands in settings, plugins. Nobody sits at an agent's
terminal, so `_preflight_claude_project` (`routers/agents.py`) accepts Claude
Code's trust and MCP dialogs for the project in advance. Every launch path
therefore calls `require_allowed()` (`project_programs.py`) before it. **A new
launch path has to do the same.**

- The check reads the checkout, the folders above a worktree, and for a
  worktree launch the commit that `claude --worktree` will check out. Claude
  Code fetches that commit itself when the last fetch is a day old, so the
  check fetches first.
- Permission is per program: `projects.allowed_programs` holds a hash of each
  entry's place and content. Without it the launch fails with 409 and
  `detail.reason = "programs_not_allowed"`. `launch()` in `lib/api.js` then
  shows the list, posts the user's answer to
  `/api/projects/{name}/allow-programs`, and repeats the request.
- The task queue can't ask. It moves the task back to `INBOX` and puts the
  reason in `error_message`.

## Frontend layout (`frontend/src/`)

| Dir | Role |
|---|---|
| `pages/` | Route components (`AgentChatPage`, `ProjectDetailPage`, `NewPage`, `NewTaskPage`, …) |
| `components/` | Shared UI primitives |
| `components/cards/` | Interactive chat cards (plan review, permission request, inbox items) |
| `lib/api.js` | HTTP client. `fetchDisplay` reads the per-agent display JSONL |
| `lib/ws.js` | WebSocket client for agent-state signaling |

Data flow: WebSocket announces "agent X changed"; frontend re-fetches the
display file tail via `offset` / `tailBytes`. Chat content is never pushed
as WS payload.

## Key invariants & gotchas

Things that will bite you if you don't know them (all verified current
against the code as of writing):

1. **Worktree session resolution.** Always use
   `AgentDispatcher._resolve_session_jsonl()` (`agent_dispatcher.py:915`)
   bare `session_source_dir()` misses worktree session files. Grep for
   callers before changing its contract.

2. **tmux pane matching.** `xy-{agent_id[:8]}` is the canonical session
   name. Legacy `ah-{agent_id[:8]}` is still recognized for in-flight
   upgrade compatibility. Constants and matching logic at
   `route_helpers.py:196–210` (`TMUX_SESSION_PREFIX`,
   `TMUX_SESSION_LEGACY_PREFIX`, `tmux_session_candidates()`).

3. **CWD → project matching.** Use
   `cwd == proj or cwd.startswith(proj + "/")` (see
   `agent_dispatcher.py:1348, 1395` and `routers/hooks.py:1298`). Plain `==`
   misses worktree subdirectories.

4. **SQLAlchemy `metadata` is reserved.** If you need a column named
   `metadata`, use an alt Python attribute with an explicit column name.
   Example at `models.py:194`:
   `meta_json: Mapped[str | None] = mapped_column("metadata", Text, nullable=True)`.

5. **Queued message dispatch.** The dispatcher is **sync_engine**, not the
   stop hook itself. Pre-sent (queued/scheduled/cancelled) entries live in
   the per-agent display file as a separate in-memory index — there is no
   DB row until they are dispatched. Flow: user queues a message → entry
   appended to display file with `status: queued` (no `Message` row) →
   Claude's turn ends and writes a `stop_hook_summary` entry in JSONL →
   `sync_engine.py:609–639` detects it during the next sync tick → calls
   `AgentDispatcher.dispatch_pending_message()` → the pre-sent entry is
   promoted into a real `Message` row with `MessageStatus.SENT` and saved →
   `send_tmux_message()` pastes into the tmux pane. In this order, so that
   a crash in between can't send the text twice. → `UserPromptSubmit`
   hook (`routers/hooks.py:135`) flips it to `COMPLETED` /
   `delivered_at`. The stop hook's job is just to wake sync; detection,
   promotion, and dispatch live in `sync_engine` + `display_writer`.

   `MessageStatus`: `SENT` (was `QUEUED`) → `EXECUTING` → `COMPLETED` /
   `FAILED` / `CANCELLED`. `PENDING` and `TIMEOUT` were removed.

6. **When fixing a shared helper, grep ALL call sites.** Helpers like
   `_resolve_session_jsonl`, `tmux_session_candidates`, and `wake_sync`
   have many callers, a contract change silently breaks half the system.

7. **Don't name tmux sessions with the `xy-` or `ah-` prefix.**
   User-created tmux sessions with either prefix will be incorrectly claimed
   by the orchestrator's sync discovery.
