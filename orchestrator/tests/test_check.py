"""./tidier check on an invented installation: all is well, and then one thing at a time is broken."""

import http.server
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import brand

ROOT = Path(brand.ROOT)
HEALTH = {"status": "ok", "service": "tidier", "db": "ok", "claude_cli": "ok", "dispatcher": "ok"}
CERT = "X509v3 Subject Alternative Name:\n  DNS:tidier, IP Address:127.0.0.1, IP Address:{}, IP Address:2001:DB8:0:0\nnotAfter={}"

pytestmark = pytest.mark.skipif(shutil.which("openssl") is None, reason="needs openssl")


@pytest.fixture(scope="module")
def tls(tmp_path_factory):
    """A certificate for the page of the invented installations."""
    d = tmp_path_factory.mktemp("tls")
    subprocess.run(["openssl", "req", "-x509", "-nodes", "-days", "2", "-newkey", "rsa:2048", "-subj", "/CN=t",
                    "-keyout", d / "key", "-out", d / "crt"], check=True, capture_output=True)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(d / "crt", d / "key")
    return context


class App:
    """What stands on the computer. A test changes something, then calls look()."""

    def __init__(self, tmp_path, tls):
        self.home, self.root, self.bin = tmp_path / "home", tmp_path / "home" / "tidier", tmp_path / "bin"
        self.answers = {"/api/health": dict(HEALTH), "/api/auth/check": {"needs_setup": False, "auth_disabled": False}, "/": "<html>"}
        self.servers = [self.serve(), self.serve(tls)]
        self.ports = [server.server_port for server in self.servers]
        for name in ("tidier", "brand.json", "tools/check.py", "tools/ports.sh", "orchestrator/brand.py", "orchestrator/env_file.py"):
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / name, self.root / name)
        for name in ("certs/selfsigned.crt", "frontend/node_modules/x", "frontend/dist/index.html", ".venv/bin/python", "logs/backend-pm2-error.log"):
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).touch()
        (self.home / "my work").mkdir()
        self.env = f"HOST_PROJECTS_DIR='{self.home}/my work'\nPORT={self.ports[0]}\nFRONTEND_PORT={self.ports[1]}\n"
        self.bin.mkdir()
        for name in ("npm", "git", "tmux"):
            self.program(name, "exit 0")
        self.program("node", "echo 24.1.0")
        self.program("claude", 'echo \'{"loggedIn": true, "email": "somebody"}\'')
        self.certificate("127.0.0.2", "Jan  1 00:00:00 2200 GMT")
        self.program("../home/tidier/.venv/bin/python", "exit 0")
        self.apps = [{"name": f"tidier-{part}", "pm2_env": {"status": "online", "restart_time": 0, "pm_uptime": time.time() * 1000,
                      "pm_cwd": str(self.root / folder)}} for part, folder in (("backend", "orchestrator"), ("frontend", "frontend"))]
        # The socket of pm2 is in a folder with a short name: its path has room for about 100 characters.
        self.pm2 = Path("/tmp") / f"td-check-{os.getpid()}-{self.ports[0]}"
        self.pm2.mkdir()
        self.unit = f"UnitFileState=enabled\nEnvironment=PATH=/usr/bin PM2_HOME={self.pm2}\nExecStart={{ path={self.bin}/pm2 ; argv[]=x }}"

    def serve(self, tls=None):
        answers = self.answers

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                answer = answers.get(self.path)
                body = (answer if isinstance(answer, str) else json.dumps(answer)).encode()
                self.send_response(200 if answer else 404)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_POST = do_GET

            def log_message(self, *_):
                pass

        server = http.server.ThreadingHTTPServer(("0.0.0.0", 0), Handler)
        if tls:
            server.socket = tls.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        return server

    def program(self, name, script):
        (self.bin / name).write_text(f"#!/bin/bash\n{script}\n")
        (self.bin / name).chmod(0o755)

    def certificate(self, address, end):
        self.program("openssl", f"cat <<'E'\n{CERT.format(address, end)}\nE")

    def look(self):
        (self.root / ".env").write_text(self.env)
        self.program("pm2", f"echo '[PM2] some news'\necho '{json.dumps(self.apps)}'")
        self.program("systemctl", f"[ $1 = show ] && echo '{self.unit}'")
        with socket.socket(socket.AF_UNIX) as daemon:
            daemon.bind(str(self.pm2 / "rpc.sock"))
            daemon.listen()
            done = subprocess.run(["./tidier", "check"], cwd=self.root, capture_output=True, text=True, timeout=60,
                                  env={"HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin", "PM2_HOME": str(self.pm2),
                                       "USER": "you", "http_proxy": "http://127.0.0.1:9", "https_proxy": "http://127.0.0.1:9", "PORT": "1"})
        (self.pm2 / "rpc.sock").unlink()
        assert not done.stderr, done.stderr
        lines = {line[2:].split(":")[0]: line for line in done.stdout.splitlines() if line[:2] in ("+ ", "! ", "x ", "- ")}
        return done.returncode, lines, done.stdout

    def silence(self):
        """Nobody listens on the ports any more."""
        while self.servers:
            server = self.servers.pop()
            server.shutdown()
            server.server_close()

    def close(self):
        self.silence()
        shutil.rmtree(self.pm2)


@pytest.fixture
def app(tmp_path, tls):
    app = App(tmp_path, tls)
    yield app
    app.close()


def test_all_is_well(app):
    before = sorted(app.root.rglob("*"))
    code, lines, said = app.look()
    assert code == 0 and "All is well." in said and not [line for line in lines.values() if line[0] in "x-"], said
    assert lines["Settings"] == "+ Settings: your projects are in ~/my work"
    assert f"https://127.0.0.2:{app.ports[1]}" in lines["Network"] and "somebody" not in said
    assert sorted(app.root.rglob("*")) == sorted([*before, app.root / ".env"])  # it changes nothing


def broken(app, first, *words):
    """The first x is `first`, and says `words`. Returns the names that weren't looked at."""
    code, lines, said = app.look()
    wrong = [name for name, line in lines.items() if line[0] == "x"]
    assert code == 1 and wrong[0] == first, said
    for word in words:
        assert word in said, said
    return [name for name, line in lines.items() if line[0] == "-"]


BEHIND_RUNNING = ["Server", "Page", "Password", "Network", "Restart of this computer"]


def test_a_program_is_missing(app):
    app.program("node", "echo 18.19.1")
    assert broken(app, "Programs", "Node.js 18.19.1", "22.12") == ["Running", *BEHIND_RUNNING[:-1], "Claude Code", BEHIND_RUNNING[-1]]


def test_a_file_is_missing(app):
    (app.root / "frontend" / "dist" / "index.html").unlink()
    assert "Settings" in broken(app, "Files", "frontend/dist/index.html is missing", "./setup.sh")


def test_the_python_of_the_server_is_gone(app):
    (app.root / ".venv" / "bin" / "python").unlink()
    (app.root / ".venv" / "bin" / "python").symlink_to("/nowhere/python3.12")
    broken(app, "Files", "the Python it was made with is gone", "rm -rf .venv && ./setup.sh")


def test_a_folder_with_a_space_and_no_quotes(app):
    app.env = app.env.replace("'", "")
    broken(app, "Settings", "a line in .env that can't be read", "work", "needs quotes")


def test_the_projects_are_gone(app):
    (app.home / "my work").rmdir()
    broken(app, "Settings", "the folder of your projects isn't there: ~/my work")


def test_a_line_that_looks_like_the_place_for_ones_own_address(app):
    app.env += "BACKEND_HOST=192.168.1.20\n"
    broken(app, "Settings", "BACKEND_HOST in .env is 192.168.1.20", "Take that line out")


@pytest.mark.parametrize("change, says", [
    ({"status": "errored"}, "the server keeps stopping"),
    ({"restart_time": 5}, "the server keeps stopping"),
    ({"pm_cwd": "/elsewhere/orchestrator"}, "the server runs from another folder: /elsewhere"),
])
def test_the_server_does_not_run(app, change, says):
    app.apps[0]["pm2_env"].update(change)
    log = "\n".join(f"2026-12-24 01:0{n}:00 [ERROR] orchestrator: Cannot listen on 127.0.0.1:{app.ports[0]}\nTraceback:\n"
                    + '  File "somewhere.py", line 1, in error\n' * 150 + "SystemExit: 1\n" for n in range(4))
    (app.root / "logs" / "backend-pm2-error.log").write_text(log)
    assert broken(app, "Running", says) == BEHIND_RUNNING
    said = app.look()[2]  # the reason, once, and not the lines behind it
    assert said.count("Cannot listen on") == ("keeps" in says) and "somewhere.py" not in said


def test_nothing_runs(app):
    app.apps = []
    app.silence()
    assert broken(app, "Running", "Tidier isn't running", "Run: ./tidier start") == BEHIND_RUNNING


def test_only_the_server_is_stopped(app):
    app.apps[0]["pm2_env"]["status"] = "stopped"
    app.silence()
    assert broken(app, "Running", "the server is stopped", "Run: ./tidier start") == BEHIND_RUNNING


def test_another_program_has_the_port(app):
    """./tidier start would refuse, and the check would only send you there again."""
    app.apps[0]["pm2_env"]["status"] = "stopped"
    broken(app, "Running", "the server is stopped, and another program has its port", f"Port {app.ports[0]} is in use by: ",
           f"(process {os.getpid()})", "PORT is only used inside this computer")
    assert f"Port {app.ports[1]}" not in app.look()[2]  # that is our own page


@pytest.mark.parametrize("change, says", [
    ({"service": "xylocopa"}, "another program answers"),
    ({"db": "error"}, "Don't delete it"),
    ({"claude_cli": "unavailable"}, "it can't start Claude Code"),
    ({"dispatcher": "error"}, "the part that starts agents stands still"),
])
def test_what_the_server_says_about_itself(app, change, says):
    app.answers["/api/health"].update(change)
    assert broken(app, "Server", says) == ["Page", "Password", "Network"]


def test_the_page_is_not_there(app):
    del app.answers["/"]
    assert broken(app, "Page", "it doesn't open on port") == ["Network"]


def test_no_password_yet(app):
    app.answers["/api/auth/check"]["needs_setup"] = True
    assert broken(app, "Password", "whoever opens the page first picks it") == []


@pytest.mark.parametrize("address, end, says", [
    ("203.0.113.9", "Jan  1 00:00:00 2200 GMT", "the certificate is for 203.0.113.9, but the address of this computer is"),
    ("100.64.0.9", "Jan  1 00:00:00 2200 GMT", "Is Tailscale on?"),
    ("127.0.0.2", "Jan  1 00:00:00 2020 GMT", "the certificate is over"),
])
def test_the_certificate_does_not_fit(app, address, end, says):
    app.certificate(address, end)
    broken(app, "Network", says, "rm certs/selfsigned.* && TIDIER_ADDRESS=")


def test_a_certificate_that_ends_soon_is_only_a_note(app):
    app.certificate("127.0.0.2", time.strftime("%b %d %H:%M:%S %Y GMT", time.gmtime(time.time() + 9.2 * 86400)))
    code, lines, _ = app.look()
    assert code == 0 and lines["Network"] == "! Network: works, but the certificate ends in 9 days"


def test_not_signed_in(app):
    app.program("claude", 'echo \'{"loggedIn": false}\'; exit 1')
    assert broken(app, "Claude Code", "you aren't signed in") == []


@pytest.mark.skipif(sys.platform != "linux", reason="without systemd it says how to start it")
@pytest.mark.parametrize("before, after, says", [
    ("UnitFileState=enabled", "UnitFileState=", "Tidier doesn't start with it"),
    ("PM2_HOME=", "PM2_HOME=/another", "Tidier doesn't start with it"),
    ("/bin/pm2 ;", "/v22/bin/pm2 ;", "/v22/bin/pm2 is gone"),
])
def test_it_does_not_come_back(app, before, after, says):
    app.unit = app.unit.replace(before, after)
    code, lines, said = app.look()
    assert code == 0 and lines["Restart of this computer"][0] == "!" and says in said and "./tidier startup" in said
