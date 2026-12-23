#!/usr/bin/env python3
"""Writes every picture of the logo: the SVG files and, from them, the PNG files and favicon.ico.

Needs rsvg-convert (package librsvg2-bin) and Pillow. After a change of the logo:
  .venv/bin/python tools/make_icons.py
"""
import io
import subprocess
from pathlib import Path

from PIL import Image

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
PUBLIC, ASSETS = FRONTEND / "public", FRONTEND / "src/assets"

CREAM, GREEN, ORANGE = "#F3EFE6", "#1F3D36", "#FF7A45"


def mark(squares, bubble=ORANGE):
    return (f'<rect x="29" y="29" width="28" height="28" rx="7" fill="{squares}"/>'
            f'<rect x="63" y="29" width="28" height="28" rx="7" fill="{squares}"/>'
            f'<rect x="29" y="63" width="28" height="28" rx="7" fill="{squares}"/>'
            f'<path d="M70 63h14a7 7 0 0 1 7 7v26.4a1.3 1.3 0 0 1-2.1 1L80.6 91H70a7 7 0 0 1-7-7V70a7 7 0 0 1 7-7z" fill="{bubble}"/>')


def svg(view, content):
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{view}">{content}</svg>'


def tile(radius, transform):
    return svg("0 0 120 120", f'<rect width="120" height="120" rx="{radius}" fill="{CREAM}"/><g transform="{transform}">{mark(GREEN)}</g>')


ICON = tile(27, "translate(0,-2)")
# iOS and Android cut the corners themselves. Android may cut a circle, so there the logo is smaller.
APPLE = tile(0, "translate(0,-2)")
MASKABLE = tile(0, "translate(60,58) scale(.9) translate(-60,-60)")
# Of a notification badge Android draws only what is not transparent, in one color.
BADGE = svg("22 25.5 76 76", mark("#fff", "#fff"))


def png(source, size):
    done = subprocess.run(["rsvg-convert", "-w", str(size), "-h", str(size)], input=source.encode(), stdout=subprocess.PIPE, check=True)
    return Image.open(io.BytesIO(done.stdout))


(ASSETS / "logo-light.svg").write_text(svg("26 27 68 73", f"<g>{mark(GREEN)}</g>"))
(ASSETS / "logo-dark.svg").write_text(svg("26 27 68 73", f"<g>{mark(CREAM)}</g>"))
(PUBLIC / "icon.svg").write_text(ICON)
(PUBLIC / "icon-mask.svg").write_text(MASKABLE)

for size in (64, 96, 128, 192, 256, 512):
    png(ICON, size).save(PUBLIC / f"icon-{size}.png", optimize=True)
for size in (16, 32):
    png(ICON, size).save(PUBLIC / f"favicon-{size}x{size}.png", optimize=True)
png(APPLE, 180).convert("RGB").save(PUBLIC / "apple-touch-icon.png", optimize=True)
png(MASKABLE, 512).convert("RGB").save(PUBLIC / "icon-mask.png", optimize=True)
png(BADGE, 96).save(PUBLIC / "badge-96.png", optimize=True)

small = [png(ICON, size) for size in (16, 32, 48)]
small[-1].save(PUBLIC / "favicon.ico", sizes=[i.size for i in small], append_images=small[:-1])
