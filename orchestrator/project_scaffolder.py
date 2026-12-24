"""Auto-generate CLAUDE.md and PROGRESS.md for managed projects.

Scans a project directory to infer tech stack, directory structure,
key paths, and verification commands, then writes templated files.

Design: CLAUDE.md stays under 50 lines — a one-screen rule sheet.
Detailed project docs overflow to README.md automatically.
"""

import codecs
import json
import logging
import os
import re

import brand

logger = logging.getLogger("orchestrator.scaffolder")

TEMPLATE_HEADER = "> Read this file at the start of every task"

MAX_CLAUDE_LINES = 80  # warn if generated CLAUDE.md exceeds this
MAX_PROJECT_RULES_LINES = 40  # overflow to README.md if exceeded

IGNORED_DIRS = {
    "node_modules", ".git", ".venv", "venv", "__pycache__", ".next",
    "dist", "build", ".cache", ".tox", ".mypy_cache", ".pytest_cache",
    ".eggs", "target", "coverage", ".turbo", ".output", ".nuxt",
    ".claude", "wandb", "checkpoints", "logs", "data", ".idea",
    "backups", "uploads",
}

DEFAULT_UNIVERSAL = """\
## Universal Rules
- Think from first principles. Don't assume the user knows exactly what they want or the best way to get it. Start from the original requirement, question the approach, and suggest a better path if one exists
- Think step by step. Investigate before coding: read relevant code, trace the full flow, print findings before proposing a fix
- When a task is complex, break it into sub-tasks and spawn sub-agents to work in parallel
- Never guess. If unsure, read the code, check logs, or run a test first
- Every task must produce a visual verification artifact (screenshot, plot, diff, rendered output)
- If the goal or motivation is unclear, stop and discuss before writing code. If the goal is clear but the path isn't optimal, say so and suggest the better approach

## Do NOT
- Do not refactor or rename files unless the task explicitly requires it
- Do not delete or modify tests unless asked
- Do not change dependencies/package versions without explicit approval
- Do not modify CLAUDE.md
- Do not write to memory files (.claude/memory/, MEMORY.md): only Tidier manages persistent memory

## Output Rules
- Keep responses concise, no long explanations unless asked
- For large outputs (logs, data), write to a file instead of printing to stdout
- Truncate error logs to the relevant section, don't paste entire stack traces

## Git Conventions
- Commit message format: `[scope] brief description` (e.g. `[frontend] fix image zoom gesture`)
- Commit frequently: small atomic commits, not one giant commit at the end
- Commit to the main branch (main or master) directly when appropriate

## Concurrency Rules
- Check which files other agents are currently modifying before editing shared files
- Prefer creating new files over modifying existing shared ones when possible

## Working Log (context recovery)
- Each agent keeps a log at `working_logs/working_<agent-id>.log` in the MAIN project root, never inside a worktree (resolve the main checkout path first); `<agent-id>` = first 8 chars of `$TIDIER_AGENT_ID`
- At task start: read your existing log if present, then append `[YYYY-MM-DD HH:MM] START <one-line goal>`
- Append one line per milestone only (key decisions, completed steps, blockers), not every action
- Append-only, never rewrite or delete entries; `working_logs/` is gitignored, never commit it

## Code Style
- Follow existing patterns in the codebase, don't introduce new conventions
- Match the indentation, naming, and structure of surrounding code
"""

DEFAULT_PROGRESS = """\
# PROGRESS.md
{{TEMPLATE_HEADER}}. Append only, never delete entries.
> Tidier adds the lessons of finished work here (what worked, what failed, and why) and gives matching ones to later agents.

## {{PROJECT_NAME}}: Lessons Learned

<!-- Entry format (Tidier reads only entries like this):
## YYYY-MM-DD — what it was about
1. One lesson per line, clear without knowing the work it came from
-->
"""


# Environment variables as agents got them under a former name of the app.
_FORMER_VARS = re.compile(rf"\b(?:{'|'.join(prefix for b in brand.PREVIOUS for prefix in b.env)})_(?=[A-Z])")


def load_template(name: str, default: str) -> str:
    """Load templates/<name> of the internal project, which the user can change.

    If it is missing, empty or broken JSON, the one of the internal project under
    a former name of the app counts, and then `default`. What was found is written
    to disk so subsequent reads succeed (idempotent self-heal), with the present
    names of the environment variables: agents don't have the former ones, and
    hooks would send an empty agent id.
    """
    from config import PROJECTS_DIR

    # Hard-fail if PROJECTS_DIR is unset: silently degrading to a relative
    # path would write the self-healed template to whatever the process
    # cwd happens to be (worktree subdir, /tmp, etc.). Use the loud error
    # instead of the misleading "/projects" fallback that used to live here.
    assert PROJECTS_DIR, (
        "PROJECTS_DIR is empty, so the templates can't be found. "
        "Ensure HOST_PROJECTS_DIR or PROJECTS_DIR is exported in the backend's "
        "process env (run.sh handles this; manual python invocations need it set)."
    )
    tmpl_path, *former = [os.path.join(PROJECTS_DIR, b.internal_project, "templates", name) for b in brand.ALL]
    for path in (tmpl_path, *former):
        try:
            with open(path, "r", encoding="utf-8") as f:
                found = f.read()
            if name.endswith(".json"):
                json.loads(found)
        except FileNotFoundError:
            continue
        except (OSError, json.JSONDecodeError) as e:
            logger.warning("Can't use the template %s: %s", path, e)
            continue
        if found.strip():
            break
    else:
        path, found = None, default

    content = _FORMER_VARS.sub(f"{brand.NOW.env[-1]}_", found)
    if (path, found) != (tmpl_path, content):
        try:
            os.makedirs(os.path.dirname(tmpl_path), exist_ok=True)
            with open(tmpl_path, "w", encoding="utf-8") as f:
                f.write(content)
            logger.info("Self-healed template: %s", tmpl_path)
        except OSError as e:
            logger.warning("Could not write self-healed template %s: %s", tmpl_path, e)
    return content


def link_out_of_project(project_path: str, *names: str) -> str | None:
    """The first of these files that a link puts outside the project, if any.

    A cloned repository can contain such links. Writing to one would change a
    file of the user's, for example ~/.bashrc.
    """
    root = os.path.realpath(project_path)
    for name in names:
        if not os.path.realpath(os.path.join(root, name)).startswith(root + os.sep):
            return name
    return None


def _is_readable(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(1) is not None
    except OSError:
        return False


def _may_write(project_path: str, name: str) -> bool:
    """Whether the scaffolder may write this file. Not if it is somebody else's
    behind a link: outside the project, or the README.md itself."""
    path, readme = os.path.join(project_path, name), os.path.join(project_path, "README.md")
    if link_out_of_project(project_path, name):
        reason = "a link out of the project"
    elif name != "README.md" and os.path.exists(path) and os.path.exists(readme) and os.path.samefile(path, readme):
        reason = "a link to README.md"
    elif os.path.isfile(path) and not _is_readable(path):
        reason = "there, but can't be read"
    else:
        return True
    logger.warning("%s in %s is %s, not written", name, project_path, reason)
    return False


def _read(filepath: str) -> str:
    """The text of a project file. Nothing if it is missing or can't be read;
    bytes that aren't UTF-8 stay as they are (surrogateescape, also in _open)."""
    if not os.path.isfile(filepath):  # it may be a link to /dev/zero
        return ""
    try:
        with open(filepath, "rb") as f:
            data = f.read()
    except OSError:
        return ""
    if data[:2] in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE):  # from PowerShell
        text = data.decode("utf-16", "replace")
    else:
        text = data.decode("utf-8", "surrogateescape")
    return text.replace("\r\n", "\n")


def _open(filepath: str, mode: str):
    return open(filepath, mode, encoding="utf-8", errors="surrogateescape")


def _read_package_json(project_path: str) -> dict[str, dict]:
    """The parts of package.json that name packages and commands."""
    try:
        package = json.loads(_read(os.path.join(project_path, "package.json")))
    except (ValueError, RecursionError):
        package = None
    parts = package if isinstance(package, dict) else {}
    return {part: parts[part] if isinstance(parts.get(part), dict) else {}
            for part in ("dependencies", "devDependencies", "scripts")}


def _needs_scaffold(filepath: str) -> bool:
    """Return True if the file is missing or doesn't contain the template header."""
    return TEMPLATE_HEADER not in _read(filepath)


def _top_dirs(project_path: str) -> str:
    """List top-level directories only (one-liner style)."""
    try:
        entries = sorted(os.listdir(project_path))
    except OSError:
        return ""
    dirs = [e + "/" for e in entries
            if os.path.isdir(os.path.join(project_path, e))
            and e not in IGNORED_DIRS and not e.startswith(".")]
    return ", ".join(dirs) if dirs else "N/A"


def _detect_tech_stack(project_path: str) -> str:
    """Infer tech stack from project files."""
    indicators = []

    if os.path.isfile(os.path.join(project_path, "package.json")):
        package = _read_package_json(project_path)
        deps = {**package["dependencies"], **package["devDependencies"]}
        if "react" in deps:
            indicators.append("React")
        if "next" in deps:
            indicators.append("Next.js")
        if "vue" in deps:
            indicators.append("Vue")
        if "typescript" in deps or os.path.isfile(os.path.join(project_path, "tsconfig.json")):
            indicators.append("TypeScript")
        elif not any(x in indicators for x in ("React", "Next.js", "Vue")):
            indicators.append("JavaScript/Node.js")
        if "vite" in deps:
            indicators.append("Vite")
        if "tailwindcss" in deps:
            indicators.append("TailwindCSS")

    requirements = os.path.join(project_path, "requirements.txt")
    if os.path.isfile(requirements):
        indicators.append("Python")
        reqs = _read(requirements).lower()
        if "torch" in reqs:
            indicators.append("PyTorch")
        if "tensorflow" in reqs:
            indicators.append("TensorFlow")
        if "fastapi" in reqs:
            indicators.append("FastAPI")
        if "django" in reqs:
            indicators.append("Django")
        if "flask" in reqs:
            indicators.append("Flask")
        if re.search(r"^ros", reqs, re.MULTILINE):  # rospy, but not microsoft-kiota
            indicators.append("ROS")

    pyproject = os.path.join(project_path, "pyproject.toml")
    if os.path.isfile(pyproject):
        if "Python" not in indicators:
            indicators.append("Python")
        content = _read(pyproject).lower()
        if "torch" in content:
            indicators.append("PyTorch")
        if "fastapi" in content:
            indicators.append("FastAPI")

    if os.path.isfile(os.path.join(project_path, "Cargo.toml")):
        indicators.append("Rust")

    if os.path.isfile(os.path.join(project_path, "go.mod")):
        indicators.append("Go")

    gemfile = os.path.join(project_path, "Gemfile")
    if os.path.isfile(gemfile):
        indicators.append("Ruby")
        content = _read(gemfile).lower()
        if "jekyll" in content:
            indicators.append("Jekyll")
        if "rails" in content:
            indicators.append("Rails")

    if os.path.isfile(os.path.join(project_path, "_config.yml")):
        if "Jekyll" not in indicators:
            indicators.append("Jekyll")

    if os.path.isfile(os.path.join(project_path, "CMakeLists.txt")):
        indicators.append("C/C++ (CMake)")

    # Fallback: scan file extensions
    if not indicators:
        exts = set()
        for f in os.listdir(project_path):
            _, ext = os.path.splitext(f)
            if ext:
                exts.add(ext)
        ext_map = {
            ".py": "Python", ".js": "JavaScript", ".ts": "TypeScript",
            ".rs": "Rust", ".go": "Go", ".java": "Java",
            ".cpp": "C++", ".c": "C", ".rb": "Ruby",
        }
        for ext, lang in ext_map.items():
            if ext in exts:
                indicators.append(lang)

    return ", ".join(dict.fromkeys(indicators)) if indicators else "Unknown"


def _detect_key_paths(project_path: str) -> dict:
    """Find config, entry point, and test paths."""
    result = {"config": "N/A", "entry_point": "N/A", "tests": "N/A"}

    config_candidates = [
        "package.json", "pyproject.toml", "setup.cfg", "setup.py",
        "Cargo.toml", "go.mod", "Gemfile", "_config.yml",
        "config.yaml", "config.yml", "config.json",
        ".env", "docker-compose.yml",
    ]
    found_configs = [c for c in config_candidates
                     if os.path.isfile(os.path.join(project_path, c))]
    if found_configs:
        result["config"] = ", ".join(found_configs[:3])

    entry_candidates = [
        "src/main.py", "main.py", "app.py", "server.py",
        "src/index.ts", "src/index.js", "src/main.tsx", "src/main.jsx",
        "src/App.tsx", "src/App.jsx", "index.js", "index.ts",
        "src/main.rs", "src/lib.rs", "cmd/main.go", "main.go",
        "manage.py", "wsgi.py",
    ]
    for ep in entry_candidates:
        if os.path.isfile(os.path.join(project_path, ep)):
            result["entry_point"] = ep
            break

    test_candidates = ["tests/", "test/", "spec/", "__tests__/",
                       "src/tests/", "src/__tests__/"]
    for td in test_candidates:
        if os.path.isdir(os.path.join(project_path, td.rstrip("/"))):
            result["tests"] = td
            break

    if result["tests"] == "N/A":
        test_files = [f for f in os.listdir(project_path)
                      if f.startswith("test_") or f.endswith("_test.py")
                      or f.endswith(".test.js") or f.endswith(".test.ts")
                      or f.endswith(".spec.js") or f.endswith(".spec.ts")]
        if test_files:
            result["tests"] = ", ".join(test_files[:3])

    return result


def _detect_commands(project_path: str) -> dict:
    """Detect build/test/lint commands."""
    result = {"build": "N/A", "test": "N/A", "lint": "N/A"}

    scripts = _read_package_json(project_path)["scripts"]
    if "build" in scripts:
        result["build"] = f"`npm run build`"
    if "test" in scripts:
        result["test"] = f"`npm test`"
    if "lint" in scripts:
        result["lint"] = f"`npm run lint`"

    makefile = _read(os.path.join(project_path, "Makefile"))
    for target in ("build", "test", "lint"):
        if f"\n{target}:" in makefile or makefile.startswith(f"{target}:"):
            if result[target] == "N/A":
                result[target] = f"`make {target}`"

    pyproject = _read(os.path.join(project_path, "pyproject.toml")).lower()
    if "pytest" in pyproject and result["test"] == "N/A":
        result["test"] = "`pytest`"
    if "black" in pyproject or "ruff" in pyproject:
        if result["lint"] == "N/A":
            result["lint"] = "`ruff check .`" if "ruff" in pyproject else "`black --check .`"

    if os.path.isfile(os.path.join(project_path, "Gemfile")):
        if result["build"] == "N/A":
            result["build"] = "`bundle exec jekyll build`"
        if result["test"] == "N/A":
            result["test"] = "`bundle exec jekyll serve` (manual)"

    return result


def _read_existing_content(filepath: str) -> str | None:
    """Read existing file content if it exists and doesn't already have the template header."""
    content = _read(filepath).strip()
    if TEMPLATE_HEADER in content:
        return None
    return content or None


def _extract_project_rules(claude_path: str) -> str:
    """Extract only the ## Project-Specific Rules section from an existing scaffolded CLAUDE.md.

    Returns the content after the header, or empty string if not found.
    """
    text = _read(claude_path)

    # Only extract from already-scaffolded files
    if TEMPLATE_HEADER not in text:
        return ""

    m = re.search(r"^## Project-Specific Rules\s*\n", text, re.MULTILINE)
    if not m:
        return ""
    content = text[m.end():].strip()
    return content


def _overflow_to_readme(project_path: str, project_name: str, overflow: str) -> bool:
    """Move overflow content from CLAUDE.md to the end of README.md, which is created if missing.

    Everything that is there stays as it is, also rules that were moved before.
    Returns whether the content is in README.md now.
    """
    if not _may_write(project_path, "README.md"):
        return False
    readme_path = os.path.join(project_path, "README.md")
    marker = "<!-- AUTO-GENERATED: Project details from CLAUDE.md scaffold -->"
    existing = _read(readme_path)
    if overflow in existing:
        return True
    if existing:
        start = "\n" if existing.endswith("\n") else "\n\n"
    else:
        start = f"# {project_name}\n\n"

    try:
        with _open(readme_path, "a") as f:
            f.write(f"{start}{marker}\n\n{overflow}\n")
        logger.info("Wrote overflow project docs to README.md for '%s'", project_name)
        return True
    except OSError as e:
        logger.error("Failed to write README.md for '%s': %s", project_name, e)
        return False


def _ensure_working_logs_ignored(project_path: str) -> None:
    """Ensure working_logs/ is listed in the project's .gitignore.

    Agent working logs (working_logs/working_<id>.log) must never be
    committed — they can contain internal paths and in-flight notes.
    Creates .gitignore if the project doesn't have one.
    """
    if not _may_write(project_path, ".gitignore"):
        return
    gi_path = os.path.join(project_path, ".gitignore")
    try:
        content = _read(gi_path)
        lines = {ln.strip() for ln in content.splitlines()}
        if lines & {"working_logs/", "working_logs", "/working_logs/", "/working_logs"}:
            return
        with open(gi_path, "a", encoding="utf-8") as f:
            if content and not content.endswith("\n"):
                f.write("\n")
            f.write("working_logs/\n")
        logger.info("Added working_logs/ to .gitignore in %s", project_path)
    except OSError as e:
        logger.warning("Could not update .gitignore in %s: %s", project_path, e)


def scaffold_project(project_name: str, project_path: str,
                     force: bool = False) -> dict:
    """Generate CLAUDE.md and PROGRESS.md for a project.

    If force=True, regenerate even if the template header already exists
    (preserves project-specific rules from the existing file).

    Returns dict with 'claude_md' and 'progress_md' booleans indicating
    which files were created/updated.
    """
    if not os.path.isdir(project_path):
        logger.warning("Project path does not exist: %s", project_path)
        return {"claude_md": False, "progress_md": False}

    result = {"claude_md": False, "progress_md": False}

    _ensure_working_logs_ignored(project_path)

    claude_path = os.path.join(project_path, "CLAUDE.md")
    progress_path = os.path.join(project_path, "PROGRESS.md")

    # --- CLAUDE.md ---
    if (force or _needs_scaffold(claude_path)) and _may_write(project_path, "CLAUDE.md"):
        tech_stack = _detect_tech_stack(project_path)
        top_dirs = _top_dirs(project_path)
        key_paths = _detect_key_paths(project_path)
        commands = _detect_commands(project_path)

        # Collect project-specific rules
        # For force-regeneration: extract rules from existing scaffolded file
        project_rules = ""
        if force:
            project_rules = _extract_project_rules(claude_path)
        if not project_rules:
            # Fallback: read raw non-scaffolded content
            existing_claude = _read_existing_content(claude_path)
            if existing_claude:
                project_rules = existing_claude.strip()

        # If rules are long, overflow to README.md. They stay here if that fails.
        if (len(project_rules.split("\n")) > MAX_PROJECT_RULES_LINES
                and _overflow_to_readme(project_path, project_name, project_rules)):
            project_rules = "See README.md for detailed project documentation."

        universal_section = load_template("claude-md-universal.md", DEFAULT_UNIVERSAL).replace(
            "{{TEMPLATE_HEADER}}", TEMPLATE_HEADER
        )

        claude_content = f"""# CLAUDE.md
{TEMPLATE_HEADER}. Rarely modified. Only update when project structure or conventions change.

{universal_section.rstrip()}

## Project: {project_name}
- Tech Stack: {tech_stack}
- Top Dirs: {top_dirs}
- Config: {key_paths['config']}
- Entry: {key_paths['entry_point']}
- Tests: {key_paths['tests']}
- Build: {commands['build']}  |  Test: {commands['test']}  |  Lint: {commands['lint']}

## Tidier context
- This project is managed by Tidier. The Tidier MCP server is auto-registered via `.mcp.json`.
- Available tools: `project_*`, `task_*`, `session_*`, `agent_*`, `probe_*`, `system_health`: list/get/read/create/update/dispatch/scaffold only, no destructive verbs.
- Probe-fired messages are external event triggers, NOT user input. They arrive with the envelope `🔔 Probe {{id}} fired (...)` followed by the message you wrote at `probe_create`. Treat as: "an event you registered just happened". Verify the underlying condition before acting; for consequential actions, confirm with the user before executing.
- Show your results in Tidier: interactive ones with `webapp_present`, pictures and documents as files in the project. A claude.ai artifact only when the user asks for one, or for a link that others can open.
- Full reference: Tidier repo `docs/agent-mcp-tools.md`.

## Project-Specific Rules
{project_rules}
"""

        # Trim trailing whitespace
        claude_content = claude_content.rstrip() + "\n"

        line_count = len(claude_content.split("\n"))
        if line_count > MAX_CLAUDE_LINES:
            logger.warning(
                "CLAUDE.md for '%s' is %d lines (max %d). Consider trimming project-specific rules.",
                project_name, line_count, MAX_CLAUDE_LINES,
            )

        try:
            with _open(claude_path, "w") as f:
                f.write(claude_content)
            result["claude_md"] = True
            logger.info("Created CLAUDE.md for project '%s' (%d lines)", project_name, line_count)
        except OSError as e:
            logger.error("Failed to write CLAUDE.md for '%s': %s", project_name, e)

    # --- PROGRESS.md ---
    if _needs_scaffold(progress_path) and _may_write(project_path, "PROGRESS.md"):
        existing_progress = _read_existing_content(progress_path)
        existing_entries = ""
        if existing_progress:
            match = re.search(r"^(##?#?\s*\[?\d{4}-\d{2}-\d{2})", existing_progress, re.MULTILINE)
            if match:
                entries = existing_progress[match.start():]
                entries = re.sub(
                    r"^##\s*\[(\d{4}-\d{2}-\d{2})\]\s*(.+?)(?:\s*\|\s*Project:\s*\S+)?\s*$",
                    r"### \1 | Task: \2 | Status: success",
                    entries,
                    flags=re.MULTILINE,
                )
                entries = re.sub(r"\n---\n", "\n", entries)
                existing_entries = f"\n{existing_progress[:match.start()]}{entries}\n"
            else:
                existing_entries = f"\n{existing_progress}\n"

        progress_tmpl = load_template("progress-md-template.md", DEFAULT_PROGRESS)
        progress_content = (
            progress_tmpl
            .replace("{{TEMPLATE_HEADER}}", TEMPLATE_HEADER)
            .replace("{{PROJECT_NAME}}", project_name)
        ) + existing_entries

        try:
            with _open(progress_path, "w") as f:
                f.write(progress_content)
            result["progress_md"] = True
            logger.info("Created PROGRESS.md for project '%s'", project_name)
        except OSError as e:
            logger.error("Failed to write PROGRESS.md for '%s': %s", project_name, e)

    return result


def backfill_all_projects(registry_path: str) -> list[dict]:
    """Backfill CLAUDE.md and PROGRESS.md for all projects in the registry.

    Also trims existing CLAUDE.md files that are over MAX_CLAUDE_LINES.
    Returns list of results per project.
    """
    import yaml

    if not os.path.isfile(registry_path):
        logger.warning("Registry file not found: %s", registry_path)
        return []

    with open(registry_path) as f:
        data = yaml.safe_load(f) or {}

    projects = data.get("projects", []) or []
    results = []

    # Don't auto-scaffold the host project — its CLAUDE.md is hand-curated
    # and the auto-detector mis-classifies it (e.g. picks up the frontend
    # package.json and labels it JavaScript/Node.js, dropping the bespoke
    # build/test/restart commands).
    td_root = os.path.realpath(
        os.environ.get("TIDIER_ROOT", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    )

    for proj in projects:
        name = proj.get("name", "")
        path = proj.get("path", "")
        if not name or not path:
            continue
        if not os.path.isdir(path):
            logger.info("Skipping '%s' — path does not exist: %s", name, path)
            continue
        if os.path.realpath(path) == td_root:
            logger.info("Skipping host project '%s' — hand-curated CLAUDE.md", name)
            results.append({"project": name, "claude_md": False, "progress_md": False, "skipped": "host"})
            continue

        # Force-regenerate all CLAUDE.md to use new compact template
        r = scaffold_project(name, path, force=True)
        r["project"] = name
        results.append(r)

    return results
