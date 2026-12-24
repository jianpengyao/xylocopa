# A map of the code

For people who want to change something. It tells you what you can't see from the code itself.

Every agent is a normal Claude Code session in tmux. A FastAPI server in `orchestrator/` starts these sessions, reads what they write and keeps track of it in SQLite. The React app in `frontend/` shows it. You can still open a session yourself with `tmux attach`.

The app was called Xylocopa before, and AgentHive before that. `brand.json` has the name of today and the old ones, which the app still understands in old chats and logins. Code that has to know an old name takes it from there, through `brand.py` or `lib/brand.js`.

## From Claude Code to your phone

```
Claude Code in tmux
   |  writes
~/.claude/projects/<project>/<session>.jsonl     the transcript
   |  sync_engine.py
data/orchestrator.db                             the table "messages"
   |  display_writer.py
data/display/<agent id>.jsonl                    the display file
   |  /api/agents/<id>/display/sent
the chat page
```

**The transcript** belongs to Claude Code. Don't write into one that's in use. A hook tells the server that something happened, and `sync_import_new_turns` picks up what is new. It also looks every five minutes, in case a hook got lost. `sync_full_scan` compares everything after a restart or after Claude Code has shortened a chat. It cleans up, but it never adds messages.

**The display file** has one line per message. If an id comes twice, the later line counts, and `_deleted` takes a message away. The page loads the last 50 KB first and after that only what is new.

To read an old chat, take the display file or the tool `session_read`. The transcript is much bigger, because the output of every tool is in it.

**The end of a turn** is an entry in the transcript, `stop_hook_summary`. When it gets imported, the agent becomes idle and the next waiting message goes out. If you aren't looking at that chat, its unread count goes up, and you may get a notification.

## From your phone to Claude Code

1. `send_agent_message` puts your text into the display file as a waiting message. The database doesn't have it yet.
2. `dispatch_pending_message` takes the oldest one as soon as the agent has nothing to do. First it checks that Claude Code really runs in that tmux pane. Otherwise a shell would run your text as a command.
3. `_promote_pre_sent_to_sent` saves it in the database. Only then `send_tmux_message` types it, so nothing gets typed twice.
4. When the text turns up in the transcript, `_promote_or_create_user_msg` marks it as delivered.

## How the app hears about it

There are three ways, and none knows of the others. If something shows up late, or surprisingly fast, look at all three.

- **WebSocket.** `websocket.py` sends, `contexts/WebSocketContext.jsx` receives. For a chat it only says that something is new, and the page fetches it. `agent_update` has all that the lists need. `agent_created` only comes when a task starts. An agent that starts any other way shows up the next time the list asks.
- **Asking again.** The lists of agents and tasks ask every 5 seconds, the projects every 10. An open chat asks every 3 seconds as long as its agent runs, otherwise every 10. A page that nobody sees doesn't ask.
- **Its own reload.** After a tap, a page often changes its own state and loads that one thing again.

## Hooks

`_write_agent_hooks_config` writes these into the project's `.claude/settings.local.json` when an agent starts, and again when the server starts. The handlers are in `routers/hooks.py`.

| When | What it's for |
| --- | --- |
| `PreToolUse`, for Bash, Write and Edit | The script `hooks/pretooluse-safety.py` decides whether it may run |
| `PreToolUse`, for everything | Shows what the agent is doing. Makes the card if Auto is off, or if the agent has a question |
| `PermissionRequest` | Answers Claude Code's own question, or makes a card of it |
| `PostToolUse`, `PostToolUseFailure`, `SubagentStart`, `SubagentStop`, `PreCompact` | Show what the agent is doing |
| `PostCompact` | Reads the shortened chat again |
| `UserPromptSubmit` | The agent is working now |
| `Stop`, `StopFailure` | Wake the import, and the copy to Dropbox. The second one comes when an error ended the turn |
| `SessionEnd` | The agent stopped, or gets a new session after `/clear` or `/resume` |

One more, `SessionStart`, is in `~/.claude/settings.json` and starts `hooks/tidier-session-start.sh`. It runs for every Claude Code on the computer. That's how the app finds sessions you started yourself.

An agent with Auto off gets one on its command line (`claude_command`): `hooks/pretooluse-safety.py --approve` asks before each step, like the hook in the table, and both share one card. The one in the table gets no answer while the server restarts, and Claude Code would take that as a yes. The script asks again until the server is back.

## Safety

What it does for the user is in [safety.md](safety.md). The rules are at the top of these three files, the finer points in the comments further down:

- `hooks/pretooluse-safety.py` looks at a command before it runs. Exit code 2 stops it.
- `outside_changes.py` makes the card with Allow and Deny. Anything but a clear yes counts as no.
- `project_programs.py` asks before a repository may start programs of its own.

It catches accidents. It isn't a sandbox.

## Where things are

In `orchestrator/`:

| File | What it does |
| --- | --- |
| `main.py` | Starts everything, checks logins |
| `brand.py`, `config.py` | Names and default ports, settings from `.env` |
| `agent_dispatcher.py` | Starts and follows agents, sends messages, and has the loop that runs every 2 seconds |
| `sync_engine.py`, `jsonl_parser.py` | Read transcripts |
| `display_writer.py` | Writes display files |
| `routers/` | The API, one file per subject |
| `models.py`, `schemas.py`, `database.py` | Tables, what the API returns, migrations |
| `task_state.py`, `task_state_machine.py` | Which status a task can change to |
| `route_helpers.py` | tmux: names, and the one place that builds the `claude` command |
| `hook_auth.py`, `request_guard.py`, `auth.py` | Who may call the API |
| `permissions.py` | Cards that wait for an answer |
| `notify.py`, `push.py` | Notifications |
| `attention/` | Reminders, and other jobs that wait for a time or an event |
| `asset_index.py` | The Assets page |
| `updates.py`, `releases.py` | Look for new versions, and choose the moment. `tools/update.py` installs them, and `updater.py` starts it |
| `project_scaffolder.py` | Writes a project's `CLAUDE.md` and `PROGRESS.md` |
| `mcp_server.py` | [The tools for agents](agent-mcp-tools.md), a process of its own per session |
| `mcp_remote.py` | [The connector for Claude Duet](remote-mcp.md), off by default |
| `dropbox_sync/` | [The copy in Dropbox](dropbox-sync.md) |

In `frontend/src/`: `pages/`, `components/`, `contexts/` for what several pages share, `lib/api.js` for every call to the server, and `lib/themes.js`.

## What must not break

**Messages**

- What Claude says in a running chat comes in through `sync_engine.py` and nowhere else. A second way means double messages. Cards are the exception. `routers/hooks.py` and `webapp_present` add them directly. Subagents, and the old part of a session you take over, go through `_import_turns_as_messages_deduped`.
- Only `display_writer.py` writes display files. It writes the line first and notes it in the database afterwards. If that goes wrong, the line comes twice, which does no harm.
- A turn that was imported before must not count as news again. Otherwise old chats send notifications.
- A message from a new kind of sender needs its `source` in `_promote_or_create_user_msg`. Otherwise it appears twice.

**Finding the right session**

- Get a transcript with `_resolve_session_jsonl()`. `session_source_dir()` alone misses worktrees.
- A folder belongs to a project if `cwd == p or cwd.startswith(p + "/")`. Worktrees are below the project.
- An agent's tmux session is `td-` and the first 8 characters of its id. Don't use such a name for anything else. The app takes the session for its own and may close it.
- Xylocopa may run beside Tidier, in the same tmux server. Its sessions begin with `xy-`. Leave them alone, and everything else that isn't ours. `brand.OWN` says what is: the names of today, and those of Xylocopa once its data was moved here (`data/moved-from.json`).
- A hook finds its agent by the tmux pane, then by the session id. Don't trust the header `X-Agent-Id`. It leaks into other terminals.
- `/clear` and `/resume` give an agent a new session id. `_rotate_agent_session` handles that.

**Safety**

- Every way to start Claude Code in a project calls `require_allowed` before `_preflight_claude_project`. The second one says yes to Claude Code's questions in advance.
- If a hook takes too long, Claude Code runs the command. So the safety hook has to give up before that, with a no.
- Don't rely on Claude Code's own "ask". With `--dangerously-skip-permissions` it's ignored below `.claude`.
- Don't write into a project through a link that leads out of it. `link_out_of_project` checks that.

**Updates**

- `tools/update.py` installs the next version, so it's the old one that does the work. Try a change to it with two versions, one after the other.
- After a power cut in the middle it's the other way round: the new one's `tools/update.py` goes back with what the old one wrote into `.update/switch.json`. So that file may only get more entries. The same goes for `./run.sh kill`, `./run.sh restart update` and what `/api/health` says: one version asks the other.
- When a new version doesn't start, the one before goes on, maybe with the changed database. So a migration may add something, or take away what the version before didn't use any more. Nothing else.
- A release that turned out bad gets a new number. Some computers have the old one ready already, and others have refused it.
- `updater.mend()` stays the first thing in `main.py`. After a power cut in the middle of an update it goes back, also from a version that can't start.
- The new version loads once with a copy of the database before it takes over. Nothing may start when `main.py` is imported, only in `lifespan`.

**Database**

- Change a task's status with `TaskStateMachine.transition`, or ask `can_transition` first.
- SQLAlchemy keeps the name `metadata` for itself. In the code the column is `meta_json`.
- After a restart, the status in the database counts until the next hook. Don't guess it from how long something took.

If you fix a helper, look for everything that calls it. There is often more than one.
