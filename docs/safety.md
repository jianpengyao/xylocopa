# What an agent may do

New tasks start with **Auto** on, so the agent works without asking you. In the terminal Claude Code calls that "bypass permissions". Turn Auto off for a task and you get a card before each step, except when the agent only reads or searches. If Tidier restarts meanwhile, the agent waits for it.

Even with Auto on, some things need your OK.

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-approval-dark.webp"><img src="pictures/guide-approval-light.webp" alt="An agent wants to delete 61 blurry pictures. Below: Allow and Deny." width="323" align="top"></picture>
</p>

You get this card before an agent

- deletes something outside its project that it didn't make itself (temporary folders don't count)
- deletes more than 10 GB of its project in one go
- throws away changes that aren't committed, or drops a database table

No answer within two hours means no. A forced push never runs.

## It is not a wall

This catches accidents. It doesn't look inside scripts, and it misses things like `ls | xargs rm`. Inside its project an agent can delete smaller things without a card. It can read what you can read, use the network, and push code. Turn Auto off when it matters, and keep backups. For a daily copy of your tasks and chats, put `BACKUP_ENABLED=1` into `~/tidier/.env` and run `./tidier restart` there. The copies are in `~/tidier/backups`. Your projects aren't in them.

## Who can get in

Everybody on your Wi-Fi can open the login page, so choose a good password. After half an hour without a tap you have to type it in again. You can change that under Monitor & Settings, Security, "Lock after inactivity".

Keep Node.js up to date, too. It serves the page to your Wi-Fi, and old versions have faults that let somebody there stop it, or worse.

## Code from strangers

Some repositories start programs of their own as soon as an agent opens them. The first time, you see a list, and nothing starts until you tap **Allow and start**. If an update brings a new one, you are asked again.

## Other folders

Agents may edit files in their project and in temporary folders. For more, there are two lists in `~/tidier/.env`:

- `TIDIER_SAFETY_ALLOW_DIRS`: edit and delete without asking
- `TIDIER_SAFETY_ASK_DIRS`: edit, but ask before deleting. A card shows you what was changed.
