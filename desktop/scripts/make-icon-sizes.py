"""Create desktop and web icon files from the rendered square master PNG.

Usage: python desktop/scripts/make-icon-sizes.py desktop/build/icon-master.png
Requires Pillow (installed in the project .venv).
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

from PIL import Image

DESKTOP_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = DESKTOP_DIR.parent
BUILD_DIR = DESKTOP_DIR / "build"
ASSETS_DIR = DESKTOP_DIR / "assets"
PUBLIC_DIR = REPO_ROOT / "frontend" / "public"

ICO_SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
WEB_ICO_SIZES = [(16, 16), (32, 32), (48, 48)]


def resized(master: Image.Image, size: int) -> Image.Image:
    return master.resize((size, size), Image.Resampling.LANCZOS)


def save_ico(master: Image.Image, destination: Path, sizes: list[tuple[int, int]]) -> None:
    master.save(destination, format="ICO", sizes=sizes)


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage: make-icon-sizes.py <master.png>")
    source = Path(sys.argv[1])
    master = Image.open(source).convert("RGBA")
    if master.width != master.height or master.width < 512:
        raise SystemExit(f"Expected a square master of at least 512 px, got {master.size}")

    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    PUBLIC_DIR.mkdir(parents=True, exist_ok=True)

    # Desktop packaging resources (tracked in assets/ so fresh clones can build).
    resized(master, 512).save(ASSETS_DIR / "icon.png", format="PNG", optimize=True)
    save_ico(master, ASSETS_DIR / "icon.ico", ICO_SIZES)

    # Runtime assets (window icon, loading screen).
    resized(master, 512).save(ASSETS_DIR / "icon.png", format="PNG", optimize=True)
    svg_source = ASSETS_DIR / "icon.svg"
    if not svg_source.exists():
        raise SystemExit(f"Missing icon source: {svg_source}")

    # Web UI icons (Vite copies frontend/public to frontend/dist).
    shutil.copyfile(svg_source, PUBLIC_DIR / "icon.svg")
    resized(master, 180).save(PUBLIC_DIR / "apple-touch-icon.png", format="PNG", optimize=True)
    resized(master, 192).save(PUBLIC_DIR / "icon-192.png", format="PNG", optimize=True)
    resized(master, 512).save(PUBLIC_DIR / "icon-512.png", format="PNG", optimize=True)
    save_ico(master, PUBLIC_DIR / "favicon.ico", WEB_ICO_SIZES)

    written = [
        BUILD_DIR / "icon-master.png",
        ASSETS_DIR / "icon.png",
        ASSETS_DIR / "icon.ico",
        PUBLIC_DIR / "icon.svg",
        PUBLIC_DIR / "apple-touch-icon.png",
        PUBLIC_DIR / "icon-192.png",
        PUBLIC_DIR / "icon-512.png",
        PUBLIC_DIR / "favicon.ico",
    ]
    for path in written:
        print(f"wrote {path.relative_to(REPO_ROOT)} ({path.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
