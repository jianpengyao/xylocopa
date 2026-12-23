import { useCallback, useEffect, useState } from "react";
import { createRemoteMcpToken, fetchRemoteMcp, setRemoteMcp } from "../lib/api";
import { relativeTime } from "../lib/formatters";
import { APP_NAME } from "../lib/brand";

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

const ago = (time) => (Date.now() - new Date(time) < 60_000 ? "just now" : relativeTime(time));
const labelOf = (tier) => LEVELS.find((level) => level.tier === tier)?.label.toLowerCase() || "unknown";

const later = (a, b) => Boolean(a) && (!b || new Date(a) > new Date(b));

function Warning({ children }) {
  return <p className="mt-2 text-amber-600 dark:text-amber-400 [overflow-wrap:anywhere]">{children}</p>;
}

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
  const [unreachable, setUnreachable] = useState(false);
  const [open, setOpen] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(""); // "save" | "off" | "token"
  const [token, setToken] = useState("");
  // What the user changed in step 2; null: as saved.
  const [host, setHost] = useState(null);
  const [tier, setTier] = useState(null);

  const load = useCallback(() => fetchRemoteMcp().then((found) => {
    setStatus(found);
    setUnreachable(false);
  }).catch((e) => {
    console.warn("Claude Duet status fetch failed:", e);
    setUnreachable(true);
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

  if (!status) {
    return unreachable && (
      <section>
        <h2 className="text-xs font-semibold text-dim uppercase tracking-wider mb-2">Claude Duet</h2>
        <div className="rounded-xl bg-surface shadow-card p-4 flex items-center justify-between gap-4">
          <p className="text-xs text-dim">Couldn&apos;t load its state.</p>
          <button type="button" onClick={load} className={smallButton}>Try again</button>
        </div>
      </section>
    );
  }

  const { tailscale } = status;
  const hasToken = Boolean(status.token_created_at);
  const connected = hasToken && later(status.last_used_at, status.token_created_at);
  const refused = !connected && later(status.last_refused_at, status.token_created_at);
  const working = status.enabled && status.running && status.applied;
  // Only Tailscale can be asked whether the address leads here. Any other tunnel is up to the user.
  const otherTunnel = status.enabled && !(tailscale.installed && status.public_host.endsWith(".ts.net"));
  const renamed = status.enabled && !otherTunnel && tailscale.host && tailscale.host !== status.public_host;
  const published = otherTunnel ? connected : tailscale.published && !renamed;
  const reachable = published || otherTunnel;

  const shownHost = host ?? (status.public_host || tailscale.host);
  const shownTier = tier ?? status.tier;
  const unsaved = !working || shownHost !== status.public_host || shownTier !== status.tier;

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
    if (hasToken && !confirm(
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
  if (status.running && !status.applied) {
    dot = "bg-danger";
    headline = status.enabled ? "Running with other settings" : "Still running";
    subline = `It didn't take over what you chose. Until it does, Claude may still: ${labelOf(status.running_tier)}.`;
    action = "Open";
  } else if (status.enabled && !status.running) {
    dot = "bg-danger";
    headline = "Not running";
    subline = "It is turned on, but it doesn't answer. Turn it on again in step 2.";
    action = "Open";
  } else if (!status.enabled && hasToken) {
    headline = "Off";
    action = "Open";
  } else if (working && connected && reachable) {
    dot = "bg-ok";
    headline = "Connected";
    subline = `Claude last used it ${ago(status.last_used_at)}. It may: ${labelOf(status.tier)}.`;
    action = "Settings";
  } else if (working && connected) {
    dot = "bg-warn";
    headline = "Not reachable";
    subline = `Claude last used it ${ago(status.last_used_at)}, but its public address doesn't lead here now.`;
    action = "Open";
  } else if (working) {
    dot = "bg-warn";
    headline = "Almost there";
    subline = reachable && hasToken ? "Now add it in Claude." : "Some steps are left.";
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
              <Step number={1} title="Get a public address" done={published}>
                {otherTunnel ? (
                  <p>
                    You use <span className="font-mono text-body [overflow-wrap:anywhere]">{status.public_host}</span>. Its tunnel has to
                    forward to port {status.port} of the computer that {APP_NAME} runs on, and to nothing else there.
                  </p>
                ) : published ? (
                  <p>The address leads to this connector{!tailscale.others.length && " and to nothing else"}.</p>
                ) : (
                  <p>
                    Claude connects from Anthropic&apos;s servers, so the connector needs a public address. Tailscale Funnel
                    gives it one.{!tailscale.others.length && ` ${APP_NAME} itself stays private.`}
                  </p>
                )}
                {published && !otherTunnel && tailscale.others.length > 0 && (
                  <Warning>
                    This is public at the same address, too: {tailscale.others.join(", ")}. If it should stay private, give
                    it another port in Tailscale.
                  </Warning>
                )}
                {renamed && (
                  <>
                    <Warning>
                      The Tailscale address of this {APP_NAME} is {tailscale.host}, but step 2 has {status.public_host}. After
                      you change it, add the connector in Claude again, with the new URL.
                    </Warning>
                    <button type="button" onClick={() => setHost(tailscale.host)} className={`${smallButton} mt-2`}>
                      Put the new address into step 2
                    </button>
                  </>
                )}
                {!published && !otherTunnel && !tailscale.installed && (
                  <p className="mt-2">
                    Tailscale isn&apos;t installed on the computer that {APP_NAME} runs on.{" "}
                    <a href={TAILSCALE_URL} target="_blank" rel="noopener noreferrer" className="text-accent hover:underline">Get Tailscale</a>
                    , or use another tunnel that forwards an HTTPS address to port {status.port} there.
                  </p>
                )}
                {!published && !otherTunnel && tailscale.installed && !tailscale.host && (
                  <>
                    <p className="mt-2">Tailscale isn&apos;t connected. Run this on the computer that {APP_NAME} runs on:</p>
                    <CopyLine value={`${tailscale.command} up`} label="the command" />
                  </>
                )}
                {!published && !otherTunnel && !renamed && tailscale.host && (
                  <>
                    {tailscale.in_the_way && (
                      <Warning>
                        This address already leads to <span className="font-mono">{tailscale.in_the_way}</span>. The command
                        below replaces that.
                      </Warning>
                    )}
                    {tailscale.others.length > 0 && (
                      <Warning>
                        The command below makes this public, too, because it has the same address:{" "}
                        {tailscale.others.join(", ")}. If it should stay private, give it another port in Tailscale first.
                      </Warning>
                    )}
                    <p className="mt-2">Run this in a terminal on the computer that {APP_NAME} runs on:</p>
                    <CopyLine value={`${tailscale.command} funnel --bg ${status.port}`} label="the command" />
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
                <p className="mt-1">
                  Claude itself can&apos;t delete or stop anything here, or approve a deletion for you. But with the last two
                  levels it gives orders to agents, and they can.
                </p>
                <div className="mt-3 flex items-center gap-3">
                  <button type="button" onClick={save} disabled={Boolean(busy) || !unsaved || !shownHost.trim()} className={mainButton}>
                    {busy === "save" ? "Starting…" : status.enabled && status.running ? "Save" : "Turn on"}
                  </button>
                  {(status.enabled || status.running) && (
                    <button type="button" onClick={turnOff} disabled={Boolean(busy)} className="text-xs text-danger hover:underline disabled:opacity-50">
                      {busy === "off" ? "Stopping…" : "Turn off"}
                    </button>
                  )}
                </div>
                {!status.enabled && !status.running && hasToken && tailscale.published && (
                  <>
                    <p className="mt-3">While it is off, nothing answers at the public address. To take the address down as well:</p>
                    <CopyLine value={`${tailscale.command} funnel --https=443 off`} label="the command to unpublish" />
                  </>
                )}
              </Step>

              <Step number={3} title="Create a token" done={hasToken}>
                {token ? (
                  <>
                    <p>Copy it now and treat it like a password. {APP_NAME} can&apos;t show it again.</p>
                    <CopyLine value={token} label="the token" />
                  </>
                ) : (
                  <>
                    <p>
                      {hasToken
                        ? `Created ${ago(status.token_created_at)}. If you no longer have it, create a new one.`
                        : "Claude signs in with it. Without the token, nobody gets in."}
                    </p>
                    <button type="button" onClick={newToken} disabled={Boolean(busy)} className={`${smallButton} mt-2`}>
                      {busy === "token" ? "Creating…" : hasToken ? "New token" : "Create token"}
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
                {status.url && !unsaved ? <CopyLine value={status.url} label="the URL" /> : <p className="mt-2">The URL appears here after step 2.</p>}
                <ul className="mt-2 space-y-0.5">
                  <li>Sign-in method: <b className="text-body">API key</b></li>
                  <li>Send as: <b className="text-body">Authorization: Bearer</b></li>
                  <li>API key: the token from step 3</li>
                </ul>
                <p className="mt-2">
                  If there is no API key to choose: take <b className="text-body">No sign-in</b> and add the request
                  header <b className="text-body">Authorization</b> with <b className="text-body">Bearer</b>, a space and the
                  token. A new address can take 10 minutes until Claude finds it.
                </p>
                <p className="mt-2">On the Free plan you can have only one custom connector.</p>
                <Warning>
                  On a Team or Enterprise plan only an owner can add it, under Organization settings &gt; Connectors, and
                  then everyone in the organization can use it with your token. If that isn&apos;t what you want, use a personal
                  account.
                </Warning>
                {refused && (
                  <Warning>
                    Claude was here {ago(status.last_refused_at)}, but with a wrong token. Remove the connector in Claude and
                    add it again: its key can&apos;t be changed there.
                  </Warning>
                )}
                <p className="mt-2">
                  Then ask Duet: <span className="text-body">&ldquo;What are my agents doing?&rdquo;</span>{" "}
                  {!connected && working && "This step gets its check mark as soon as Claude connects."}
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
