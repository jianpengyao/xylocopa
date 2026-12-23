"""Beside an installed Xylocopa: its projects, ports and agents are left alone.

The old names stand here as they are, like in test_old_names.py.
"""

import json
import os
import subprocess

import pytest

import brand
import main
import other_install
from models import Project


@pytest.fixture()
def home(tmp_path, monkeypatch):
    """A home folder without Xylocopa, and our projects folder."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("PM2_HOME", raising=False)
    (tmp_path / "tidier-projects").mkdir()
    monkeypatch.setattr("config.PROJECTS_DIR", str(tmp_path / "tidier-projects"))
    monkeypatch.setattr("routers.projects.PROJECT_CONFIGS_PATH", str(tmp_path / "configs"))
    (tmp_path / "configs").mkdir()
    return tmp_path


def install(home, root="xylocopa", env="", projects=()):
    root = home / root
    (root / "orchestrator").mkdir(parents=True)
    (root / "orchestrator" / "main.py").touch()
    (root / "project-configs").mkdir()
    (root / "project-configs" / "registry.yaml").write_text(json.dumps(
        {"projects": [{"name": os.path.basename(path), "path": str(path)} for path in projects]}))
    (root / ".env").write_text(env)
    return root


# ---- Finding it ----

def test_nothing_is_there(home):
    assert other_install.find() is None
    assert other_install.refusal(str(home / "xylocopa-projects" / "a")) is None


def test_a_former_name_of_a_folder_is_no_installation(home):
    (home / "xylocopa").mkdir()
    assert other_install.find() is None


def test_usual_folders(home):
    install(home, projects=[home / "elsewhere"])
    found = other_install.find()
    assert (found.name, found.ports) == ("Xylocopa", {3000, 8080, 8092})
    assert [found.has(str(home / path)) for path in (
        "xylocopa-projects", "xylocopa-projects/a", "elsewhere", "elsewhere/sub", "xylocopa-projects-of-mine/a",
        "tidier-projects/a")] == [True, True, True, False, False, False]


def test_its_settings_count(home):
    install(home, env=f"HOST_PROJECTS_DIR={home}/work\nPORT=9080\nFRONTEND_PORT=9000\nXY_REMOTE_MCP_PORT=9092\n")
    found = other_install.find()
    assert found.has(str(home / "work" / "a")) and {9080, 9000, 9092} <= found.ports


def test_only_its_user_folder_is_left(home):
    (home / ".xylocopa").mkdir()
    assert other_install.find().has(str(home / "xylocopa-projects" / "a"))


@pytest.mark.parametrize("saved", [True, False])
def test_pm2_knows_where_it_is(home, saved):
    root = install(home, "somewhere/x", env=f"HOST_PROJECTS_DIR={home}/work\n")
    (home / ".pm2" / "pids").mkdir(parents=True)
    process = subprocess.Popen(["sleep", "60"], cwd=root / "orchestrator")
    try:
        if saved:
            (home / ".pm2" / "dump.pm2").write_text(json.dumps(
                [{"name": "mine", "pm_cwd": "/srv"}, {"name": "xylocopa-backend", "pm_cwd": str(root / "orchestrator")}]))
        else:
            (home / ".pm2" / "pids" / "xylocopa-backend-3.pid").write_text(str(process.pid))
        assert other_install.find().has(str(home / "work" / "a"))
    finally:
        process.kill()
        process.wait()


@pytest.mark.parametrize("broken", ["", "{", "[1]", '{"projects": 5}', '{"projects": [5, {"path": 7}]}'])
def test_broken_files_are_no_error(home, broken):
    root = install(home)
    (root / "project-configs" / "registry.yaml").write_text(broken)
    (home / ".pm2" / "pids").mkdir(parents=True)
    (home / ".pm2" / "dump.pm2").write_text(broken)
    (home / ".pm2" / "pids" / "xylocopa-backend-3.pid").write_text(broken)
    assert other_install.find().has(str(home / "xylocopa-projects" / "a"))


def test_after_the_takeover_nothing_is_refused(home, monkeypatch):
    install(home)
    monkeypatch.setattr(brand, "OWN", brand.ALL[:2])
    assert other_install.find() is None
    assert other_install.protected_ports() >= set(brand.PORTS.values()) - {brand.PORTS["backend"]}


def test_ports_that_no_agent_gives_up(home, monkeypatch):
    monkeypatch.setattr(other_install, "PORT", 8440)
    monkeypatch.delenv("FRONTEND_PORT", raising=False)
    monkeypatch.delenv("TIDIER_REMOTE_MCP_PORT", raising=False)
    assert other_install.protected_ports() == {8439, 8440, 8441}
    monkeypatch.setenv("FRONTEND_PORT", "7000")
    monkeypatch.setenv("TIDIER_REMOTE_MCP_PORT", "7001")
    install(home)
    assert other_install.protected_ports() == {7000, 8440, 7001, 3000, 8080, 8092}


# ---- Its projects ----

SENTENCE = "This project belongs to Xylocopa on this computer. To bring it over to Tidier, start with ./tidier move check."


@pytest.mark.anyio
async def test_its_projects_are_not_added(client, db_session, home, monkeypatch):
    install(home)
    theirs = home / "xylocopa-projects" / "kitchen"
    theirs.mkdir(parents=True)
    (home / "tidier-projects" / "kitchen").symlink_to(theirs)
    (home / "tidier-projects" / "garden").mkdir()

    scan = await client.post("/api/projects/scan")
    assert scan.json()["added"] == ["garden"] and scan.json()["refused"] == f"Not added: kitchen. {SENTENCE}"
    created = await client.post("/api/projects", json={"name": "kitchen"})
    assert (created.status_code, created.json()["detail"]) == (409, SENTENCE)

    monkeypatch.setattr("config.PROJECTS_DIR", str(theirs.parent))
    for request in ("/api/projects/scan", "/api/projects"):
        answer = await client.post(request, json={"name": "new"})
        assert (answer.status_code, answer.json()["detail"]) == (409, SENTENCE)

    assert [name for (name,) in db_session.query(Project.name)] == ["garden"]
    assert not list(theirs.iterdir()) and [p.name for p in theirs.parent.iterdir()] == ["kitchen"]


@pytest.mark.anyio
async def test_with_its_data_its_projects_are_ours(client, home, monkeypatch):
    install(home)
    monkeypatch.setattr(brand, "OWN", brand.ALL[:2])
    monkeypatch.setattr("config.PROJECTS_DIR", str(home / "xylocopa-projects"))
    (home / "xylocopa-projects" / "kitchen").mkdir(parents=True)
    assert (await client.post("/api/projects/scan")).json()["added"] == ["kitchen"]
