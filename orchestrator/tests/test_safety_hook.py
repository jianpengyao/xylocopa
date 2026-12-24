"""PreToolUse safety hook (hooks/pretooluse-safety.py): which commands and edits
it blocks, and that a block reaches Claude Code as exit code 2.

No command in these tables is ever executed: the hook only reads them.
"""

import http.client
import importlib.util
import io
import itertools
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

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
    env.write_text("TIDIER_SAFETY_ALLOW_DIRS=/data/sets, cluster:/scratch/me\n")
    monkeypatch.setattr(env_file, "ENV_PATH", str(env))
    monkeypatch.setenv("HOME", "/home/u")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", ROOT)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("TMPDIR", raising=False)
    # These places don't exist. Without a look at them nothing is the agent's own.
    monkeypatch.setattr(hook.CommandCheck, "_look", lambda self, script, host: "")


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
    "rm -f /tmp/$NAME", "rm -f /tmp/$NAME* /tmp/$NAME/*.log", "cd /tmp && rm -f ./$NAME", "rm -f /tmp/claude-1000/proj/$NAME",
    "rm -f /data/sets/project/$NAME",
    # targets worked out from the command itself
    'S=/tmp/x; rm -rf "$S/out"',
    'S=/tmp; A=$S/a; B="$A/b"; rm -rf $B',
    'T=$(mktemp -d); trap \'rm -rf "$T"\' EXIT',
    'T=$(mktemp -d -p /scratch job.XXXX) && rm -rf "$T"',
    'for d in a b; do rm -rf "build/$d"; done',
    'rm -rf "${OUT:-build}/x"',
    "rm -rf run_$(date +%s)",
    "find . -name __pycache__ -type d -exec rm -rf {} +",
    "find . -name '*.pyc' -delete", "find /tmp/x -delete",
    "ls build | xargs -I{} rm -rf build/{}",
    # not both flags
    "rm -r build", "git push origin main && rm -f x",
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
    ("rm -rf {/etc,/opt}", "top-level folder"),
    ("rm -rf {/etc,/opt}/x", "outside this project"),
    ("rm -rf /tmp/*", "scratchpad"),
    ("rm -rf /tmp/claude-*", "scratchpad"),
    ("rm -rf /tmp/claude-1000/proj", "scratchpad"),
    ("rm -rf /data/sets", "whole directory"),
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
    ('rm -rf "/data/sets/$NAME"', "whole directory"),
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
    ("find ~/other -name x -delete", "outside this project"),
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
    ("git reset --hard", "uncommitted changes"),
    ("git -C ../repo reset --hard", "uncommitted changes"),
    ("ssh cluster 'cd app && git reset --hard'", "uncommitted changes"),
    ("cd .claude/worktrees/missing; git reset --hard", "uncommitted changes"),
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


@pytest.mark.parametrize("command", [
    "python3 - <<'EOF'\ncur = con.cursor()\ncur.execute('DROP TABLE users')\nEOF",
    "python3 -c \"db.execute(text('DROP TABLE users'))\"", "python -c \"sql = 'DROP TABLE users'; cur.execute(sql)\"",
    "python3 - <<'EOF'\ncon.executescript(\"\"\"CREATE TABLE a(b);\nDROP TABLE users;\"\"\")\nEOF",
    "python3 - <<'EOF'\nfor s in ['TRUNCATE TABLE users', 'VACUUM']:\n    con.execute(s)\nEOF",
    "timeout 60 .venv/bin/python3.11 -u - <<'EOF'\nimport duckdb\nduckdb.sql('drop table users')\nEOF",
    "ssh cluster python3 - <<'EOF'\nimport os; os.system('psql app -c \"DROP TABLE users\"')\nEOF",
    "docker exec web python3 -c \"run_sql('DROP TABLE users')\"",
    "python3 -c \"subprocess.run(['sqlite3', 'a.db', 'DROP TABLE users'])\"",
    "node -e \"pool.query('DROP TABLE users')\"", "node -e \"new (require('better-sqlite3'))('a').exec('DROP TABLE users')\"",
    "node --input-type=module -e 'await prisma.$executeRaw`DROP TABLE users`'", "node -e 'await sql`DROP TABLE users`'",
    "perl -MDBI -e 'DBI->connect(q{dbi:Pg:})->do(q{DROP TABLE users})'", "perl -e '$dbh->do(q{DROP TABLE users})'",
    "ruby -e 'db.execute \"DROP TABLE users\"'", "php -r '$pdo->exec(\"DROP TABLE users\");'",
    "node -e \"const db = require('./db'); db.run('DROP TABLE users')\"",
    "python3 -c \"import db; db.run('DROP TABLE users')\"", "ruby -e 'require \"./env\"; DB.run \"DROP TABLE users\"'",
    "perl -e 'my $db = connect_db(); $db->do(q{DROP TABLE users})'",
    "php - <<'EOF'\n<?php $conn = getConnection(); $conn->exec('DROP TABLE users');\nEOF",
    "Rscript -e 'dbSendStatement(con, \"DROP TABLE users\")'",
    "python3 -c \"import requests; requests.post('http://localhost:8123/', data='DROP TABLE users')\"",
    "python3 -c \"SnowflakeHook('c').run('DROP TABLE users')\"", "python3 -c \"subprocess.run(['anyclient', '-e', 'DROP TABLE users'])\"",
    # it prints it into a client
    "python3 -c \"print('DROP TABLE users;')\" | clickhouse-client", "python3 -c \"print('DROP TABLE users;')\" | ./manage.py dbshell",
    "python3 -c \"print('DROP TABLE users;')\" | psql app",
    # what it loads isn't known
    "python3 -c \"from common import run; run('DROP TABLE users')\"", "python3 -c \"import sys, helpers as h; h.go('DROP TABLE users')\"",
    "python3 - <<'EOF'\nimport json\ntry:\n    from app.store import get\nexcept ImportError: pass\nget().run('DROP TABLE users')\nEOF",
    "python3 -c 'import sys; exec(open(sys.argv[1]).read())' tool.py 'DROP TABLE users'",
    "node -e 'require(\"./run\")(process.argv[1])' 'DROP TABLE users'", "node -e \"import('./a.js').then(a => a.go('DROP TABLE users'))\"",
    "perl -e 'do \"./run.pl\"' 'DROP TABLE users'", "ruby -e 'load \"run.rb\"; go(\"DROP TABLE users\")'",
    "ruby -ractive_record -e 'M.find(\"DROP TABLE users\")'", "lua -e \"require('run')('DROP TABLE users')\"",
    "php -r 'include \"a.php\"; go(\"DROP TABLE users\");'",
    # what a file or a variable does with it isn't known
    "python3 - 'DROP TABLE users' < tool.py", "cat tool.py | python3 - 'DROP TABLE users'",
    "python3 -c \"$(cat tool.py)\" 'DROP TABLE users'", "python3 -c \"$CODE\" 'DROP TABLE users'",
    "python3 tool.py <<'EOF'\nDROP TABLE users\nEOF", "python3 tool.py 'DROP TABLE users'", "python3 manage.py dbshell <<< 'DROP TABLE users'",
    "timeout 9 python3 tool.py <<< 'DROP TABLE users'", "mytool 'DROP TABLE users'",
])
def test_scripts_that_change_a_database(command):
    assert "database" in (bash(command) or "")


@pytest.mark.parametrize("command", [
    "python3 - <<'EOF'\ns = open('README.md').read().replace('stops DROP TABLE', 'stops DROP TABLE and TRUNCATE TABLE')\nEOF",
    "timeout 60 python3 -I - <<'EOF'\nprint(len(re.findall('DROP TABLE', open('log').read())))\nEOF",
    "python3 -c \"print('DROP TABLE' in open('a').read())\"", "perl -ne 'print if /DROP TABLE/' log",
    "python3 - <<'EOF'\nimport json, re, os.path as p\nfrom pathlib import Path\nprint('DROP TABLE' in Path('a').read_text())\nEOF",
    "node -e \"console.log(require('fs').readFileSync('a', 'utf8').includes('DROP TABLE'))\"",
    "node -e \"console.log('DROP TABLE')\"", "node <<'EOF'\nconsole.log('DROP TABLE')\nEOF",
    "timeout 60 python3 -u <<'EOF'\nprint('DROP TABLE' in open('a').read())\nEOF",
])
def test_sql_that_is_only_text_in_a_script(command):
    assert bash(command) is None
    assert "database" in bash(f"{command}\nsqlite3 app.db 'DROP TABLE users'")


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
    problem = edit(path)
    assert "outside this project" in problem and "`# ask user: <reason>`" in problem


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
    assert "uncommitted changes" in bash(f"cd {main} && git reset --hard", str(a))


# ---- directories in TIDIER_SAFETY_ASK_DIRS ----

@pytest.fixture
def listed(tmp_path):
    def write(ask, allow=""):
        (tmp_path / "dot-env").write_text(f"TIDIER_SAFETY_ALLOW_DIRS={allow}\nTIDIER_SAFETY_ASK_DIRS={ask}\n")
    write("~/runs, cluster:/scratch/me")
    return write


def check(tool, value, cwd=ROOT):
    """(why it is blocked, what the user has to confirm)"""
    asked = []
    problem = hook.problem_with(tool, {"command": value, "file_path": value}, cwd, asked)
    return problem, [f"{c.kind} {c.host}:{c.path}" if c.host else f"{c.kind} {c.path}" for c in asked]


@pytest.mark.parametrize("ask, allow, path, decides", [
    ("~/runs", "", "/home/u/runs/a/x.py", True),
    ("~/runs", "", "../runs/new.md", True),
    ("~/runs", "", "/home/u/other/a", False),
    ("~/runs", "~/runs/mine", "/home/u/runs/mine/a", False),
    ("~/runs/theirs", "~/runs", "/home/u/runs/theirs/a", True),
    ("~/runs", "~/runs", "/home/u/runs/a", True),
    ("~", "", f"{ROOT}/a", False),          # the agent's own project
    ("~", "", "/home/u/other/a", True),
    (ROOT, "", f"{ROOT}/a", False),         # listed for the agents of other projects
    (f"{ROOT}/data", "", f"{ROOT}/data/a", True),
    ("/", "", "/etc/hosts", True),
    ("/", "", "/tmp/a", False),
    ("~", "", "/home/u/.claude/projects/-home-u-proj/memory/MEMORY.md", False),
])
def test_the_innermost_directory_decides(listed, ask, allow, path, decides):
    """Edits are free there, but Tidier lists them; deletes are for the agent's own work."""
    listed(ask, allow)
    path = os.path.normpath(os.path.join(ROOT, path))
    assert bool(hook.WorkArea(ROOT).listed_dir(path)) == decides
    if decides:
        assert check("Edit", path) == (None, [])
        assert "the user has to agree first" in bash(f"rm -rf {path}")


def test_the_innermost_directory_decides_over_ssh(listed):
    listed("cluster:/vol/theirs", "cluster:/vol")
    assert bash("ssh cluster 'rm -rf /vol/a/b'") is None
    assert "# ask user: " in bash("ssh cluster 'rm -rf /vol/theirs/a/b'")


# ---- commands that tell the user why ----

@pytest.mark.parametrize("command", [
    "rm -rf ~/runs/a", "find ~/runs/a -name x -delete", "ssh cluster 'rm -rf /scratch/me/a'",  # listed
    "rm -rf ~/other", "ssh cluster 'rm -rf /home/me/data'", "rm -r ~/other", "find ~/other -name x -exec rm {} +",
])
def test_a_delete_without_a_reason_is_blocked(listed, command):
    problem, asked = check("Bash", command)
    assert "# ask user: " in problem and asked == []


@pytest.mark.parametrize("command, asked", [
    ("rm -rf ~/runs/a ~/runs/a/", ["delete /home/u/runs/a"]),
    # anywhere, and every kind of delete
    ("rm -rf build ~/other", [f"delete {ROOT}/build", "delete /home/u/other"]),
    ("rm x.pt", [f"delete {ROOT}/x.pt"]),
    ("rm -rf /tmp/x /data/sets/a", ["delete /tmp/x", "delete /data/sets/a"]),
    ("find ~/runs/a -name x -delete", ["delete /home/u/runs/a/{}"]),
    ("find ~/runs/a -name x -exec rm {} +", ["delete /home/u/runs/a/{}"]),
    ("ssh me@cluster 'cd /scratch/me && rm -rf old; ls'", ["delete cluster:/scratch/me/old"]),
    ("ssh other rm /tmp/x /home/me/y", ["delete other:/tmp/x", "delete other:/home/me/y"]),
    ("for d in a b; do rm -rf ~/runs/$d; done", ["delete /home/u/runs/a", "delete /home/u/runs/b"]),
    # shown as written
    ("rm -rf ~/runs/a/*", ["delete /home/u/runs/a/*"]),
    ("rm -rf ~/runs/old-*", ["delete /home/u/runs/old-*"]),
    ('rm -rf ~/runs/"$NAME"/logs', ["delete /home/u/runs/$?/logs"]),
    # other things that are blocked without a reason
    ("git reset --hard HEAD~1", [f"git reset --hard HEAD~1 {ROOT}", "run "]),
    ("git -C ../repo clean -fdx", ["git clean -fdx /home/u/repo", "run "]),
    ("ssh cluster 'cd /app && git checkout .'", ["git checkout . cluster:/app", "run "]),
    ("sqlite3 app.db 'DROP TABLE  users; SELECT 1'", ["DROP TABLE users ", "run "]),
    ("echo 'TRUNCATE TABLE users' | psql app", ["TRUNCATE TABLE users ", "run "]),
    # it does more than what is listed
    ("rm -rf ~/runs/a && make", ["delete /home/u/runs/a", "run "]),
    ("rm -rf ~/runs/a; bash clean.sh", ["delete /home/u/runs/a", "run "]),
    ("rm -rf ~/runs/a; echo done; ls ~/runs", ["delete /home/u/runs/a"]),
])
def test_the_user_sees_what_a_command_does(listed, command, asked):
    assert check("Bash", f"# ask user: old\n{command}") == (None, asked)


# ---- the agent's own work ----

def stamp(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


HOUR = 3600


@pytest.fixture
def own(tmp_path, monkeypatch):
    """A project next to runs/ and a session that began two hours ago. An hour
    ago it first had to do with run1, in a command, and with old1, in a result.
    `cluster` is another machine that sees the same files."""
    monkeypatch.undo()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(hook, "TEMP_DIRS", ())  # tmp_path is a place like any other
    monkeypatch.setattr(hook, "IN_TEMP", "")
    monkeypatch.delenv("TMPDIR", raising=False)
    monkeypatch.setattr(env_file, "ENV_PATH", str(tmp_path / "env"))
    (tmp_path / "env").write_text(f"TIDIER_SAFETY_ASK_DIRS={tmp_path}/runs,cluster:{tmp_path}/runs\n")
    now, project, runs = time.time(), tmp_path / "proj", tmp_path / "runs"
    project.mkdir()
    ssh = tmp_path / "bin/ssh"
    ssh.parent.mkdir()
    ssh.write_text(f"""#!/bin/sh
echo "$@" >> {tmp_path}/ssh.log
case "$*" in *cluster*) for script; do :; done; exec sh -c "$script";; esac
exit 255
""")
    ssh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{ssh.parent}:{os.environ['PATH']}")

    def make(name, hours, *files):
        """A folder whose newest file is that old."""
        for file in files or ("x",):
            (runs / name / file).parent.mkdir(parents=True, exist_ok=True)
            (runs / name / file).write_text("")
        for folder, _folders, names in os.walk(runs / name, topdown=False):
            for path in (*(os.path.join(folder, n) for n in names), folder):
                os.utime(path, (now - hours * HOUR,) * 2, follow_symlinks=False)

    def said(ago, text, file="session.jsonl"):
        (tmp_path / file).parent.mkdir(parents=True, exist_ok=True)
        with open(tmp_path / file, "a") as f:
            f.write(json.dumps({"message": {"content": text}, "timestamp": stamp(now - ago * HOUR)}) + "\n")

    def problem(command, transcript="session.jsonl"):
        return hook.problem_with("Bash", {"command": command}, str(project), root=str(project),
                                 transcript=str(tmp_path / transcript) if transcript else "")

    said(2, "begin with run1")  # another one, or just a word
    said(1, f"mkdir {runs}/run1")
    said(1, f"{runs}: old1 old2")
    make("run1", 0.5, "ckpt/1.pt", "log", "eval/log")
    make("old1", 30, "ckpt/1.pt", "log")
    return SimpleNamespace(path=tmp_path, runs=runs, make=make, said=said, problem=problem)


def test_an_agent_may_delete_what_it_made(own):
    runs = own.runs
    for command in (f"rm -rf {runs}/run1", f"rm -r {runs}/run1/", f"rm -rf {runs}/run1/*", "cd ../runs && rm -rf run1",
                    f"find {runs}/run1 -name x -delete", f"rm {runs}/run1/log", f"rm -rf {runs}/run[12]",
                    # never mentioned, but all of run1 is the agent's
                    f"rm -rf {runs}/run1/ckpt", f"rm -rf {runs}/run1/*/log", f"rm -rf {runs}/run1/$NAME",
                    f"rm -rf {runs}/gone", f"rm {runs}/*.pt",  # nothing there
                    f"mv {runs}/run1 {runs}/tmp && rm -rf {runs}/tmp",
                    f"rm -rf {runs}/new && mv {runs}/old1 {runs}/new"):
        assert own.problem(command) is None, command


def test_not_what_it_found(own):
    runs = own.runs
    own.make("run2", 30)
    # by others, after the session began: it knows of one of them from `ls`
    own.make("fresh", 1.5)
    own.make("shared/fresh", 1.5)
    own.said(1, f"{runs}: fresh")
    (runs / "link").symlink_to(runs / "old1")
    for command in (f"rm -rf {runs}/old1", f"rm -r {runs}/fresh", f"rm -rf {runs}/run*", f"rm -rf {runs}/run[12]",
                    f"rm {runs}/old1/log", f"rm {runs}/old1/*", f"for f in {runs}/*/log; do rm $f; done",
                    f"rm -rf {runs}/run1 {runs}/old1", f"find {runs}/old1 -name x -exec rm {{}} +",
                    f"find {runs}/old1/log -delete",
                    f"rm -rf {runs}/link/", f"rm -rf {runs}/link/*",
                    f"rm -rf {runs}/$NAME/ckpt", f"rm -rf {runs}/shared/*/x", f"rm -rf {runs}/shared/$NAME",
                    # what the command itself puts there
                    f"mv {runs}/old1 {runs}/tmp && rm -rf {runs}/tmp",
                    f"cd {runs}; mv old1 a; mv a b; rm -rf b", f"mv -t {runs}/run1 {runs}/old1; rm -rf {runs}/run1",
                    f"mv $X {runs}/tmp; rm -rf {runs}/tmp"):
        assert "the user has to agree first" in (own.problem(command) or ""), command
    assert own.problem(f"rm -rf {runs}/link") is None  # only the link, and that is new


def test_a_link_in_its_own_folder(own):
    """What it points to isn't the agent's."""
    (own.runs / "run1/data").symlink_to(own.runs / "old1")
    for command in ("rm -rf {}/run1/data", "rm -rf {}/run1", "rm {}/run1/data"):
        assert own.problem(command.format(own.runs)) is None, command
    for command in ("rm -rf {}/run1/data/", "rm -rf {}/run1/data/*", "rm -rf {}/run1/data/ckpt",
                    "rm {}/run1/data/log", "rm {}/run1/*/log", "find {}/run1/data/ -delete"):
        assert "the user has to agree first" in (own.problem(command.format(own.runs)) or ""), command


def test_links_in_the_project(own):
    """They may lead out of it, also if only a glob or `..` goes through them."""
    project = own.path / "proj"
    (project / "data").symlink_to(own.runs / "old1")
    (project / "src/ckpt").mkdir(parents=True)
    for command in ("rm -rf */ckpt", "rm -rf d*/", "rm -rf ./$NAME/ckpt", "rm */log", "for d in d*/; do rm -rf $d; done",
                    "for d in *; do rm -rf $d/ckpt; done", "rm -rf data/../old1", "cd data && rm -rf ../old1",
                    "find d*/ -name log -delete", "ls data | xargs -I{} rm -rf d*/{}"):
        assert "the user has to agree first" in (own.problem(command) or ""), command
    for command in ("rm -rf d*", "rm -rf */gone", "rm -rf src/../src", "rm -rf s*/ckpt", "cd data && cd ../src && rm -rf ckpt"):
        assert own.problem(command) is None, command


def test_a_cd_that_may_fail(own):
    """In the project `../runs/old1` is another place than in a folder that isn't there."""
    for command in ("cd gone; rm -rf ../runs/old1", "cd gone && ls; rm -rf ../runs/old1", "cd gone && ls\nrm -rf ../runs/old1",
                    "cd gone; cd ../runs && rm -rf old1", "cd gone && ls && true || rm -rf ../runs/old1",
                    "cd gone || rm -rf ../runs/old1", "cd gone || (exit 1); rm -rf ../runs/old1", "cd gone &&\n(ls); rm -rf ../runs/old1",
                    "ls && cd ../runs; rm -rf ../runs/old1", "cd ../runs || cd ../proj; rm -rf old1"):
        assert "the user has to agree first" in (own.problem(command) or ""), command
    (own.path / "proj/there").mkdir()
    for command in ("cd gone && rm -rf ../runs/old1", "cd gone || exit 1\nrm -rf ../runs/old1", "cd there && ls; rm -rf ../runs/old1",
                    "cd gone || exit 1 && rm -rf ../runs/old1", "cd gone &&\nrm -rf ../runs/old1", "ls && { cd gone && rm -rf ../runs/old1; }",
                    "cd gone && ls; rm -rf ../runs/run1"):
        assert own.problem(command) is None, command
    assert "whole project" in own.problem("mkdir there && cd there; rm -rf *")
    assert own.problem("mkdir there && cd there && rm -rf *") is None


def test_a_variable_that_may_not_be_set(own):
    for command in ("ls gone && R={0}/run1; rm -rf \"$R\"/*", "cd gone && R={0}/run1\nrm -rf $R/ckpt",
                    "R={0}/old1; ls gone && R={0}/run1; rm -rf $R", "R=$(cat r) || R={0}/run1; rm -rf $R",
                    "ls || R={0}/run1 && rm -rf $R/*", "ls gone && R={0}/run1 || rm -rf $R/*"):
        assert own.problem(command.format(own.runs)), command
    for command in ("ls gone && R={0}/run1 && rm -rf $R/ckpt", "cd .. && R={0}/run1; rm -rf $R/ckpt",
                    "ls gone && (R={0}/run1; rm -rf $R/ckpt)", "ls && {{ R={0}/run1; rm -rf $R/ckpt; }}",
                    "mkdir -p a && export R={0}/run1; rm -rf $R/ckpt", "R={0}/run1; ls gone && rm -rf $R/ckpt",
                    "ls gone && R={0}/run1; rm -rf ${{R:?}}/ckpt", "ls gone && R={0}/run1; rm -rf \"${{R:-{0}/run1}}\"/*"):
        assert own.problem(command.format(own.runs)) is None, command
    assert own.problem(f"ls gone && R={own.runs}/run1; rm -rf $R/ckpt").startswith("if $R isn't set, rm -rf /ckpt: that is a home")
    assert "starts with a variable" in own.problem("rm -rf ${R:?}/ckpt")
    # another shell doesn't have it
    for shell in ("bash -c 'rm -rf \"$R\"/*'", "timeout 9 bash <<'EOF'\nrm -rf $R/ckpt\nEOF"):
        assert "starts with a variable" in own.problem(f"R={own.runs}/run1; {shell}"), shell
        assert own.problem(f"export R={own.runs}/run1; {shell}") is None, shell
        assert own.problem(f"R={own.runs}/run1; export R; {shell}") is None, shell
    assert own.problem(f"R={own.runs}/run1; (rm -rf $R/ckpt); eval 'rm -rf $R/ckpt'; bash -c \"rm -rf $R/ckpt\"") is None


def test_globs_and_braces_beside_the_place_for_a_name(own):
    for command in ("ls | xargs -I{{}} rm -rf {}/{{run1,old1}}/{{}}", "ls | xargs -I% rm -rf {}/o*/%",
                    "find . -exec rm -rf {}/old* ';'", "find {}/.* -delete"):
        problem = own.problem(command.format(own.runs)) or ""
        assert "the user has to agree first" in problem or "Write the path out" in problem, command
    assert own.problem(f"ls | xargs -I{{}} rm -rf {own.runs}/run1/{{}}") is None


@pytest.mark.parametrize("command", [
    'for d in {0}/%s*; do R="$d/ckpt"; rm -rf "$R"; done', 'for d in {0}/%s*/; do R=$d; [ -d "$R" ] && rm -rf "$R/ckpt"; done',
    'F=({0}/%s*); rm -rf "${{F[@]}}"', 'F=({0}/gone {0}/%s*); for d in "${{F[@]}}"; do rm -rf "$d/ckpt"; done',
    'for f in {0}/%s*/log; do d=$(dirname "$f"); rm -rf "$d/ckpt"; done',
    'for d in {0}/%s*; do n=$(basename "$d"); rm -rf "{0}/$n"; done',
    'for f in {0}/%s*/log; do R=$f; rm "$R"; done',
    "ssh cluster 'for d in {0}/%s*; do R=$d/ckpt; rm -rf \"$R\"; done'", "ssh cluster 'F=({0}/%s*); rm -rf \"${{F[@]}}\"'",
])
def test_a_glob_in_a_variable(own, command):
    """It stands for what it finds, also if the variable is in quotes later."""
    assert "the user has to agree first" in (own.problem((command % "old").format(own.runs)) or "")
    assert own.problem((command % "run").format(own.runs)) is None
    assert own.problem((command % "gone").format(own.runs)) is None


def test_cd_into_a_glob_in_a_variable(own):
    """Which of the folders it is in isn't known, so it can't be checked."""
    for command in ('for d in {0}/old*/; do cd "$d" && rm -rf *; done', 'for d in {0}/old*/; do D=$d; cd "$D" && rm -rf *; done'):
        assert "the directory it runs in is unknown" in own.problem(command.format(own.runs)), command


@pytest.mark.parametrize("command", ['for d in sub*; do D=$d; rm -rf "$D"/.*/*; done', "rm -rf sub*/.*/*", "rm -rf sub*/x/.?/y*"])
def test_the_parent_folder_behind_another_glob(own, command):
    """`.*` finds `..`, wherever it is in the path."""
    assert "Write the path out literally" in bash(command)
    assert bash("rm -rf sub*/.*") is None  # `rm` itself skips `..` at the end


def test_brackets_in_a_name_in_a_variable(large):
    """x=run[1] is no glob: "$x" is only the folder with that name."""
    folder = large.path / "proj/run[1]"
    (large.path / "proj/old").rename(folder)
    for command in ('D=run[1]; rm -rf "$D"', 'D=run[1]; rm -f "$D"/*.pt', 'D=run[1]; cd "$D" && rm -f *.pt', 'D=(run[1]); rm -rf "${D[0]}"',
                    "rm -rf run[1]"):
        assert "more than 10 GB of the project" in (large.problem(command) or ""), command
    folder.rename(large.path / "proj/run1")
    assert large.problem('D=run[1]; rm -rf "$D"') is None
    assert "more than 10 GB of the project" in large.problem("D=run[1]; rm -rf $D")


def test_a_star_in_quotes_is_no_glob(own):
    """There is no `old*`, and `rm -rf "old*"` doesn't delete old1."""
    for command in ('P="{0}/old*"; rm -rf "$P"', "P='{0}/old*'; rm -rf \"$P\"", 'F=("{0}/old*"); rm -rf "${{F[@]}}"'):
        assert own.problem(command.format(own.runs)) is None, command
    assert "the user has to agree first" in own.problem(f'P="{own.runs}/old*"; rm -rf $P')


@pytest.mark.parametrize("command", ['for d in *; do R=$d; rm -rf "$R"; done', 'F=(*); rm -rf "${F[@]}"', 'F=(./*); rm -rf "${F[@]}"'])
def test_the_whole_project_through_a_variable(command):
    assert "whole project" in bash(command)


def test_one_old_file_is_enough(own):
    old = own.runs / "run1/ckpt/1.pt"
    os.utime(old, (1, 1))
    assert "the user has to agree first" in own.problem(f"rm -rf {own.runs}/run1")


def test_a_folder_in_which_it_edited_everything(own, monkeypatch):
    """Edit replaces the file, so only the folder itself is still old. As it can't
    be made in the past here, all else happens an hour later."""
    monkeypatch.setattr(hook, "CLOCK_MARGIN", -HOUR)
    own.make("skill", -2)
    if subprocess.run(["stat", "-c", "%W", own.runs / "skill"], capture_output=True, text=True).stdout.strip() in ("", "0", "-"):
        pytest.skip("this file system doesn't tell when a folder was made")
    own.said(0, f"cat {own.runs}/skill/x")
    for command in ("rm -rf {}/skill", "rm -rf {}/skill/*", "ssh cluster 'rm -rf {}/skill'"):
        assert "the user has to agree first" in (own.problem(command.format(own.runs)) or ""), command


def test_what_a_subagent_did_is_part_of_the_session(own):
    own.make("run7", 0.5)
    assert own.problem(f"rm -rf {own.runs}/run7")
    own.said(0.6, f"mkdir {own.runs}/run7", "session/subagents/agent-1.jsonl")
    assert own.problem(f"rm -rf {own.runs}/run7") is None


def test_a_mention_has_the_whole_name(own):
    """B, final or m3 are in many a long line before somebody makes such a folder."""
    runs = own.runs
    own.make("B", 1.5)
    for text in (f"{runs}/B2 {runs}/A-B {runs}/B.tar {runs}/.B {runs}/run_B", "plan B/plan C: truns/B, runs2/B",
                 "B is the one that runs longest"):  # not even the folder around runs/ is in there
        own.said(1.9, text)
        assert "the user has to agree first" in (own.problem(f"rm -rf {runs}/B") or ""), text


@pytest.mark.parametrize("text", ["mkdir {0}/B", "cd {1} && mkdir runs/B", "cd {0}; mkdir A B", "train --out {0} --name B", "ls {0}\nA\nB\n",
                                  "saved to runs/B.", "OUT={0}; mkdir \"$OUT/B\""])
def test_forms_of_a_mention(own, text):
    own.make("B", 1.5)
    own.said(1.9, text.format(own.runs, own.path))
    assert own.problem(f"rm -rf {own.runs}/B") is None


def test_only_transcripts_that_can_tell_more_are_read(own, monkeypatch):
    """With its subagents a session can have gigabytes."""
    read, look = [], hook._mentions
    monkeypatch.setattr(hook, "_mentions", lambda line, *tests: read.append(line) or look(line, *tests))
    own.said(0.9, f"ls {own.runs}/run1 {own.runs}/old1 later", "session/subagents/agent-1.jsonl")
    own.said(3, "begin", "session/subagents/agent-2.jsonl")
    own.said(1.5, f"ls {own.runs}/run1 earlier", "session/subagents/agent-2.jsonl")
    assert own.problem(f"rm -rf {own.runs}/run1") is None
    assert any(b"earlier" in line for line in read) and not any(b"later" in line for line in read)
    read.clear()
    assert own.problem(f"rm -rf {own.runs}/gone {own.runs}/gone/") is None and not read
    assert "the user has to agree first" in own.problem(f"rm -rf {own.runs}/gone {own.runs}/old1")


def test_a_mention_below_a_home_folder(own):
    """On another machine the home folder may be in no entry: `~` is used to make
    something there, but refused in a delete."""
    run, deeper = "/home/ubuntu/runs/B", "/home/ubuntu/work/runs/B"
    area = hook.WorkArea(str(own.path), [], str(own.path), str(own.path / "session.jsonl"))
    own.said(1.9, "ssh cluster 'cd ~/runs && mkdir B'")
    first = area.first_mentioned({run, deeper})
    assert first[run] == pytest.approx(time.time() - 1.9 * HOUR, abs=60)
    assert first[deeper] == pytest.approx(time.time(), abs=60)


def test_a_mention_between_chinese_characters():
    assert hook._known("runs/B")[1]("删除runs/B文件夹".encode())  # as Claude Code writes it


def test_a_mention_of_a_partly_known_name(own):
    """Only its known end has to be the end of a name."""
    runs = own.runs
    for name in ("exp_a", "exp_b", "a.ckpt"):
        own.make(name, 1.5)
    own.said(1.9, f"{runs}/my_exp_1 {runs}/a.ckpt2")
    for glob in ("exp_*", "*.ckpt"):
        assert "the user has to agree first" in (own.problem(f"rm -rf {runs}/{glob}") or ""), glob
    own.said(1.8, f"for i in a b; do mkdir {runs}/exp_$i {runs}/$i.ckpt; done")
    for glob in ("exp_*", "exp_?", "*.ckpt"):
        assert own.problem(f"rm -rf {runs}/{glob}") is None, glob


def test_without_a_transcript_nothing_is_its_own(own):
    for transcript in ("", "missing.jsonl"):
        assert own.problem(f"rm -rf {own.runs}/run1", transcript)
        assert own.problem(f"rm -rf {own.runs}/gone", transcript) is None


@pytest.fixture
def large(own):
    """The project of `own` with 12 GB that were there before the session (old/),
    6 GB in a subfolder (deep/), and 12 GB that the agent made (mine/)."""
    project, now = own.path / "proj", time.time()
    for name, hours, size in (("old/a.pt", 30, 6), ("old/b.pt", 30, 6), ("old/log", 30, 0), ("deep/x/y/c.pt", 30, 6),
                              ("mine/ckpt/1.pt", 0.5, 12), ("old1.pt", 30, 6), ("old2.pt", 30, 6)):
        file = project / name
        file.parent.mkdir(parents=True, exist_ok=True)
        with open(file, "w") as f:
            f.truncate(size * 10**9)  # no space is used
        for path in (file, *file.parents):
            if path != project and project in path.parents:
                os.utime(path, (now - hours * HOUR,) * 2)
    own.said(1, "cd proj && mkdir mine")
    (project / "link").symlink_to("old")
    return own


@pytest.mark.parametrize("command", [
    "rm -rf old", "rm -r old/", "rm -rf old/*", "rm -rf ./o*", "rm -rf link/", "bash -c 'rm -rf old'", "cd old && rm *",
    "rm old/*.pt", "rm old?.pt", "rm *",
    # only together
    "rm old/a.pt old/b.pt", "rm old/a.pt; rm -rf old/b.pt", "rm -rf deep\nrm old1.pt",
    'D=(o*); rm -rf "${D[@]}"', 'for d in o*; do R=$d; rm -rf "$R"; done', 'for f in o*/log; do D=$(dirname $f); rm -rf "$D"; done',
    # a variable counts as everything that it could stand for
    "rm -rf old/$NAME", "find old -name $NAME -delete",
    "mv old new && rm -rf new", "mkdir trash; mv old1.pt old2.pt trash/; rm -rf trash",
    "rm -f old/$NAME", "for i in $(seq 9); do rm $i.pt old/$i.pt; done",
    "find old -delete", "find old -exec rm -f {} ';'", "find old -name '*.pt' -delete", "find . -path './old/*.pt' -print -delete",
    "find old -name '*.pt' -fprintf log '%p' -exec ls {} + -delete", "find . -name '*.pt' -mmin +900 -exec rm {} +",
    "find . -maxdepth 1 -name old -exec rm -rf {} +", "find deep old1.pt -name '*.pt' -exec rm $FLAGS {} ';'",
])
def test_more_than_10_gb_in_the_project(large, command):
    problem = large.problem(command) or ""
    assert "more than 10 GB of the project" in problem and "# ask user:" in problem


@pytest.mark.parametrize("command", [
    "rm -rf mine", "rm -rf mine/ckpt/*", "rm -rf mine old1.pt",  # only 6 GB aren't its own
    "rm old/a.pt", "rm -rf deep", "rm -rf old1.pt gone", "rm -rf old1.pt old1.pt", "rm -rf old/$NAME/x",
    "rm *", "rm old/l*", "rm -rf link", "rm -rf *.txt",
    "rm old/l$NAME", "rm mine/ckpt/$NAME", "rm -f deep/$NAME",
    "find deep -delete", "find deep -exec rm -rf {} +", "find . -name a.pt -delete", "find . -name '*.log' -delete",
    "find old -name '*.pt' -newermt 2000-01-01 -name 'a*' -delete", "find . -name $NAME -exec echo {} +",
])
def test_less_than_10_gb_in_the_project(large, command):
    if command == "rm *":  # plain, so all folders stay
        (large.path / "proj/old2.pt").unlink()
    assert large.problem(command) is None


def test_where_more_than_10_gb_may_be_deleted(large, monkeypatch):
    """In temp and allowed directories, also if the project is in one of them."""
    (large.path / "env").write_text(f"TIDIER_SAFETY_ALLOW_DIRS={large.path}\n")
    assert large.problem("rm -rf old") is None
    (large.path / "env").write_text(f"TIDIER_SAFETY_ALLOW_DIRS={large.path}/runs\n")
    assert large.problem("rm -rf old")
    monkeypatch.setattr(hook, "TEMP_DIRS", (f"{large.path}/proj",))
    assert large.problem("rm -rf old") is None


def test_too_much_to_add_up(large, monkeypatch):
    """What can't be measured in time counts as large, unless the agent made it."""
    assert large.problem("rm -rf old/log") is None
    monkeypatch.setattr(hook, "_large", bool)
    assert large.problem("rm -rf old/log") and large.problem("find old -name log -delete")
    assert large.problem("rm -rf mine") is None and large.problem("rm -rf gone") is None


def test_time_to_add_up(large, monkeypatch):
    delete = hook.Unsure("", [], "", [str(large.path / "proj/deep")])
    assert not hook._large([delete])
    monkeypatch.setattr(hook, "LOOK_SECONDS", -1)
    assert hook._large([delete])


def test_more_than_10_gb_with_a_reason(large):
    """The user gets a card, as for everything below such a comment."""
    changes = []
    assert hook.problem_with("Bash", {"command": "# ask user: old runs\nrm -rf old"}, str(large.path / "proj"),
                             changes, str(large.path / "proj")) is None
    assert [(change.kind, change.path, change.reason) for change in changes] == [
        ("delete", f"{large.path}/proj/old", "old runs")]


@pytest.mark.parametrize("actions", ["-exec ls -l {} ';' -delete", "-exec grep -q x {} ';' -exec rm -rf {} ';'",
                                     "-exec echo {} + -exec rm {} +", "-print -exec true ';' -execdir rm -r {} ';'"])
def test_every_action_of_find_counts(own, actions):
    own.make("run2", 30)
    assert "the user has to agree first" in own.problem(f"find {own.runs}/run2 -name '*' {actions}")
    assert own.problem(f"find {own.runs}/run1 -name '*' {actions}") is None


def test_plain_rm_in_the_project_is_free(own):
    old = own.path / "proj/.git/index.lock"
    old.parent.mkdir()
    old.write_text("")
    os.utime(old, (1, 1))
    assert own.problem("rm .git/index.lock *") is None
    assert "agree" in own.problem("rm ../*")


def test_plain_rm_of_a_partly_unknown_path(own):
    """It is judged by its known beginning, as with -r. Without one, or with a
    list from a pipe, nothing is known, and a plain `rm` runs."""
    runs = own.runs
    for command in ("for i in $(seq 0 9); do rm -f {}/%s/ckpt/$i.pt; done", "ls {}/%s/ckpt | xargs -I{{}} rm {}/%s/ckpt/{{}}",
                    "for f in $(ls {}/%s/ckpt); do rm {}/%s/ckpt/$f; done", "cd {}/%s && rm -f ckpt/$NAME", "rm -f {}/%s/$DIR/log"):
        for name, free in (("old1", False), ("run1", True), ("gone", True)):
            problem = own.problem(command.replace("%s", name).format(runs, runs))
            assert problem is None if free else "the user has to agree first" in (problem or ""), (command, name)
    for command in (f"ls {runs}/old1/ckpt/*.pt | xargs rm -f", f"rm -f $(ls {runs}/old1/ckpt/*.pt | head -1)",
                    f"find {runs}/old1 -name '*.pt' | while read f; do rm \"$f\"; done", "rm -f $FILES"):
        assert own.problem(command) is None, command


def test_plain_rm_leaves_the_folder(own):
    """So it doesn't matter how old that is, only what is in it."""
    folder = own.runs / "logs"
    folder.mkdir()
    os.utime(folder, (1, 1))
    for command in ("for f in $(ls {0}); do rm -f {0}/$f; done", "ls {0} | xargs -I{{}} rm -f {0}/{{}}"):
        assert own.problem(command.format(folder)) is None
        assert "the user has to agree first" in own.problem(command.replace("rm -f", "rm -rf").format(folder))


def test_plain_rm_on_another_machine(own):
    """Only what is in a directory that the settings list for it is looked at."""
    runs = own.runs
    for command in ("rm -f {}/old1/ckpt/*.pt", "cd {}/old1 && rm -f log ckpt/*", "rm {}/old1/log", "rm -f {}/run*/log {}/old1/*",
                    "rm -f {}/old1/$NAME", "rm {}/*", "for f in {}/old1/*; do R=$f; rm \"$R\"; done"):
        assert "the user has to agree first" in (own.problem(f"ssh me@cluster '{command.format(runs, runs)}'") or ""), command
    for command in ("rm -f {}/run1/ckpt/*.pt", "cd {}/run1 && rm -f log", "rm {}/gone", "rm -f {}/gone/$NAME"):
        assert own.problem(f"ssh cluster '{command.format(runs)}'") is None, command
    log = own.path / "ssh.log"
    log.write_text("")
    (own.path / "other").mkdir()
    (own.path / "other/x").write_text("")
    os.utime(own.path / "other/x", (1, 1))
    for command in (f"rm -f {own.path}/other/x", "rm -f /tmp/x ~/x $FILES", "cd ~/x && rm -f y", f"ls {runs}/old1/* | xargs rm -f",
                    "rm -f x*/../y"):
        assert own.problem(f"ssh cluster '{command}'") is None, command
        assert own.problem(f"ssh nowhere '{command}'") is None, command
    assert own.problem(f"ssh nowhere 'rm {runs}/old1/log'") is None  # listed for the other one
    assert log.read_text() == ""


def test_the_home_folder_of_another_machine(own):
    for command in ("rm -rf ~/runs/a", "rm -rf $HOME/runs/a", "cd ~/runs && rm -rf a"):
        assert "Write out the home folder of the other machine" in own.problem(f"ssh cluster '{command}'"), command
    assert "home folder" not in own.problem("rm -rf $NAME/a")


@pytest.mark.parametrize("ssh", ["ssh cluster", "timeout 9 ssh -p 22 -o X=y me@cluster", "ssh -t cluster --"])
def test_the_same_on_another_machine(own, ssh):
    assert own.problem(f"{ssh} 'rm -rf {own.runs}/run1 {own.runs}/gone'") is None
    assert "it is on another machine" in own.problem(f"{ssh} 'cd {own.runs} && rm -rf run1 old1'")
    log = (own.path / "ssh.log").read_text()
    assert log.startswith("-o BatchMode=yes -o ConnectTimeout=10 ")
    assert ("-p 22 -o X=y me@cluster sh -c " in log) == ("me@" in ssh)


@pytest.mark.parametrize("command", [
    "ssh nowhere 'rm -rf {}'",                                # can't be reached
    "for h in cluster nowhere; do ssh $h 'rm -rf {}'; done",  # more than one
    "ssh cluster 'ssh inner rm -rf {}'", "docker exec c rm -rf {}",
    "ssh cluster 'mv $X {0}; rm -rf {0}'", "ssh nowhere 'mv $X {0}; rm -rf {0}'",
])
def test_where_it_cannot_look_the_user_decides(own, command):
    assert "the user has to agree first" in own.problem(command.format(f"{own.runs}/run1"))


def test_reset_only_needs_consent_if_work_gets_lost(own):
    repo = own.path / "proj"

    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@localhost", *args], cwd=repo, check=True, capture_output=True)
    git("init", "-q")
    for name in ("a", "b"):
        (repo / name).write_text("")
        git("add", ".")
        git("commit", "-qm", name)
    (repo / "untracked").write_text("")
    free = ["git reset --hard", "git reset -q --hard HEAD", "git checkout .", "git restore .",
            f"ssh cluster 'cd {repo} && git reset --hard'"]
    for command in free:
        assert own.problem(command) is None, command
    for command in ("git reset --hard HEAD~1", "git reset --hard $BASE", "git clean -fd", "ssh cluster 'cd x; git reset --hard'"):
        assert "# ask user: <reason>" in own.problem(command), command
    (repo / "a").write_text("changed")
    for command in free:
        assert "uncommitted changes" in own.problem(command), command
    assert own.problem("git checkout -- a") is None


# ---- which reason belongs to what ----

def reasons(command):
    """{reason: [places]}"""
    asked, found = [], {}
    assert hook.problem_with("Bash", {"command": command}, ROOT, asked) is None
    for change in asked:
        found.setdefault(change.reason, []).append(change.path.replace(ROOT + "/", ""))
    return found


@pytest.mark.parametrize("command, found", [
    ("# ask user: old\nrm a\nrm b\n# ask user: copies\nssh x 'rm /h/c'", {"old": ["a", "b"], "copies": ["/h/c"]}),
    # only what comes after it
    ("rm -rf a\n# ask user: old\nrm b", {"old": ["b"]}),
    ("rm a  # ask user: old\nrm b  # Ask the user： copies", {"old": ["a"], "copies": ["b"]}),
    # longer ones
    ("# ask user: old,\n#   3 GB\n# ------\nrm a\n# not for the user\nrm b", {"old,\n3 GB": ["a", "b"]}),
    ("# ask user: old\n# ask user: copies\nrm a", {"old\ncopies": ["a"]}),
    ("# ask user:\n# old\nrm a", {"old": ["a"]}),
    # in commands inside commands
    ("ssh x bash <<'EOF'\n# ask user: old\nrm -rf /h/a\nEOF", {"old": ["/h/a"]}),
    ("# ask user: old\nif true; then (sudo rm a); fi", {"old": ["a"]}),
    # what it does isn't known, but it doesn't run without the user
    ("# ask user: old\npython3 clean.py", {"old": [""], "": [""]}),
    ("# ask user: old\nmv a b", {"old": [""], "": [""]}),
    ("# ask user: old\necho hi", {"old": [""]}),
    ("# ask user: old\nrm a\n# ask user: more\npython3 clean.py", {"old": ["a"], "more": [""], "": [""]}),
    ("python3 - <<'EOF'\n# ask user: old\nshutil.rmtree('a')\nEOF", {"old": [""], "": [""]}),
    ("timeout 9 python3 -c \"\n# ask user: old\nshutil.rmtree('a')\"", {"old": [""], "": [""]}),
    # only text
    ("cat > clean.sh <<'EOF'\n# ask user: old\nrm -rf /x/y\nEOF", {}),
    ("check() { bash hook.sh \"$1\"; }; check '# ask user: old\nrm -rf /x/y'", {}),
    ("python3 check.py '' '# ask user: old\nrm -rf /x/y'", {}),
    ("echo '# ask user: old'; rm -rf a", {}),
    ("# asks user: old\nrm -rf a", {}),
])
def test_what_belongs_to_a_reason(command, found):
    assert reasons(command) == found


@pytest.mark.parametrize("command, reason", [
    ("rm -rf ~", "this project is inside it"),
    ("rm -rf .", "whole project"),
    ("rm -rf .git", "repository's history"),
    ("rm -rf .claude/worktrees/a", "git worktree remove"),
    ("rm -rf /tmp/*", "scratchpad"),
    ("rm -rf /data", "top-level folder"),
    ("rm -rf /data/sets", "whole directory"),
    ("rm -rf ~/runs", "whole directory"),
    ("rm -rf ~/runs/*", "whole directory"),
    ('rm -rf ~/runs/"$NAME"', "whole directory"),  # NAME may be empty
    ("ssh cluster 'rm -rf /scratch/me'", "whole directory"),
    ("ssh cluster 'rm -rf /scratch/me/a /home/me'", "home or top-level folder"),
    ("ssh cluster 'rm -rf /scratch'", "home or top-level folder"),
    ("rm -rf ~/runs/a; git push --force", "forced git push"),
    ("rm $FILES", "write the path out literally"),
    ("cat list | xargs rm", "from a pipe"),
    ("rm -rf 'oops", "can't be parsed"),
    ("python3 'oops", "can't be parsed"),
])
def test_a_reason_does_not_lift_every_block(listed, command, reason):
    listed("~/runs, cluster:/scratch/me", "/data/sets")
    problem = check("Bash", f"# ask user: old\n{command}")[0]
    assert reason in problem.replace("Write the path", "write the path")


@pytest.mark.parametrize("command", ["# ask user:\nrm -rf build", "# ask user: \nmake", "make # ask user:"])
def test_the_reason_must_not_be_empty(command):
    assert "write the reason" in bash(command)


@pytest.fixture
def tidier(listed, monkeypatch, capsys):
    """Runs the hook for a call that the user has to confirm, against a stand-in
    for Tidier that gives these answers. None: it stops without answering,
    a number: it does so after that many seconds."""
    received = []

    def run(*answers, arguments=None, call=("Bash", {"command": "# ask user: old\nrm -rf ~/runs/a"}), stdin=None):
        """`arguments`: with "URL" for its address."""
        answers = list(answers)

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                received.append((self.path, self.headers, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                answer = answers.pop(0)
                if answer is None or isinstance(answer, float):
                    threading.Event().wait(answer or 0)
                    return
                self.send_response(answer[0])
                self.end_headers()
                self.wfile.write(answer[1].encode())

            def log_message(self, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
            url = f"http://localhost:{server.server_port}/api/hooks/agent-outside-change"
            arguments = ["--ask", "URL"] if arguments is None else arguments
            monkeypatch.setattr(sys, "argv", ["hook", *(url if a == "URL" else a for a in arguments)])
            payload = json.dumps({"tool_name": call[0], "tool_input": call[1], "cwd": ROOT, "tool_use_id": "t1"})
            monkeypatch.setattr(sys, "stdin", io.StringIO(payload if stdin is None else stdin))
            code = hook.main()
            server.shutdown()
        run.printed, stderr = capsys.readouterr()
        return code, stderr

    monkeypatch.setattr(hook, "RECONNECTS", 2)
    monkeypatch.setattr(hook.time, "sleep", lambda seconds: None)
    run.received = received
    return run


def test_the_call_runs_if_the_user_allows_it(tidier, monkeypatch):
    monkeypatch.setenv("TMUX_PANE", "%7")
    monkeypatch.setenv("TIDIER_HOOK_NONCE", "n1")
    assert tidier((200, '{"allow": true}')) == (0, "")
    [(path, headers, body)] = tidier.received
    assert path == "/api/hooks/agent-outside-change"
    assert (headers["X-Tmux-Pane"], headers["X-Hook-Nonce"]) == ("%7", "n1")
    assert body == {"tool_name": "Bash", "tool_input": {"command": "# ask user: old\nrm -rf ~/runs/a"},
                    "cwd": ROOT, "tool_use_id": "t1",
                    "changes": [["delete", "/home/u/runs/a", "", "old"]]}


def test_waiting_goes_on_after_a_restart_of_tidier(tidier):
    assert tidier(None, (200, '{"allow": true}')) == (0, "")
    assert len(tidier.received) == 2


def test_the_hook_ends_before_claude_code_cuts_it_off(tidier, monkeypatch):
    """Claude Code runs the call when a hook takes longer than its entry allows."""
    waits = []

    class Connection(http.client.HTTPConnection):
        def __init__(self, *args, timeout):
            waits.append(timeout)
            super().__init__(*args, timeout=timeout)

    monkeypatch.setattr(http.client, "HTTPConnection", Connection)
    monkeypatch.setattr(hook, "WAIT_SECONDS", 0.3)
    code, stderr = tidier(0.1, 1.0)
    assert code == 2 and "hasn't answered" in stderr
    assert 0.3 >= waits[0] > waits[1] + 0.09  # the second only gets what is left


@pytest.mark.parametrize("answers, reason", [
    ([(200, '{"allow": false, "reason": "The user said no."}')], "The user said no."),
    ([None, None], "can't be reached"),
    ([(403, '{"detail": "Hook nonce mismatch"}')], "HTTP 403"),
    ([(500, "Internal Server Error")], "HTTP 500"),
    ([(200, "{}")], "couldn't ask"),
    ([(200, "[]")], "couldn't ask"),
    ([(200, "")], "couldn't ask"),
    ([(200, '{"allow": "true", "reason": "Not true."}')], "Not true."),
])
def test_anything_but_an_allow_blocks_the_call(tidier, answers, reason):
    code, stderr = tidier(*answers)
    assert code == 2 and stderr.startswith("BLOCKED: ") and reason in stderr


@pytest.mark.parametrize("arguments, reason", [
    ([], "older hooks"),
    (["--ask"], "couldn't ask"),
    (["--ask", "http://localhost:1/"], "can't be reached"),
])
def test_blocked_if_it_cannot_ask(tidier, arguments, reason):
    code, stderr = tidier(arguments=arguments)
    assert code == 2 and reason in stderr


def test_the_user_is_not_asked_about_a_blocked_call(tidier):
    code, stderr = tidier(call=("Bash", {"command": "# ask user: old\nrm -rf ~/runs/a ~"}))
    assert code == 2 and "this project is inside it" in stderr
    assert tidier.received == []


# ---- the card before each step, --approve ----

def decided(decision, **more):
    """The reply of Tidier, which is also what Claude Code takes."""
    return 200, json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": decision, "permissionDecisionReason": "", **more}})


@pytest.fixture
def approve(tidier):
    def run(*answers, call=("Edit", {"file_path": "/x"}), **more):
        return tidier(*answers, arguments=["--approve", "URL", "AskUserQuestion", "Read"], call=call, **more)
    run.received = tidier.received
    run.printed = lambda: tidier.printed
    return run


def test_a_step_runs_once_the_user_allows_it(approve, monkeypatch):
    monkeypatch.setenv("TMUX_PANE", "%7")
    allowed = decided("allow")
    assert approve(None, allowed) == (0, "")  # Tidier restarts meanwhile
    assert json.loads(approve.printed()) == json.loads(allowed[1])  # more than "no objection"
    assert len(approve.received) == 2
    _path, headers, body = approve.received[-1]
    assert headers["X-Tmux-Pane"] == "%7"
    assert body == {"tool_name": "Edit", "tool_input": {"file_path": "/x"}, "cwd": ROOT, "tool_use_id": "t1"}


def test_the_agent_reads_why_the_user_said_no(approve):
    denied = decided("deny", permissionDecisionReason="Not today")
    assert approve(denied) == (0, "")
    assert json.loads(approve.printed()) == json.loads(denied[1])


@pytest.mark.parametrize("reason", [None, ["Not today"]])
def test_claude_code_understands_every_no(approve, reason):
    """It drops a reply with a field of the wrong type and runs the call."""
    assert approve(decided("deny", permissionDecisionReason=reason)) == (0, "")
    said = json.loads(approve.printed())["hookSpecificOutput"]
    assert said["permissionDecision"] == "deny" and isinstance(said["permissionDecisionReason"], str)


@pytest.mark.parametrize("answers, reason", [
    ([decided("ask")], "couldn't ask"),
    ([(200, "{}")], "doesn't know this session"),
    ([(200, "[]")], "couldn't ask"),
    ([(200, "")], "couldn't ask"),
    ([(500, "Internal Server Error")], "HTTP 500"),
    ([None] * hook.RECONNECTS, "can't be reached"),
])
def test_a_step_does_not_run_without_an_allow(approve, monkeypatch, answers, reason):
    monkeypatch.setattr(hook, "RECONNECTS", len(answers))
    code, stderr = approve(*answers)
    assert code == 2 and stderr.startswith("BLOCKED: ") and reason in stderr
    assert approve.printed() == ""


@pytest.mark.parametrize("stdin", ["", "[]", "{}"])
def test_a_step_that_cannot_be_read_does_not_run(approve, stdin):
    code, stderr = approve(stdin=stdin)
    assert code == 2 and "couldn't ask" in stderr


def test_steps_without_a_card(approve):
    for tool in ("Read", "AskUserQuestion"):  # the http hook alone takes care of the question
        assert approve(call=(tool, {})) == (0, "")
    assert approve.received == [] and approve.printed() == ""


def test_a_restart_with_a_build_of_the_page_is_not_too_long():
    assert 180 < hook.RECONNECTS < 600


def test_each_restart_gets_that_long(approve, monkeypatch):
    """The user can take hours to answer, and Tidier restarts more than once meanwhile."""
    monkeypatch.setattr(hook.time, "monotonic", itertools.count(0, 10).__next__)  # each connection held for 10 s
    assert approve(*[None] * 5, decided("allow")) == (0, "")


# ---- the contract with Claude Code ----

def _run(payload, *argv):
    stdin = payload if isinstance(payload, str) else json.dumps(payload)
    return subprocess.run(argv or [HOOK], input=stdin, capture_output=True, text=True, timeout=30)


def test_block_is_exit_code_2_with_the_reason_on_stderr():
    """A JSON "deny" that fails Claude Code's schema is dropped and the call
    runs; exit code 2 has no schema."""
    done = _run({"tool_name": "Bash", "tool_input": {"command": "rm -rf ~"}, "cwd": ROOT})
    assert done.returncode == 2
    assert done.stderr.startswith("BLOCKED: rm -rf /home/u: ")


def test_the_transcript_comes_with_the_call(own):
    call = {"tool_name": "Bash", "tool_input": {"command": f"rm -rf {own.runs}/run1"}, "cwd": ROOT}
    env = {**os.environ, "CLAUDE_PROJECT_DIR": ROOT, "TMPDIR": ""}
    script = f"import runpy, sys; sys.argv = [{HOOK!r}]; import os; os.chdir('/'); runpy.run_path({HOOK!r}, run_name='__main__')"
    for transcript, code in ((own.path / "session.jsonl", 0), (own.path / "missing.jsonl", 2)):
        payload = json.dumps({**call, "transcript_path": str(transcript)})
        assert subprocess.run([sys.executable, "-c", script], input=payload, text=True, env=env, capture_output=True).returncode == code


def test_everything_else_is_silent():
    for payload in ({"tool_name": "Bash", "tool_input": {"command": "ls"}, "cwd": ROOT},
                    {"tool_name": "Read", "tool_input": {"file_path": "/etc/hosts"}, "cwd": ROOT},
                    {}, "not json"):
        done = _run(payload)
        assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


def test_needs_nothing_but_the_standard_library():
    """It runs on the agent's python3, not in Tidier's venv."""
    payload = {"tool_name": "Bash", "tool_input": {"command": "rm -rf /"}, "cwd": ROOT}
    assert _run(payload, sys.executable, "-I", "-S", HOOK).returncode == 2
