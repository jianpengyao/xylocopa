import { describe, it, expect } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import ChangeReview from "./ChangeReview";

const FILE = { path: "~/runs/a/x.md", new: false, added: 1, removed: 1, diff: ["@@ line 3", " same", "-old", "+new"], cut: 7 };
const edit = (more) => ({ review: { files: [FILE] }, answer: null, ...more });
const remove = (more) => ({
  review: {
    targets: [
      { path: "~/runs/a", size: "2 files, 1.5 KB", changed: Date.now() / 1000 - 7200 },
      { path: "cluster:/scratch/old", note: "on another machine, contents not checked" },
    ],
    more_targets: 3,
    command: "rm -rf ~/runs/a && make",
  },
  answer: null,
  ...more,
});
const text = (item) => render(<ChangeReview item={item} />).container.textContent;

describe("ChangeReview", () => {
  it("shows what an edit would change", () => {
    expect(text(edit())).toBe("+1 −1Hideline 3 same-old+new… 7 more lines");
  });

  it("shows what a delete would remove, and the command", () => {
    const shown = text(remove());
    expect(shown).toContain("~/runs/a2 files, 1.5 KB, last changed 2h ago");
    expect(shown).toContain("cluster:/scratch/oldon another machine, contents not checked");
    expect(shown).toContain("and 3 more");
    expect(shown).toContain("rm -rf ~/runs/a && make");
  });

  it.each([
    [edit({ answer: "Allow" }), "+1 −1Show"],  // it hasn't run yet
    [edit({ answer: "Allow", done: true }), "Changed:+1 −1Show"],
    [edit({ answer: "Allow", done: false }), "The edit failed, nothing was changed."],
    [edit({ answer: "Deny" }), "Nothing was changed."],
    [edit({ answer: "Timed out" }), "Nothing was changed."],
    [edit({ answer: "The user doesn't want to proceed with this tool call" }), "Nothing was changed."],
    [remove({ answer: "Allow", done: true }), "Deleted:"],
    [remove({ answer: "Allow", done: false }), "The command failed, so this may be only partly deleted:"],
  ])("says what became of it (%#)", (item, start) => {
    expect(text(item).startsWith(start)).toBe(true);
  });

  it("lists the files changed in an allowed folder", () => {
    const changed = [{ ...FILE, path: "~/runs/a/new.md", new: true, removed: 0 }, { ...FILE, edits: 4 }];
    expect(text(edit({ answer: "Always allow", changed }))).toBe(
      "Changed so far, 2 files:~/runs/a/new.mdnew+1 −0Show~/runs/a/x.md4 edits+1 −1Show");
    fireEvent.click(screen.getAllByRole("button")[1]);
    expect(screen.getAllByText("+new")).toHaveLength(1);
  });

  it("copes with a file that can't be compared", () => {
    const item = edit({ review: { files: [{ path: "~/a.bin", new: false, added: null, removed: null, diff: [], cut: 0, note: "not text" }] } });
    expect(text(item)).toBe("not text");
  });
});
