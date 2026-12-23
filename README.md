<h1><picture><source media="(prefers-color-scheme: dark)" srcset="docs/pictures/logo-dark.svg"><img src="docs/pictures/logo-light.svg" alt="" width="32"></picture> Tidier</h1>

All your Claude Code sessions, in one tidy app on your phone.

See who's waiting. Tap, reply, next.<br>
Save an idea now. Hand it to an agent later.

<p align="center">
<img src="docs/pictures/waiting.webp" alt="A phone with a list of chats. The orange button shows 5. A tap opens a chat, an answer goes out, and the next tap opens the next one. The last chat has a small game in it, and it opens right there." width="290">
</p>

Every project has its own page. Under **Assets** you'll find the pictures, videos and web pages your agents made.

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/pictures/projects-dark.webp"><img src="docs/pictures/projects-light.webp" alt="The list of projects, and the page of one of them with two chats and a few bookmarks." width="405"></picture>
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/pictures/assets-dark.webp"><img src="docs/pictures/assets-light.webp" alt="The Assets page of a small game: drawings, a trailer and a web page. Next to it, the web page is open and you can play." width="405"></picture>
</p>

One tap switches between chat and terminal. With an OpenAI key you can [talk](docs/getting-started.md#talk-to-it) instead of typing, and it cleans up what you said.

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/pictures/chat-and-terminal-dark.webp"><img src="docs/pictures/chat-and-terminal-light.webp" alt="The same conversation twice: as a chat, and in the terminal." width="405"></picture>
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/pictures/voice-dark.webp"><img src="docs/pictures/voice-light.webp" alt="Somebody says: Um, so tell me when the tomatoes need water, but only in winter, no, in summer. The app writes: Tell me when the tomatoes need water, but only in summer." width="405"></picture>
</p>

## Install

You need a Mac or Linux with git, Node.js 22.12+, Python 3.11+, tmux, OpenSSL and Claude Code. Run `claude` once and log in. A Pro or Max plan is enough. For use away from home, [set up Tailscale first](docs/phone.md#1-pick-an-address).

```bash
git clone -b main https://github.com/jianpengyao/xylocopa.git ~/tidier
cd ~/tidier && ./setup.sh
```

Choose a password when it asks, 8 characters or more. For the rest, Enter is fine, but with Tailscale you type in [its address](docs/phone.md#1-pick-an-address). Then open https://localhost:8439 (a certificate warning is normal) and [set up your phone](docs/phone.md).

- Agents don't ask before each step, only before some deletions. [Change that](docs/safety.md)
- It runs on your own computer, which has to stay on.
- The setup changes a few things outside its folder. [Undo it](docs/uninstall.md#what-changed-outside-the-folder)
- <a id="telemetry"></a>A small anonymous ping goes out at every start and once a day. [Stop it](docs/phone.md#the-ping)
- Tidier used to be called Xylocopa. If you have that, [run both and look around first](docs/move.md).
- It isn't made by Anthropic.

## Make it yours

Pick a theme, or mix your own. See where your week went and how much of it worked. Tell [Claude Duet](docs/remote-mcp.md) an idea while you cook, and it lands in your Inbox. If you allow it, it passes messages on to your agents, too.

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/pictures/themes-dark.webp"><img src="docs/pictures/themes-light.webp" alt="The same list of chats on three phones: one yellow, one light blue, one dark teal." width="405"></picture>
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/pictures/getting-more-done-dark.webp"><img src="docs/pictures/getting-more-done-light.webp" alt="How long you spent on each project this week, and how many tasks worked out. Below, a message that came by voice through Claude Duet, and the agent's answer." width="405"></picture>
</p>

[Docs](docs/getting-started.md) · [中文](docs/getting-started-zh.md) · [What's new](https://github.com/jianpengyao/xylocopa/releases) · [Apache 2.0](LICENSE)
