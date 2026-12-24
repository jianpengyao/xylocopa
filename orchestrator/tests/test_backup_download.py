"""A backup holds the whole database: packing it for the download takes minutes when
that is large. The server answers meanwhile."""

import io
import time

import pytest

import backup
from tests.test_project_lifecycle import longest_pause  # noqa: F401


@pytest.mark.anyio
async def test_other_requests_go_on_during_the_packing(client, longest_pause, monkeypatch):
    def slow(name):
        time.sleep(2)
        packed = io.BytesIO(b"PK")
        packed.seek(0, io.SEEK_END)
        return packed

    monkeypatch.setattr(backup, "export_backup", slow)
    answer = await client.get("/api/system/backup/backup_2026/download")
    assert answer.content == b"PK", answer.text
    assert longest_pause() < 1.5
