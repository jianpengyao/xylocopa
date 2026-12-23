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
