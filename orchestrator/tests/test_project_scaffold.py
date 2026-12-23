"""CLAUDE.md, PROGRESS.md and README.md that Xylocopa writes into a project: what it
finds out about the project, and that no text of the user gets lost."""

import json
import os

import pytest

from models import Project
from project_scaffolder import TEMPLATE_HEADER, backfill_all_projects, scaffold_project

RULES = [f"- Rule {number}" for number in range(1, 51)]  # more than fit into CLAUDE.md


@pytest.fixture()
def app(tmp_path, monkeypatch):
    monkeypatch.setattr("config.PROJECTS_DIR", str(tmp_path / "projects"))
    folder = tmp_path / "projects" / "app"
    folder.mkdir(parents=True)
    return folder


def fill(folder, files):
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(json.dumps(text) if isinstance(text, dict) else text)


def facts(folder):
    """The lines about the project in its CLAUDE.md."""
    lines = (folder / "CLAUDE.md").read_text().splitlines()
    start = lines.index("## Project: app")
    return dict(line.removeprefix("- ").split(": ", 1) for line in lines[start + 1:start + 7])


@pytest.mark.parametrize("files, known", [
    ({"package.json": {"dependencies": {"react": "1", "next": "1"}, "devDependencies": {"vite": "1", "tailwindcss": "1"},
                       "scripts": {"build": "x", "lint": "x"}}, "tsconfig.json": "{}", "src/main.tsx": "", "a.test.ts": ""},
     {"Tech Stack": "React, Next.js, TypeScript, Vite, TailwindCSS", "Entry": "src/main.tsx", "Tests": "a.test.ts",
      "Config": "package.json", "Build": "`npm run build`  |  Test: N/A  |  Lint: `npm run lint`"}),
    ({"package.json": {"dependencies": {"vue": "1"}}}, {"Tech Stack": "Vue"}),
    ({"package.json": {}}, {"Tech Stack": "JavaScript/Node.js"}),
    ({"requirements.txt": "torch\ntensorflow\nfastapi\nDjango\nflask\nrospkg", "main.py": "", "tests/test_a.py": ""},
     {"Tech Stack": "Python, PyTorch, TensorFlow, FastAPI, Django, Flask, ROS", "Entry": "main.py", "Tests": "tests/"}),
    ({"requirements.txt": "microsoft-kiota\nprospector"}, {"Tech Stack": "Python"}),
    ({"pyproject.toml": "[tool.pytest]\n[tool.ruff]\nfastapi torch", "Makefile": "build:\n\ntest:\n"},
     {"Tech Stack": "Python, PyTorch, FastAPI", "Build": "`make build`  |  Test: `make test`  |  Lint: `ruff check .`"}),
    ({"pyproject.toml": "[tool.black]"}, {"Build": "N/A  |  Test: N/A  |  Lint: `black --check .`"}),
    ({"Cargo.toml": "", "src/lib.rs": ""}, {"Tech Stack": "Rust", "Entry": "src/lib.rs"}),
    ({"go.mod": "", "main.go": ""}, {"Tech Stack": "Go", "Config": "go.mod"}),
    ({"Gemfile": "gem 'jekyll'\ngem 'rails'", "_config.yml": ""},
     {"Tech Stack": "Ruby, Jekyll, Rails", "Config": "Gemfile, _config.yml"}),
    ({"_config.yml": ""}, {"Tech Stack": "Jekyll"}),
    ({"CMakeLists.txt": ""}, {"Tech Stack": "C/C++ (CMake)"}),
    ({"a.py": "", "b.js": "", "c.txt": ""}, {"Tech Stack": "Python, JavaScript"}),
    ({"docs/a": "", "src/a": "", "node_modules/a": "", ".github/a": ""}, {"Tech Stack": "Unknown", "Top Dirs": "docs/, src/"}),
    ({}, {"Tech Stack": "Unknown", "Top Dirs": "N/A", "Config": "N/A", "Entry": "N/A", "Tests": "N/A"}),
])
def test_what_claude_is_told_about_a_project(app, files, known):
    fill(app, files)
    assert scaffold_project("app", str(app)) == {"claude_md": True, "progress_md": True}
    found = facts(app)
    assert {name: found[name] for name in known} == known


def everything(app):
    return "\n".join((app / name).read_text() for name in ("CLAUDE.md", "README.md") if (app / name).is_file())


def lost(app, *texts):
    """Which of these lines are in neither file any more."""
    lines = everything(app).splitlines()
    return [text for text in texts if text not in lines]


def test_short_rules_stay_and_long_ones_move(app):
    fill(app, {"CLAUDE.md": "\n".join(RULES[:5])})
    scaffold_project("app", str(app))
    assert lost(app, *RULES[:5]) == [] and not (app / "README.md").exists()

    fill(app, {"CLAUDE.md": "\n".join(RULES), "README.md": "# My app\n\nHow to use it\n"})
    scaffold_project("app", str(app))
    assert (app / "README.md").read_text().startswith("# My app\n\nHow to use it\n")
    assert lost(app, *RULES) == []
    assert "See README.md" in (app / "CLAUDE.md").read_text()
    assert len((app / "CLAUDE.md").read_text().splitlines()) < 80

    before = everything(app)
    assert scaffold_project("app", str(app)) == {"claude_md": False, "progress_md": False}
    assert everything(app) == before


def test_text_after_the_moved_rules_stays(app):
    """Agents add to the end of README.md, and new rules get long again."""
    fill(app, {"CLAUDE.md": "\n".join(RULES)})
    scaffold_project("app", str(app))
    with open(app / "README.md", "a") as f:
        f.write("\n## Licence\nMIT\n")
    more = [f"- Later rule {number}" for number in range(1, 51)]
    with open(app / "CLAUDE.md", "a") as f:
        f.write("\n".join(more) + "\n")

    scaffold_project("app", str(app), force=True)
    assert lost(app, *RULES, "## Licence", "MIT", *more) == []

    # The old CLAUDE.md comes back, for example from git: its rules are there already.
    readme = (app / "README.md").read_text()
    (app / "CLAUDE.md").write_text("\n".join(more))
    scaffold_project("app", str(app))
    assert (app / "README.md").read_text() == readme


def test_an_old_readme_keeps_its_bytes(app):
    fill(app, {"CLAUDE.md": "\n".join(RULES)})
    (app / "README.md").write_bytes("Prüfstand".encode("latin-1"))
    scaffold_project("app", str(app))
    assert (app / "README.md").read_bytes().startswith("Prüfstand\n\n<!-- ".encode("latin-1"))


@pytest.mark.parametrize("readme", [
    lambda path: path.mkdir(),
    pytest.param(lambda path: (path.write_text("# My app\n"), path.chmod(0o400)),
                 marks=pytest.mark.skipif(os.geteuid() == 0, reason="root may write everything")),
], ids=["a folder", "read-only"])
def test_rules_stay_in_claudemd_if_the_readme_can_not_take_them(app, readme):
    fill(app, {"CLAUDE.md": "\n".join(RULES)})
    readme(app / "README.md")
    scaffold_project("app", str(app))
    assert lost(app, *RULES) == []
    assert TEMPLATE_HEADER in (app / "CLAUDE.md").read_text()


def test_generated_again_with_the_own_rules(app):
    """What project_regenerate_claude_md does."""
    fill(app, {"CLAUDE.md": "- My rule", "PROGRESS.md": "## 2026-01-01\nmine\n"})
    scaffold_project("app", str(app))
    text = (app / "CLAUDE.md").read_text()
    progress = (app / "PROGRESS.md").read_text()
    fill(app, {"CLAUDE.md": text.replace("## Universal Rules", "## Old Rules") + "- Another rule\n", "main.py": ""})
    assert scaffold_project("app", str(app), force=True) == {"claude_md": True, "progress_md": False}
    text = (app / "CLAUDE.md").read_text()
    assert text.endswith("## Project-Specific Rules\n- My rule\n- Another rule\n")
    assert "## Universal Rules" in text and "## Old Rules" not in text
    assert facts(app)["Entry"] == "main.py"
    assert (app / "PROGRESS.md").read_text() == progress


def test_own_templates(app, tmp_path):
    """The user can edit them in the internal project; they are created with the default text."""
    scaffold_project("app", str(app))
    templates = tmp_path / "projects" / ".xylo-internal" / "templates"
    assert "## Universal Rules" in (templates / "claude-md-universal.md").read_text()
    fill(templates, {"claude-md-universal.md": "## House Rules\n- Tea at four\n",
                     "progress-md-template.md": "{{TEMPLATE_HEADER}}\n# {{PROJECT_NAME}}: our log\n"})
    for name in ("CLAUDE.md", "PROGRESS.md"):
        (app / name).unlink()
    scaffold_project("app", str(app))
    assert "- Tea at four" in (app / "CLAUDE.md").read_text()
    assert "## Universal Rules" not in (app / "CLAUDE.md").read_text()
    assert (app / "PROGRESS.md").read_text() == f"{TEMPLATE_HEADER}\n# app: our log\n"


@pytest.mark.parametrize("before, after", [
    (None, "working_logs/\n"),
    ("dist", "dist\nworking_logs/\n"),
    ("dist\n", "dist\nworking_logs/\n"),
    ("/working_logs\n", "/working_logs\n"),
])
def test_logs_of_agents_are_not_committed(app, before, after):
    if before is not None:
        (app / ".gitignore").write_text(before)
    for _ in range(2):
        scaffold_project("app", str(app))
        assert (app / ".gitignore").read_text() == after


def test_a_folder_that_is_gone(app, tmp_path):
    assert scaffold_project("gone", str(tmp_path / "gone")) == {"claude_md": False, "progress_md": False}
    assert not (tmp_path / "gone").exists()


def test_all_projects_at_once(app, tmp_path, monkeypatch):
    """Xylocopa's own CLAUDE.md is written by hand and stays."""
    own = tmp_path / "xylocopa"
    fill(own, {"CLAUDE.md": "by hand"})
    monkeypatch.setenv("XYLOCOPA_ROOT", str(own))
    registry = tmp_path / "registry.yaml"
    assert backfill_all_projects(str(registry)) == []
    fill(app, {"CLAUDE.md": "- My rule"})
    registry.write_text(json.dumps({"projects": [
        {"name": "app", "path": str(app)}, {"name": "xylocopa", "path": str(own)},
        {"name": "gone", "path": str(tmp_path / "gone")}, {"name": "nowhere"},
    ]}))
    assert backfill_all_projects(str(registry)) == [
        {"project": "app", "claude_md": True, "progress_md": True},
        {"project": "xylocopa", "claude_md": False, "progress_md": False, "skipped": "host"},
    ]
    assert "- My rule" in (app / "CLAUDE.md").read_text()
    assert (own / "CLAUDE.md").read_text() == "by hand"


# ---- The list of skills ----

@pytest.fixture()
def skills(app):
    fill(app, {".claude/commands/deploy.md": "---\ndescription: Put it online\n---\nGo"})
    return app


@pytest.mark.anyio
async def test_skills_of_a_project(client, db_session, skills):
    db_session.add(Project(name="app", display_name="App", path=str(skills)))
    db_session.commit()

    async def names(**params):
        answer = await client.get("/api/skills", params=params)
        assert answer.status_code == 200
        return {skill["name"]: skill.get("description") for skill in answer.json()["skills"]}

    everywhere = await names()
    assert everywhere and "deploy" not in everywhere
    assert await names(project="unknown") == everywhere
    in_app = await names(project="app")
    assert in_app["deploy"] == "Put it online" and set(everywhere) < set(in_app)
