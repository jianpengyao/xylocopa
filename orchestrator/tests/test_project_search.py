"""Search in the names and contents of a project's files."""

import asyncio
import os
import resource
import threading

import pytest

from models import Project
from routers import projects


@pytest.fixture()
def folder(tmp_path, db_session):
    root = tmp_path / "repo"
    root.mkdir()
    db_session.add(Project(name="repo", display_name="Repo", path=str(root)))
    db_session.commit()
    return root


@pytest.fixture()
def little_memory():
    """Let endless reading fail after 1 GB more, instead of filling the computer."""
    with open("/proc/self/statm") as f:
        used = int(f.read().split()[0]) * resource.getpagesize()
    old = resource.getrlimit(resource.RLIMIT_AS)
    resource.setrlimit(resource.RLIMIT_AS, (used + 2**30, old[1]))
    yield
    resource.setrlimit(resource.RLIMIT_AS, old)


async def _search(client, q):
    response = await client.get("/api/projects/repo/search-files", params={"q": q})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.anyio
async def test_names_and_lines(client, folder):
    (folder / "docs").mkdir()
    (folder / "docs" / "needle.png").write_bytes(b"\x89PNG needle")
    (folder / "a.py").write_text("one\nthe Needle\r\nneedles\nneedle\nneedle\n")
    (folder / "min.js").write_text("x" * 5000 + "needle" + "y" * 5000)
    (folder / "node_modules").mkdir()
    (folder / "node_modules" / "b.py").write_text("needle")
    (folder / "big.txt").write_text("needle\n" * 200_000)
    (folder / "linked.txt").symlink_to("a.py")
    (folder.parent / "shared.txt").write_text("shared needle")
    (folder / "shared.txt").symlink_to("../shared.txt")

    found = await _search(client, "needle")

    assert found["name_matches"] == ["docs/needle.png"]
    lines = {m["path"]: m["matches"] for m in found["content_matches"]}
    assert lines["a.py"] == lines["linked.txt"] == [
        {"line": 2, "text": "the Needle"}, {"line": 3, "text": "needles"}, {"line": 4, "text": "needle"}]
    assert lines["shared.txt"] == [{"line": 1, "text": "shared needle"}]
    assert lines["min.js"] == [{"line": 1, "text": "..." + "x" * 80 + "needle" + "y" * 160 + "..."}]
    assert set(lines) == {"a.py", "linked.txt", "shared.txt", "min.js"}
    assert found["truncated"] is False

    found = await _search(client, "n?edle*s")
    assert {m["path"] for m in found["content_matches"]} == {"a.py", "linked.txt"}


@pytest.mark.anyio
@pytest.mark.skipif(not os.path.exists("/proc/self/pagemap"), reason="needs Linux")
@pytest.mark.parametrize("target", ["/dev/zero", "/proc/self/pagemap"])
async def test_link_to_endless_data(client, folder, little_memory, target):
    (folder / "notes.txt").symlink_to(target)
    (folder / "z.txt").write_text("needle")

    found = await _search(client, "needle")

    assert [m["path"] for m in found["content_matches"]] == ["z.txt"]


@pytest.mark.anyio
async def test_wildcards_in_a_long_line(client, folder):
    line = '{"name": "item", "value": 1, "type": "point"}, ' * 120
    (folder / "a.json").write_text(line)
    (folder / "later").mkdir()
    (folder / "later" / "b.json").write_text(line + "zebra")

    found = await _search(client, "name*val?e*type*zebra")

    # The search gives up after 4 seconds.
    assert found["truncated"] is False
    assert found["content_matches"] == [{"path": "later/b.json", "matches": [{"line": 1, "text": line + "zebra"}]}]
    assert (await _search(client, "*?"))["content_matches"] == []


@pytest.mark.anyio
async def test_named_pipe(client, folder):
    """Opening one waits until somebody writes to it."""
    pipe = folder / "notes.txt"
    os.mkfifo(pipe)
    end_wait = threading.Timer(5, lambda: pipe.write_text("needle"))
    end_wait.start()
    found = await _search(client, "needle")
    waited = not end_wait.is_alive()
    end_wait.cancel()
    assert found["content_matches"] == [] and not waited


@pytest.mark.anyio
async def test_other_requests_go_on_during_a_search(client, folder, monkeypatch):
    (folder / "a.txt").write_text("needle")
    searching, other_done = threading.Event(), threading.Event()

    def slow(name):
        searching.set()
        assert other_done.wait(5), "the search held up everything else"
        return True

    monkeypatch.setattr(projects, "_is_searchable_file", slow)
    search = asyncio.create_task(_search(client, "needle"))
    while not searching.is_set():
        await asyncio.sleep(0.01)
    assert (await client.get("/api/health")).status_code == 200
    other_done.set()
    assert len((await search)["content_matches"]) == 1
