"""Which files are videos goes by their name, but ffmpeg goes by the content, like
Pillow. (Pictures: test_thumbnails.py::test_only_real_pictures_are_opened)"""

import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import thumbnails
from tests.test_thumbnails import needs_ffmpeg, repo  # noqa: F401

# Formats that are only a list of addresses, where the video is said to be.
LISTS = {
    "dash": """<?xml version="1.0"?>
<MPD xmlns="urn:mpeg:dash:schema:mpd:2011" type="static" mediaPresentationDuration="PT1S"
 profiles="urn:mpeg:dash:profile:isoff-main:2011"><Period><AdaptationSet mimeType="video/mp4">
<Representation id="v" bandwidth="1000" width="64" height="48" codecs="avc1.4d401e">
<BaseURL>{address}/a.mp4</BaseURL><SegmentBase/></Representation></AdaptationSet></Period></MPD>
""",
    "hls": "#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\n{address}/a.ts\n#EXT-X-ENDLIST\n",
}
# Every version that is installed: which one the server finds depends on its PATH.
FFMPEGS = {os.path.realpath(folder): folder for folder in reversed(os.get_exec_path())
           if os.path.exists(os.path.join(folder, "ffmpeg")) and os.path.exists(os.path.join(folder, "ffprobe"))}


@pytest.fixture()
def elsewhere():
    """A server that isn't Xylocopa: its address, and what it was asked for."""
    asked = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            self.send_error(404)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever).start()
    yield f"http://127.0.0.1:{server.server_port}", asked
    server.shutdown()
    server.server_close()


@needs_ffmpeg
@pytest.mark.anyio
@pytest.mark.parametrize("ffmpeg", range(len(FFMPEGS)))
@pytest.mark.parametrize("kind", LISTS)
@pytest.mark.parametrize("url", ["in a message", "/api/thumbs/repo/demo.mp4", "/api/thumbs/repo/demo.mp4?tile=1",
                                 "/api/files/repo/demo.mp4"])
async def test_no_address_in_a_file_is_opened(client, repo, elsewhere, monkeypatch, ffmpeg, kind, url):
    monkeypatch.setenv("PATH", list(FFMPEGS.values())[ffmpeg], prepend=os.pathsep)
    address, asked = elsewhere
    content = LISTS[kind].format(address=address)
    (repo / "demo.mp4").write_text(content)
    if url == "in a message":
        thumbnails.generate_thumbnails_for_message("Here is the result: `./demo.mp4`", str(repo))
    else:
        assert (await client.get(url)).text == content  # like a damaged video
    assert asked == []
