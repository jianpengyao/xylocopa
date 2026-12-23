# Keep a copy, or remove it

## Keep a copy

Four folders have everything:

- `~/tidier`: your tasks and settings, and the backups if you [turned them on](safety.md#it-is-not-a-wall)
- `~/.tidier`: files you attached in a chat without a project
- `~/.claude/projects`: your chats
- `~/tidier-projects`: your projects, with the files you attached in `.tidier/uploads`

If you [came from Xylocopa](move.md), your projects are still in `~/xylocopa-projects`.

Stop the app with `./tidier stop` before you copy the first one.

## Remove it

Your projects and chats stay where they are. The list of tasks, the settings, the backups and the files in `~/.tidier` go for good. Copy the first two folders if you might want them back.

Stop your agents in the app first. They run in tmux and would go on without it.

```bash
~/tidier/tidier kill
pm2 save --force
rm -rf ~/tidier ~/.tidier
```

## What changed outside the folder

These things stay when the folder is gone. The setup made the first two, the app made the others.

- pm2, the program that keeps the app running. If nothing else of yours uses it: `npm uninstall -g pm2`. If the app started with the computer, run `pm2 unstartup` before that, with the command it shows you, and on Linux also `systemctl --user disable tidier-tmux.service` and `rm ~/.config/systemd/user/tidier-tmux.service`.
- The certificate called "tidier". On a Mac, delete it in Keychain Access. On Linux, run `sudo rm /usr/local/share/ca-certificates/tidier.crt` and `sudo update-ca-certificates --fresh`. And take it [off your phone](phone.md#2-open-it).
- In `~/.claude/settings.json`: a `SessionStart` hook, `skipDangerousModePermissionPrompt` and `cleanupPeriodDays`. Careful with the last one. Without it, Claude Code deletes old chats by itself again.
- In `~/.claude.json`: the mark that you trust your projects.
- In each project: the hooks in `.claude/settings.local.json`, the entry `tidier` in `.mcp.json`, the line `working_logs/` in `.gitignore`, and the folders `working_logs` and `.tidier`. Also `PROGRESS.md`, and in `CLAUDE.md` everything above "Project-Specific Rules". If your own `CLAUDE.md` was long, its text is at the end of `README.md`.
- In a project where you merged a branch in the app, git now writes "Tidier" as the author of your commits. Run `git config --unset user.name` and `git config --unset user.email` there.
