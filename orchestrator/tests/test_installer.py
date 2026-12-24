"""setup.sh, install.js, run.sh and ./tidier on a computer that has another installation."""

import json
import os
import random
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from dotenv import dotenv_values

import brand

sys.path.append(os.path.join(brand.ROOT, "move"))

import look  # noqa: E402

ROOT = Path(brand.ROOT)
BRAND = json.loads((ROOT / "brand.json").read_text())

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")


@pytest.fixture
def box(tmp_path):
    """An installation in a home folder of its own, and a pm2 that writes down what it gets."""
    home, app = tmp_path / "home", tmp_path / "home" / "tidier"
    (app / "frontend" / "dist").mkdir(parents=True)
    (app / "tools").mkdir()
    for name in ("run.sh", "tidier", "setup.sh", "heal-venv.sh", "brand.json", ".env.example", "ecosystem.config.cjs",
                 "tools/ports.sh"):
        shutil.copy(ROOT / name, app / name)
    (app / "frontend" / "dist" / "index.html").write_text("built")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, script in {
        "pm2": 'echo "$*" >> "$HOME/pm2.log"; [ "$1" != start ] || env > "$HOME/pm2.env"\n'
               '[ "$1" != save ] || cp "$HOME/pm2.now" "$HOME/.pm2/dump.pm2"',
        "curl": "exit 0", "sleep": "exit 0", "npm": "exit 1", "npx": "exit 1", "git": 'echo "$*" >> "$HOME/git.log"; exit 1',
    }.items():
        (bin_dir / name).write_text(f"#!/bin/bash\n{script}\n")
        (bin_dir / name).chmod(0o755)
    (home / ".pm2").mkdir()
    (home / "pm2.now").write_text("[]")

    def run(*command, cwd=app, **env):
        return subprocess.run(command, cwd=cwd, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
                              env={"HOME": str(home), "PATH": f"{bin_dir}:{os.environ['PATH']}", "LANG": "C.UTF-8", **env})
    run.home, run.app = home, app
    return run


def free_ports(count: int) -> list[int]:
    """Below those that the system hands out, so that no other test gets them meanwhile."""
    ports = []
    while len(ports) < count:
        port = random.randrange(20000, 32000)
        with socket.socket() as s:
            if port not in ports and s.connect_ex(("127.0.0.1", port)):
                ports.append(port)
    return ports


def test_setup_gets_the_branch_that_brand_json_names():
    text = (ROOT / "setup.sh").read_text()
    assert f'\nBRANCH="{BRAND["branch"]}"' in text and f'\nREPO="https://github.com/{BRAND["repo"]}.git"' in text
    assert f'/{BRAND["repo"]}/{BRAND["branch"]}/setup.sh | bash' in text


def test_setup_leaves_another_app_alone(box):
    """Started in a checkout of Xylocopa: it gets its own clone, and what isn't Tidier is not installed."""
    other = box.home / "xylocopa"
    (other / "orchestrator").mkdir(parents=True)
    for name in ("orchestrator/main.py", "install.js"):
        (other / name).write_text("throw 1")
    shutil.copy(ROOT / "setup.sh", other)
    box.app.rename(box.home / "away")
    done = box("bash", "setup.sh", cwd=other)
    assert done.returncode and (box.home / "git.log").read_text().split() == [
        "clone", "--branch", BRAND["branch"], f"https://github.com/{BRAND['repo']}.git", str(box.home / "tidier")]
    done = box("bash", "setup.sh", cwd=other, TIDIER_DIR=str(other))
    assert done.returncode == 1 and "holds something else" in done.stdout


def test_an_old_node_is_named_before_anything_starts(box):
    node = box.home.parent / "bin" / "node"
    node.write_text("#!/bin/bash\necho 22.11.0\n")
    node.chmod(0o755)
    done = box("bash", "setup.sh")
    assert done.returncode == 1 and "22.12 or newer. This computer has 22.11.0" in done.stdout


def pythons(box, versions, **others):
    """Stand-ins for each python that the installer looks for. One that isn't named here says 3.10, and all write down
    what they are asked."""
    for name in ("python3", "python3.14", "python3.13", "python3.12", "python3.11"):
        others[name] = f"""echo "{name} $*" >> "$HOME/python.log"
case "$*" in *version_info*) echo {versions.get(name, "3.10")};; *) exit {versions.get("modules", 0)};; esac"""
    for name, script in {"apt": "exit 0", "sudo": "exit 1", "claude": "echo 2.1", **others}.items():
        stub = box.home.parent / "bin" / name
        stub.write_text(f"#!/bin/bash\n{script}\n")
        stub.chmod(0o755)
    (box.app / "orchestrator").mkdir()
    (box.app / "orchestrator" / "main.py").touch()
    shutil.copy(ROOT / "install.js", box.app)
    page, backend, remote = free_ports(3)
    (box.app / "brand.json").write_text(json.dumps(
        {**BRAND, "ports": {"page": page, "backend": backend, "remote": remote}}, indent=2))


def test_an_old_python_is_named_before_anything_starts(box):
    pythons(box, {}, **{"apt-cache": '[ "$2" = python3.11 ] && echo "Package: $2"'})
    done = box("node", "install.js")
    assert done.returncode == 1 and "3.11 or newer. This computer has 3.10." in done.stderr
    assert sys.platform != "linux" or "apt-get install -y python3.11 python3.11-venv\n" in done.stderr
    assert not (box.app / ".venv").exists()


def test_a_python_without_its_part_for_environments_is_named(box):
    pythons(box, {"python3": "3.12", "modules": 1})
    done = box("node", "install.js")
    assert done.returncode == 1 and "Python 3.12 can't make a virtual environment" in done.stderr
    assert sys.platform != "linux" or "apt-get install -y python3.12-venv\n" in done.stderr


def test_a_newer_python_beside_an_old_one_is_taken(box):
    pythons(box, {"python3.12": "3.12"})
    box("node", "install.js")
    asked = (box.home / "python.log").read_text().splitlines()
    assert [line for line in asked if " -m venv " in line] == [f"python3.12 -m venv {box.app / '.venv'}"]


def test_run_works_where_the_backend_calls_it(box):
    """pm2 gives the backend the number of a channel that is closed in its commands. node ends with an error then."""
    done = box("./run.sh", "build-frontend-if-stale", NODE_CHANNEL_FD="3", NODE_CHANNEL_SERIALIZATION_MODE="json")
    assert (done.returncode, done.stderr) == (0, "")


def test_start_takes_no_settings_of_another_installation(box):
    page, backend = free_ports(2)
    (box.app / ".env").write_text(f"PORT={backend}\nFRONTEND_PORT={page}\n")
    done = box("./tidier", "start", PORT="8080", DB_PATH="/other.db", LOG_DIR="/other", XY_AGENT_ID="a", DISABLE_AUTH="1",
               XYLOCOPA_ROOT="/other", HOST_PROJECTS_DIR="/other", OPENAI_API_KEY="mine")
    assert done.returncode == 0 and f":{page} on your phone" in done.stdout
    env = dict(line.split("=", 1) for line in (box.home / "pm2.env").read_text().splitlines() if "=" in line)
    assert env["PORT"] == str(backend) and env["OPENAI_API_KEY"] == "mine"
    assert not {"DB_PATH", "LOG_DIR", "XY_AGENT_ID", "DISABLE_AUTH", "XYLOCOPA_ROOT", "HOST_PROJECTS_DIR"} & set(env)


def test_only_own_processes_and_the_saved_list_of_others_stays(box):
    page, backend = free_ports(2)
    (box.app / ".env").write_text(f"PORT={backend}\nFRONTEND_PORT={page}\n")
    saved = box.home / ".pm2" / "dump.pm2"
    saved.write_text(json.dumps([{"name": name} for name in ("xylocopa-backend", "tidier-old", "blog")]))
    (box.home / "pm2.now").write_text(json.dumps([{"name": "blog"}, {"name": "tidier-backend"}]))
    assert box("./tidier", "start").returncode == 0
    assert [p["name"] for p in json.loads(saved.read_text())] == ["blog", "tidier-backend", "xylocopa-backend"]
    calls = (box.home / "pm2.log").read_text().splitlines()
    assert [c for c in calls if c.startswith("delete")] == [
        "delete tidier-backend", "delete tidier-frontend", "delete tidier-remote-mcp"]


def test_a_port_in_use_is_named_with_its_program(box):
    with socket.create_server(("127.0.0.1", 0)) as taken:
        port = taken.getsockname()[1]
        (box.app / ".env").write_text(f"PORT={port}\nFRONTEND_PORT={free_ports(1)[0]}\n")
        done = box("./tidier", "start")
    assert done.returncode == 1 and f"Port {port} is in use by: " in done.stderr and f"(process {os.getpid()})" in done.stderr
    assert not (box.home / "pm2.env").exists()


@pytest.mark.parametrize("state", ["running", "going back", "moved"])
def test_no_start_while_the_data_are_half_moved(box, state):
    (box.app / ".move").mkdir()
    (box.app / ".move" / "journal.json").write_text(json.dumps({"stamp": "x", "state": state}, indent=2))
    page, backend = free_ports(2)
    (box.app / ".env").write_text(f"PORT={backend}\nFRONTEND_PORT={page}\n")
    for command in ("start", "restart", "startup"):
        done = box("./tidier", command)
        assert ("broken off in the middle" in done.stderr) == (state != "moved")
    assert (box.home / "pm2.env").exists() == (state == "moved")


def test_move_is_handed_on_with_its_words(box):
    (box.app / "move").mkdir()
    (box.app / "move" / "cli.py").write_text("import sys\nprint(sys.argv[1:], sys.flags.isolated)\nsys.exit(7)\n")
    done = box("./tidier", "move", "run", "--from", "a folder", PYTHONPATH="/other")
    assert (done.returncode, done.stdout) == (7, "['run', '--from', 'a folder'] 1\n")


@pytest.fixture
def beside(box):
    """Runs install.js in a home folder that also has Xylocopa. What it needs of the system is there."""
    for name, script in {"python3": "exit 0", "openssl": 'echo "$*" >> "$HOME/openssl.log"', "claude": "echo 2.1", "sudo": "exit 1", "npm": "exit 0",
                         "systemctl": "exit 1", "loginctl": "exit 1", "hostname": "echo 10.0.0.5"}.items():
        stub = box.home.parent / "bin" / name
        stub.write_text(f"#!/bin/bash\n{script}\n")
        stub.chmod(0o755)
    xylocopa = box.home / "xylocopa"
    for app in (box.app, xylocopa):
        (app / "orchestrator").mkdir(parents=True)
        (app / "orchestrator" / "main.py").touch()
    shutil.copy(ROOT / "install.js", box.app)
    pip = box.app / ".venv" / "bin" / "pip"
    pip.parent.mkdir(parents=True)
    pip.symlink_to("/bin/true")

    def install(page, backend, remote, **answers):
        (box.app / "brand.json").write_text(json.dumps(
            {**BRAND, "ports": {"page": page, "backend": backend, "remote": remote}}, indent=2))
        # The page is newer than brand.json, else it would be built again.
        os.utime(box.app / "frontend" / "dist" / "index.html", (time.time() + 60,) * 2)
        return box("node", "install.js", **answers)
    install.home, install.app, install.xylocopa = box.home, box.app, xylocopa
    return install


def settings_of(app):
    """.env as each of its readers takes it apart: bash, pm2's file, the server and ./tidier move."""
    shown = subprocess.run(["bash", "-c", "set -a; . ./.env; env -0"], cwd=app, capture_output=True, text=True, env={}, check=True)
    settings = dict(line.split("=", 1) for line in shown.stdout.split("\0") if line)
    text = (app / ".env").read_text()
    for others in (dotenv_values(app / ".env"), look.env_values(text)):
        assert {name: settings[name] for name in others} == others
    pm2 = subprocess.run(["node", "-p", "JSON.stringify(require('./ecosystem.config.cjs').apps[0].env)"],
                         cwd=app, capture_output=True, text=True, check=True)
    assert json.loads(pm2.stdout)["PROJECTS_DIR"] == settings["HOST_PROJECTS_DIR"]
    return settings


def test_the_installer_beside_xylocopa(beside):
    """Nobody at the terminal, the page's port in use: another port, own folders, and two lines about Xylocopa."""
    backend, remote = free_ports(2)
    with socket.create_server(("127.0.0.1", 0)) as taken:
        page = taken.getsockname()[1]
        done = beside(page, backend, remote)
    assert done.returncode == 0, done.stdout + done.stderr
    settings = settings_of(beside.app)
    assert settings["PORT"] == str(backend) and int(settings["FRONTEND_PORT"]) not in (page, backend, remote)
    assert settings["CORS_ORIGINS"] == f"https://localhost:{settings['FRONTEND_PORT']}"
    assert settings["HOST_PROJECTS_DIR"] == str(beside.home / "tidier-projects")
    assert f"Port {page} is in use by: " in done.stdout and "Both can run beside each other" in done.stdout
    assert f"Open \x1b[1mhttps://10.0.0.5:{settings['FRONTEND_PORT']}" in done.stdout
    assert sorted(p.name for p in beside.xylocopa.rglob("*")) == ["main.py", "orchestrator"]


def test_the_two_answers_that_the_skill_gives(beside):
    """skills/tidier/SKILL.md: the folder and the address come from the environment, and nobody is at the terminal."""
    done = beside(*free_ports(3), TIDIER_PROJECTS_DIR="~/my work", TIDIER_ADDRESS="100.64.0.7")
    assert done.returncode == 0, done.stdout + done.stderr
    settings = settings_of(beside.app)
    assert settings["HOST_PROJECTS_DIR"] == str(beside.home / "my work") and (beside.home / "my work").is_dir()
    assert "IP:127.0.0.1,IP:100.64.0.7" in (beside.home / "openssl.log").read_text()
    assert f"Open \x1b[1mhttps://100.64.0.7:{settings['FRONTEND_PORT']}" in done.stdout


def test_a_folder_of_xylocopa_is_not_asked_for_again_and_again(beside):
    done = beside(*free_ports(3), TIDIER_PROJECTS_DIR=str(beside.home / "xylocopa-projects" / "one"))
    assert done.returncode == 1 and done.stderr.count("Xylocopa uses that folder") == 1
    assert not (beside.app / ".env").exists() and not (beside.home / "xylocopa-projects").exists()


def test_an_update_after_npm_changed_the_lock_file(tmp_path):
    """A newer npm rewrites frontend/package-lock.json. git would not get a next version over that."""
    def git(*command, cwd):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *command], cwd=cwd, check=True, capture_output=True)

    origin, here, bin_dir = tmp_path / "origin", tmp_path / "here", tmp_path / "bin"
    (origin / "frontend").mkdir(parents=True)
    bin_dir.mkdir()
    lock = Path("frontend") / "package-lock.json"
    shutil.copy(ROOT / "upgrade.sh", origin)
    (origin / "frontend" / "package.json").write_text("{}")
    (origin / "run.sh").write_text('#!/bin/bash\necho "run.sh $*"\n')
    (origin / "run.sh").chmod(0o755)
    (origin / lock).write_text("1.0.0\n")
    git("init", "-q", "-b", "main", ".", cwd=origin)
    git("add", "-A", cwd=origin)
    git("commit", "-qm", "1.0.0", cwd=origin)
    git("clone", "-q", str(origin), str(here), cwd=tmp_path)
    (origin / lock).write_text("1.0.1\n")
    git("commit", "-qam", "1.0.1", cwd=origin)

    (here / lock).write_text("1.0.0, as npm likes it\n")
    (here / ".venv" / "bin").mkdir(parents=True)
    (here / ".venv" / "bin" / "pip").symlink_to("/bin/true")
    for name, script in {"npm": 'echo "$*" > "$HOME/npm.log"', "pm2": "exit 0"}.items():
        (bin_dir / name).write_text(f"#!/bin/bash\n{script}\n")
        (bin_dir / name).chmod(0o755)
    done = subprocess.run(["./upgrade.sh"], cwd=here, capture_output=True, text=True, timeout=60,
                          env={"HOME": str(tmp_path), "PATH": f"{bin_dir}:{os.environ['PATH']}"})
    assert done.returncode == 0, done.stdout + done.stderr
    assert (here / lock).read_text() == "1.0.1\n" and "run.sh restart" in done.stdout
    assert "--no-save" in (tmp_path / "npm.log").read_text().split()
