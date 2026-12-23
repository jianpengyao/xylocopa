import { beforeEach, expect, it, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";
import useEditDraft from "./useEditDraft";

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal("confirm", vi.fn(() => true));
});

/** One window that shows the text `saved` of the server. */
function openWindow(saved) {
  const { result, rerender } = renderHook(({ text }) => useEditDraft("t", text), { initialProps: { text: saved } });
  return {
    get draft() { return result.current; },
    /** This window has the server's text now. */
    list: (text) => rerender({ text }),
    // The browser tells the other windows about each change in the storage.
    do: (what) => {
      act(() => { what(result.current); });
      act(() => { window.dispatchEvent(new StorageEvent("storage", { key: "draft:t" })); });
    },
  };
}

it("a second window doesn't take the user's own saves for changes from elsewhere", () => {
  const first = openWindow("old");
  const second = openWindow("old");
  for (const text of ["buy milk", "buy milk and tea", "buy milk, tea, rice"]) {
    first.do((d) => d.setText(text));
    expect(second.draft).toMatchObject({ text, outdated: false });
    first.do((d) => d.sending(text));
    expect(second.draft.outdated).toBe(false);
  }
  second.list("buy milk"); // its list is one save behind
  first.do((d) => d.markSaved("buy milk and tea"));
  expect(second.draft).toMatchObject({ text: "buy milk, tea, rice", outdated: false });
  second.list("old");
  expect(second.draft.outdated).toBe(false);
});

it("a window that opens while the other one saves doesn't either", () => {
  const first = openWindow("old");
  first.do((d) => d.setText("one"));
  first.do((d) => d.sending("one"));
  first.do((d) => d.markSaved("one"));
  first.do((d) => d.setText("one two"));
  first.do((d) => d.sending("one two"));
  first.do((d) => d.markSaved("one two"));
  first.do((d) => d.setText("one two three"));
  expect(openWindow("one").draft).toMatchObject({ text: "one two three", outdated: false });
});

it("both windows see a real change from elsewhere", () => {
  const first = openWindow("old");
  const second = openWindow("old");
  first.do((d) => d.setText("mine"));
  second.list("of an agent");
  first.list("of an agent");
  expect(first.draft.outdated).toBe(true);
  expect(second.draft.outdated).toBe(true);
  let answer;
  second.do((d) => { answer = d.settle(); });
  expect(answer).toBe("mine");
  expect(first.draft.outdated).toBe(false); // asked once, not in each window
});
