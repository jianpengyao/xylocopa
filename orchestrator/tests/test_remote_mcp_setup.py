"""Setting up the connector for Claude Duet from the web UI (routers/remote_mcp.py)."""

import json
import logging
import os
import socket
import threading
from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException
from starlette.testclient import TestClient

import env_file
from routers import remote_mcp

HOST = "machine.tail1234.ts.net"


class Request:
    client = None

    def __init__(self, body):
        self.body = body

    async def json(self):
        return json.loads(self.body) if isinstance(self.body, str) else self.body


@pytest.fixture
def setup(tmp_path, monkeypatch):
    """An installation of its own, with stand-ins for pm2 and tailscale."""
    monkeypatch.setattr(env_file, "ENV_PATH", str(tmp_path / ".env"))
    monkeypatch.setattr(remote_mcp, "STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("TIDIER_REMOTE_MCP_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(remote_mcp, "MAC_APP", str(tmp_path / "no-app"))
    monkeypatch.setattr(remote_mcp, "_serving", lambda port: serving(tmp_path))
    (tmp_path / ".env").write_text("PORT=8440\nOPENAI_API_KEY=\n")
    (tmp_path / "pm2").write_text(f"""#!/bin/sh
echo "$*" >> {tmp_path}/called
env > {tmp_path}/environment
case "$1" in
  startOrRestart) cp {tmp_path}/.env {tmp_path}/running;;
  delete) [ -e {tmp_path}/running ] && rm {tmp_path}/running;;
esac
""")
    (tmp_path / "tailscale").write_text(f"""#!/bin/sh
[ "$1" = status ] && cat {tmp_path}/ts-status || cat {tmp_path}/ts-funnel
""")
    for name in ("pm2", "tailscale"):
        (tmp_path / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    tailscale(tmp_path)
    return tmp_path


def serving(path):
    """What /healthz says: the settings from when the process started."""
    if not (path / "running").exists():
        return None
    read = lambda name: env_file.read_key(str(path / "running"), f"TIDIER_REMOTE_MCP_{name}")  # noqa: E731
    return {"ok": True, "tier": read("TIER"), "public_host": read("PUBLIC_HOST")}


def tailscale(path, target=None, funnel=True, state="Running", **others):
    (path / "ts-status").write_text(json.dumps({"BackendState": state, "Self": {"DNSName": HOST + "."}}))
    address = f"{HOST}:443"
    (path / "ts-funnel").write_text(json.dumps({} if target is None else {
        "Web": {address: {"Handlers": {"/": {"Proxy": target}, **{f"/{name}": {"Proxy": to} for name, to in others.items()}}}}, "AllowFunnel": {address: funnel}}))


TAILSCALE = {"installed": True, "command": "sudo tailscale", "host": HOST, "published": False, "in_the_way": "", "others": []}


def on(tier="inbox", host=HOST):
    return Request({"enabled": True, "public_host": host, "tier": tier})


def called(path):
    return (path / "called").read_text().splitlines() if (path / "called").exists() else []


def test_levels_are_those_of_the_endpoint():
    import mcp_remote
    assert remote_mcp.TIERS == mcp_remote.TIERS and remote_mcp.DEFAULT_PORT == mcp_remote.DEFAULT_PORT
    assert remote_mcp._TOKEN.fullmatch(mcp_remote.TOKEN_PREFIX + "a" * 43)


@pytest.mark.anyio
async def test_nothing_is_set_up(setup):
    status = await remote_mcp.remote_mcp_status()
    assert status["enabled"] is status["running"] is False
    assert status["url"] == "" and status["tier"] == "inbox" and status["port"] == 8441
    assert status["token_created_at"] is status["last_used_at"] is status["last_refused_at"] is None
    assert status["applied"] is True and status["running_tier"] is None
    assert status["tailscale"] == TAILSCALE


@pytest.mark.anyio
async def test_on_starts_only_this_process(setup, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "secret")
    status = await remote_mcp.change_remote_mcp(on("act"))
    assert status["enabled"] and status["running"] and status["tier"] == "act"
    assert status["url"] == f"https://{HOST}/mcp"
    ecosystem = os.path.join(remote_mcp.ROOT, "ecosystem.config.cjs")
    assert called(setup) == [f"startOrRestart {ecosystem} --only tidier-remote-mcp --update-env", "save"]
    assert "OPENAI_API_KEY" not in (setup / "environment").read_text()
    text = (setup / ".env").read_text()
    assert f"TIDIER_REMOTE_MCP_PUBLIC_HOST={HOST}\n" in text and "TIDIER_REMOTE_MCP_TIER=act\n" in text and "PORT=8440\n" in text


@pytest.mark.anyio
async def test_off_keeps_token_and_level(setup):
    (setup / "state").mkdir()
    (setup / "state" / "token.sha256").write_text("x")
    await remote_mcp.change_remote_mcp(on("dispatch"))
    status = await remote_mcp.change_remote_mcp(Request({"enabled": False}))
    assert status["enabled"] is status["running"] is False
    assert status["tier"] == "dispatch" and status["token_created_at"]
    assert called(setup)[2:] == ["delete tidier-remote-mcp", "save"]
    # Off is off, also if it wasn't on.
    assert (await remote_mcp.change_remote_mcp(Request({"enabled": False})))["enabled"] is False


@pytest.mark.anyio
@pytest.mark.parametrize("body", [
    "no json", [], {}, {"enabled": "yes"}, {"enabled": True}, {"enabled": True, "public_host": HOST}, {"enabled": True, "public_host": HOST, "tier": "all"},
    *({"enabled": True, "public_host": host, "tier": "read"} for host in (
        "", "machine", "https://a.ts.net", "a.ts.net/x", "a.ts.net:443", "a b.ts.net", "a.ts.net\nDISABLE_AUTH=1", "-a.ts.net", "a..net", "127.0.0.1", None)),
])
async def test_what_is_refused_changes_nothing(setup, body):
    before = (setup / ".env").read_text()
    with pytest.raises(HTTPException) as error:
        await remote_mcp.change_remote_mcp(Request(body))
    assert error.value.status_code == 400
    assert (setup / ".env").read_text() == before and called(setup) == []


@pytest.mark.anyio
async def test_without_pm2_it_says_what_still_runs(setup):
    async def refused(request):
        with pytest.raises(HTTPException) as error:
            await remote_mcp.change_remote_mcp(request)
        assert error.value.status_code == 503 and "Restart Tidier" in error.value.detail
        status = await remote_mcp.remote_mcp_status()
        assert status["applied"] is False
        return status["enabled"], status["tier"], status["running_tier"]

    working = (setup / "pm2").read_text()
    (setup / "pm2").write_text("#!/bin/sh\nexit 1\n")
    assert await refused(on("act")) == (True, "act", None)
    (setup / "pm2").write_text(working)
    assert (await remote_mcp.change_remote_mcp(on("act")))["applied"] is True
    (setup / "pm2").write_text("#!/bin/sh\nexit 1\n")
    # A lower level, and off, aren't in force before the process has them.
    assert await refused(on("read")) == (True, "read", "act")
    assert await refused(Request({"enabled": False})) == (False, "read", "act")


@pytest.mark.anyio
async def test_a_comment_isnt_a_host(setup):
    (setup / ".env").write_text("TIDIER_REMOTE_MCP_PUBLIC_HOST=box.example.com  # my workstation\n")
    assert (await remote_mcp.remote_mcp_status())["public_host"] == "box.example.com"
    assert (await remote_mcp.change_remote_mcp(Request({"enabled": False})))["enabled"] is False


@pytest.mark.parametrize("answer", [b"SSH-2.0-x\r\n", b"HTTP/1.1 200 OK\r\n\r\nhello", b"HTTP/1.1 200 OK\r\n\r\n[1]", b""])
def test_something_else_on_the_port(answer):
    server = socket.create_server(("127.0.0.1", 0))

    def once():
        connection, _ = server.accept()
        connection.recv(1000)
        connection.sendall(answer)
        connection.close()
    thread = threading.Thread(target=once)
    thread.start()
    assert remote_mcp._serving(server.getsockname()[1]) is None
    thread.join()
    server.close()


@pytest.mark.anyio
async def test_token_is_only_in_the_answer(setup, caplog):
    import mcp_remote
    first = json.loads((await remote_mcp.create_remote_mcp_token(Request({}))).body)["token"]
    answer = await remote_mcp.create_remote_mcp_token(Request({}))
    token = json.loads(answer.body)["token"]
    assert answer.headers["cache-control"] == "no-store" and token != first
    stored = (setup / "state" / "token.sha256").read_text()
    assert stored.strip() == mcp_remote._hash_token(token) and token not in caplog.text
    status = await remote_mcp.remote_mcp_status()
    assert status["token_created_at"] and token not in json.dumps(status)


@pytest.mark.anyio
@pytest.mark.parametrize("target, funnel, published, in_the_way", [
    ("http://127.0.0.1:8441", True, True, ""), ("http://localhost:8441/", True, True, ""),
    ("http://127.0.0.1:8441", False, False, ""),  # `tailscale serve`: only for the tailnet
    ("https+insecure://localhost:8439", True, False, "https+insecure://localhost:8439"), ("http://127.0.0.1:84410", True, False, "http://127.0.0.1:84410"),
])
async def test_what_tailscale_publishes(setup, target, funnel, published, in_the_way):
    tailscale(setup, target, funnel)
    found = (await remote_mcp.remote_mcp_status())["tailscale"]
    assert (found["published"], found["in_the_way"]) == (published, in_the_way)


@pytest.mark.anyio
async def test_tailscale_that_is_off_or_broken(setup):
    tailscale(setup, state="Stopped")
    assert (await remote_mcp.remote_mcp_status())["tailscale"] == {**TAILSCALE, "host": ""}
    (setup / "ts-status").write_text("not json")
    assert (await remote_mcp.remote_mcp_status())["tailscale"]["host"] == ""


@pytest.mark.anyio
async def test_what_else_is_public_with_it(setup):
    tailscale(setup, "http://127.0.0.1:8441", app="http://127.0.0.1:8439")
    found = (await remote_mcp.remote_mcp_status())["tailscale"]
    assert found["published"] is True and found["others"] == ["/app → http://127.0.0.1:8439"]


@pytest.mark.anyio
async def test_the_mac_app_has_no_command_in_the_path(setup, monkeypatch):
    (setup / "tailscale").rename(setup / "App")
    monkeypatch.setattr(remote_mcp, "MAC_APP", str(setup / "App"))
    monkeypatch.setattr(remote_mcp.sys, "platform", "darwin")
    found = (await remote_mcp.remote_mcp_status())["tailscale"]
    assert found["command"] == str(setup / "App") and found["host"] == HOST


@pytest.mark.anyio
async def test_when_claude_was_last_here(setup, monkeypatch):
    """The endpoint itself notes it, so nothing that strangers write into its log counts."""
    import mcp_remote
    monkeypatch.setattr(mcp_remote, "STATE_DIR", str(setup / "state"))
    token = mcp_remote.new_token()
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}

    async def times(token="", ip="160.79.106.1", method=body):
        headers = {"Host": HOST, "Accept": "application/json, text/event-stream"}
        headers |= {"Authorization": f"Bearer {token}"} if token else {}
        client.post("/mcp", json=method, headers=headers | ({"X-Forwarded-For": ip} if ip else {}))
        status = await remote_mcp.remote_mcp_status()
        return status["last_used_at"], status["last_refused_at"]

    app = mcp_remote.build_app("read", HOST)
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        assert client.get("/healthz", headers={"Host": HOST}).json() == {"ok": True, "tier": "read", "public_host": HOST}
        assert await times() == (None, None)  # Claude's first look, before it has the key
        assert await times(token, ip="") == (None, None)  # from this computer
        assert await times("tdr_wrong", ip="203.0.113.5") == (None, None)  # a stranger
        assert await times(token, method={"jsonrpc": "2.0"}) == (None, None)  # 400
        used, refused = await times("tdr_wrong")
        assert used is None and datetime.fromisoformat(refused).utcoffset() == timedelta(0)
        used, _ = await times(token)
        assert used > refused


def test_a_request_cant_write_lines_into_the_log():
    import mcp_remote
    record = logging.LogRecord("x", logging.WARNING, "", 0, "deny %s", ("/\n2026-12-22 10:00:00,000 INFO ok\r\x1b\u2028é",), None)
    text = mcp_remote._OneLine("%(levelname)s %(message)s").format(record)
    assert text == "WARNING deny /\\n2026-12-22 10:00:00,000 INFO ok\\r\\x1b\\u2028é"
