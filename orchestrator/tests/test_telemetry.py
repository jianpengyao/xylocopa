"""The daily heartbeat: exactly what leaves the computer, and every way to stop it.
It goes to a server of the test. Nothing here may use the real address."""

import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import telemetry


class Received(list):
    answer = 204


@pytest.fixture()
def received(tmp_path, monkeypatch):
    """The requests that got out. The user's folder is empty."""
    requests = Received()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            requests.append((dict(self.headers), json.loads(body)))
            self.send_response(requests.answer)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    monkeypatch.setenv("XYLOCOPA_TELEMETRY_ENDPOINT", f"http://127.0.0.1:{server.server_port}/v1/event")
    monkeypatch.delenv("XYLOCOPA_TELEMETRY", raising=False)
    monkeypatch.setattr(telemetry, "TELEMETRY_DIR", tmp_path / ".xylocopa")
    monkeypatch.setattr(telemetry, "INSTALL_ID_FILE", tmp_path / ".xylocopa" / "install_id")
    monkeypatch.setattr(telemetry, "CONFIG_FILE", tmp_path / ".xylocopa" / "config.yaml")
    yield requests
    server.shutdown()
    server.server_close()


def _heartbeat():
    telemetry.record_heartbeat()
    for thread in threading.enumerate():
        if thread.name == "xylocopa-telemetry":
            thread.join(10)


def _config(text: str):
    telemetry.TELEMETRY_DIR.mkdir(exist_ok=True)
    telemetry.CONFIG_FILE.write_text(text)


def test_exactly_what_is_sent(received, capsys):
    """README: a random install id, version, platform and time. Nothing else."""
    _heartbeat()
    _heartbeat()
    (headers, first), (_, second) = received
    assert set(first) == {"event", "install_id", "version", "platform", "timestamp"}
    assert first["event"] == "daily_heartbeat" and uuid.UUID(first["install_id"]).version == 4
    package = Path(telemetry.__file__).parents[1] / "frontend" / "package.json"
    assert first["version"] == json.loads(package.read_text(encoding="utf-8"))["version"]
    assert set(headers) == {"Host", "Connection", "Accept-Encoding", "Content-Type", "Content-Length", "User-Agent"}
    assert headers["User-Agent"] == f"Xylocopa/{first['version']}"
    assert second["install_id"] == first["install_id"]
    assert capsys.readouterr().out.count("anonymous heartbeat") == 1  # says so, the first time


@pytest.mark.parametrize("value", ["0", "false", "No", " OFF "])
def test_the_variable_stops_it(received, monkeypatch, value):
    monkeypatch.setenv("XYLOCOPA_TELEMETRY", value)
    _config("telemetry: true")
    _heartbeat()
    assert not received and not telemetry.INSTALL_ID_FILE.exists()
    assert telemetry.get_status()["env_locked"] and not telemetry.get_status()["enabled"]


def test_an_empty_address_stops_it(received, monkeypatch):
    monkeypatch.setenv("XYLOCOPA_TELEMETRY_ENDPOINT", " ")
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: received.append("sent"))
    _heartbeat()
    assert not received


@pytest.mark.parametrize("config, sends", [
    ("telemetry: false", False), ("telemetry: off", False), ("telemetry: 0", False), ("telemetry: 'false'", False),
    # The way the first notice told users to do it: had no effect
    ("telemetry=false", False), ("other: 1\ntelemetry = no\n", False),
    # Nobody can tell what the user wanted
    ("telemetry: [", False), ("- telemetry", False),
    ("telemetry: true", True), ("telemetry=true", True), ("", True), ("other: 1", True),
])
def test_the_settings_file(received, config, sends):
    _config(config)
    _heartbeat()
    assert len(received) == sends == telemetry.get_status()["enabled"]


@pytest.mark.anyio
@pytest.mark.parametrize("before", ["", "other: 1", "telemetry=false", "telemetry: ["])
async def test_the_switch_on_the_page(received, client, before):
    _config(before)
    for enabled in (False, True):
        status = (await client.post("/api/telemetry", json={"enabled": enabled})).json()
        assert status["enabled"] == enabled and (await client.get("/api/telemetry")).json() == status
        _heartbeat()
        assert len(received) == enabled
    assert ("other: 1" in telemetry.CONFIG_FILE.read_text()) == ("other" in before)


@pytest.mark.anyio
@pytest.mark.parametrize("body", [{}, {"enabled": "false"}, {"enabled": None}, []])
async def test_only_a_clear_yes_turns_it_on(received, client, body):
    """An empty request, or one with a text, turned it on."""
    await client.post("/api/telemetry", json={"enabled": False})
    assert (await client.post("/api/telemetry", json=body)).status_code == 400
    _heartbeat()
    assert not received


@pytest.mark.parametrize("trouble", ["nobody listens", "server error", "no folder"])
def test_a_failure_disturbs_nobody(received, monkeypatch, tmp_path, capsys, trouble):
    if trouble == "nobody listens":
        monkeypatch.setenv("XYLOCOPA_TELEMETRY_ENDPOINT", "http://127.0.0.1:1/")
    received.answer = 500
    if trouble == "no folder":
        (tmp_path / ".xylocopa").write_text("")
    _heartbeat()
    assert len(received) == (trouble == "server error") and not capsys.readouterr().err
