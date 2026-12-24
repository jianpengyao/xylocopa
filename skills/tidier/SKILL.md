---
name: tidier
description: Installs Tidier and looks after it. Tidier shows all Claude Code sessions in one app on the phone. Use this when the user wants to install or set up Tidier, connect a phone or another device, use it away from home, update it, move over from Xylocopa, or remove it, and when Tidier doesn't start, doesn't load, or a phone can't connect.
---

# Tidier

Tidier runs on the user's own computer, a Mac or Linux, and shows their Claude Code sessions as chats in a web app. Everything about it is in the pages of https://github.com/jianpengyao/tidier, and after the install in `~/tidier/docs`. Read the page you need instead of guessing. If `~/tidier` is there already, go to [Later](#later).

## How to go about it

- Look at the computer first. Then ask all your questions at once, and do the rest yourself.
- You can't type a password. For a line with `sudo`, give the user the whole line for a terminal of their own, say what it's for, and go on when they say it's done.
- Passwords and keys never go into this chat. The user types them into the page, into their terminal, or into `~/tidier/.env`.
- Never run `tmux kill-server`, `pm2 kill` or `pm2 delete all`. The agents and other programs of the user run there. In `~/tidier`, delete only what these pages tell you to, and only after the user's yes.
- Test every step before you go on, with the command that is given for it. Don't say that something works until you have seen it.
- When a step fails, go to [problems.md](problems.md). It has a way to find the cause, also for what nobody has met before, and the fixes for what is known. The setup can run as often as you like and keeps what is there.

## Install

### 1. Look

```bash
uname -sm; for p in node python3 python3.14 python3.13 python3.12 python3.11 tmux openssl git brew uv tailscale; do
  command -v $p >/dev/null || { echo "$p: -"; continue; }
  case $p in tmux) v=$(tmux -V);; openssl) v=$(openssl version);; tailscale) v=$(tailscale ip -4 2>&1);; *) v=$($p --version 2>&1);; esac; echo "$p: $(echo "$v" | head -1)"
done; ls -d ~/tidier ~/xylocopa 2>/dev/null
case $(uname) in Darwin) ipconfig getifaddr en0 || ipconfig getifaddr en1;; *) ip route get 1.1.1.1 | sed -n 's/.* src \([0-9.]*\).*/address: \1/p';; esac
```

It needs Node.js 22.12 or newer, Python 3.11 or newer (another one beside an older `python3` is fine), tmux, OpenSSL and git. For what is missing, [problems.md](problems.md) has the ways to get it. Take the one without `sudo` where there is one.

### 2. Ask

1. **Only at home, or on the go, too?** On the go needs [Tailscale](https://tailscale.com/download), on this computer and on the phone, with the same account. The user installs it, signs in and turns it on (`sudo tailscale up` on Linux, the app on a Mac). Then the address is what `tailscale ip -4` says, and it works at home as well. Only at home, it is the address from step 1.
2. **Where are your projects?** Tidier looks after one folder, `~/tidier-projects` if they have no other wish. Every project is a folder in it.
3. **Is a small anonymous ping all right?** It goes out at every start and once a day, with a random number, the version, the system and the time. If not, run `mkdir -p ~/.tidier && echo "telemetry: false" > ~/.tidier/config.yaml` now, before the first start.

And tell them:

- Agents that they start in Tidier work without asking before each step ([more](https://github.com/jianpengyao/tidier/blob/main/docs/safety.md)).
- Tidier also changes things outside its folder. It installs `pm2`, which keeps it running, and adds a hook to `~/.claude/settings.json` ([all of it](https://github.com/jianpengyao/tidier/blob/main/docs/uninstall.md#what-changed-outside-the-folder)).
- What you are going to install, and where. With nvm, new terminals use the new Node.js from then on.

### 3. Set it up

```bash
git clone https://github.com/jianpengyao/tidier.git ~/tidier
cd ~/tidier && TIDIER_ADDRESS=ADDRESS TIDIER_PROJECTS_DIR="$HOME/tidier-projects" ./setup.sh </dev/null
```

It takes a few minutes, so run the second line in the background or with ten minutes of time. It asks nothing, takes these two answers, and ends with "Done."

- Normal in what it says: this computer doesn't trust the certificate, there is no password yet, and npm counts vulnerabilities. Leave those as they are: `npm audit fix` would change what Tidier was tested with.
- If there are lines with `sudo`, give them to the user. With them, Tidier starts with the computer, and one agent that runs out of memory doesn't end the others.

Test it: `./tidier check`. An `x` may only be at `Password`, which comes next. The line `Page` has the address for this computer, and `Network` the one for the others.

### 4. The password, right away

Until there is a password, whoever opens the page first picks it. So ask the user now to open one of the two addresses and to pick a password with 8 characters or more. The browser warns about the certificate, which is normal: it was made on this computer a minute ago. If no browser is at hand, `./tidier password` in a terminal does it, too.

Test it: `./tidier check` has a `+` at `Password`.

### 5. The phone

Read `~/tidier/docs/phone.md` and go through it with them, one step per message, and wait each time: open the address, tap **Set it up**, trust the certificate, add the app to the Home Screen, tap the bell. On an iPhone, the second switch under Certificate Trust Settings is the one that gets forgotten.

If they would rather do it alone, give them the address and [the same page](https://github.com/jianpengyao/tidier/blob/main/docs/phone.md) to read.

### 6. Test it together

The real test is a first chat. Ask the user to start one on the phone, with "Say hello", for example. `tmux ls` then has a session that begins with `td-`, and soon the answer is on the phone. If it isn't, `tmux capture-pane -p -t td-…` shows what the agent is stuck on.

At the end say in a few lines what they have now: the address, where the projects go, and what else it can do (`~/tidier/docs/getting-started.md`).

## Later

Run these in `~/tidier`, or where `pm2 describe tidier-backend` says it is.

| They want | Do this |
|---|---|
| to know why it doesn't work | [problems.md](problems.md), from the top |
| to connect a phone or another device | `./tidier check`, then step 5 above |
| to use it on the go, or the address has changed | Question 1 above, then a new certificate for that address: `rm certs/selfsigned.*`, step 3 without the first line, and step 5 on every phone. Password and settings stay |
| the newest version | `./tidier update`, then `./tidier check`. Agents go on working. It takes a few minutes, and if the new version doesn't work here, the old one comes back. In the app, they can switch on **Automatic updates** |
| a new password | They run `./tidier password` in their own terminal |
| to talk instead of type | They put their OpenAI key into `.env` as `OPENAI_API_KEY`, then `./tidier restart` |
| to bring everything over from Xylocopa | `docs/move.md`. You may run `./tidier move check`. `move run` is for them, in their own terminal, because it stops the app that you may be running in. Later, `./tidier move projects check` and `run --yes` rename the folder with their projects. Ask them first, and show them which programs are running there |
| to talk to Tidier with Claude Duet | `docs/remote-mcp.md` |
| to get rid of it | `docs/uninstall.md`. Say what will be gone, and wait for a yes |
