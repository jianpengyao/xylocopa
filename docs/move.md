# Coming from Xylocopa

Tidier is the same app with a new name. Try it first, and move when you like it.

## Try it beside the old one

[Install it](../README.md#install) and leave Xylocopa running. Tidier has its own folder, its own password and its own address, `https://localhost:8439`. It starts empty, so give it something new to do. The projects you have in Xylocopa stay there for now, and Tidier doesn't take them in.

## See what would move

```bash
cd ~/tidier
./tidier move check
```

This changes nothing. It tells you what would move and how much that is, which files it would change, and what is still in the way. That can be a question from an agent that you haven't answered yet, or a Xylocopa older than 0.21.0.

The chats and tasks from your trial don't come along. They are set aside, not deleted, and the files in those projects stay. So finish there first, and stop the agents you started in Tidier.

## Move

```bash
./tidier move run
```

Run this in a terminal of your own, not through an agent. It asks before it begins. Then it makes a copy of the database, stops Xylocopa, and gives its chats, tasks, settings and backups to Tidier. Agents that are working go on. Only one with **Auto** off has to be done first, because for a few seconds nobody could ask you. Your projects stay in the folder they are in. If Tidier doesn't come up, everything goes back by itself.

Tidier also takes over the old address and the old password. Your phone finds it where Xylocopa was, and you stay signed in. If the icon on your Home Screen is still the old one, remove it and add it again.

## Go back

```bash
./tidier move back
```

Xylocopa starts again. What you did in between is still there. Only a phone or computer that signed in to Tidier in the meantime has to sign in once more. Stop the agents you started in Tidier first, because Xylocopa doesn't know them.

This works until an update changes the way Tidier keeps its data. Then it tells you so and changes nothing.

## Remove the old one

Take your time, a week or two. Until then, don't delete the old folder, because the way back needs it.

```bash
./tidier move remove-old
```

It looks whether anything still needs the old folder and tells you what. If nothing does, you type the name of the folder to confirm, and it goes to the trash. After that you can't go back.

Two things keep their old name: the folder with your projects, and `~/.xylocopa`. Leave both. Old chats find their pictures there.
