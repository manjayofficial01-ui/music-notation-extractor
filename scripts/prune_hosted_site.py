#!/usr/bin/env python3
"""Remove files no hosted code path reads from the Python packages Vercel installs.

Vercel bundles every installed file of a Python function (and compiles it to
bytecode) under a 500 MB limit, and ``excludeFiles`` only reaches project files,
not installed packages. This runs from ``vercel.json``'s ``buildCommand`` after
``requirements.txt`` is installed and deletes what the hosted app never imports:

* music21's bundled corpus of reference scores and its optical-music-recognition data;
* the plotting stack music21's package metadata requires (matplotlib, fontTools,
  kiwisolver, contourpy, cycler, pyparsing, dateutil) and a few helpers it loads
  lazily or never (chardet, joblib, cloudpickle, jsonpickle);
* the test suites shipped inside the scipy and numpy wheels.

None of these is imported by transcription, score import, editing, engraving or
export; ``backend/tests/test_vercel_app.py`` (``test_needs_only_the_hosted_dependencies``
and the dependency tracking it is based on) keeps that true. music21 does import
PIL, requests, more_itertools, webcolors and packaging at start-up, so those stay.

Safety: it refuses to touch anything unless ``VERCEL=1`` is set (a Vercel build) or a
site-packages directory is named explicitly with ``--site``::

    python scripts/prune_hosted_site.py --site /path/to/site-packages
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

# Package directories no hosted code path imports.
PACKAGES = (
    "matplotlib", "mpl_toolkits", "fontTools", "contourpy", "kiwisolver", "cycler", "pyparsing",
    "dateutil", "chardet", "joblib", "cloudpickle", "jsonpickle", "music21/omr",
)
# Their ``*.dist-info`` directories (wheel metadata names differ from import names).
DIST_INFO_PREFIXES = (
    "matplotlib-", "mpl_toolkits-", "fonttools-", "contourpy-", "kiwisolver-", "cycler-",
    "pyparsing-", "python_dateutil-", "chardet-", "joblib-", "cloudpickle-", "jsonpickle-",
)
# Wheels that ship their test suites; ``tests`` directories are never imported at runtime.
TEST_ROOTS = ("scipy", "numpy")


def tree_size(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def prune(site: Path) -> int:
    """Delete the unused files under ``site``; returns the bytes removed."""
    targets: list[Path] = [site / name for name in PACKAGES]
    targets += [
        path for path in site.glob("*.dist-info")
        if any(path.name.lower().startswith(prefix) for prefix in DIST_INFO_PREFIXES)
    ]
    # Corpus collections (bach, beethoven, ...): the package's own modules at the top level stay.
    targets += [path for path in (site / "music21" / "corpus").glob("*") if path.is_dir()]
    for root in TEST_ROOTS:
        targets += [path for path in (site / root).rglob("tests") if path.is_dir() and path.name == "tests"]

    removed = 0
    for path in targets:
        if not path.is_dir():
            continue
        size = tree_size(path)
        shutil.rmtree(path, ignore_errors=True)
        if not path.exists():
            removed += size
            print(f"  pruned {path.relative_to(site).as_posix()} ({size / 1e6:.1f} MB)")

    # music21's ``__init__.py`` imports the omr package eagerly; once omr is pruned
    # that line would break every music21 import (a partially-initialized-module
    # ImportError at request time), so patch the line out with the package.
    omr_line = "from music21 import omr  # noqa: E402"
    init_py = site / "music21" / "__init__.py"
    if not (site / "music21" / "omr").exists() and init_py.is_file():
        text = init_py.read_text(encoding="utf-8")
        if omr_line in text:
            init_py.write_text(text.replace(omr_line + "\n", ""), encoding="utf-8")
            print("  patched music21/__init__.py: removed pruned omr import")

    return removed


def find_sites() -> list[Path]:
    """site-packages directories holding music21, wherever the Vercel build installed it."""
    roots = [
        Path(p) for p in (
            os.environ.get("VIRTUAL_ENV"), sys.prefix, os.getcwd(), "/tmp", "/opt", "/var/task", "/vercel",
        ) if p
    ]
    sites: dict[str, Path] = {}
    for root in roots:
        if not root.is_dir():
            continue
        base_depth = len(root.parts)
        for current, dirs, _files in os.walk(root):
            depth = len(Path(current).parts) - base_depth
            if depth > 8:
                dirs[:] = []
                continue
            dirs[:] = [d for d in dirs if d not in ("node_modules", ".git", "__pycache__")]
            if Path(current).name == "site-packages" and "music21" in dirs:
                sites.setdefault(current, Path(current))
            if Path(current).name == "site-packages":
                dirs[:] = []  # do not descend into packages
    return list(sites.values())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", help="a site-packages directory to prune (skips the Vercel-build check)")
    args = ap.parse_args()
    if args.site:
        sites = [Path(args.site)]
    elif os.environ.get("VERCEL") != "1":
        print("prune_hosted_site: not a Vercel build (VERCEL=1 unset); nothing to do.")
        return 0
    else:
        sites = find_sites()
        print(f"prune_hosted_site: virtual env {os.environ.get('VIRTUAL_ENV')!r}, sys.prefix {sys.prefix!r}, cwd {os.getcwd()!r}")
        print(f"prune_hosted_site: site-packages with music21: {[str(s) for s in sites] or 'none found'}")
    total = 0
    try:
        for site in sites:
            if not (site / "music21").is_dir():
                print(f"prune_hosted_site: {site} has no music21; skipped")
                continue
            total += prune(site)
    except Exception as exc:  # noqa: BLE001 - never fail the build; the size check reports instead
        print(f"prune_hosted_site: stopped after an error ({type(exc).__name__}: {exc}); "
              f"{total / 1e6:.1f} MB removed so far")
        return 0
    print(f"prune_hosted_site: removed {total / 1e6:.1f} MB in total")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
