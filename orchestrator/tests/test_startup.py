"""The start and the end of the server, with everything that main.lifespan does
in between, on a database and a home folder of the test."""

import asyncio
import os
import socket
import subprocess

import pytest
from starlette.datastructures import State

import main
import telemetry
from models import Agent, AgentStatus, Message, MessageRole, MessageStatus, Project, Task, TaskStatus


@pytest.fixture()
def home(db_session, tmp_path, monkeypatch):
    """The user's home folder. No systemd, no heartbeat, a free port, and no traces for other tests."""
    home, programs = tmp_path / "home", tmp_path / "bin"
    home.mkdir()
    programs.mkdir()
    (programs / "systemctl").write_text("#!/bin/sh\nexit 1\n")
    (programs / "systemctl").chmod(0o755)
    monkeypatch.setenv("PATH", f"{programs}:{os.environ['PATH']}")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr("config.CLAUDE_HOME", str(home / ".claude"))
    monkeypatch.setenv("TIDIER_TELEMETRY_ENDPOINT", "")
    for name, file in (("TELEMETRY_DIR", "."), ("INSTALL_ID_FILE", "install_id"), ("CONFIG_FILE", "config.yaml")):
        monkeypatch.setattr(telemetry, name, home / ".tidier" / file)
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        monkeypatch.setattr(main, "PORT", free.getsockname()[1])
    monkeypatch.setattr(main, "PROJECT_CONFIGS_PATH", str(tmp_path))
    monkeypatch.setattr(main.app, "state", State())
    for module in ("routers.projects", "routers.bookmarks", "asset_index"):
        monkeypatch.setattr(f"{module}._main_event_loop", None)
    monkeypatch.setattr("backup._wake_event", asyncio.Event())  # belongs to the first loop that waits for it
    # It reads and empties a folder in /tmp that the user's own server has, too
    monkeypatch.setattr("routers.agents._do_replay_pending_unlinked", lambda db: {})
    return home


async def _until(condition):
    for _ in range(1000):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("not within ten seconds")


@pytest.mark.anyio
async def test_starts_serves_and_ends(home, client, db_session, tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "registry.yaml").write_text(f"projects: [{{name: app, path: {tmp_path}/app}}]")
    before = asyncio.all_tasks()
    async with main.app.router.lifespan_context(main.app):
        dispatcher = main.app.state.agent_dispatcher
        ticked = dispatcher._last_good_tick
        await _until(lambda: dispatcher._last_good_tick != ticked)
        assert (await client.get("/api/health")).json()["status"] == "ok"
        assert [p["name"] for p in (await client.get("/api/projects")).json()] == ["app"]
    # Agents of the project report to this server, and so do sessions the user starts
    assert (tmp_path / "app" / ".mcp.json").exists() and (tmp_path / "app" / ".claude").is_dir()
    assert "tidier-session-start.sh" in (home / ".claude" / "settings.json").read_text()
    # Nothing goes on without the server
    await _until(lambda: asyncio.all_tasks() == before)
    assert not dispatcher.running


@pytest.mark.anyio
@pytest.mark.parametrize("in_use", [True, False])
async def test_a_project_of_another_app_is_not_touched(home, db_session, tmp_path, in_use):
    """One that is in our database already, and one from our registry."""
    folder = home / "xylocopa-projects"  # rename_brand: keep
    for name in ("known", "listed"):
        (folder / name).mkdir(parents=True)
        subprocess.run(["git", "init", "-q", folder / name], check=True)
        for key, value in (("name", "Xylocopa"), ("email", "xylocopa@localhost")):  # rename_brand: keep
            subprocess.run(["git", "-C", folder / name, "config", f"user.{key}", value], check=True)
    if in_use:
        (home / ".xylocopa").mkdir()  # rename_brand: keep
    db_session.add(Project(name="known", display_name="known", path=str(folder / "known")))
    db_session.commit()
    (tmp_path / "registry.yaml").write_text(f"projects: [{{name: listed, path: {folder}/listed}}]")
    async with main.app.router.lifespan_context(main.app):
        pass
    db_session.expire_all()
    assert (db_session.get(Project, "listed") is None) is in_use
    for name in ("known", "listed"):
        assert (os.listdir(folder / name) == [".git"]) is in_use
        assert ("Xylocopa" in (folder / name / ".git" / "config").read_text()) is in_use  # rename_brand: keep


@pytest.mark.anyio
async def test_settings_with_a_former_name(home, tmp_path, monkeypatch, caplog):
    monkeypatch.setattr("env_file.ENV_PATH", str(tmp_path / ".env"))
    (tmp_path / ".env").write_text("XY_ALLOWED_HOSTS=*\n# XY_PORT=1\nAHIVE_URL=x\nTIDIER_TELEMETRY=0\n")  # rename_brand: keep
    async with main.app.router.lifespan_context(main.app):
        pass
    assert [r.message for r in caplog.records if " in .env has no effect" in r.message] == [
        "XY_ALLOWED_HOSTS in .env has no effect. Its name is now TIDIER_ALLOWED_HOSTS.",  # rename_brand: keep
        "AHIVE_URL in .env has no effect. Its name is now TIDIER_URL."]  # rename_brand: keep


@pytest.mark.anyio
@pytest.mark.parametrize("status, how", [(0, "via"), (1, "without")])
async def test_the_log_says_whether_systemd_started_tmux(home, tmp_path, caplog, status, how):
    (tmp_path / "bin" / "systemctl").write_text(f"#!/bin/sh\nexit {status}\n")
    (tmp_path / "bin" / "tmux").write_text("#!/bin/sh\n")
    (tmp_path / "bin" / "tmux").chmod(0o755)
    with caplog.at_level("INFO"):
        async with main.app.router.lifespan_context(main.app):
            pass
    assert f"tmux preflight: server ready {how} tidier-tmux.service" in caplog.text


@pytest.mark.parametrize("newer, reported", [("frontend/src/a.js", True), ("brand.json", True), ("README.md", False)])
def test_a_page_that_is_older_than_its_sources_is_reported(tmp_path, monkeypatch, caplog, newer, reported):
    monkeypatch.setattr(main, "__file__", str(tmp_path / "orchestrator" / "main.py"))
    for name in ("frontend/src/a.js", "frontend/dist/index.html", "brand.json", "README.md"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).touch()
        os.utime(tmp_path / name, (100, 200 if name == newer else 100))
    main._check_frontend_dist_staleness()
    assert ("DIST STALE" in caplog.text) is reported


@pytest.mark.anyio
async def test_what_an_interrupted_server_left(home, db_session, tmp_path):
    db_session.add(Project(name="app", display_name="App", path=str(tmp_path)))
    db_session.flush()
    for id, status in (("stopped", AgentStatus.STOPPED), ("failed", AgentStatus.ERROR)):
        db_session.add(Task(id=id, title=id, project_name="app", status=TaskStatus.EXECUTING, agent_id=f"a-{id}",
                            agent_summary=":::generating:::"))
        db_session.add(Agent(id=f"a-{id}", project="app", name=id, status=status, insight_status="generating"))
    db_session.flush()
    for id, status, seq in (("shown", MessageStatus.CANCELLED, 4), ("taken back", MessageStatus.CANCELLED, None),
                            ("sent", MessageStatus.SENT, None)):
        db_session.add(Message(id=id, agent_id="a-stopped", role=MessageRole.USER, content=id, source="web",
                               status=status, display_seq=seq))
    db_session.commit()
    async with main.app.router.lifespan_context(main.app):
        pass
    db_session.expire_all()
    assert {t.id: (t.status, t.agent_summary) for t in db_session.query(Task)} == {
        "stopped": (TaskStatus.COMPLETE, None), "failed": (TaskStatus.FAILED, None)}
    assert {a.insight_status for a in db_session.query(Agent)} == {"failed"}
    # A sent message stays as it is: sending it again would do the work twice
    assert {m.id: m.status for m in db_session.query(Message).filter_by(role=MessageRole.USER)} == {
        "shown": MessageStatus.COMPLETED, "sent": MessageStatus.SENT}


@pytest.mark.anyio
async def test_a_second_server_leaves_everything_alone(home, db_session, tmp_path):
    (tmp_path / "registry.yaml").write_text("projects: [{name: app}]")
    with socket.socket() as first:
        first.bind((main.BACKEND_HOST, 0))
        first.listen()
        main.PORT = first.getsockname()[1]  # the fixture puts it back
        with pytest.raises(SystemExit):
            async with main.app.router.lifespan_context(main.app):
                pass
    assert db_session.query(Project).count() == 0 and not list(home.iterdir())


GOOD = "{name: app, path: /srv/app, default_model: claude-opus-5}"


@pytest.mark.parametrize("registry, projects", [
    (f"projects: [{GOOD}]", {"app": ("/srv/app", "claude-opus-5")}),
    ("projects: [{name: app}]", {"app": ("/projects/app", main.CC_MODEL)}),
    ("projects: [{name: app, path: , display_name: , max_concurrent: }]", {"app": ("/projects/app", main.CC_MODEL)}),
    ("projects: [{name: app, default_model: gpt}]", {"app": ("/projects/app", main.CC_MODEL)}),
    ("projects: [{name: ../app}, {name: a/b}, {name: }, {path: /x}, {name: 7}, app, %s]" % GOOD,
     {"app": ("/srv/app", "claude-opus-5")}),
    ("projects: [{name: app}, %s]" % GOOD, {"app": ("/srv/app", "claude-opus-5")}),
    ("projects: [", {}), ("- name: app", {}), ("", {}), (None, {}),
])
def test_a_registry_that_somebody_edited(db_session, tmp_path, monkeypatch, registry, projects):
    """A mistake in one entry, or in the whole file, must not keep the server from starting."""
    db_session.add(Project(name="known", display_name="Known", path="/srv/known", archived=True))
    db_session.commit()
    monkeypatch.setattr(main, "PROJECT_CONFIGS_PATH", str(tmp_path))
    if registry is not None:
        (tmp_path / "registry.yaml").write_text(registry)
    main.load_registry(db_session)
    main.load_registry(db_session)
    db_session.expire_all()
    found = {p.name: (p.path, p.default_model) for p in db_session.query(Project) if p.name != "known"}
    assert found == projects and db_session.get(Project, "known").archived
