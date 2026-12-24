"""The name of a project on screen, which changes on its own: the folder and all that names it stay."""

import pytest
import yaml

from models import Agent, AgentStatus, Project, Task


@pytest.fixture()
def home(db_session, tmp_path, monkeypatch):
    monkeypatch.setattr("routers.projects.PROJECT_CONFIGS_PATH", str(tmp_path))
    monkeypatch.setattr("main.PROJECT_CONFIGS_PATH", str(tmp_path))
    monkeypatch.setattr("config.PROJECTS_DIR", str(tmp_path))
    for name in ("app", "web", "old"):
        (tmp_path / name).mkdir()
        db_session.add(Project(name=name, display_name=name, path=str(tmp_path / name), archived=name == "old"))
    db_session.flush()
    db_session.add(Agent(id="aaaa11112222", project="app", name="busy", status=AgentStatus.EXECUTING))
    db_session.add(Task(title="t", project="app", project_name="app"))
    db_session.commit()
    (tmp_path / "registry.yaml").write_text(yaml.dump({"projects": [{"name": "app", "path": str(tmp_path / "app")}]}))
    return tmp_path


def rename(client, name, shown):
    return client.patch(f"/api/projects/{name}/settings", json={"display_name": shown})


@pytest.mark.anyio
async def test_a_new_name_while_an_agent_works(client, db_session, home, monkeypatch):
    told = []

    async def tell(name):
        told.append(name)

    monkeypatch.setattr("websocket.emit_project_update", tell)
    r = await rename(client, "app", "  My   App ")
    assert r.status_code == 200, r.text
    assert (r.json()["name"], r.json()["display_name"]) == ("app", "My App")
    folders = {f["name"]: f["display_name"] for f in (await client.get("/api/projects/folders")).json()}
    assert folders["app"] == "My App" and told == ["app"]
    db_session.expire_all()
    assert db_session.get(Project, "app").path == str(home / "app") and (home / "app").is_dir()
    assert db_session.get(Agent, "aaaa11112222").project == db_session.query(Task).one().project_name == "app"


@pytest.mark.anyio
@pytest.mark.parametrize("entry", [None, {}, {"display_name": "Former"}])
async def test_the_name_stays_after_a_restart(client, db_session, home, entry):
    from main import load_registry
    projects = [] if entry is None else [{"name": "app", "path": str(home / "app"), **entry}]
    (home / "registry.yaml").write_text(yaml.dump({"projects": projects + [{"name": "web", "path": str(home / "web")}]}))
    assert (await rename(client, "app", "我的项目")).status_code == 200
    load_registry(db_session)
    db_session.expire_all()
    assert [db_session.get(Project, name).display_name for name in ("app", "web")] == ["我的项目", "web"]
    # An older version takes the name from the file only.
    assert [p.get("display_name") for p in yaml.safe_load((home / "registry.yaml").read_text())["projects"]
            if p["name"] == "app"] == ([] if entry is None else ["我的项目"])


@pytest.mark.anyio
@pytest.mark.parametrize("shown, status, says", [
    ("", 400, "1 to 100"), ("  ", 400, "1 to 100"), ("x" * 101, 400, "1 to 100"), (None, 400, "1 to 100"), (["x"], 400, "1 to 100"),
    ("web", 409, "Another project is called 'web' already"), ("old", 409, "An archived project is called 'old' already"),
])
async def test_names_that_are_refused(client, db_session, home, shown, status, says):
    r = await rename(client, "app", shown)
    assert r.status_code == status and says in r.json()["detail"]
    db_session.expire_all()
    assert db_session.get(Project, "app").display_name == "app"


@pytest.mark.anyio
async def test_a_name_that_is_free_again(client, home):
    assert (await rename(client, "web", "Shop")).status_code == 200
    assert (await rename(client, "app", "web")).status_code == 200
    assert (await rename(client, "web", "Web")).status_code == 200  # differs, if only in case
    assert (await rename(client, "app", "app")).status_code == 200


@pytest.mark.anyio
async def test_new_projects_and_the_names_on_screen(client, db_session, home):
    await rename(client, "app", "Shop")
    taken = await client.post("/api/projects", json={"name": "app"})
    assert (taken.status_code, taken.json()["detail"]) == (409, "The folder 'app' belongs to the project 'Shop'")
    called = await client.post("/api/projects", json={"name": "Shop"})
    assert (called.status_code, called.json()["detail"]) == (409, "Another project is called 'Shop' already")
    assert not (home / "Shop").exists()
    folder = await client.put("/api/projects/web/rename", json={"new_name": "app"})
    assert (folder.status_code, folder.json()["detail"]) == (409, "The folder 'app' belongs to the project 'Shop'")


@pytest.mark.anyio
async def test_the_folder_gets_a_new_name_too(client, db_session, home, monkeypatch):
    async def nothing(*args):
        return None

    monkeypatch.setattr("dropbox_sync.engine.on_project_renamed", nothing)
    await rename(client, "app", "My App")
    db_session.get(Agent, "aaaa11112222").status = AgentStatus.STOPPED
    db_session.commit()
    r = await client.put("/api/projects/app/rename", json={"new_name": "shop", "display_name": "The Shop"})
    assert (r.json()["name"], r.json()["display_name"]) == ("shop", "The Shop"), r.text
    from main import load_registry
    load_registry(db_session)  # said "shop" after the next start
    db_session.expire_all()
    assert db_session.get(Project, "shop").display_name == "The Shop"
    r = await client.put("/api/projects/shop/rename", json={"new_name": "store"})
    assert (r.json()["name"], r.json()["display_name"]) == ("store", "The Shop")
    r = await client.put("/api/projects/store/rename", json={"new_name": "store2", "display_name": "web"})
    assert r.status_code == 409 and (home / "store").is_dir()


@pytest.mark.anyio
async def test_archiving_speaks_of_the_name_on_screen(client, home):
    await rename(client, "app", "My App")
    r = await client.post("/api/projects/app/archive")
    assert r.status_code == 409 and r.json()["detail"].startswith("Can't archive My App yet")
