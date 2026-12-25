"""File serving routes — project files, thumbnails, uploads."""

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
from contextlib import contextmanager, nullcontext

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

import brand
from config import UPLOADS_DIR
from database import get_db
from models import Project
from project_names import Folders
from project_scaffolder import link_out_of_project
from thumbnails import FEW_THREADS, ONLY_VIDEOS, new_file_for

logger = logging.getLogger("orchestrator")

router = APIRouter(tags=["files"])

_THUMB_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
# The same for Pillow, which goes by the content: it would give an EPS file named
# logo.png to Ghostscript.
_THUMB_IMAGE_FORMATS = ("PNG", "JPEG", "GIF", "WEBP")
_THUMB_VIDEO_EXTS = {".mp4", ".mov", ".webm", ".m4v"}
_MP4_COMPAT_LOCKS: dict[str, asyncio.Lock] = {}
# One video at a time, in 1080p and with few threads: that takes 0.6 GB of memory.
# A 4K video that stayed 4K took 3 GB, and longer.
_CONVERTING = asyncio.Semaphore(1)
_UP_TO_1080P = "scale='trunc(iw*min(1,1920/max(iw,ih))/2)*2':'trunc(ih*min(1,1920/max(iw,ih))/2)*2'"
_VIDEO_THUMB_LOCKS: dict[str, asyncio.Lock] = {}
_VIDEO_THUMBS = asyncio.Semaphore(4)  # at once; for a 4K video each takes 0.3 GB
_IMAGE_THUMB_LOCKS: dict[str, asyncio.Lock] = {}
# Thumbnail max edge 1200 (chat/lightbox). ?tile=1 instead gives a 400px
# center-cropped square for grid tiles (Assets view), which display it
# object-cover: a max-edge thumb of a wide chart would be upscaled there.
_THUMB_DEFAULT_W = 1200
_THUMB_TILE = 400


def _mp4_has_faststart(path: str) -> bool:
    """True if the mp4 has its moov atom before mdat (streamable layout).

    iOS Safari's <video> tag refuses to play HTTP-streamed mp4s where moov
    sits at the end — it can't locate the index without downloading the
    whole file first.
    """
    try:
        with open(path, "rb") as f:
            head = f.read(64 * 1024)
        moov = head.find(b"moov")
        mdat = head.find(b"mdat")
        if moov == -1:
            # moov not in the first 64 KB → definitely at the end
            return False
        if mdat == -1:
            return True
        return moov < mdat
    except OSError:
        return True  # don't try to remux on read errors


async def _probe_video(path: str) -> dict | None:
    """Returns first video stream's codec_name/profile/level/width/height,
    or None on probe failure (e.g. ffprobe missing, file unreadable)."""
    if not shutil.which("ffprobe"):
        return None
    try:
        cmd = ["ffprobe", "-v", "error", "-select_streams", "v:0",
               "-show_entries", "stream=codec_name,profile,level,width,height",
               "-of", "json", *ONLY_VIDEOS, path]
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        stdout, _ = await proc.communicate()
        if proc.returncode != 0:
            return None
        streams = (json.loads(stdout) or {}).get("streams") or []
        return streams[0] if streams else None
    except (OSError, ValueError, asyncio.CancelledError):
        return None


def _ios_can_decode(probe: dict | None, h264_level: int = 42) -> bool:
    """True if iOS Safari hardware decode is likely to accept this stream.

    H.264 hardware decode caps at level 5.2 (level_idc 52); we use 4.2
    as the conservative threshold so older iPads also play, unless the
    device can tell us that it didn't (`h264_level`). Odd dimensions
    occasionally trip the decoder even on supported codecs.
    """
    if not probe:
        return True  # probe unavailable — don't trigger expensive transcode
    codec = (probe.get("codec_name") or "").lower()
    if codec not in ("h264", "hevc"):
        return False
    try:
        level = int(probe.get("level") or 0)
        w = int(probe.get("width") or 0)
        h = int(probe.get("height") or 0)
    except (TypeError, ValueError):
        return False
    if w <= 0 or h <= 0 or w % 2 or h % 2:
        return False
    if codec == "h264" and level > h264_level:
        return False
    if codec == "hevc" and level > 156:  # HEVC level 5.2
        return False
    return True


@contextmanager
def _new_cache_file(dest: str):
    """new_file_for a file in .thumbcache, which is created if needed. If it is a
    link it could lead out of the project, and nothing is written."""
    folder = os.path.dirname(dest)
    os.makedirs(folder, exist_ok=True)
    if os.path.islink(folder):
        raise NotADirectoryError(f"{folder} is a link")
    with new_file_for(dest) as path:
        yield path


async def _ensure_ios_compat_mp4(full_path: str, convert: bool | None = None) -> str:
    """If `full_path` is an mp4 iOS Safari can't stream/decode, return a
    cached compatible copy. Falls back to `full_path` on errors.

    `convert` is what the device says: False, it will try the video itself,
    also a 4K one, and gets a 415 if there is no use in trying; True, it
    couldn't play it. Without it we have to guess.

    Two paths:
      - Remux (`-c copy`): codec/level/dims OK but moov is at the end —
        fast, lossless, just rewrites with `+faststart`.
      - Transcode (libx264 main@4.0): codec/level/dims unsupported by iOS
        hardware decode. Slower but produces a universally playable file.
    Result is cached next to the original under `.thumbcache/<name>.ios.mp4`,
    or `<name>.converted.ios.mp4` for a transcoded one.
    """
    is_compat = not convert and _ios_can_decode(await _probe_video(full_path), 42 if convert is None else 52)
    has_faststart = _mp4_has_faststart(full_path)
    if is_compat and has_faststart:
        return full_path
    if not shutil.which("ffmpeg"):
        return full_path
    if convert is False and not is_compat:
        raise HTTPException(status_code=415, detail="This video has to be converted first")

    cached = os.path.join(os.path.dirname(full_path), ".thumbcache",
                          os.path.basename(full_path) + (".ios.mp4" if is_compat else ".converted.ios.mp4"))
    try:
        if os.path.isfile(cached) and os.path.getmtime(cached) >= os.path.getmtime(full_path):
            return cached
    except OSError:
        pass

    lock = _MP4_COMPAT_LOCKS.setdefault(full_path, asyncio.Lock())
    async with lock:
        # Re-check after acquiring the lock — another request may have built it.
        try:
            if os.path.isfile(cached) and os.path.getmtime(cached) >= os.path.getmtime(full_path):
                return cached
        except OSError:
            pass

        try:
            with _new_cache_file(cached) as tmp:
                if is_compat:
                    cmd = ["ffmpeg", "-y", "-loglevel", "error", *ONLY_VIDEOS, "-i", full_path,
                           "-c", "copy", "-movflags", "+faststart", "-f", "mp4", tmp]
                else:
                    # libx264 main@4.0 + yuv420p covers every iOS device since
                    # iPhone 5s. Even-pixel scale guards against odd dimensions.
                    cmd = ["ffmpeg", "-y", "-loglevel", "error", *FEW_THREADS, *ONLY_VIDEOS, "-i", full_path,
                           "-c:v", "libx264", "-profile:v", "main", "-level:v", "4.0",
                           "-pix_fmt", "yuv420p", "-preset", "veryfast", *FEW_THREADS,
                           "-vf", _UP_TO_1080P,
                           "-c:a", "aac", "-b:a", "128k",
                           "-movflags", "+faststart", "-f", "mp4", tmp]
                async with nullcontext() if is_compat else _CONVERTING:
                    proc = await asyncio.create_subprocess_exec(
                        *cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                    _, stderr = await proc.communicate()
                if proc.returncode != 0 or not os.path.isfile(tmp):
                    logger.warning("ios-compat conversion failed for %s (transcode=%s): %s",
                                   full_path, not is_compat,
                                   stderr.decode("utf-8", "replace")[:300])
                    return full_path
                os.replace(tmp, cached)
                return cached
        except (OSError, asyncio.CancelledError) as e:
            logger.warning("ios-compat conversion error for %s: %s", full_path, e)
            return full_path


def _video_thumb_cmd(src: str, out: str, width: int, square: bool) -> list[str]:
    # -ss 0.5 picks an early non-black frame; scale caps the width (or fills
    # a width² square, center-cropped, for tiles).
    w = int(width)
    vf = (f"scale={w}:{w}:force_original_aspect_ratio=increase,crop={w}:{w}"
          if square else f"scale='min({w},iw)':-2")
    return ["ffmpeg", "-y", "-loglevel", "error", "-ss", "0.5",
            *FEW_THREADS, *ONLY_VIDEOS, "-i", src, "-frames:v", "1", "-vf", vf,
            "-q:v", "4", out]


async def _extract_video_thumb(src: str, dest: str, width: int = _THUMB_DEFAULT_W,
                              square: bool = False) -> str | None:
    """Extract a poster frame from a video file via ffmpeg, cache as JPEG.
    Returns the cache path on success, None on failure."""
    if not shutil.which("ffmpeg"):
        return None
    lock = _VIDEO_THUMB_LOCKS.setdefault(dest, asyncio.Lock())
    async with lock:
        try:
            if os.path.isfile(dest) and os.path.getmtime(dest) >= os.path.getmtime(src):
                return dest
        except OSError:
            pass
        try:
            with _new_cache_file(dest) as tmp:
                cmd = _video_thumb_cmd(src, tmp, width, square)
                async with _VIDEO_THUMBS:
                    proc = await asyncio.create_subprocess_exec(
                        *cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                    _, stderr = await proc.communicate()
                if proc.returncode != 0 or not os.path.isfile(tmp):
                    logger.debug("video thumb failed for %s: %s",
                                 src, stderr.decode("utf-8", "replace")[:200])
                    return None
                os.replace(tmp, dest)
                return dest
        except (OSError, asyncio.CancelledError) as e:
            logger.debug("video thumb error for %s: %s", src, e)
            return None


# Types a browser renders as an active document when a raw file URL is opened
# directly: agent-written HTML/SVG/XML would run script on the app's origin
# (where the session token lives). Served with a CSP sandbox (opaque origin)
# and nosniff. PDFs stay unsandboxed on purpose — Chrome's PDF viewer refuses
# to render a sandboxed PDF — as do images and videos.
_ACTIVE_CONTENT_TYPES = frozenset({
    "text/html", "application/xhtml+xml", "image/svg+xml",
    "text/xml", "application/xml", "text/xsl",
})


def _raw_file_headers(media_type: str) -> dict | None:
    mt = media_type.split(";")[0].strip().lower()
    if mt in _ACTIVE_CONTENT_TYPES or mt.endswith("+xml"):
        return {"Content-Security-Policy": "sandbox", "X-Content-Type-Options": "nosniff"}
    return None


def _serve_file_with_range(full_path: str, media_type: str, request: Request):
    """Return a FileResponse with built-in Range request support."""
    return FileResponse(full_path, media_type=media_type,
                        headers=_raw_file_headers(media_type))


def _is_outside_path(path: str) -> bool:
    """True for "/tmp/claude-1000/x.png", also without its leading slash (the
    URL has none): a folder of that name is really there on this machine."""
    top, _, rest = path.lstrip("/").partition("/")
    first, sep, _ = rest.partition("/")
    if top not in ("tmp", "home", "mnt", "media", "var", "opt", "Users", "Volumes", "private") or not sep:
        return False
    try:
        # listdir and not isdir: that would wait for a dead network mount
        return first in os.listdir("/" + top)
    except OSError:
        return False


def _file_in(base_dir: str, path: str) -> str | None:
    """The file at this path, if it is there and no link or ".." leads out of base_dir."""
    full_path = os.path.realpath(os.path.join(base_dir, path))
    return full_path if full_path.startswith(base_dir + os.sep) and os.path.isfile(full_path) else None


def _file_one_level_down(base_dir: str, path: str) -> str | None:
    """The same, with the path as seen from one of the folders in base_dir."""
    try:
        entries = os.listdir(base_dir)
    except OSError:  # its disk isn't mounted, for example
        return None
    for entry in entries:
        path_there = os.path.join(entry, path)
        # One look at the disk, _file_in takes several. It also finds "gone/../plot.png".
        if ".." in path or os.path.isfile(os.path.join(base_dir, path_there)):
            if found := _file_in(base_dir, path_there):
                return found
    return None


def _resolve_project_file(project: str, path: str, db, folders: Folders | None = None) -> str:
    """The file that a chat of this project means by a path, as its real place on the disk.

    Agents write "plots/loss.png", "shop/plots/loss.png" or the whole path, and the page
    sends that as it is, without the first slash. A whole path means the file there and no
    other: any folder of this computer can be called like a project.

    Raises HTTPException: 404 if there is no such file, 400 if the path leads out of the projects.
    """
    folders = folders or Folders.of(db)
    name = project if project in folders.paths else folders.names.get(project)
    if name not in folders.paths:
        raise HTTPException(status_code=404, detail=f"Project '{project}' not found")
    base_dir = folders.real(name)

    if link := re.match(r"/?api/files/[^/]+/(.+)", path):  # the address of a file
        if found := _file_in(base_dir, path.lstrip("/")):
            return found
        path = link.group(1)
    leads_out = not os.path.realpath(os.path.join(base_dir, path)).startswith(base_dir + os.sep)
    if path.startswith("~/"):
        path = os.path.expanduser(path)
    path = path.lstrip("/")

    def here(way: str) -> str | None:
        return _file_in(base_dir, way) or _file_one_level_down(base_dir, way)

    # As it is written, or where the whole path leads. The agent may also have been in a folder of the project.
    inside = folders.inside(path, name)
    owner = None if inside else folders.owner(path, but=name)
    if found := _file_in(base_dir, path) or (owner and _file_in(folders.real(owner[0]), owner[1])) or here(inside or path):
        return found
    # The name of the project counts after that: folders in it can be called the same.
    named = None if inside else folders.after_name(path, name)
    if named and (found := here(named)):
        return found
    # Or from another project? A path outside all projects isn't, like that of an agent's
    # scratch folder: chats are full of those, and to search every project took 20 ms each.
    if inside or not (owner or leads_out or _is_outside_path(path)):
        ways = [] if inside else [path]
        mine = inside or named
        if mine and "/" in mine:  # not "README.md" alone, which is in many projects
            ways.append(mine)
        for other in folders.paths:
            if other != name:
                other_base = folders.real(other)
                for way in ways:
                    if found := _file_in(other_base, way) or _file_one_level_down(other_base, way):
                        return found
    for way in folders.moved(path, name) if not (inside or owner) else ():
        if found := here(way):
            return found
    raise HTTPException(status_code=400 if leads_out and not inside else 404, detail="File not found")


def _write_bytes(path: str, data: bytes):
    with open(path, "wb") as f:
        f.write(data)


def _try_resolve(project: str, path: str, db, folders: Folders | None = None) -> str | None:
    """Non-raising version of _resolve_project_file. Returns abs path or None."""
    try:
        return _resolve_project_file(project, path, db, folders)
    except HTTPException:
        return None


# exists-batch probe cache. Every FilePreview mounts its own probe, so a chat
# page with many attachments fires 100+ POSTs at once, and a missing file
# makes _resolve_project_file walk every project directory. Results are
# cached briefly so repeats (re-mounts, other clients) cost nothing.
_EXISTS_CACHE: dict[str, tuple[float, dict]] = {}
_EXISTS_CACHE_TTL = 15.0
_EXISTS_CACHE_MAX = 5000


def _stat_items(items: list, db) -> list[dict]:
    """Synchronous body of files_exists_batch — runs in a worker thread."""
    import json
    import time as _time

    now = _time.monotonic()
    if len(_EXISTS_CACHE) > _EXISTS_CACHE_MAX:
        _EXISTS_CACHE.clear()
    folders = Folders.of(db)
    results = []
    for it in items:
        it = it or {}
        key = json.dumps(it, sort_keys=True)
        hit = _EXISTS_CACHE.get(key)
        if hit and hit[0] > now:
            results.append(hit[1])
            continue
        full = None
        if it.get("upload"):
            full = _find_upload(it["upload"], db)
        elif it.get("project") and it.get("path"):
            full = _try_resolve(it["project"], it["path"], db, folders)
        res = {"exists": False, "size": None, "mtime": None, "file": None}
        if full and os.path.isfile(full):
            try:
                st = os.stat(full)
                res = {"exists": True, "size": st.st_size, "mtime": st.st_mtime, "file": os.path.realpath(full)}
            except OSError:
                pass
        _EXISTS_CACHE[key] = (now + _EXISTS_CACHE_TTL, res)
        results.append(res)
    return results


@router.post("/api/files/exists-batch")
async def files_exists_batch(payload: dict, db: Session = Depends(get_db)):
    """Batch-probe file existence + stat for media URLs.

    Body: {"items": [{"project": str, "path": str} | {"upload": str}, ...]}
    Returns: {"results": [{"exists": bool, "size": int|null, "mtime": float|null, "file": str|null}, ...]}
    Order matches input order. `file` is the same for all ways to write the same file.

    The stat/resolve work is synchronous filesystem + DB access (p50 97 ms,
    p95 573 ms, 11k calls/day measured) — it runs in a worker thread so it
    no longer stalls every other request, including the chat polls.
    """
    items = payload.get("items") or []
    results = await asyncio.to_thread(_stat_items, items, db)
    return {"results": results}


@router.get("/api/files/{project}/{path:path}")
async def serve_project_file(project: str, path: str, request: Request,
                             download: bool = False, convert: bool | None = None,
                             db: Session = Depends(get_db)):
    """Serve a file from a project's directory (images, videos, etc.).
    `convert` is for videos: see _ensure_ios_compat_mp4."""
    import mimetypes
    full_path = _resolve_project_file(project, path, db)
    media_type = mimetypes.guess_type(full_path)[0] or "application/octet-stream"
    if download:
        return FileResponse(full_path, media_type=media_type,
                            filename=os.path.basename(full_path),
                            headers=_raw_file_headers(media_type))
    # iOS Safari needs moov-at-front mp4 to stream and rejects H.264 levels
    # above ~5.2 — remux or transcode on demand, with on-disk caching.
    if media_type == "video/mp4":
        full_path = await _ensure_ios_compat_mp4(full_path, convert)
    return _serve_file_with_range(full_path, media_type, request)


def _render_image_thumb(src: str, dest: str, width: int, square: bool = False) -> None:
    """Pillow resize → JPEG q80 (EXIF-rotated), written via tmp + replace so
    a concurrent reader never sees a partial file. Runs in a worker thread.
    ``square`` center-crops to a width² square (never upscaled)."""
    from PIL import Image, ImageOps
    with _new_cache_file(dest) as tmp:
        with Image.open(src, formats=_THUMB_IMAGE_FORMATS) as img:
            img = ImageOps.exif_transpose(img)
            if square:
                side = min(width, img.width, img.height)
                img = ImageOps.fit(img, (side, side), Image.LANCZOS)
            else:
                img.thumbnail((width, width))
            if img.mode in ("RGBA", "P", "LA"):
                img = img.convert("RGB")
            img.save(tmp, "JPEG", quality=80)
        os.replace(tmp, dest)


async def _image_thumb(src: str, dest: str, width: int, square: bool = False) -> str | None:
    lock = _IMAGE_THUMB_LOCKS.setdefault(dest, asyncio.Lock())
    async with lock:
        try:
            if os.path.isfile(dest) and os.path.getmtime(dest) >= os.path.getmtime(src):
                return dest
        except OSError:
            pass
        try:
            await asyncio.to_thread(_render_image_thumb, src, dest, width, square)
            return dest
        except Exception as e:  # noqa: BLE001 — incl. PIL DecompressionBombError; serve original
            logger.debug("Thumbnail generation failed for %s: %s", src, e)
            return None


def _thumb_cache_path(full_path: str, tile: bool) -> str:
    """.thumbcache/<filename>.thumb.jpg next to the original
    (<filename>.tile400.thumb.jpg for the grid tile)."""
    suffix = f".tile{_THUMB_TILE}.thumb.jpg" if tile else ".thumb.jpg"
    return os.path.join(os.path.dirname(full_path), ".thumbcache",
                        os.path.basename(full_path) + suffix)


def warm_tile_thumb(full_path: str) -> bool:
    """Render the grid-tile thumbnail before anyone asks for it, so a big
    image / video doesn't stall its tile on first view. Blocking — for
    background threads. Returns True if a thumbnail was written; raises on
    decode errors (the caller logs and moves on)."""
    ext = os.path.splitext(full_path)[1].lower()
    if ext not in _THUMB_IMAGE_EXTS and ext not in _THUMB_VIDEO_EXTS:
        return False
    dest = _thumb_cache_path(full_path, tile=True)
    try:
        if os.path.isfile(dest) and os.path.getmtime(dest) >= os.path.getmtime(full_path):
            return False
    except OSError:
        return False
    if ext in _THUMB_IMAGE_EXTS:
        _render_image_thumb(full_path, dest, _THUMB_TILE, square=True)
        return True
    if not shutil.which("ffmpeg"):
        return False
    with _new_cache_file(dest) as tmp:
        r = subprocess.run(_video_thumb_cmd(full_path, tmp, _THUMB_TILE, True),
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=60)
        if r.returncode != 0 or not os.path.isfile(tmp):
            return False
        os.replace(tmp, dest)
        return True


@router.get("/api/thumbs/{project}/{path:path}")
async def serve_thumbnail(project: str, path: str, request: Request, tile: bool = False,
                          db: Session = Depends(get_db)):
    """Serve a resized thumbnail (JPEG q80) with filesystem caching.

    Max edge 1200px by default; ``?tile=1`` gives the square grid-tile crop
    (cached separately). Unsupported types are served as the original file.
    """
    import mimetypes
    full_path = _resolve_project_file(project, path, db)
    width = _THUMB_TILE if tile else _THUMB_DEFAULT_W

    _, ext = os.path.splitext(full_path)
    ext = ext.lower()
    is_image = ext in _THUMB_IMAGE_EXTS
    is_video = ext in _THUMB_VIDEO_EXTS
    if not (is_image or is_video):
        media_type = mimetypes.guess_type(full_path)[0] or "application/octet-stream"
        return _serve_file_with_range(full_path, media_type, request)

    thumb_file = _thumb_cache_path(full_path, tile)

    try:
        if os.path.isfile(thumb_file) and os.path.getmtime(thumb_file) >= os.path.getmtime(full_path):
            return FileResponse(thumb_file, media_type="image/jpeg")
    except OSError:
        pass

    if is_video:
        thumb = await _extract_video_thumb(full_path, thumb_file, width, tile)
    else:
        thumb = await _image_thumb(full_path, thumb_file, width, tile)
    if thumb:
        return FileResponse(thumb, media_type="image/jpeg")
    media_type = mimetypes.guess_type(full_path)[0] or "application/octet-stream"
    return _serve_file_with_range(full_path, media_type, request)


@router.post("/api/upload")
async def upload_file(request: Request, db: Session = Depends(get_db)):
    """Upload a file (multipart form data). Returns filename, original_name, path, size.

    Accepts an optional ``project`` multipart field.  When a known project
    is given and its directory exists, the file is stored inside
    ``<project>/.tidier/uploads/`` so it travels with the project.
    Otherwise falls back to the global ``UPLOADS_DIR``.
    """
    from uuid import uuid4

    form = await request.form()
    file = form.get("file")
    if not file:
        raise HTTPException(status_code=400, detail="No file provided")

    content = await file.read()

    # Sanitize original filename
    original_name = os.path.basename(file.filename or "upload")
    original_name = re.sub(r'[^\w.\- ]', '_', original_name)
    unique_name = f"{uuid4().hex[:12]}_{original_name}"

    # Resolve destination: per-project or global
    project_name = form.get("project")
    storage = "global"
    resolved_project = None

    if project_name:
        proj = db.query(Project).filter(Project.name == str(project_name)).first()
        folder = brand.NOW.uploads
        if proj and os.path.isdir(proj.path) and not link_out_of_project(proj.path, folder):
            dest_dir = os.path.join(proj.path, folder)
            os.makedirs(dest_dir, exist_ok=True)
            storage = "project"
            resolved_project = proj.name

            # Best-effort git exclude (non-blocking)
            proj_path = proj.path
            async def _exclude():
                from uploads import ensure_git_exclude
                await asyncio.to_thread(ensure_git_exclude, proj_path)
            asyncio.ensure_future(_exclude())
        else:
            logger.debug("upload: project %r not found, gone or linked elsewhere, using global dir", project_name)

    if storage == "global":
        dest_dir = UPLOADS_DIR
        os.makedirs(dest_dir, exist_ok=True)

    dest = os.path.join(dest_dir, unique_name)

    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, lambda: _write_bytes(dest, content))

    # An attachment in a synced project should reach Dropbox promptly rather
    # than on the next scheduled check.
    if storage == "project" and getattr(proj, "dropbox_sync", False):
        try:
            from dropbox_sync.engine import request_check, UPLOAD_DEBOUNCE_SECONDS
            request_check(UPLOAD_DEBOUNCE_SECONDS, project=proj.name)
        except Exception:
            logger.debug("dropbox check request failed", exc_info=True)

    return {
        "filename": unique_name,
        "original_name": original_name,
        "path": dest,
        "size": len(content),
        "project": resolved_project,
        "storage": storage,
    }


def _find_upload(filename: str, db) -> str | None:
    """Locate an upload by its unique filename.

    Looks in the global uploads dir first, then in the uploads folders of
    every project — so links built from just the filename (older bundles,
    cached pages) keep working for project-stored attachments.
    """
    safe_name = os.path.basename(filename)
    if not safe_name:
        return None
    cand = os.path.join(UPLOADS_DIR, safe_name)
    if os.path.isfile(cand):
        return cand
    for proj in db.query(Project).all():
        for b in brand.ALL:
            cand = os.path.join(proj.path, b.uploads, safe_name)
            if os.path.isfile(cand):
                return cand
    return None


_ATTACHED = re.compile(r"(?<=\[Attached file: )[^\]\n]+(?=\])")


def with_attached_files_now(db, text: str) -> str:
    """The text of a message or a task that can be older than the place of the files attached to
    it: the folder of the project was renamed since, or the app. An agent opens them by this path."""
    return _ATTACHED.sub(lambda at: at[0] if os.path.exists(at[0]) else _find_upload(at[0], db) or at[0], text or "")


@router.get("/api/uploads/{filename}")
async def serve_upload(filename: str, request: Request, db: Session = Depends(get_db)):
    """Serve an uploaded file (global dir or any project's .tidier/uploads)."""
    import mimetypes
    full_path = _find_upload(filename, db)
    if not full_path:
        raise HTTPException(status_code=404, detail="File not found")
    media_type = mimetypes.guess_type(full_path)[0] or "application/octet-stream"
    return _serve_file_with_range(full_path, media_type, request)
