import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import useDraft from "./useDraft";
import useLongPress from "./useLongPress";

function Note({ chat, initial }) {
  const [text, setText, clear] = useDraft(chat && `chat:${chat}`, initial);
  return (
    <>
      <textarea value={typeof text === "string" ? text : text.join(",")} onChange={(e) => setText(typeof text === "string" ? e.target.value : e.target.value.split(","))} />
      <button onClick={clear}>sent</button>
    </>
  );
}
const fields = () => document.querySelectorAll("textarea");
const field = () => fields()[0];
const write = (value) => fireEvent.change(field(), { target: { value } });

beforeEach(() => { localStorage.clear(); vi.spyOn(console, "warn").mockImplementation(() => {}); });
afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); });

it.each([["a text", "", "half a thought"], ["a list", [], "a,b"]])("%s that isn't sent yet is there again after a reload", (what, initial, value) => {
  const { unmount } = render(<Note chat="a1" initial={initial} />);
  write(value);
  unmount();
  const again = render(<Note chat="a1" initial={initial} />);
  expect(field()).toHaveValue(value);
  fireEvent.click(screen.getByText("sent"));
  again.unmount();
  render(<Note chat="a1" initial={initial} />);
  expect(field()).toHaveValue("");
});

it("the text of one chat never shows up in another", () => {
  const { rerender } = render(<Note chat="a1" />);
  write("for one");
  rerender(<Note chat="a2" />);
  expect(field()).toHaveValue("");
  write("for two");
  rerender(<Note chat="a1" />);
  expect(field()).toHaveValue("for one");
  rerender(<Note chat="a2" />);
  expect(field()).toHaveValue("for two");
});

it("follows what another tab writes, and survives a broken entry", () => {
  render(<Note chat="a1" />);
  localStorage.setItem("draft:chat:a1", "from the other tab");
  act(() => { window.dispatchEvent(new StorageEvent("storage", { key: "draft:chat:a1" })); });
  expect(field()).toHaveValue("from the other tab");

  localStorage.setItem("draft:chat:a2", "{broken");
  render(<Note chat="a2" initial={["x"]} />);
  expect(fields()[1]).toHaveValue("x");
});

it("goes on without a memory when the browser's storage is blocked", () => {
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
  render(<Note chat="a1" />);
  write("still here");
  expect(field()).toHaveValue("still here");
});

it.each([
  ["a tap", 100, 5, ["tap"]],
  ["a long press", 600, 5, ["long"]],
  ["scrolling", 100, 40, []],
  ["slow scrolling", 600, 40, []],
])("%s on a card does the right thing", (what, ms, way, expected) => {
  vi.useFakeTimers();
  const done = [];
  const Card = () => <div {...useLongPress(() => done.push("long"), () => done.push("tap"))}>card</div>;
  render(<Card />);
  const card = screen.getByText("card");
  fireEvent.pointerDown(card, { clientX: 0, clientY: 0 });
  fireEvent.pointerMove(card, { clientX: 0, clientY: way });
  vi.advanceTimersByTime(ms);
  fireEvent.pointerUp(card);
  expect(done).toEqual(expected);
});
