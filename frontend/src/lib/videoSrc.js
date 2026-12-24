import { useEffect, useState } from "react";
import { API_FILES_PREFIX, stripAuthParams } from "./urls";

const MEDIA_ERR_DECODE = 3;
const MEDIA_ERR_SRC_NOT_SUPPORTED = 4;
const ASK_FOR_MS = 20_000;
const ASK_AGAIN_MS = 2_000;
const MOST_TRIES = 60;

/**
 * Calls `onThere` when the server has the copy at this address. The server
 * makes it at the first request and goes on when that one ends, so each is
 * short: a phone drops a request when its screen locks, and may give up one
 * that takes a minute. Returns a function that stops the asking.
 */
function waitFor(address, onThere) {
  let tries = 0, stopped = false, request, timer;
  const ask = async () => {
    request = new AbortController();
    timer = setTimeout(() => request.abort(), ASK_FOR_MS);
    const answer = await fetch(address, { headers: { Range: "bytes=0-0" }, signal: request.signal }).catch(() => null);
    clearTimeout(timer);
    if (stopped) return;
    tries += 1;
    // If the answer is a "no", the <video> gets the same and says so.
    if ((answer && answer.status < 500) || tries === MOST_TRIES) onThere();
    else timer = setTimeout(ask, ASK_AGAIN_MS);
  };
  ask();
  return () => {
    stopped = true;
    clearTimeout(timer);
    request.abort();
  };
}

/**
 * Plays a video as this device can: first the file itself, because only the
 * device knows if it can play a 4K one, and then, if it can't, a copy in
 * 1080p. The server makes that on demand, for .mp4 files only.
 *
 * `props` are for the <video>. `converting` is true while the copy is made.
 * `onFail` gets the MediaError, or null, when there is nothing left to try.
 */
export function useVideoSrc(url, onFail) {
  const file = url ? stripAuthParams(url) : null;
  const [refused, setRefused] = useState(null); // the file that this device can't play
  const [ready, setReady] = useState(null);     // the file whose copy is there
  const convertible = !!file && file.startsWith(API_FILES_PREFIX) && /\.mp4$/i.test(file.split("?")[0]);
  const isRefused = convertible && refused === file;
  const converting = isRefused && ready !== file;
  const convert = (yes) => `${url}${url.includes("?") ? "&" : "?"}convert=${yes}`;
  const copy = convertible ? convert(1) : null;

  useEffect(() => (
    converting ? waitFor(copy, () => setReady(file)) : undefined
  ), [converting, copy, file]);

  return {
    converting,
    props: {
      src: !convertible ? url : isRefused && !converting ? copy : convert(0),
      onError: (e) => {
        const error = e.target.error;
        if (converting) return;
        if (convertible && !isRefused && [MEDIA_ERR_DECODE, MEDIA_ERR_SRC_NOT_SUPPORTED].includes(error?.code)) {
          setRefused(file);
          return;
        }
        onFail?.(error);
      },
    },
  };
}
