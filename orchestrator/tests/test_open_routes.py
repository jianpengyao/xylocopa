"""Whoever may ask without a login must not be able to hold up the server."""

import asyncio
import os
import subprocess
import threading
from types import SimpleNamespace

import pytest

from tests.background import until


@pytest.mark.anyio
async def test_the_names_in_the_certificate_do_not_stop_the_server(client, monkeypatch):
    """/api/cert/info starts openssl for each request of any device in the network."""
    asked, go_on, isfile = [], threading.Event(), os.path.isfile

    def openssl(command, **options):
        asked.append(command[0])
        # False if the event loop can't let it go on
        return SimpleNamespace(returncode=0, stdout="IP Address:192.0.2.7" if go_on.wait(3) else "")

    monkeypatch.setattr(os.path, "isfile", lambda path: str(path).endswith("selfsigned.crt") or isfile(path))
    monkeypatch.setattr(subprocess, "run", openssl)

    request = asyncio.create_task(client.get("/api/cert/info"))
    await until(lambda: asked)
    go_on.set()

    assert (await request).json() == {"ips": ["192.0.2.7"], "dns": []}
    assert asked == ["openssl"]


@pytest.mark.anyio
async def test_a_strange_range_of_the_certificate_does_not_stop_the_server(client, monkeypatch, tmp_path):
    """Any device in the network may load /api/cert, and says which part it wants.
    (The page server lets through four times as much, which takes 16 times as long.)"""
    (tmp_path / "rootCA.pem").write_text("the certificate")
    expanduser = os.path.expanduser
    monkeypatch.setattr(os.path, "expanduser", lambda path: (
        str(tmp_path / "rootCA.pem") if path.endswith("rootCA.pem") else expanduser(path)))
    loop, pauses = asyncio.get_running_loop(), []

    async def watch():
        while True:
            before = loop.time()
            await asyncio.sleep(0.01)
            pauses.append(loop.time() - before)

    assert (await client.get("/api/cert")).text == "the certificate"
    watcher = asyncio.create_task(watch())
    await client.get("/api/cert", headers={"Range": "bytes=" + "1" * 15000})
    await asyncio.sleep(0.05)
    watcher.cancel()

    assert max(pauses) < 0.3
