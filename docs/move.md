# Coming from Xylocopa

Tidier is the same app with a new name. You can try it first and move later.

## Try it

[Install it](../README.md#install) next to Xylocopa and let the old app go on. Tidier has its own folder, its own password and its own address, `https://localhost:8439`. It starts empty.

Give it something new to do. The projects you have in Xylocopa stay there. If you add one of them, Tidier says no, because two apps in one project would get in each other's way.

## Move over

```bash
cd ~/tidier
./tidier move check
```

This only looks. It tells you what would move and what is still in the way. When you're happy with that:

```bash
./tidier move run
```

Run it in a terminal of your own, not through an agent. It stops Xylocopa and hands its projects, chats, tasks, settings and backups to Tidier. Your projects stay in the folder they are in. Tidier also takes over the old address and password, so your phone finds it where Xylocopa was.

The icon on your Home Screen stays the old one until you remove it and add it again.

## Go back

```bash
./tidier move back
```

This starts Xylocopa again. What you did in between is still there.

## Remove the old one

Use Tidier for a week or two first. Until then you need the old folder for the way back. Then:

```bash
./tidier move remove-old
```

It checks that nothing needs the old folder any more. Don't delete that folder by hand.
