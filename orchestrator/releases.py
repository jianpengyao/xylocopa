"""The releases of Tidier on GitHub, and which version is here.

Only the standard library: ./tidier update needs this, too, and it has to work when
the app's own packages are what is broken.
"""

from __future__ import annotations

import json
import os
import re
import subprocess

import brand

PAGE = f"https://api.github.com/repos/{brand.NOW.repo}/releases?per_page=30"


class NoAnswer(Exception):
    """GitHub didn't say. Its text is the reason."""


def number(version: str) -> tuple[int, ...] | None:
    """(1, 2, 3) for "1.2.3" or "v1.2.3". None for all other tags, such as "v1.2.3-beta"."""
    found = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", version or "")
    return tuple(int(part) for part in found.groups()) if found else None


def installed(root: str = brand.ROOT) -> str:
    with open(os.path.join(root, "frontend", "package.json"), encoding="utf-8") as f:
        return json.load(f)["version"]


def newer(than: str, patience: int = 20) -> list[dict]:
    """The releases after that version, the newest first.

    Releases, not tags: a tag is there before the release is ready, and a release that
    turned out bad can be taken back."""
    try:
        asked = subprocess.run(["curl", "-sSfL", "--max-time", str(patience), PAGE], capture_output=True, text=True,
                               stdin=subprocess.DEVNULL, timeout=patience + 10)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise NoAnswer(str(e)) from None
    if asked.returncode:
        raise NoAnswer(re.sub(r"^curl: \(\d+\) ", "", asked.stderr.strip()) or "no answer")
    try:
        found = [{"version": r["tag_name"].removeprefix("v"), "date": r["published_at"], "url": r["html_url"],
                  "notes": r["body"] or ""} for r in json.loads(asked.stdout) if not r["draft"] and not r["prerelease"]]
    except (ValueError, KeyError, TypeError, AttributeError):
        raise NoAnswer("the answer isn't a list of releases") from None
    found = [r for r in found if number(r["version"]) and number(r["version"]) > number(than)]
    return sorted(found, key=lambda r: number(r["version"]), reverse=True)
