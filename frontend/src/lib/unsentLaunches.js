// Launches from the New Task sheet that the server doesn't have yet.
//
// The sheet closes at once, so until the answer comes this is the only copy of the
// text. What is left over (no connection, or the app was closed) goes back into the
// sheet the next time it opens empty.

import { safeSetItem } from "./safeStorage";

const UNSENT_KEY = "draft:new-task:unsent";
const DESCRIPTION_KEY = "draft:new-task:description";
const ATTACHMENTS_KEY = "draft:new-task:attachments";

const onTheWay = new Set(); // ids of launches that this page still waits for

const read = () => JSON.parse(localStorage.getItem(UNSENT_KEY) || "[]");
const write = (launches) => safeSetItem(UNSENT_KEY, JSON.stringify(launches));

/** Keep { description, attachments } until send() has given it to the server. */
export async function keepUntilSent(launch, send) {
  const id = Math.random().toString(36).slice(2, 10);
  onTheWay.add(id);
  write([...read(), { id, ...launch }]);
  try {
    const result = await send();
    write(read().filter((l) => l.id !== id));
    return result;
  } finally {
    onTheWay.delete(id);
  }
}

/** Make the oldest leftover the draft of the sheet, unless that has one. */
export function restoreUnsent() {
  if (localStorage.getItem(DESCRIPTION_KEY) || localStorage.getItem(ATTACHMENTS_KEY)) return;
  const launches = read();
  const launch = launches.find((l) => !onTheWay.has(l.id));
  if (!launch) return;
  safeSetItem(DESCRIPTION_KEY, launch.description);
  safeSetItem(ATTACHMENTS_KEY, JSON.stringify(launch.attachments));
  write(launches.filter((l) => l !== launch));
}
