"""tools/git-hooks/pre-push: no secret of this installation gets published."""

import json
import os
import sqlite3
import subprocess

import pytest

HOOK = os.path.join(os.path.dirname(__file__), "..", "..", "tools", "git-hooks", "pre-push")
# Put together here, so that this file itself can be pushed.
SECRET = "Zq8" + "vT2mKx7RbN4wLc9Y"
GITHUB = "gh" + "p_" + "aB3dE5fG7hJ9kL1mN3pQ5rS7tU9vW1xY3zA5"
HOST = "box.tail" + "9876.ts.net"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for name in [name for name in os.environ if name.startswith("GIT_")]:
        monkeypatch.delenv(name)
    for name in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{name}_NAME", "t")
        monkeypatch.setenv(f"GIT_{name}_EMAIL", "t@localhost")
    monkeypatch.setenv("HOME", str(tmp_path / "somebody"))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    work = tmp_path / "work"
    subprocess.run(["git", "init", "-q", "--bare", str(tmp_path / "remote")], check=True)
    subprocess.run(["git", "init", "-q", "-b", "master", str(work)], check=True)
    git(work, "remote", "add", "origin", str(tmp_path / "remote"))
    os.symlink(os.path.abspath(HOOK), work / ".git" / "hooks" / "pre-push")
    (work / ".gitignore").write_text(".env\ndata/\ncerts/\n")
    (work / ".env").write_text(f"PORT=8440\nMY_API_KEY={SECRET}\nVAPID_PUBLIC_KEY=BPublicValue0123456789\n"
                               f"TIDIER_REMOTE_MCP_PUBLIC_HOST={HOST}\n")
    commit(work, "start", readme="hello")
    assert push(work)[0] == 0
    return work


def git(work, *arguments):
    return subprocess.run(["git", "-C", str(work), *arguments], check=True, capture_output=True, text=True).stdout


def commit(work, message, **files):
    for name, text in files.items():
        (work / name).write_text(text)
    git(work, "add", "-A")
    git(work, "commit", "-q", "--allow-empty", "-m", message)


def push(work, *arguments):
    done = subprocess.run(["git", "-C", str(work), "push", "-q", *(arguments or ("origin", "master"))], capture_output=True, text=True)
    return done.returncode, done.stderr


def test_ordinary_work_gets_through(repo):
    commit(repo, "sample keys are fine", a=f'key = "gh{"p_" + "x" * 36}"\nBPublicValue0123456789 /home/user/x\n')
    assert push(repo) == (0, "")


@pytest.mark.parametrize("text, what", [
    (f"key = {SECRET}", "MY_API_KEY from .env"),
    (f"x{GITHUB} {GITHUB}", "what looks like a GitHub token"),
    (f"https://{HOST}/mcp", "the public host name"),
    ("cd ~somebody", None),
])
def test_what_stops_a_push(repo, text, what):
    commit(repo, "more", notes=text)
    code, said = push(repo)
    if what is None:
        assert code == 0
        return
    assert code != 0 and what in said and "notes (" in said
    assert SECRET not in said and GITHUB not in said and HOST not in said


def test_home_folder(repo, tmp_path):
    commit(repo, "path", notes=f"see {tmp_path}/somebody/x")
    assert "the path of your home folder" in push(repo)[1]


def test_what_is_no_secret(repo, tmp_path):
    (repo / ".env").write_text("CLAUDE_CREDENTIALS_PATH=~/.claude/.credentials.json\n")
    commit(repo, "no secrets", notes=f"~/.claude/.credentials.json {tmp_path}/somebody-else/x", **{"odd\u2028name\f": "x"})
    assert push(repo) == (0, "")


@pytest.mark.parametrize("source", [":/add this", "HEAD@{0 seconds ago}"])
def test_a_source_with_blanks_is_checked(repo, source):
    commit(repo, "add this", notes=SECRET)
    assert "MY_API_KEY from .env" in push(repo, "origin", f"{source}:refs/heads/x")[1]


def test_a_later_commit_doesnt_hide_it(repo):
    commit(repo, "oops", notes=SECRET)
    commit(repo, "remove it", notes="nothing")
    assert "MY_API_KEY from .env: notes (" in push(repo)[1]


def test_messages_count_too(repo):
    commit(repo, f"use {SECRET}")
    assert "the message of commit" in push(repo)[1]
    git(repo, "reset", "-q", "--hard", "origin/master")
    git(repo, "tag", "-a", "v1", "-m", f"with {SECRET}")
    assert "the message of tag" in push(repo, "origin", "v1")[1]


def test_files_that_never_belong_there(repo):
    commit(repo, "db", **{"copy.db": "x", ".env.example": "MY_API_KEY=\n"})
    said = push(repo)[1]
    assert "a file that must stay here: copy.db (" in said and "example" not in said


def test_only_what_is_new_counts(repo):
    commit(repo, "published long ago", notes=SECRET)
    assert push(repo, "--no-verify", "origin", "master")[0] == 0
    commit(repo, "next", other="fine")
    assert push(repo) == (0, "")
    # Deleting something from the remote isn't held up, and another remote hasn't got it yet.
    assert push(repo, "origin", "master:refs/heads/x")[0] == 0 and push(repo, "origin", ":refs/heads/x")[0] == 0
    subprocess.run(["git", "init", "-q", "--bare", str(repo / ".." / "second")], check=True)
    assert "MY_API_KEY" in push(repo, str(repo / ".." / "second"), "master")[1]


def test_secrets_in_data(repo):
    (repo / "data" / "dropbox").mkdir(parents=True)
    (repo / "data" / "dropbox" / "token.json").write_text(json.dumps({"refresh_token": "r" + SECRET * 2, "email": "a@b"}))
    with sqlite3.connect(repo / "data" / "orchestrator.db") as db:
        db.execute("CREATE TABLE system_config (key TEXT, value TEXT)")
        db.execute("INSERT INTO system_config VALUES ('jwt_secret', ?)", ("j" + SECRET[::-1],))
    commit(repo, "both", notes="r" + SECRET * 2, more="j" + SECRET[::-1])
    said = push(repo)[1]
    assert "refresh_token from data/dropbox/token.json: notes" in said and "jwt_secret from the database: more" in said


def test_from_a_worktree(repo, tmp_path):
    git(repo, "worktree", "add", "-q", "-b", "side", str(tmp_path / "side"))
    commit(tmp_path / "side", "oops", notes=SECRET)
    assert "MY_API_KEY from .env" in push(tmp_path / "side", "origin", "side")[1]
