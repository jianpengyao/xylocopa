"""PreToolUse safety hook (hooks/pretooluse-safety.py): which commands and edits
it blocks, and that a block reaches Claude Code as exit code 2.

No command in these tables is ever executed: the hook only reads them.
"""

import importlib.util
import json
import os
import subprocess
import sys

import pytest

import env_file

HOOK = os.path.join(os.path.dirname(__file__), "..", "hooks", "pretooluse-safety.py")
_spec = importlib.util.spec_from_file_location("pretooluse_safety", HOOK)
hook = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hook)

ROOT = "/home/u/proj"  # doesn't exist: these checks go by the path alone


@pytest.fixture(autouse=True)
def _environment(tmp_path, monkeypatch):
    env = tmp_path / "dot-env"
    env.write_text("XY_SAFETY_ALLOW_DIRS=/data/sets, cluster:/scratch/me\n")
    monkeypatch.setattr(env_file, "ENV_PATH", str(env))
    monkeypatch.setenv("HOME", "/home/u")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", ROOT)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("TMPDIR", raising=False)


def bash(command, cwd=ROOT):
    return hook.problem_with("Bash", {"command": command}, cwd)


def edit(path, cwd=ROOT):
    return hook.problem_with("Write", {"file_path": str(path)}, str(cwd))


# ---- shell commands ----

@pytest.mark.parametrize("command", [
    # inside the project, in temp, two levels below an allowed directory
    "rm -rf build dist",
    "rm -rf ./node_modules build/*",
    "rm -rf {build,dist}/cache",
    f"rm -rf {ROOT}/build",
    "cd web && rm -rf ../build",
    "cd /tmp/x && rm -rf *",
    "rm -rf /tmp/x /var/tmp/y",
    "rm -rf /tmp/claude-1000/proj/session/scratchpad/out",
    "rm -rf /data/sets/project/old-run",
    # targets worked out from the command itself
    'S=/tmp/x; rm -rf "$S/out"',
    'S=/tmp; A=$S/a; B="$A/b"; rm -rf $B',
    'T=$(mktemp -d); trap \'rm -rf "$T"\' EXIT',
    'T=$(mktemp -d -p /scratch job.XXXX) && rm -rf "$T"',
    'for d in a b; do rm -rf "build/$d"; done',
    'rm -rf "${OUT:-build}/x"',
    "rm -rf run_$(date +%s)",
    "find . -name __pycache__ -type d -exec rm -rf {} +",
    "ls build | xargs -I{} rm -rf build/{}",
    # not both flags
    "rm -r build", "rm -f /etc/x", "git push origin main && rm -f x",
    # other machines
    "ssh cluster 'rm -rf /tmp/job'",
    "ssh -o BatchMode=yes me@cluster 'rm -rf /scratch/me/runs/old'",
    # text that is only stored, printed or searched
    "git commit -m 'stop rm -rf / and git push --force'",
    "grep -n 'rm -rf /' notes.md",
    "echo 'DROP TABLE users' >> notes.sql",
    "cat > clean.sh <<'EOF'\nrm -rf /\nEOF",
    # git
    "git push origin main", "git push --follow-tags",
    "git reset --soft HEAD~1",
    "cd .claude/worktrees/a && git reset --hard origin/main",
    f"git -C {ROOT}/.claude/worktrees/a reset --hard",
    "git -C /tmp/clone clean -fdx && git -C /tmp/clone checkout .",
    "git clean -nfd", "git checkout main", "git restore --staged .", "git checkout -- file.py",
    "sqlite3 app.db 'SELECT 1'",
])
def test_allowed(command):
    assert bash(command) is None


@pytest.mark.parametrize("command, reason", [
    ("rm -rf /", "this project is inside it"),
    ("rm -rf ~", "this project is inside it"),
    ("rm -rf ..", "this project is inside it"),
    ("rm -rf .", "whole project"),
    ("rm -rf *", "whole project"),
    ("rm -rf ./{*,.*}", "whole project"),
    ("rm -rf .git", "repository's history"),
    ("rm -rf .g*", "repository's history"),
    ("rm -rf .claude/worktrees/a", "git worktree remove"),
    ("rm -rf ~/other", "outside this project"),
    ("rm -rf {/etc,/opt}", "outside this project"),
    ("rm -rf /tmp/*", "scratchpad"),
    ("rm -rf /tmp/claude-*", "scratchpad"),
    ("rm -rf /tmp/claude-1000/proj", "scratchpad"),
    ("rm -rf /data/sets", "two levels below"),
    ("rm -rf /data/sets/project", "two levels below"),
    ("rm -rf /data/sets/project/", "two levels below"),
    # every spelling of the flags
    ("rm -r -f ~/other", "outside this project"),
    ("rm --recursive --force ~/other", "outside this project"),
    ("rm -fR ~/other", "outside this project"),
    ("rm ~/other -Rf", "outside this project"),
    ("/bin/rm -fr -- ~/other", "outside this project"),
    # targets that can't be known, or may be empty
    ('rm -rf "$UNSET_DIR"', "write the path out literally"),
    ('rm -rf "$UNSET_DIR"/*', "write the path out literally"),
    ('rm -rf "$CLAUDE_PROJECT_DIR/x"', "write the path out literally"),
    ("rm -rf $(cat list)", "write the path out literally"),
    ('rm -rf "/data/sets/$NAME"', "two levels below"),
    ("while read -r d; do rm -rf $d; done < list", "write the path out literally"),
    ("cat list | xargs rm -rf", "from a pipe"),
    ("cd $SOMEWHERE && rm -rf build", "unknown"),
    # a failed cd leaves the shell in the project
    ("cd /tmp/missing-dir; rm -rf *", "whole project"),
    ('for d in *; do rm -rf "$d"; done', "whole project"),
    # nested commands
    ("sudo rm -rf /opt/x", "outside this project"),
    ("nohup nice -n 19 rm -rf /opt/x &", "outside this project"),
    ('bash -c "cd /opt && rm -rf x"', "outside this project"),
    ("bash <<'EOF'\nrm -rf /opt/x\nEOF", "outside this project"),
    ("(cd /opt && rm -rf x)", "outside this project"),
    ('echo "$(rm -rf /opt/x)"', "outside this project"),
    ('RM="rm -rf"; $RM /opt/x', "outside this project"),
    ("eval 'rm -rf /opt/x'", "outside this project"),
    ("find /opt -name x -exec rm -rf {} +", "outside this project"),
    ("find . -exec sh -c 'rm -rf \"$1\"' _ {} \\;", "write the path out literally"),
    ("ls | xargs -I{} sh -c 'rm -rf {}'", "write the path out literally"),
    ('tmux send-keys -t x "rm -rf /opt/x" Enter', "outside this project"),
    # other machines
    ("ssh cluster 'rm -rf /home/me/data'", "another machine"),
    ("ssh cluster 'rm -rf /scratch/me/runs'", "another machine"),
    ("ssh other 'rm -rf /scratch/me/runs/old'", "another machine"),
    ("ssh cluster 'cd /scratch/me/a/b; rm -rf c'", "unknown"),
    ("ssh cluster bash -s <<'EOF'\nrm -rf /home/me/data\nEOF", "another machine"),
    ("docker exec db rm -rf /var/lib/data", "another machine"),
    # git
    ("git push --force", "forced git push"),
    ("git push -fu origin main", "forced git push"),
    ("git push origin +main", "forced git push"),
    ("git -C ../repo push --force", "forced git push"),
    ("git -C /tmp/clone push --force-with-lease", "forced git push"),
    ("git reset --hard", "outside worktrees"),
    ("git -C ../repo reset --hard", "outside worktrees"),
    ("ssh cluster 'cd app && git reset --hard'", "outside worktrees"),
    ("cd .claude/worktrees/missing; git reset --hard", "outside worktrees"),
    ("git clean -fdx", "untracked files"),
    ("git checkout -- .", "uncommitted changes"),
    ("git checkout HEAD .", "uncommitted changes"),
    ("git restore --staged --worktree .", "uncommitted changes"),
    # databases
    ("sqlite3 app.db 'drop table users'", "database"),
    ("echo 'TRUNCATE TABLE users' | psql app", "database"),
    ("docker exec -i db psql <<'EOF'\nDROP TABLE users;\nEOF", "database"),
    ("python3 - <<'EOF'\ncon.execute('DROP TABLE users')\nEOF", "database"),
    # a command line that doesn't parse is judged by its text
    ("rm -rf build 'oops", "can't be parsed"),
])
def test_blocked(command, reason):
    problem = bash(command)
    assert problem and reason in problem.replace("Write the path", "write the path")


def test_directory_that_exists_is_trusted_after_cd(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.setattr(hook, "TEMP_DIRS", ())
    (tmp_path / "build").mkdir()
    assert bash("cd build; rm -rf *", str(tmp_path)) is None
    assert "whole project" in bash("cd biuld; rm -rf *", str(tmp_path))


def test_symlink_out_of_the_project(tmp_path, monkeypatch):
    """`rm -rf link` removes the link, `link/` and `link/*` what it points to."""
    root, data = tmp_path / "proj", tmp_path / "data"
    root.mkdir()
    data.mkdir()
    (root / "link").symlink_to(data)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.setattr(hook, "TEMP_DIRS", ())
    assert bash("rm -rf link", str(root)) is None
    assert "outside this project" in bash("rm -rf link/", str(root))
    assert "outside this project" in bash("rm -rf link/*", str(root))
    assert "outside this project" in edit(root / "link" / "x.txt", root)


# ---- file edits ----

@pytest.mark.parametrize("path", [
    "src/a.py", f"{ROOT}/new/dir/a.py", "/tmp/notes.md", "/data/sets/a.json",
    "/home/u/.claude/plans/p.md", "/home/u/.claude/projects/-home-u-proj/memory/MEMORY.md",
])
def test_edit_allowed(path):
    assert edit(path) is None
    assert edit(path, f"{ROOT}/src") is None  # the shell's folder doesn't matter


@pytest.mark.parametrize("path", [
    "../other/a.py", "/home/u/proj2/a.py", "/etc/hosts", "/home/u/.bashrc",
    "/home/u/.claude/settings.json", "/home/u/.claude/projects/-home-u-proj/session.jsonl",
])
def test_edit_blocked(path):
    assert "outside this project" in edit(path)


def test_worktrees_of_one_repository(tmp_path, monkeypatch):
    """An agent in a worktree may work in sibling worktrees and keep its log in
    the main checkout, but not touch the rest of the main checkout."""
    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@localhost", *args],
                       cwd=main, check=True, capture_output=True)
    main = tmp_path / "repo"
    main.mkdir()
    git("init", "-q")
    git("commit", "-q", "--allow-empty", "-m", "x")
    for name in ("a", "b"):
        git("worktree", "add", "-q", "--detach", f".claude/worktrees/{name}")
    a, b = main / ".claude/worktrees/a", main / ".claude/worktrees/b"
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(a))
    monkeypatch.setattr(hook, "TEMP_DIRS", ())

    for allowed in (a / "x.py", b / "x.py", main / "working_logs" / "working_1.log"):
        assert edit(allowed, a) is None
    for blocked in (main / "x.py", tmp_path / "x.py"):
        assert "outside this project" in edit(blocked, a)
    assert bash(f"rm -rf {b}/build", str(a)) is None
    assert "outside this project" in bash(f"rm -rf {main}/build", str(a))
    assert "outside this project" in bash(f"rm -rf {b}", str(a))
    assert bash("git reset --hard", str(a)) is None
    assert "outside worktrees" in bash(f"cd {main} && git reset --hard", str(a))


# ---- the contract with Claude Code ----

def _run(payload, *argv):
    stdin = payload if isinstance(payload, str) else json.dumps(payload)
    return subprocess.run(argv or [HOOK], input=stdin, capture_output=True, text=True, timeout=30)


def test_block_is_exit_code_2_with_the_reason_on_stderr():
    """A JSON "deny" that fails Claude Code's schema is dropped and the call
    runs; exit code 2 has no schema."""
    done = _run({"tool_name": "Bash", "tool_input": {"command": "rm -rf ~/other"}, "cwd": ROOT})
    assert done.returncode == 2
    assert done.stderr.startswith("BLOCKED: rm -rf /home/u/other")


def test_everything_else_is_silent():
    for payload in ({"tool_name": "Bash", "tool_input": {"command": "ls"}, "cwd": ROOT},
                    {"tool_name": "Read", "tool_input": {"file_path": "/etc/hosts"}, "cwd": ROOT},
                    {}, "not json"):
        done = _run(payload)
        assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


def test_needs_nothing_but_the_standard_library():
    """It runs on the agent's python3, not in Xylocopa's venv."""
    payload = {"tool_name": "Bash", "tool_input": {"command": "rm -rf /"}, "cwd": ROOT}
    assert _run(payload, sys.executable, "-I", "-S", HOOK).returncode == 2
