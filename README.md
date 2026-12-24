<h1><picture><source media="(prefers-color-scheme: dark)" srcset="docs/pictures/logo-dark.svg"><img src="docs/pictures/logo-light.svg" alt="" width="32"></picture> Tidier</h1>

All your Claude Code sessions, in one tidy app on your phone.

<p align="center">
<a href="https://youtu.be/WOwrLMhnLK4"><img src="docs/pictures/film.webp" alt="A short film. Small colorful agents work on their own things. One of them needs an answer, so the round button on the phone gets a number. A tap, an answer, and it goes on. An idea waits in a nest until somebody has time for it." width="814"></a><br>
<a href="https://youtu.be/WOwrLMhnLK4">Watch the whole film</a> (72 seconds, with music)
</p>

<p align="center">
<img src="docs/pictures/what-idea.webp" alt="Say it now. Start it later. An idea waits in the Inbox. A tap on Start, and an agent hatches from its egg." width="405">
<img src="docs/pictures/what-rounds.webp" alt="Not quite? Go again. An agent climbs from round one to round three, with a note from you for every step. At the top is the picture you wanted." width="405">
<img src="docs/pictures/what-assets.webp" alt="Find what they made. The Assets page has the pictures, videos and web pages of a project." width="405">
<img src="docs/pictures/what-projects.webp" alt="Every project has a home. Five small houses, each as high as the hours that went into it this week." width="405">
<img src="docs/pictures/what-terminal.webp" alt="Chat or terminal? One tap. The same conversation twice, as a chat and in the terminal." width="405">
<img src="docs/pictures/what-screens.webp" alt="Your screens, your colors. Tidier on a computer, a tablet and a phone, each in another theme." width="405">
</p>

## Install

You need a Mac or Linux with Claude Code. Run `claude` once and log in. A Pro or Max plan is enough.

**Let Claude Code do it.** It gets what is missing, sets everything up and helps you with your phone:

```bash
claude plugin install tidier --marketplace jianpengyao/tidier
claude "Install Tidier"
```

**Or do it yourself.** For that you need git, Node.js 22.12+, Python 3.11+, tmux and OpenSSL:

```bash
git clone https://github.com/jianpengyao/tidier.git ~/tidier
cd ~/tidier && ./setup.sh
```

Choose a password when it asks. For the rest, Enter is fine. Then open https://localhost:8439 (a certificate warning is normal) and [set up your phone](docs/phone.md). For use away from home, [get Tailscale first](docs/phone.md#1-pick-an-address).

## Good to know

- It runs on your own computer, which has to stay on.
- Agents don't ask before each step, only before some deletions. [Change that](docs/safety.md)
- Talking instead of typing needs an OpenAI key. [How it works](docs/getting-started.md#talk-to-it)
- [Claude Duet](docs/remote-mcp.md) can put your ideas into the Inbox, if you connect it.
- The setup changes a few things outside its folder. [Which ones](docs/uninstall.md#what-changed-outside-the-folder)
- <a id="telemetry"></a>A small anonymous ping goes out at every start and once a day. [Stop it](docs/phone.md#the-ping)
- Tidier used to be called Xylocopa. If you have that, [here is how to move](docs/move.md).
- It isn't made by Anthropic.

[Docs](docs/getting-started.md) · [What's new](https://github.com/jianpengyao/tidier/releases) · [Apache 2.0](LICENSE)
