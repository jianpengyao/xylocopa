"""What Xylocopa asks the computer, with real processes, files and ports."""

import os
import socket
import subprocess
import sys

import pytest

from plat import platform

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux only")
NOBODY = 2 ** 22 + 1  # above the highest process id


@pytest.fixture()
def child(tmp_path):
    """A program called 9.9.9, as Claude Code's is called for its version, that has a file open."""
    (tmp_path / "9.9.9").symlink_to(os.path.realpath("/bin/bash"))
    with subprocess.Popen(["claude", "-c", "exec 5> notes.jsonl; echo; read line; :"], executable=tmp_path / "9.9.9",
                          cwd=tmp_path, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as program:
        program.stdout.readline()
        yield program
        program.stdin.close()


def test_a_process_and_its_files(child, tmp_path):
    assert (child.pid, "claude") in platform.get_child_pids(os.getpid())
    assert platform.pid_exists(child.pid)
    assert platform.get_process_cmdline(child.pid)[:2] == ["claude", "-c"]
    assert platform.get_process_cwd(child.pid) == str(tmp_path.resolve())
    assert str(tmp_path.resolve() / "notes.jsonl") in platform.get_open_files(child.pid)
    assert 1 < platform.get_process_memory_mb(child.pid) < 1000
    assert child.pid in platform.find_pids_by_name("claude")
    assert child.pid not in platform.find_pids_by_name("notes.jsonl")  # only an argument


def test_a_process_that_is_gone():
    assert not platform.pid_exists(NOBODY)
    assert [ask(NOBODY) for ask in (
        platform.get_child_pids, platform.get_process_cmdline, platform.get_process_cwd, platform.get_open_files,
        platform.get_process_memory_mb, platform.get_process_tty)] == [[], [], "", [], 0, ""]


def test_who_listens_on_a_port():
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        assert platform.find_port_listeners(port) == [os.getpid()]
        with socket.create_connection(("127.0.0.1", port)):  # who only talks to it is not meant
            assert platform.find_port_listeners(port) == [os.getpid()]
    assert platform.find_port_listeners(port) == []


@pytest.fixture()
def program(tmp_path, monkeypatch):
    """Put a program with this script in place of the real one."""
    def put(name, script):
        (tmp_path / name).write_text(f"#!/bin/sh\n{script}\n")
        (tmp_path / name).chmod(0o755)
        monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    return put


@pytest.mark.parametrize("script, stats", [
    ("echo '0, RTX 4090, 37, 6000, 24000, 61'; echo '1, T4, 0, 0, 0, 30'", [(0, "RTX 4090", 37, 25.0, 61), (1, "T4", 0, 0, 30)]),
    ("echo 'No devices were found'; exit 6", None),
])
def test_graphics_cards(program, script, stats):
    program("nvidia-smi", script)
    cards = platform.get_gpu_stats()
    assert (cards and [(c["index"], c["name"], c["gpu_pct"], c["mem_pct"], c["temp_c"]) for c in cards]) == stats


@pytest.mark.parametrize("script, address", [
    ("echo '192.168.1.5 10.0.0.1 '", "192.168.1.5"), ("echo", "127.0.0.1"), ("exit 1", "127.0.0.1"),
])
def test_the_address_in_the_network(program, script, address):
    program("hostname", script)
    assert platform.get_lan_ip() == address


@pytest.mark.parametrize("content, read", [('{"a": 1}', {"a": 1}), ("{", None), (None, None)])
def test_the_login_of_claude(tmp_path, monkeypatch, content, read):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".claude").mkdir()
    if content:
        (tmp_path / ".claude" / ".credentials.json").write_text(content)
    assert platform.get_claude_credentials() == read


def test_load_and_memory():
    load, memory = platform.get_cpu_load(), platform.get_memory_info()
    assert load["cores"] >= 1 and 0 <= load["usage_pct"] <= 100
    assert 0 < memory["used_gb"] <= memory["total_gb"] and 0 < memory["usage_pct"] <= 100
