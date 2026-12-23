"""Small pictures and converted videos in folders that others have prepared: a
cloned repository can contain links to any file of the user."""

import os
import shutil
import subprocess

import pytest

import thumbnails
from models import Project
from routers import files

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
JPEG = b"\xff\xd8\xff"


@pytest.fixture(scope="session")
def video(tmp_path_factory):
    """One second of video with its index at the end, so iOS needs a converted copy."""
    path = tmp_path_factory.mktemp("video") / "demo.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=64x48:duration=1",
                    "-pix_fmt", "yuv420p", str(path)], check=True, timeout=60)
    return path


@pytest.fixture()
def repo(tmp_path, db_session):
    """A project whose folder is cloned, next to a file of the user."""
    root = tmp_path / "repo"
    (root / ".thumbcache").mkdir(parents=True)
    (tmp_path / "bashrc").write_bytes(b"mine")
    db_session.add(Project(name="repo", display_name="Repo", path=str(root)))
    db_session.commit()
    yield root
    assert (tmp_path / "bashrc").read_bytes() == b"mine"
    assert not list(root.rglob(".new-*"))


@needs_ffmpeg
def test_video_in_a_message(repo, video):
    shutil.copy(video, repo)
    thumb = repo / "demo.mp4.thumb.jpg"
    thumb.symlink_to("../bashrc")
    os.utime(repo.parent / "bashrc", (0, 0))  # older than the video, or it would do as its picture

    thumbnails.generate_thumbnails_for_message("Here is the result: `./demo.mp4`", str(repo))

    assert not thumb.is_symlink() and thumb.read_bytes().startswith(JPEG)


@pytest.mark.anyio
@needs_ffmpeg
@pytest.mark.parametrize("url, link, start", [
    ("/api/thumbs/repo/demo.mp4", "demo.mp4.thumb.jpg.tmp", JPEG),
    ("/api/thumbs/repo/demo.mp4?tile=1", "demo.mp4.tile400.thumb.jpg.tmp", JPEG),
    ("/api/files/repo/demo.mp4", "demo.mp4.ios.mp4.tmp", b"\0\0\0 ftyp"),
], ids=["picture", "tile", "video"])
async def test_video_that_the_page_shows(client, repo, video, url, link, start):
    shutil.copy(video, repo)
    (repo / ".thumbcache" / link).symlink_to("../../bashrc")

    response = await client.get(url)

    assert response.status_code == 200 and response.content.startswith(start)
    assert (repo / ".thumbcache" / link.removesuffix(".tmp")).read_bytes() == response.content


@pytest.mark.anyio
@needs_ffmpeg
async def test_linked_cache_folder_stays_empty(client, repo, video):
    from PIL import Image

    shutil.copy(video, repo)
    Image.new("RGB", (30, 20), "red").save(repo / "a.png")
    elsewhere = repo.parent / "elsewhere"
    elsewhere.mkdir()
    (repo / ".thumbcache").rmdir()
    (repo / ".thumbcache").symlink_to(elsewhere)

    # The originals instead of small pictures.
    for url, name in [("/api/thumbs/repo/a.png", "a.png"), ("/api/thumbs/repo/demo.mp4", "demo.mp4"),
                      ("/api/files/repo/demo.mp4", "demo.mp4")]:
        response = await client.get(url)
        assert response.status_code == 200 and response.content == (repo / name).read_bytes(), url
    for name in ("a.png", "demo.mp4"):
        with pytest.raises(OSError):
            files.warm_tile_thumb(str(repo / name))
    assert list(elsewhere.iterdir()) == []


@pytest.mark.anyio
@needs_ffmpeg
async def test_broken_video(client, repo):
    """No picture, no half file, and the original is still served."""
    (repo / "demo.mp4").write_bytes(b"not a video")

    thumbnails.generate_thumbnails_for_message("`./demo.mp4`", str(repo))
    assert (await client.get("/api/thumbs/repo/demo.mp4")).content == b"not a video"
    assert (await client.get("/api/files/repo/demo.mp4")).content == b"not a video"
    assert files.warm_tile_thumb(str(repo / "demo.mp4")) is False

    assert sorted(p.name for p in repo.rglob("*")) == [".thumbcache", "demo.mp4"]


@needs_ffmpeg
def test_folder_that_can_not_be_written(repo, video):
    folder = repo / "read-only"
    folder.mkdir()
    shutil.copy(video, folder)
    folder.chmod(0o555)

    assert thumbnails.generate_thumbnail(str(folder / "demo.mp4")) is False


@pytest.mark.anyio
async def test_only_real_pictures_are_opened(client, repo, monkeypatch):
    """Pillow goes by the content, and gives an EPS file to the program Ghostscript."""
    from PIL import EpsImagePlugin, Image

    programs = repo.parent / "bin"
    programs.mkdir()
    ghostscript = programs / "gs"
    ghostscript.write_text(f'#!/bin/sh\necho "$@" >> {repo.parent}/started\necho 10\n')
    ghostscript.chmod(0o755)
    monkeypatch.setenv("PATH", str(programs), prepend=os.pathsep)
    monkeypatch.setattr(EpsImagePlugin, "gs_binary", None)
    eps = b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 100 100\n%%EndComments\nshowpage\n%%EOF\n"
    (repo / "logo.png").write_bytes(eps)

    for tile in ("", "?tile=1"):
        assert (await client.get("/api/thumbs/repo/logo.png" + tile)).content == eps
    assert not (repo.parent / "started").exists()

    picture = Image.new("RGB", (40, 30), "red")
    picture.save(repo / "a.png")
    picture.save(repo / "a.jpg")
    picture.save(repo / "a.gif")
    picture.save(repo / "a.webp")
    # Phones store some photos as two pictures in one .jpg file.
    picture.save(repo / "photo.jpg", format="MPO", save_all=True, append_images=[picture])
    # A wrong name among these four doesn't matter.
    picture.save(repo / "really-a-jpeg.png", format="JPEG")
    for name in ("a.png", "a.jpg", "a.gif", "a.webp", "photo.jpg", "really-a-jpeg.png"):
        response = await client.get(f"/api/thumbs/repo/{name}")
        assert response.headers["content-type"] == "image/jpeg", name
        assert (repo / ".thumbcache" / f"{name}.thumb.jpg").read_bytes() == response.content
