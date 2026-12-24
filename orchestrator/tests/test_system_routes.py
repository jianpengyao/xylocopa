"""The Monitor & Settings page: what it reads from this computer, and what it cleans up."""

import asyncio
import io
import json
import os
import plistlib
import shutil
import subprocess
import threading
import time
import urllib.error
from datetime import datetime, timedelta, timezone

import pytest

import backup
from models import (Agent, AgentStatus, Message, MessageRole, MessageStatus, Project, StarredSession, Task,
                    TaskStatus)
from routers import system

USAGE = {"five_hour": {"utilization": 12.0, "resets_at": "14:00"}, "seven_day": {"utilization": 40.0, "resets_at": "Mon"},
         "seven_day_opus": None, "limits": [
             {"kind": "weekly_scoped", "percent": 7, "resets_at": "Tue", "scope": {"model": {"display_name": "Fable"}}},
             {"kind": "weekly_scoped", "percent": 1, "scope": None}, {"kind": "daily"}]}


# ---- Usage of the Claude account ----

@pytest.fixture()
def anthropic(tmp_path, monkeypatch):
    """Instead of api.anthropic.com. answer: what it says, or an exception."""
    class Api:
        answer, asked = USAGE, []

        def urlopen(self, request, timeout):
            self.asked.append(request)
            if callable(self.answer):
                self.answer()
            if isinstance(self.answer, Exception):
                raise self.answer
            return io.BytesIO(json.dumps(USAGE).encode())

    api = Api()
    api.asked = []
    monkeypatch.setattr("urllib.request.urlopen", api.urlopen)
    monkeypatch.setattr(system, "_token_usage_cache", {"data": None, "ts": 0.0})
    monkeypatch.setattr(system._claude_cli_version, "_v", "2.1.70", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".claude").mkdir()
    api.credentials = tmp_path / ".claude" / ".credentials.json"
    api.credentials.write_text('{"claudeAiOauth": {"accessToken": "t0ken"}}')
    return api


def _refused(code):
    return urllib.error.HTTPError("https://api.anthropic.com", code, "No", {}, io.BytesIO(b"no"))


@pytest.mark.anyio
async def test_usage_of_the_account(client, anthropic):
    for _ in range(2):  # the page asks often, Anthropic is asked once
        assert (await client.get("/api/system/token-usage")).json() == {
            "session": {"utilization": 12.0, "resets_at": "14:00"}, "weekly": {"utilization": 40.0, "resets_at": "Mon"},
            "weekly_scoped": [{"label": "Fable", "utilization": 7, "resets_at": "Tue"}]}
    request, = anthropic.asked
    assert request.full_url.startswith("https://api.anthropic.com/") and request.get_header("Authorization") == "Bearer t0ken"


@pytest.mark.anyio
@pytest.mark.parametrize("answer, status", [
    # A 401 would sign the user out of Tidier
    (_refused(401), 502), (_refused(403), 502), (_refused(429), 429), (urllib.error.URLError("no network"), 502),
])
async def test_usage_can_not_be_read(client, anthropic, answer, status):
    anthropic.answer = answer
    assert (await client.get("/api/system/token-usage")).status_code == status
    # With an older answer the page shows that one, unless Claude has to be signed in again
    system._token_usage_cache.update(data={"session": "old"}, ts=time.monotonic() - 3600)
    again = await client.get("/api/system/token-usage")
    assert again.status_code == 502 if status == 502 and "network" not in str(answer) else again.json() == {"session": "old"}


@pytest.mark.anyio
@pytest.mark.parametrize("credentials, status", [(None, 404), ("{", 404), ("{}", 404), ('{"claudeAiOauth": null, "a": 1}', 400)])
async def test_usage_without_a_claude_account(client, anthropic, credentials, status):
    anthropic.credentials.unlink()
    if credentials is not None:
        anthropic.credentials.write_text(credentials)
    assert (await client.get("/api/system/token-usage")).status_code == status and not anthropic.asked


@pytest.mark.anyio
async def test_the_server_answers_while_anthropic_does_not(client, anthropic):
    """The hooks of all agents waited up to ten seconds with it."""
    asked, go_on = threading.Event(), threading.Event()
    anthropic.answer = lambda: (asked.set(), go_on.wait(10))
    waiting = asyncio.create_task(client.get("/api/system/token-usage"))
    try:
        assert await asyncio.to_thread(asked.wait, 10)
        assert (await client.get("/api/settings/notifications")).status_code == 200
        assert not waiting.done()
    finally:
        go_on.set()
    assert (await waiting).status_code == 200


# ---- Memory, processor and disk ----

@pytest.mark.anyio
async def test_memory_of_each_agent(client, db_session, launches, tmp_path):
    """Of Claude and everything it started. An agent that has ended has no part in it."""
    shutil.copy(shutil.which("sleep"), tmp_path / "claude")
    panes = [subprocess.run(["tmux", "new-session", "-d", "-P", "-F", "#{pane_id}", "-s", name,
                             f"{command} 100; true"], check=True, capture_output=True, text=True).stdout.strip()
             for name, command in (("one", tmp_path / "claude"), ("two", "sleep"), ("three", tmp_path / "claude"))]
    db_session.add(Project(name="app", display_name="App", path=str(tmp_path)))
    db_session.flush()
    for id, pane, status in (("a-works", panes[0], AgentStatus.EXECUTING), ("a-shell", panes[1], AgentStatus.IDLE),
                             ("a-ended", panes[2], AgentStatus.STOPPED), ("a-gone", "%999", AgentStatus.IDLE)):
        db_session.add(Agent(id=id, project="app", name=id, status=status, tmux_pane=pane))
    db_session.commit()
    for _ in range(500):
        chats = (await client.get("/api/system/stats")).json()["chats"]
        if chats["count"]:
            break
        await asyncio.sleep(0.01)
    assert [c["agent_id"] for c in chats["items"]] == ["a-works"]
    assert chats["total_mb"] == chats["items"][0]["mem_mb"] > 0


@pytest.mark.anyio
async def test_processor_time_of_the_server(client):
    """It was always 0 %."""
    await client.get("/api/system/stats")
    end = time.process_time() + 0.1
    while time.process_time() < end:
        pass
    own = (await client.get("/api/system/stats")).json()["tidier"]
    assert own["cpu_pct"] > 5 and own["mem_mb"] > 10


def _write(path, size, name="a"):
    path.mkdir(parents=True, exist_ok=True)
    (path / name).write_bytes(b"x" * size)


@pytest.fixture()
def folders(tmp_path, monkeypatch):
    for name, folder in (("CLAUDE_HOME", "claude"), ("BACKUP_DIR", "backups"), ("LOG_DIR", "logs"), ("UPLOADS_DIR", "uploads")):
        monkeypatch.setattr(system, name, str(tmp_path / folder))
    monkeypatch.setattr(system, "DB_PATH", str(tmp_path / "data" / "server.db"))
    monkeypatch.setattr(backup, "BACKUP_DIR", str(tmp_path / "backups"))
    return tmp_path


@pytest.mark.anyio
async def test_what_takes_up_the_disk(client, db_session, folders):
    for size, folder in enumerate(("claude/projects/app", "backups/session-cache/app", "backups/backup_1", "data", "logs",
                                   "uploads", "app/.tidier/uploads", "old/.tidier/uploads"), start=1):
        _write(folders / folder, 10 ** size, "server.db")
    for name in ("app", "old"):
        db_session.add(Project(name=name, display_name=name, path=str(folders / name), archived=name == "old"))
    db_session.commit()
    storage = (await client.get("/api/system/storage")).json()
    sizes = {c["name"]: c["size_bytes"] for c in storage["categories"]}
    sizes.pop("Temporary files")  # the folder of all programs
    assert sizes == {"Session files": 10, "Session cache": 100, "Database backups": 1000, "Database": 10_000, "Logs": 100_000,
                     "Uploads": 11_000_000}


# ---- Cleaning up ----

@pytest.mark.anyio
async def test_empty_the_logs(client, folders):
    """The present log and the one of sign-ins stay: they are needed to find a fault."""
    keep = ["orchestrator.log", "server.log", "auth.log", "notes.txt"]
    old = ["orchestrator.log.1", "backend-pm2__2026.log.1", "frontend-debug.log.2"]
    for name in ["backend-pm2.log", "kb-debug.log", *old, *keep]:
        _write(folders / "logs", 100, name)
    with open(folders / "logs" / "backend-pm2.log", "ab") as open_in_pm2:
        done = (await client.post("/api/system/logs/truncate")).json()
        open_in_pm2.write(b"next")
    left = {p.name: p.stat().st_size for p in (folders / "logs").iterdir()}
    assert left == {"backend-pm2.log": 4, "kb-debug.log": 0, **dict.fromkeys(keep, 100)}
    assert done["freed_bytes"] == 500 and len(done["truncated"]) == 5


@pytest.mark.anyio
async def test_delete_backups_and_nothing_else(client, folders):
    for name in ("backup_1", "backup_2", "session-cache", "unlinked-sessions"):
        _write(folders / "backups" / name, 100)
    for name in ("session-cache", "backup_3", "..", "%2e%2e"):
        assert (await client.delete(f"/api/system/backup/{name}")).status_code in (404, 405)
    assert (await client.delete("/api/system/backup/backup_1")).json()["freed_bytes"] == 100
    assert (await client.delete("/api/system/backup")).json()["deleted"] == 1
    assert (await client.delete("/api/system/backup")).json()["deleted"] == 0
    assert sorted(os.listdir(folders / "backups")) == ["session-cache", "unlinked-sessions"]


@pytest.mark.anyio
async def test_only_agents_that_nobody_used_for_long_are_deleted(client, db_session, launches, tmp_path, monkeypatch):
    """An agent that had been made long ago went, too, with its chat, even if it was used yesterday."""
    monkeypatch.setattr("session_cache.CLAUDE_HOME", str(tmp_path / "claude"))
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    long_ago, lately = now - timedelta(days=40), now - timedelta(days=1)
    db_session.add(Project(name="app", display_name="App", path=str(tmp_path)))
    db_session.flush()
    for id, status, last, more in (
            ("old", "STOPPED", long_ago, {}), ("failed", "ERROR", None, {}), ("used", "STOPPED", lately, {}),
            ("idle", "IDLE", long_ago, {}), ("starred", "STOPPED", long_ago, {}), ("has-tmux", "STOPPED", long_ago, {}),
            ("helper", "STOPPED", long_ago, {"parent_id": "old", "is_subagent": True}),
            ("next", "IDLE", lately, {"parent_id": "old"})):
        db_session.add(Agent(id=id, project="app", name=id, status=AgentStatus(status), session_id=f"sid-{id}",
                             created_at=long_ago, last_message_at=last, **more))
        db_session.flush()
        db_session.add(Message(agent_id=id, role=MessageRole.USER, content="Fix it", status=MessageStatus.COMPLETED))
    db_session.add_all([StarredSession(session_id="sid-starred", project="app"),
                        Task(id="t", title="T", project_name="app", status=TaskStatus.COMPLETE, agent_id="old")])
    db_session.commit()
    launches._create("td-has-tmux", "", "")

    url = "/api/system/stale-agents"
    assert (await client.post(f"{url}/clean?max_age_days=0")).status_code == 422
    found = (await client.get(f"{url}/scan")).json()
    assert (found["eligible_count"], found["total_subagents"], found["skipped_starred"], found["skipped_tmux"]) == (2, 1, 1, 1)
    done = (await client.post(f"{url}/clean")).json()
    assert (done["deleted_agents"], done["deleted_subagents"], done["deleted_messages"]) == (2, 1, 3)
    db_session.expire_all()
    left = {"used", "idle", "starred", "has-tmux", "next"}
    assert {a.id for a in db_session.query(Agent)} == {m.agent_id for m in db_session.query(Message)} == left
    assert db_session.get(Task, "t").agent_id is None and db_session.get(Agent, "next").parent_id is None


@pytest.mark.anyio
async def test_backup_settings(client, tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("SECRET=s3cret\nMAX_BACKUPS=30\n")
    monkeypatch.setattr("config._PROJECT_ROOT", str(tmp_path))
    for name in ("_rt_enabled", "_rt_interval_hours", "_rt_max_backups", "_wake_event"):
        monkeypatch.setattr(backup, name, asyncio.Event() if name == "_wake_event" else getattr(backup, name))
    url = "/api/system/backup/config"
    for wrong in ({"interval_hours": 0}, {"interval_hours": "6"}, {"max_backups": 0}, {"max_backups": 1.5}):
        assert (await client.put(url, json=wrong)).status_code == 400
    assert "MAX_BACKUPS=30" in env.read_text()
    changed = (await client.put(url, json={"enabled": True, "interval_hours": 6, "max_backups": 5})).json()
    assert (changed["enabled"], changed["interval_hours"], changed["max_backups"]) == (True, 6, 5)
    assert sorted(env.read_text().split()) == ["BACKUP_ENABLED=1", "BACKUP_INTERVAL_HOURS=6", "MAX_BACKUPS=5", "SECRET=s3cret"]


# ---- Certificate ----

@pytest.fixture()
def certs(tmp_path, monkeypatch):
    """The certs folder, with a certificate for two names and two addresses."""
    monkeypatch.setattr(system, "__file__", str(tmp_path / "orchestrator" / "routers" / "system.py"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "certs").mkdir()
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
                    "-subj", "/CN=x", "-keyout", "selfsigned.key", "-out", "selfsigned.crt", "-addext",
                    "subjectAltName=DNS:localhost,DNS:box.example.net,IP:127.0.0.1,IP:192.0.2.7"],
                   cwd=tmp_path / "certs", check=True, capture_output=True)
    return tmp_path / "certs"


@pytest.mark.anyio
async def test_certificate(client, certs):
    names = {"ips": ["127.0.0.1", "192.0.2.7"], "dns": ["localhost", "box.example.net"]}
    assert (await client.get("/api/cert/info")).json() == names
    # The same names again: no new certificate, which every device would have to load
    before = (certs / "selfsigned.crt").read_bytes()
    again = (await client.post("/api/cert/regenerate", json={"ips": ["192.0.2.7"], "dns": names["dns"]})).json()
    assert again["skipped"] and (certs / "selfsigned.crt").read_bytes() == before

    # A phone gets what it has to trust, and never a key
    assert (await client.get("/api/cert")).content == before
    root = certs.parent / "home" / ".local" / "share" / "mkcert"
    _write(root, 5, "rootCA.pem")
    _write(root, 6, "rootCA-key.pem")
    assert (await client.get("/api/cert")).content == b"xxxxx"

    (root / "rootCA.pem").unlink()
    (certs / "selfsigned.crt").write_text("broken")
    assert (await client.get("/api/cert/info")).status_code == 500
    (certs / "selfsigned.crt").unlink()
    for path in ("/api/cert", "/api/cert/info"):
        assert (await client.get(path)).status_code == 404


@pytest.mark.anyio
@pytest.mark.parametrize("query, headers, host", [
    ("?host=192.0.2.7", {}, "192.0.2.7"), ("", {"Origin": "https://localhost:8439"}, "localhost"), ("", {}, "localhost"),
    ("?host=</string><key>x", {}, "</string><key>x"),
])
async def test_icon_for_the_home_screen(client, monkeypatch, query, headers, host):
    monkeypatch.setenv("FRONTEND_PORT", "3001")
    answer = await client.get(f"/api/webclip{query}", headers=headers)
    clip, = plistlib.loads(answer.content)["PayloadContent"]
    assert clip["URL"] == f"https://{host}:3001/" and clip["Icon"].startswith(b"\x89PNG")


# ---- Restart ----

@pytest.mark.anyio
@pytest.mark.parametrize("fails, how, says", [
    ("-c", 1, "code has an error: NameError"), ("-c", None, "Checking the code took too long"),
    ("build-frontend-if-stale", 1, "page couldn't be built: NameError"), ("build-frontend-if-stale", None, "Building the page took too long"),
])
async def test_no_restart_into_broken_code(client, monkeypatch, fails, how, says):
    """The running server is the only way to repair it from a phone."""
    ran = []

    def run(argv, **options):
        ran.append(argv[1])
        if argv[1] == fails and how is None:
            raise subprocess.TimeoutExpired(argv, 1)
        return subprocess.CompletedProcess(argv, how if argv[1] == fails else 0, "", "Traceback\nNameError\n\n")

    monkeypatch.setattr(subprocess, "run", run)
    answer = await client.post("/api/system/restart")
    assert answer.status_code == 400 and says in answer.json()["detail"]
    assert ran[-1] == fails  # and nothing after it


@pytest.mark.anyio
async def test_a_page_that_reloads_all_the_time_is_in_the_log(client, caplog, monkeypatch):
    monkeypatch.setattr(system, "_reload_storm_last_warned", {"127.0.0.1": -1000.0})
    monkeypatch.setattr(system, "_reload_ts_by_ip", type(system._reload_ts_by_ip)(system._reload_ts_by_ip.default_factory))
    for reason in ["hidden"] * 9 + ["patch-failed"] * 7:
        await client.post("/api/debug/auth-diag", json={"action": "reload-trace", "reason": reason, "path": "/agents"})
    storms = [r.getMessage() for r in caplog.records if "RELOAD_STORM" in r.getMessage()]
    assert len(storms) == 1 and "reloaded 5 times" in storms[0] and "path=/agents" in storms[0]
