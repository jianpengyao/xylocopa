# When something doesn't work

## How to find it

1. **Did it work before?** Then ask what has changed since: a setting, another program, the network, a new version (`tail ~/tidier/logs/update.log`, it can come by itself). This shows the settings without the keys in them, and `~/tidier/.env.example` explains each one:

   ```bash
   sed -E '/^(#|$)/d; s/((KEY|SECRET|TOKEN)[A-Z_]*=).+/\1.../' ~/tidier/.env
   ```

2. **Look.** `./tidier check` in `~/tidier` goes from the programs to the phone, changes nothing, and says at the first `x` what to do. More can be wrong behind that, so run it again after each repair. An older Tidier doesn't know `check` yet: `./tidier update` brings it. If the setup itself stopped, read its last lines.
3. **In the list below?** Do what it says there, then check again. What goes wrong inside the app, such as "Reconnecting", stuck on loading or no notifications, is in `~/tidier/docs/troubleshooting.md`.
4. **Not in the list?** Find the cause before you change anything:
   - Make it fail again with the smallest command that shows it, and read the whole message, not only its last line.
   - See what the part itself says, at that minute:

     | Part | Where |
     |---|---|
     | the server | `logs/backend-pm2-error.log` |
     | the page | `logs/frontend-pm2-error.log` |
     | one agent | `tmux ls`, then `tmux capture-pane -p -t td-…` shows its screen |
     | the phone | ask for a screenshot |

   - Say what you think it is, and run the command that would prove you wrong. The code is all there in `~/tidier`, so look instead of guessing.
5. **Change one thing.** Copy a file before you edit it. Then do again what failed, and `./tidier check`. If it didn't help, put it back before you try the next thing.
6. **Stop and ask** after three tries that didn't help, and before anything that deletes, needs `sudo` or touches another program. Say what is wrong, what you tried, and what you would do next.
7. **Is it a fault in Tidier itself, and a new one?** Then offer to write it up for https://github.com/jianpengyao/tidier/issues/new/choose, so that it gets into this list. Leave out names, addresses, paths and keys, and send nothing without the user's word.

## The setup stops, or Tidier doesn't start any more

**Node.js is missing or older than 22.12.** On a Mac with Homebrew: `brew install node`. Everywhere else, without `sudo`:

```bash
curl -fsSL https://raw.githubusercontent.com/nvm-sh/nvm/v0.42.0/install.sh | bash
. ~/.nvm/nvm.sh && nvm install 24
```

New terminals know it from then on, but your own shell doesn't. Put `. ~/.nvm/nvm.sh;` in front of each command that comes after this: the setup, `pm2` and `./tidier`.

**Python is older than 3.11, or can't make a virtual environment.** The setup shows the line with `sudo` that fits this computer. Without `sudo`:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
~/.local/bin/uv python install 3.12
```

The setup takes `python3.12` by itself if `~/.local/bin` is in the `PATH`. If it isn't, put `export PATH="$HOME/.local/bin:$PATH";` in front of the setup.

**tmux, OpenSSL or git is missing.** The setup shows the line that installs them. It needs `sudo`.

**`npm install -g` ends with EACCES.** npm may not write into its folder. `npm config set prefix ~/.local` gives it another one. Don't do that together with nvm, which doesn't need it.

**A download fails or hangs.** Then the network is in the way. Put what fits in front of `./setup.sh`:

- a company proxy: `HTTPS_PROXY=http://… NO_PROXY=localhost,127.0.0.1`
- "self-signed certificate in certificate chain": the company looks into the traffic. `NODE_EXTRA_CA_CERTS=FILE PIP_CERT=FILE`, with the root certificate of the company as a `.pem`. The user knows where it is, or whom to ask
- slow in China: `npm_config_registry=https://registry.npmmirror.com PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple`

**`~/tidier` holds something else.** Clone into another folder and run the setup there. The rest stays the same.

**"Port … is in use by …"** In a first install, the setup takes another port by itself. Later, ask the user: stop that program, or give Tidier another port in `.env`, 8442 or higher, and run `./tidier restart`. With `PORT`, nobody notices. `FRONTEND_PORT` is part of the address, so every phone has to add the app again.

**"You're not signed in to Claude Code."** The setup only looks for one file. `claude auth status` knows better. If it says no as well, the user runs `claude` in a terminal and signs in. Tidier needs no restart after that.

**`./tidier update` stops with "Your local changes … `frontend/package-lock.json`".** In 1.0.0 a newer npm changed that file. `git checkout -- frontend/package-lock.json`, then again.

**`./tidier update` says "Going back to …".** The new version didn't work here, and the old one runs again. `logs/update.log` has the reason, a few lines above that. If it's something on this computer, repair it and update again. If it's Tidier's own fault, wait for the next version, and see point 7 above.

**`./tidier update` says "You have changed …".** Look at that change with `git diff`, and ask the user what it was for. If they still need it: `git stash`, update, `git stash pop`.

## The check is fine, but the phone can't connect

Then something between the two devices is in the way. In this order:

1. Is the phone in the same Wi-Fi, and not in the guest network or on mobile data? With Tailscale: is it on, on both, with the same account?
2. The firewall of this computer. Linux: `sudo ufw allow 8439/tcp`, or `sudo firewall-cmd --permanent --add-port=8439/tcp && sudo firewall-cmd --reload`. Mac: System Settings, Network, Firewall, and allow `node` there.
3. Many networks in companies, universities and hotels keep devices apart. Then only Tailscale helps.
