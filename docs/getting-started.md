# Your first agent

Here is how to give an agent its first job, and what to try after that. If Tidier isn't on your computer yet, [install it first](../README.md#install). [中文](getting-started-zh.md)

## Give an agent something to do

Tap the plus and write what you want done, the way you would tell a friend. Tap **Pick a project** and take `random-things`. It's there from the start, for everything that doesn't need a project of its own. Then tap the paper plane.

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-new-idea-dark.webp"><img src="pictures/guide-new-idea-light.webp" alt="The sheet behind the plus. It says: Make a web page with a clock on it. The project is random-things, and a ring marks the paper plane." width="392" align="top"></picture>
</p>

The agent starts, and its chat is under **Chats**. You don't have to watch.

For a project of your own, hold the plus, give it a name and paste its GitHub address. Folders that are already in `~/tidier-projects` show up when you tap the round arrow on the Projects page.

Either way, the app puts its own rules for agents into the project's `CLAUDE.md`. What you had in there stays, below them. If it's long, it moves to `README.md`.

## Or save it for later

If you have an idea but no time, tap the inbox icon instead of the plane. When you're ready, open **Inbox**, tap the idea, pick a project, and tap the plane there.

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-pick-project-dark.webp"><img src="pictures/guide-pick-project-light.webp" alt="An idea in the Inbox. The list of projects is open below it." width="392" align="top"></picture>
</p>

If the pile gets too big, tap **Tidy up** at the top. An agent sorts it, asks you first, and then starts what is ready.

## See who's waiting

The round button counts what you haven't read. Tap it and you're in the chat with the oldest message. Answer, tap again. Sometimes an agent gives you a choice, and then you just tap an answer.

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-unread-button-dark.webp"><img src="pictures/guide-unread-button-light.webp" alt="The list of chats. The round button in the corner shows 5." width="392" align="top"></picture>
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-question-dark.webp"><img src="pictures/guide-question-light.webp" alt="An agent asks what to do with half an egg and offers three answers." width="323" align="top"></picture>
</p>

Not now? The hourglass at the top of a chat keeps it quiet until tomorrow, or next week. What you haven't read there still counts on the button.

## It went wrong

Happens. Tap **Stop**, choose **Redo**, write what should be different, and tap **Stop** again. The task goes back to your Inbox with your note on it. The next agent also gets a short summary of what this one tried.

## Find what your agents made

Open a project and swipe the row at the top to **Assets**. It has the pictures, videos, web pages and documents from the project's folder that came up in a chat. Tap a web page and it opens right there.

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-assets-dark.webp"><img src="pictures/guide-assets-light.webp" alt="The Assets page of a project with pictures, a video and a web page." width="392" align="top"></picture>
</p>

To keep a message, double-tap it and tap the bookmark. You'll find it on the project's page.

## Look at the terminal

The terminal icon at the top of a chat opens the same conversation in Claude Code itself. You can type in either one. The arrow takes you back.

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-terminal-dark.webp"><img src="pictures/guide-terminal-light.webp" alt="The terminal of a chat, on a phone." width="392" align="top"></picture>
</p>

If you started Claude Code yourself inside one of your projects, it's listed at the top of Chats. Tap **Add**. If it says **Move here**, tap that. The session closes in your terminal and goes on in the app.

## Talk to it

This needs an OpenAI key, and your recordings go to OpenAI. Put the key into `~/tidier/.env` as `OPENAI_API_KEY` and run `./tidier restart` there. Then tap the microphone, talk, and tap again. The red number is the time you have left.

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-voice-dark.webp"><img src="pictures/guide-voice-light.webp" alt="The microphone is red while you talk. Next to it, the time that is left." width="392" align="top"></picture>
</p>

## Change the colors

Tap the small **OK** at the top of Chats. That's Monitor & Settings, and the themes are a bit further down. You can mix your own there, or make the text bigger.

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-theme-picker-dark.webp"><img src="pictures/guide-theme-picker-light.webp" alt="The list of themes, light ones and dark ones." width="392" align="top"></picture>
</p>

## Where did the week go?

The clock on the Projects page shows how long you've had the chats of each project open. The small ring at the top of a project shows how many of its tasks worked out this week, in percent. A second try counts against it.

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-trackers-time-dark.webp"><img src="pictures/guide-trackers-time-light.webp" alt="Twelve hours this week, by day and by project." width="392" align="top"></picture>
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-trackers-success-dark.webp"><img src="pictures/guide-trackers-success-light.webp" alt="20 tasks this week. 18 are completed, 2 failed, and the ring says 90." width="392" align="top"></picture>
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
