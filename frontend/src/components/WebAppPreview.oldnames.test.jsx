import { it, expect } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import WebAppPreview from "./WebAppPreview";

// A web app from before a rename asks for the keyboard with the name of that time.
// It stands here as it is in those apps: a rename must not touch this file.

it("gives the keyboard to a web app that asks with an old name", () => {
  render(<WebAppPreview src="about:blank" filename="game" onClose={() => {}} />);
  const frame = screen.getByTitle("game");
  expect(frame).not.toHaveFocus();
  fireEvent(window, new MessageEvent("message", { data: "xylo:focus-preview", source: frame.contentWindow }));
  expect(frame).toHaveFocus();
});
