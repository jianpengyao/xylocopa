import { describe, it, expect, vi, beforeEach } from "vitest";
import { act, render, screen } from "@testing-library/react";
import { fetchTasksV2 } from "../lib/api";
import { InboxTasksProvider, useInboxTasks, useInboxTasksActions } from "./InboxTasksContext";

vi.mock("../lib/api", () => ({ fetchTasksV2: vi.fn(), fetchTaskCounts: vi.fn().mockResolvedValue({}), clog: vi.fn() }));
vi.mock("../hooks/useWebSocket", () => ({ useWsEvent: vi.fn() }));

function Inbox() {
  const { tasks } = useInboxTasks();
  const { refetch } = useInboxTasksActions();
  return <button type="button" onClick={refetch}>{tasks.map((t) => t.description).join(", ")}</button>;
}

const refetch = () => act(async () => screen.getByRole("button").click());

describe("InboxTasksProvider", () => {
  beforeEach(() => localStorage.clear());

  it("shows a changed description that is as long as the old one", async () => {
    fetchTasksV2.mockResolvedValue([{ id: "T1", description: "fix teh login" }]);
    render(<InboxTasksProvider><Inbox /></InboxTasksProvider>);
    await refetch();
    expect(screen.getByRole("button")).toHaveTextContent("fix teh login");
    fetchTasksV2.mockResolvedValue([{ id: "T1", description: "fix the login" }]);
    await refetch();
    expect(screen.getByRole("button")).toHaveTextContent("fix the login");
  });
});
