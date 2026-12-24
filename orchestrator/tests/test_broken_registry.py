"""With a mistake in registry.yaml the server starts, and the projects of the database
stay in use. So changes to them must not stop half way, and the file isn't lost."""

import os

import pytest

import session_cache
from models import Project
from tests.test_project_lifecycle import home, register  # noqa: F401

BROKEN = pytest.mark.parametrize("text", [
    pytest.param("projects: [", id="not YAML"),
    pytest.param("- name: app\n", id="a list"),
    pytest.param("projects:\n- just text\n", id="an odd entry"),
])


@BROKEN
@pytest.mark.anyio
@pytest.mark.parametrize("change", ["create", "rename", "delete", "archive"])
async def test_no_change_stops_half_way(client, home, register, db_session, text, change):
    folder = register("app", **{"code.py": "x = 1\n"})
    transcripts = home / ".claude" / "projects"
    (transcripts / session_cache.encode_project_path(str(folder))).mkdir(parents=True)
    registry = home / "config" / "registry.yaml"
    registry.write_text(text)

    async def ask():
        if change == "create":
            return await client.post("/api/projects", json={"name": "new"})
        if change == "rename":
            return await client.put("/api/projects/app/rename", json={"new_name": "new"})
        if change == "delete":
            return await client.delete("/api/projects/app")
        return await client.post("/api/projects/app/archive")

    def state():
        db_session.expire_all()
        return (sorted((p.name, p.archived) for p in db_session.query(Project)),
                sorted(name for name in os.listdir(home / "projects") if name[0] != "."),
                sorted(os.listdir(transcripts)))

    before = state()
    try:
        done = (await ask()).status_code < 400
    except Exception:  # an error of the server, which the test client passes on
        done = False
    if done:
        new = str(home / "projects" / "new")
        moved = session_cache.encode_project_path(new)
        assert state() == {
            "create": ([("app", False), ("new", False)], ["app", "new"], before[2]),
            "rename": ([("new", False)], ["new"], [moved]),
            "delete": ([], [], before[2]),
            "archive": ([("app", True)], ["app"], before[2]),
        }[change]
    else:
        assert state() == before
    assert text.strip() in registry.read_text()


def test_an_entry_without_a_path_leaves_the_project_where_it_is(home, register, db_session):
    from main import load_registry
    folder = register("app")
    (home / "config" / "registry.yaml").write_text("projects:\n- name: app\n")
    load_registry(db_session)
    assert db_session.get(Project, "app").path == str(folder)
