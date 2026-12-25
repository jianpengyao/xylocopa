// When the folder of a project is renamed, a browser still has its former name: in the
// address that it opens again, in drafts and in settings of the project. The list of
// projects says what each one was called, so every device can go on where it was.

import { safeSetItem } from "./safeStorage";

/** Map of former name -> name now. */
export function namesNow(folders) {
  return new Map(folders.flatMap((f) => (f.former_names || []).map((was) => [was, f.name])));
}

// Keys of settings that have the name of the project at the end or before the next ":".
const SETTINGS = ["draft:ui:project:", "filebrowser:", "pref:generateSummary:"];

/** What localStorage keeps by former names is kept by the present ones from now on. */
export function moveToNamesNow(folders) {
  const now = namesNow(folders);
  if (!now.size) return;
  try {
    move(now);
  } catch (err) { // only settings: the list of projects has to load without them, too
    console.warn("moveToNamesNow:", err);
  }
}

function move(now) {
  for (const key of Object.keys(localStorage)) {
    const start = SETTINGS.find((s) => key.startsWith(s));
    if (!start) continue;
    const [was] = key.slice(start.length).split(":");
    if (!now.has(was)) continue;
    const moved = start + now.get(was) + key.slice(start.length + was.length);
    if (localStorage.getItem(moved) === null) safeSetItem(moved, localStorage.getItem(key));
    localStorage.removeItem(key);
  }
  const draft = localStorage.getItem("draft:new-task:project");
  if (now.has(draft)) safeSetItem("draft:new-task:project", now.get(draft));
  const unsent = localStorage.getItem("draft:new-task:unsent");
  if (unsent) {
    const launches = JSON.parse(unsent).map((l) => ({ ...l, project: now.get(l.project) || l.project }));
    safeSetItem("draft:new-task:unsent", JSON.stringify(launches));
  }
}
