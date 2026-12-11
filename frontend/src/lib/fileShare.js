/**
 * Files leave an iPhone / iPad home-screen app through the share sheet.
 *
 * In an iOS or iPadOS home-screen web app (display-mode: standalone) every
 * way of downloading a file is a top-level navigation: an <a download>, a
 * Content-Disposition: attachment response, a same-origin target=_blank
 * link. WebKit then shows the file, or an "Open in…" splash, in the app's
 * only window. That window has no back button and no share button, so the
 * only way out is to force-quit the app (WebKit bug 290847, open since
 * iOS 18.4, and seen on iPadOS 27.2 with ?download=1).
 *
 * There, a file is fetched by the page and handed to
 * navigator.share({ files }) instead. The system sheet offers Save to Files,
 * opening the file in another app (Books, Acrobat, …), AirDrop and more,
 * and the app never navigates away.
 *
 * FileShareHost (components/FileShareSheet.jsx) is mounted once in App.jsx
 * and shows the progress and the share button. This module is its store, so
 * lib/api.js can route downloads to the host without importing a component.
 */

/** Larger files are not fetched into memory: iOS kills the web app (a 724 MB
 *  file did, see 7452d5a5), and the share sheet hangs on huge files. */
export const MAX_SHARE_BYTES = 100 * 1024 * 1024;

/** iPhone, iPod or iPad. iPadOS 13+ (and an iPhone set to "Request Desktop
 *  Website") report a Mac User-Agent; touch points tell them from a Mac. */
export function isIOSDevice() {
  if (typeof navigator === "undefined") return false;
  const ua = navigator.userAgent || "";
  return /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1);
}

function isStandalone() {
  try {
    return navigator.standalone === true || !!window.matchMedia?.("(display-mode: standalone)")?.matches;
  } catch {
    return false;
  }
}

/** True in an iPhone / iPad home-screen app, where a file must be shared
 *  rather than downloaded or opened in a new tab. */
export function isIOSWebApp() {
  return isIOSDevice() && isStandalone();
}

function fileNameFromUrl(url) {
  const last = String(url).split(/[?#]/)[0].split("/").pop() || "";
  try {
    return decodeURIComponent(last) || "file";
  } catch {
    return last || "file";
  }
}

let _request = null; // { id, url, filename } or null
let _seq = 0;
const _listeners = new Set();
const _notify = () => { for (const l of _listeners) l(_request); };

/**
 * Open the share sheet for `url` (a media URL, as for downloadFile).
 * Returns false when no FileShareHost is mounted. The caller then falls back
 * to its own behaviour.
 */
export function shareFile(url, filename) {
  if (!url || _listeners.size === 0) return false;
  _request = { id: ++_seq, url, filename: filename || fileNameFromUrl(url) };
  _notify();
  return true;
}

export function closeFileShare() {
  if (!_request) return;
  _request = null;
  _notify();
}

/** Host side. The listener gets the current request (or null) right away
 *  and on every change. Returns the unsubscribe function. */
export function subscribeFileShare(listener) {
  _listeners.add(listener);
  listener(_request);
  return () => { _listeners.delete(listener); };
}
