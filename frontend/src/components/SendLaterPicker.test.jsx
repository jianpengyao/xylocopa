import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import SendLaterPicker from "./SendLaterPicker";

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(2026, 11, 23, 12, 0)); // the 1st of this month is a Tuesday
});
afterEach(() => { vi.useRealTimers(); });

const picker = (props) => render(<div><SendLaterPicker onSelect={() => {}} onClose={() => {}} {...props} /></div>);
const day = (n) => screen.getByRole("button", { name: String(n), hidden: true });

it("every button has a name, and the free places before the 1st are no buttons", () => {
  picker();
  for (const b of screen.getAllByRole("button", { hidden: true })) expect(b).toHaveAccessibleName();
  expect(day(1).previousElementSibling.previousElementSibling).toBeEmptyDOMElement();
  expect(day(1).parentElement.children).toHaveLength(2 + 31);
});

it("the chosen day is sent, a day that is over can't be chosen", () => {
  const onSelect = vi.fn();
  picker({ onSelect });
  expect(day(22)).toBeDisabled();
  fireEvent.click(day(24));
  expect(day(24).className).toMatch(/bg-accent /);
  fireEvent.click(screen.getByTitle("Confirm"));
  expect(onSelect).toHaveBeenCalledTimes(1);
  expect(new Date(onSelect.mock.calls[0][0]).getDate()).toBe(24);
});
