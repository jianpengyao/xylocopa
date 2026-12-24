import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { fetchProjectFile, updateProjectFile } from "../lib/api";
import ProjectFileModal from "./ProjectFileModal";

vi.mock("../lib/api", () => ({ fetchProjectFile: vi.fn(), updateProjectFile: vi.fn(), getMediaToken: () => null }));

// The file on the server. A save with another version than the current one is refused.
let file;
const closed = vi.fn();
const change = (content) => { file = { content, version: `v${Number(file?.version.slice(1) || 0) + 1}` }; };

const click = (element) => act(async () => fireEvent.click(element));
const button = (name) => screen.getByText(name, { selector: "button" });
const editor = () => document.querySelector("textarea");
const escape = () => act(async () => fireEvent.keyDown(window, { key: "Escape" }));
async function open(typed) {
  await act(async () => { render(<ProjectFileModal project="demo" filename="PROGRESS.md" onClose={closed} />); });
  if (typed === undefined) return;
  await click(button("Edit"));
  await act(async () => fireEvent.change(editor(), { target: { value: typed } }));
}

beforeEach(() => {
  file = undefined;
  change("lesson one");
  closed.mockReset();
  fetchProjectFile.mockReset().mockImplementation(async () => ({ exists: true, ...file }));
  updateProjectFile.mockReset().mockImplementation(async (project, path, content, version) => {
    if (version && version !== file.version) {
      throw Object.assign(new Error("PROGRESS.md has changed since you opened it"), { status: 409 });
    }
    change(content);
    return { saved: true, ...file };
  });
  vi.stubGlobal("confirm", vi.fn(() => true));
});
afterEach(() => vi.unstubAllGlobals());

describe("ProjectFileModal", () => {
  it("offers no empty editor when the file couldn't be loaded, but Retry", async () => {
    fetchProjectFile.mockRejectedValueOnce(new Error("Database is locked"));
    await open();
    expect(screen.getByText("Couldn't load PROGRESS.md: Database is locked")).toBeInTheDocument();
    expect(screen.queryByText("Edit")).toBeNull();
    await click(button("Retry"));
    expect(screen.getByText("lesson one")).toBeInTheDocument();
  });

  it("saves twice in a row", async () => {
    await open("lesson two");
    await click(button("Save"));
    expect(editor()).toBeNull();
    await click(button("Edit"));
    await act(async () => fireEvent.change(editor(), { target: { value: "lesson three" } }));
    await click(button("Save"));
    expect(file.content).toBe("lesson three");
    expect(screen.getByText("lesson three")).toBeInTheDocument();
  });

  describe("when an agent changed the file meanwhile", () => {
    beforeEach(async () => {
      await open("mine");
      change("written by an agent");
      await click(button("Save"));
    });

    it("doesn't replace it, says so and keeps the text", async () => {
      expect(file.content).toBe("written by an agent");
      expect(screen.getByText("PROGRESS.md has changed since you opened it")).toBeInTheDocument();
      expect(editor()).toHaveValue("mine");
    });

    it("replaces it if the user wants that", async () => {
      await click(button("Save anyway"));
      expect(file.content).toBe("mine");
      expect(editor()).toBeNull();
      expect(screen.queryByText(/has changed/)).toBeNull();
    });

    it("loads the new version if the user wants that", async () => {
      confirm.mockReturnValueOnce(false);
      await click(button("Load the new version"));
      expect(editor()).toHaveValue("mine");
      await click(button("Load the new version"));
      expect(screen.getByText("written by an agent")).toBeInTheDocument();
      await click(button("Edit"));
      expect(editor()).toHaveValue("written by an agent");
    });

    it("shows the new version after Cancel", async () => {
      await click(button("Cancel"));
      expect(screen.getByText("written by an agent")).toBeInTheDocument();
    });
  });

  it("keeps the text in sight if saving fails", async () => {
    updateProjectFile.mockRejectedValueOnce(new Error("Failed to fetch"));
    await open("mine");
    await click(button("Save"));
    expect(screen.getByText("Failed to fetch")).toBeInTheDocument();
    expect(editor()).toHaveValue("mine");
    expect(screen.queryByText("Save anyway")).toBeNull();
    await click(button("Save"));
    expect(file.content).toBe("mine");
  });
});

describe("closing ProjectFileModal", () => {
  it("asks before a typed text is lost, with Escape as with the X", async () => {
    confirm.mockReturnValue(false);
    await open("mine");
    await escape(); // leaves the editor
    await escape();
    expect(confirm).toHaveBeenCalledExactlyOnceWith("Discard unsaved changes?");
    expect(closed).not.toHaveBeenCalled();
    await click(button("Edit"));
    expect(editor()).toHaveValue("mine");

    await escape();
    confirm.mockReturnValue(true);
    await escape();
    expect(closed).toHaveBeenCalled();
  });

  it("doesn't ask when nothing was typed", async () => {
    await open();
    await click(button("Edit"));
    await escape();
    await escape();
    expect(closed).toHaveBeenCalled();
    expect(confirm).not.toHaveBeenCalled();
  });
});
