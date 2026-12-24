import { expect, it } from "vitest";
import { sayWhy } from "./sayWhy";

it.each([
  [new Error("Database is locked"), "Couldn't archive: Database is locked"],
  ["HTTP 500", "Couldn't archive: HTTP 500"],
  [undefined, "Couldn't archive: unknown error"],
  [new Error("Can't archive shop yet, it has agents that aren't stopped: Parser"), "Can't archive shop yet, it has agents that aren't stopped: Parser"],
  [new Error("Couldn't find the project's folder."), "Couldn't find the project's folder."],
])("says why, and only once that it failed: %s", (reason, message) => {
  expect(sayWhy("Couldn't archive", reason)).toBe(message);
});
