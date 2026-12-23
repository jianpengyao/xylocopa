#!/usr/bin/env python3
"""Turn a checkout from Xylocopa into Tidier: names, file names, default ports.

    tools/rename_brand.py [folder]           rename, then look at `git diff`
    tools/rename_brand.py --check [folder]   list every old name that is left

It changes the files git knows and new ones that aren't ignored, in this checkout or
in `folder`. A second run changes nothing. With --check each place is either protected,
with the reason, or an error, and then the exit code is 1.

To bring a later commit of Xylocopa over, in a second worktree: check out the commit before
it, run this on it, `git add -A` and `git write-tree`. The same with the commit itself (`git
checkout -f`). Then, in Tidier: `git diff <first tree> <second tree> | git apply -3`.

A line that has to keep an old name says `rename_brand: keep` in a comment.
"""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

NEW = {"name": "Tidier", "slug": "tidier", "env": ["TIDIER"], "short": "td",
       "ports": {"page": 8439, "backend": 8440, "remote": 8441}}

# Files whose content stays. The first pattern that fits gives the reason.
KEEP_FILES = [(re.compile(path), reason) for path, reason in (
    (r"tools/rename_brand\.py", "this script"),
    (r"brand\.json", "the names before this one"),  # see renamed_brand
    (r"orchestrator/tests/test_(old_names|other_install|installer|move_\w+)\.py|frontend/src/.*\.oldnames\.test\.\w+", "tests that old names still work"),
    (r"move/.*", "the move out of the old installation"),
    (r"docs/oauth/.*", "one live page for old and new installations"),
    (r".*\.md|docs/.*", "texts for people, written by hand"),
)]

# Text that stays in all other files. No capturing groups in here.
LOOKALIKE = "only looks like an old name"
KEEP = [
    (r".*rename_brand: keep.*", "marked in the code"),
    (r"jianpengyao(?:\.github\.io)?/xylocopa", "address of the repository"),
    (r"what you have in Xylocopa", "text about the move"),
    (r"xylocopa-telemetry\.jyao073\.workers\.dev", "address of the telemetry"),
    (r'"integrity": ".*"', LOOKALIKE),
    (r"(?i:proxy|galaxy|xyz|maxy|w1xy3)", LOOKALIKE),  # the last one is in the made-up key of a test
    # Somebody else's web server on a port that was ours.
    (r"webapp:port:8080.*|localhost:3000/glass\.html", LOOKALIKE),
]
KEEP_TEXT = re.compile("|".join(f"({text})" for text, _ in KEEP))

# A short name counts only at the start of a word, also after an escape as in "\nXY_PORT=1".
START = r"(?:(?<![A-Za-z0-9_])|(?<=\\[abnrt]))"

# In this order.
RULES = [(re.compile(old), new) for old, new in (
    (r"X-Xy-Hook-Nonce", "X-Hook-Nonce"),
    (r"x-xy-hook-nonce", "x-hook-nonce"),
    # Every install removes the hooks that end in its own file name from ~/.claude/settings.json.
    (r"(?<![\w}-])session-start\.sh", "tidier-session-start.sh"),
    (r"xylocopa-bee\.svg", "logo.svg"),
    (r"xylocopa-main", "tidier"),
    # As a word in a sentence it gets a capital: "a tidier session" reads like another word.
    (r"(?<=[\s>])xylo(?:copa)?(?=-managed| (?![={]|MCP)|[.,?](?:\s|$)|$)|(?<=\()xylo(?:copa)?(?= |$)", "Tidier"),
    (r"XYLOCOPA", "TIDIER"),
    (r"Xylo(?:copa)?", "Tidier"),
    (r"xylo(?:copa)?", "tidier"),
    (START + r"xy([str]_)", r"td\1"),
    (START + r"XY_", "TIDIER_"),
    (START + r"(?:xy|ah):(?=\S)", "td:"),
    (START + r"(?:xy|ah(?=-cv-))-", "td-"),
    (r"(?<=[\"'])xy\.", "td."),
    (START + r"xy_", "td_"),
    (r"__xy", "__td"),
    # Default ports. 80920 is a wrong address in a test. 3000 is mostly a time or a length, so
    # it has to stand in an address, after the word port, or as a whole string.
    (r"(?<![\d.])8092(?=0?(?!\d))", "8441"),
    (r"(?<![\d.])8080(?!\d)", "8440"),
    (r"(?:(?<=[\w.}\])]:)|(?<=%3A))3000(?!\d)", "8439"),
    (r"((?i:port)(?:=|:-|, |: | = ))3000(?!\d)", r"\g<1>8439"),
    (r"([\"'])3000\1", r"\g<1>8439\1"),
    (r"(\d\", )3000(?=\))", r"\g<1>8439"),
)]

# For --check, wider than the rules on purpose: what they miss has to show up.
XYLOCOPA = re.compile(r"xy", re.I)
AGENTHIVE = re.compile(r"agenthive|ahive|(?<![a-z0-9])ah(?![a-z0-9 ])|\\[abnrt]ah[-:_]", re.I)
A_TEST = re.compile(r"(?:.*/)?tests?/.*|.*\.test\.\w+")


def pieces(line: str):
    """The line as (text, reason why it stays or None)."""
    at = 0
    for match in KEEP_TEXT.finditer(line):
        yield line[at:match.start()], None
        yield match[0], KEEP[match.lastindex - 1][1]
        at = match.end()
    yield line[at:], None


def renamed(line: str) -> str:
    done = ""
    for text, stays in pieces(line):
        if not stays:
            for old, new in RULES:
                text = old.sub(new, text)
        done += text
    return done


def renamed_brand(text: str) -> str:
    """brand.json, with the brand so far as the first of `previous`."""
    brand = json.loads(text)
    if brand["slug"] == NEW["slug"]:
        return text
    last = {key: value for key, value in brand.items() if key not in ("repo", "branch", "previous")}
    new = {**NEW, "repo": brand["repo"], "branch": "main", "previous": [last, *brand["previous"]]}
    return json.dumps(new, indent=2, ensure_ascii=False) + "\n"


def kept_file(path: str) -> str | None:
    return next((reason for pattern, reason in KEEP_FILES if pattern.fullmatch(path)), None)


def renamed_file(path: str, text: str) -> str:
    if path == "brand.json":
        return renamed_brand(text)
    return text if kept_file(path) else "\n".join(map(renamed, text.split("\n")))


def files(root: Path):
    """(path, text) of every file; the target of a link, None for a picture."""
    listed = subprocess.run(["git", "ls-files", "-coz", "--exclude-standard"], cwd=root,
                            stdout=subprocess.PIPE, check=True).stdout
    for path in sorted(set(os.fsdecode(listed).split("\0"))):
        file = root / path
        if file.is_symlink():
            yield path, os.readlink(file)
        elif file.is_file():
            try:
                yield path, file.read_bytes().decode()
            except UnicodeDecodeError:
                yield path, None


def rename(root: Path):
    todo = []
    for path, text in files(root):
        new_path = path if kept_file(path) else renamed(path)
        new_text = text and renamed_file(path, text)
        if new_path != path and (root / new_path).exists():
            sys.exit(f"{path} and {new_path} are both there. Nothing was changed.")
        if (new_path, new_text) != (path, text):
            todo.append((root / path, root / new_path, text, new_text))
    for file, new_file, text, new_text in todo:
        if new_text != text:
            if file.is_symlink():
                file.unlink()
                file.symlink_to(new_text)
            else:
                file.write_bytes(new_text.encode())
        if new_file != file:
            new_file.parent.mkdir(parents=True, exist_ok=True)
            file.rename(new_file)
            print(f"{file.relative_to(root)} -> {new_file.relative_to(root)}")
    print(f"{len(todo)} files changed. What is left: tools/rename_brand.py --check")


def why_left(path: str, line: str) -> set:
    """Why the old names in a line stay. None is no reason."""
    whole = kept_file(path)
    in_test = "tests with names of AgentHive" if A_TEST.fullmatch(path) else None
    reasons = set() if whole or renamed(line) == line else {None}
    for text, stays in pieces(line):
        if stays == LOOKALIKE:
            continue
        if XYLOCOPA.search(text):
            reasons.add(whole or stays)
        elif AGENTHIVE.search(text):
            reasons.add(whole or stays or in_test)
    return reasons


def check(root: Path) -> int:
    found = {None: []}
    for path, text in files(root):
        if path == "brand.json" and renamed_brand(text) != text:
            found[None].append("brand.json: Tidier is not the present brand")
        for number, line in enumerate([path, *(text or "").split("\n")]):  # 0 is the name of the file
            for reason in why_left(path, line):
                found.setdefault(reason, []).append(f"{path}:{number}: {line.strip()[:160]}")
    left = found.pop(None)
    for reason, places in found.items():
        print(f"Protected, {reason} ({len(places)}):", *places, sep="\n  ", end="\n\n")
    print(f"NOT protected ({len(left)}):" if left else "Nothing else is left.", *left, sep="\n  ")
    return 1 if left else 0


if __name__ == "__main__":
    options = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    options.add_argument("--check", action="store_true")
    options.add_argument("folder", nargs="?", type=Path, default=Path(__file__).parents[1])
    chosen = options.parse_args()
    sys.exit(check(chosen.folder) if chosen.check else rename(chosen.folder))
