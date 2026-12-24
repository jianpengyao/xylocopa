"""The Git page's requests against a real repository with a remote."""

import subprocess

import pytest

import main
from git_manager import GitManager
from models import Project


@pytest.fixture()
def git(db_session, tmp_path, monkeypatch):
    """Runs git in the project "app": branch main, pushed, and a branch "other"."""
    monkeypatch.setattr(main.app.state, "git_manager", GitManager(), raising=False)
    path = tmp_path / "app"

    def run(*args, cwd=path):
        done = subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.com", *args],
                              cwd=cwd, capture_output=True, text=True)
        return done.stdout.strip()

    def commit(text, name="file.txt"):
        (path / name).write_text(text)
        run("add", name)
        run("commit", "-m", text)

    run.commit, run.path = commit, path
    run("init", "-q", "--bare", "remote", cwd=tmp_path)
    run("init", "-q", "-b", "main", "app", cwd=tmp_path)
    run("remote", "add", "origin", str(tmp_path / "remote"))
    commit("first")
    run("push", "-qu", "origin", "main")
    run("branch", "other")
    db_session.add(Project(name="app", display_name="App", path=str(path)))
    db_session.commit()
    return run


def _on_other(git, text, name):
    git("checkout", "-q", "other")
    git.commit(text, name)
    git("checkout", "-q", "main")


@pytest.mark.anyio
async def test_what_the_page_shows(client, git):
    git.commit("second")
    (git.path / "new file.txt").write_text("x")
    log = (await client.get("/api/git/app/log?limit=1")).json()
    assert [c["message"] for c in log] == ["second"]
    status = (await client.get("/api/git/app/status")).json()
    assert (status["repo"], status["branch"], status["ahead"], len(status["untracked"])) == (True, "main", 1, 1)
    branches = (await client.get("/api/git/app/branches")).json()
    assert {"main", "other"} <= {b["name"] for b in branches}
    assert len((await client.get("/api/git/app/worktrees")).json()) == 1


@pytest.mark.anyio
async def test_a_project_without_git_says_so(client, db_session, git, tmp_path):
    """It said "Nothing to commit on unknown"."""
    (tmp_path / "notes").mkdir()
    db_session.add(Project(name="notes", display_name="Notes", path=str(tmp_path / "notes")))
    db_session.commit()
    status = (await client.get("/api/git/notes/status")).json()
    assert (status["repo"], status["branch"]) == (False, "")


@pytest.mark.anyio
async def test_no_branch_checked_out(client, git):
    git("checkout", "-q", "--detach")
    status = (await client.get("/api/git/app/status")).json()
    assert (status["repo"], status["branch"], status["clean"]) == (True, "", True)


@pytest.mark.anyio
async def test_no_status_is_not_nothing_to_commit(client, git):
    (git.path / ".git" / "index").write_text("broken")
    resp = await client.get("/api/git/app/status")
    assert resp.status_code == 409 and "index file" in resp.json()["detail"]
    assert not resp.json()["detail"].startswith("ERROR")


@pytest.mark.anyio
async def test_push(client, git, tmp_path):
    git.commit("second")
    assert (await client.post("/api/git/app/push")).status_code == 200
    assert git("rev-parse", "main") == git("rev-parse", "main", cwd=tmp_path / "remote")

    # Somebody else has pushed meanwhile
    git("commit", "--amend", "-m", "second, changed")
    resp = await client.post("/api/git/app/push")
    assert resp.status_code == 409 and "rejected" in resp.json()["detail"]


@pytest.mark.anyio
async def test_checkout(client, git):
    assert (await client.post("/api/git/app/checkout/other")).status_code == 200
    assert git("branch", "--show-current") == "other"
    assert (await client.post("/api/git/app/checkout/feature/none")).status_code == 409
    assert git("branch", "--show-current") == "other"


@pytest.mark.anyio
async def test_merge(client, git):
    _on_other(git, "theirs", "other.txt")
    git.commit("ours")
    assert (await client.post("/api/git/app/merge/other")).json()["success"]
    assert (git.path / "other.txt").read_text() == "theirs"
    assert git("status", "--porcelain") == ""


@pytest.mark.anyio
async def test_a_conflict_is_no_success_and_leaves_nothing_behind(client, git):
    """git writes conflicts to stdout: the answer was a success, with half a merge in the project."""
    _on_other(git, "theirs", "file.txt")
    git.commit("ours")
    resp = await client.post("/api/git/app/merge/other")
    assert resp.status_code == 409 and "conflict" in resp.json()["detail"]["error"].lower()
    assert (git.path / "file.txt").read_text() == "ours"
    assert git("status", "--porcelain") == ""


@pytest.mark.anyio
async def test_a_merge_somebody_works_on_is_left_alone(client, git):
    _on_other(git, "theirs", "file.txt")
    git.commit("ours")
    git("merge", "other")
    (git.path / "file.txt").write_text("both, joined with care")
    resp = await client.post("/api/git/app/merge/other")
    assert resp.status_code == 409 and "not finished" in resp.json()["detail"]["error"]
    assert (git.path / "file.txt").read_text() == "both, joined with care"
