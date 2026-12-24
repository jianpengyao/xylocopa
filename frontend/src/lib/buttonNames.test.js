import { expect, it } from "vitest";
/* global process */
import fs from "node:fs";
import path from "node:path";

// A button that shows only an icon has no name for a screen reader, unless it
// has an aria-label or a title.
const SRC = path.resolve(process.cwd(), "src");
const FILES = fs.readdirSync(SRC, { recursive: true }).filter((f) => f.endsWith(".jsx") && !/\.test|testutil/.test(f));

/** Where the tag that begins at `i` ends. The code in its attributes can have a ">", too. */
function tagEnd(code, i) {
  for (let depth = 0; i < code.length; i++) {
    if (code[i] === "{") depth++;
    else if (code[i] === "}") depth--;
    else if (code[i] === ">" && !depth) return i + 1;
  }
  return i;
}

/** What JSX says without its comments, icons and tags. */
function words(jsx) {
  let rest = jsx.replace(/\{\/\*[\s\S]*?\*\/\}/g, "").replace(/<svg[\s\S]*?<\/svg>/g, "");
  for (let i; (i = rest.search(/<[/A-Za-z]/)) >= 0;) rest = rest.slice(0, i) + rest.slice(tagEnd(rest, i));
  return rest.trim();
}

/** The lines on which a button without a name begins. */
const nameless = (code) => [...code.matchAll(/<(button|DraggableFab)\b/g)].filter(({ 1: tag, index }) => {
  const end = tagEnd(code, index);
  return !/\s(aria-label|ariaLabel|title)=/.test(code.slice(index, end)) && !words(code.slice(end, code.indexOf(`</${tag}>`, end)));
}).map(({ index }) => code.slice(0, index).split("\n").length);

/** The same for the fields: a <label> around one is a name, a text next to it isn't. Not `<input>` in a comment. */
const namelessFields = (code) => [...code.matchAll(/(?<!`)<(input|textarea|select)\b/g)].filter(({ index }) => {
  const tag = code.slice(index, tagEnd(code, index));
  const before = code.slice(0, index);
  return !/\s(aria-label|aria-hidden|title|placeholder)=|type="(file|hidden)"/.test(tag)
    && before.lastIndexOf("<label") <= before.lastIndexOf("</label>");
}).map(({ index }) => code.slice(0, index).split("\n").length);

it("a button without a name is found", () => {
  expect(nameless("<button onClick={() => go(a > b)}>\n<svg><path d='' /></svg></button>")).toEqual([1]);
  expect(nameless("<p>\n<button>{/* close */}<X className={`w-4 ${a}`} /></button>")).toEqual([2]);
  expect(nameless("<DraggableFab onClick={go}><X /></DraggableFab>\n<DraggableFab ariaLabel=\"Next\"><X /></DraggableFab>")).toEqual([1]);
  expect(nameless("<button><svg /> Close</button><button aria-label=\"Close\"><X /></button><button title={why}><X /></button>")).toEqual([]);
});

it("a field without a name is found", () => {
  expect(namelessFields("<label>Title</label>\n<input onChange={(e) => save(e)} />")).toEqual([2]);
  expect(namelessFields("<p>Every</p>\n<select value={n}>\n</select>\n<textarea />")).toEqual([2, 4]);
  expect(namelessFields("<label><input type=\"checkbox\" /> Keep</label><input placeholder=\"Name\" /><select aria-label=\"Every\" />")).toEqual([]);
});

it.each(FILES)("every button and field in %s has a name", (file) => {
  const code = fs.readFileSync(path.join(SRC, file), "utf8");
  expect({ buttons: nameless(code), fields: namelessFields(code) }).toEqual({ buttons: [], fields: [] });
});
