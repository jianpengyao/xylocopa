import { useCallback, useEffect, useState } from "react";
import { describe, it, expect, vi, beforeAll, beforeEach, afterEach } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ToastProvider } from "../../contexts/ToastContext";
import { cancelTask, dispatchTask, updateTaskV2, uploadFile } from "../../lib/api";
import useVoiceRecorder from "../../hooks/useVoiceRecorder";
import InboxCard from "./InboxCard";

vi.mock("../../lib/api", () => ({
  updateTaskV2: vi.fn(),
  uploadFile: vi.fn(),
  cancelTask: vi.fn(),
  dispatchTask: vi.fn(),
  regenerateTaskSummary: vi.fn(),
  fetchProjects: vi.fn().mockResolvedValue([]),
  getMediaToken: () => null,
}));
vi.mock("../../hooks/useVoiceRecorder", () => ({ default: vi.fn() }));

// The server's task, and the list that shows it. The list has the answer of a
// save at once, unless `listIsLate`.
let task;
let listIsLate;
const list = {};
const refreshList = () => act(async () => list.refresh());

function List({ open: startOpen = false }) {
  const [shown, setShown] = useState(task);
  const [open, setOpen] = useState(startOpen);
  const onRefresh = useCallback(() => { if (!listIsLate) setShown(task); }, []);
  useEffect(() => { list.refresh = () => setShown(task); }, []);
  return (
    <ToastProvider>
      <button type="button" onClick={() => setOpen((v) => !v)}>open or close</button>
      <InboxCard task={shown} expanded={open} onExpand={() => setOpen((v) => !v)}
        onRefresh={onRefresh} />
    </ToastProvider>
  );
}

const showList = async (props) => { const view = render(<List {...props} />); await act(async () => {}); return view; };
const toggle = () => act(async () => fireEvent.click(screen.getByText("open or close")));
const editor = () => document.querySelectorAll("[contenteditable]")[1];
const sent = (field) => updateTaskV2.mock.calls.map(([, data]) => data).filter((data) => field in data).map((data) => data[field]);

async function type(text) {
  fireEvent.click(editor());
  editor().innerText = text;
  await act(async () => fireEvent.input(editor()));
}
const leaveEditor = () => act(async () => fireEvent.blur(editor()));
const title = () => document.querySelectorAll("[contenteditable]")[0];
async function typeTitle(text) {
  fireEvent.click(title());
  title().innerText = text;
  await act(async () => fireEvent.input(title()));
}

beforeAll(() => {
  // jsdom has no innerText.
  Object.defineProperty(HTMLElement.prototype, "innerText", {
    configurable: true,
    get() { return this.textContent; },
    set(text) { this.textContent = text; },
  });
});

beforeEach(() => {
  localStorage.clear();
  listIsLate = false;
  task = {
    id: "T1", title: "Login", description: "old text", project_name: "demo", status: "INBOX",
    created_at: new Date().toISOString(), use_worktree: true, worktree_name: null, attempt_number: 1,
  };
  updateTaskV2.mockReset().mockImplementation(async (id, data) => (task = { ...task, ...data }));
  uploadFile.mockReset().mockImplementation(async (file) => ({ path: `/u/${file.name}` }));
  dispatchTask.mockReset().mockResolvedValue({});
  cancelTask.mockReset().mockResolvedValue({});
  useVoiceRecorder.mockReset().mockReturnValue({ toggleRecording: vi.fn(), stopRecording: vi.fn() });
  vi.stubGlobal("confirm", vi.fn(() => true));
});

afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers(); });

const attach = (...names) => act(async () => {
  fireEvent.change(document.querySelector("input[type=file]"), { target: { files: names.map((n) => new File(["x"], n)) } });
});

describe("InboxCard on a touch screen", () => {
  // The browser still sends the mousedown and the click of the tap that opened the
  // card, and they hit the title or the text that is there now.
  it.each([["title", 0], ["text", 1]])("needs a second tap before its %s is edited", async (_, index) => {
    await showList();
    const card = screen.getByText("Login");
    await act(async () => { fireEvent.pointerDown(card); fireEvent.pointerUp(card); });
    const field = document.querySelectorAll("[contenteditable]")[index];
    const tap = () => act(async () => { fireEvent.mouseDown(field); fireEvent.click(field); });
    await tap();
    expect(field).toHaveAttribute("contenteditable", "false");
    await tap();
    expect(field).toHaveAttribute("contenteditable", "true");
  });
});

describe("InboxCard description: a draft doesn't replace something newer", () => {
  it("doesn't write a saved text with a blank line again", async () => {
    const first = await showList({ open: true });
    await type("para one\n\npara two");
    await leaveEditor();
    expect(sent("description")).toEqual(["para one\n\npara two"]);
    first.unmount();

    task = { ...task, description: "para one\n\npara two\n\nadded by an agent" };
    updateTaskV2.mockClear();
    await showList();
    expect(updateTaskV2).not.toHaveBeenCalled();
    expect(screen.getByText(/added by an agent/)).toBeInTheDocument();
  });

  it("doesn't write a saved text again if the page was closed before the list had it", async () => {
    listIsLate = true;
    const first = await showList({ open: true });
    await type("new text");
    await leaveEditor();
    expect(sent("description")).toEqual(["new text"]);
    first.unmount();

    task = { ...task, description: "newer text of an agent" };
    updateTaskV2.mockClear();
    await showList();
    expect(updateTaskV2).not.toHaveBeenCalled();
    expect(screen.getByText("newer text of an agent")).toBeInTheDocument();
  });

  it("shows what was typed until the list has it", async () => {
    listIsLate = true;
    await showList({ open: true });
    await type("new text");
    await leaveEditor();
    await toggle();
    expect(screen.getByText("new text")).toBeInTheDocument();
    task = { ...task, description: "newer text of an agent" };
    await refreshList();
    expect(screen.getByText("newer text of an agent")).toBeInTheDocument();
  });

  it("saves at the next visit what could not be saved", async () => {
    updateTaskV2.mockImplementation(() => ({ then: () => {} })); // no answer
    const first = await showList({ open: true });
    await type("typed in the train");
    await leaveEditor();
    first.unmount();

    updateTaskV2.mockReset().mockImplementation(async (id, data) => (task = { ...task, ...data }));
    await showList();
    expect(sent("description")).toEqual(["typed in the train"]);
    expect(task.description).toBe("typed in the train");
  });

  describe("with an unsaved text, and another one on the server since", () => {
    beforeEach(async () => {
      updateTaskV2.mockImplementation(() => ({ then: () => {} }));
      const first = await showList({ open: true });
      await type("typed in the train");
      await leaveEditor();
      first.unmount();
      updateTaskV2.mockReset().mockImplementation(async (id, data) => (task = { ...task, ...data }));
      task = { ...task, description: "written on the desktop" };
    });

    it("shows the newer one and writes nothing", async () => {
      await showList();
      expect(updateTaskV2).not.toHaveBeenCalled();
      expect(screen.getByText("written on the desktop")).toBeInTheDocument();
      expect(confirm).not.toHaveBeenCalled();
    });

    it("asks when the card is opened, and saves the user's text if he wants it", async () => {
      await showList();
      await toggle();
      expect(confirm).toHaveBeenCalledTimes(1);
      expect(confirm.mock.calls[0][0]).toContain("typed in the train");
      expect(editor().innerText).toBe("typed in the train");
      expect(task.description).toBe("typed in the train");
    });

    it("keeps the newer one if the user wants that, and doesn't ask again", async () => {
      confirm.mockReturnValue(false);
      const second = await showList();
      await toggle();
      expect(editor().innerText).toBe("written on the desktop");
      second.unmount();
      await showList({ open: true });
      expect(confirm).toHaveBeenCalledTimes(1);
      expect(updateTaskV2).not.toHaveBeenCalled();
    });
  });

  it("asks when the user has finished typing if the text changed meanwhile", async () => {
    vi.useFakeTimers();
    await showList({ open: true });
    await type("old text, longer");
    task = { ...task, description: "written on the desktop" };
    await refreshList();
    await type("old text, much longer");
    await act(async () => vi.advanceTimersByTime(1000));
    expect(editor().innerText).toBe("old text, much longer");
    expect(updateTaskV2).not.toHaveBeenCalled();
    await leaveEditor();
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(sent("description")).toEqual(["old text, much longer"]);
  });

  it("still asks after a file was attached, because that saved the newer text", async () => {
    await showList({ open: true });
    await type("typed");
    task = { ...task, description: "of an agent" };
    await refreshList();
    const picker = document.querySelector('input[type="file"]');
    await act(async () => fireEvent.change(picker, { target: { files: [new File(["x"], "a.png")] } }));
    expect(sent("description")).toEqual(["of an agent\n[Attached file: /u/a.png]"]);

    await leaveEditor();
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(sent("description").at(-1)).toBe("typed\n[Attached file: /u/a.png]");
  });

  it("asks before the start, too, if the text changed while the user was typing", async () => {
    await showList({ open: true });
    await type("old text, longer");
    task = { ...task, description: "written on the desktop" };
    await refreshList();
    confirm.mockReturnValue(false);
    await act(async () => fireEvent.click(screen.getByTitle("Start"))); // on a phone the editor keeps the focus
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(sent("description")).toEqual([]);
    expect(dispatchTask).toHaveBeenCalledWith("T1");
  });

  it("doesn't take his own saves for changes from elsewhere when the list is late", async () => {
    vi.useFakeTimers();
    listIsLate = true;
    await showList({ open: true });
    await type("one");
    await act(async () => vi.advanceTimersByTime(800));
    await type("one two");
    await act(async () => vi.advanceTimersByTime(800));
    await type("one two three");
    task = { ...task, description: "one" }; // the answer to an earlier request of the list
    await refreshList();
    await leaveEditor();
    expect(sent("description")).toEqual(["one", "one two", "one two three"]);
    expect(confirm).not.toHaveBeenCalled();
    expect(editor().innerText).toBe("one two three");
  });

  it("doesn't write a draft of an earlier version, which has only the text", async () => {
    localStorage.setItem("draft:inbox-desc:T1", JSON.stringify("text of last month"));
    await showList();
    expect(updateTaskV2).not.toHaveBeenCalled();
    expect(screen.getByText("old text")).toBeInTheDocument();
    await toggle();
    expect(confirm.mock.calls[0][0]).toContain("text of last month");
  });

  it("follows the server in an open card as long as nobody types", async () => {
    await showList({ open: true });
    task = { ...task, description: "newer text of an agent" };
    await refreshList();
    expect(editor().innerText).toBe("newer text of an agent");

    await type(`${editor().innerText}, and mine`);
    task = { ...task, description: "one more" };
    await refreshList();
    expect(editor().innerText).toBe("newer text of an agent, and mine");
  });
});

describe("InboxCard attachments", () => {
  it("keeps the blank lines of the description", async () => {
    task.description = "para one\n\npara two\n\n- item";
    await showList({ open: true });
    await attach("a.png");
    expect(task.description).toBe("para one\n\npara two\n\n- item\n[Attached file: /u/a.png]");
  });

  it("keeps the first file if a second one follows before the list is up to date", async () => {
    listIsLate = true;
    await showList({ open: true });
    await attach("a.png");
    await attach("b.png");
    expect(task.description).toBe("old text\n[Attached file: /u/a.png]\n[Attached file: /u/b.png]");
    await type("old text, longer");
    await leaveEditor();
    expect(task.description).toBe("old text, longer\n[Attached file: /u/a.png]\n[Attached file: /u/b.png]");
  });
});

describe("InboxCard worktree name", () => {
  const openPicker = async () => {
    fireEvent.click(screen.getByText("Worktree"));
    return screen.findByPlaceholderText("name (empty = random)");
  };
  // As with a keyboard: each key adds to what the field shows.
  const keys = async (field, text) => {
    field.focus();
    for (const key of text) {
      await act(async () => {
        fireEvent.change(field, { target: { value: field.value + key } });
      });
    }
  };

  it("takes every key, and saves once", async () => {
    listIsLate = true; // the answers come after the last key
    await showList({ open: true });
    const field = await openPicker();
    await keys(field, "fix-login");
    expect(field.value).toBe("fix-login");
    fireEvent.keyDown(field, { key: "Enter" });
    await waitFor(() => expect(sent("worktree_name")).toEqual(["fix-login"]));
  });

  it("saves it when the picker is closed by a tap beside it", async () => {
    await showList({ open: true });
    const field = await openPicker();
    await keys(field, "fix-login");
    await act(async () => fireEvent.pointerDown(document.body));
    expect(task.worktree_name).toBe("fix-login");
  });

  it("shows a name that was changed elsewhere", async () => {
    await showList({ open: true });
    const field = await openPicker();
    await keys(field, "mine");
    fireEvent.blur(field);
    await waitFor(() => expect(task.worktree_name).toBe("mine"));
    task = { ...task, worktree_name: "theirs" };
    await refreshList();
    expect(field.value).toBe("theirs");
  });

  it("starts the task in the worktree that was just typed", async () => {
    await showList({ open: true });
    const field = await openPicker();
    await keys(field, "fix-login");
    let nameAtStart;
    dispatchTask.mockImplementation(async () => { nameAtStart = task.worktree_name; });
    await act(async () => fireEvent.click(screen.getByTitle("Start")));
    expect(nameAtStart).toBe("fix-login");
  });
});

describe("InboxCard title", () => {
  it("starts the task with the title that was just typed", async () => {
    await showList({ open: true });
    await typeTitle("Login page");
    let titleAtStart;
    dispatchTask.mockImplementation(async () => { titleAtStart = task.title; });
    await act(async () => fireEvent.click(screen.getByTitle("Start task"))); // on a phone the editor keeps the focus
    expect(titleAtStart).toBe("Login page");
  });

  it("doesn't change the title under the user's hands", async () => {
    await showList({ open: true });
    await typeTitle("Login page");
    task = { ...task, title: "Fix the login" }; // an agent has sorted the inbox
    await refreshList();
    expect(title().innerText).toBe("Login page");
  });

  it("doesn't forget an unsaved title that was stored before an update of the app", async () => {
    localStorage.setItem("draft:inbox-title:T1", "Login page"); // as v0.21.0 and v0.21.1 store it
    await showList({ open: true });
    expect([title().innerText, ...confirm.mock.calls.flat()].join()).toContain("Login page"); // shown, or asked about
  });

  it("asks before an unsaved title of an earlier visit replaces a newer one", async () => {
    const first = await showList({ open: true });
    await typeTitle("Login page");
    first.unmount();
    task = { ...task, title: "Sign-in" };

    confirm.mockReturnValue(false);
    await showList({ open: true });
    expect(title().innerText).toBe("Sign-in");
    fireEvent.click(title());
    await act(async () => fireEvent.blur(title()));
    expect(task.title).toBe("Sign-in");
  });
});

describe("InboxCard start while something isn't in the text yet", () => {
  // The card may wait, ask or take no tap; but the agent must not start without it.
  beforeEach(() => confirm.mockReturnValue(false));

  it("doesn't leave out a file that is still uploading", async () => {
    let arrived;
    uploadFile.mockImplementation((file) => new Promise((resolve) => { arrived = () => resolve({ path: `/u/${file.name}` }); }));
    const started = [];
    dispatchTask.mockImplementation(async () => { started.push(task.description); });
    await showList({ open: true });
    await attach("plan.pdf");
    const start = screen.getByTitle("Start task");
    await act(async () => fireEvent.click(start));
    await act(async () => arrived());
    if (!started.length) await act(async () => fireEvent.click(start));
    expect(started).toEqual(["old text\n[Attached file: /u/plan.pdf]"]);
  });

  it.each(["recording", "voiceLoading", "refining"])("doesn't leave out a dictation (%s)", async (state) => {
    useVoiceRecorder.mockReturnValue({ toggleRecording: vi.fn(), stopRecording: vi.fn(), [state]: true });
    await showList({ open: true });
    await act(async () => fireEvent.click(screen.getByTitle("Start task")));
    expect(dispatchTask).not.toHaveBeenCalled();
  });
});

describe("InboxCard errors", () => {
  it("says why a file is not attached, and attaches the others", async () => {
    uploadFile.mockImplementation(async (file) => {
      if (file.name === "big.zip") throw new Error("File too large");
      return { path: `/u/${file.name}` };
    });
    await showList({ open: true });
    await attach("big.zip", "a.png");
    expect(screen.getByText("Upload failed: File too large")).toBeInTheDocument();
    expect(task.description).toBe("old text\n[Attached file: /u/a.png]");
  });

  it("says why the task didn't start", async () => {
    dispatchTask.mockRejectedValue(new Error("Project is at capacity"));
    await showList({ open: true });
    await act(async () => fireEvent.click(screen.getByTitle("Start")));
    expect(screen.getByText("Couldn't start: Project is at capacity")).toBeInTheDocument();
    expect(screen.getByText("Login")).toBeInTheDocument();
  });

  it("is out of sight while the task starts, and can be edited if that failed", async () => {
    let fail;
    dispatchTask.mockImplementation(() => new Promise((_, reject) => { fail = reject; }));
    await showList({ open: true });
    await act(async () => fireEvent.click(screen.getByTitle("Start")));
    expect(screen.queryByRole("button", { name: /Login/ })).toBeNull();

    await act(async () => fail(new Error("Project is at capacity")));
    expect(editor().innerText).toBe("old text");
    await type("old text, longer");
    await leaveEditor();
    expect(task.description).toBe("old text, longer");
  });

  const click = (element) => act(async () => fireEvent.click(element));
  it.each([
    ["a title", async () => { await typeTitle("Login page"); await act(async () => fireEvent.blur(title())); }],
    ["a reminder", async () => { await click(screen.getByTitle("Set notification time")); await click(screen.getByText("Tomorrow")); }],
    ["another setting", async () => { await click(screen.getByText("Auto")); await click(await screen.findByText("Off")); }],
    ["a file that is already uploaded", () => attach("a.png")],
    ["the deletion", () => click(screen.getByTitle("Delete task"))],
  ])("says why the server didn't take %s", async (what, change) => {
    updateTaskV2.mockRejectedValue(new Error("Failed to fetch"));
    cancelTask.mockRejectedValue(new Error("Failed to fetch"));
    await showList({ open: true });
    await change();
    expect(screen.getByText(/Failed to fetch/)).toBeInTheDocument();
  });

  it("shows the message of a failed dictation", async () => {
    await showList({ open: true });
    act(() => useVoiceRecorder.mock.lastCall[0].onError("Transcription failed — try again."));
    expect(screen.getByText("Transcription failed — try again.")).toBeInTheDocument();
  });
});
