import { useCallback, useEffect, useState } from "react";
import { createRemoteMcpToken, fetchRemoteMcp, setRemoteMcp } from "../lib/api";
import { relativeTime } from "../lib/formatters";

// Monitor & Settings > Claude Duet: the setup of the remote MCP endpoint as
// steps that check themselves (routers/remote_mcp.py, docs/remote-mcp.md).
// Only the terminal command and the part in Claude are left to the user.

const POLL_MS = 5000; // while the steps are open
const CONNECTORS_URL = "https://claude.ai/customize/connectors";
const TAILSCALE_URL = "https://tailscale.com/download";

// Every level includes the ones before it (TIERS in mcp_remote.py).
const LEVELS = [
  { tier: "read", label: "Look", about: "See agents, tasks and chats." },
  { tier: "inbox", label: "Add tasks", about: "Put tasks in your Inbox. They wait there until you start them." },
  { tier: "dispatch", label: "Start tasks", about: "Start an agent on a task." },
  { tier: "act", label: "Talk to agents", about: "Send messages to agents and answer their questions." },
];

const smallButton = "shrink-0 px-2 py-1 rounded text-xs font-medium accent-tint-15 text-accent hover:accent-tint-25 transition-colors disabled:opacity-50";
const mainButton = "min-h-[36px] px-4 rounded-lg bg-accent hover:opacity-90 text-accent-ink font-semibold text-xs transition-colors disabled:opacity-50 disabled:cursor-not-allowed";

const later = (a, b) => Boolean(a) && (!b || new Date(a) > new Date(b));

function CopyLine({ value, label }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch { /* the text can be selected by hand */ }
  };
  return (
    <div className="flex items-center gap-2 mt-2">
      <code className="flex-1 min-w-0 px-2 py-1.5 text-xs rounded bg-input text-body border border-divider font-mono [overflow-wrap:anywhere] select-all">
        {value}
      </code>
      <button type="button" onClick={copy} aria-label={`Copy ${label}`} className={smallButton}>
        {copied ? "Copied" : "Copy"}
      </button>
    </div>
  );
}

function Step({ number, title, done, children }) {
  return (
    <li className="flex gap-3" aria-label={`Step ${number}: ${title}${done ? " (done)" : ""}`}>
      <span className={`shrink-0 w-6 h-6 rounded-full flex items-center justify-center text-xs font-semibold ${done ? "ok-tint-15 text-ok" : "bg-elevated text-label"}`}>
        {done ? "✓" : number}
      </span>
      <div className="min-w-0 flex-1 text-xs text-dim leading-relaxed">
        <h3 className="text-sm font-medium text-heading leading-6">{title}</h3>
        {children}
      </div>
    </li>
  );
}

export default function RemoteMcpSettings() {
  const [status, setStatus] = useState(null);
  const [open, setOpen] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(""); // "save" | "off" | "token"
  const [token, setToken] = useState("");
  // What the user changed in step 2; null: as saved.
  const [host, setHost] = useState(null);
  const [tier, setTier] = useState(null);

  const load = useCallback(() => fetchRemoteMcp().then(setStatus).catch((e) => {
    console.warn("Claude Duet status fetch failed:", e);
  }), []);

  useEffect(() => {
    load();
    if (!open) return undefined;
    const timer = setInterval(load, POLL_MS);
    return () => clearInterval(timer);
  }, [open, load]);

  const run = async (name, action) => {
    setBusy(name);
    setError("");
    try {
      await action();
    } catch (e) {
      setError(e.message || "That didn't work");
      load();
    } finally {
      setBusy("");
    }
  };

  if (!status) return null;

  const { tailscale } = status;
  const connected = later(status.last_used_at, status.token_created_at) && Boolean(status.token_created_at);
  const refused = later(status.last_refused_at, status.token_created_at) && later(status.last_refused_at, status.last_used_at);
  const published = connected || (tailscale.published && (!status.enabled || status.public_host === tailscale.host));
  const working = status.enabled && status.running;
  const ready = published && working && Boolean(status.token_created_at);

  const shownHost = host ?? (status.public_host || tailscale.host);
  const shownTier = tier ?? status.tier;
  const unsaved = !status.enabled || shownHost !== status.public_host || shownTier !== status.tier;

  const save = () => run("save", async () => {
    setStatus(await setRemoteMcp({ enabled: true, public_host: shownHost.trim(), tier: shownTier }));
    setHost(null);
    setTier(null);
  });
  const turnOff = () => {
    if (!confirm("Turn off access from Claude? The token stays valid for when you turn it on again.")) return;
    run("off", async () => setStatus(await setRemoteMcp({ enabled: false })));
  };
  const newToken = () => {
    if (status.token_created_at && !confirm(
      "Replace the token? The connector in Claude stops working until you remove it there and add it again with the new token.",
    )) return;
    run("token", async () => {
      setToken((await createRemoteMcpToken()).token);
      await load();
    });
  };
  const toggle = () => {
    setOpen(!open);
    setToken("");
    setError("");
  };

  let dot = "bg-elevated";
  let headline = "Not set up";
  let subline = "Ask Claude Duet or claude.ai what your agents are doing, give them tasks and answer their questions, also by voice.";
  let action = "Set up";
  if (!status.enabled && status.token_created_at) {
    headline = "Off";
    action = "Open";
  } else if (status.enabled && !status.running) {
    dot = "bg-danger";
    headline = "Not running";
    subline = "It is turned on, but it doesn't answer. Turn it off and on again.";
    action = "Open";
  } else if (working && connected) {
    dot = "bg-ok";
    headline = "Connected";
    subline = `Claude last used it ${relativeTime(status.last_used_at)}. It may: ${LEVELS.find((l) => l.tier === status.tier).label.toLowerCase()}.`;
    action = "Settings";
  } else if (working) {
    dot = "bg-attn";
    headline = "Almost there";
    subline = ready ? "Now add it in Claude." : "Some steps are left.";
    action = "Continue";
  }

  return (
    <section>
      <h2 className="text-xs font-semibold text-dim uppercase tracking-wider mb-2">Claude Duet</h2>
      <div className="rounded-xl bg-surface shadow-card p-4">
        <div className="flex items-start justify-between gap-4">
          <div className="min-w-0">
            <p className="text-sm font-medium text-heading flex items-center gap-2">
              <span className={`inline-block w-2.5 h-2.5 rounded-full shrink-0 ${dot}`} />
              {headline}
            </p>
            <p className="text-xs text-dim mt-1 leading-relaxed">{subline}</p>
          </div>
          <button type="button" onClick={toggle} aria-expanded={open} className={smallButton}>
            {open ? "Close" : action}
          </button>
        </div>

        {open && (
          <>
            <ol className="mt-4 pt-4 border-t border-divider space-y-5">
              <Step number={1} title="Publish this computer" done={published}>
                {published ? (
                  <p>The public address leads to this connector only. Xylocopa itself stays private.</p>
                ) : (
                  <p>
                    Claude connects from Anthropic&apos;s servers, so it needs a public address. Tailscale Funnel gives you
                    one, for this connector only. Xylocopa itself stays private.
                  </p>
                )}
                {!published && !tailscale.installed && (
                  <p className="mt-2">
                    Tailscale isn&apos;t installed.{" "}
                    <a href={TAILSCALE_URL} target="_blank" rel="noopener noreferrer" className="text-accent hover:underline">Get Tailscale</a>
                    , or use another tunnel that forwards an HTTPS address to port {status.port} of this computer.
                  </p>
                )}
                {!published && tailscale.installed && !tailscale.host && (
                  <p className="mt-2">Tailscale is installed, but not connected. Run this first:</p>
                )}
                {!published && tailscale.installed && !tailscale.host && <CopyLine value="sudo tailscale up" label="the command" />}
                {!published && tailscale.host && (
                  <>
                    {tailscale.in_the_way && (
                      <p className="mt-2 text-amber-600 dark:text-amber-400">
                        This address already leads to <span className="font-mono break-all">{tailscale.in_the_way}</span>.
                        The command below replaces that.
                      </p>
                    )}
                    <p className="mt-2">Run this in a terminal on this computer:</p>
                    <CopyLine value={`sudo tailscale funnel --bg ${status.port}`} label="the command" />
                    <p className="mt-2">The first time, it may print a link where you have to allow Funnel.</p>
                  </>
                )}
              </Step>

              <Step number={2} title="Turn it on" done={working && !unsaved}>
                <label className="block">
                  Address
                  <input
                    type="text"
                    value={shownHost}
                    onChange={(e) => setHost(e.target.value)}
                    placeholder="machine.tailnet.ts.net"
                    autoCapitalize="none"
                    autoCorrect="off"
                    spellCheck={false}
                    className="mt-1 w-full px-2 py-1.5 text-xs rounded bg-input text-body border border-divider placeholder-hint font-mono"
                  />
                </label>
                <fieldset className="mt-3">
                  <legend>Claude may do this, and everything above it:</legend>
                  <div className="mt-1 space-y-1">
                    {LEVELS.map((level) => (
                      <label key={level.tier} className="flex items-start gap-2 py-1 cursor-pointer">
                        <input
                          type="radio"
                          name="remote-mcp-level"
                          checked={shownTier === level.tier}
                          onChange={() => setTier(level.tier)}
                          className="mt-0.5 shrink-0 accent-[var(--color-accent)]"
                        />
                        <span><span className="text-body font-medium">{level.label}.</span> {level.about}</span>
                      </label>
                    ))}
                  </div>
                </fieldset>
                <p className="mt-1">Claude can never delete or stop anything here, or approve a deletion for you.</p>
                <div className="mt-3 flex items-center gap-3">
                  <button type="button" onClick={save} disabled={Boolean(busy) || !unsaved || !shownHost.trim()} className={mainButton}>
                    {busy === "save" ? "Starting…" : status.enabled ? "Save" : "Turn on"}
                  </button>
                  {status.enabled && (
                    <button type="button" onClick={turnOff} disabled={Boolean(busy)} className="text-xs text-danger hover:underline disabled:opacity-50">
                      {busy === "off" ? "Stopping…" : "Turn off"}
                    </button>
                  )}
                </div>
                {!status.enabled && tailscale.published && (
                  <>
                    <p className="mt-3">While it is off, nothing answers at the public address. To take the address down as well:</p>
                    <CopyLine value="sudo tailscale funnel --https=443 off" label="the command to unpublish" />
                  </>
                )}
              </Step>

              <Step number={3} title="Create a token" done={Boolean(status.token_created_at)}>
                {token ? (
                  <>
                    <p>Copy it now and treat it like a password. Xylocopa can&apos;t show it again.</p>
                    <CopyLine value={token} label="the token" />
                  </>
                ) : (
                  <>
                    <p>
                      {status.token_created_at
                        ? `Created ${relativeTime(status.token_created_at)}. If you no longer have it, create a new one.`
                        : "Claude signs in with it. Without the token, nobody gets in."}
                    </p>
                    <button type="button" onClick={newToken} disabled={Boolean(busy)} className={`${smallButton} mt-2`}>
                      {busy === "token" ? "Creating…" : status.token_created_at ? "New token" : "Create token"}
                    </button>
                  </>
                )}
              </Step>

              <Step number={4} title="Add it in Claude" done={connected}>
                <p>
                  Duet uses the connectors of your Claude account. In a browser, open{" "}
                  <a href={CONNECTORS_URL} target="_blank" rel="noopener noreferrer" className="text-accent hover:underline">Connectors</a>
                  , choose <b className="text-body">Add</b>, then <b className="text-body">Add custom connector</b>, and enter:
                </p>
                {status.url ? <CopyLine value={status.url} label="the URL" /> : <p className="mt-2">The URL appears here after step 2.</p>}
                <ul className="mt-2 space-y-0.5">
                  <li>Sign-in method: <b className="text-body">API key</b></li>
                  <li>Send as: <b className="text-body">Authorization: Bearer</b></li>
                  <li>API key: the token from step 3</li>
                </ul>
                <p className="mt-2">On a Team or Enterprise plan, an owner has to add it.</p>
                {refused && (
                  <p className="mt-2 text-amber-600 dark:text-amber-400">
                    Claude was here {relativeTime(status.last_refused_at)}, but with a wrong token. Remove the connector in
                    Claude and add it again: its key can&apos;t be changed there.
                  </p>
                )}
                <p className="mt-2">
                  Then ask Duet: <span className="text-body">&ldquo;What are my agents doing?&rdquo;</span>{" "}
                  {!connected && ready && "This step gets its check mark as soon as Claude connects."}
                </p>
              </Step>
            </ol>
            {error && <p className="text-xs text-danger mt-4" role="alert">{error}</p>}
          </>
        )}
      </div>
    </section>
  );
}
