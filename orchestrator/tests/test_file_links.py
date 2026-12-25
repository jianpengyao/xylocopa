"""Files that a chat links to: the paths that agents write, and which file each one opens."""

import io
import os
import struct
from urllib.parse import quote

import pytest
from PIL import Image

from models import Project
from routers import files


@pytest.fixture()
def disk(tmp_path, db_session):
    """Two projects; every file has its own path as its text."""
    for path in ("demo/plot.png", "demo/a b/ü.txt", "demo/demo/config.py", "demo/config.py", "demo/demo/only.py",
                 "demo/out/run/loss.csv", "demo/out/index.html", "demo/.tidier/uploads/u1.txt",
                 "other/report.md", "other/docs/guide.md", "other/config.py", "secret.txt", "demo-2/secret.txt"):
        file = tmp_path / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(path)
    for name in ("demo", "other"):
        db_session.add(Project(name=name, display_name=name, path=str(tmp_path / name)))
    db_session.commit()
    files._EXISTS_CACHE.clear()
    return tmp_path


async def opened(client, path, project="demo"):
    """The text behind a link, or the status of the error. The card of the file must agree."""
    # A browser and httpx work out ".." themselves, an attacker doesn't.
    answer = await client.get(f"/api/files/{project}/{quote(path).replace('..', '%2e%2e')}")
    batch = await client.post("/api/files/exists-batch", json={"items": [{"project": project, "path": path}]})
    exists = batch.json()["results"][0]
    assert exists["exists"] == (answer.status_code == 200)
    assert exists["size"] == (len(answer.content) if exists["exists"] else None)
    return answer.text if answer.status_code == 200 else answer.status_code


@pytest.mark.anyio
@pytest.mark.parametrize("path, file", [
    ("plot.png", "demo/plot.png"),
    ("./out/../plot.png", "demo/plot.png"),
    ("a b/ü.txt", "demo/a b/ü.txt"),
    ("demo/plot.png", "demo/plot.png"),                      # with the name of the project
    ("{tmp}/demo/plot.png", "demo/plot.png"),                # the whole path
    ("api/files/demo/plot.png", "demo/plot.png"),            # the link itself
    ("demo/only.py", "demo/demo/only.py"),                   # a folder named like the project
    ("demo/config.py", "demo/demo/config.py"),               # and a file that is in both
    ("config.py", "demo/config.py"),
    ("run/loss.csv", "demo/out/run/loss.csv"),               # as seen from the folder "out"
    ("index.html", "demo/out/index.html"),
    ("report.md", "other/report.md"),                        # from another project
    ("guide.md", "other/docs/guide.md"),
    ("{tmp}/other/report.md", "other/report.md"),
    ("none.png", 404), ("loss.csv", 404), ("out", 404), ("home/me/none.png", 404),
    ("../secret.txt", 400), ("../demo-2/secret.txt", 400), ("{tmp}/secret.txt", 400), ("/etc/hostname", 400),
])
async def test_which_file_a_link_opens(client, disk, path, file):
    assert await opened(client, path.format(tmp=disk)) == file


@pytest.mark.anyio
async def test_links_do_not_lead_out_of_the_projects(client, disk):
    (disk / "demo" / "out" / "link.txt").symlink_to(disk / "secret.txt")
    (disk / "demo" / "link.txt").symlink_to(disk / "secret.txt")
    (disk / "other" / "link.txt").symlink_to(disk / "secret.txt")
    assert await opened(client, "link.txt") == 400
    assert await opened(client, "out/link.txt") == 400
    (disk / "demo" / "link.txt").unlink()
    assert await opened(client, "link.txt") == 404


@pytest.mark.anyio
async def test_a_project_whose_folder_is_missing(client, disk, db_session):
    """Its disk isn't mounted: its chat shows cards without a file, and other files still open."""
    db_session.add(Project(name="away", display_name="Away", path=str(disk / "missing" / "away")))
    db_session.commit()
    assert await opened(client, "plot.png", project="away") == "demo/plot.png"
    assert await opened(client, "none.png", project="away") == 404
    assert await opened(client, "none.png") == 404
    assert await opened(client, "plot.png", project="unknown") == 404


@pytest.mark.anyio
@pytest.mark.skipif(os.geteuid() == 0, reason="root may read everything")
async def test_a_folder_that_can_not_be_read(client, disk):
    (disk / "other").chmod(0o300)
    try:
        assert await opened(client, "none.png") == 404
    finally:
        (disk / "other").chmod(0o700)


@pytest.mark.anyio
async def test_many_cards_at_once(client, disk):
    (disk / "global.txt").write_text("12345")
    items = [{"project": "demo", "path": "plot.png"}, {"upload": "u1.txt"}, {"upload": "../u1.txt"},
             {"upload": "none.txt"}, {"project": "demo"}, {}, None]
    ask = lambda: client.post("/api/files/exists-batch", json={"items": items})  # noqa: E731
    first = (await ask()).json()["results"]
    assert [r["exists"] for r in first] == [True, True, True, False, False, False, False]
    assert first[0]["mtime"] == pytest.approx((disk / "demo" / "plot.png").stat().st_mtime)
    (disk / "demo" / "plot.png").unlink()  # asked again at once, the answer is the same
    assert (await ask()).json()["results"] == first
    files._EXISTS_CACHE.clear()
    assert (await ask()).json()["results"][0]["exists"] is False
    assert (await client.post("/api/files/exists-batch", json={})).json() == {"results": []}


@pytest.mark.anyio
async def test_a_part_of_a_file(client, disk):
    """Players of videos and sound ask for parts."""
    answer = await client.get("/api/files/demo/plot.png", headers={"Range": "bytes=5-8"})
    assert (answer.status_code, answer.text, answer.headers["content-type"]) == (206, "plot", "image/png")
    assert answer.headers["content-range"] == f"bytes 5-8/{len('demo/plot.png')}"


@pytest.mark.anyio
@pytest.mark.parametrize("mode, size, picture, tile", [
    ("RGB", (1600, 800), (1200, 600), (400, 400)),
    ("RGBA", (300, 200), (300, 200), (200, 200)),  # never larger than the picture
])
async def test_small_pictures(client, disk, mode, size, picture, tile):
    source = disk / "demo" / "photo.png"
    Image.new(mode, size, "red").save(source)

    async def shown(**params):
        answer = await client.get("/api/thumbs/demo/photo.png", params=params)
        assert (answer.status_code, answer.headers["content-type"]) == (200, "image/jpeg")
        image = Image.open(io.BytesIO(answer.content))
        return image.size, image.getpixel((5, 5))[0] > 200

    assert await shown() == (picture, True)
    assert files.warm_tile_thumb(str(source)) is True   # ahead of the first visit of the Assets page
    assert files.warm_tile_thumb(str(source)) is False  # it is there
    assert await shown(tile=1) == (tile, True)
    assert files.warm_tile_thumb(str(disk / "demo" / "config.py")) is False

    Image.new(mode, size, "blue").save(source)  # an agent has made it again
    later = source.stat().st_mtime + 10
    os.utime(source, (later, later))
    assert await shown() == (picture, False)
    assert await shown(tile=1) == (tile, False)

    source.write_bytes(b"no picture")
    os.utime(source, (later + 10, later + 10))
    assert (await client.get("/api/thumbs/demo/photo.png")).content == b"no picture"
    assert (await client.get("/api/thumbs/demo/config.py")).text == "demo/config.py"


@pytest.mark.parametrize("probe, plays", [
    (None, True),  # nobody knows, so nothing is converted
    ({"codec_name": "h264", "level": 42, "width": 1920, "height": 1080}, True),
    ({"codec_name": "h264", "level": 51, "width": 1920, "height": 1080}, False),
    ({"codec_name": "h264", "level": 40, "width": 1921, "height": 1080}, False),
    ({"codec_name": "h264", "level": 40}, False),
    ({"codec_name": "h264", "level": "?", "width": 64, "height": 48}, False),
    ({"codec_name": "hevc", "level": 153, "width": 3840, "height": 2160}, True),
    ({"codec_name": "hevc", "level": 180, "width": 3840, "height": 2160}, False),
    ({"codec_name": "vp9", "level": 40, "width": 64, "height": 48}, False),
    ({}, True),
])
def test_what_an_iphone_plays(probe, plays):
    assert files._ios_can_decode(probe) is plays


@pytest.mark.parametrize("boxes, streams", [
    (("ftyp", "moov", "mdat"), True), (("ftyp", "mdat", "moov"), False), (("ftyp", "mdat"), False), (("moov",), True),
])
def test_a_video_whose_index_comes_first_can_be_streamed(tmp_path, boxes, streams):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"".join(struct.pack(">I4s", 8, box.encode()) for box in boxes))
    assert files._mp4_has_faststart(str(video)) is streams


@pytest.mark.anyio
@pytest.mark.parametrize("path, file", [
    ("~/demo/plot.png", "demo/plot.png"),
    ("~/other/report.md", "other/report.md"),
    ("{tmp}/demo/run/loss.csv", "demo/out/run/loss.csv"),
    # The project's folder is somewhere else now, or the path is from another computer.
    ("home/nobody-here/work/demo/plot.png", "demo/plot.png"),
    ("Users/nobody-here/demo/demo/config.py", "demo/demo/config.py"),
    ("workspace/demo/run/loss.csv", "demo/out/run/loss.csv"),
    # Another folder with this name. It is there, so the path means what is in it.
    ("{tmp}/work/demo/plot.png", 404),
    ("~/work/demo/config.py", 404),
    ("{tmp}/work/demo", 404),
    # An agent's own copy of the project, also when it is gone
    ("tmp/nobody-here/demo/plot.png", 404),
    ("var/folders/nobody-here/demo/plot.png", 404),
    # The path says that it is in this project. Another one has a file of that name, too.
    ("demo/report.md", 404),
    ("{tmp}/demo/report.md", 404),
    ("{tmp}/demo/docs/guide.md", "other/docs/guide.md"),     # a whole folder that went there
])
async def test_a_whole_path_means_the_file_there(client, disk, monkeypatch, path, file):
    """The page sends a path as the agent wrote it, without the first slash."""
    monkeypatch.setenv("HOME", str(disk))
    for name in ("plot.png", "config.py"):
        (disk / "work" / "demo").mkdir(parents=True, exist_ok=True)
        (disk / "work" / "demo" / name).write_text("not in a project")
    assert await opened(client, path.format(tmp=str(disk).lstrip("/"))) == file


@pytest.mark.anyio
async def test_folders_in_a_project_come_before_its_own_name(client, disk, db_session):
    """A project can be called like a folder that is in it."""
    for path in ("docs/guide.md", "docs/site/docs/guide.md", "docs/site/docs/deep.md", "docs/top.md"):
        (disk / path).parent.mkdir(parents=True, exist_ok=True)
        (disk / path).write_text(path)
    db_session.add(Project(name="docs", display_name="docs", path=str(disk / "docs")))
    db_session.commit()
    assert await opened(client, "docs/guide.md", project="docs") == "docs/site/docs/guide.md"
    assert await opened(client, "docs/deep.md", project="docs") == "docs/site/docs/deep.md"
    assert await opened(client, "docs/top.md", project="docs") == "docs/top.md"
    assert await opened(client, "guide.md", project="docs") == "docs/guide.md"


@pytest.mark.anyio
async def test_all_ways_to_write_a_file_are_the_same_file(client, disk, monkeypatch):
    """So the page shows it once."""
    monkeypatch.setenv("HOME", str(disk))
    (disk / "demo" / "latest.png").symlink_to("plot.png")
    ways = ["plot.png", "demo/plot.png", f"{disk}/demo/plot.png", "~/demo/plot.png", "latest.png"]
    items = [{"project": "demo", "path": path} for path in [*ways, "config.py", "none.png"]] + [{"upload": "u1.txt"}]
    found = [r["file"] for r in (await client.post("/api/files/exists-batch", json={"items": items})).json()["results"]]
    assert set(found[:len(ways)]) == {str(disk / "demo" / "plot.png")}
    assert found[len(ways):] == [str(disk / "demo" / "config.py"), None, str(disk / "demo" / ".tidier" / "uploads" / "u1.txt")]
