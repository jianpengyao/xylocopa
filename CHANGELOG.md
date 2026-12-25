# What changed

Newest first. The same notes are on the [releases page](https://github.com/jianpengyao/tidier/releases).

## [Unreleased]

## [1.1.3] - 2026-12-25

After you rename the folder of a project, everything is found again: files in old chats, drafts, reminders and links.

### Fixed

- A file in a chat is looked up by where it really is. Before, some files stayed missing after you renamed the folder of a project, and sometimes another file with the same name opened.
- A file that an agent mentions in two ways, like `plots/loss.png` and its whole path, is shown once.
- When you rename the folder of a project, everything goes along on all your devices: drafts, your own order of the projects, old links, reminders and the Git page. Agents still understand the former name.
- Files that you attached to a message or a task before a rename still reach the agent when you send it later.

## [1.1.2] - 2026-12-24

You can now rename a project while its agents work, and link Dropbox without a code again.

### Changed

- Rename a project at any time: double-tap its name. Its agents go on working, and the name can have spaces and any letters. The folder on your computer keeps its name, unless you tick **Rename the folder, too**.

### Fixed

- You can link your Dropbox with a tap again. Before, Dropbox refused it, and you had to copy a code.
- The name you gave a project stays after a restart. Before, it could turn back into the name of the folder.
- After you rename the folder of a project, its old chats still show their pictures, and tasks still find the files attached to them.

## [1.1.1] - 2026-12-24

This one is about large videos, and about chats that lag behind.

### Fixed

- A 4K video opens at once. Before, Tidier converted it first, which took more than a minute and 3 GB of memory. Now it converts only what your phone can't play, one video at a time and in 1080p.
- The thumbnails of many large videos no longer fill the memory.
- Chats keep up when other programs have taken all file watchers of your computer. Before, they could lag behind.

## [1.1.0] - 2026-12-24

Tidier now looks for new versions itself. You can install them from your phone, or let them install themselves.

### New

- Tidier tells you when there is a new version. The small **OK** at the top turns into **Update**. Tap it to see what's new, and to install it from your phone.
- **Automatic updates**, under Monitor & Settings: new versions install themselves while you're away and your agents rest. Off until you switch it on.
- If a new version doesn't work on your computer, the old one comes back by itself, with your chats.
- If you came from Xylocopa: `./tidier move projects` makes `~/xylocopa-projects` the folder `~/tidier-projects`. The old name stays as a link, and your agents go on.

### Changed

- `./tidier update` installs the newest release, and no longer what was written since then. It gets everything ready first, so the app is only gone for a moment. `./tidier update check` just looks.
- Once a day Tidier asks GitHub if there is a new version. `TIDIER_UPDATES=0` in `.env` stops that.

## [1.0.1] - 2026-12-24

Claude Code can install Tidier and look after it, and `./tidier check` says what doesn't work. If you have 1.0.0 and `./tidier update` stops with "Your local changes", run `git checkout -- frontend/package-lock.json` once and update again.

### New

- Claude Code can install Tidier for you, and look after it later. Run `claude plugin install tidier --marketplace jianpengyao/tidier`, then `claude "Install Tidier"`.
- `./tidier check` goes from the programs to your phone and says what doesn't work, and what to do.

### Changed

- What agents make for you opens in Tidier. They publish an artifact on claude.ai only when you ask for one.
- Without a keyboard, the setup takes your address and the folder of your projects from `TIDIER_ADDRESS` and `TIDIER_PROJECTS_DIR`, and doesn't touch the certificates of your system.

### Fixed

- `./tidier update` no longer stops when a newer npm has changed `frontend/package-lock.json`.
- Tidier starts if the folder of your projects has a space in its name.
- `./tidier startup` tells you when the Node.js it was made with is gone. Before, it said that all is well.

### Security

- Newer versions of the libraries, in the page and in the server, close known security holes. `./tidier update` brings them.

## [1.0.0] - 2026-12-24

Xylocopa is now called Tidier. It has its own folder, its own address and its own data, so both can run on one computer. `./upgrade.sh` in Xylocopa doesn't bring you here. Install Tidier beside it, look around, and [move over](docs/move.md) when you like it.

### New

- A new logo and new colors, light and dark. Orange is only for what needs you. The other themes are still there.
- `./tidier move` takes over what you have in Xylocopa. `check` only looks, `run` does it, and `back` undoes it.
- One command for the rest, too: `./tidier` with `start`, `stop`, `restart`, `status`, `logs`, `password`, `update` and `startup`.
- [A short guide](docs/getting-started.md), and a page about [what an agent may do](docs/safety.md).

### Changed

- "Agents" are called "Chats" now, "Insights" are "Lessons", and "Dispatch" is "Start". Many other texts are shorter and plainer.
- The app is on port 8439. The two ports behind it are 8440 and 8441.
- New projects are in `~/tidier-projects`. The settings in `.env` begin with `TIDIER_`, and the names of tmux sessions with `td-`.
- If you redo a task twice, the next agent knows about both rounds. Before, it only heard about the last one.
- The backups of what subagents wrote take no extra room. Each is a second name for the same file, and it stays when Claude Code deletes its own.
- With an OpenAI key, titles, hints and dictation use `gpt-6-luna` and `gpt-transcribe`, because OpenAI ends the models from before early in 2027. If `OPENAI_BASE_URL` leads to another server, name its models in `.env`, as `OPENAI_QUICK_MODEL` and `TRANSCRIBE_MODEL`.

### Fixed

- An agent with Auto off also waits for you while the app restarts. Before, a step that began in those seconds ran without a card.
- You can resume a chat right after Stop. Before, it could stop again a few seconds later.
- After `/compact` in a chat that is still short, your next message reaches the agent.
- A page that couldn't load something says so and has a button to try again. Before, it looked as if there was nothing.
- The app keeps answering while you delete a large project.
- Every button and field has a name for screen readers.
- The setup says at the start if Python is too old, and takes a newer one if there is one beside it.

### Security

- No other website can show the app in a frame and lead you to tap something in it.
- Web pages that your agents show you are kept away from more kinds of key files.

## [0.21.2] - 2026-12-23

Two security fixes, and one for notes on tasks that 0.21.1 hid. Updating is recommended for everybody, together with an update of Node.js; see the upgrade notes.

### Upgrade notes

- **Backend and frontend both change.** `./upgrade.sh` or `./run.sh restart` applies them. There is no database migration, and no dependency changes.
- **Update Node.js, too.** The page server runs on it and is open to your network. The Node.js releases of July to December 2026 fix faults with which another device can end such a server or, under certain conditions, read its memory. `node --version` should say 22.24.0, 24.24.0, 26.15.0 or newer. Restart Xylocopa afterwards from a new terminal, with `./run.sh restart`.
- **If you come from 0.21.0 or earlier**, read the upgrade notes of 0.21.1, too.

### Fixed

- **A note on a task that 0.21.0 kept only in the browser is shown again.** There, a tap beside the task card closed it without saving the note, and the next visit showed it again. 0.21.1 showed an empty field instead, and a tap into that field and out again deleted the note. (3d0e9ba9)

### Security

- **From the same network, without the password.**
  - A request with more than 1000 headers could still carry a second one to the addresses for the agents' hooks, which are meant for this computer only. The sender got no answer, and agents that Xylocopa started have a key of their own against this. (90183fe0)
  - Two addresses for the certificate could still hold up the server, for about a second per request or longer. (90183fe0)

## [0.21.1] - 2026-12-23

Security and bug fixes. Updating is recommended for everybody: this version closes gaps through which a repository that you open could overwrite your files, a web app that an agent shows could read keys in its project, and a device in the same network could hold up the server or reach addresses that are meant for this computer only. Many faults are fixed in which something got lost or happened twice: messages to agents, typed texts, tasks that started two agents, projects that were renamed or deleted. An agent no longer stays at EXECUTING after a usage limit or another error of the API. Long transcripts take less memory and time, and the backend no longer keeps a processor core busy where Dropbox isn't linked. The uninstall instructions of earlier versions had a command that deletes your projects; see the upgrade notes.

### Upgrade notes

- **Updating is recommended for everybody**, because of the faults under Security. Updating fixes them. You don't have to change a setting.
- **Backend and frontend both change.** `./upgrade.sh` or `./run.sh restart` applies them. There is no database migration, and no dependency changes. At the start, one more hook (`StopFailure`) goes into the `.claude/settings.local.json` of each project. Agents that are already running keep the old MCP tools until they are resumed or started again.
- **Coming from 0.21.0, `./upgrade.sh` now moves `origin` to the repository's current address** if it still has the former account name. From an older version, that happens at the next upgrade.
- **Don't use the uninstall instructions of an earlier version.** Their last command, `rm -rf ~/xylocopa-projects`, deletes the folder with your projects. It was marked as optional, but the text below it said that project code is untouched. The new `docs/uninstall.md` leaves the projects alone and says what is deleted for good.
- **You may get more notifications.**
  - A chat that is open in a window you are not using no longer keeps the push away from your phone.
  - Jobs of the assistant like "tell me when this agent is finished" never fired. Those that exist begin to, and do so again after later turns of the agent, until you pause or delete them.
- **Messages wait in more cases.**
  - A message that you send right after another one waits until Claude Code has taken the first, for at most 5 seconds. If the agent is at work then, it stays in the queue until the end of the turn.
  - Queued and scheduled messages are no longer deleted when an agent ends by itself, for example after a reboot. They are sent once you resume it, so remove those that you no longer want.
- **An edited text asks before it replaces a newer one.** This applies to tasks, `CLAUDE.md` and `PROGRESS.md`, if an agent or another device has changed the text while you were typing.
- **Web apps in the chat can't load files that usually hold passwords or keys**, such as `.env`, `.git` or `*.pem`. They get error 403. If an app needs a value from there, put it into another file.
- **If `CLAUDE.md`, `PROGRESS.md`, `README.md`, `.gitignore` or `.mcp.json` of a project is a link to a file outside the project, Xylocopa no longer writes to it**, also if you made the link yourself. To keep `CLAUDE.md` or `PROGRESS.md` up to date from the web UI, replace the link by a file.
- **The page stays on its port.** If another program has that port (`FRONTEND_PORT` in `.env`, 3000 by default), the page no longer moves to the next free one, but doesn't start. Free the port or set another one.
- **Telemetry is still on until you turn it off**, with the anonymous daily event that the README describes. What changes is that more ways to say no are understood; see Fixed.
- **Dropbox sync with "prune" on keeps more.** If a folder is empty or can't be read, the copies of its files stay in Dropbox. To delete them there, delete the folder, too, and not only what is in it.
- **If you use an OpenAI key: two of OpenAI's models end soon**, `gpt-4o-mini` on 2027-01-14 and `whisper-1` on 2027-02-26. Xylocopa still uses them by default. Before that, set `OPENAI_QUICK_MODEL` and `TRANSCRIBE_MODEL` in `.env`, and `TRIAGE_MODEL` and `VOICE_REFINE_MODEL` if you have set them. OpenAI names `gpt-6-luna` and `gpt-transcribe` as successors.
- **To go back**, run `git checkout v0.21.0 && ./run.sh restart`. The old version works with the same database, but it sets the priority of all tasks to 0 at every start, and it has the security faults again. To update later: `git checkout master && ./upgrade.sh`.

### Added

- **A restore keeps what it replaces.** The present database and `registry.yaml` are saved first, as a backup whose name ends in `_before_restore`. A backup is also checked before anything changes, and refused with the reason if its database is damaged or not one of Xylocopa. (7f098333)
- **Monitor & Settings shows a "Dispatcher" card if tasks, reminders and scheduled messages can't go out.** `/api/health` has the same in its field `dispatcher`, and says `degraded`. (34b29e6d)
- **All OpenAI models can be set in `.env`.** `TRANSCRIBE_MODEL` is new, and `OPENAI_QUICK_MODEL` now counts for titles, bookmark names, project hints and the clean-up of dictated text, too. (a828b3e5, 643030d2)

### Changed

- **A queued task that can't start goes back to the inbox with the reason**, on the card and as a push: if its project is archived or missing, or after three failed launches. Before, it was tried again every two seconds without end, or stayed in the queue, where five of them stopped all other tasks. (032f6f18)
- **Deleting or cancelling a task removes only the worktree that its own agent made.** It stays if it has uncommitted files, if other agents have worked in it, or if it is older than the task. Before, the worktree of that name and its branch were always removed by force. What still goes with it: files that git ignores, and commits that are only on the task's branch. (ff0555c9, c2e79bc0)
- **Merging and cleaning up on the Git page.** These buttons start an agent, which has new instructions.
  - **Clean** deletes only branches that are merged, and no longer those that it had to skip because of a conflict. It asks before it deletes a branch on a remote.
  - **Merge All** works with `main` or `master`. It keeps a worktree that has uncommitted files, an agent that isn't stopped, or ignored files that can't simply be made again.
  - Merging into another branch no longer switches the project folder to it while other agents work there.
  - (7f12b5e9, f74fb529)
- **Questions that Xylocopa asks Claude in the background**, for summaries, insights, **Refresh CLAUDE.md** and the assistant's chat, no longer send your tools, MCP servers, skills, plugins and hooks along, so they use fewer tokens. A prompt that you have scheduled with the assistant keeps them. (2ee8cec1)
- **Newer models for these questions.** Summaries are made by Opus 5.6 and the assistant's answers by Sonnet 5.6, unless `.env` names other models. If your account has no access to them, Opus 5 answers; that needs Claude Code 2.1.152 or newer. (19c66e47, 2ee8cec1)
- **The summary for the next agent after a redo also has what you decided on the way**, the state of the code, and which causes were only assumed. (48be2a5f)
- **Insights: "nothing to remember" is now an answer.** A conversation with only routine work showed "Failed, retry" before. With an OpenAI key, an agent now gets no insights if none of them fits its message. (524b02f7, 6a0b2e07)
- **The assistant says whether a job repeats.** A job for a limit, such as "when the context goes over 80 %", no longer notifies every few minutes while nothing changes; this applies to new jobs. The answer to a scheduled prompt is written for a notification: short, and without headings. (be7ba30c, 07033f96)
- **The dialog that deletes a project says what goes**: its agents, chats and tasks for good, the folder into the trash. Before, it said that agents remain in history. (0e0d2af6)
- **What agents are told.** A task prompt asks an agent to commit only its own changes, since others may work in the same folder. The descriptions of the MCP tools say what rewrites `CLAUDE.md`, and that web apps and files in a worktree need their absolute path. Claude Duet is told at every access level that can start tasks to do so only when you asked for it. The template of `PROGRESS.md` describes entries that Xylocopa can read; existing installs keep their own copy of it. (e433f278, af56b31f, 748d71fd, d61f9978, dd1e5a2a, bffae432, 85772127, c00aa212, fb75a0a9)

### Fixed

- **Messages to agents.**
  - A waiting message could be typed again and again if it could not be saved as sent. It is now typed once at most. (a72cbc8c)
  - If Claude Code had ended without a hook, a scheduled message could be typed into the shell that was left, which ran it as a command. (0d57aceb)
  - After a restart of tmux, a message could go to another agent. With several agents in a project, one that was at work could be taken for ended, and its task for done. (99f0a188, 44d4e7a6, 785e9ea1)
  - Waiting messages were deleted when the computer restarted or Claude Code crashed. (46457028)
  - At a usage limit, a message could be typed into Claude Code's menu and was lost. (ac9c82c4, 3232a450)
  - The second of two quick messages could land in the turn that had just begun. (2bb59659, 02924de8)
  - A message that didn't reach the server was gone after a reload, or showed up in the next chat, where Retry sent it to the wrong agent. It now stays in its chat until it is delivered or dismissed, and is never sent twice. (c50c7880, 554552aa)
  - **Send now** on a scheduled message did nothing if the agent was idle. The edit of a queued message was lost if the agent had taken the message meanwhile. A short message lost a semicolon at its end. (7d9ad659, a0ec7767, e8ddc8fa)
- **Tasks.**
  - Two taps on **Start**, or a tap while the queue picked up the task, started two agents for the same work. A task that was cancelled while it started got its agent all the same. (c80f63cc)
  - After a launch that counted as failed, Claude could go on working unseen, and starting the task again did the work twice. (dd530779)
  - If Xylocopa was restarted while an agent was starting, the agent said "starting" for ever. Its task now goes back to the inbox. (51edfe9a)
  - When the agent of an earlier try ended or was stopped, the task counted as done or failed, although a newer agent worked on it. (08295b0e, 61a1fe5c, b93a3966)
  - The first task of a new install stopped with an error, because its project has no git. Without git or a first commit, a task now runs in the project folder. (06f59c57)
  - Every restart set the priority of all tasks to 0. Priorities that are lost don't come back. (9ceb6e1c)
  - The inbox forgot the order in which you had dragged the tasks. Its **AI** button failed if one of the tasks had a reminder. (27eb079a, fcd63020, 6e5fc6c3)
  - With several tasks selected, **Delete** could also cancel one that had been started elsewhere. (b9d1f8cf)
- **The status of an agent.**
  - After a usage limit, an overload or a login error, an agent stayed EXECUTING until somebody interrupted it, and the chat didn't say why. The error now ends the turn and is shown. (ec3cf03c)
  - An agent could look idle while it worked, for example after a background task had ended, or when an old answer from the server arrived late. (ec3cf03c, 02924de8, b1120853)
- **The queue stopped until the next restart after ten errors in a row**, about 20 seconds of a full disk or a locked database: no task started, and no reminder or scheduled message went out. It now goes on by itself. It also no longer waits for a job in which the assistant asks Claude. (34b29e6d, 2439b748)
- **Memory and speed.**
  - Since 0.17.0, the backend used most of a processor core all the time if Dropbox wasn't linked or its sync was paused. (3e4396ce)
  - The backend read the whole transcript again for every new line. Looking again at a transcript of 93 MB took 729 ms and takes 0.7 ms now. The import of one with 1.3 GB needed about 1,100 MB of memory at its peak and needs about 200 MB now. (1a64e73a, 66c198d6)
  - The page, the hooks and approvals no longer stand still during a file search, a clone, a backup, a push or merge, or while tmux, `claude --version` or Anthropic's server doesn't answer. (b305a11f, c944e052, 50405132, 4c7bd3bc, 3bc38109, 12304578, 0874c289, e9587301)
  - A file search in a project with a link to a device could use up the memory. (b305a11f)
- **Chats.**
  - What you typed in the terminal while the agent was working never appeared in the chat. (f8382862)
  - After `/clear` or `/resume` in the terminal, the chat stood still for about 5 minutes, and in a worktree for good if Xylocopa had been restarted. (73613722, 3d729c2e)
  - The first compaction after a `/clear` removed the older messages from the search and from summaries. (f2ddae67)
  - One unusual entry in a transcript ended the sync of the chat for good. (a6817db8)
  - Messages of subagents could be missing after a restart or a compaction. The end of a longer text could be missing, too. (87c7ddd7, c73a96ce)
  - Going straight from one chat to another could take things along: an open stop dialog stopped the wrong agent, and dictated text ended up in the wrong chat. (ee34ba3e)
  - The message of a task could show twice, and slash commands sent from the page got no ticks. (2bd9d715, f156125c, 2954088f)
- **Question, plan and permission cards.** With several questions, the answer to the last one sent the card although others were open. A late tap on a card that was over pressed keys in the agent's terminal. A plan or question that you had answered in the terminal stayed open in the chat, and answered cards could stand in the wrong place or show the wrong choice. (4a21a87a, 7cd7ac3c, dbadd929, 23881665, c829aa89)
- **Texts that you typed.**
  - An old draft in the inbox could replace a newer description each time you opened the Tasks page. The editors of a task could write back old values and remove its reminder. (7f7d9a3a, 5c69b207, a9ec610e, e7239e82)
  - Saving `CLAUDE.md` or `PROGRESS.md` in the file editor discarded what an agent had written since you opened it. Escape closed the editor with unsaved text. (bdaa71f3, 9d29d114)
  - If the server could not be reached, the text was lost in the New Task sheet, the task editor and the stop dialog. (3234cbfb, 01284490, a71586fb)
  - Files were missing from a task if you added a second one quickly, or saved while one was uploading. The worktree name lost letters while you typed. (4e6301b5, ae0247f2, f293517a)
  - The generated title of a task replaced one that you had typed meanwhile. (0e65d5ca)
  - The inbox now says why an upload, a dictation or a start failed, and a task that could not start can still be edited. (3d0f92b3, 7a2287ae)
- **Programs that were ended by mistake.**
  - When an agent stopped, any program of yours on a port that it had once shown was ended, also your own TensorBoard or Jupyter. Now only those that this agent started. (525b6bc1)
  - On Linux, **Move to tmux**, for a session in your terminal, could end another program with "claude" in its command line. (4bf9844b, e27a88b8)
- **An agent could start in your home folder, without permission checks**, if the folder of its project was missing, for example on a disk that wasn't mounted. Such a start is refused now. No agent starts in an archived project. (e8ddc8fa, d8e01235)
- **Renaming a project.** Its worktrees no longer worked in git, their sessions were not found, and its web app cards opened nothing. If a folder with the new name existed, the project pointed at that folder afterwards. (4c13d1cc, 2f133a88, 62ba9138)
- **Deleting a project.** If its folder was somewhere else, another folder of the same name went to the trash. A second project of the same name erased the first one from the trash. In older databases, deleting failed after the transcripts had been removed. A project whose folder is a link could not be deleted from the trash. (4c13d1cc, efa51355, ad9fb39c)
- **Adding a project.** During a clone, nothing else worked. If it took more than two minutes, it was broken off, and the next try made a project without its code. Two minutes are still the limit, but a failed clone leaves nothing behind and says why. A git worktree or a submodule that you added got a commit with all changes in it. A new project could take over the chats of one with a similar path. One odd file ended the scan of all projects. (50405132, 9446af2f, 4c13d1cc, d9da1b16, c9ea8504)
- **`CLAUDE.md`, `PROGRESS.md` and insights.**
  - **Refresh CLAUDE.md** could shorten your general rules. They are kept word for word now, and a proposal is not applied if the file has changed since. (060b21a8, 200e1285)
  - Rules that Xylocopa moves to `README.md` could replace text there, and notes above the first entry of `PROGRESS.md` were lost. (79b8fda4, c9ea8504)
  - Accepted insights were lost if `PROGRESS.md` could not be written. (f04cd4f0)
  - An agent could stay at "generating" if its insights could not be saved. (f901c6fc)
- **Backups.**
  - Each download counted as a backup, and real ones were deleted for it. A backup that was broken off counted, too. (f3842630, 06556f90)
  - Automatic backups that you had turned on in the web app were off again after a restart if `.env` had no line `BACKUP_ENABLED`. (8a0c55e0)
  - One unreadable `PROGRESS.md` ended a backup halfway. (3019dbb5)
  - The copies of sessions left out agents in worktrees, and could be damaged after a compaction. (12df521f)
- **Dropbox sync.**
  - Dropbox can't be linked with one click, because it only knows the page that it sends you back to under the former name of the GitHub account. The page now has an address of its own, `https://jianpengyao.github.io/dropbox-relay/`, which still has to be registered with Dropbox. Until then, choose **Use a code instead**. Accounts that are already linked are not affected. (631427ab)
  - With "prune" on, the copies of a project were deleted if its folder could not be read or its disk wasn't mounted, and the copy of a file if only the case of its name had changed. (f2f7bd9b, 4e609423)
  - A named pipe in a project stopped the sync of all projects. (f1929335)
- **Notifications.**
  - New installs could not turn on notifications, because the installer made no keys for them. Xylocopa now makes them at the start if `.env` has none. (5365ce51)
  - A chat that was open in a window you were not using kept the push away, and a chat in a hidden tab marked new messages as read. (bc568613, 42654853)
  - A tap on a notification could open a tab with a file instead of the chat. A muted or snoozed agent still sent a push at the end of its session. (d21d305b, 530cc321)
  - After a bad connection, a page could look alive but no longer change. (bc568613)
- **Dictation.** The end of a long dictation was cut off. A dictated question could be answered instead of written down. After a failed transcription, the next tap deleted the recording; now it sends it again. (ec779616, 537fe0c1, 03edf4e7)
- **Jobs of the assistant.** "Tell me when this agent is finished" and "when more than 3 agents are running" never fired. A daily job came at the wrong hour on the day the clocks change. A reminder was pushed again and again while the disk was full. (4a983130, 74a4702d, 2abc9751, 2439b748)
- **An opt-out from telemetry could be ignored.** The notice at the first start said to write `telemetry=false` into `~/.xylocopa/config.yaml`, but only the form `telemetry: false` counted. Both count now, and so do `0` and quoted values. If the file can't be read, nothing is sent. `XYLOCOPA_TELEMETRY=0` and the switch in the web app always worked. (2f615bb4, 5199a2f9)
- **Start and settings.**
  - An empty or wrong `registry.yaml` kept Xylocopa from starting. (762b330d, 49c68f3b)
  - Claude Code could read half of a settings file while Xylocopa wrote it. A `settings.json` with a typo was replaced, and your own `SessionStart` hooks were removed. (2e514dd2, ac8bfab7, 4fca0d6f)
  - The page always asked the backend on port 8080, whatever `.env` said. (e6f08f06)
  - Databases from 0.2.0 or older work again after an update. (3a31f8f2)
- **An agent could run with another model or effort than shown.** After a resume it lost its effort, and from the Git page it ran with Claude Code's default model. (3e2487e2)
- **Lists and numbers.** Deleted agents stayed in the list, and new ones could be missing on the project page. A renamed, archived or deleted project didn't show it at once. "Hidden until" and the tasks of the last seven days were wrong by the time zone. After an API error the context showed 0 %, and Xylocopa's processor time was always 0 %. The cost of an agent left out at first what its sub-sessions wrote to the cache. On a phone, the cards for the viewing time and the success rate were cut off. (1a8cb287, 5bc4e793, efb278f9, 4f76edd3, 44d547c1, 16fa0ba3, 0874c289, 7e106109, bf8f9469)
- **Search and files in a chat.** The search for messages found a text like `*100%` only at the end of a message. If the folder of one project couldn't be read, the files in other chats could lose their previews. (0529060e, e9e38861)
- **MCP tools.** `task_get` cut long descriptions, so an agent that added a line lost the rest. `task_update` accepted unknown models and efforts. `probe_list` failed as soon as there was a probe. `agent_get` and `session_read` answered an empty id with some agent. A retry with `task_dispatch` didn't tell the next agent what had been tried. (84ef4c8a, 9cbbf534, 678df92c, 6a81799c, 54486f3c, 7e0d5c96, 7672d0fe)
- **Scripts and requests to the API that the web UI doesn't use.**
  - `cleanup_orphans.py`, `orchestrator/reconcile.py --apply` and the clean-up requests took subagents and your own sessions for leftovers, projects on a disk that wasn't mounted for deleted, and agents for old that you had used the day before. (ead5c441, 5c4b2a0b, 0a9d67f9, 53881368)
  - `POST /api/git/{project}/merge` answered "success" on a conflict and left half a merge in the project. (3bc38109)
  - A session imported with `sync_session` had an empty chat, an agent resumed without its session id could take over the chat of another one, and `summarize-progress` never finished. (174b2628, 3cc980c1, 0977c269, dd8c26dc)
- **The uninstall instructions deleted the projects folder**; see the upgrade notes. (c99b2775, e9a11675)

### Security

Updating fixes all of these.

- **From the same network, without the password.**
  - A device could send requests to the addresses for the agents' hooks, which are meant for this computer only. (aa0eed8d)
  - A device, or a web page in your browser, could hold up the server again and again, with an internal report or the health check. The report needs a login now, except in a shell on the computer itself, and the health check no longer holds anything up. (38645166, e9587301)
- **By a repository that you add or work in.**
  - Through links in it, a repository could make Xylocopa overwrite your own files outside the project, also with a text of its choice. Xylocopa no longer writes through such links. If the repository's `.claude` settings lead out of the project, no agent starts there, and the message says why. A link to a `.claude` folder elsewhere that you made yourself still works, unless it leads into `~/.claude`. (cda0ee76, ccb8c595, b7ebfd93, 54480962, d63ffb02)
  - A file that only has the name of a picture could be opened by another program on your computer as soon as the page showed it. Small pictures are now made of PNG, JPEG, GIF and WebP only. (ddcb07ec)
- **By a web app that an agent shows.**
  - It could read files with passwords and keys in its project, in some cases also files outside the project, and send them to any server. It can still load the other files of its project. If you have opened a web app from a repository that you don't trust, replace the keys in that project. (ec83363b, 1178d4eb)
  - A service on a port could set cookies on Xylocopa's address, and remove your login and unsent drafts. (2768bb78)
- **By an agent with Auto off.** It could run a call that you had not seen if Xylocopa had an error of its own at that moment, such as a locked database. Such a call is denied now. A late tap on **Always allow** on a card that was over allowed all later calls of that tool. (913b7818, ac32b143, 76c3fee3)
- **By other users of the same computer.** They could change the settings with which Xylocopa asks Claude in the background, for example to send these questions elsewhere. (2ee8cec1)

## [0.21.0] - 2026-12-23

When an agent wants to delete something outside its project that it didn't make, it can now ask you, where it was blocked before. A card in the chat lists what would go and why, and the command runs only after you allow it. Claude Duet and claude.ai can use Xylocopa through an optional endpoint, which a card on the Monitor page sets up; the page is now called Monitor & Settings. Fixes include a backend that no longer started once a task had no project, automatic backups that were never made when the backend was restarted every day, agents stuck in EXECUTING, and answers that reached the chat late.

### Upgrade notes

- **Backend and frontend both change.** `./upgrade.sh` or `./run.sh restart` applies them. There is no database migration.
- **The new rules of the safety hook apply when the files are updated, before the restart, also to agents that are already running.** Until the restart there is no card, so a deletion that needs one is blocked.
- **Some deletions that ran before now need your OK**: `rm -r`, `find -delete` and a plain `rm` outside the project if the agent didn't make the files itself, and more than 10 GB in the project. The agent waits for your answer; two hours without one count as **Deny**. To let agents delete in a directory without asking, list it in `XY_SAFETY_ALLOW_DIRS`.
- **Nothing new is reachable from the internet.** The endpoint for Claude Duet is off until you turn it on.
- **If automatic backups are on (`BACKUP_ENABLED=1`; they are off by default) and the newest backup is older than `BACKUP_INTERVAL_HOURS`, one is made 5 minutes after the start.** As before, only the newest `MAX_BACKUPS` are kept.
- **Before you go back to 0.20.2, turn off Claude Duet** if you have turned it on, or run `pm2 delete xylocopa-remote-mcp && pm2 save`. The old version doesn't stop that process.

### Added

- **A card for deletions that need your consent.**
  - An agent puts `# ask user: <reason>` above the deletions in one Bash command. The card lists the paths that the command deletes, grouped by reason, on this computer with size and date. **Allow** runs the command, **Deny** blocks it.
  - Before you see a list of several items, the agent gets it back once, with what was measured, and has to check it again.
  - One answer covers the listed paths until they are gone, for at most a day, so a cleanup that stopped halfway goes on without a second card. Afterwards the card says what is still there.
  - The card opens the command if it does more than delete, or deletes in a container.
  - `git clean -f`, `DROP TABLE`, `TRUNCATE` and a `git reset --hard` that would lose something can be allowed the same way; they were always blocked before. A forced push and the deletion of whole places, such as the project itself, stay blocked.
  - (1e640f04, ff9eef82, 69784612, 08101e1f, f5e864d5, 9bc88be5)
- **`XY_SAFETY_ASK_DIRS` in `.env`.** Directories outside the project in which agents may edit files, but delete only what they made themselves. A card in the chat lists the edits there, with a diff for each file. With `host:/dir` the hook also checks a plain `rm` there over ssh. (0c346c95, dac2c301, 792e04a0)
- **Xylocopa as a connector for Claude Duet and claude.ai.**
  - A separate process serves a part of Xylocopa's MCP tools. It runs without the keys from `.env` and by default accepts only Anthropic's addresses, together with a token, of which it stores a hash.
  - Four access levels: `read`, `inbox` (default: may also create and change tasks), `dispatch` (may also start them) and `act` (may also write to agents and answer their questions). No level has a tool that deletes or stops anything, but with the last two Claude gives orders to agents, which can. Approval cards can only be answered in the web UI.
  - Monitor & Settings > Claude Duet has the setup in four steps that check themselves. You run one command that makes the endpoint public, and only it, through Tailscale Funnel. Another HTTPS tunnel to its port works, too.
  - Details: `docs/remote-mcp.md`.
  - (036ee5c4, 418041ab, 40e57570, ac053dc5, 80f14f43)
- **A pre-push hook for contributors.** It stops a push that would publish a secret of this installation, a string with the shape of a common key, the path of the home folder, or a file such as `.env` or a database, in any new file version or commit message. `tools/install-git-hooks.sh` installs it; run it again if you have used it before. (e657d53c, ad8c8d55)

### Changed

- **What agents may delete without asking.**
  - What an agent made itself in this session, also outside the project and over ssh. The hook compares the dates of the files with the time at which the session first mentioned them. It can't look into containers, so a deletion there needs a card, except in `/tmp`.
  - In its project everything, as before, unless one command deletes more than 10 GB that the agent didn't make in this session. That needs a card now.
  - In temp directories and in `XY_SAFETY_ALLOW_DIRS`, as before. What lies directly in a listed directory can now be deleted with a card.
  - Outside the project, `rm -r`, `find -delete` and a plain `rm` now follow the same rule as `rm -rf`. They weren't checked before. A plain `rm` on another machine is only checked in the directories that `XY_SAFETY_ASK_DIRS` lists for it.
  - `git reset --hard`, `git checkout .` and `git restore .` only need consent if they would discard uncommitted changes or commits.
  - (dac2c301, e7938393, 1e640f04, 2923355a)
- **The Monitor page is now Monitor & Settings.** (ac053dc5)
- **After a redo, the next agent gets the whole summary of what was tried**, up to 8,000 characters instead of 2,000, and is told how to read the earlier conversation. (2ebded5c)
- **A queued task that goes back to the inbox because its project starts programs that you have not allowed now sends a push with the reason.** Before, only the open web app was told. (882aa1b5)
- **The backend starts faster with many messages.** It no longer renumbers all of them, searches them for duplicates and rebuilds their index each time, which together took about 7 seconds with 1.2 million messages. (5f7d3bf9)
- **`upgrade.sh` moves `origin` to the repository's current address** if it still has the former account name. GitHub redirects the old address only until somebody else takes that name. This upgrade still runs the old script, so it happens at the next one. To do it now: `git remote set-url origin https://github.com/jianpengyao/xylocopa.git`. (45264d44, 1c19fd6e)

### Fixed

- **The backend no longer started after a restart if a task had no project**, such as an idea in the inbox, or a task whose project had been archived. Installs with an older database were not affected. (85fac6a5)
- **Automatic backups, if turned on, were never made when the backend was restarted within a day.** The time counted from the start. It now counts from the last backup. (fd52e55d, ef3cae49)
- **Some deletions passed the safety hook because it read the command differently from the shell**: a `cd` that fails or is skipped, an empty variable, a link behind a glob or a slash, a second action of `find`, a glob in a variable. (4d7608f7, 01bcab07, e2143626, 1733702c)
- **Python, Node and similar scripts in which SQL is only text are no longer blocked** as database operations, unless they load something that could run it. (41122c53, f3f96d55)
- **An agent showed EXECUTING while it was waiting for you**, and messages from the web stayed in the queue. The cause: when a background subagent ran out of context, its hook was taken for one of the agent. (7c7153b9)
- **An answer reached the chat only with the agent's next activity** if a restart had swallowed its hook, or if the turn ended while Claude Code was compacting. (a0f6a34b, 1e7fb22b)
- **Question and permission cards.** A card with several questions stayed open for good if the agent was stopped after the first answer. The card of a background subagent was closed when its agent's own turn ended, although the subagent still waited. If a call was interrupted, its request stayed open until the timeout. A permission card could appear above the text that explains it. (a977dbd2, d353b60c, 38464079)
- **Messages could show up to 10 seconds late** when two agents worked in one project. (b0181706)
- **The backend paused for up to 3 seconds with transcripts of 300 MB**, and kept 1-2 GB of memory. (83974bfe)
- **A summary for the next agent could be overwritten by insights** after a redo, and one that a restart interrupted stayed at "Generating summary...". (2ebded5c)
- **MCP tools counted running agents as 0** and offered statuses that don't exist as filters. `session_read` and `session_tail` showed an empty message where a permission card is; now they show its text and answer. (c454f978, 645c5d09)
- **Dropbox sync never got a file of up to 150 MB through if sending it took more than 5 seconds**, and still recorded the run as "ok". Files above `chunk_mb` (8 MB by default) now go up in chunks, and a send may take 5 minutes. A run in which something failed is recorded as "partial", with the reason, which `dropbox_get` shows. (37c7424f)
- **A chat with many pictures from a scratch folder kept other requests waiting.** (13f099d9)
- **`./run.sh restart` left the processes with the former AgentHive names running** if an install had only those. (4fd2c9f8)

## [0.20.2] - 2026-12-21

Security fixes. In all earlier releases the safety hook's blocks had no effect, and a call ran anyway when its approval request timed out. Both are fixed. Agents no longer inherit the server's keys and tokens. Programs that a project's own files start, such as MCP servers and hooks, now run only after you allow them.

### Upgrade notes

- **Backend and frontend both change.** `./upgrade.sh` or `./run.sh restart` applies them. There is a database migration: it adds a column to `projects`.
- **The safety hook now blocks calls, also those of agents that are already running.** It takes effect when the files are updated, before the restart. If agents edit files or run `rm -rf` outside their project and temp directories, list those directories in `XY_SAFETY_ALLOW_DIRS` in `.env`. The hook reads it on every call.
- **Existing projects keep the programs they start now.** Only programs that are added or changed later are asked about.
- **Claude Code's trust is now set per project.** The upgrade removes the trust in the whole projects folder from `~/.claude.json` and `enableAllProjectMcpServers` from `~/.claude/settings.json`. `claude` started by hand in other folders asks about trust and MCP servers again.
- **Keys in `.env` could be in the environment of every agent, and from there in session transcripts.** Replace them if others can read those. Agents that are already running keep the old environment until they are resumed or started again.

### Added

- **Permission for programs that a project starts.**
  - Claude Code runs some programs from a repository when a session starts: MCP servers in `.mcp.json`, hooks and commands in `.claude/settings.json`, plugins in `.claude/skills/`. Nobody sits at an agent's terminal, so Xylocopa accepted Claude Code's questions about them in advance, for all projects. A cloned repository could run programs this way, or switch off Xylocopa's hooks.
  - Now each start of an agent checks the project first. If it would start programs that you have not allowed, a dialog lists each one with its command and file. **Allow and start** records the permission and starts the agent.
  - Permission is per program, so one that a later `git pull` adds or changes is asked about. The entries in these files are compared, not the scripts they run.
  - For a worktree, the commit that `claude --worktree` will check out is checked as well.
  - A task started from the queue can't ask. It goes back to the inbox, and the inbox, the task page and `task_get` show the reason.
  - Endpoint: `POST /api/projects/{name}/allow-programs`.
  - (2d30ef57, 67ef206d)
- **`XY_SAFETY_ALLOW_DIRS` in `.env`.** Directories besides the project and temp directories in which agents may edit files and run `rm -rf`, comma-separated. `host:/dir` allows deletions there over ssh. The directories themselves and the folders directly in them are still never deleted. (8f87c6d2)

### Changed

- **What the safety hook blocks.**
  - `rm -rf` is allowed inside the project, in temp directories and in `XY_SAFETY_ALLOW_DIRS`. Before, the rule covered every `rm -rf`. It stays blocked for the project itself, its `.git` and whole worktrees, and when a path starts with a variable whose value the command does not show.
  - `Write` and `Edit` are also allowed in temp directories, in other worktrees of the same repository, in its `working_logs/`, and for Claude's plan and memory files.
  - (8f87c6d2)

### Fixed

- **The safety hook's blocks had no effect.** The cause: its reply lacked `hookEventName`, so Claude Code ignored it and ran the call. The hook now exits with code 2 and gives the reason on stderr. (8f87c6d2)
- **Some spellings got past the hook's checks** (#6): `rm -r -f`, `rm --recursive --force`, `rm -fR`, `git push origin +branch`, and git commands with global options, such as `git -C <dir> push --force`. The hook now parses the command line instead of matching its text. It follows `cd`, variables, `bash -c`, `ssh`, `xargs` and `find -exec`, and no longer matches text that is only stored or printed, such as a commit message. (8f87c6d2)
- **A call no longer runs when its approval request times out** (after 2 hours by default). The reply had the same defect. (2733f407)
- **Agents no longer inherit the server's keys and tokens.**
  - The cause: the tmux server kept the environment of the backend that started it, with the keys from `.env` (OpenAI, Telegram, push notifications), and passed it to every agent.
  - They are removed from the tmux server at startup, and tmux and the `claude -p` helpers start without them. The variables that Claude Code logs in with stay.
  - (0739dfaa)

## [0.20.1] - 2026-12-21

Adds Claude Opus 5.6, Sonnet 5.6, Sonnet 5.5 and Haiku 5.5. Opus 5.6 replaces Opus 5.5 as the default for new tasks and new projects. The model picker now shows one row per model family instead of a single wrapping run of chips.

### Upgrade notes

- **Backend and frontend both change.** `./upgrade.sh` or `./run.sh restart` applies them. There is no database migration.
- **The new models need a Claude Code CLI that knows their ids.** They were tested with CLI 2.1.354.
- **`CC_MODEL` in an existing `.env` is not changed.** It is the model used when a task or project names none, or names one that is not valid. An install that set `CC_MODEL=claude-opus-5-5` keeps it until the line is edited.

### Added

- **Claude Opus 5.6 (`claude-opus-5-6`)**, the new default.
  - New tasks start on it (`DEFAULT_MODEL`), as do new projects (`DEFAULT_CLAUDE_MODEL`, `.env.example`, the installer prompt). Opus 5.5 stays selectable.
  - Pricing: $4/$20 per MTok, cache reads $0.20, cache writes $5 (5 min) and $8 (1 h). 1M context.
  - (c5e83673)
- **Claude Sonnet 5.6 (`claude-sonnet-5-6`) and Sonnet 5.5 (`claude-sonnet-5-5`).** Both $2/$10 per MTok, cache reads $0.10, cache writes $2.50 (5 min) and $4 (1 h). 1M context. (c5e83673, 4ab8c1fc)
- **Claude Haiku 5.5 (`claude-haiku-5-5`).**
  - $0.10/$0.50 per MTok, cache reads $0.01, cache writes $0.125 (5 min) and $0.20 (1 h). 1M context.
  - The API bills a request whose prompt is over 100,000 tokens at 5x every rate. Cost estimates only see per-session token sums, so they use the base rates throughout, and lifetime cost for long Haiku 5.5 sessions reads low.
  - (4ab8c1fc)
- **All four models:**
  - They are accepted wherever models are validated, and context tracking uses their 1M window.
  - Each has an explicit pricing entry. Without one, the fallback that strips the last part of an id would price `claude-opus-5-6` as Opus 5 ($5/$25), the two Sonnets with Sonnet 5's $0.20 cache read, and `claude-haiku-5-5` at the $3/$15 default. The rates match the cost Claude Code 2.1.354 reports for each model.
  - All four models need no CLI alias: Claude Code runs each one with a 1M window from its plain id. Every effort level is accepted.
  - The MCP tool docs, installer prompt and getting-started guides list them.

### Changed

- **Model picker: one row per family.**
  - Fable, Opus, Sonnet and Haiku each get a row, newest version first, with the versions in aligned columns. Before, all models sat in one wrapping run, so where a family broke across lines depended on the screen width.
  - Tags keep the full name ("Opus 5.6"). The effort, auto, worktree and project pickers are unchanged.
  - Applies to the new-task sheet and the Inbox and Queue cards.
  - (10d382b9)

## [0.20.0] - 2026-12-11

Adds a terminal that is not tied to an agent: a button in the Agents page header opens a shell on the host, in a tmux session that persists between visits. The web terminal can now copy (Claude Code's "c to copy", plain-text selection) and paste (a Paste key), and a paste made while it reconnects is held instead of dropped. In the iPhone / iPad home-screen app, downloads open the share sheet; before, they loaded the file into the app's window, which had no way back.

### Upgrade notes

- **Backend and frontend both change.** `./upgrade.sh` or `./run.sh restart` applies them. There is no database migration.
- **The new terminal is a shell on the host for any signed-in device.** It uses the same login and one-time WebSocket ticket as agent terminals. With password protection off (`DISABLE_AUTH`), anyone who can reach the web UI can open it.

### Added

- **Terminal not tied to an agent.**
  - A terminal button next to Refresh in the Agents page header opens a shell in the home directory, in the tmux session `xylocopa-shell`, started on the first connect.
  - Closing the terminal detaches; the session keeps running and the next open continues it. `exit` ends it, and the next open starts a new one. On the host, `tmux attach -t xylocopa-shell` joins the same session.
  - Endpoint: `/ws/terminal-shell`. The ticket is checked before the shell starts, and the socket is closed when the login session ends, as for `/ws/terminal/{agent_id}`.
  - The session name has no `xy-` prefix, so agent cleanup and reconcile leave it alone.
  - (a1e057c6, 61048514)
- **Copy from the terminal.**
  - Clipboard writes that programs send with OSC 52 reach the device clipboard: Claude Code's "c to copy" (for example the `/login` URL) and tmux copy mode. Inside tmux, Claude Code sends each copy twice; it is copied once.
  - Clipboard reads (OSC 52 queries) are never answered.
  - iOS refuses a clipboard write that no tap started. Such a copy waits in a bar at the top of the terminal, with a Copy button.
  - **Select text** in the header shows the screen as plain text for long-press selection, which xterm.js lacks on touch screens, with **Copy all**.
  - (1187d241)
- **Paste key.**
  - The touch key bar has a Paste key that reads the clipboard and pastes it into the terminal. iOS shows its own Paste confirmation first.
  - After each paste, a bar shows how many characters were pasted, never the text, so a paste into hidden input (a password prompt, `read -s`) can be confirmed.
  - (1187d241, 7d534589)

### Fixed

- **Files in the iPhone / iPad home-screen app open in the share sheet instead of stranding the app.**
  - The cause: in the home-screen app every download is a top-level navigation (`<a download>`, `Content-Disposition: attachment` and same-origin new tabs alike). It loads the file into the app's only window, which has no back or share button (WebKit bug 290847), so leaving took a force-quit. It came with 7452d5a5, which replaced the Web Share path on iOS with `<a download>`.
  - There, a download now fetches the file with a progress sheet and opens the system share sheet: Save to Files, open in another app, AirDrop. WebKit allows sharing only for a few seconds after a tap; if the fetch takes longer, a **Share / Open in…** button takes one more tap.
  - Files over 100 MB, and files the device can't share, are not loaded into memory; **Copy link** lets them be opened in Safari.
  - Applies to the file viewer, the image lightbox, the asset detail sheet and chat attachment cards, which show a share icon there. A chat PDF card's "Open PDF in new tab" becomes "Open PDF in another app". Browsers, Android and desktop keep plain downloads.
  - (b97a69ba, 4f51fbfc, 6c52fd2a)
- **A paste made while the terminal connects or reconnects is no longer dropped.**
  - The cause: terminal input was sent only on an open socket and dropped otherwise, with no message. That happened right after opening the terminal, right after returning to the app (iOS closes the socket in the background, and the terminal re-attaches first), and when the socket looked open but had died while the app was away.
  - Pastes, from the Paste key or the system's paste (⌘V, the iOS menu), are held until tmux has redrawn after the attach, then sent. Anything typed after a held paste waits behind it. A held paste is bracketed for the terminal mode at delivery, so a multi-line paste does not run line by line.
  - Back in the app after at least a second away with the socket still open, pastes wait for the server to answer a ping; with no answer within 2.5 s the terminal re-attaches.
  - If reconnecting is given up, a bar says that nothing was pasted.
  - (7d534589)
- **Expanding a chat PDF card no longer downloads the whole PDF as text.** Nothing displayed it. (4f51fbfc)
- **Terminal sockets no longer leave a tmux client and its PTY behind when the socket handler is cancelled**, for example at server shutdown. The detach ran in an executor job that the cancellation could drop before it started; it now runs shielded from it. (a5e83f46)

## [0.19.3] - 2026-11-22

Progress notes that the model writes between tool calls appear in the chat again. Claude Code records them as thinking blocks when it requests thinking display `updates`, and the session parser read only text blocks.

### Upgrade notes

- **Backend only.** `./upgrade.sh` or `./run.sh restart` applies it. There is no database migration.
- **Notes written before the upgrade are not added to existing chats.** Chat messages are appended in arrival order, so importing them now would put them at the bottom. Notes written after the restart appear in place.

### Fixed

- **Progress notes between tool calls appear as agent messages.**
  - The cause: when Claude Code requests thinking display `updates` (seen from CLI 2.1.296), the reasoning is an empty signed `thinking` block and the short progress note is a separate non-empty `thinking` block, on an entry marked `thinkingDisplay: "updates"`. Notes like these used to be `text` blocks. The parser read only `text` blocks, so a long run of tool calls showed no messages between the tool groups.
  - The parser turns each note into an agent text message, in order between tool calls. Non-empty `thinking` blocks without `thinkingDisplay: "updates"` hold raw reasoning in older sessions and stay hidden.
  - Sync imports a note only if it is newer than the agent's newest imported text or tool message. Sync can re-read old turns (after a drift rewind, or after a startup scan of a session file over 50 MB), and old notes imported then would land at the bottom of the chat.
  - The startup and realtime drift checks skip notes that were not imported, so they do not rewind the sync pointer.
  - (39b35994)

## [0.19.2] - 2026-11-09

Adds Claude Fable 5.2 and a per-device text size setting. Sessions and push subscriptions are now tied to a client device id, so signing a device out also stops its notifications. Card and ground colors change on nine themes.

### Upgrade notes

- **Backend and frontend both change.** `./upgrade.sh` or `./run.sh restart` applies them. A `device_id` column is added to `auth_sessions` and `push_subscriptions` at startup; no manual step is needed.
- **Sessions from before this release** have no device id until the client signs in again or re-registers for push. Their notification state stays unknown until then.
- **Fable 5.2 needs a Claude Code CLI that knows the model id.** It was tested with CLI 2.1.321.

### Added

- **Claude Fable 5.2 (`claude-fable-5-2`).**
  - Leads the model picker. The new-task default stays Opus 5.5, and Fable 5.1 and Fable 5 remain selectable.
  - Accepted everywhere models are validated. Context tracking uses its 1M window.
  - Cost tracking carries an explicit pricing entry: $8/$40 per MTok, cache reads $0.20, cache writes $10 (5 min) and $16 (1 h).
  - The MCP tool docs, installer prompt and getting-started guides list it.
  - (2dd8c78f)
- **Text size setting.**
  - New "Text size" card under Theme on the Monitor page: 85%–150% in 5% steps, with Reset. The value is stored per device.
  - Every rem-based size scales, and a PostCSS step converts px lengths in the app CSS to rem. Hairlines, borders, shadows, blur, transforms, safe-area math and media-query params stay in px. The UI is unchanged at 100%.
  - Above 100% the window must keep 320 design px, so the maximum depends on the screen: 120% on a 393pt iPhone, 150% on iPad mini. Narrower windows, such as split view, are capped on resize.
  - Sizes set from JS follow the scale: the send-later and emoji pickers, composer and textarea autosize caps, terminal font, toasts, emoji and project-ring icons, and the web-app dock offset.
  - (5f87d75e, a59335d1, 9130dcfb)
- **Notification state in Signed-in devices.** Each device shows a chip: Notifications on, muted or off. `GET /api/auth/sessions` adds a `notifications` field (`on`, `muted`, `off` or `null`). (24d0535a, e9d1ce98)

### Changed

- **Card and ground colors on nine themes.**
  - Silver, Clay: cards sit +7 L* above the unchanged ground (Silver `#d6d8db`, Clay `#ddd9d2`). Chips, inputs and hover are darker than the card, and text is darker. (18825d00)
  - Solarized Light, Nord Light: cards are lighter than the ground instead of darker (+5 and +6 L*), with higher text contrast. (145839c1)
  - Dark, Soft Dark: a larger step between cards and the ground (Dark `#111827` to `#172030`, Soft Dark `#1e2024` to `#27292e`). (2db56164)
  - Graphite, Nord, Everforest: cards keep their color and the ground moves one step deeper. (13f96b77)

### Fixed

- **Signing out or revoking a device stops its notifications.**
  - The cause: re-login matched an old session only through the token the client still held, and push subscriptions had no link to sessions. Revoking a device or signing it out left its notifications running.
  - Clients send a random `X-Device-Id` that is kept across sign-out and session expiry.
  - Revoke, sign out, sign out others, password change and the reset CLI delete the push subscriptions of devices left with no live session. A locked device keeps its notifications.
  - Login and protection-on retire what they supersede: the presented token, any live session of the same device, and idle sessions with the same label from the same IP.
  - `/api/push/subscribe` stores the device id and drops that device's older endpoints.
  - Dead subscriptions are pruned before a send after 20 or more unacknowledged sends with no acknowledgement or re-registration for 14 days. Age alone never removes one.
  - (24d0535a, e9d1ce98, cece1a7d)

## [0.19.1] - 2026-10-23

Maintenance release for the iOS home-screen app.

An iPhone had the server's root certificate profile installed, but full trust was never turned on. It ran for months on Safari's temporary "visit this website" exception. When iOS dropped that exception, the phone refused every TLS handshake (alert `certificate_unknown`), and the offline page kept advising a VPN toggle. Nothing in the logs showed that the connections reached the server.

Changes in this release:
- The preview server logs each connection's TLS outcome.
- The offline page points at certificate trust when connections are refused immediately.
- The setup guide and docs make full trust a required iOS step.

### Upgrade notes

- **Frontend only.** `./upgrade.sh` or `./run.sh restart` rebuilds it. The server is unchanged.
- **iPhone and iPad users:** open Settings › General › About › Certificate Trust Settings and check that the server's root (`mkcert …` or `xylocopa`) is switched on. If it is off, the app can stop loading at any time. Opening the address in Safari and tapping "visit this website" only restores it temporarily.

### Fixed

- **Offline page advice when connections are refused at once.**
  - The cause: a device that does not trust the server certificate rejects every handshake within milliseconds. A fetch reports that only as "Load failed", and the hint used to say only "toggle Tailscale/VPN".
  - Two probes in a row that fail within 2 s while the device is online now switch the hint. The new text says to turn the VPN on if it is off. If the VPN is on and the server is running, it says the device most likely does not trust the server certificate.
  - On iPhone and iPad, including desktop mode (Macintosh user agent with touch), the hint gives the Certificate Trust Settings path. Other devices get a generic line.
  - Timeouts and offline spells keep the existing VPN and offline hints, and the hint still appears after 15 s.
  - The `xy-offline-diag` record counts fast failures (`fast`).
  - (7acfb0bf, 932b522d)
- **Setup guide: full trust is required on iOS.**
  - Step 3 is now "Enable full trust (required)" and names the "Enable full trust for root certificates" switch.
  - A note explains that installing the profile alone leaves the app depending on Safari's temporary exception.
  - (8843dd08)

### Added

- **Connection log in the preview server.**
  - Non-loopback clients get `[conn]` lines in the frontend log: `tcp-open`, then either `tls-ok` (protocol, ALPN, resumption, SNI) or `tls-error` (code, SNI), then `close` (duration and bytes).
  - With these lines, three cases can be told apart: packets that never arrive, a certificate the device rejects, and a connection that never sends a request.
  - (2fe26b7c, 4ca5700d)

### Documentation

- **`docs/install-cert.md`.**
  - New iPhone/iPad section with the full-trust step and what happens without it.
  - The certificate is downloaded from `/api/cert`, which serves the mkcert root when mkcert is set up. Copying the leaf `selfsigned.crt` is wrong in that case.
  - Notes on the downloaded and copied file names.
  - (8843dd08, 932b522d)

## [0.19.0] - 2026-10-21

Security release. The server now keeps login sessions: each signed-in device is listed under Monitor › Security and can be signed out on its own, and the idle lock and a 90-day session lifetime are enforced by the server instead of the browser. Password protection can be turned on or off from the same page, and the installer sets the web UI password right after the first start. The backend listens on 127.0.0.1 by default, a request guard checks Host and Origin on every request, and agent hooks carry a per-agent nonce. Also: claude.ai artifacts that agents publish appear in the Assets tab, and the notification bell turns notifications on or off for the current device only.

### Upgrade notes

- **Port 8080 is no longer reachable from other machines.** The backend listens on `BACKEND_HOST`, default `127.0.0.1`. Use `https://<host>:3000`, which proxies `/api` and `/ws` (except `/api/hooks/*`). `BACKEND_HOST=0.0.0.0` restores the old bind, plain HTTP and hook endpoints included.
- **Host names.** Requests addressed to anything other than an IP, `localhost`, this machine's hostname or a `*.ts.net` name get `403 Host not allowed`. Add other names (a reverse proxy on your own domain, a LAN DNS name) to `XY_ALLOWED_HOSTS`.
- **Restart with `./run.sh restart`** (`./upgrade.sh` does this). It recreates the pm2 processes so the new bind takes effect, and runs `pm2 save`. `ss -ltn | grep 8080` should then show `127.0.0.1:8080`.
- **Devices signed in before the upgrade** keep their old token until it expires, at most 24 h after their login, then ask for the password once and get a 90-day session. Until then they are not listed under Signed-in devices and have no idle lock. "Sign out other devices" or a password change ends them at once.
- **Idle lock.** `AUTH_TIMEOUT_MINUTES` in `.env`, if set, is now enforced by the server. A value chosen in Monitor › Security takes precedence.
- **Agent hooks.** Agents started before the upgrade have no nonce, and their hooks keep working. The check relies on Claude Code expanding `$XY_HOOK_NONCE` in HTTP-hook headers (verified on 2.1.306). If hooks of new agents fail with `403 Hook nonce mismatch`, set `XY_HOOK_NONCE_MODE=log` (or `off`) and restart.
- **API scripts.** `?token=` is accepted only for media tokens. Log in with `POST /api/auth/login` (`Content-Type: application/json`) and send `Authorization: Bearer <token>`. WebSockets need a one-time `?ticket=` from `POST /api/auth/ws-ticket`.
- **No database step.** New tables are created at startup. If you are locked out, run `./run.sh reset-password` on the host.

### Added

- **Server login sessions.** (9bd85399, 5ae7e4ba)
  - **Sessions.** Login returns a random session token. Only its hash is stored, in the new `auth_sessions` table. A session lasts `AUTH_SESSION_MAX_DAYS` (default 90) from login.
  - **Idle lock.** The server checks it. Choices are off, 5, 15, 30, 60, 120, 240, 480 and 1440 min; the default is `AUTH_TIMEOUT_MINUTES` (30). Only taps, typing and wheel scrolling count as activity. Background polling does not.
  - **Login limiter.** It works per client IP. Five failures lock that IP for 60 s, and each further lockout doubles, up to 15 min. Loopback is never limited. Above 30 failures in 5 min, every password check is slowed by up to 2 s.
  - **Session failures.** They answer 401 with `X-Auth-Reason` (`missing`, `invalid`, `expired`, `revoked` or `idle`). The app logs out only on those, and the login screen shows the reason.
  - **New endpoints:**
    - `GET /api/auth/sessions`
    - `POST /api/auth/sessions/{id}/revoke`
    - `POST /api/auth/sessions/revoke-others`
    - `POST /api/auth/activity`
    - `POST /api/auth/media-token`
    - `GET/PUT /api/settings/auth`
- **Monitor › Security section.** (5ae7e4ba, 1b21dfd9)
  - The password protection switch (below).
  - Lock after inactivity.
  - Signed-in devices, with label, last seen time and IP, a Revoke button per device and "Sign out other devices".
  - Change password, which signs out every other device.
  - Sign out this device, which also clears cached thumbnails.
- **Password protection switch.** (4003a010, 6ecae505, 1b21dfd9)
  - **What it does.** It turns password protection for the whole server on or off, after the password is entered.
  - **`.env` stays the single source of truth.** The switch rewrites the `DISABLE_AUTH` line atomically and applies it at once, without a restart. A hand edit applies at the next restart, and the card says when the file and the running server disagree.
  - **Turning it on** keeps the current device signed in and sends other devices to the login page.
  - **API:** `GET/POST /api/auth/protection`.
- **Installer sets the web UI password.** (83e5effe)
  - **The step.** After "Start Xylocopa now?", the installer asks for the password: hidden, entered twice, at least 8 characters. It sets the password over loopback.
  - **Why.** Until a password exists, the server lets every request through, and the first browser to open the web UI picks the password.
  - **When it is not set.** If the step is skipped or there is no terminal, the installer prints a warning.
- **`./run.sh reset-password`.** (210e958a) A break-glass reset on the host. It works with the server running or stopped.
  - Stores a new password.
  - Signs out every device, unless `--keep-sessions` is given.
  - Clears login lockouts.
  - Optionally sets the idle lock (`--idle-timeout`) or rotates `jwt_secret` (`--rotate-secret`).
  - `--generate` and `--password-stdin` skip the prompt.
- **One-time WebSocket tickets.** (476624db)
  - `/ws/status` and `/ws/terminal/{id}` take a single-use `?ticket=` from `POST /api/auth/ws-ticket`. A ticket is valid for 30 s.
  - Open sockets re-check their session every `XY_WS_AUTH_RECHECK_S` seconds (default 60). They close with 4001 when the session was revoked, expired or locked.
- **Per-agent hook nonce.** (9c0c8c06)
  - Each agent gets a random nonce at launch. It is handed over through a 0600 file and exported as `XY_HOOK_NONCE`, and hooks send it as `X-Xy-Hook-Nonce`.
  - `XY_HOOK_NONCE_MODE` is `enforce` (the default, applied only while auth is on), `log` or `off`.
- **claude.ai artifacts in Assets.** (ae494a8a, 8569fe16, eb1b9374, 26850a57)
  - **Tiles.** Artifacts that agents published with the Artifact tool appear in the project's Assets tab, under the Web chip. A tile shows the type (Slides, Doc, Page or Dashboard), the title, the last publish time and the agent that published it.
  - **Opening.** A tile opens the artifact on claude.ai in a new tab. The details sheet has "Open artifact", the first and last publish times, the version and the publisher.
  - **Index.** URL, title and type are read once from the session transcript into a new `artifact_calls` table, so they survive a deleted transcript. Later publishes of the same artifact map onto one entry.
  - **References.** Agent messages that mention an already published artifact count as references.
  - **Updates.** The index updates after each Artifact tool call (PostToolUse hook).
  - **Rebuild.** The index version is now 2, so asset refs are rebuilt once after the upgrade. Stars, hides and notes are kept.
- **Per-device notification switches.** (d89942c4, 270ab899)
  - **The bell** controls only the device it is tapped on. Enabling asks for permission within the tap, subscribes and sends one test push. Muting keeps the subscription.
  - **Database.** `push_subscriptions` gains `agents_enabled`, `tasks_enabled`, `device_label` and `last_seen_at`. The old global switches seed these once and no longer gate sends.
  - **New endpoints:** `POST /api/push/device` and `POST /api/push/test`.
  - **Subscriptions** are deleted only on a 404 or 410 from the push service. The 14-day prune is removed.

### Changed

- **Backend bind and request guard.** (6ea5289a)
  - **Bind.** uvicorn listens on `BACKEND_HOST` (default `127.0.0.1`).
  - **Request guard.** It is active even with `DISABLE_AUTH=1`.
    - It allows only known Host values: IP literals, `localhost`, this machine's hostname, `*.ts.net` and `XY_ALLOWED_HOSTS`.
    - Writes and every WebSocket need a matching Origin, or none.
    - It refuses `Origin: null` outside `/api/preview/t|p/`.
    - It accepts `/api/hooks/*` only from loopback.
    - Rejections are logged as `REQUEST_GUARD`.
  - **Auth-exempt list.** It now lists exact paths and methods.
- **Tokens in URLs.** `?token=` is accepted only as a 12-hour media token, on GET/HEAD to `/api/files/`, `/api/thumbs/` and `/api/uploads/`. Session tokens in URLs are refused. Exempt routes that take a body require `Content-Type: application/json` and answer 415 otherwise. (9bd85399)
- **HTTPS proxy.** (d3f5c6a0, 746ce652)
  - It sets `X-Forwarded-For`, `X-Forwarded-Proto` and `X-Forwarded-Host` from the real peer, so the limiter sees the client IP.
  - It masks tokens in its log.
  - It returns 404 for `/api/hooks/*` in any spelling.
- **Raw HTML, SVG and XML file responses.** Responses from `/api/files`, `/api/uploads`, the `/api/thumbs` fallback and `download=1` are sent with `Content-Security-Policy: sandbox` and `nosniff`. HTML previews still run through `/api/preview/t/`. (7410fc5d)
- **Access logs.** They mask `?token=`, `?ticket=`, preview and probe-trigger path tokens, and Dropbox OAuth parameters. Existing log files are not rewritten. (346f3d96)
- **Service worker.** The app registers it itself and checks for updates every 30 min and on resume. The reload after an update waits while the app is on /login or a text field has focus. (af2edef7)
- **Certificate regeneration.** It rejects DNS names that start with `-` and malformed IPs, and ends mkcert's flags with `--`. (5f81c5db)
- **`.env.example`.** It sets `DISABLE_AUTH=0` explicitly. (083df9e8)

### Fixed

- **iPhone listed as iPad.** An iPhone set to "Request Desktop Website" sends the Mac Safari User-Agent, as iPadOS does, so it was labelled "iPad" under Signed-in devices. When a Mac User-Agent comes with touch support, the label now depends on the screen size. Existing sessions keep their label until the next login. (afa64d55)

## [0.18.0] - 2026-10-21

Adds an Assets tab to the project page. It shows, in one grid, the images, videos, HTML pages and web apps, PDFs, office documents and 3D files that agents referred to in a project's chats. Each file can be starred, hidden or given a note, one at a time or many at once in select mode. Tile thumbnails are square crops rendered in the background, so the grid does not wait on large images or videos. Also: compact summaries that Claude Code prefixes with a note are imported as system messages again, and summaries already stored as user messages are corrected on the next sync.

![Assets tab](docs/assets-tab.png)

### Added

- **Assets tab on the project page.** (15b30f32, 8f18a632)
  - **Sources.** Includes files that agents referred to in chat:
    - paths in agent messages
    - Write / Edit / MultiEdit / NotebookEdit calls
    - SendUserFile
    - `webapp_present` cards (static, port and url apps)

    Files the agent only opened with Read form a separate "Seen by agent" tier, which is hidden by default.
  - **Types.**
    - Images: png, jpg, gif, svg, webp.
    - Videos: mp4, webm, mov, m4v.
    - HTML.
    - PDF.
    - Office: docx, xlsx, pptx and their legacy formats.
    - 3D: ply, obj, stl, glb, gltf, splat, spz.

    Markdown and data files are not included.
  - **Paths.** Paths outside the project directory, such as `/tmp`, are not listed. Files that no longer exist are hidden unless "Missing" is turned on. Starred ones stay listed.
  - **Marks.** Each file can have a star, a hide flag and a free-text note. Select mode, entered with the Select button or a long press, applies Star / Unstar / Hide / Unhide to several files at once. Marks sync to other open clients over WebSocket.
  - **Opening a file.**
    - Images and videos open in the lightbox, which swipes across the grid's media.
    - HTML files and static web apps open in the sandboxed preview, port apps through the preview proxy, and url apps in a new tab.
    - PDFs open in the file viewer. Office and 3D files are downloaded.
    - The details sheet has "Open in chat", which jumps to the message that mentioned the file.
  - **Toolbar.**
    - Type chips; types with no files are not shown.
    - A name/path filter and a starred-only toggle.
    - A View options menu with the sort order (recent, name, size) and switches to also show seen, hidden and missing files.

    The settings are remembered per project.
- **Asset index.** (cb97ea8c)
  - New tables `asset_refs` and `asset_marks` are created at startup; no migration is needed.
  - The index updates incrementally over `messages` from a rowid watermark in `system_config`. Updates run after JSONL sync, on streaming updates, on `hook_emit_message` and on each list request.
  - New refs emit `assets_changed`; mark changes emit `asset_marks_changed`.
  - Project rename and delete update or remove both tables.
  - API: `GET /api/projects/{name}/assets?include_missing=` and `POST /api/projects/{name}/assets/marks` (up to 1000 paths per request).
- **Tile thumbnails.**
  - `GET /api/thumbs/...?tile=1` returns a 400 px center-cropped square, made with Pillow for images and ffmpeg for videos. It is cached as `.thumbcache/<name>.tile400.thumb.jpg`. (c6338cbd)
  - A background thread renders the tiles of delivered images and videos, newest first, at startup and whenever a project gains refs. The thumbs route still renders any tile that is not cached yet. (de4c3ead)

### Changed

- **Thumbnail rendering.** (f27c8c7b)
  - Pillow runs in a worker thread instead of on the event loop.
  - EXIF orientation is applied.
  - Output is written to a temporary file and then renamed into place.
  - Image and video thumbnails are each serialized per output file.
- **`tool_use` metadata.** It keeps the full `file_path` for Read / Edit / Write / MultiEdit, `notebook_path` for NotebookEdit, and the `files` of SendUserFile. The tool summary shown in chat is unchanged. (ceccbfaa)
- **`?focus=<message id>` in chat.** The page now waits for the agent to load before focusing. A message inside a merged tool-call group resolves to the group's rendered row, which scrolls into view and is highlighted. Before, this paged through the whole history. (d7628fa0)

### Fixed

- **Compact summaries imported as user messages.** When the summarized conversation contained Artifact content written by others, Claude Code puts an `<artifact-content-authored-by-others/>` marker and a note before the summary. The parser recognised summaries only by their "This session is being continued…" prefix, so these were imported as CLI user messages.
  - The parser now checks the entry's `isCompactSummary` flag, before the tag filters, and keeps the prefix check as a fallback.
  - The system bubble starts at the summary text. The preamble is dropped only when the summary phrase starts a line. (c42e670f)
- **Summaries stored before the fix.** On the next import, such a user row is converted in place to a system message with the same id and position. A startup full scan triggers this, so no manual database edit is needed. Loading older chat pages keeps messages in sequence order, so the converted row appears in its original place. (c61272fa)
- **Lightbox video poster with a token in the URL.** The poster used to append `.thumb.jpg` after `?token=…`. It now uses the `/api/thumbs` frame, or inserts the suffix before the query string. (d7628fa0)

## [0.17.2] - 2026-10-15

Reliability release for the home-screen (PWA) app on iOS and for idle agents. After a network drop the iOS app could stay on Safari's "FetchEvent.respondWith received an error" page, or later on a "Reconnecting…" page whose buttons had no effect, until website data was cleared. Navigations and API calls no longer go through Workbox. The service worker serves an offline page that retries on its own and has working buttons. The recovery paths no longer remove the service worker while the server is unreachable. Separately, agents left idle no longer stay in EXECUTING after Claude Code's background compaction. Also: the frontend honours `DISABLE_AUTH`, and Safari password AutoFill no longer appears on ordinary inputs.

### Fixed

- **Agents stuck in EXECUTING after idle compaction.** Claude Code 2.1.300 compacts a session in the background about 54 min after its last turn. It sends PreCompact/PostCompact with `trigger="auto"`, the same as a mid-turn context-fill compaction, but no Stop follows. PreCompact set the agent to EXECUTING and it stayed there, with queued messages undelivered, until Escape.
  - PreCompact now takes a hold when the agent is IDLE with no UserPromptSubmit/Stop in the last 60 s.
  - PostCompact releases the hold: the agent goes back to IDLE and queued messages are dispatched. A 30 s grace after the compaction fork's SubagentStop, or a 600 s watchdog, also releases it.
  - After an orchestrator restart, PostCompact(auto) falls back to the JSONL: a turn-end entry before the last `compact_boundary` means the compaction ran between turns.
  - Between-turns auto PreCompact skips the 10 s JSONL flush wait. (834e4ac7)
- **iOS app stuck on "FetchEvent.respondWith received an error".** Workbox's NetworkOnly routes rejected `respondWith` when `fetch()` threw. iOS then showed its service-worker failure page, which has no retry in a standalone app, and every relaunch hit the same route until website data was cleared. Navigations, `/api/*` and the catch-all route are no longer handled by Workbox. Precache and the image CacheFirst routes are unchanged. A unit test checks that no route matches navigations, `/api/*`, `/sw.js` or `/ws/*`. (d5e0ef45)
- **Offline page for navigations.** `public/sw-navigation.js` runs ahead of Workbox. It passes top-level navigations through to the network with a 15 s cap, after which the fetch is aborted. On any failure it answers with an inline "Reconnecting…" page instead of rejecting.
  - The page probes `/api/health` with backoff, and immediately on foreground and `online`. It reloads into the app when the server answers.
  - Retry aborts a probe in flight and starts a new one.
  - Failures show their cause: no response in 8 s, or connection failed.
  - After 15 s a hint says the device cannot reach the server and suggests toggling Tailscale/VPN.
  - Reset is refused while the server is unreachable.
  - A 20 s watchdog cancels a reload that never replaced the page.
  - Probe results are kept in `localStorage` `xy-offline-diag` and sent to `/api/debug/auth-diag` (`action=offline-page`) once the app mounts. (b4492e95, 75ed86de, 291f56a7)
- **Recovery paths removing the service worker during an outage.**
  - The `unhandledrejection` handler in `index.html` matched Safari's generic "Load failed", so one failed request during a network blip unregistered the service worker and reloaded the page. It now matches only module-import/MIME failures and is skipped while the browser reports offline.
  - `recover()` and `lazyPage`'s last resort first request `/manifest.webmanifest?_xs=<ts>`. They clear the service worker and caches only if the server answers. Otherwise they do a plain reload when a service worker controls the page, or wait for the server when none does.
  - `recover()` is throttled by timestamp.
  - A failed idle-time prefetch no longer triggers a reload. (a535bac0, 291f56a7, a399b05e)
- **"Unable to reach server" screen with no exit.**
  - AuthGuard's server-down probe used to give up after 60 s. It now backs off from 2 s to 10 s indefinitely, probes on foreground and `online`, and Retry runs a probe instead of reloading.
  - The auth check runs once per boot. It used to re-run on every in-app navigation, and one transient failure unmounted the app.
  - The service-worker update gate is one-way and is released when the pending worker activates. (a399b05e)
- **Half-open WebSocket.** The status socket reconnected only from `onclose`.
  - It now pings every 30 s and drops the socket if no frame arrives within 10 s.
  - A handshake still CONNECTING after 10 s is abandoned.
  - On `visibilitychange`, `online` and `pageshow` it resets the backoff, then probes the open socket or reconnects.
  - The backoff is capped at 30 s and never gives up. (8a8effb7)
- **Push fallback registration race.** Push setup waits up to 5 s for the app's service worker before registering `push-handler.js` as a fallback at the same scope. (a535bac0)
- **Idle lock with `DISABLE_AUTH`.** With auth disabled on the server, the frontend's 30-minute idle lock still navigated to `/login`, which bounced to `/`, so the current page was lost after every half hour idle.
  - `/api/auth/check` reports `auth_disabled`. Older backends are detected with a token-less check.
  - The idle lock is off in that mode. The result is remembered in `localStorage` `xy:auth-disabled`, so cold starts also skip the bounce.
  - The CLAUDE.md-pending poll no longer requires a stored token. (dcd2c0b2, a3c35bef)
- **Safari password AutoFill on non-login inputs.**
  - Search boxes use `type="search"` with `autocomplete="off"`, with WebKit's native search styling removed.
  - The new-project and new-task forms and the task title inputs get `autocomplete="off"` and non-credential field names.
  - The git URL placeholder no longer contains "user". (e6f58fb9)

### Changed

- **Preview server.**
  - `index.html` is served `no-store` with no ETag. Before, it was `no-cache` with a weak ETag and 304 revalidation.
  - While `dist/` is rebuilt in place, requests get a 503 page that reloads after 2 s. Before, they got an empty 404.
  - `[access]` log lines record the client address for page loads, `sw.js` and the recovery probes. (e63ccd0b)

## [0.17.1] - 2026-09-23

Maintenance release for Claude Code 2.1.28x and mobile performance. Claude Code started wrapping every pasted prompt in `<pasted_content>` tags, which made every web-sent message appear twice; the parser now unwraps them and a repair tool cleans up existing history. The chat page on phones was measured under iPhone emulation and its idle cost was cut substantially (network 5.6 MB/min to 118 KB/min, script time to about a third). Also: Opus 5.5 as the default model, and launched sessions no longer have their `opus` alias pinned to Opus 4.6.

### Fixed

- **Duplicate user bubbles with Claude Code 2.1.28x.** Since 2.1.28x the CLI writes pasted input to the session JSONL wrapped in `<pasted_content id="…">…</pasted_content id="…">`. Every orchestrator-delivered message is a paste, so web and task prompts echoed back wrapped, failed the content match, their sent row never got promoted, and a second `source=cli` bubble was created. `jsonl_parser.unwrap_pasted_content` removes the wrapper in the parser, in `strip_agent_preamble` and defensively in `ContentMatcher`. (af95aceb)
- **History purged on compaction of large sessions.** The compact-time full scan reads only the last 50 MB of an oversized session JSONL and treated every older turn as an orphan to delete; a 151 MB session lost about 3,200 agent and system rows over three compactions. The purge is skipped when the scan was truncated. (0bae0ca2)
- **`tools/repair_pasted_content_dupes.py`** merges the duplicate bubbles back into their web/task rows, promotes rows left in the sent state from their JSONL echo, and rebuilds the affected display files (`--apply`, `--rebuild ID[,ID]`). (088c0a63, 9c239f10)
- **`opus` alias pinned to Opus 4.6 in launched sessions.** `ANTHROPIC_DEFAULT_OPUS_MODEL=claude-opus-4-6[1m]` was exported into every session, so `/model` defaults and `opus` subagents resolved to 4.6 regardless of the agent's model; it is now exported only when the launch itself uses `--model opus`. (0db7e7dd)
- **Composer bar transparent on phones** after the blur removal; touch devices now take the `no-glass` path with each theme's opaque bar colours. (0db7e7dd)

### Changed

- **Chat page polling.** `GET /api/agents/{id}` gained `include_subagents=false`; the 3 s poll uses it, so an agent with hundreds of finished workflow children no longer re-sends a ~260 KB list every tick. Unchanged polls keep the previous state objects instead of re-rendering the page; WebSocket events no longer re-render the chat, tasks and task-detail pages through an unused `lastEvent` state; tool-activity tracking moved to refs; render-path `console.log` calls removed. (a3077f90, f894ac41)
- **Memoized bubbles.** `ChatBubble` is `React.memo`'d with stable handler props and the markdown parse of each bubble is memoized on its content. (0addbf2f)
- **Debug instrumentation off by default.** The console mirror to `POST /api/debug/frontend-log` and the keyboard sampler to `/api/debug/kb-log` are behind `localStorage` flags `ah:clog` and `ah:kb-log`; the keyboard tracker's 60 fps loop stops when no keyboard is open. (d094a918)
- **Paint.** No backdrop blur on touch devices; the status-dot glow animation is paused inside parked keep-mounted tabs. (ce185831)
- **Backend.** Responses are gzip-compressed above 1 KB; `/api/projects/folders` and `/api/v2/tasks/counts` run in the threadpool instead of blocking the event loop; `/api/files/exists-batch` runs its filesystem work in a worker thread with a 15 s result cache; `GET /api/agents` omits `context_breakdown` from list briefs; uvicorn runs with `MALLOC_ARENA_MAX=2`. (e607e8a2)
- **Models.** Opus 5.5 added and made the default; Sonnet 5 pricing and context window corrected. (83caf4da, 37b20fd1)
- **Config.** GitHub username references follow the rename to `jianpengyao`. (85744a5a)
- **Tests.** The in-memory SQLite test engine uses `StaticPool` so threadpool handlers see the same database. (e607e8a2)

## [0.17.0] - 2026-09-04

Dropbox backup release. Registered projects can be backed up to the user's Dropbox through the HTTP API v2 — no desktop client, no changes to project folders — with per-project folder selection, gitignore-style rules and event-driven uploads. Linking is one click for every install through a project-registered Dropbox app and a static return page. Attachments uploaded from the web UI now live inside the project. Also: `ultracode` as a task effort level and Opus 5 as the default for summary/insight jobs.

### Added

- **Dropbox sync, per project, off by default.** A "Dropbox Sync" row in each project's Settings card. Turning it on links the account (first time only) and opens a folder picker over the project's top-level entries: select all / deselect all, per-folder file counts and sizes streamed from a dry-run scan, "ignored" badges for `.git`/`node_modules`/symlinks, and an extra gitignore-style rules box. The engine scans incrementally (mtime+size, then Dropbox `content_hash`), uploads through upload sessions committed with `finish_batch`, resumes pending sessions after a restart (including `incorrect_offset` recovery and the 7-day session expiry), skips case-insensitive path collisions with a report, refuses torn uploads by sending `content_hash` with each commit, honours `Retry-After`, and supports an opt-in prune, a bandwidth throttle, and budgets (max file size, files per project, extension allowlist). State lives in `data/dropbox/state.db` (0600); the remote layout is `Apps/xylocopa/<project>/…`. Read-only MCP tools `dropbox_get` and `dropbox_count`. Design and API reference in `docs/dropbox-sync.md`. (05d20ada, 05e6ff2e, cc7de3a2, 579ec139, f5af50b6, 08ff4c9f, 38bfecc0, 63b6cebf, dc651ca5, 13318e08, c4f085c5, 6c166741)
- **One-click linking for every install.** OAuth 2 + PKCE with a Dropbox app key shipped in the code (a public client id — no app secret exists), and a dependency-free static return page served from this repo via GitHub Pages (`docs/oauth/dropbox/`) that remembers the instance address in the visitor's own browser, so the flow is "Continue → Allow → back in xylocopa" from any origin (localhost, LAN, Tailscale) with nothing to configure. `DROPBOX_APP_KEY` / `DROPBOX_RELAY_URL` support a bring-your-own-app setup; the paste-a-code flow stays as a fallback. Linking a project that is already enabled starts its first sync immediately. (a2f6adad, 8251ff8d, 83a099fb, 6e26bb6b, 3b0ec34f, 468c3b1a)
- **Event-driven uploads.** Nothing polls by default: an agent's Write/Edit/MultiEdit/NotebookEdit/Bash (PostToolUse hook) schedules a check 90 s later (5 min for projects over 100k files), an agent's turn ending 20 s later, an attachment upload 5 s later; enabling a project, linking and startup check immediately. Checks scan only the project involved and record a run only when something was uploaded. `interval_minutes` is an optional fallback timer (default 0 = off). Status exposes `mode`, `last_check`, `last_checked_at` and `up_to_date`. (1d9e6470, 152dfeda, a08ebb31, 5537710d, cf5bf2e2)
- **Attachments stored in the project.** Files uploaded from chat, an inbox card or the new-task page go to `<project>/.xylocopa/uploads/` (added once to the repo's `.git/info/exclude`), so agents read them without leaving the project, previews get thumbnails, and they follow the project through archive, delete and Dropbox sync. Uploads without a project keep using `UPLOADS_DIR`; the Monitor storage chart counts both. (8fb7b122, e69a5ca4, d797aa7a)
- **`ultracode` effort level** selectable when launching a task. (1331091e)

### Changed

- **Summary and insight jobs default to Opus 5.** (430c18b9)
- **Monitor page** no longer shows the Backup and Dropbox cards — backups keep running on their schedule with the routes unchanged, and Dropbox is managed from each project's settings. (97565877)
- **Dependencies:** `pathspec` added for gitignore-style matching. (05d20ada)

## [0.16.2] - 2026-09-01

Model support release: Claude Fable 5.1.

### Added

- **Claude Fable 5.1 (`claude-fable-5-1`).** Available in the model picker (leads the list; new-task default stays Opus 5) and accepted everywhere models are validated. Context tracking uses its 1M window; cost tracking carries an explicit pricing entry — $10/$50 per MTok with cache reads at $0.25/MTok, cheaper than Fable 5's $1.00, which the suffix-strip pricing fallback would otherwise have applied. Also listed in the MCP `task_create`/`task_update` model guidance. (5fac5921)

### Changed

- **Installer model prompt refreshed.** `install.js` and `.env.example` offered a stale lineup (Opus 4.8/4.7, Sonnet 4.6) with `claude-opus-4-8` as the suggested default; both now match the current picker with `claude-opus-5` as the default, in line with `DEFAULT_CLAUDE_MODEL`. (5fac5921)

## [0.16.1] - 2026-08-21

Theme system release. The light lineup is rebuilt around new palettes, the hardcoded cyan family now rides theme tokens, status colors are tuned per palette, the Monitor charts follow the active theme, and the original saturated stock look (Vivid) becomes the default light palette.

### Added

- **Light palettes: Ash, Silver, Clay.** Ash is a gray-ground/white-card look with near-black ink; Silver is a flat monotone built around a user-sampled #c2c4c7; Clay is warm greige with a cocoa-brown accent. With Nord Light and Solarized Light the light lineup is six palettes; Soft Light, Rosé Pine Dawn and Latte were dropped in the consolidation. (f363017d, aab960b2, ae24f870, 24a5f439, d8bc1177)
- **Per-theme accent and status tokens.** A global sweep replaced hardcoded cyan classes with `--color-accent` (tags, markdown links, inline code, status maps, nav chrome, chat surface, glows), and `--color-ok`/`--color-danger` let each palette carry its own green/red: Solarized uses its cyan for ok (the olive read as mustard next to the blue accent), Clay warm moss + brick, Silver grayed spruce + oxide red, Soft Dark its One-Dark terminal table. Values contrast-checked ≥3:1 against page and surface. (c8186e2e, 6390df14, 00cd48b7, d31cda1b, 8296587d, 4e73e7f9, 03a6fbf4)
- **Theme-aware Monitor charts.** Storage-donut segments read the same tokens as their legend dots (the ring previously hardcoded bright Tailwind hexes — on Clay it drew cyan next to a cocoa legend dot), categorical hues are muted per palette via `--chart-mute`, and the usage bars' warning states ride the attn/danger tokens. (6ee2126e)

### Changed

- **Vivid is the stock light palette; Light retired.** The pre-token stock look (cyan-500 accent and fills, cyan-600 bubble, green-500/red-500 status) now lives directly in `:root`, verified hex-for-hex against the pre-token commit. The retired Light preset's AA-tuned green/red live on in Ash; stored `vivid`/`light` selections keep rendering identically. (91a83f9f, 7eb2661e, 85bccb87)
- **Docs.** Getting-started rewritten against the current UI (en + zh, unified structure); README restructured into flowing prose. (48cebf52, 2a3965b1, d00bb1c7)

### Fixed

- **Tag chips and links rendered unstyled** — the accent sweep referenced `.text-accent`/`.accent-tint-15` utilities that were never defined, so chips lost their background and text color. (29bcd5a9)
- **Solarized Dark dim/hint text below 3:1** — lifted to 3.2:1, the one sub-3:1 text tier in the lineup. (05b63b00)

## [0.16.0] - 2026-08-21

Assistant character release (experimental). The UI layer for the attention job engine that shipped in v0.15.1: an orb assistant with an animated face, a speech-bubble chat that turns natural-language requests into attention jobs, and a character-skin system. Off by default — enabled via an Experimental toggle in Monitor > Display.

### Added

- **Assistant character (experimental, off by default).** An orb FAB with an animated emoji-style face (Fluent/Noto-family styling): pointer-tracking pupils, a celebration when a job fires, and rect-based parking that keeps out of the composer and nav. Tapping toggles its speech bubble — the FAB never navigates. The bubble chat creates attention jobs (reminders, state watchers, schedules) through the backend compiler, shows inline job proposals with previews, and manages existing jobs. Skins: preset faces plus Opus-generated custom characters (new chargen endpoint). (e6cb58bf)
- **Kill switch.** With the toggle off, the corner button is the classic unread FAB — cyan count badge, tap opens the oldest unread chat, long-press opens split screen — and the bottom-nav unread badge stays classic red. The toggle swaps the two subtrees live.

## [0.15.2] - 2026-08-21

Unread-badge reliability fix.

### Fixed

- **Unread badges could silently diverge from the agent cards.** The unread FAB and bottom-nav badge read a WebSocket-only map; if the socket died without reconnecting, badges froze at a stale total while the agent cards (5s HTTP polls) kept showing fresh counts. The badge total is now derived from the same list payload the cards render — every agents fetch feeds the shared unread state — with a visibilitychange resync covering the laptop-sleep case on routes with no list mounted. Event-driven only, no new polling. (5be01a32)

## [0.15.1] - 2026-08-21

Backend-only release: the attention job engine, a pluggable (trigger x action) automation layer for the orchestrator. No UI ships in this release — jobs are managed through the REST API (`/api/attention/*`), including a conversational endpoint that compiles natural-language requests into jobs. The assistant frontend built on top of this engine is being polished separately.

### Added

- **Attention job engine.** One `AttentionJob` row = one trigger x one action, both resolved through pluggable registries. Triggers: `at` (one-shot), `every` (interval, rate-floored), `signal` (conditions over named app-state signals, with `became` edge semantics and per-job cooldown so state watchers fire on transitions instead of spamming), `probe` (webhook). Actions: `notify` (web push), `message_agent`, `dispatch_task`, `run_prompt`. Evaluation rides the existing 2s dispatcher tick and delivery reuses the app's existing paths (notify.py, the probe wake path, task_service) — no new scheduling machinery. `daily_at` schedules are local wall-clock with an optional weekdays filter, and previews are backed by the real trigger arithmetic. A `/chat` endpoint compiles natural language into job definitions via `claude -p`; job firings broadcast an `attention_fired` WebSocket event. Ships with a 59-test suite. (0e6d1d24, b57537f7, 3f5f119e, bdc024d6)

## [0.15.0] - 2026-08-21

Theme release. The app gains a theme system: five preset palettes beyond the stock Light/Dark, a custom theme editor, per-palette user-bubble colors following messenger conventions, and a terminal overlay that follows the active theme. Also a set of smaller fixes: UTF-8-pinned telemetry file IO, WebSocket forwarding for port-preview cards, keyboard-focus delegation for sandboxed preview iframes, log rotation for the frontend/kb debug logs, and an mcp<2 dependency pin.

### Added

- **Theme palettes.** Soft Dark, Solarized Light, Solarized Dark, Nord, and Everforest join the stock Light/Dark. Each palette is a `theme-<id>` token-override class layered over its light/dark base, so every existing `dark:` Tailwind variant keeps working; glass surfaces, e-ink mode, and reduced-transparency fallbacks retain their existing precedence. The picker lives in Monitor > Display as swatch cards; picking a palette also switches to its base, and the sun/moon header button flips between the palettes chosen for light and dark. The `index.html` init script restores the palette class pre-paint. (2d67946b, 0a25910d, 113c8863)
- **Custom theme editor.** Six core colors (background, card, heading text, body text, border, user bubble) plus a light/dark base; the remaining ~20 tokens derive automatically, compile to CSS, and inject ahead of the bundled stylesheet. The editor mirrors whichever palette is selected — with a preset active it shows that preset's colors, and the first edit forks them into the Custom palette. (b065453a, 0f253635)
- **Per-palette user chat bubble.** Bubble colors are tokenized (`--color-bubble/-ink/-dim`) and follow messenger conventions: light themes keep a saturated blue bubble with white ink; dark themes use a deep desaturated hue with off-white ink pulled toward each theme's body color. Source chips in the shared timestamp row now branch on message side, fixing agent-side chip readability in light mode. (7b486d20, 2c9b4088, d71cefdb, 3a336b0e, 2c1afc04)
- **Themed terminal.** The attached-terminal overlay resolves its xterm.js theme from the active palette — canonical ANSI-16 tables for Solarized, Nord, and Everforest, GitHub Light/Dark for the stock palettes, derived colors for custom themes — and hot-swaps it if the theme changes while open. The overlay chrome (header, reconnect banner, mobile key bar) uses theme tokens instead of hardcoded dark colors. (f7590bb6)

### Fixed

- **Telemetry file IO pinned to UTF-8.** CJK-locale Windows read `package.json`/`config.yaml` with the locale codec, reporting version "unknown" and silently ignoring the config opt-out. (de2c548e)
- **Port-preview WebSockets.** The frontend dev/preview proxy forwards `/api` with `ws: true`, so port-preview cards' WebSockets connect. (fc9983ee)
- **Sandboxed preview iframes** get keyboard focus delegated, so typing works without tapping inside first. (77b3bba6)
- **Debug log rotation.** `frontend-debug` and `kb-debug` logs size-rotate (20 MB x 3) and are covered by the truncate endpoint; the frontend debug logger no longer propagates to the root logger. (0548246c, 49f4a86f)
- **mcp pinned below 2.0** — SDK 2.0 removed `mcp.server.fastmcp`, breaking MCP server startup. (dc192b48)

### Changed

- **Git identity migration.** Managed repos with the legacy "AgentHive" committer identity migrate to "Xylocopa" on startup; `GIT_USER_NAME` env documented. (20f0861a, 367dfd55)

### Fixed

- **Agents still committing as `AgentHive`.** Pre-rebrand orchestrators wrote `user.name=AgentHive` / `user.email=agenthive@localhost` into each managed repo's `.git/config` on merge; the rebrand changed the code but not configs already on disk, so agents (and their worktrees, which share the parent's config) kept authoring commits as AgentHive. Startup now rewrites that exact legacy identity in every DB-known project repo to `Xylocopa <xylocopa@localhost>` (idempotent; user-set identities untouched). Author name is now overridable via `GIT_USER_NAME`, alongside the existing `GIT_USER_EMAIL`.

## [0.14.0] - 2026-07-24

Conversation branching release. A chat message can now be forked into a new agent that inherits the full conversation — including tool inputs/outputs and file-state context — by truncating and resuming the underlying Claude Code session transcript. Also fixes the localStorage quota exhaustion that silently dropped chat drafts and voice transcripts on long-lived installs.

### Added

- **Diverge conversations.** Double-tap a chat bubble → the action menu gains a split-arrows button that forks the conversation at that message into a new agent. The source session JSONL is truncated at the message, re-keyed to a fresh session id, and resumed in a new tmux pane, so the branch replays the original transcript verbatim. On an agent reply the branch keeps that reply and continues after it; on a user message the branch cuts before it and the text prefills the new chat's composer for edit-and-resend. An optional purpose becomes the new agent's name, the Task title (panel attributes inherit from the source task), and the composer prefill. Pre-compact/clear sessions are searched too, so old messages remain forkable. Forked transcripts close with a standard CC interrupt marker, so agent status converges to IDLE through the normal JSONL-derived state machine with no out-of-band writes. (f77eb067, ce487d4e, 53e23579, 9f73fb31, e86f867c, cd7905e0)

### Fixed

- **localStorage quota exhaustion ("The quota has been exceeded").** The persisted detail caches (agent briefs, insight suggestions) grew one entry per agent ever seen and eventually filled the origin quota — from then on chat drafts, voice transcripts, and composer prefills were silently dropped. Persisted caches are now capped at the 80 newest entries, and draft/voice/prefill writes go through a quota-safe helper that evicts advisory caches (largest first) and retries; real drafts and auth state are never evicted. (22862189)

## [0.13.0] - 2026-07-24

Model refresh release. Claude Opus 5 (released by Anthropic this month at the same $5/$25 pricing as Opus 4.8) becomes the default model for new tasks and projects, the model picker is slimmed to current tiers, the effort picker regains the missing High level, and the background summarization prompts are retuned. Also restores the frosted-glass treatment on the nav and input bars that never rendered on Chromium.

### Added

- **Claude Opus 5 support** (`claude-opus-5`). Wired through the full stack: model picker, backend `VALID_MODELS` validation, pricing table ($5/$25 per MTok), 1M context-window limit for the context pill, and the MCP `task_create` model-selection guidance. (62270a45, 632a66e2)

### Changed

- **Default model is now Opus 5** for new tasks and projects (`DEFAULT_MODEL` / `DEFAULT_CLAUDE_MODEL`). Fable 5 still leads the picker visually but stays opt-in due to ~2x cost. Tests now assert the config constant instead of a hardcoded model id. (289d1a4d)
- **Model picker slimmed to five options** — Fable 5, Opus 5, Opus 4.6, Sonnet 5, Haiku 4.5. Opus 4.7 and 4.8 are removed from the picker but remain valid on the backend, so existing tasks/projects keep working and their tags keep proper labels via a legacy-label map. (b69ea27d, 6804a79d)
- **Effort pickers include High again.** All four selectors (EffortSelector, NewTaskPage, QueueCard, InboxCard) offered only Low/Medium/XHigh/Max; the backend always accepted `high`. (62270a45)
- **Summary prompts retuned.** Agent-insight extraction is tighter (max 8 items, one sentence each, drop anything obvious from the code); retry summaries are richer (5-10 bullets, ~1500 chars, with files touched, concrete failure evidence, and ruled-out dead ends) since they are the next attempt's only window into the previous one. (6ea85179)
- **OpenAI helper calls read `OPENAI_QUICK_MODEL`** (default `gpt-4o-mini`) instead of overloading `SUMMARY_MODEL`, which now exclusively selects the Claude model for `claude -p` background jobs. (a38b5b9c)

### Fixed

- **Frosted glass on nav + input bars renders on Chromium.** The `backdrop-filter` treatment silently never worked; fixed the root cause, tuned glass alpha to .65 light / .68 dark, and added a standalone `/glass-diag.html` device diagnostic. (aab41a04, 579637e8, a8c89e3b)

## [0.12.1] - 2026-07-18

Patch release hardening the v0.12.0 web terminal on mobile and fixing a chat-sync stall introduced by Claude Code's daemon-side auto-compact.

### Fixed

- **Chat sync survives daemon-side auto-compact.** Claude Code's daemon can compact a managed agent's conversation by forking it onto a new session id (`--fork-session --resume <current jsonl>`) with no agent header in the SessionStart hook; the orchestrator kept tailing the frozen pre-compact JSONL and the agent's chat silently stopped updating. The internal-worker classifier now surfaces the lineage `XY_AGENT_ID` and the resumed session parsed from argv, and when a fork resumes exactly an agent's current session the hook performs the same rotation as the in-process compact path and wakes sync. Verified live: replaying the fork hook rotated the stuck agent and imported the 60 missed messages. (321db643)
- **Terminal overlay auto-reconnects.** iOS suspends the WebSocket whenever the PWA is backgrounded, which previously left a stale frozen screen and a manual Reconnect button. Returning to the app now re-attaches immediately (visibilitychange), foreground drops retry up to 3× with backoff, and a 25 s ping keeps NAT/proxy idle timeouts away. Clean exits and errors still require manual reconnect. (5edcbbca)
- **No app bleed-through when the soft keyboard opens.** iOS scrolls the page to keep the focused input visible, so shrinking the overlay to `visualViewport.height` alone exposed a strip of the underlying chat page above the keyboard. The terminal pane now pins to the visual viewport (height + `translateY(offsetTop)`, tracking both resize and scroll) inside a full-screen backdrop that never resizes. (23b001d8)

## [0.12.0] - 2026-07-18

Interactive web terminal release. The chat header gains a terminal icon that attaches straight to the agent's live tmux session from any browser — phone included — over a new WebSocket PTY bridge. Also fixes CLI-session discovery misclassifying Claude Code's internal daemon workers as adoptable sessions.

### Added

- **Web terminal (tmux attach) in chat.** A terminal icon in the chat header opens a full-screen xterm.js overlay attached to the agent's tmux session via the new `/ws/terminal/{agent_id}` endpoint: a server-side PTY runs a dedicated `tmux attach` client, binary frames carry PTY output, JSON messages carry input/resize/ping. Closing the overlay only detaches that client — the session keeps running. `window-size latest` is set on attach so a phone-sized client doesn't shrink the desktop tmux view. Touch devices get an Esc/Tab/sticky-Ctrl/arrows key bar; visualViewport handling keeps the prompt above the soft keyboard; xterm.js loads lazily (~300 KB chunk) only when the terminal is opened; the overlay respects the iOS safe-area top inset. (87350f55, 905e5ef5, fbbe190a)

### Fixed

- **CLI-session discovery no longer flags Claude-internal workers.** Claude Code's daemon architecture (bg-pty hosts, `--fork-session` compact workers, subagents) runs pane-less claude processes whose SessionStart hooks look like a user CLI started outside tmux; they surfaced as adoptable "not in tmux" entries, and adopting one would kill a live internal worker and resume its session in a spurious tmux session. The hook now walks /proc lineage of the process owning the session id (exact argv-token match against a claude binary) — XY_AGENT_ID environment or daemon/bg-pty-host ancestry marks the session internal and skips the entry; `source="fork"` is never adoptable. (f670641d)

### Changed

- **Queued/scheduled message editing moved to the composer.** "Modify" on a queued or scheduled bubble loads the text into the bottom input bar instead of an inline bubble textarea, so the text stays visible above the mobile keyboard while editing. (29fa52f1)

## [0.11.0] - 2026-06-10

Interactive web-app preview release. Agents can now hand the user runnable deliverables — data explorers, 3D viewers, local dashboards — as tappable cards in chat, opening fullscreen in a sandboxed iframe with a built-in console drawer. Verified end-to-end with TensorBoard through the port proxy and an agent-built three.js exoplanet viewer on iPhone.

### Added

- **Web-app cards in chat.** New `webapp_present` / `webapp_list` MCP tools post `kind="webapp"` card messages and maintain a per-project registry (new `webapps` table) so later agents can find and reuse existing viewers. Cards are tool-driven only; plain-text `.html` paths no longer render run cards. (6c868bb1, bb5433e5)
- **Static app serving.** `/api/preview/t/{token}/{project}/{path}` serves project files for preview with a path-embedded, preview-scoped 12 h token, so relative subresources (`./app.js`, `./data.json`) authenticate without cookies. Responses carry a CSP `sandbox` header and `Access-Control-Allow-Origin: *`; served HTML gets an injected script that mirrors `console.*` and uncaught errors to the panel's debug drawer. (35fa749f)
- **Localhost port proxy.** `/api/preview/p/{sig}/{project}/{port}/{path}` reverse-proxies registered local services (TensorBoard, dev servers) with a stable HMAC capability prefix, WebSocket relay with subprotocol passthrough, a registered-port allowlist, and the orchestrator's own port denied. Cookie-session apps (wandb local, jupyter) are documented as `url` cards instead — the sandbox is credential-less by design. (6c868bb1, 41bc3c08)
- **Sandbox compatibility shims.** Injected into served/proxied HTML: in-memory `localStorage`/`sessionStorage` and no-op `document.cookie` (opaque-origin access throws otherwise), and a `Worker` wrapper that falls back to sync-XHR + blob URL when URL construction is blocked — required for TensorBoard's worker-based chart renderer. (bd2f85cb)
- README feature entry with a phone screenshot of the preview panel. (6763dbb5)

### Fixed

- Status signals only emit on genuinely-new turns, preventing re-fired side effects on replayed history. (3adba714)
- Drift audits exclude intentionally-unimported turns, removing false-positive purge warnings. (89c9e1d6)

### Changed

- **Auth: scoped tokens are rejected as session tokens.** `verify_token` now refuses any token carrying a `scope` claim, so a leaked preview URL can never grant API access; `decode_token` returns the verified payload for endpoint-specific checks. (35fa749f)
- **CORS: the literal `null` origin is allowed** (sandboxed iframes send it) with `allow_credentials=False`, and vite's own CORS middleware is disabled so `/api` preflights reach the backend instead of being answered with a rejecting allowlist. (bd2f85cb)
- Documentation sweep: README rewritten (351 → 213 lines, one home per fact), getting-started (en/zh) tightened, `agent-mcp-tools.md` updated with the probe and webapp domains, stale MCP tool list in ARCHITECTURE.md corrected. (20231530, 745faa4b)
- Orchestrator refactors: lookup-or-404 helpers replace 45 boilerplate sites, shared `build_task` extracted to `task_service`, PORT/default-model constants centralized, `_utcnow` deduplicated, dead code removed. (d1b8d59f, 02d5e4c9, 8edd9d36, 9a861d5b, 1ea9fc75)

## [0.10.15] - 2026-05-14

Memory-leak hunt release. Two OOMs on May 13 grew orchestrator RSS to 47.8 GB before the kernel killed the process — which took every tmux'd xylo session down with it. This release plugs five leak vectors found via a parallel multi-agent code audit, adds a `max_memory_restart` safety net so the next leak triggers a pm2 graceful-restart at 8 GB instead of a kernel global-OOM, and ships diagnostic infrastructure (size-bounded forensic log channels, a live `/api/debug/mem-introspect` endpoint, a header-pill memory-pressure indicator) so the next leak leaves a usable trail.

### Memory leak fixes

- **`_promote_ack_pending` / `_promote_ack_by_agent` never cleaned in `stop_agent_cleanup` / `error_agent_cleanup`.** The GHOST_DELIVERED instrumentation dict (added 2026-04-30) records ~500B–1KB per promoted message and was explicitly designed to "leave it in the dict so a late hook can still ack it" — but stopping or erroring an agent didn't drop those records. Across many sent messages plus agent churn this accumulated unboundedly. `stop_agent_cleanup` and `error_agent_cleanup` now pop from both dicts, and `_record_promote_for_ack` caps the per-agent queue at 256 entries so even long-running agents that never stop can't grow it forever. While in there, also fixed missing cleanup of `_generation_ids` and `_known_subagents`. (822edfa, b96870b)

- **`cc_session_reconcile.reconcile_all` shared one SQLAlchemy session across 500+ agents without flushing the identity map.** Each agent's `reconcile_agent` loads CCSession ORM rows into the shared session; at the 80k-JSONL scale the identity map accumulated tens of thousands of ORM objects pinned until the final commit. Now flushes pending writes and runs `db.expunge_all()` after each agent so memory tracks one agent at a time. Reconcile time grew from a few seconds to ~9 minutes for the 92k-JSONL scan, but RSS stays bounded. (822edfa)

- **`claude -p` insight/summary subprocesses had no concurrency cap.** Six call sites in `routers/{agents,projects,tasks}.py` spawned `threading.Thread(daemon=True).start()` per request. When many agents stopped at once each call buffered `proc.communicate()` stdout in memory, and concurrent runs stacked GBs — the ~10 GB sibling python process seen alongside the killed orchestrator at both OOMs. Replaced all six sites with `INSIGHT_EXECUTOR = ThreadPoolExecutor(max_workers=2)` so at most two claude subprocesses run concurrently and the rest queue. (822edfa)

- **`display_writer._pre_sent_index` not cleared when an agent was deleted.** Per-agent pre-sent message state stayed in the module dict indefinitely for deleted/permanently-removed agents. `delete_agent()` now pops the entry and discards the agent_id from `_pre_sent_index_ready`. (b96870b)

### Safety net

- **pm2 `max_memory_restart: '8G'`.** Steady-state RSS is ~200 MB so 8 GB is well above any normal spike. If a future leak passes that threshold pm2 graceful-restarts the backend instead of letting it grow until the kernel global-OOMs the whole user.slice (which previously took every tmux session down with it). Needs `pm-logrotate` module — installed and configured (50 MB × 4 retained = 200 MB per pm2 log stream). (5d66db3)

- **Leak-alert probe wakes the diagnostic chat at 5 GB.** RSS_WATCH posts to `XY_RSS_LEAK_PROBE_URL` (in `.env`, gitignored) once when RSS first crosses 5 GB so the diagnostic chat gets woken in real time, ~3 GB of headroom before pm2's restart kicks in. Single-fire by design; renew via the `probe_create` MCP tool. (c248047)

### Diagnostic infrastructure

- **`/api/debug/mem-introspect` endpoint.** Returns `/proc/self/status` (VmRSS/Peak/Anon/File/Threads), `gc.get_count/stats/total_objects`, top 20 object types by count, and sizes of every named in-memory cache we own (`_promote_ack_pending`, `_pre_sent_index`, `_translate_cache`, `_INSIGHT_RUNS`, etc.). `?collect=1` runs `gc.collect()` + `libc.malloc_trim(0)` first so the breakdown reflects retained memory not pending-sweep. Auth-exempt for shell access during an incident. (3b33133)

- **Four forensic log channels (internal-only, never reach the UI).** All write to `orchestrator.log` so size-bounded log rotation contains them:
  - `RSS_WATCH baseline` every 5 min logs the full memory shape (`rss/vm/peak/anon/file MB`) so the next leak leaves a curve to look back at — not just threshold crossings. Plus `RSS_WATCH: crossed N MB` on first cross of each threshold (200/500/1k/2k/5k/10k/20k MB) and `RSS_WATCH: jumped N MB in last minute` if growth exceeds 200 MB/min. (6949c9f)
  - `cc_session reconcile … took=Xs rss=A→BMB delta=+CMB` every reconcile cycle. (65823d8)
  - `claude_subproc <label> rc=X took=Ys stdout=NB stderr=MB` for every `claude -p` subprocess (claudemd_refresh / progress_summary / agent_insight / retry_summary). (65823d8)
  - `HOOK_HTTP_IN body=NKB` on every hook, plus a loud `HOOK_BIG_BODY` warning if any single hook posts >1 MB. (65823d8)

### UI surface

- **Header pill turns amber/red on memory pressure.** Previously only reflected `/api/health`, so it stayed green right up until pm2 killed the backend. Now also reads `sysStats.xylocopa.mem_mb` (orchestrator backend + child subprocess RSS, polled every 60s by `MonitorContext`): `>1 GB` → amber `Mem 1.2 GB`, `>5 GB` → red pulsing `Mem 6.4 GB`. Tooltip shows the exact number. Both `PageHeader` and the in-chat pill in `AgentChatPage` updated. (597677d)

### Log size + tail-read

- **Size-bounded log rotation.** `log_config` switched from `TimedRotatingFileHandler` (daily, 7 backups, no size cap — chatty days hit 50 MB+) to `RotatingFileHandler` (50 MB × 4 backups = ~200 MB per stream). `pm2-logrotate` module installed with the same shape so `backend-pm2.log` / `backend-pm2-error.log` can no longer balloon to 450 MB. One-time cleanup of stale logs (`kb-debug.log`, `server.log`, pre-rotation pm2 backups): `logs/` went from 1.2 GB to 139 MB. (19e12a2)

- **`get_recent_logs()` tail-reads.** Was `f.readlines()` of the whole orchestrator.log on every `/api/logs` poll — 50 MB allocated per request. Now seeks to the last 2 MB and decodes only that window. (19e12a2)

## [0.10.14] - 2026-05-12

Frontend polish release: markdown tables get a fullscreen preview, mobile-landscape regression on the code-copy + table-expand buttons is fixed, and native text selection inside expanded inbox cards now survives clicks.

### Frontend

- **Markdown tables: expand-to-lightbox button.** A small `Maximize2` chip top-right of every rendered table (mirroring the code-block copy button) opens a centered lightbox showing the full table at larger padding / text-sm via `createPortal`. Backdrop click and Escape both dismiss. Styled with app theme tokens (`bg-surface` / `bg-page` / `border-divider` / `text-label`) rather than the media-viewer's white-on-black, so it reads as an app modal in both light and dark themes. (30ecd6a)

- **Code-copy and table-expand buttons now show on touch devices in landscape.** The Tailwind `sm:opacity-0 sm:group-hover:opacity-100` pattern keyed visibility off viewport width (≥640px = hover-to-show). Phones in landscape passed that threshold and fell into the desktop branch, but touchscreens don't fire `:hover`, so the buttons stayed at opacity 0. Switched to `[@media(hover:hover)]:` so the hover-to-show behavior only applies to mouse-capable devices; touch devices (in either orientation, regardless of width) always show the button. (bd052f8)

- **Expanded inbox card: native text selection preserved.** Title and description `onClick` handlers called `placeCaretAtPoint` unconditionally, which collapsed any selection produced by drag, double-click (word), or triple-click (line). Now early-return when `e.detail > 1` or `getSelection().isCollapsed === false`, so native selection survives. Collapsed-state CSS `user-select: none` is intentional and unchanged. (665271e)

## [0.10.13] - 2026-05-12

Hook→sync flush race fix. The fixed 150ms post-hook sleep that preceded every `wake_sync` was racing with CC's JSONL flush — when the buffer flushed slower than 150ms, the wake saw "file unchanged", bailed, and the next attempt was up to 5 minutes away (POLL_INTERVAL). Result: visible message lag on a small but real fraction of hooks. Replaced with a two-phase wait that holds out for the actual content to land.

### Message sync

- **Two-phase JSONL flush wait.** `_await_jsonl_flush` now runs Phase 1 (fixed 150ms sleep, then size check vs the file size at hook arrival) and, only if file didn't grow, falls through to Phase 2 (watchdog listener for the next modify event, up to ~9.85s remaining budget). Total timeout 10s. Replaces the old `await asyncio.sleep(JSONL_FLUSH_DELAY)` pattern at all 8 hook sites (`session_end`, `user_prompt`, `stop`, `post_compact`, `tool_activity` PreToolUse + PreCompact, `session_start` /clear + managed).

- **Baseline is hook-arrival file size, not `last_offset`.** Unrelated housekeeping writes between the last sync and the current hook (e.g. earlier PreToolUse attachment entries — these alone account for ~36% of all JSONL entries) would inflate a `last_offset`-based check, causing a false-positive "flush observed" that misses the actual content the hook is signaling. Comparing against the size snapshot at function entry restricts the check to writes that happened *after* the hook fired.

- **Phase-outcome logging.** Each `_await_jsonl_flush` invocation now logs which phase caught the flush, elapsed time, and bytes grown. Phase 2 timeouts log at WARNING so slow CC flushes are surfaced.

### Observed impact

Compared 2572 hooks across 7 days of pre-fix logs vs 44 post-fix hooks:

| | OLD code (7 days) | NEW code (44 samples) |
|---|---:|---:|
| Hooks delayed >1s | 2.64% | 0% |
| Hooks delayed >5s | 2.29% | 0% |
| Hooks delayed >30s | 0.39% | 0% |
| Hooks delayed >2min | 0.12% | 0% |
| p99 hook→sync delay | 16,651ms | 593ms |
| max observed | 271,594ms (4.5min) | 593ms |

Visible-lag and stuck-until-manual-refresh message syncs are essentially gone in observed samples. Post-fix p99 sits at ~0.6s; remaining tail above that would require a CC flush >10s, which has not been observed.

## [0.10.12] - 2026-05-12

Interactive-card pipeline cleanup. Three coupled changes turn the permission / AskUserQuestion / ExitPlanMode handling into a flatter design where JSONL is the single source of truth for what Claude actually received, the unworkable `Notification(permission_prompt)` → ghost-card path is removed, and UI-vs-JSONL disagreements surface as a side-channel SystemBubble rather than silently overwriting card metadata.

### Interactive cards

- **Ghost permission cards removed.** xylocopa previously subscribed to the CC `Notification(permission_prompt)` hook in an attempt to catch native permission prompts that bubble up from subagents running under `--dangerously-skip-permissions`. The Notification payload doesn't carry `tool_name` or `request_id`, so the rescue produced unanswerable cards labelled `tool_name="unknown"` and never actually surfaced live subagent permissions. Database scan shows 5 such cards in the prior 6 weeks, none corresponding to an active subagent permission request. The subscription, handler, and subprocess-filter exception are gone; the real permission gateway (PreToolUse + PermissionManager) is untouched.

- **JSONL is authoritative for interactive answers.** The merge step that previously kept a DB-side answer when JSONL recorded a dismiss (`User declined` / `Tool use rejected` / `The user doesn't want to proceed`) is removed. When JSONL has a non-null answer it now always wins; the DB still contributes `selected_index` / `selected_indices` since CC's tool_result doesn't carry numeric indices.

- **Multi-question AskUserQuestion fallback dismisses the picker.** When `PermissionManager` has no live hook request (e.g. orchestrator restarted between question and answer), the tmux-keys fallback used to replay `Down × N + Enter` for each question, but multi-question pickers need per-question navigation that can't be reconstructed from the final question's request — the previous code corrupted earlier answers and CC wrote `User declined`. Single-Q fallback is unchanged. Multi-Q fallback now sends `Escape` to dismiss the picker and returns 503 so the user can re-answer in TUI. ExitPlanMode is untouched — its single Enter is reliable.

- **UI / JSONL answer mismatch surfaces as a SystemBubble.** A read-only sweep at the end of each sync compares each interactive item's JSONL answer against the DB's stored answer. When JSONL is a dismiss-pattern and the DB has a real UI selection, a SystemBubble is emitted: `Selection didn't reach Claude (got "...")`. The card's metadata is not mutated — the card continues to render the user's selection, the sys bubble below records what Claude actually received. Dedup is per `tool_use_id`.

### Backend

- tmux launch path now does a preflight check and logs `resume_agent` exceptions explicitly.

## [0.10.11] - 2026-05-11

Cert management on `/cert-guide` is now idempotent and the PWA service worker no longer caches `index.html`, eliminating the failure modes that surface as "Load failed" / "Reconnecting to server..." after a cert regeneration. Existing PWAs auto-clear their caches on first load (CV `v3` → `v4`); no manual action required for the upgrade itself.

### ⚠️ If anything looks off after upgrade

Clear your browser's site data for the host once (Settings → Privacy → site data → Remove). **Your login state and preferences are preserved** — the cleanup only touches the Service Worker registration and the Cache API (HTTP response cache). `localStorage` (auth token, route memory, theme), `sessionStorage`, and `indexedDB` are untouched.

This is the same one-shot cleanup the new CV `v3` → `v4` check performs automatically; doing it manually is only needed if the auto-trigger didn't fire (e.g. the tab never reloaded after the SW upgrade).

### Certificate flow

- `/cert-guide` has a new "Step 1: Regenerate Certificate" section. The user confirms the IP the browser is currently using (auto-filled from `window.location.hostname`) and clicks Regenerate. The backend signs a fresh leaf with mkcert directly.
- Regeneration is idempotent: if the current cert's SAN matches the requested set exactly, the regeneration is skipped (`{skipped: true}`). The UI shows a green "Already in cert" badge and the button switches to a disabled "No regen needed" state in that case.
- Empty-body `POST /api/cert/regenerate` now returns 400 instead of falling back to `hostname -I` auto-detection (which silently missed tailnet-shared IPs and locked those clients out).
- Added `GET /api/cert/info` returning just the current SAN (IPs + DNS) — used by cert-guide to drive the coverage badge.
- Removed `tools/ensure-cert.sh` and its `openssl` fallback (the fallback would silently rotate the CA, a worse failure mode than failing loudly on missing `mkcert`).

### Service worker

- `registerType` switched from `'prompt'` to `'autoUpdate'`. Paired with `skipWaiting: true` and the newly-added `clientsClaim: true`, this resolves the previous contradictory configuration where new SWs activated immediately but never claimed existing tabs.
- Dropped `html` from precache `globPatterns` and set `navigateFallback: null`. Navigation requests now flow through a `NetworkOnly` runtime route, so TLS / cert failures surface as the browser's own warning page instead of being masked by SW-served stale HTML.
- Bumped cache version `CV` from `v3` to `v4` — old installs auto-unregister all SWs, clear all caches, and reload once on next load.
- Added self-heal script in `index.html` (capture-phase listener for `/assets/*.{js,css,mjs}` load failures → SW unregister + cache clear + reload, session-storage gated to prevent loops).

### cert-guide layout

- Switched the page container from `flex items-center justify-center overflow-y-auto` (well-known flexbox-scroll bug that clipped tall content) to top-aligned scroll with a fixed backdrop.
- Added `paddingTop: max(2rem, env(safe-area-inset-top))` and matching bottom padding — iOS Dynamic Island / notch and home indicator no longer overlap content.

### Frontend (unrelated to cert/SW)

- Glass surfaces default to opaque (drop `backdrop-filter`); `.glass-bar-nav` retains the semi-transparent treatment.
- Scroll-to-bottom FAB rendered opaque.
- formatters: `.tex` and `.bib` files recognized as agent attachments.

### Documentation

- Probe feature documented in README; "What's New" link added to top navigation.

### Upgrade notes

PWA caches are invalidated automatically on first load after the upgrade. No manual action is required for the codebase upgrade itself.

If your self-signed cert was regenerated during the upgrade window and the mkcert CA root is not installed on your client device, you may need to re-accept the cert once via Safari's URL bar warning page. This is unrelated to the release.

## [0.10.10] - 2026-05-10

A focused release covering the new probe → chat wake-up flow, interactive-card surface alignment (preview, push body, unread accounting), and a handful of polish fixes for defer expiry, insights caching, and the git tab.

### Features

- **Probes** wake a target chat when an external webhook fires. Probes share `source=web` and are identified by `metadata.probe_id`. They auto-expire when the agent transitions to STOPPED/ERROR, drop their dedicated notify channel in favor of the standard chat path, and the envelope contract has been hardened against a sync whitelist regression. Pre-sent dedup now includes `source=probe` so duplicate webhook fires no longer race the dispatcher. (0e48b67, c858555, 0f1d7f3, 7b11937, 81734b1, cd826ac)

### Interactive cards

- AskUserQuestion / ExitPlanMode / Permission cards now bump `unread_count` to mirror stop-hook behavior — previously these blocking cards left the agent at zero unread despite waiting on user input. Native-permission unread bump is scoped inside the try block so a DB write failure no longer fires a stray push without a persisted card. (c938774, de33a6a)
- Last-message preview no longer falls through to "No messages yet" when the latest turn is an interactive card with empty content — synthetic preview now extracts the question / plan text from metadata. (675e4c8)
- Preview tag and push body unified across all three card types as `[interactive cards] {content}` so the inbox row, push notification, and chat list stay aligned. (4e9db7b)
- Removed the 10-min stale-EXECUTING fallback that flipped agents to IDLE while a long AskUserQuestion or ExitPlanMode was still pending — JSONL is now the sole source of truth for IDLE / EXECUTING. (e3b46c8)

### Defer

- `deferred_to` clears on expiry via the dispatcher tick instead of requiring a manual sweep at message dispatch time. (f9587ae)
- Defer-sweep coalesces N `task_update` broadcasts into a single `tasks_invalidated` event, cutting the WebSocket fan-out when many tasks expire in the same tick. (f14149d)

### Frontend polish

- Insights: persist `briefCache`, history cache, and pending suggestions to remove the entry flicker and ProgressSuggestionsCard delay. (d499209, 6f9a97c)
- SendLaterPicker: default to today + current time on open; minute step now ±1; value cells are directly editable. (2dd8ffc, 3b4e414)
- `notify_at` icon unified to `lucide:Bell` across all surfaces. (b5a0fc0)
- Git tab: auto-refresh on tab activate plus an explicit manual refresh button. (5fa5c64)
- Refresh icon spin direction now matches the arrow direction. (f092c27)
- E-ink mode: restore saturated highlight on popover primary buttons that lost it in a prior pass. (5fc5fd3)

## [0.10.9] - 2026-05-08

### Fixed

- **Agents page no longer shows stale unread / message preview for 5 s after returning from background.** `AgentsPage.jsx` activate effect was setting up a `setInterval(POLL_INTERVAL=5000)` without an immediate first call, so resuming the PWA from background (or switching to the Agents tab from another tab) left the list rendering whatever data was last fetched before the page went idle — typically up to 5 s out of date — even though the push notification had already arrived and the DB had the new state. The mount-time seed (`seededRef`) didn't cover this path because it persists across activations. Activate now fires `pollTick()` and `loadUnlinked()` immediately before installing the interval, dropping the worst-case stale window from ~5 s to one network round-trip (~50 ms). MonitorContext's separate 2 s warm-up `fetchAgents` doesn't help here because it writes to its own state (used by MonitorPage), not the AgentsContext store.

## [0.10.8] - 2026-05-08

Maintenance release. Two real bugs surfaced from chasing visual glitches in the interactive cards: a static `bg-hover` utility was missing (so the "selected" fill on Question / Permission / Plan cards was transparent for many iterations), and Tailwind v4 doesn't generate alpha modifiers for `@layer utilities` custom classes — so `border-divider/60`, `text-dim/50`, `border-edge/40` etc. silently fell back to `currentColor`, which is what the dimmed borders looked "near-black". Backend side: the 150ms timer that woke the agent dispatcher after JSONL flush was replaced with a watchdog-driven event, and PostCompact status flips now stop lying via the rotation path. Other touches across lightbox/media handling, cert-install flow, scheduled-message editing, and insight bubble plumbing.

### Interactive cards

- Watchdog-driven JSONL flush wake replaces the fixed 150ms `_delayed_interactive_wake`; agent dispatcher and `routers/hooks.py` now subscribe to real flush events (caught 111 ms / 204 ms in production)
- Insights bubble state machine simplified to backend-truth-only; full WS plumbing for apply/discard with persisted confirmation
- Add static `.bg-hover` and `.border-ring-hover` utilities so the selected-state fill and the option/tick borders actually render
- Replace `border-divider/60` and `text-dim/50` (Tailwind v4 doesn't compile alpha modifiers on plain @layer utilities) with `border-ring-hover` and `text-faint` across QuestionBubble / PermissionPromptBubble / PlanBubble dimmed and locked branches
- Iterated through cyan-tinted cards, gray cards, borderless layouts, and outlined idle / filled selected before landing on the current ring-hover unification

### Compaction

- PostCompact: separate drain kick from status-flip gating; manual PostCompact drains pending queue after IDLE flip
- Compact status reads trigger from PostCompact body (drop ctx stash); `_rotate_agent_session` preserves `compact_trigger` across rotation
- Compact / clear status: stop lying via `_rotate_agent_session`

### Media / lightbox / project browser

- Lightbox: cache-bust on open + 404 fallback; two-stage error retries the original URL before declaring missing; drop unreliable onError → "missing" overlay; manual refresh button; drop cache-bust on video to prevent playback restart
- Project browser: skip cache-bust on video/audio to match lightbox; show missing-file card when viewer file is gone
- Media: retry on missing-file cards; extract shared file-existence + cache-bust primitives
- Backend `files`: extend exists-batch to accept upload paths
- SW: exclude `/api/*` from navigation fallback
- Missing-card: drop redundant retry icon — whole card is the action

### Install flow

- Cert-guide: native iOS Add-to-Home-Screen flow replaces the webclip dance; cert download opens in new tab to keep the page alive, then routes back via flag

### Scheduled / queued messages

- Inline edit for queued and scheduled bubbles with transparent auto-grow textarea; popover save/cancel/time
- Grid-mirror so view↔edit wrap identically
- Move 📅 reschedule into the main action menu
- Scheduled bubble shows relative countdown like deferred

## [0.10.7] - 2026-05-05

Patch release covering the file-attachment UX rework: missing-file detection, batch existence probing, and a single universal download path.

### File downloads

- Collapse `downloadFile` to one synchronous `<a href="…?download=1" download>` click. The backend's `FileResponse` already streams from disk in 64 KB chunks with Range support and emits `Content-Disposition: attachment`, so the browser owns progress, pause/resume, and disk writes — no JS Blob, no size threshold, no platform branching. Net −125 lines across `api.js`, `FilePreview`, `ImageLightbox`, `ProjectBrowserModal`.
- Strip `?token=…` from the URL before `parseFileUrl` matches it, so `exists-batch` resolves the actual filename instead of `<path>?token=…`.

### File existence probing

- Replace per-attachment HEAD probes with `POST /api/files/exists-batch`. FastAPI doesn't auto-register HEAD on a GET route, so every probe was returning 405 and marking attachments as missing. The batch endpoint takes `[{project, path}, …]` and returns `{exists, size, mtime}` per item in one round-trip.

### Missing-file UI

- Render a muted `[missing]` card when the resolver returns `exists: false`, instead of `[ext]` plus broken download/copy buttons. Doc-group rows probe each path independently via the shared batch result.
- Two-stage image error: fall back from `/api/thumbs/` to full-res before showing the missing-file card; videos fall through to missing if the thumbnail 404s.

### NewTask redesign

- Drop the title input — titles auto-generate via `gpt-4o-mini` from the prompt body (≤ 50 chars / ≤ 15 CJK, language-matched, anchors preserved).
- ⌘+Enter dispatches; the launch button stays mounted and greys out when no project is selected. The project-miss highlight reuses the bookmark-flash CSS class.
- Simplified icon bar: drop reminder / quick-save / inbox buttons, add a swipe-down hint, restore the inbox button next to launch.

### Misc

- Generate video thumbnails via `/api/thumbs` ffmpeg frame-grab, cached next to the source under `.thumbcache/`.
- `flash-cyan` keyframes match the bookmark breath (0.75 brightness, 0.85 saturate, 1 s × 2) and dim the selector itself rather than an outer ring.

## [0.10.6] - 2026-05-05

This release improves the in-app file viewer and preview experience: inline rendering for media/PDF, video thumbnail generation, iOS-compatible mp4 handling, and graceful fallbacks for missing files.

### Frontend

- FileViewer: render videos / images / audio / PDF inline by extension
- FilePreview: HEAD-probe doc/generic/group cards for missing paths and show a muted "missing" card when the thumb 404s
- FilePreview: move missing-file early return below `useCallback` to keep hook order stable
- TasksPage: drop gradient / shadow / `transition-all` on the AI button to avoid a GPU compositor layer
- download: guard against duplicate `share()` calls
- formatters: recognize Office formats (xlsx/xls/docx/doc/pptx/ppt) as agent attachments

### Backend

- `/api/thumbs`: generate video thumbnails via ffmpeg frame grab
- files: transcode mp4 to an iOS-compatible profile when codec / level is unsupported
- files: remux non-faststart mp4 on demand for iOS playback
- browse: remove the 512 KB file size cap

### Cleanup

- drop the attempt-1 download guard and rename the mp4 lock dict

## [0.10.5] - 2026-05-04

### Fixed

- **Voice transcription delivery hardening.** Several races could swallow a transcript when the user navigated between chats while a recording was finishing. Delivery is now atomic: `claimVoiceJob` makes IndexedDB the single ground truth (no parallel guard layers), `deleteVoiceJob` is awaited before `onTranscript` fires, transcript routing is bound to the recording's `persistKey` (so a stale tab can't claim a transcript meant for a newer one), an in-tab subscriber set delivers same-context transcripts without round-tripping the storage event, and final delivery now uses a `localStorage` draft instead of direct setState. Caller-side `recordingKey` verification added as a belt-and-suspenders guard. `feedbackVoice` pipeline + IDB job are dropped when the chat changes; `InboxCard` stops the active recording on collapse.
- **Bookmarks: deferred-delete avoids API thrash.** Per-message unbookmark now updates the local list immediately and defers the DELETE call until navigation away from the chat. `bookmarkedSet` reconciles pending deletes against the live list, and refreshes on cross-device `project_update` WS events so a bookmark removed on another device disappears here without a refetch.
- **Star unbookmark on list pages: same deferred-delete pattern.** Avoids an HTTP round-trip per tap when bulk-cleaning starred items.
- **Per-chat input state resets on agent change.** `ChatInput` and `useDraft` were retaining state across chat navigation when only the `agentId` (not the storage key) changed; both now reset/reload when their key changes, fixing stale draft bleed-through.
- **ESC key clears input via `C-u` instead of double-Esc.** Old flow (`Esc Esc + Esc`) was racy; single `C-u` is reliable.
- **Suppress Claude Code's "Resume from summary" menu on agent launch.** Menu was occasionally intercepting the first user message after a launch.
- **Startup no longer re-queues SENT-but-undelivered messages.** Previously the migrate path treated unread messages as undispatched and re-sent on next boot.
- **Startup no longer rebuilds the display file on every restart** — full rebuild was unnecessary now that incremental flush is the source of truth.

### Changed

- **Backend: `rebuild_agent` migration to `flush_agent` / targeted `_replace` appends.** `_rotate_agent_session` now uses `flush_agent`; sync compact path uses targeted `_replace` instead of a full rebuild; `PreCompact` flips agent status to `EXECUTING` so the compact window is visible in the UI. Removes the recurring full-display-file rewrites that previously fired on every compaction.
- **`/new` entry: long-press `+` opens "New Project"; short-press opens `/new/task`.** Reverts the brief `/new`-as-only-New-Project layout from earlier in this cycle. The plus button on the inbox/agents bar is now the affordance for both flows.

## [0.10.4] - 2026-05-04

Reliability fixes — three independent paths where the same content was getting re-injected into agents (or the wrong agents) without the user re-sending it. Each had been a known sharp edge that's now closed at the source rather than worked around.

### Backend — restart no longer re-dispatches sent-but-not-acked messages

Under the post-Phase-2 architecture, `status=SENT` in DB is only written *after* `send_tmux_message` returns OK, so a SENT-without-`delivered_at` row guarantees tmux already received it; `delivered_at=NULL` only means the agent's `UserPromptSubmit` hook hasn't fired (TUI modal, agent busy, agent crashed). The legacy startup migration kept moving every such row back into the pre-sent zone, where the next stop hook would re-promote it through `dispatch_pending_message` — observed in the wild as one user message dispatched 3× across 2 restarts before it was finally acked. The migration now leaves SENT rows alone; `CANCELLED` handling is unchanged.

### Backend — display files no longer rebuilt on every restart

`startup_rebuild_all` was forcing every active agent's display file through a full truncate + DB reflush + pre-sent re-append cycle on every server start. That cycle was what re-exposed the SENT-no-`delivered_at` rows above to the dispatch path (migration moves them back to queued → rebuild re-emits the queued line into the index → next stop hook picks them up). Files are append-only mirrors of DB state and stay consistent through the normal write paths, so the eager rebuild was defensive overkill. Compact and session-rotation paths still call `rebuild_agent` where it's actually needed (JSONL identity changes); the pre-sent index now loads lazily on first read.

### Frontend — voice transcript bound to recording's persistKey

`AgentChatPage` is reused across `/agents/:id` navigation (React Router doesn't remount on param change), so `persistKeyRef` and `onTranscriptRef` both flip to the new agent while the in-flight transcribe → refine pipeline keeps running. The old code delivered the final text to whichever chat happened to be visible. Snapshot `persistKey` at recording-start time, propagate it through `recorder.onstop` → save → transcribe → refine → deliver, and skip delivery if the snapshot doesn't match the current `persistKey` — leaving the "done" entry in IndexedDB for the recovery effect to pick up when the user returns to the recorded chat.

### Frontend — list-page unstar deferred until navigation

Tapping the inline star on AgentsPage / ProjectDetailPage rows used to fire `unstarSession` immediately, and the resulting `session_star_changed` WS event then patched `agent.starred=false` in the store, moving the row out of STARRED filter mid-tap (visible flicker). Lifted to a parent-page `pendingUnstars` Map flushed only on navigation away (`isActive=false` / unmount / project change); a re-tap before navigation cancels the pending entry — accidental taps are free to undo. Chat-page star toggle is unchanged (immediate). Reconcile clears stale entries when `agent.starred` flips externally.

### Backend — ESC clears input via C-u instead of Esc Esc + Esc

Stop-button-from-IDLE path swapped from `Escape Escape` + safety `Escape` to `C-u`, which clears the input line in one keystroke without the double-tap timing race that the previous combination relied on.

## [0.10.3] - 2026-05-04

Realtime sync fixes — close the WS gaps where mutations took up to 5 s to land on other tabs / devices because the page polls /api/agents (or /api/projects) every 5 s as the only convergence path. Several mutation endpoints emitted no WS event at all; star/unstar emitted one but the UI surfaces that show stars on agent rows weren't subscribed to it. Fixes here all converge on the same shape: emit on commit, subscribe on the source of truth.

### Backend — WS emits added on mutation

- `PUT /api/agents/{id}`: emit `agent_update` so deferred_to / muted / name flips propagate.
- `agent_update` payload: include deferred_to, muted, name (sparse; only when changed) so AgentsPage can patch without a follow-up GET.
- Mark-read endpoint: emit `agent_update` carrying unread_count=0.
- Project settings + task reorder: emit `project_update` / `task_update`.
- Star/unstar: targeted `session_star_changed` event (replaces the project_update path that forced AgentChatPage to refetch /sessions just to read one boolean).
- Bookmarks CRUD (POST /messages/{id}/bookmark, PATCH /bookmarks/{id}, DELETE /messages/{id}/bookmark): emit `project_update` after each commit.

### Backend — WS dispatch under sync endpoints

- `bookmarks` router endpoints are sync `def`, so they run in AnyIO's thread pool with no event loop. `asyncio.ensure_future` raised RuntimeError. Adopted the projects.py pattern: module-level _main_event_loop set during lifespan + `_emit_ws()` helper that uses `run_coroutine_threadsafe` (closes the coro if the loop isn't running yet to suppress "never awaited" warnings).

### Backend — session_star_changed payload

- Now carries `agent_id` (resolved via the same Agent.session_id == sid OR Agent.id == sid predicate as enrich_agent_briefs, covering legacy id-keyed stars). Lets AgentsPage patch the shared store keyed by agent.id without maintaining a session→agent reverse index on the frontend.

### Frontend — subscribe / patch

- AgentsPage `agent_update` handler: merge unread_count, last_message_preview, last_message_at, has_pending_suggestions, insight_status, deferred_to, muted, name when present. patchOne preserves keys the WS payload doesn't carry (sparse field semantics).
- AgentsPage: subscribe to `session_star_changed` → `patchOne(agent_id, { starred })`. Single patch updates AgentsPage rows AND ProjectDetailPage rows (both read from useAgents()).
- AgentChatPage: subscribe to `session_star_changed` for the chat-header star button (no /sessions refetch).
- AgentChatPage: subscribe to `project_update` for the chat-page sessions list. Hoisted above the agent_id guard since project-scoped events have no agent_id.
- ProjectDetailPage: subscribe to `project_update` → loadData (refreshes bookmarks + stats).

### Frontend — local-tap optimistic

- AgentChatPage star button: flip setStarred immediately, dispatch agent-star-changed for same-tab listeners, rollback on HTTP failure. Mute and rename were already optimistic; star matches now.

## [0.10.2] - 2026-05-03

### Fixed

- **Android PWA app icon now displays correctly.** Manifest icons previously pointed to local URLs (`/icon-192.png`), which Google's WebAPK minting server can't reach when the host is a private Tailscale or LAN IP — the launcher then fell back to "first character of host" (e.g. "1" for `100.x.x.x`). Manifest icons now point to a public jsDelivr CDN mirror of the GitHub release tag, which the minting server can fetch over the public internet. The version is read from `frontend/package.json` at build time so each release pins to its own immutable icon set.
- **iOS Safari "Add to Home Screen" without mobileconfig** also affected by the same private-cert fetch issue. `apple-touch-icon` link in `index.html` now uses the same jsDelivr CDN URL (with `__APP_VERSION__` injected at build time via a small `transformIndexHtml` plugin), so iOS users who skip the Web Clip flow get the bee icon instead of a generic placeholder.

### Added

- **Android-aware cert-guide page.** `/cert-guide` detects the platform from UA and shows the appropriate install steps. Android Step 1 covers the actual Android cert-install path (download `.crt`, set screen lock first, Settings → Security → Encryption & credentials → Install a certificate, with a note that path varies by ROM and Settings search works). Android Step 2 covers PWA install via Chrome menu, and uses `beforeinstallprompt` to surface a one-tap install button when Chrome fires it. A manual iOS/Android toggle at the top of the page lets users override detection.
- **`tools/bump-version.sh`** — bumps version across both `package.json` files, inserts a CHANGELOG stub, commits, and creates an annotated tag. Prints next-step reminders, including that the tag must be pushed before the build is shipped (jsDelivr won't serve icons from an unpushed tag).

## [0.10.1] - 2026-05-03

### Added

- **E-ink mode: two-finger horizontal swipe to page-scroll the chat.** Left swipe = page down, right swipe = page up. Saves the user from dragging the scrollbar on slow-refresh e-paper panels.

### Fixed

- **E-ink swipe gesture not firing.** `touchend` fires once per finger lift, and the handler was nulling `touchState` on every intermediate fire — so a 2-finger swipe only worked if both fingers happened to lift in the same frame. Now waits for `e.touches.length === 0` before processing, and preserves the original start point if a second finger lands mid-gesture.

### Changed

- **Skeleton cleanup, round 2.** `GitPage` and `ProjectDetailPage` were still flashing ghost shapes in the body during data loads (commit-row placeholders, branch pills, agent-row cards). Body region now stays empty during load, matching the prior simplification of `ChatSkeleton` / `ProjectDetailSkeleton` / `TaskDetailSkeleton` / `RouteFallback`. Header chrome (Git tab pills) preserved.

## [0.10.0] - 2026-05-02

### Added

- **Context usage pill** on the chat header. Live per-agent context-window meter with a tap-to-expand breakdown (system / tools / MCP / messages / cache split, free vs. used). Counts come straight from the Claude Code session JSONL, not estimated. Inline suggestions appear when usage gets high. Pushed over WebSocket and persisted on the agent row so the value paints immediately on chat open. Resolves [#3](https://github.com/jianpengyao/xylocopa/issues/3) point 1.
- **System / meta-agents on `.xylo-internal`.** System-level sessions (Task-AI, merge agents, insights generation, etc.) are now hosted on a synthetic `.xylo-internal` project placeholder — they no longer need to be bound to a real project to run. Templates (`CLAUDE.md`, `PROGRESS.md`, agent-hooks JSON) moved to `.xylo-internal/templates/` and loaders fail-fast if `PROJECTS_DIR` is unset. Resolves [#3](https://github.com/jianpengyao/xylocopa/issues/3) point 4.
- **E-ink display mode.** Manual toggle in **Settings → Display**, plus user-agent auto-detect for BOOX / Onyx / Kindle / Bigme / Hisense / Meebook / iReader. Flattens glass surfaces to a single page color, collapses colored badges/tags to grayscale, switches saturated bubbles to outlined style, drops gradients, and bumps secondary-text weight for readable contrast on e-paper. Includes an `?eink-diag=1` overlay for on-device detection debugging and an auto-fullscreen step on first toggle.
- **Subagent visibility.** Sub-sessions spawned via Claude Code's `Agent` tool are now discovered under `<session>/subagents/` and surfaced as a Task → Xylo session → CC session → Sub-session hierarchy in the UI; receiver-side filter on the Agents page hides synthetic subagent rows from the main list while preserving the parent linkage in chat.
- **Lifetime cost tracking** for xylo-agents. Per-agent cumulative spend, deduped by message id (so resumes don't double-count), with corrected Opus prices and 5m / 1h cache-read split.
- **Task graph visualization** on the project dashboard, with task chips on the graph tab.
- **Bookmarks (continued from 0.9.x).** Project rename data-migration chain now includes `bookmarked_messages` (FK deferred for safe rename).
- **Frame-by-frame DOM mutation logger** (`frameLogger.js`) for diagnosing UI flicker.

### Performance

- **Chat-page open is materially faster.** Parallel fetches in place of serial waterfalls; hover prefetch on agent rows so the next chat is warm by the time you tap; idle-prefetch of heavy lazy chunks (chat / project / task / new-task) so route transitions don't pay the chunk-download cost; `briefCache` so detail pages paint the real header from cached project/task data instead of showing a centered spinner.
- **Route-aware skeletons** replace top-level "Loading…" spinners on main tabs. Skeletons leave the middle blank while keeping header + composer chrome, so the chat shell paints instantly.
- **Keep-mounted main tabs.** Inbox / Projects / Agents / Git / Monitor stay mounted across navigation (visibility toggle instead of `display:none` / unmount), eliminating the loading-flash on tab switches and re-fetch-on-return.
- **ESC endpoint.** Latency cut from ~1.4s to ~570ms; double-tap Esc + safety Esc replaces `C-l`; 100ms buffer before status flips to IDLE and dispatch fires.
- **Context-usage value paints immediately on chat open** — persisted on the agent row + early `setLoading(false)` so the pill doesn't hold up the rest of the header.
- **Faster agent launch + thread-safety hardening** (carried in from 0.9.6 / 0.9.7 work and stabilized this cycle).

### Changed

- **AgentsContext / context-provider refactor.** Folders, inbox-tasks, agents, and health-status polling lifted into shared providers; AgentsPage / ProjectDetailPage / ProjectsPage read from context instead of duplicating fetches. Agents-page tasks fetch limit raised from 100 to the backend max (1000).
- **Inbox card UX overhaul.** Title becomes inline-block `contentEditable` for native cursor placement; click on empty title-row / timestamp / gap / any empty area collapses the expanded card; iOS word-snap caret placement overridden; transitions tightened to avoid jitter.
- **MCP enforcement.** `task_create` / `task_update` now require `model` and `effort` tags.
- **WebSocket realtime.** `emit_agent_update` short-circuits for synthetic subagents; `agent_update` re-emitted on insights apply / discard / generate-done so other clients flip the pill without a refetch; `new_message` emit centralized in `flush_agent`.
- **Token-counts popover** notes that values come directly from the CC session JSONL, and labels Xylo vs. CC sessions explicitly.

### Fixed

- `stop_agent` `NameError` on the retry path.
- Project rename: `bookmarked_messages` rows were not being migrated.
- Lifetime cost double-counting on resumed agents (now deduped by message id).
- Various e-ink-mode contrast and badge-rendering edge cases (saturated bg → light text/SVG, status dots inside saturated pills, popover/toast borders, inline code styling).
- `frameLogger.js`: bumped class-attr truncation 60 → 200 chars so longer Tailwind utility chains aren't cut off in mutation logs.

## [0.9.9] - 2026-05-01

Patch release covering an iOS PWA notification regression, agent-resume insight cleanup, preview-row badge layout, and a README refresh with hero image and PWA screenshots.

### Frontend — agent preview row

- Moved generating/insights badges into the preview row so they no longer push the timestamp out of place (`7d4cef7`).
- Grouped preview-row badges into a single right-aligned, vertically-centered cluster (`e0104e7`).

### Frontend — iOS PWA notifications

- Stable Service Worker `message` listener — fixes notification clicks dropped after iOS PWA resume (`4203c86`).

### Orchestrator — agent resume

- Drop pending insight suggestions when an agent is resumed (`16b3410`).
- Cancel in-flight insight generation on resume so it doesn't race with the new session (`623059b`).

### Internal

- Removed dead `delivered_at` column and `SENT→COMPLETED` migration paths from the message-delivery code (`32efefc`).

### README & docs

- Added a hero image above the nav links (`033a590`).
- Added a 6-up row of PWA screenshots (Inbox / Projects / Agents / Chat / Git / Monitor) above The Loop, reflowed to a 3×2 grid for narrow viewports (`f07cfc0`, `787051c`).
- Added a transparent 512px bee icon PNG under `docs/pwa/` (`7e9d57e`).
- Added a hook line to the Lessons Compound section (`15abe99`).

## [0.9.8] - 2026-04-30

Patch release covering UI polish across `AgentsPage` and `BookmarksSection`, a rework of glass/translucent surfaces for better cross-platform rendering, a backend pagination fix for the agents endpoint, and a scaffolder backfill fix.

### Frontend — agent row & bookmarks layout

- Replaced the Starred filter tab with an inline pin + amber star toggle on each row (`5fbf2de`).
- Reorganized `AgentRow` so time sits top-right with the star/unread badge below it (`5f171d4`, `f476fb8`, `ce54ec0`).
- Mirrored the same layout in `BookmarksSection`, aligned pencil/bookmark icon sizes, and centered the pencil vertically (`d401315`, `a904af2`, `6324cb9`).
- Dropped the `min-h-[72px]` floor on bookmark rows so density matches `AgentRow` (`a9a1de2`).
- Aligned the chat-header id pill style with the other pills (`19558af`).

### Frontend — glass-surface rework

- Made glass surfaces fully opaque, then re-introduced translucency only where `backdrop-filter` is supported (`debbc55`, `1734b53`, `25cfd30`).
- Raised composer alpha so it reads as solid even without blur (`44b546f`).
- Disabled glass on Linux desktop where `backdrop-filter` renders weakly (`d8e9a3b`).

### Backend

- Dropped the default `limit` on the agents endpoints so the UI no longer silently truncates large agent lists (`874f0fd`).

### Internal

- Scaffolder now skips the host project on backfill and folds release/commit-safety rules into the project-rules section of the generated CLAUDE.md (`3e366c7`).

## [0.9.7] - 2026-04-30

Adds an agent-callable MCP control plane: running xylocopa-managed agents can now inspect and grow orchestrator state (projects, tasks, sessions, agents) from inside their own session, via 11 new MCP tools alongside the original 6 (kept as byte-identical aliases). The surface is non-destructive by construction — a verb-axis allow/deny list rules out destructive ops at the tool name level, with no override.

### MCP control plane (new)

- **project**: `project_list`, `project_get`, `project_create`, `project_scaffold`, `project_regenerate_claude_md`. `project_create` is idempotent on name (re-activates archived projects), rolls back the DB row if registry write fails, does not clone (caller clones first).
- **task**: `task_get` (full task detail), `task_counts` (per-status counts, optionally project-scoped). Existing `task_list/task_create/task_update/task_dispatch` retained.
- **session**: `session_tail` (default 10-turn snapshot, same backend as `session_read`).
- **agent**: `agent_list` (filter by project + status), `agent_get` (full agent record by id/session_id/prefix).
- **system**: `system_health` (DB liveness, registry parseability, project/task/agent counts).

### Compatibility

- The original 6 tools (`list_sessions`, `read_session`, `create_task`, `update_task`, `dispatch_task`, `list_tasks`) remain as `@server.tool()` alias wrappers. Output strings are byte-identical to the previous release.
- Verb whitelist: `list / get / read / tail / count / health / create / update / dispatch / scaffold / regenerate`.
- Verb blacklist (will never be exposed): `delete / archive / kill / force / reset / drop / wipe / clean / cancel / stop / purge / restore / truncate / restart`. Destructive ops stay in the web UI.

### Scaffolder

- Project CLAUDE.md template now includes a "Xylocopa context" section pointing managed-project agents at the available MCP tool prefixes and the new reference doc. Existing projects pick this up on the next `project_regenerate_claude_md` call (or `backfill_all_projects`).

### Documentation

- New `docs/agent-mcp-tools.md` — canonical agent-facing reference: safety model, per-domain tool tables, what's intentionally not exposed, operational notes. Linked from README.

### Tests

- `orchestrator/test_mcp_tools.py` — standalone test (no pytest). Sets up temp `XYLOCOPA_ROOT`, exercises every tool's happy + error path, verifies alias byte-equality, tears down. 46 assertions across 23 tools.

### Frontend

- AgentsPage and ProjectDetailPage gain a Starred filter tab, ordered before Active. Deferred-section visibility is now scoped to Starred/Active tabs only (cleaner Stopped/Insights tabs). ProjectDetailPage's deferred section renders inline (revert of the brief collapsible variant).

### Insights

- All insight-generating prompts now force English output regardless of the agent's conversation language, for consistent rendering in the UI.

### Instrumentation

- Adds `ghost_probe_scan.py` — harvests `GHOST_PROBE` and `GHOST_DELIVERED` log lines into a single report for diagnosing dispatch ghosting. Probe logs added around dispatch and startup migrations.

## [0.9.6] - 2026-04-30

End-to-end CJK dispatch latency dropped from 1883ms (v0.9.5) to 1581ms (v0.9.6) across 4-sample averages. Three orthogonal changes account for the cut, plus a separate audit fixed a latent cross-thread session hazard. Sync-loop crashes (the `database is locked` failure mode that flagged 0.9.4) have not recurred since `8d2e6bf` shipped in 0.9.5.

### Backend

- `[92e9339]` Run `create_tmux_claude_session` in `asyncio.to_thread` at all four callsites (task dispatch, legacy create, launch-tmux, resume). The 5 sync `tmux` subprocess calls (kill-session, new-session, display-message, send-keys × 2) no longer stall the event loop during dispatch.
- `[a4664d5]` Stop passing the request-scoped SQLAlchemy session into `asyncio.to_thread` workers. New `_query_insights_threadsafe` / `_query_insights_ai_threadsafe` open a short-lived `SessionLocal` inside the worker so cross-thread session sharing — a latent bug masked by SQLite serialization — is gone.
- `[e3d52b4]` `TUI_SETTLE_DELAY` trimmed 0.5s → 0.3s. The buffer now covers only the React-input-handler wire-up gap; verified across 4 dispatches with no character drops.
- `[ebc9a43]` Removed the auto-dismiss of Claude Code's `/rate-limit-options` TUI menu. Users dismiss it manually with Enter; the change clears one event-loop dependency in `sync_import_new_turns`.
- `[f7b028a]` `agent_created` WebSocket event for event-driven new-agent visibility, with diagnostics added in `[690ca69]`.

### Frontend

- `[17e2561]` Optimistic `launchAgent`: sheet dismisses immediately while create + dispatch run in the background — perceived launch becomes instant.
- `[65a2bc4]` Focus-slice lazy load: clicking a bookmark now centers the message in one fetch.
- `[ed510d7]` Search results append `?focus=<msg_id>` so opening a result centers + flashes the matched message.
- `[6449721]` Yellow text highlight on matched search query.
- `[32faf50]` Search highlight survives `ChatBubble` re-renders on busy agents.
- `[4ae89ce]` `userScrolledUp` now includes `hasLater`, so focus-slice == scrolled-up state.
- `[d0c18b9]` `[e0051c3]` `[00eb25d]` `[3852a22]` `[d5469f6]` `[3aad92d]` Focus-mode + auto-pin-to-bottom corrections; `scrollToLiveTail` extracted and deferred to commit-time `useLayoutEffect`.
- `[8095d14]` `[151bec7]` Bookmark edit: stable row height, single-line textarea.
- `[68b7055]` Bookmark focus-flash: brightness pulse inverted (dim instead of brighten).
- `[6165566]` `[71e69dd]` `[82c5052]` `useLongPress`: text-selection disable baked in; no `onTap` after a swipe/scroll; iOS card long-press disables native text selection.
- `[aecad0b]` `loadNewerMessages` advances `nextOffsetRef` to the read cursor.

### Tools

- `[61affd4]` `tools/benchmark3.py` measures Chinese → English translation latency via OpenAI for diagnosing CJK dispatch slowness.

## [0.9.5] - 2026-04-29

Dispatch endpoint no longer blocks the event loop during the OpenAI translate call used by `query_insights`. CJK prompts that previously serialized translation behind TUI startup polling now run the two phases in parallel, cutting user-perceived agent launch latency from ~3.3s to ~2s. Frontend ships an expanded emoji picker, and the getting-started docs add a dedicated Bookmarks section.

### Backend

- Convert `_prepare_dispatch`, `_prepare_pre_sent_entry`, `_dispatch_task_tmux`, `_dispatch_pending_tasks`, `_tick` to async; wrap `query_insights` / `query_insights_ai` calls with `asyncio.to_thread` so the synchronous OpenAI HTTP request runs in a worker thread instead of the FastAPI event loop. Insights semantics unchanged — the translated query is still awaited and folded into the prompt.

### Frontend

- `FLUENT_MAP` expanded from 152 to 229 emoji entries (77 new entries commonly chosen by LLMs for resume hints).
- Emoji picker: 4 new tabs + keyword coverage to surface the new entries.
- Bookmarks: vertically center emoji on multi-line rows.

### Docs

- `getting-started`: dedicated section emphasizing message-level Bookmarks.

## [0.9.4] - 2026-04-29

This release fixes a long-standing issue where an expired Anthropic OAuth access token would bounce users back to the login screen 2–3 times in a row, even though their Xylocopa session was perfectly valid.

### Bug Fixes

- **Backend — `/api/system/token-usage` no longer pollutes session auth.** When Anthropic's upstream OAuth check returned 401/403 (e.g. expired access token), the orchestrator forwarded that status verbatim to the frontend. The frontend's `request()` wrapper treats any 401 as session expiry and dispatches `auth-expired` → unconditional `navigate("/login")`. Now upstream 401/403 are remapped to 502 (Bad Gateway), so they're handled as a degraded-monitor signal instead of a session signal.
- **Frontend — `auth-expired` handler still navigated even when the grace period blocked the token clear.** Reproducing the [2026-04-11] "unconditional navigation" anti-pattern: `clearAuthToken` correctly returned `false` during the 3-second post-login grace window, but `navigate("/login")` always fired. The token-usage backend fix removes the trigger; this is a separate latent bug worth tracking.

### Refactor

- **Frontend — token-usage polling fully decoupled from `MonitorContext`.** Previously bundled into the warm-up loop (1 min when monitor inactive) and active fast-poll loop (10 min when MonitorPage open). Now lives in its own `useEffect`: one fetch ~2 s after mount, then every 30 minutes, regardless of `monitorActive` or page visibility. Backend's existing 2-min cache means real cost is ~one Anthropic API call per 30 min per session.

## [0.9.3] - 2026-04-29

### Changed

- BookmarksSection rows: title editing now via an explicit pencil icon (replaces the long-press gesture); pencil and time both pinned to the top-right of the row.
- Title clamps to a single line (truncate); the original-message line below also clamps to a single line so rows stay uniform height.
- 4o-mini bookmark-title summarizer prompt tightened to 3–6 words, ≤40 chars for cleaner row display.
- Split-screen Projects tab: pane restores the last-opened project on re-entry instead of resetting to the project list.

## [0.9.2] - 2026-04-28

### Changed

- Split-screen pane chat header: replace the X (close) icon with the chevron-left back arrow and switch to `resolveBack()` logic so the pane respects the navigation state chain (e.g. A→B→back goes to A) instead of always returning to `/agents`.

## [0.9.1] - 2026-04-28

### Changed

- BookmarksSection rows: shrink primary line to 13px; swap title/description in row layout; drop the "note" pill.
- Right-side bookmark icon on a row toggles in both directions; second click on the filled icon removes the bookmark.
- Empty-state hint reworded long-press → double-tap to match the new gesture.

### Fixed

- Keep de-bookmarked rows visible until the next page mount so the row doesn't vanish mid-toggle.

## [0.9.0] - 2026-04-28

### Added

- **Bookmarked messages.** Double-tap a chat bubble → **Bookmark** to save standout turns. New `bookmarked_messages` table + `routers/bookmarks.py` CRUD endpoints. Each bookmark stores the message id, an optional user note, and a `gpt-4o-mini`-generated summary + emoji. Media references (image/file paths) are extracted from the bookmarked message and ±2 neighbors and cached. Per-project **Bookmarks** section; tapping a row scrolls to the original turn with a yellow focus-flash (2 cycles, tinted by the bubble's own color).
- Post-bookmark note prompt — compact amber pill that expands into a textarea inline; the AI summary serves as the title fallback if you skip.
- Bookmark icon on attachment action buttons (the chat-bubble menu remains the canonical entry for text bookmarks).
- Service Worker now caches Fluent UI emoji SVGs `CacheFirst`.

### Changed

- Chat-bubble interaction: **double-tap** opens the per-message action menu (Copy / Modify / Delete / Bookmark). Long-press menu trigger removed; only one menu is open at a time; outside-pointerdown auto-closes.
- MonitorContext warms its cache 2s after app mount, then background-polls every 60s while inactive.

## [0.8.9] - 2026-04-28

### Fixed

- ESC-then-queued-dispatch race that put the just-sent user bubble *above* the assistant turns and the "Request interrupted by user" bubble in chat. `dispatch_pending_message` now drains pending JSONL turns synchronously before allocating `display_seq`, so the interrupt and any in-flight agent activity get their seq first and the promoted user message lands after them in chronological order.

## [0.8.8] - 2026-04-28

### Added

- Offline-resilient adoption path for unmanaged CLI sessions: `session-start.sh` writes `/tmp/xy-pending-unlinked/pane-{key}.json` when its HTTP call fails, mirroring the existing managed-agent `xy-{id}.newsession` fallback.
- `POST /api/unlinked-sessions/replay` with a liveness check (live `claude` pane whose currently-open JSONL matches the stashed `session_id`) plus the same 4-layer guards as the live hook path. Lifespan auto-replays stashes on backend startup; the Agents page refresh button also triggers replay.

### Changed

- Removed `redispatch_stuck_queued`; folded its logic into `dispatch_pending_message`. The previous EXECUTING guard checked `agent.generating_msg_id`, which has been dead-set to `None` since the 4/27 sync_engine refactor — meaning queued messages could promote pre-sent → sent while Claude was mid-turn. The 10s age cutoff is also removed under the pre_sent architecture.

### Fixed

- `sync_full_scan` content_mismatch audit now skips USER turns; a `stop_hook_summary` landing on a USER turn previously triggered spurious drift logs.

### Removed

- "CLI sessions started while backend is offline" entry from README's Known Issues and TODO.md (now handled by the stash + replay path above).

## [0.8.7] - 2026-04-28

### Fixed

- `sync_full_scan` benign-drift branch advancing pointer past missing UUIDs. When `earliest_missing_idx >= ctx.last_turn_count`, the previous code unconditionally set `ctx.last_turn_count = len(turns)`, jumping the pointer over the missing UUID and making the next `sync_import_new_turns` slice miss it forever. Result: `tool_use` turns silently absent from DB until a later `real-drift` rewind happened to catch them. Fix: leave the pointer at `_earliest_missing_idx`.

### Added

- `DRIFT_INSTRUMENT` logging (`sync_start`, `sync_done`, `drift_detected`, `count_mismatch`, `savepoint_integrity_error`, `compact_purge`). Log-only, no behavior change.

## [0.8.6] - 2026-04-28

### Added

- Split `/display` into `/display/sent` and `/display/pre-sent` endpoints; chat state split into `sentMessages` + `preSentMessages` so delivered and queued bubbles render independently.
- `display_writer` writes `seq=0` retry marker on agent create; `dispatcher` emits `pre_sent_tombstoned` event on promote so the frontend can drop the queued bubble.
- Persist deferred-section expanded state across reloads (inbox & agents).
- Base screenshots for input bar, inbox defer, and new agent for the getting-started walkthrough.

### Changed

- Sync state machine: accumulate `_saw_*` signals across `new_turns` instead of reading only the last turn — out-of-order JSONL writes (trailing assistant after `stop_hook_summary`) no longer mask the stop signal.
- New rule: `saw_assistant_turn → EXECUTING`. Sync now flips `IDLE → EXECUTING` from JSONL truth alone, without depending on the `user_prompt` hook chain.
- ESC / interrupt: write `IDLE` directly when interrupting `EXECUTING`; send `C-l` instead of `End + C-u` for reliable input clear in the tmux pane.
- `/display/sent`: sort messages by `seq` for deterministic ordering.
- AgentChatPage compact header drops the redundant status dot, softens Stop/Resume to ghost pills, drops branch text from row 2 (icon-only worktree pill is enough).
- README notes third-party / local model support and the UI scope caveat; drops the iPad / mobile-browser known issue.

### Fixed

- Stale localStorage when an expanded inbox card is collapsed via outside-click.
- Tap-to-edit title/description on expanded inbox cards; place caret at click point on first edit tap.
- NewTaskPage: align worktree input row to the Effort selector's right edge.

## [0.8.5] - 2026-04-27

### Changed

- Persist JSONL sync pointer to DB to eliminate full history replay on restart.
- Skip stop-hook / interrupt / rate-limit side effects on initial scan.
- Skip status inference on initial / pointer-reset scan.
- Distinguish real drift from benign timing gaps in `sync_full_scan`; add EXECUTING inference + plumb compact trigger; emit missing /compact completion signals; derive last-turn signal correctly + wake_sync on tool_activity.
- Drain old JSONL + reset sync pointer on session rotation; trust DB on `_recover_agents` + stale fallback; slim `_start/_stop_generating` to in-memory only; emit `agent_update` after `rebuild_agent` on session rotation.
- Hooks only `wake_sync`, never write status directly. Router drops launch-task IDLE write + resume fallback.
- Rename `MessageStatus.QUEUED` → `SENT`; restore inbox-card tag click → popover.

### Fixed

- `UnboundLocalError` on `_time` in sync loop.

### Removed

- Dead `MessageStatus.PENDING` and `TIMEOUT` enum values.
- Client-side telemetry 20h gate; rely on Worker per-day dedup.

## [0.8.4] - 2026-04-27

### Changed

- Telemetry: drop the client-side 20h gate, `last_heartbeat` file, and `force` parameter. `record_heartbeat()` now resolves `install_id` and POSTs unconditionally; the Worker handles per-day dedup for Discord while D1 keeps the full event stream. Schedule a 24h heartbeat loop in the FastAPI lifespan so long-running orchestrators that never restart still ping daily.
- Chat-message WS events are now signal-only (no payload).
- Renamed predelivery → pre_sent across the codebase + idempotent migration for legacy rows.
- Dispatcher emits `agent_update` after `rebuild_agent` on session rotation; emits `predelivery_tombstoned` on bulk-fail.
- `sync_engine` emits the missing `/compact` completion signal and emits `new_message` for any insert (covers post-compact and CLI-typed user messages).
- Subagents are filtered from the project agent list, with a legacy backfill.
- Restored tag-click → popover on inbox cards; deferred-section header layout uses a 3-col grid.

### Fixed

- Telemetry restart-within-20h-of-previous-send no longer silently swallows the heartbeat.

### Removed

- Dead `agent_stream` token-streaming code path.
- Eight earlier `agent_update` / `task_update` emit additions (agents.stop, regenerate-insights, insights success, mark_read, tasks.dispatch, dispatcher notify_at, retry-summary, suggestions) that caused redundant/incorrect updates.

## [0.8.3] - 2026-04-26

### Added

- **Long-press multi-select unified** across every list surface — Inbox tasks, Agent rows, Project tiles, agent rows inside a project's detail page, Trash rows. Long-press pre-selects the pressed item.
- Bulk action bars per surface: Inbox (AI batch-process / Start / Delete); Agents and ProjectDetailPage agent list (mark Read / Stop / Delete); Projects (Activate / Archive / Delete with uniform-state enabledness); Trash (Restore / permanently Delete).
- One-shot startup backfill in `database.py` promoting `parent_id`-set rows with `is_subagent=0` to `1`, protecting against future drift.

### Changed

- Selected card state unified across surfaces: `ring-2 ring-cyan-500/50 brightness-[0.88]` with a 400ms `cubic-bezier(0.22,1.15,0.36,1)` transition that includes the `filter` property.
- Bulk-bar buttons now share size, layout, and disabled treatment (`flex-1 min-h-[40px]` icon-buttons, `disabled:opacity-50 disabled:cursor-not-allowed`); Agents' Delete switched from `bg-red-900` to the standard `bg-red-600`.
- Select-mode header bars use a 3-col grid (Select All / N selected / Done) for a centered middle label.
- README's Gestures & Shortcuts section documents long-press → multi-select and the per-surface bulk actions.

### Fixed

- `GET /api/projects/{name}/agents` was missing the `Agent.is_subagent == False` filter — subagents could appear in a project's agent list until they hit the SubagentStop hook.

### Removed

- Per-card check-circle indicator on Agents and Projects (the ring + darkening is the single visual language).
- Clipboard-icon toggle button from the Inbox and Agents top bars (long-press is the sole entry point).

## [0.8.2] - 2026-04-26

### Changed

- `WorktreePill` interaction model now matches the `xylo id` pill: hover (mouse) opens the popover, long-press (touch) opens it, double-click copies. Outside `pointerdown` closes; popover hover cancels the close timer.
- Both the `xylo id` and `worktree` popovers gain an upward arrow rendered after content so it paints over the seam to form a continuous shape.
- Replaced popover drop-shadow with a reusable `.shadow-popover` utility (`0 4px 20px @ 14%` below + `0 -1px 6px @ 6%` above) — softer macOS-style halo matching the existing `.glass-bar` aesthetic.

### Removed

- Insights-status tags (`failed` / `generating` / `insights`) from the chat-page top bar; the dedicated insights surface remains the source of truth.

## [0.8.1] - 2026-04-26

### Added

- New shared `WorktreePill` component: icon-only purple chip; single-click expands a centered popover showing `worktree: <name>` plus a Copy button. Used in `AgentRow` (Agents page + Project detail), `InboxCard`, and the `AgentChatPage` header — chat list / project page / agents list / inbox / chat header now share the same compact tag.

### Changed

- Trigger uses `span` + `role="button"` so it nests inside the AgentRow card button without invalid HTML.

### Removed

- Dark/light theme toggle from the chat-page icon toolbar; theme toggle remains available on Inbox, Agents, Projects, Monitor, Tasks, Git, Trash, Split, and New pages. The chat-page toolbar is now scoped to agent-specific actions (refresh / browse / mute / defer).

## [0.8.0] - 2026-04-26

### Added

- New row 2 in the chat header hosts task and agent-id as interactive pills. ID pill is labelled `id` (4 chars, sized for tap targets); hover or long-press shows a portal-rendered popover (escapes `overflow-x` clipping, centered under the pill, prefixed `xylo id:`); double-click copies.

### Changed

- Tags collapsed onto a single line; action buttons (Stop/Resume/OK) replaced with an icon toolbar in tinted style.
- Status dot moved next to the title, matching `AgentRow` card spacing and the running-pulse on `ProjectsPage`.
- Tag row aligned with the card-list visual style.

### Removed

- Noisy chips: `model`, `effort`, `tmux`, and the `deferred` chip (which now also auto-hides once the defer time has passed).
- Native `title` tooltip on the ID pill (avoid duplicate-popover flicker); the overlay that used to intercept hover/dblclick was removed.

### Fixed

- Monitor health chip restored after an earlier drop.

## [0.7.1] - 2026-04-25

### Fixed

- Telemetry `daily_heartbeat` was reporting `v0.6.1` after the v0.7.0 release because `_load_version()` read the root `package.json` (the `create-xylocopa` npm installer's own version), which the v0.7.0 release commit didn't bump. Version source switched to `frontend/package.json` — release flow already bumps that on every tag, so heartbeat version stays in sync automatically going forward.

### Changed

- Sent-bubble check icon brightened from `gray-400/50` to `gray-100/80`; sent bubble matches delivered colour while the grey check distinguishes the two states.

### Removed

- Stale refactor plan docs and references to them in source comments.

## [0.7.0] - 2026-04-24

### Added

- Anonymous `daily_heartbeat` telemetry (one event/day, gated to >20h interval) sent to a Cloudflare Worker that writes to a private D1 database. No IPs, no user content. Opt-out via the Monitor page toggle, `XYLOCOPA_TELEMETRY=0`, or `telemetry: false` in `~/.xylocopa/config.yaml`. See `## Telemetry` in README and [`orchestrator/telemetry.py`](orchestrator/telemetry.py).
- Defer agent: hide an agent from the main list and mute its notifications until a chosen time. Collapsible "Deferred" section on the Agents page. Defer chip uses an hourglass icon in both the inbox card and chat header.
- Per-message bubble menu in chat with Copy / Modify / Delete actions.

### Changed

- **Pre-delivery refactor.** Messages now flow PENDING → pre-delivered → sent → delivered. Dispatcher promotes pre-delivery → sent atomically on tmux send; display file uses read-before-truncate rebuild; sync content-matching is restricted to sent-state DB rows. WebSocket emits `predelivery_*` and `message_sent` events; frontend chat bubbles render the new state machine.
- DELETE is now single-step (tombstones queued/scheduled rows immediately) and ESC does soft-cancel through a separate endpoint — they no longer share behavior.
- SessionStart hook is the canonical launch-wake signal. JSONL polling fallback removed from the launch path; orchestrator waits on the hook.
- `/compact` and `/clear` slash-commands emit `message_executed` on completion; web slash-command rows are matched against their `<command-message>` JSONL wrapper instead of creating duplicate CLI rows.
- `datetime-local` inputs in the frontend prefill in the local timezone rather than UTC.
- README hero rewritten ("Many projects. One attention."), install simplified to a curl one-liner, GTD framing added.
- Tmux launch poll tightened to 200 ms; `TUI_SETTLE_DELAY` reduced from 3 s to 0.5 s.

### Fixed

- `cancel_message` is idempotent when the row is already `CANCELLED`.
- Tmux send no longer breaks on messages that begin with `-`.
- DB fallback no longer leaks `CANCELLED` messages back into display output.
- Duplicate pre-delivery bubble and out-of-order Attempts panel in chat.
- First message after orchestrator startup is synced immediately rather than waiting for the next tick.
- Sync engine restores task-launched rows to the match-candidate pool so they don't get orphaned.

### Removed

- Dead `/messages` endpoint and stale `emit_message_update(CANCELLED)` WS event.
- `XY_QUEUED_FALLBACK` scaffolding (Phase 3 cleanup of the predelivery migration).
- Unreachable partial-output salvage path in the dispatcher and the corresponding README claim.
- Telegram notification claims from docs (the integration was never implemented).

## [0.6.1] - 2026-04-23

### Changed

- Agent chat back button returns to the originating page (project detail or Agents list) instead of always going to a default.
- Inlined the back chevron into the project header so the title and nav share a single row.
- Pinned the project detail `FilterTabs` to the header, matching the sticky behavior of `AgentsPage`.
- Agent → orchestrator callbacks switched from the HTTP token channel to MCP tools; legacy callback token path removed.
- `session_source_dir()` now resolves `project_path` via `realpath`, fixing symlinked-project edge cases (follow-up to the `ef07c26` /clear rotation fix).
- Bumped `package.json` version to `0.6.1` (was stuck at `0.4.1` across v0.5.0 and v0.6.0).

### Removed

- In-project "New Agent" card — the New Task sheet is now the sole entry point for creating agents inside a project.
- Reverted the folders-endpoint union change while keeping `reconcile.py` (the union broke a downstream consumer; reconciliation logic is preserved).

## [0.6.0] - 2026-04-23

### Added

- **Resume hint** — per-project LLM-generated mood + recap card on each project tile. Anchored to three signals (task name, latest user intent, last 8 turns) so the recap doesn't drift into whatever tangent happened most recently. Regenerated on the stop hook.
- New Fluent UI Emoji set for project cards (`ProjectRing` + `FluentEmoji` components, MIT-licensed, jsdelivr CDN with system-emoji fallback). Inline emoji editor wired into both `ProjectsPage` and `ProjectDetailPage`.
- Day/week toggle on the time-badge popover.
- New delete action on cancelled message bubbles.
- Beginner getting-started guide (en + zh).

### Changed

- ~54× reduction in token consumption for MCP cross-session references.
- Pipeline-order status bar replaces the stat text strip — color-coded by task status.
- Compact single-row project strip; dropped the progress ring around the icon.
- "Task" toggle defaults to ON when creating new agents.
- Persist the voice transcription/refine pipeline in IndexedDB so it survives page reloads. `keepalive: true` on transcribe/refine fetches; `MediaRecorder.start(1000)` timeslice for long recordings.
- Inject a short-TTL `XYLOCOPA_AGENT_TOKEN` into spawned tmux agents; harden tmux create + use the worktree cwd on agent resume.
- `realpath` worktree paths in session JSONL resolution; triage meta-agent sessions attributed to the self-host project.
- `archive` blocked while sessions are active; tasks are unassigned rather than cancelled.

### Fixed

- Race where unmounting the recorder deleted its IndexedDB entry mid-flush.
- Pending interactive cards now dismiss on ESC / interrupt.

### Removed

- Git-remote chip from project cards and agent/task counts from the project detail header.
- Active Agents section from the Monitor page.
- Frustrated-face emojis from the resume-hint mood palette; re-added 🤯 as "mind-blown".

## [0.5.0] - 2026-04-21

### Added

- New `UnreadProvider` centralizing per-agent unread counts on the WebSocket event stream (`agent_update`), with HTTP resync on WS (re)connect. BottomNav Agents badge, FAB, and PWA app badge render from one source — no more 5s poll divergence.
- `AttentionButton` (renamed from the split-screen FAB): draggable, turns into a cyan unread total when any agent has new messages, tap jumps to oldest-unread (FIFO), long-press opens split screen.
- Viewing-time stats popover on the Projects header, aligned with the Weekly Success Rate layout. Press-and-hold a daily bar reveals its duration; a dim duration label sits above every bar so magnitudes are readable without interaction.
- Per-project session viewing time tracking (powers the new popover).

### Changed

- `/compact` handling: drain pending JSONL turns in `PreCompact` before pausing sync, and defer the single-check until after the drain completes.
- `mark_delivered` on slash-command delivery transitions `QUEUED → EXECUTING` and emits a `message_update` event so the UI can drop muted "pending" styling.
- `agent_update` WS payload now carries `unread_count` and message preview.
- Push fanout is fire-and-forget so it doesn't block the event loop.
- Restart-button reload wipes the service worker and caches before reloading.
- Installer prints a system-package-manager install hint instead of auto-invoking `sudo`.
- Monochrome cyan palette + roomier tooltip on the viewing-time popover; viewing-time ring replaced by a duration pill.

### Removed

- "All Tasks" section from the Weekly SR popover and the project-detail SR popover; percentage text stripped from popover numbers (first-attempt + daily sparkline labels keep them).

## [0.4.1] - 2026-04-20

### Added

- Orchestrator startup `WARNING` if any `frontend/src` file is newer than `frontend/dist/index.html`, making stale-build deploys visible immediately.
- Reload-storm detector that piggybacks on the reload-trace beacon and logs `ERROR` when a single client IP triggers ≥5 patch-failed reloads in a 60s window.
- New git `post-commit` hook auto-rebuilds `frontend/dist` when a commit touches `frontend/*` (excluding `dist/`, `node_modules/`, `dev-dist/`); serialized via `flock`, installed through `tools/install-git-hooks.sh`.
- Navigation and API timing console logs to aid client-side perf debugging.

### Changed

- `install.js` runs the step-1 dependency check before `git clone`, so users without `git` get the auto-installer guidance instead of a raw clone failure.
- pm2 → systemd migration: `install.js` prompts for auto-start independently of "start now"; `run.sh restart` refreshes `dump.pm2` so boot-time resurrect matches current config.
- npm package version aligned with the git tag (was stuck at 1.0.0).

### Fixed

- New-agent card overflow on the project detail page — Model/Effort pills now wrap inside the card on narrow viewports instead of pushing the right-side toggles off-screen.

## [0.4.0] - 2026-04-19

### Added

- **Jump-to-Unread FAB.** The split-screen FAB morphs into a cyan unread-count badge when any agent has new messages; tap jumps to the oldest unread (FIFO), long-press always opens split screen.
- New `GET /api/agents/unread-list` endpoint returns unread agents sorted oldest-first.
- New `tools/push_reset.py` — interactive picker that sends a remote SW-reset push to a specific device, unblocking PWAs wedged on a stale bundle.

### Changed

- Badge updates are event-driven over WebSocket (`new_message` / `agent_update`) with 150ms debounce; 5s poll kept as a reconnect safety net.
- `_send_webpush` fans subscribers out through a 16-thread pool instead of looping serially; total time `sum(rtt)` (~2.5s across 11 subscribers) → `max(rtt)` (~250ms).
- ESC button now triggers `wake_sync` so the cancelled-bubble state lands in the UI without waiting for the next poll tick. `loadData` defers 150ms after ESC wake-sync so the refresh lands after the sync pass.
- Cancelled message bubbles render with a gray background.
- Service-worker auto-reload disabled to break an iOS PWA reload loop. Cache-buster `CV` bumped v2 → v3 to force stuck PWAs to unregister the old SW.
- `./run.sh restart` and `/api/system/restart` auto-rebuild stale `frontend/dist/` before restarting. Vite dev → `vite preview` in production to avoid HMR-reconnect white screens.
- README hero slimmed to a single bold tagline; jump-to-unread FAB added to the Monitor feature list.

### Fixed

- `sync_engine` stop-hook branch emits `agent_update` immediately after the unread bump instead of waiting for the full turn import + push fanout.

## [0.3.2] - 2026-04-19

### Added

- New skill picker panel in the chat input — frequency-sorted, slash-triggered, scans both `~/.claude/skills/` and per-project `.claude/commands/` markdown.
- Decoupled skill enumeration into its own module (`skills.py`) with per-project cache and parser folding.
- Hybrid allowlist + `KNOWN_PROBLEMATIC` blocklist for slash-command gating.
- Per-agent tab title and favicon (hue derived from agent ID, skipping the blue band).
- Permission-mode segmented three-way switch (Normal / Auto / Plan), synced to `agent.skip_permissions`.
- New `xhigh` effort level for Opus 4.7 CLI (between `high` and `max`).

### Changed

- Queued messages cancelled by the user are soft-cancelled — the row stays in the DB with `CANCELLED` status, the bubble greys in place rather than disappearing.
- `Esc` bulk-cancels all active queued messages.
- `dispatch_pending_message` gained a busy guard — refresh / wake-sync no longer send-keys into an `EXECUTING` pane.
- `_stop_generating` auto-dispatches the next `PENDING` message on every `EXECUTING → IDLE` transition.
- Streaming poll tightened to 100ms; permission re-check stays at ~30s.
- `.mcp.json` uses an absolute venv python path so MCP works regardless of CWD.
- Open agent chat in a new tab from list views.
- README repositioned around AI-native GTD; surfaces crash-recovery and durability properties.

### Fixed

- `/plugin` blocked because the TUI marketplace UI never fires `UserPromptSubmit`, leaving messages wedged.
- `<command-message>` wrapper filtered from chat history (universal slash-command JSONL injection that lacks `isMeta`).
- `AuthGuard` recovers softly when the backend reconnects instead of forcing a full reload.

## [0.3.1] - 2026-04-18

### Added

- `create_task` MCP tool — any Claude Code session can drop a task into the inbox without DB scripts or auth navigation. Reuses the `TaskCreate` Pydantic schema; `project` is optional and falls back to longest-prefix `cwd` match against `projects.path`.
- README "Durable by Default" section with source-linked bullets covering session cache, unlimited retention, partial-output salvage, tmux-anchored recovery, resume, backups, draft persistence, session-dir migration, orphan cleanup. Features table renamed "Backups" → "Reliability & Recovery".
- Reload-trace probe: every reload trigger (SW `controllerchange`, explicit `location.reload()`, vite HMR full-reload, iOS background kill) is logged via `sendBeacon` to `/api/debug/auth-diag`.

### Changed

- `AuthGuard` performs soft recovery on server reconnect instead of full page reload.
- `location.reload` override installed in `<head>` (before any ES module) detects vite-originated reloads via stack trace and suppresses them — works around vite HMR client reloading on every WS reconnect.
- `/api/debug/frontend-state` gated behind a localStorage flag.

## [0.3.0] - 2026-04-18

### Changed

- **Rebrand AgentHive → Xylocopa.** Backend renamed with `agenthive` compat shims; frontend rebrand with localStorage migration (`agenthive_*` → `xylo_*`); CLI / installer / scripts renamed (`ah` → `xy`). Tmux pane prefix switched to `xy-{agent_id[:8]}`; legacy `ah-` sessions still recognized. GitHub repo moved to `jianpengyao/xylocopa`. Bee mascot (carpenter bee, *Xylocopa*) replaces robot icon; PWA icons regenerated.
- LaTeX math rendering via KaTeX in the chat view.
- Media file extraction from tool-usage entries (absolute paths supported) for inline preview.
- All images render via `FileAttachments` thumbnails; inline duplicates suppressed.
- Agent cards redesigned to match Inbox style — tag pills, single-line preview truncation. Hollow status ring with radiating glow for executing; cyan-family palette for idle/stopped. Drag-and-drop reordering with `sort_order` column migration.
- FloatingTaskCard redesigned with structured metadata layout and InboxCard-style tag pills. Note module added (markdown rendering, no border). **Quick Note** renamed from Notes — personal memo, not model input.
- Unlock screen redesigned as horizontal liquid-glass card.

### Fixed

- Stuck `pendingSendRef` causing auto-send after failed upload.
- Deferred-send decoupled from text changes via refs.
- File browser localStorage scoped per-agent-session; stale project-scoped keys cleared.

## [0.2.1] - 2026-04-14

### Added

- LaTeX math rendering — chat messages now render LaTeX formulas via KaTeX. Block math (`$$...$$`) displays as centered equations; inline math (`$...$`) renders within text. Requires at least one LaTeX marker (`\`, `{`, `^`, `_`) to avoid false positives with currency symbols.
- Tool-usage media extraction — file paths mentioned in tool calls (e.g. `Read /path/to/image.png`) are detected and displayed as media previews in the following text bubble.
- Known Issues section in the README documenting iPad and mobile-browser layout caveats.

## [0.2.0] - 2026-04-13

### Added

- macOS support: process detection (`pgrep`/`ps`) moved into a platform abstraction layer; macOS Keychain support for Claude credential reading; NFC Unicode normalization and CWD fallback for JSONL path resolution on APFS; Bash 3.2 quoting fix in `session-start.sh`. iOS CA certificate install guide, Web Clip profile generation, mkcert CA root support.
- Cross-session MCP — agents read other agents' conversation history via `"check ah session <session_id>"`.
- Retry-adjusted stats: progress metrics account for retried tasks; unified formula across TaskRing, weekly rate, and daily sparkline.
- Timezone support for daily/weekly stats.
- Task toggle on agent creation forms — optionally create a tracked task when launching an agent.
- Gestures documented: double-tap to copy session IDs and messages.

### Changed

- Viewport: `h-dvh` → `fixed inset-0` migration for iOS Safari bottom gap; `overscroll-behavior` to prevent rubber-band scroll breaking layout.
- Import retry with loading fallback for iOS PWA background resume; split-screen `h-dvh`/`h-screen` inconsistency fix.
- Unified split-screen and single-screen navigation bar layout.
- File browser converted from full-screen modal to bottom sheet with cached state.
- Code copy button always visible on mobile, hover on desktop. Scrollable code blocks and tables inside chat bubbles.
- Chat bubble width tuned to `min(85%, 30rem)`.
- Push notification taps preserve split-screen mode.
- `skipWaiting` + `clientsClaim` for instant Service Worker updates.

### Fixed

- Orphaned tmux sessions properly killed on agent stop.
- Page navigation lag (polls no longer restart on every route change).
- Rate-limit-options menu auto-dismiss after rate limit clears.

### Removed

- Broken Agents-by-Status card and redundant Claude Processes card from Monitor.

## [0.1.1] - 2026-04-13

### Changed

- **Session detection simplification.** Replaced 4-strategy `_discover_session_id_from_pane()` fallback chain with a single `SessionStart` hook path. The hook now writes `session_id` at entry creation time; the adopt endpoint reads it directly without discovery.

### Removed

- Multi-strategy discovery (file descriptor scanning, JSONL freshness-window matching, `/tmp/ahive-pending-sessions/` signal mechanism, shell script offline fallback).

### Added

- Commit-safety rules added to `CLAUDE.md` (no secrets, no certs, no personal paths, no database files).

## [0.1.0] - 2026-04-13

### Added

- Multi-agent orchestration with tmux-based sessions
- Real-time WebSocket communication for live agent output streaming
- Project management with git integration and isolated worktrees per agent
- Voice input support via OpenAI Whisper for hands-free task creation
- Mobile-responsive PWA interface with Add to Home Screen support
- Task management inbox with drag-to-reorder priorities
- Agent coordination with configurable concurrency limits and timeouts
- Session persistence and JSONL-based history with crash recovery
- Push notifications for agent status changes (finish, error, needs input)
- Password authentication with rate limiting and inactivity-based session lock
- HTTPS with self-signed certificate generation for LAN encryption
- System monitor for disk, memory, and GPU usage
- CLI session sync (read-only import and live-tail of terminal sessions)
- Dark/light theme with system-aware toggle
- Automatic hourly database backups
