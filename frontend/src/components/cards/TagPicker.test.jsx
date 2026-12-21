import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";

import TagPicker from "./TagPicker";
import { MODEL_OPTIONS } from "../../lib/constants";

const MODEL_PICKER = MODEL_OPTIONS.map((m) => ({ value: m.value, label: m.version, group: m.family }));

async function openPicker(props) {
  render(
    <TagPicker {...props}>
      <span>trigger</span>
    </TagPicker>,
  );
  fireEvent.click(screen.getByText("trigger"));
  // Popover renders once the rAF position tracker has a position.
  return screen.findByRole("button", { name: props.options[0].label });
}

describe("TagPicker grouped mode", () => {
  it("renders one labelled row per group, in first-seen order, versions in order", async () => {
    await openPicker({ options: MODEL_PICKER, value: "claude-opus-5-6", onSelect: () => {} });

    const grid = document.body.querySelector(".grid");
    expect(grid).not.toBeNull();
    const labels = [...grid.querySelectorAll(":scope > span")]
      .map((el) => el.textContent)
      .filter(Boolean);
    expect(labels).toEqual(["Fable", "Opus", "Sonnet", "Haiku"]);

    const buttons = [...grid.querySelectorAll("button")].map((b) => b.textContent);
    expect(buttons).toEqual(MODEL_OPTIONS.map((m) => m.version));

    // Columns = the longest group (Opus has 4 versions).
    expect(grid.style.gridTemplateColumns).toBe("max-content repeat(4, max-content)");
  });

  it("pads short groups to a full row so the next label starts a new row", async () => {
    await openPicker({ options: MODEL_PICKER, value: "", onSelect: () => {} });
    const grid = document.body.querySelector(".grid");
    // Fable has 3 of 4 versions, Sonnet 3, Haiku 2 → three fillers.
    const spans = [...grid.querySelectorAll(":scope > span")].filter((el) => !el.textContent);
    expect(spans.map((el) => el.style.gridColumn)).toEqual(["span 1", "span 1", "span 2"]);
  });

  it("highlights the selected model and reports the full id on select", async () => {
    const onSelect = vi.fn();
    await openPicker({ options: MODEL_PICKER, value: "claude-opus-5-6", onSelect });
    const grid = document.body.querySelector(".grid");
    const opusRowFirst = [...grid.querySelectorAll("button")][3];
    expect(opusRowFirst.textContent).toBe("5.6");
    expect(opusRowFirst.className).toContain("bg-accent");

    const opus46 = [...grid.querySelectorAll("button")][6];
    expect(opus46.textContent).toBe("4.6");
    fireEvent.click(opus46);
    expect(onSelect).toHaveBeenCalledWith("claude-opus-4-6");
  });
});

describe("TagPicker flat mode", () => {
  it("keeps the wrapping row when options carry no group", async () => {
    const options = [
      { value: "low", label: "Low" },
      { value: "high", label: "High" },
    ];
    await openPicker({ options, value: "high", onSelect: () => {} });
    expect(document.body.querySelector(".grid")).toBeNull();
    expect(screen.getByRole("button", { name: "High" }).parentElement.className).toContain("flex-wrap");
  });
});
