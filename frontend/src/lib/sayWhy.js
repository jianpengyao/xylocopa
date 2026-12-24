/**
 * "Couldn't archive: Database is locked". A reason that says itself what can't
 * be done stands alone: "Couldn't archive: Can't archive shop yet" says it twice.
 */
export function sayWhy(what, reason) {
  const why = reason?.message || (typeof reason === "string" && reason) || "unknown error";
  return /^(can't|couldn't|cannot|could not)\b/i.test(why) ? why : `${what}: ${why}`;
}
