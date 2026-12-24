import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { ToastProvider } from "../contexts/ToastContext";
import { fetchTaskV2, updateTaskV2 } from "../lib/api";
import { POLL_INTERVAL } from "../lib/constants";
import { taskBriefCache, taskDetailCache } from "../lib/detailCache";
import FloatingTaskCard from "../components/FloatingTaskCard";
import TaskDetailPage from "./TaskDetailPage";

// The two places that edit a task beside the inbox. They share their drafts.

vi.mock("../lib/api", () => ({
  fetchTaskV2: vi.fn(),
  updateTaskV2: vi.fn(),
  dispatchTask: vi.fn(),
  cancelTask: vi.fn(),
  fetchProjects: vi.fn().mockResolvedValue([]),
  getMediaToken: () => null,
}));
vi.mock("../hooks/useWebSocket", () => ({
  default: () => ({ sendWsMessage: () => {} }), useWsEvent: () => {},
  registerViewingTasks: () => {}, unregisterViewingTasks: () => {},
}));

let task; // on the server

async function show(element) {
  // Each visit is a new page load.
  taskDetailCache.invalidate("T1");
  taskBriefCache.invalidate("T1");
  const view = render(
    <MemoryRouter initialEntries={["/tasks/T1"]}>
      <ToastProvider><Routes><Route path="/tasks/:id" element={element} /></Routes></ToastProvider>
    </MemoryRouter>,
  );
  await act(async () => {});
  return view;
}
const showPage = () => show(<TaskDetailPage />);
const showCard = (props) => show(<FloatingTaskCard taskId="T1" onClose={() => {}} {...props} />);

const click = (element) => act(async () => fireEvent.click(element));
const edit = () => click(screen.getByText("Edit task details"));
const save = () => click(screen.getByRole("button", { name: "Save" }));
const type = (field, value) => act(async () => fireEvent.change(field, { target: { value } }));
const title = () => screen.getByText("Title").parentElement.querySelector("input");
const description = () => screen.getByText("Description").parentElement.querySelector("textarea");

beforeEach(() => {
  localStorage.clear();
  task = {
    id: "T1", title: "Login", description: "old text", project_name: "demo", status: "INBOX",
    note: null, notify_at: "2030-01-02T10:00:00Z", created_at: "2026-01-01T10:00:00Z",
  };
  fetchTaskV2.mockReset().mockImplementation(async () => task);
  updateTaskV2.mockReset().mockImplementation(async (id, data) => (task = { ...task, ...data }));
  vi.stubGlobal("confirm", vi.fn(() => true));
});
afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers(); });

describe("TaskDetailPage", () => {
  it("keeps the editor open with the text if saving fails", async () => {
    updateTaskV2.mockRejectedValue(new Error("Failed to fetch"));
    const first = await showPage();
    await edit();
    await type(description(), "a long new text");
    await save();
    expect(screen.getByText("Failed to fetch")).toBeInTheDocument();
    expect(description()).toHaveValue("a long new text");

    first.unmount();
    await showPage();
    expect(description()).toHaveValue("a long new text");
  });

  it("closes the editor when the text is saved, and doesn't open it at the next visit", async () => {
    const first = await showPage();
    await edit();
    await type(description(), "new text");
    await save();
    expect(updateTaskV2).toHaveBeenCalledWith("T1", { description: "new text" });
    expect(screen.queryByText("Title")).toBeNull();
    first.unmount();
    await showPage();
    expect(screen.queryByText("Title")).toBeNull();
  });

  it("opens no old text after the editor was left without typing", async () => {
    const first = await showPage();
    await edit();
    first.unmount();
    task = { ...task, description: "newer text of an agent" };
    await showPage();
    expect(screen.queryByText("Title")).toBeNull();
    expect(screen.getByText("newer text of an agent")).toBeInTheDocument();
  });

  it("doesn't open an editor for drafts of v0.21.0, which were stored without typing", async () => {
    localStorage.setItem("draft:task-edit:T1:title", "Login");
    localStorage.setItem("draft:task-edit:T1:desc", "text of last month");
    await showPage();
    expect(screen.queryByText("Title")).toBeNull();
    expect(screen.getByText("old text")).toBeInTheDocument();
  });

  it("saves only what was typed", async () => {
    vi.useFakeTimers();
    await showPage();
    await edit();
    await type(title(), "Login page");
    task = { ...task, description: "newer text of an agent" };
    await act(async () => vi.advanceTimersByTime(POLL_INTERVAL));
    await save();
    expect(task).toMatchObject({ title: "Login page", description: "newer text of an agent" });
  });

  it("asks before an unsaved text of an earlier visit replaces a newer one", async () => {
    const first = await showPage();
    await edit();
    await type(description(), "my text");
    first.unmount();
    task = { ...task, description: "newer text of an agent" };

    confirm.mockReturnValue(false);
    await showPage();
    expect(confirm.mock.calls[0][0]).toContain("my text");
    expect(screen.queryByText("my text")).toBeNull();
    expect(screen.getByText("newer text of an agent")).toBeInTheDocument();
  });

  it("asks at Save if the text was changed while the editor was open", async () => {
    vi.useFakeTimers();
    await showPage();
    await edit();
    await type(title(), "Login page");
    await type(description(), "my text");
    task = { ...task, description: "newer text of an agent" };
    await act(async () => vi.advanceTimersByTime(POLL_INTERVAL));
    expect(description()).toHaveValue("my text");
    expect(confirm).not.toHaveBeenCalled();

    confirm.mockReturnValue(false);
    await save();
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(task).toMatchObject({ title: "Login page", description: "newer text of an agent" });
  });

  it("forgets the text when the user cancels", async () => {
    const first = await showPage();
    await edit();
    await type(description(), "my text");
    await click(screen.getByRole("button", { name: "Cancel" }));
    first.unmount();
    await showPage();
    expect(screen.queryByText("Title")).toBeNull();
    expect(screen.getByText("old text")).toBeInTheDocument();
  });
});

describe("FloatingTaskCard", () => {
  const field = () => screen.getByPlaceholderText("Jot something down...");
  const leaveField = () => act(async () => fireEvent.blur(field()));

  it("leaves no draft behind when it was only looked at", async () => {
    const card = await showCard();
    card.unmount();
    task = { ...task, description: "newer text of an agent" };
    await showPage();
    expect(screen.queryByText("Title")).toBeNull(); // no editor with the old text, or without the reminder
    expect(screen.getByText("newer text of an agent")).toBeInTheDocument();
  });

  it("saves the note when the field is left", async () => {
    task.note = "old note";
    await showCard();
    await click(screen.getByText("old note"));
    await type(field(), "my note");
    await leaveField();
    expect(updateTaskV2).toHaveBeenCalledExactlyOnceWith("T1", { note: "my note" });
    expect(screen.getByText("my note")).toBeInTheDocument();
    expect(screen.queryByPlaceholderText("Jot something down...")).toBeNull();
  });

  it("saves the note when the card is closed by a tap beside it", async () => {
    const card = await showCard({ onClose: () => card.unmount() });
    field().focus();
    await type(field(), "my note");
    await act(async () => fireEvent.mouseDown(document.body));
    expect(task.note).toBe("my note");

    task = { ...task, note: "written on the desktop" };
    await showCard();
    await click(screen.getByText("written on the desktop"));
    expect(field()).toHaveValue("written on the desktop");
    expect(confirm).not.toHaveBeenCalled();
  });

  it("keeps the note open if saving fails, says why, and brings it back at the next visit", async () => {
    task.note = "old note";
    updateTaskV2.mockRejectedValueOnce(new Error("Failed to fetch"));
    const card = await showCard();
    await click(screen.getByText("old note"));
    await type(field(), "my note");
    await leaveField();
    expect(screen.getByText("Failed to save: Failed to fetch")).toBeInTheDocument();
    expect(field()).toHaveValue("my note");

    card.unmount();
    await showCard();
    await click(screen.getByText("old note"));
    expect(field()).toHaveValue("my note");
  });

  it("still shows a note that v0.21.0 kept only in the browser", async () => {
    // There, a tap beside the card closed it without saving. The task has no note, so it was typed.
    localStorage.setItem("draft:task-edit:T1:note", "my note");
    await showCard();
    expect(field()).toHaveValue("my note");
  });

  it("asks before an unsaved note of an earlier visit replaces a newer one", async () => {
    updateTaskV2.mockRejectedValueOnce(new Error("Failed to fetch"));
    const card = await showCard();
    await type(field(), "my note");
    await leaveField();
    card.unmount();
    task = { ...task, note: "written on the desktop" };

    confirm.mockReturnValue(false);
    await showCard();
    await click(screen.getByText("written on the desktop"));
    expect(confirm.mock.calls[0][0]).toContain("my note");
    expect(field()).toHaveValue("written on the desktop");
    await leaveField();
    expect(task.note).toBe("written on the desktop");
  });

  it("keeps what is typed while the note is being saved", async () => {
    let answer;
    updateTaskV2.mockImplementationOnce((id, data) => new Promise((resolve) => { answer = () => resolve((task = { ...task, ...data })); }));
    await showCard();
    fireEvent.focus(field());
    await type(field(), "my");
    await leaveField();
    fireEvent.focus(field());
    await type(field(), "my note");
    await act(async () => answer());
    expect(field()).toHaveValue("my note");
    await leaveField();
    expect(task.note).toBe("my note");
    expect(confirm).not.toHaveBeenCalled();
  });
});
