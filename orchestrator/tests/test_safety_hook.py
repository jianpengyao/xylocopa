"""PreToolUse safety hook (hooks/pretooluse-safety.py): which commands and edits
it blocks, and that a block reaches Claude Code as exit code 2.

No command in these tables is ever executed: the hook only reads them.
"""

import http.client
import importlib.util
import io
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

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
    "find . -name '*.pyc' -delete", "find /tmp/x -delete",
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


# ---- directories in which the user confirms each change ----

@pytest.fixture
def listed(tmp_path):
    def write(ask, allow=""):
        (tmp_path / "dot-env").write_text(f"XY_SAFETY_ALLOW_DIRS={allow}\nXY_SAFETY_ASK_DIRS={ask}\n")
    write("~/runs, cluster:/scratch/me")
    return write


def check(tool, value, cwd=ROOT):
    """(why it is blocked, what the user has to confirm)"""
    asked = []
    problem = hook.problem_with(tool, {"command": value, "file_path": value}, cwd, asked)
    return problem, [f"{c.kind} {c.host}:{c.path}" if c.host else f"{c.kind} {c.path}" for c in asked]


@pytest.mark.parametrize("tool, value, asked", [
    ("Edit", "/home/u/runs/a/x.py", ["edit /home/u/runs/a/x.py"]),
    ("Write", "../runs/new.md", ["edit /home/u/runs/new.md"]),
    # nothing to confirm
    ("Edit", "src/a.py", []), ("Edit", "/tmp/a.py", []), ("Bash", "rm -rf build", []), ("Bash", "ls ~/runs", []),
    ("Bash", "ssh cluster 'rm -rf /tmp/job'", []),
])
def test_the_user_is_asked(listed, tool, value, asked):
    assert check(tool, value) == (None, asked)


@pytest.mark.parametrize("ask, allow, path, asked", [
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
def test_the_innermost_directory_decides(listed, ask, allow, path, asked):
    listed(ask, allow)
    assert check("Edit", path) == (None, [f"edit {path}"] if asked else [])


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


def _transcript(tmp_path):
    """Of a session that began just now."""
    time.sleep(0.05)
    now = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    lines = [{"type": "mode"}, {"type": "user", "timestamp": now}, {"type": "user", "timestamp": "2099-01-01T00:00:00.000Z"}]
    (tmp_path / "session.jsonl").write_text("\n".join(json.dumps(line, separators=(",", ":")) for line in lines))
    time.sleep(0.05)
    return str(tmp_path / "session.jsonl")


def test_a_plain_rm_is_for_files_newer_than_the_session(tmp_path, monkeypatch):
    monkeypatch.setattr(hook, "TEMP_DIRS", ())  # tmp_path is a place like any other
    project, runs = tmp_path / "proj", tmp_path / "runs"
    for folder in (project, runs):
        folder.mkdir()
        (folder / "old.pt").touch()
    transcript = _transcript(tmp_path)
    (runs / "new.pt").touch()
    os.utime(runs / "new.pt", (1, 1))  # as if from an archive

    def problem(command, transcript=transcript):
        return hook.problem_with("Bash", {"command": command}, str(project), root=str(project), transcript=transcript)

    for command in ("rm ../runs/old.pt", f"rm -f {runs}/*.pt", "cd ../runs && rm new.pt old.pt",
                    "for f in ../runs/*; do rm $f; done"):
        assert "it was there before this session. The user has to agree first." in problem(command), command
    for command in ("rm ../runs/new.pt", "rm old.pt", "rm ../runs/gone.pt", "rm $UNSET", "rm ../runs/$UNSET",
                    f"ssh host 'rm {runs}/old.pt'", "ls -d ../runs/* | xargs rm"):
        assert problem(command) is None, command
    assert problem("rm ../runs/old.pt", transcript="") is None  # can't be told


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
    # only text
    ("cat > clean.sh <<'EOF'\n# ask user: old\nrm -rf /x/y\nEOF", {}),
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
def xylocopa(listed, monkeypatch, capsys):
    """Runs the hook for a call that the user has to confirm, against a stand-in
    for Xylocopa that gives these answers. None: it stops without answering,
    a number: it does so after that many seconds."""
    received = []

    def run(*answers, arguments=None, call=("Bash", {"command": "# ask user: old\nrm -rf ~/runs/a"})):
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
            monkeypatch.setattr(sys, "argv", ["hook", *(["--ask", url] if arguments is None else arguments)])
            payload = json.dumps({"tool_name": call[0], "tool_input": call[1], "cwd": ROOT, "tool_use_id": "t1"})
            monkeypatch.setattr(sys, "stdin", io.StringIO(payload))
            code = hook.main()
            server.shutdown()
        return code, capsys.readouterr().err

    monkeypatch.setattr(hook, "RECONNECTS", 2)
    monkeypatch.setattr(hook.time, "sleep", lambda seconds: None)
    run.received = received
    return run


def test_the_call_runs_if_the_user_allows_it(xylocopa, monkeypatch):
    monkeypatch.setenv("TMUX_PANE", "%7")
    monkeypatch.setenv("XY_HOOK_NONCE", "n1")
    assert xylocopa((200, '{"allow": true}')) == (0, "")
    [(path, headers, body)] = xylocopa.received
    assert path == "/api/hooks/agent-outside-change"
    assert (headers["X-Tmux-Pane"], headers["X-Xy-Hook-Nonce"]) == ("%7", "n1")
    assert body == {"tool_name": "Bash", "tool_input": {"command": "# ask user: old\nrm -rf ~/runs/a"},
                    "cwd": ROOT, "tool_use_id": "t1",
                    "changes": [["delete", "/home/u/runs/a", "/home/u/runs", "", "old"]]}


def test_waiting_goes_on_after_a_restart_of_xylocopa(xylocopa):
    assert xylocopa(None, (200, '{"allow": true}')) == (0, "")
    assert len(xylocopa.received) == 2


def test_the_hook_ends_before_claude_code_cuts_it_off(xylocopa, monkeypatch):
    """Claude Code runs the call when a hook takes longer than its entry allows."""
    waits = []

    class Connection(http.client.HTTPConnection):
        def __init__(self, *args, timeout):
            waits.append(timeout)
            super().__init__(*args, timeout=timeout)

    monkeypatch.setattr(http.client, "HTTPConnection", Connection)
    monkeypatch.setattr(hook, "WAIT_SECONDS", 0.3)
    code, stderr = xylocopa(0.1, 1.0)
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
def test_anything_but_an_allow_blocks_the_call(xylocopa, answers, reason):
    code, stderr = xylocopa(*answers)
    assert code == 2 and stderr.startswith("BLOCKED: ") and reason in stderr


@pytest.mark.parametrize("arguments, reason", [
    ([], "older hooks"),
    (["--ask"], "couldn't ask"),
    (["--ask", "http://localhost:1/"], "can't be reached"),
])
def test_blocked_if_it_cannot_ask(xylocopa, arguments, reason):
    code, stderr = xylocopa(arguments=arguments)
    assert code == 2 and reason in stderr


def test_the_user_is_not_asked_about_a_blocked_call(xylocopa):
    code, stderr = xylocopa(call=("Bash", {"command": "# ask user: old\nrm -rf ~/runs/a ~"}))
    assert code == 2 and "this project is inside it" in stderr
    assert xylocopa.received == []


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


def test_the_transcript_tells_when_the_session_began(tmp_path):
    payload = {"tool_name": "Bash", "tool_input": {"command": "rm /usr/bin/env"}, "cwd": ROOT}
    assert _run(payload).returncode == 0
    done = _run({**payload, "transcript_path": _transcript(tmp_path)})
    assert done.returncode == 2 and "before this session" in done.stderr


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
