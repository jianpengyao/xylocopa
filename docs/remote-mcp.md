# Ask Claude Duet about your agents

Talk to Claude's voice app and ask who is waiting for you. Or tell it an idea on your way home, and it lands in your Inbox.

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-duet-message-dark.webp"><img src="pictures/guide-duet-message-light.webp" alt="A message in a chat that begins with: via Claude Duet." width="392"></picture>
</p>

It's off until you want it. Open Monitor & Settings, go to **Claude Duet** and tap **Set up**. It takes you through four steps:

1. Give your computer a public address with Tailscale Funnel.
2. Choose what Claude may do.
3. Make a token. That's a long password for Claude.
4. Add a custom connector in Claude, with that address and token.

Only this small part gets a public address. The app itself stays private. The connector works in claude.ai, Cowork and Claude Desktop, too.

## What Claude may do

Each level includes the ones before it.

- **Look**: see your agents, tasks and chats
- **Add tasks**: put tasks into your Inbox, where they wait for you. You start with this one.
- **Start tasks**: start an agent on a task
- **Talk to agents**: write to your agents and answer their questions

Claude itself can't delete or stop anything. But with the last two levels it gives orders to agents, and they can. Claude should ask you before it writes to one. To make sure, set those tools to **Needs approval** in the connector's settings.

If an agent wants to delete something, Claude can read the card to you. Only you can say yes, and only in the app.

## Before you turn it on

- **The address is public.** If you already share something else at the same address with `tailscale serve`, the whole internet can see that, too.
- **Keep the token to yourself.** Whoever has it can use this from their own Claude account and read your chats. If it got out, tap **New token**. The old one stops working at once.
- **At work, use a personal account.** On Team and Enterprise only an owner can add the connector, and then everyone in the organization can use it with your token.

The free plan allows one custom connector.

## When it doesn't work

**You made a new token.** Claude can't change the token of a connector. Remove the connector there and add it again.

**It can look, but not write to agents.** It was signed out, or nobody used it for a long time. Run this in `~/tidier`:

```bash
.venv/bin/python orchestrator/mcp_remote.py bridge-reset
```

**You open the address yourself and get "forbidden".** That's right. Only Anthropic's servers get in, and only with the token.

**Claude can't connect at all.** If the address is new, wait ten minutes. Otherwise look into `logs/mcp-remote.log`. If it says "not in allowlist" while Claude tries, Anthropic may have [new addresses](https://platform.claude.com/docs/en/api/ip-addresses). Put them behind the two old ones in `.env` and restart the app:

```
TIDIER_REMOTE_MCP_ALLOW_CIDRS=160.79.104.0/21,153.61.208.0/20,<new range>
```

## Turn it off

Tap **Turn off** on the same page. The token stays for the next time. If you want to get rid of everything, run this in `~/tidier`, too, and remove the connector in Claude:

```bash
.venv/bin/python orchestrator/mcp_remote.py revoke   # throws the token away
sudo tailscale funnel --https=443 off                # takes the address off the internet
```

## Without the app's page

```bash
cd ~/tidier
.venv/bin/python orchestrator/mcp_remote.py new-token   # shows the token, only once
```

Put this into `.env`. The levels are called `read`, `inbox`, `dispatch` and `act` there.

```
TIDIER_REMOTE_MCP_PUBLIC_HOST=<machine>.<tailnet>.ts.net
TIDIER_REMOTE_MCP_TIER=inbox
```

```bash
./tidier restart
sudo tailscale funnel --bg 8441   # the first time, it may show a link where you allow it
```

Then open [Connectors](https://claude.ai/customize/connectors) in Claude, choose **Add**, **Add custom connector**, and enter

- the URL `https://<machine>.<tailnet>.ts.net/mcp`
- sign-in method **API key**, sent as **Authorization: Bearer**
- the token

If there's no API key to choose, take **No sign-in** and add the request header `Authorization` with `Bearer`, a space and the token.

Another tunnel works, too. It has to forward to port 8441 and nothing else, and it has to pass on the caller's address as `X-Forwarded-For`. Without that, anyone can knock, and only the token protects you.

The code is in `orchestrator/mcp_remote.py`. The tools of each level are in `TOOL_TABLE` there.
