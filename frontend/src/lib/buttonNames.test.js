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
const nameless = (code) => [...code.matchAll(/<button\b/g)].filter(({ index }) => {
  const end = tagEnd(code, index);
  return !/\s(aria-label|title)=/.test(code.slice(index, end)) && !words(code.slice(end, code.indexOf("</button>", end)));
}).map(({ index }) => code.slice(0, index).split("\n").length);

it("a button without a name is found", () => {
  expect(nameless("<button onClick={() => go(a > b)}>\n<svg><path d='' /></svg></button>")).toEqual([1]);
  expect(nameless("<p>\n<button>{/* close */}<X className={`w-4 ${a}`} /></button>")).toEqual([2]);
  expect(nameless("<button><svg /> Close</button><button aria-label=\"Close\"><X /></button><button title={why}><X /></button>")).toEqual([]);
});

it.each(FILES)("every button in %s has a name", (file) => {
  expect(nameless(fs.readFileSync(path.join(SRC, file), "utf8"))).toEqual([]);
});
