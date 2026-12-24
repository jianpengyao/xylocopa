"""A 4K video goes out as it is, and only a device that can't play it gets a converted copy.

Two 4K films that a phone could have played itself were converted at the same time, in
4K. That took 6.4 GB of memory, and a minute and a half until they began."""

import asyncio
import json
import os
import struct
import subprocess

import pytest

from routers import files
from tests.test_thumbnails import needs_ffmpeg, repo  # noqa: F401

FILM_4K = {"codec_name": "h264", "level": 52, "width": 3840, "height": 2160}


def film(path, boxes=("ftyp", "moov", "mdat")):
    path.write_bytes(b"".join(struct.pack(">I4s", 8, box.encode()) for box in boxes))
    return path


@pytest.fixture()
def ffmpeg(monkeypatch):
    """Stands in for ffmpeg. Its commands, and how many of them ran at once."""
    seen = {"commands": [], "now": 0, "most": 0}

    async def start(*command, **_):
        seen["commands"].append(command)
        seen["now"] += 1
        seen["most"] = max(seen["most"], seen["now"])

        class Process:
            returncode = 0

            async def communicate(self):
                await asyncio.sleep(0.05)
                with open(command[-1], "wb") as f:
                    f.write(b"a copy of " + os.path.basename(command[command.index("-i") + 1]).encode())
                seen["now"] -= 1
                return b"", b""
        return Process()

    async def probe(_path):
        return seen["video"]

    seen["video"] = FILM_4K
    monkeypatch.setattr(files, "_probe_video", probe)
    monkeypatch.setattr(files.asyncio, "create_subprocess_exec", start)
    monkeypatch.setattr(files.shutil, "which", lambda name: f"/usr/bin/{name}")
    for limit in ("_CONVERTING", "_VIDEO_THUMBS"):  # the same number, for the event loop of this test
        monkeypatch.setattr(files, limit, asyncio.Semaphore(getattr(files, limit)._value))
    return seen


@pytest.mark.anyio
async def test_the_device_tries_it_first(client, repo, ffmpeg):  # noqa: F811
    original = film(repo / "film.mp4").read_bytes()

    assert (await client.get("/api/files/repo/film.mp4?convert=0")).content == original
    assert ffmpeg["commands"] == []

    # It couldn't. The copy stays for the next time.
    for _ in range(2):
        assert (await client.get("/api/files/repo/film.mp4?convert=1")).content == b"a copy of film.mp4"
    assert len(ffmpeg["commands"]) == 1
    assert (await client.get("/api/files/repo/film.mp4?convert=0")).content == original
    assert (await client.get("/api/files/repo/film.mp4?convert=1&download=1")).content == original

    # A link that is opened in a tab says nothing about the device.
    assert (await client.get("/api/files/repo/film.mp4")).content == b"a copy of film.mp4"
    assert len(ffmpeg["commands"]) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("video", [
    {**FILM_4K, "codec_name": "mpeg4"}, {**FILM_4K, "codec_name": "vp9"}, {**FILM_4K, "level": 60}, {**FILM_4K, "width": 3839},
])
async def test_what_no_phone_plays_is_not_tried(client, repo, ffmpeg, video):  # noqa: F811
    # An iPhone may show such a video as a black picture and report no error.
    ffmpeg["video"] = video
    film(repo / "film.mp4")
    answer = await client.get("/api/files/repo/film.mp4?convert=0")
    assert (answer.status_code, answer.json()) == (415, {"detail": "This video has to be converted first"})
    assert ffmpeg["commands"] == []
    assert (await client.get("/api/files/repo/film.mp4?convert=1")).content == b"a copy of film.mp4"


@pytest.mark.anyio
async def test_a_moved_index_is_no_conversion(client, repo, ffmpeg):  # noqa: F811
    film(repo / "film.mp4", ("ftyp", "mdat", "moov"))
    for query, kind in (("convert=0", "copy"), ("convert=1", "libx264")):
        assert (await client.get(f"/api/files/repo/film.mp4?{query}")).content == b"a copy of film.mp4"
        assert kind in ffmpeg["commands"][-1]
    assert len(ffmpeg["commands"]) == 2  # what the device refused isn't given to it again
    assert sorted(p.name for p in (repo / ".thumbcache").iterdir()) == ["film.mp4.converted.ios.mp4", "film.mp4.ios.mp4"]


@pytest.mark.anyio
async def test_one_conversion_at_a_time(client, repo, ffmpeg):  # noqa: F811
    names = [film(repo / f"{n}.mp4").name for n in range(4)]
    answers = await asyncio.gather(*(client.get(f"/api/files/repo/{name}?convert=1") for name in [*names, *names]))
    assert [a.content for a in answers] == [b"a copy of " + name.encode() for name in [*names, *names]]
    assert ffmpeg["most"] == 1 and len(ffmpeg["commands"]) == 4
    for command in ffmpeg["commands"]:
        before, after = command[:command.index("-i")], command[command.index("-i"):]
        assert all(part[part.index("-threads") + 1] == "4" for part in (before, after))


@pytest.mark.anyio
async def test_four_thumbnails_at_a_time(client, repo, ffmpeg):  # noqa: F811
    # Eight of 4K films took 4.3 GB together, now 1.1 GB, and it isn't slower.
    names = [film(repo / f"{n}.mp4").name for n in range(10)]
    answers = await asyncio.gather(*(client.get(f"/api/thumbs/repo/{name}") for name in names))
    assert [a.content for a in answers] == [b"a copy of " + name.encode() for name in names]
    assert ffmpeg["most"] == 4 and len(ffmpeg["commands"]) == 10
    assert all(command[command.index("-threads") + 1] == "4" for command in ffmpeg["commands"])
    assert all(command.index("-threads") < command.index("-i") for command in ffmpeg["commands"])


@needs_ffmpeg
@pytest.mark.anyio
@pytest.mark.parametrize("size, pixels, tried, small", [
    ("3840x2160", "yuv420p", True, (1920, 1080)),
    ("1440x3120", "yuv420p", True, (886, 1920)),  # upright
    ("641x481", "yuv444p", False, (640, 480)),    # not made larger, but even
    ("640x480", "yuv444p", True, (640, 480)),     # no phone plays these colors, and its size and level don't tell
])
async def test_what_a_copy_is(client, repo, size, pixels, tried, small):  # noqa: F811
    path = repo / "film.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc=size={size}:duration=0.2:rate=10",
                    "-pix_fmt", pixels, "-movflags", "+faststart", str(path)], check=True, timeout=60)

    answer = await client.get("/api/files/repo/film.mp4?convert=0")
    assert (answer.status_code, answer.content == path.read_bytes()) == ((200, True) if tried else (415, False))
    answer = await client.get("/api/files/repo/film.mp4?convert=1")
    copy = repo / ".thumbcache" / "film.mp4.converted.ios.mp4"
    assert answer.status_code == 200 and answer.content == copy.read_bytes() != path.read_bytes()
    stream = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,profile,width,height,pix_fmt",
                                        "-of", "json", str(copy)], capture_output=True, check=True, timeout=60).stdout)["streams"][0]
    assert (stream["codec_name"], stream["profile"], stream["pix_fmt"]) == ("h264", "Main", "yuv420p")
    assert (stream["width"], stream["height"]) == small
    assert files._mp4_has_faststart(str(copy))
