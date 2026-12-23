# Remote MCP endpoint (Claude Duet / claude.ai connectors)

`orchestrator/mcp_remote.py` serves a curated set of Xylocopa's MCP tools over
MCP Streamable HTTP, so Claude Duet, claude.ai, Cowork or Claude Desktop can use
Xylocopa as a **custom connector**. It is off by default and runs as a process of
its own, without the keys from `.env`; the backend and the web UI stay off the
internet.

Claude reaches connectors from Anthropic's cloud, so the endpoint must be public
HTTPS on port **443**. The process itself binds `127.0.0.1` only; a TLS proxy on
443 (Tailscale Funnel below) publishes it.

## What it exposes

| Tier (`XY_REMOTE_MCP_TIER`) | Tools |
| --- | --- |
| `read` | `attention_summary`, `project_list/get`, `agent_list/get`, `session_list/tail/read`, `task_list/get/counts`, `system_health` |
| `inbox` (default) | read + `task_create`, `task_update` — tasks land in the INBOX and do not run until you queue them in the web UI |
| `dispatch` | inbox + `task_dispatch` — queues a task; Xylocopa starts an agent for it |
| `act` | dispatch + `agent_send` (message a running agent, prefixed `[via Claude Duet]`) and `agent_answer` (pick options on an agent's AskUserQuestion card) |

No tier can delete, stop or archive anything. `attention_summary` lists agents
waiting for an answer: question cards with their numbered options, and approval
cards with everything that the agent wants to delete and why.

Approval cards can only be answered in the web UI. In a chat the answer would come
from Claude, and a web page or an e-mail that it has just read might have talked it
into that. Telling the agent "go ahead" with `agent_send` doesn't answer them
either: the command keeps waiting for the card.

The `act` tools are marked destructive (agents act on what they are told, and
usually run with full permissions), so Claude asks before each call; setting
them to **Needs approval** in the connector's tool settings makes that explicit.
They go through Xylocopa's own HTTP API on loopback, signed in as a dedicated
session labelled **Claude Duet (remote MCP)** in the web UI's session list.
Signing that session out there cuts them off; `mcp_remote.py bridge-reset`
lets them sign in again. An idle-locked or expired bridge session is replaced
automatically. Only one that nobody has used for 30 days after it expired needs
`bridge-reset`, too: Xylocopa has forgotten it by then and can't tell it from one
that you signed out.

## Gates on every request

1. **Source IP** — only Anthropic's outbound connector ranges
   (`160.79.104.0/21`, `153.61.208.0/20`, from
   <https://platform.claude.com/docs/en/api/ip-addresses>) by default
   (`XY_REMOTE_MCP_ALLOW_CIDRS=anthropic|any|<cidr,...>`). The client IP is the last
   `X-Forwarded-For` entry, set by the local proxy.
2. **Path** — only `/mcp` answers; everything else is 404.
3. **Bearer token** — `Authorization: Bearer <token>`. Only its SHA-256 is stored
   (`data/remote_mcp/token.sha256`, mode 0600) and it is re-read per request, so
   `revoke` applies at once. Ten bad tokens from one IP in 10 minutes → 429,
   except from the allowlisted ranges: every Claude user shares them, so
   throttling them would let a stranger's connector lock yours out.

Requests and tool calls are logged to `logs/mcp-remote.log`.

## Setup

**Monitor & Settings → Claude Duet** in the web UI goes through these steps with
you. It turns the endpoint on and off, creates the token and shows what is still
missing. Only the `tailscale` command and the part in Claude are left to you, and
Xylocopa doesn't have to restart. By hand:

```bash
# 1. Token (printed once)
.venv/bin/python orchestrator/mcp_remote.py new-token

# 2. Turn it on in .env, and choose a tier if inbox isn't what you want
XY_REMOTE_MCP_PUBLIC_HOST=<machine>.<tailnet>.ts.net
XY_REMOTE_MCP_TIER=inbox

# 3. From now on it starts and restarts together with Xylocopa
./run.sh restart

# 4. Publish 127.0.0.1:8092 on https://<machine>.<tailnet>.ts.net (port 443)
sudo tailscale funnel --bg 8092
```

Funnel makes the whole port public: whatever else `tailscale serve` has on 443,
under another path, is then on the internet, too. It needs HTTPS certificates and the `funnel` node attribute enabled for the
tailnet; the first `tailscale funnel` run prints a link to the admin console if
they are off.

5. In Claude: [**Connectors**](https://claude.ai/customize/connectors) **→ Add → Add custom connector**, URL
   `https://<machine>.<tailnet>.ts.net/mcp`, sign-in method **API key**, sent as
   **Authorization: Bearer**, paste the token. Duet uses the connectors on your
   Claude account. Claude can't change the key of a connector: after a new token,
   remove the connector there and add it again.

On a Team or Enterprise plan only an owner can add it (**Organization settings →
Connectors**), and then everyone in the organization can use it with that one token:
they see your chats and, depending on the tier, give orders to your agents. Use a
personal account if only you should have access.

## Turning it off

**Turn off** in the web UI stops the process and keeps the token for later. To
refuse the token as well:

```bash
.venv/bin/python orchestrator/mcp_remote.py revoke   # refuse every request now, sign out the bridge
sudo tailscale funnel reset                           # unpublish (clears all serve/funnel config)
```

Then remove `XY_REMOTE_MCP_PUBLIC_HOST` from `.env` and restart Xylocopa.

## Troubleshooting

- `deny ip=… (not in allowlist)` in `logs/mcp-remote.log` while Claude can't
  connect: the request came from outside the published ranges. Add the range
  with `XY_REMOTE_MCP_ALLOW_CIDRS=160.79.104.0/21,153.61.208.0/20,<cidr>` (or
  `any`, leaving the token as the only gate).
- From a tailnet device the endpoint answers `403`: tailnet addresses are not in
  the allowlist. That is expected.

## Check it from outside

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://<machine>.<tailnet>.ts.net/mcp
```

From a non-Anthropic address this prints `403` (IP gate). Without Funnel it fails
to connect.
