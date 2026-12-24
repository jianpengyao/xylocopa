# When something is wrong

Run the commands on this page on your computer, in `~/tidier`. `./tidier check` finds most of what can be wrong and says what to do. `./tidier restart` restarts the app.

Or let Claude Code find out: `claude plugin install tidier --marketplace jianpengyao/tidier`, then `claude "Tidier doesn't work"`.

**My phone can't connect.**
Is the computer on and awake? At home, are both on the same Wi-Fi? Outside, is Tailscale on? If the computer has a new address, it needs [a new certificate](phone.md#1-pick-an-address).

**The browser warns me, or the app only says "Reconnecting".**
The phone doesn't trust the certificate. On an iPhone it's usually [the second switch](phone.md#2-open-it). If it worked for a year and then stopped, [make a new certificate](phone.md#1-pick-an-address).

**It's stuck on loading.**
The phone still has an old copy of the app. Run `.venv/bin/python tools/push_reset.py` and pick your phone. Then close the app there and open it again. Your chats and settings stay. If that phone never had notifications on, remove the app from the Home Screen and add it again.

**I forgot my password.**
Run `./tidier password`. It asks for a new one and signs out all your devices. To keep them signed in, add `--keep-sessions`.

**"Too many failed attempts".**
Wait as long as it says, 15 minutes at most. Signing in on the computer itself always works.

**The microphone doesn't work.**
It needs [an OpenAI key](getting-started.md#talk-to-it), and an address that begins with `https://`.

**No notifications.**
Tap the bell at the top of Chats. An iPhone only shows them if you opened the app from the Home Screen.

**The chat is out of date.**
Tap the round arrow at the top of the chat.

**It says idle, but the agent is working.**
Normal after a restart. It fixes itself at the agent's next step.

**"403 Host not allowed".**
You opened it under a name it doesn't know. Add that name to `TIDIER_ALLOWED_HOSTS` in `.env` and restart.

**"Cross-origin request blocked".**
You probably have a proxy in front of the app, and it changes the `Host` header. Let it pass that on as it came. Or add the address you open, such as `https://my.name:8439`, to `CORS_ORIGINS` in `.env`, after a comma, and restart.

**"403 Hook nonce mismatch".**
Every agent has a secret number that proves its messages are its own, and this one has the wrong number. Stop the agent and resume it. If that doesn't help, set `TIDIER_HOOK_NONCE_MODE=log` in `.env` and restart. Take the line out again when your agents work.

**An update went wrong.**
The old version comes back, with your chats. `logs/update.log` says why. If the app stays away, run `./tidier start`.

**My own tmux session.**
Don't let its name begin with `td-`. The app thinks those are its own.

**I still see xylocopa somewhere.**
That was the name before Tidier. Old chats keep the paths they were written with, and those still open. If you still have the old app, [move over](move.md).

Still stuck? Look at the end of `logs/backend-pm2-error.log`, and [tell me what happened](https://github.com/jianpengyao/tidier/issues/new/choose).
