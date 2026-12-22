import { describe, it, expect } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import ChangeReview from "./ChangeReview";

const FILE = { path: "~/runs/a/x.md", new: false, added: 1, removed: 1, diff: ["@@ line 3", " same", "-old", "+new"], cut: 7 };
const edit = (more) => ({ review: { files: [FILE] }, answer: null, ...more });
const GROUPS = [
  {
    reason: "old runs,\nthe results are kept", total: "2 items in ~/runs, 5 files, 38 GB", more: 0,
    targets: [
      { path: "a", size: "2 files, 1.5 KB", changed: Date.now() / 1000 - 7200 },
      { path: "none", note: "doesn't exist" },
    ],
  },
  { reason: "copies", total: "", targets: [{ path: "cluster:/scratch/old", note: "on another machine" }], more: 0 },
];
const remove = (more, review) => ({
  review: { header: "Delete", groups: GROUPS, command: "rm -rf ~/runs/a", show_command: false, ...review },
  answer: null,
  ...more,
});
const text = (item) => render(<ChangeReview item={item} />).container.textContent;

describe("ChangeReview", () => {
  it("shows what an edit would change", () => {
    expect(text(edit())).toBe("+1 −1Hideline 3 same-old+new… 7 more lines");
  });

  it("shows what would be deleted, grouped by reason", () => {
    expect(text(remove())).toBe(
      "old runs,\nthe results are kept2 items in ~/runs, 5 files, 38 GBHide" +
      "a2 files, 1.5 KB, last changed 2h agononedoesn't exist" +
      "copiescluster:/scratch/oldon another machineThe whole commandShow");
    fireEvent.click(screen.getByText("The whole command"));
    expect(screen.getByText("rm -rf ~/runs/a")).toBeTruthy();
  });

  it("starts with the reasons and totals if the list is long", () => {
    const targets = Array.from({ length: 6 }, (_, i) => ({ path: `run${i}` }));
    const item = remove({}, { groups: [{ ...GROUPS[0], targets, more: 7 }, GROUPS[1]] });
    expect(text(item)).toContain("38 GBShowcopiescluster:/scratch/old");
    fireEvent.click(screen.getByText(GROUPS[0].total));
    expect(screen.getByText("run5")).toBeTruthy();
    expect(screen.getByText("and 7 more")).toBeTruthy();
  });

  it("shows a command that does more than delete", () => {
    const review = { header: "Needs your OK", show_command: true, command: "python3 clean.py" };
    const groups = [{ reason: "caches", total: "", targets: [], more: 0 }];
    expect(text(remove({}, { ...review, groups }))).toBe("cachesThe whole commandHidepython3 clean.py");
    expect(text(remove({ answer: "Allow", done: true }, { ...review, groups }))).toBe("Done:cachesThe whole commandShow");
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
    [remove({ answer: "Allow", done: false }, { header: "Needs your OK" }), "The command failed:"],
  ])("says what became of it (%#)", (item, start) => {
    expect(text(item).startsWith(start)).toBe(true);
  });

  it("says what a command left", () => {
    const left = ["~/1", "~/2", "~/3", "~/4", "~/5", "~/6"];
    expect(text(remove({ answer: "Allow", done: true, left }))).toMatch(/Still there: ~\/1, ~\/2, ~\/3, ~\/4, ~\/5 and 1 more$/);
    expect(text(remove({ answer: "Allow", done: true, left: [] }))).not.toContain("Still there");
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
