import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { ToastProvider } from "../contexts/ToastContext";
import { fetchTaskV2, updateTaskV2 } from "../lib/api";
import { taskBriefCache, taskDetailCache } from "../lib/detailCache";
import TaskDetailPage from "./TaskDetailPage";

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

const click = (element) => act(async () => fireEvent.click(element));
const edit = () => click(screen.getByText("Edit task details"));
const save = () => click(screen.getByRole("button", { name: "Save" }));
const type = (field, value) => act(async () => fireEvent.change(field, { target: { value } }));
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
afterEach(() => vi.unstubAllGlobals());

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
