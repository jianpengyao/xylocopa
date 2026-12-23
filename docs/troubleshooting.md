# When something is wrong

Run the commands on this page on your computer, in `~/tidier`. To restart the app, run `./tidier restart` there.

**My phone can't connect.**
Is the computer on and awake? At home, are both on the same Wi-Fi? Outside, is Tailscale on? If the computer has a new address, it needs [a new certificate](phone.md#1-pick-an-address).

**The browser warns me, or the app only says "Reconnecting".**
The phone doesn't trust the certificate. On an iPhone it's usually [the second switch](phone.md#2-open-it). If it worked for a year and then stopped, the certificate has run out. [Make a new one](phone.md#1-pick-an-address).

**It's stuck on loading.**
The phone still has an old copy of the app. Run `.venv/bin/python tools/push_reset.py` and pick your phone. It throws the old copy away, your chats and settings stay. Then close the app on your phone and open it again. If that phone never had notifications on, remove the app from the Home Screen and add it again.

**I forgot my password.**
Run `./tidier password`. It asks for a new one and signs out all your devices. To keep them signed in, add `--keep-sessions`.

**"Too many failed attempts".**
Wait as long as it says. It's never more than 15 minutes. Signing in on the computer itself always works.

**The microphone doesn't work.**
It needs an OpenAI key in `.env`, as `OPENAI_API_KEY`, and a restart. It also needs an address that begins with `https://`.

**No notifications.**
Tap the bell at the top of Agents. An iPhone only shows them if you opened the app from the Home Screen.

**The chat is out of date.**
Tap the round arrow at the top of the chat.

**It says idle, but the agent is working.**
Normal after a restart. It fixes itself at the agent's next step.

**"403 Host not allowed".**
You opened it under a name it doesn't know. Add that name to `TIDIER_ALLOWED_HOSTS` in `.env` and restart.

**"Cross-origin request blocked".**
You probably have a proxy in front of the app, and it changes the `Host` header. Let it pass that on as it came. Or add the address you open, such as `https://my.name:8439`, to `CORS_ORIGINS` in `.env`, after a comma, and restart.

**"403 Hook nonce mismatch".**
Every agent proves with a secret number that its messages really come from it, and this one has the wrong number. Stop the agent and resume it. If that doesn't help, set `TIDIER_HOOK_NONCE_MODE=log` in `.env` and restart. Then the check only writes into the log. Take the line out again when your agents work.

**My own tmux session.**
Don't let its name begin with `td-`. The app thinks those are its own.

**I still see xylocopa somewhere.**
That was the name before Tidier. Old chats keep the paths they were written with, and those still open. If you still have the old app, [move over](move.md).

Still stuck? Look at the end of `logs/orchestrator.log` and `logs/backend-pm2.log`, and [tell me what happened](https://github.com/jianpengyao/xylocopa/issues/new/choose).
