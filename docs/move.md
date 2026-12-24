# Coming from Xylocopa

Tidier is the same app with a new name. Look at it first, and move when you like it.

## Try it beside the old one

[Install it](../README.md#install) and leave Xylocopa running. Tidier has its own folder, its own password and its own address, `https://localhost:8439`. It starts empty, and your projects stay with Xylocopa for now.

## Move

```bash
cd ~/tidier
./tidier move check
```

This only looks. It tells you what would move, and what is still in the way, such as a question you haven't answered or a Xylocopa older than 0.21.0.

What you made in Tidier while you tried it doesn't come along. The chats and tasks are set aside, not deleted. Finish there first, and stop the agents you started.

```bash
./tidier move run
```

Run this in a terminal of your own, not through an agent. It asks before it begins. Then it makes a copy of the database, stops Xylocopa, and gives its chats, tasks, settings and backups to Tidier. Agents that are working go on. Only those with **Auto** off have to be done first. If Tidier doesn't come up, everything goes back by itself.

Your projects stay in the folder they are in, [for now](#rename-the-folder-with-your-projects). The address and the password are the old ones, and you stay signed in. If the icon on your Home Screen is still the old one, remove it and add it again.

## Go back

```bash
./tidier move back
```

Xylocopa starts again, with what you did in between. Stop the agents you started in Tidier first, because Xylocopa doesn't know them. A device that signed in to Tidier in the meantime has to sign in once more.

This works until an update changes the way Tidier keeps its data. Then it tells you so and changes nothing.

## Rename the folder with your projects

Your projects are still in `~/xylocopa-projects`. When nothing important is running there, make it `~/tidier-projects`:

```bash
./tidier move projects check
./tidier move projects run
```

`check` only looks, and shows you the programs that are running in that folder. `run` stops Tidier for a few seconds. Your agents go on, and the old name stays as a link, so your scripts and old chats still find their files. `./tidier move projects back` undoes it.

## Remove the old one

Take your time, a week or two. Don't delete the old folder by hand, because the way back needs it.

```bash
./tidier move remove-old
```

It tells you if anything still needs the old folder. If not, you type its name to confirm, and it goes to the trash. After that you can't go back.

Leave `~/.xylocopa` and `~/xylocopa-projects` where they are. Old chats find their pictures there.
