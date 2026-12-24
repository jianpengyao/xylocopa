"""skills/tidier: Claude Code follows it to the letter, so what it names has to exist."""

import json
import os
import re
import subprocess
from pathlib import Path

import brand

ROOT = Path(brand.ROOT)
SKILL = ROOT / "skills" / "tidier"
TEXT = "\n".join(path.read_text() for path in sorted(SKILL.glob("*.md")))


def test_claude_code_finds_it():
    market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())
    (plugin,) = market["plugins"]
    assert market["name"] == plugin["name"] == brand.NOW.slug
    assert plugin["source"].startswith("./") and (ROOT / plugin["source"]).resolve() == SKILL
    assert (SKILL / "SKILL.md").read_text().startswith(f"---\nname: {brand.NOW.slug}\ndescription: ")
    repo = json.loads((ROOT / "brand.json").read_text())["repo"]
    for page in ("README.md", "docs/troubleshooting.md"):
        assert f"claude plugin install {brand.NOW.slug} --marketplace {repo}\n" in (ROOT / page).read_text().replace("`", "\n")


def test_the_pages_it_names_exist():
    docs = re.findall(r"\bdocs/[\w-]+\.md", TEXT)
    beside = re.findall(r"\]\((?!https?:|#)([^)#]+)", TEXT)
    assert docs and beside
    assert not [p for p in docs if not (ROOT / p).is_file()] + [p for p in beside if not (SKILL / p).is_file()]


def test_the_commands_it_names_exist():
    known = set(re.findall(r"^  (\w+) ", (ROOT / "tidier").read_text(), re.M))
    assert {"check", "update"} <= set(re.findall(r"\./tidier ([a-z]+)", TEXT)) <= known


def test_the_answers_the_setup_takes():
    names = set(re.findall(r"\bTIDIER_[A-Z_]+", TEXT))
    setup = (ROOT / "install.js").read_text()
    assert names == set(re.findall(r"process\.env\.(TIDIER_[A-Z_]+)", setup))


def test_the_logs_and_the_ports():
    logs = set(re.findall(r"logs/([\w-]+\.log)", TEXT))
    written = "".join((ROOT / name).read_text() for name in ("ecosystem.config.cjs", "orchestrator/main.py", "tools/update.py"))
    assert logs and not [log for log in logs if log not in written]
    # the page, and the first one that none of our own programs wants
    assert set(re.findall(r"\b84\d\d\b", TEXT)) == {str(brand.PORTS["page"]), str(max(brand.PORTS.values()) + 1)}


def test_the_settings_are_shown_without_the_keys(tmp_path):
    (tmp_path / "tidier").mkdir()
    keys = [name for name in re.findall(r"^(?:# ?)?([A-Z_]+)=", (ROOT / ".env.example").read_text(), re.M) if re.search("KEY|SECRET|TOKEN", name)]
    assert {"OPENAI_API_KEY", "VAPID_PRIVATE_KEY"} <= set(keys)
    (tmp_path / "tidier" / ".env").write_text("# a note\n\nPORT=8440\n" + "".join(f"{name}=private\n" for name in keys))
    (command,) = re.findall(r"^ *(sed .*)$", TEXT, re.M)
    shown = subprocess.run(["bash", "-c", command], env={**os.environ, "HOME": str(tmp_path)}, capture_output=True, text=True).stdout
    assert shown.splitlines() == ["PORT=8440"] + [f"{name}=..." for name in keys]


def test_plain_words():
    assert "orchestrator" not in re.sub(r"logs/orchestrator\.log", "", TEXT).lower() and not re.search("[\u2013\u2014]", TEXT)
