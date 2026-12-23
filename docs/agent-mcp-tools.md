# What agents can do in the app

Your agents can use the app, too. Ask one to put three ideas into your Inbox, to start a task in another project, or to look up what was said in an old chat. You don't have to set anything up.

None of these tools can delete or stop anything. An agent still has a terminal, though, and [other rules](safety.md) apply there.

## All tools

**Tasks**

- `task_create`: puts a task into the Inbox, where it waits. Called twice, it makes two tasks.
- `task_dispatch`: starts a task, or a failed one again. If it lands back in the Inbox, `task_get` says why.
- `task_update`: changes the title, text, project, model, effort or priority
- `task_list`, `task_get`, `task_counts`: many tasks, one task, or just how many there are

**Projects**

- `project_list`, `project_get`: all projects, or one with its folder and numbers
- `project_create`: adds a folder as a project, and makes the folder if it's missing. It doesn't clone anything. An archived project becomes active again.
- `project_scaffold`: sets up `CLAUDE.md` and `PROGRESS.md`, as `project_create` does, too. If you wrote a `CLAUDE.md` yourself, your text moves below "Project-Specific Rules", or into `README.md` if it has more than 40 lines.
- `project_regenerate_claude_md`: writes `CLAUDE.md` again. Only the part "Project-Specific Rules" is kept, in `README.md` if it's long.

**Agents and chats**

- `agent_list`, `agent_get`: who is working, and on what
- `session_list`: the latest chats
- `session_read`, `session_tail`: a chat, or only its end. The id of the agent works, too. They read what the app shows, which is much shorter than Claude Code's own file.

**Wake me up later**

A probe is a web address that works once. When a script calls it (with POST), the agent gets the message it wrote for itself. That's handy at the end of a long build.

- `probe_create`: makes one. It lasts a day, or up to a week if you say so. An agent can have ten.
- `probe_list`, `probe_get`: the open ones, or one of them
- `probe_update`: changes how long it lasts. A time in the past cancels it.

It only works on the same computer, unless `TIDIER_PUBLIC_URL` is set.

**Pages in the chat**

- `webapp_present`: a card that opens an `.html` file from the project, a server on this computer, or a web address. A page with a login only works as a web address.
- `webapp_list`: the pages a project already has

A server is stopped together with the agent that showed it last. So every agent starts its own, on a free port.

**The rest**

- `system_health`: can the database be read, and what is in it
- `dropbox_get`: when it last sent files, and what went wrong
- `dropbox_count`: how much a project would send. It sends nothing.

`list_sessions`, `read_session`, `create_task`, `update_task`, `dispatch_task` and `list_tasks` are old names that still work.

## Good to know

- An agent only knows the tools that were there when it started.
- Pictures and videos have to be in the project's folder. The app can't show files from `/tmp`. In a git worktree, give the whole path.
- Stopping, archiving and restarting only work in the app. That's on purpose.

The code is in `orchestrator/mcp_server.py`. To test it, run `../.venv/bin/python test_mcp_tools.py` in `orchestrator/`.
