import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";

// Recordings that were waiting under the name the app had before. The name of the old
// database stands here as it is in those browsers: a rename must not touch this file.

// As much of IndexedDB as voiceStore.js uses. dbs: name -> Map of its one object store.
function fakeIndexedDB(dbs) {
  const later = (fn) => setTimeout(fn);
  const answer = (value) => {
    const req = { result: value };
    later(() => req.onsuccess?.());
    return req;
  };
  const objectStore = (jobs) => ({
    get: (key) => answer(jobs.get(key)),
    getAll: () => answer([...jobs.values()]),
    put: (job) => { jobs.set(job.key, job); },
    delete: (key) => { jobs.delete(key); },
  });
  const database = (name) => ({
    close() {},
    createObjectStore: () => objectStore(dbs[name]),
    transaction() {
      if (!dbs[name]) throw new DOMException("no object store", "NotFoundError");
      const tx = { objectStore: () => objectStore(dbs[name]) };
      later(() => later(() => tx.oncomplete?.()));
      return tx;
    },
  });
  return {
    open(name) {
      const req = { result: database(name) };
      later(() => {
        if (!dbs[name]) {
          let aborted = false;
          req.transaction = { abort: () => { aborted = true; } };
          dbs[name] = new Map();
          req.onupgradeneeded?.();
          if (aborted) {
            delete dbs[name];
            req.error = new DOMException("aborted", "AbortError");
            return req.onerror?.();
          }
        }
        req.onsuccess?.();
      });
      return req;
    },
  };
}

const KEY = "draft:chat:aaaa1111bbbb";
let dbs;

beforeEach(() => {
  vi.resetModules();
  dbs = {};
  vi.stubGlobal("indexedDB", fakeIndexedDB(dbs));
});
afterEach(() => { vi.unstubAllGlobals(); });

describe("voice recordings", () => {
  it("that wait under the previous name are found, once", async () => {
    dbs["xylocopa-voice"] = new Map([[KEY, { key: KEY, status: "transcribed", rawText: "hello" }]]);
    const { getVoiceJob, claimVoiceJob } = await import("./voiceStore");
    expect(await getVoiceJob(KEY)).toMatchObject({ rawText: "hello" });
    expect(await claimVoiceJob(KEY)).toMatchObject({ rawText: "hello" });

    vi.resetModules(); // the page is opened again
    expect(await (await import("./voiceStore")).getVoiceJob(KEY)).toBeNull();
  });

  it("are kept where nothing waits, and no empty old database appears", async () => {
    const { getVoiceJob, saveVoiceJob } = await import("./voiceStore");
    await saveVoiceJob(KEY, { status: "pending" });
    expect(await getVoiceJob(KEY)).toMatchObject({ status: "pending" });
    expect(Object.keys(dbs)).toHaveLength(1);
  });
});
