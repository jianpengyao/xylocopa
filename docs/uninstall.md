# Keep a copy, or remove it

## Keep a copy

Four folders have everything:

- `~/xylocopa-main`: your tasks and settings, and the backups if you turned them on
- `~/.xylocopa`: files you attached in a chat without a project
- `~/.claude/projects`: your chats
- `~/xylocopa-projects`: your projects, with the files you attached in `.xylocopa/uploads`

Stop the app with `./run.sh stop` before you copy the first one.

## Remove it

Your projects and chats stay where they are. The list of tasks, the settings, the backups and the files in `~/.xylocopa` go for good. Copy the first two folders if you might want them back.

Stop your agents in the app first. They run in tmux and would go on without it.

```bash
pm2 delete xylocopa-backend xylocopa-frontend
pm2 delete xylocopa-remote-mcp   # only if you connected Claude Duet
pm2 save
rm -rf ~/xylocopa-main ~/.xylocopa
```

A few traces are left:

- In `~/.claude/settings.json`: a `SessionStart` hook, `skipDangerousModePermissionPrompt` and `cleanupPeriodDays`. Careful with the last one. Without it, Claude Code deletes old chats by itself again.
- In each project: the hooks in `.claude/settings.local.json`, the entry `xylocopa` in `.mcp.json`, and the folder `.xylocopa`.
- On Linux, if you had it start with the computer: `systemctl --user disable xylocopa-tmux.service`. If nothing else of yours runs in pm2, `pm2 unstartup` removes the rest.
- The certificate called "xylocopa" on your phone and your computers.
