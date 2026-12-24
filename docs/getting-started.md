# Your first agent

Not installed yet? [Do that first](../README.md#install).

## Give an agent something to do

Tap the plus and write what you want, the way you would tell a friend. Tap **Pick a project**, take `random-things` (it's there from the start), and tap **Start**. The chat is under **Chats** now. You don't have to watch.

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-new-idea-dark.webp"><img src="pictures/guide-new-idea-light.webp" alt="The sheet behind the plus. It says: Make a web page with a clock on it. The project is random-things, and a ring marks Start." width="392" align="top"></picture>
</p>

For a project of your own, hold the plus, give it a name and paste its GitHub address. Folders that are already in `~/tidier-projects` show up when you tap the round arrow on the Projects page.

The app puts its rules for agents into the project's `CLAUDE.md`, above what you wrote. If yours is long, it moves to `README.md`.

## Save it for later

No time? Tap **Save** instead. The idea waits in your **Inbox**. When you're ready, tap it there, pick a project, and tap **Start**.

Too many? Tap **Tidy up** at the top. An agent sorts them, and asks you before it starts any.

## See who's waiting

The round button counts what you haven't read. Tap it and you're in the chat with the oldest message. Answer, tap again.

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-unread-button-dark.webp"><img src="pictures/guide-unread-button-light.webp" alt="The list of chats. The round button in the corner shows 5." width="392" align="top"></picture>
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-question-dark.webp"><img src="pictures/guide-question-light.webp" alt="An agent asks what to do with half an egg and offers three answers." width="323" align="top"></picture>
</p>

Not now? The hourglass at the top of a chat keeps it quiet until tomorrow, or next week.

## Go again

Not what you wanted? Tap **Stop**, choose **Redo**, write what should be different, and tap **Stop** again. The task goes back to your Inbox with your note on it. The next agent also gets a short summary of what this one tried.

## Find what they made

Open a project and swipe the row at the top to **Assets**. It has the pictures, videos, web pages and documents that came up in its chats. A web page opens right there.

To keep a message, double-tap it and tap the bookmark. You'll find it on the project's page.

## Look at the terminal

The terminal icon at the top of a chat shows the same conversation in Claude Code itself. You can type in either one.

If you started Claude Code yourself inside one of your projects, it's listed at the top of Chats. Tap **Add**. If it says **Move here**, tap that, and it closes in your terminal and goes on in the app.

## Talk to it

This needs an OpenAI key, and your recordings go to OpenAI. Put the key into `~/tidier/.env` as `OPENAI_API_KEY` and run `./tidier restart` there. Then tap the microphone, talk, and tap again.

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-voice-dark.webp"><img src="pictures/guide-voice-light.webp" alt="The microphone is red while you talk. Next to it, the time that is left." width="392" align="top"></picture>
</p>

## Change the colors

Tap the small **OK** at the top of Chats. The themes are a bit further down, and so is the size of the text.

## Get a new version

When there is one, that **OK** says **Update**. Tap it, see what's new, and tap **Update now**. It takes a few minutes. Your agents go on working.

Or switch on **Automatic updates** there. New versions then install themselves while you're away and your agents rest. If one doesn't work on your computer, the old one comes back.

## Where did the week go?

The clock on the Projects page shows how long you had the chats of each project open. The ring at the top of a project shows how many of its tasks worked out this week. A second try counts against it.

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-trackers-time-dark.webp"><img src="pictures/guide-trackers-time-light.webp" alt="Twelve hours this week, by day and by project." width="392" align="top"></picture>
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-trackers-success-dark.webp"><img src="pictures/guide-trackers-success-light.webp" alt="20 tasks this week. 18 are done, 2 failed, and the ring says 90." width="392" align="top"></picture>
</p>

If you'd rather ask than look, [connect Claude Duet](remote-mcp.md).

## Good to know

- Hold the round button to see up to four chats side by side.
- Hold a card to pick several at once.
- Double-tap a message to copy it, or to start a second chat from there.
- The clock next to the paper plane sends a message later.
- The search on the Chats page finds words in old chats, too.
- **Worktree** gives the agent its own copy of the code, if the project uses git.
- **Auto** means it doesn't ask before each step.
- Claude Code's own settings for Bedrock, Vertex or LiteLLM apply here, too.

More: [your phone](phone.md), [what an agent may do](safety.md), [when something is wrong](troubleshooting.md), [Dropbox](dropbox-sync.md), [uninstall](uninstall.md).
