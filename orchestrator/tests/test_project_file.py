"""CLAUDE.md and PROGRESS.md in the editor of the web page, while agents write them, too."""

import pytest

import routers.projects
from models import Project

URL = "/api/projects/demo/file"


@pytest.fixture()
def rebuilt(monkeypatch):
    """The texts that the insights were rebuilt from."""
    texts = []
    monkeypatch.setattr(routers.projects, "_rebuild_insights_from_content",
                        lambda name, content, db: texts.append(content) or (0, 1))
    return texts


@pytest.fixture()
def progress(db_session, tmp_path, rebuilt):
    db_session.add(Project(name="demo", display_name="demo", path=str(tmp_path)))
    db_session.commit()
    file = tmp_path / "PROGRESS.md"
    file.write_text("## 2026-01-01 | first\nlesson one\n")
    return file


async def open_file(client):
    answer = await client.get(URL, params={"path": "PROGRESS.md"})
    assert answer.status_code == 200
    return answer.json()


async def save(client, content, **more):
    return await client.put(URL, json={"path": "PROGRESS.md", "content": content, **more})


@pytest.mark.anyio
async def test_a_text_that_was_changed_meanwhile_is_not_replaced(client, progress, rebuilt):
    opened = await open_file(client)
    progress.write_text("written by an agent\n")

    answer = await save(client, opened["content"] + "typed by the user\n", version=opened["version"])
    assert answer.status_code == 409
    assert answer.json()["detail"] == "PROGRESS.md has changed since you opened it"
    assert progress.read_text() == "written by an agent\n"
    assert rebuilt == []

    # the user has seen it and wants his own text
    answer = await save(client, "typed by the user\n")
    assert answer.status_code == 200
    assert progress.read_text() == "typed by the user\n"
    assert rebuilt == ["typed by the user\n"]


@pytest.mark.anyio
async def test_nothing_changed_meanwhile(client, progress):
    opened = await open_file(client)
    first = await save(client, "one\n", version=opened["version"])
    assert first.status_code == 200
    # the editor goes on from its own save, without reading the file again
    second = await save(client, "two\n", version=first.json()["version"])
    assert second.status_code == 200
    assert progress.read_text() == "two\n"
    assert (await open_file(client))["version"] == second.json()["version"]


@pytest.mark.anyio
async def test_a_file_that_was_deleted_meanwhile_is_not_written_again(client, progress):
    opened = await open_file(client)
    progress.unlink()
    assert (await save(client, "typed", version=opened["version"])).status_code == 409
    assert not progress.exists()


@pytest.mark.anyio
async def test_the_version_is_that_of_the_bytes(client, progress):
    """Two files that look the same in the editor are still two files."""
    progress.write_bytes(b"caf\xe9\r\n")
    opened = await open_file(client)
    progress.write_bytes(b"caf\xe8\n")
    assert (await open_file(client))["content"] == opened["content"]
    assert (await save(client, "typed", version=opened["version"])).status_code == 409


@pytest.mark.anyio
async def test_a_missing_file_can_still_be_generated(client, progress):
    progress.unlink()
    answer = await save(client, "")
    assert answer.json()["scaffolded"] is True
    assert progress.read_text() == answer.json()["content"]
    assert (await save(client, "typed", version=answer.json()["version"])).status_code == 200
