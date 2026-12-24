import { useEffect, useRef, useState } from "react";
import { useMonitor } from "../contexts/MonitorContext";
import { installUpdate, lookForUpdates, setUpdatesAuto } from "../lib/api";
import { APP_ENV, APP_NAME, APP_SLUG } from "../lib/brand";
import freshReload from "../lib/freshReload";
import { relativeTime, renderMarkdown } from "../lib/formatters";
import { sayWhy } from "../lib/sayWhy";
import { MissingSection } from "./LoadError";

// Monitor & Settings > Updates (routers/updates.py). tools/update.py does the work: it gets
// the new version ready while the app runs, then the app is away for some seconds.

const POLL_MS = 30000;
const POLL_AT_WORK_MS = 2000;
const TOO_LONG_MS = 4 * 60000; // a version that doesn't work has gone away again by then

const smallButton = "shrink-0 px-2 py-1 rounded text-xs font-medium accent-tint-15 text-accent hover:accent-tint-25 transition-colors disabled:opacity-50";
const mainButton = "mt-3 min-h-[36px] px-4 rounded-lg bg-accent hover:opacity-90 text-accent-ink font-semibold text-xs transition-colors disabled:opacity-50";

/** What the card says: { title, text, trouble, atWork }. */
function describe({ version, releases, run, auto, looked_at, error }, away, lost) {
  if (run?.state === "working") {
    const title = !run.version ? "Updating" : run.by === "itself" ? `Getting ${run.version} ready` : `Updating to ${run.version}`;
    if (lost) return { title, trouble: `${APP_NAME} hasn't come back yet. On its computer, ./${APP_SLUG} check says why.` };
    if (away) return { title, atWork: true, text: `Restarting. ${APP_NAME} will be back in a moment.` };
    return { title, atWork: true, text: `${run.step || "Asking GitHub"}… You can keep working.` };
  }
  const newest = releases[0];
  if (!newest) {
    const checked = looked_at ? `The newest version. Checked ${relativeTime(new Date(looked_at * 1000).toISOString())}.` : "";
    return { title: `${APP_NAME} ${version}`, text: checked, trouble: error && `Couldn't ask GitHub: ${error}` };
  }
  let trouble = "";
  if (run?.version === newest.version && run.state === "failed") trouble = `It couldn't be installed. ${run.why}`;
  if (run?.bad?.includes(newest.version)) {
    trouble = `It didn't work here, so ${version} is back, and nothing is lost.`;
    if (run.version === newest.version && run.why) trouble += ` ${run.why} More is in logs/update.log.`;
  }
  let text = `You have ${version}.`;
  if (auto && !trouble) text += newest.big ? " This is a big step, so it waits for you." : " It installs itself at a quiet moment.";
  return { title: `${APP_NAME} ${newest.version} is out`, text, trouble };
}

export default function UpdateSettings() {
  const { updates: status, updatesError: error, refreshUpdates: refresh, setUpdates } = useMonitor();
  const [busy, setBusy] = useState(""); // "look" | "install" | "auto"
  const [failed, setFailed] = useState("");
  const [open, setOpen] = useState(false);
  const [lost, setLost] = useState(false);
  const loaded = useRef(null); // the version of the server that this page came from

  const atWork = status?.run?.state === "working";
  const away = atWork && Boolean(error);
  useEffect(() => {
    refresh();
    const timer = setInterval(refresh, atWork ? POLL_AT_WORK_MS : POLL_MS);
    return () => clearInterval(timer);
  }, [atWork, refresh]);

  const version = status?.version;
  useEffect(() => {
    if (!version) return;
    loaded.current ??= version;
    if (loaded.current !== version) freshReload();
  }, [version]);

  useEffect(() => {
    if (!away) return undefined;
    const timer = setTimeout(() => setLost(true), TOO_LONG_MS);
    return () => { clearTimeout(timer); setLost(false); };
  }, [away]);

  if (!status) return error && <MissingSection title="Updates" error={error} onRetry={refresh} />;

  const card = describe(status, away, lost);
  const newest = status.releases[0];
  const news = status.run?.state === "done" && status.run.version === version && status.run.url;

  const run = async (name, what, action) => {
    setBusy(name);
    setFailed("");
    try {
      setUpdates(await action());
    } catch (e) {
      setFailed(sayWhy(what, e));
    } finally {
      setBusy("");
    }
  };

  return (
    <section>
      <h2 className="text-xs font-semibold text-dim uppercase tracking-wider mb-2">Updates</h2>
      <div className="rounded-xl bg-surface shadow-card p-4">
        <div className="flex items-start justify-between gap-4">
          <div className="min-w-0" role="status">
            <p className="text-sm font-medium text-heading flex items-center gap-2">
              {card.atWork && <span className="inline-block w-2.5 h-2.5 rounded-full shrink-0 bg-accent animate-pulse" />}
              {card.title}
            </p>
            {card.text && (
              <p className="text-xs text-dim mt-1 leading-relaxed">
                {card.text}
                {!newest && news && (
                  <> <a href={news} target="_blank" rel="noopener noreferrer" className="text-accent hover:underline">What&apos;s new</a></>
                )}
              </p>
            )}
            {card.trouble && <p className="text-xs text-amber-600 dark:text-amber-400 mt-1 leading-relaxed [overflow-wrap:anywhere]">{card.trouble}</p>}
          </div>
          {!atWork && !status.off && (newest ? (
            <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} className={smallButton}>
              {open ? "Close" : "What's new"}
            </button>
          ) : (
            <button type="button" onClick={() => run("look", "Couldn't check", lookForUpdates)} disabled={Boolean(busy)} className={smallButton}>
              {busy === "look" ? "Checking…" : "Check now"}
            </button>
          ))}
        </div>

        {open && newest && !atWork && (
          <div className="mt-3 max-h-80 overflow-y-auto text-xs text-body leading-relaxed [overflow-wrap:anywhere]">
            {status.releases.map((release) => (
              <div key={release.version} className="mb-3">
                {status.releases.length > 1 && <h3 className="text-sm font-medium text-heading">{release.version}</h3>}
                {renderMarkdown(release.notes)}
              </div>
            ))}
          </div>
        )}
        {newest && !atWork && (
          <button
            type="button"
            onClick={() => run("install", "Couldn't update", () => installUpdate(newest.version))}
            disabled={Boolean(busy)}
            className={mainButton}
          >
            {busy === "install" ? "Starting…" : card.trouble ? "Try again" : "Update now"}
          </button>
        )}
        {failed && <p className="text-xs text-danger mt-3" role="alert">{failed}</p>}

        <div className="mt-4 pt-4 border-t border-divider flex items-start justify-between gap-4">
          <div className="min-w-0">
            <h3 className="text-sm font-medium text-heading">Automatic updates</h3>
            <p className="text-xs text-dim mt-1 leading-relaxed">
              New versions install themselves while you&apos;re away and your agents rest. If one doesn&apos;t work here, the old one comes back.
            </p>
            {status.off && (
              <p className="text-xs text-amber-600 dark:text-amber-400 mt-2">
                Turned off by <code className="font-mono">{APP_ENV}_UPDATES</code> in .env.
              </p>
            )}
          </div>
          <button
            type="button"
            role="switch"
            aria-checked={status.auto ? "true" : "false"}
            aria-label="Automatic updates"
            disabled={status.off || Boolean(busy)}
            onClick={() => run("auto", "Couldn't change it", () => setUpdatesAuto(!status.auto))}
            className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors disabled:opacity-50 disabled:cursor-not-allowed ${
              status.auto ? "bg-accent" : "bg-elevated"
            }`}
          >
            <span
              className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
                status.auto ? "translate-x-6" : "translate-x-1"
              }`}
            />
          </button>
        </div>
      </div>
    </section>
  );
}
