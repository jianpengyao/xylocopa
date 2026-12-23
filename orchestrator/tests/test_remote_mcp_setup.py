"""Setting up the connector for Claude Duet from the web UI (routers/remote_mcp.py)."""

import json
import os
from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException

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
    monkeypatch.setattr(remote_mcp, "LOG_DIR", str(tmp_path))
    monkeypatch.setenv("XY_REMOTE_MCP_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(remote_mcp, "_running", lambda port: (tmp_path / "running").exists())
    (tmp_path / ".env").write_text("PORT=8080\nOPENAI_API_KEY=\n")
    (tmp_path / "pm2").write_text(f"""#!/bin/sh
echo "$*" >> {tmp_path}/called
env > {tmp_path}/environment
case "$1" in
  startOrRestart) touch {tmp_path}/running;;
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


def tailscale(path, target=None, funnel=True, state="Running"):
    (path / "ts-status").write_text(json.dumps({"BackendState": state, "Self": {"DNSName": HOST + "."}}))
    address = f"{HOST}:443"
    (path / "ts-funnel").write_text(json.dumps({} if target is None else {
        "Web": {address: {"Handlers": {"/": {"Proxy": target}}}}, "AllowFunnel": {address: funnel}}))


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
    assert status["url"] == "" and status["tier"] == "inbox" and status["port"] == 8092
    assert status["token_created_at"] is status["last_used_at"] is status["last_refused_at"] is None
    assert status["tailscale"] == {"installed": True, "host": HOST, "published": False, "in_the_way": ""}


@pytest.mark.anyio
async def test_on_starts_only_this_process(setup, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "secret")
    status = await remote_mcp.change_remote_mcp(on("act"))
    assert status["enabled"] and status["running"] and status["tier"] == "act"
    assert status["url"] == f"https://{HOST}/mcp"
    ecosystem = os.path.join(remote_mcp.ROOT, "ecosystem.config.cjs")
    assert called(setup) == [f"startOrRestart {ecosystem} --only xylocopa-remote-mcp --update-env", "save"]
    assert "OPENAI_API_KEY" not in (setup / "environment").read_text()
    text = (setup / ".env").read_text()
    assert f"XY_REMOTE_MCP_PUBLIC_HOST={HOST}\n" in text and "XY_REMOTE_MCP_TIER=act\n" in text and "PORT=8080\n" in text


@pytest.mark.anyio
async def test_off_keeps_token_and_level(setup):
    (setup / "state").mkdir()
    (setup / "state" / "token.sha256").write_text("x")
    await remote_mcp.change_remote_mcp(on("dispatch"))
    status = await remote_mcp.change_remote_mcp(Request({"enabled": False}))
    assert status["enabled"] is status["running"] is False
    assert status["tier"] == "dispatch" and status["token_created_at"]
    assert called(setup)[2:] == ["delete xylocopa-remote-mcp", "save"]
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
async def test_without_pm2_it_waits_for_a_restart(setup):
    (setup / "pm2").write_text("#!/bin/sh\nexit 1\n")
    with pytest.raises(HTTPException) as error:
        await remote_mcp.change_remote_mcp(on())
    assert error.value.status_code == 503 and "Restart Xylocopa" in error.value.detail
    assert (await remote_mcp.remote_mcp_status())["enabled"] is True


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
    ("http://127.0.0.1:8092", True, True, ""), ("http://localhost:8092/", True, True, ""),
    ("http://127.0.0.1:8092", False, False, ""),  # `tailscale serve`: only for the tailnet
    ("https+insecure://localhost:3000", True, False, "https+insecure://localhost:3000"), ("http://127.0.0.1:80920", True, False, "http://127.0.0.1:80920"),
])
async def test_what_tailscale_publishes(setup, target, funnel, published, in_the_way):
    tailscale(setup, target, funnel)
    found = (await remote_mcp.remote_mcp_status())["tailscale"]
    assert (found["published"], found["in_the_way"]) == (published, in_the_way)


@pytest.mark.anyio
async def test_tailscale_that_is_off_or_broken(setup):
    tailscale(setup, state="Stopped")
    assert (await remote_mcp.remote_mcp_status())["tailscale"] == {"installed": True, "host": "", "published": False, "in_the_way": ""}
    (setup / "ts-status").write_text("not json")
    assert (await remote_mcp.remote_mcp_status())["tailscale"]["host"] == ""


@pytest.mark.anyio
async def test_last_requests_are_those_of_claude(setup):
    log = setup / "mcp-remote.log"
    log.write_text("""\
2026-12-22 10:00:00,001 INFO ok ip=160.79.106.1 POST /mcp rpc=tools/list status=200 ms=1
2026-12-22 10:00:01,001 WARNING unauthorized ip=160.79.106.1 POST /mcp (bad token)
2026-12-22 10:00:02,001 INFO ok ip=160.79.106.1 POST /mcp rpc=server/discover status=400 ms=1
2026-12-22 10:00:03,001 INFO ok ip=127.0.0.1 POST /mcp rpc=tools/list status=200 ms=1
2026-12-22 10:00:04,001 WARNING deny ip=203.0.113.5 GET / host=x (not in allowlist)
2026-12-22 10:00:05,001 WARNING unauthorized ip=127.0.0.1 POST /mcp (no token)
""")
    status = await remote_mcp.remote_mcp_status()
    used = datetime.fromisoformat(status["last_used_at"])
    assert used.utcoffset() == timedelta(0) and used.astimezone().replace(tzinfo=None) == datetime(2026, 12, 22, 10)
    assert status["last_refused_at"][17:19] == "01"
