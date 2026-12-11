import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Check, Copy, FileText, RotateCw, Share, X } from "lucide-react";
import { authedFetch } from "../lib/api";
import { MAX_SHARE_BYTES, closeFileShare, subscribeFileShare } from "../lib/fileShare";
import { formatBytes } from "./dropbox/format";

// Share sheet for files in the iPhone / iPad home-screen app (lib/fileShare.js
// says why a download there must not navigate). The file is fetched into
// memory and handed to navigator.share({ files }). WebKit allows that call
// only for a few seconds after a tap (transient activation). If the file
// loads within that window, the system sheet opens on its own. Otherwise
// the "Open in…" button waits for one more tap.

const PROGRESS_INTERVAL_MS = 100;

// The session header goes only to this app's own paths. A third-party URL
// (an external image in chat) gets a plain fetch.
function isOwnPath(url) {
  return url.startsWith("/") && !url.startsWith("//");
}

/** Link for "Copy link": the download URL, absolute, for pasting into Safari. */
function downloadLink(url) {
  if (!isOwnPath(url)) return url;
  const dl = url + (url.includes("?") ? "&" : "?") + "download=1";
  return new URL(dl, window.location.href).href;
}

/** Mounted once (App.jsx). Shows the sheet for the current shareFile() call. */
export function FileShareHost() {
  const [request, setRequest] = useState(null);
  useEffect(() => subscribeFileShare(setRequest), []);
  if (!request) return null;
  return (
    <FileShareSheet
      key={request.id}
      url={request.url}
      filename={request.filename}
      onClose={closeFileShare}
    />
  );
}

export default function FileShareSheet({ url, filename, onClose }) {
  // loading → ready ⇄ sharing; or too-large | unsupported | error
  const [phase, setPhase] = useState("loading");
  const [received, setReceived] = useState(0);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [entered, setEntered] = useState(false);
  const [copied, setCopied] = useState(false);
  const fileRef = useRef(null);
  const alive = useRef(true);
  const copyTimer = useRef(null);

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      clearTimeout(copyTimer.current);
    };
  }, []);

  // Must run in the tap's call stack (the button) or within the tap's
  // transient activation (auto-open after a fast load).
  const share = useCallback(() => {
    const file = fileRef.current;
    if (!file) return;
    setPhase("sharing");
    let pending;
    try {
      pending = navigator.share({ files: [file] });
    } catch (err) {
      pending = Promise.reject(err);
    }
    pending.then(
      () => { if (alive.current) onClose(); },
      (err) => {
        if (!alive.current) return;
        // AbortError: the system sheet was dismissed. NotAllowedError: the
        // tap's activation ran out while the file loaded. InvalidStateError:
        // another share is still open. All of them wait for a tap.
        if (["AbortError", "NotAllowedError", "InvalidStateError"].includes(err?.name)) {
          setPhase("ready");
          return;
        }
        setError(err?.message || "The share sheet could not open.");
        setPhase("error");
      },
    );
  }, [onClose]);

  useEffect(() => {
    const ctl = new AbortController();
    fileRef.current = null;
    setPhase("loading");
    setReceived(0);
    setTotal(0);
    setError("");
    (async () => {
      try {
        const res = isOwnPath(url)
          ? await authedFetch(url, { signal: ctl.signal })
          : await fetch(url, { signal: ctl.signal });
        if (!res.ok) throw new Error(res.status === 404 ? "File not found." : `The server answered ${res.status}.`);
        const length = Number(res.headers.get("Content-Length")) || 0;
        setTotal(length);
        if (length > MAX_SHARE_BYTES) {
          ctl.abort();
          setPhase("too-large");
          return;
        }
        const type = (res.headers.get("Content-Type") || "").split(";")[0].trim() || "application/octet-stream";
        const parts = [];
        let got = 0;
        const reader = res.body?.getReader?.();
        if (reader) {
          let shownAt = 0;
          for (;;) {
            const { done, value } = await reader.read();
            if (done) break;
            parts.push(value);
            got += value.byteLength;
            if (got > MAX_SHARE_BYTES) {
              ctl.abort();
              setTotal(got);
              setPhase("too-large");
              return;
            }
            const now = Date.now();
            if (now - shownAt >= PROGRESS_INTERVAL_MS) {
              shownAt = now;
              setReceived(got);
            }
          }
        } else {
          const blob = await res.blob();
          parts.push(blob);
          got = blob.size;
        }
        setReceived(got);
        if (!length) setTotal(got);
        const file = new File(parts, filename, { type });
        fileRef.current = file;
        if (typeof navigator.share !== "function"
          || (typeof navigator.canShare === "function" && !navigator.canShare({ files: [file] }))) {
          setPhase("unsupported");
          return;
        }
        if (navigator.userActivation?.isActive) share();
        else setPhase("ready");
      } catch (err) {
        if (ctl.signal.aborted) return;
        setError(err?.message || "Could not load the file.");
        setPhase("error");
      }
    })();
    return () => ctl.abort();
  }, [url, filename, attempt, share]);

  useEffect(() => {
    const raf = requestAnimationFrame(() => setEntered(true));
    return () => cancelAnimationFrame(raf);
  }, []);

  useEffect(() => {
    const onKey = (e) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const copyLink = () => {
    navigator.clipboard?.writeText(downloadLink(url)).then(() => {
      if (!alive.current) return;
      setCopied(true);
      clearTimeout(copyTimer.current);
      copyTimer.current = setTimeout(() => setCopied(false), 2000);
    }, () => {});
  };

  const pct = total > 0 ? Math.min(100, Math.round((received / total) * 100)) : null;
  const sizeText = total > 0 ? formatBytes(total) : "";
  let status = "";
  if (phase === "loading") {
    status = received > 0
      ? `Loading… ${formatBytes(received)}${sizeText ? ` of ${sizeText}` : ""}`
      : "Loading…";
  } else if (phase !== "error") {
    status = sizeText;
  }

  return createPortal(
    <div data-overlay className="fixed inset-0 z-[70] flex flex-col justify-end sm:justify-center items-center">
      <div
        className="absolute inset-0 bg-black/40 transition-opacity duration-200"
        style={{ opacity: entered ? 1 : 0, touchAction: "none" }}
        onClick={onClose}
      />
      <div
        role="dialog"
        aria-modal="true"
        aria-label={`Share ${filename}`}
        className="relative z-10 w-full sm:max-w-sm bg-page rounded-t-[20px] sm:rounded-2xl shadow-2xl flex flex-col transition-transform duration-300 ease-[cubic-bezier(0.32,0.72,0,1)]"
        style={{ transform: entered ? "translateY(0)" : "translateY(24px)", paddingBottom: "env(safe-area-inset-bottom, 0px)" }}
      >
        <div className="flex items-start gap-3 px-5 pt-4 pb-3">
          <div className="shrink-0 w-10 h-10 rounded-xl bg-surface flex items-center justify-center">
            <FileText className="w-5 h-5 text-accent" />
          </div>
          <div className="min-w-0 flex-1">
            <h3 className="text-base font-semibold text-heading truncate" title={filename}>{filename}</h3>
            {status && <p className="text-xs text-dim mt-0.5">{status}</p>}
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="shrink-0 w-8 h-8 -mr-2 -mt-1 flex items-center justify-center rounded-lg text-label hover:text-heading hover:bg-input transition-colors"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <div className="px-5 pb-5 pt-1">
          {phase === "loading" && (
            <div
              className="h-1.5 rounded-full bg-surface overflow-hidden"
              role="progressbar"
              aria-label="Loading file"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={pct ?? undefined}
            >
              <div
                className={`h-full rounded-full bg-accent transition-[width] duration-200 ${pct == null ? "w-1/3 animate-pulse" : ""}`}
                style={pct == null ? undefined : { width: `${pct}%` }}
              />
            </div>
          )}

          {(phase === "ready" || phase === "sharing") && (
            <>
              <button
                type="button"
                onClick={share}
                disabled={phase === "sharing"}
                className="w-full flex items-center justify-center gap-2 min-h-[44px] rounded-lg bg-accent text-accent-ink text-sm font-semibold hover:opacity-90 disabled:opacity-60 transition-opacity"
              >
                <Share className="w-4 h-4" />
                {phase === "sharing" ? "Opening…" : "Share / Open in…"}
              </button>
              <p className="text-xs text-dim mt-2 text-center">Save to Files, open it in another app, or AirDrop it.</p>
            </>
          )}

          {(phase === "too-large" || phase === "unsupported") && (
            <>
              <p className="text-sm text-body mb-3">
                {phase === "too-large"
                  ? `Files over ${formatBytes(MAX_SHARE_BYTES)} can't be shared from the app.`
                  : "This device can't share files from the app."}
                {" "}Copy the link and open it in Safari to download the file.
              </p>
              <button
                type="button"
                onClick={copyLink}
                className="w-full flex items-center justify-center gap-2 min-h-[44px] rounded-lg bg-surface text-body text-sm font-medium hover:bg-input transition-colors"
              >
                {copied ? <Check className="w-4 h-4 text-ok" /> : <Copy className="w-4 h-4" />}
                {copied ? "Link copied" : "Copy link"}
              </button>
            </>
          )}

          {phase === "error" && (
            <>
              <p className="text-sm text-danger mb-3">{error}</p>
              <button
                type="button"
                onClick={() => setAttempt((n) => n + 1)}
                className="w-full flex items-center justify-center gap-2 min-h-[44px] rounded-lg bg-surface text-body text-sm font-medium hover:bg-input transition-colors"
              >
                <RotateCw className="w-4 h-4" />
                Try again
              </button>
            </>
          )}
        </div>
      </div>
    </div>,
    document.body,
  );
}
