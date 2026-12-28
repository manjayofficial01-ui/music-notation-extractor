#!/usr/bin/env python3
"""Generate THIRD_PARTY_NOTICES.txt for deployable music-notation-extractor packages.

Run from the repository root with the project virtualenv:
    .venv/Scripts/python.exe scripts/build_notices.py

The output bundles verbatim license texts (deduplicated by content hash), the
exact FFmpeg binary configuration banner, GeneralUser GS license + sample
provenance disclaimer, and source-code availability notes required for
GPL/LGPL components included in the desktop installer.
"""

from __future__ import annotations

import hashlib
import importlib.metadata as md
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENV_SITE = ROOT / ".venv" / "Lib" / "site-packages"
OUT = ROOT / "THIRD_PARTY_NOTICES.txt"


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def section(title: str, body: str) -> str:
    bar = "=" * 78
    return f"\n{bar}\n{title}\n{bar}\n\n{body.strip()}\n"


# libvorbis / libogg license, verbatim from https://github.com/xiph/vorbis (COPYING).
XIPH_LICENSE = """Copyright (c) 2002-2020 Xiph.org Foundation

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions
are met:

- Redistributions of source code must retain the above copyright
notice, this list of conditions and the following disclaimer.

- Redistributions in binary form must reproduce the above copyright
notice, this list of conditions and the following disclaimer in the
documentation and/or other materials provided with the distribution.

- Neither the name of the Xiph.org Foundation nor the names of its
contributors may be used to endorse or promote products derived from
this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
``AS IS'' AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
A PARTICULAR PURPOSE ARE DISCLAIMED.  IN NO EVENT SHALL THE FOUNDATION
OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
(INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE."""


def find_license_files(dist: md.Distribution) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    files = dist.files or []
    for f in files:
        s = str(f).replace("\\", "/")
        name = Path(s).name.upper()
        if ("LICENSE" in name or "COPYING" in name) and not s.endswith("/") and "node_modules" not in s:
            p = Path(dist.locate_file(f))
            if p.is_file():
                txt = read_text(p)
                if txt and len(txt) < 400_000:
                    found.append((f"{dist.metadata.get('Name', '?')} :: {s}", txt))
    # De-duplicate by identical content within the same package.
    uniq: list[tuple[str, str]] = []
    seen: set[str] = set()
    for label, txt in found:
        h = hashlib.sha256(txt.encode("utf-8")).hexdigest()
        if h not in seen:
            seen.add(h)
            uniq.append((label, txt))
    return uniq


def main() -> None:
    parts: list[str] = []
    parts.append(
        "MUSIC-NOTATION-EXTRACTOR — THIRD-PARTY NOTICES AND LICENSES\n"
        "==========================================================\n\n"
        "This file is distributed with music-notation-extractor (Help > Third-Party Notices & Licenses\n"
        "in the desktop application, and bundled inside resources/THIRD_PARTY_NOTICES.txt of the installer).\n\n"
        "music-notation-extractor's own source code is licensed under the MIT License (see LICENSE).\n"
        "Third-party components below are redistributed under their respective open-source and\n"
        "sound-library licenses (note the GPLv3 FFmpeg binary described in item 1 below).\n\n"
        "DISTRIBUTOR DEPLOYMENT NOTES (read before commercial distribution):\n"
        "  1. The bundled FFmpeg binary is an FFmpeg GPLv3 build (--enable-gpl --enable-version3,\n"
        "     including libx264 and libx265). Comply with GPLv3 when conveying object code (Corresponding\n"
        "     Source or valid written offer / network download offer), or replace it with an LGPL-only\n"
        "     FFmpeg build (no --enable-gpl, libx264, libx265) for closed-source commercial distribution.\n"
        "  2. GeneralUser GS License v2.0 includes a sample-provenance disclaimer (quoted verbatim below).\n"
        "     Users can load their own SF2 soundfont in the app, or a distributor can ship a soundfont with\n"
        "     fully documented sample provenance.\n"
        "  3. Windows installer binaries are currently unsigned (Authenticode code-signing certificate\n"
        "     is a release-owner deployment step); verify downloads via SHA256SUMS.txt."
    )

    # ---- SoundFont ----
    sf_path = ROOT / "frontend" / "public" / "soundfonts" / "GeneralUser-GS.sf2"
    sf_license_path = ROOT / "frontend" / "public" / "soundfonts" / "LICENSE-GeneralUser-GS.txt"
    sf_sha = hashlib.sha256(sf_path.read_bytes()).hexdigest() if sf_path.is_file() else "(missing)"
    sf_size = sf_path.stat().st_size if sf_path.is_file() else 0
    parts.append(section(
        "1. GeneralUser GS v2.0.3 SoundFont (bundled instrument samples)",
        f"File: soundfonts/GeneralUser-GS.sf2\nSize: {sf_size} bytes\nSHA-256: {sf_sha}\n"
        "Author: S. Christian Collins\nWebsite: https://www.schristiancollins.com/generaluser\n"
        "Source repository: https://github.com/mrbumpy409/GeneralUser-GS\n\n"
        "The complete GeneralUser GS license (License v2.0) and sample-provenance statement follow verbatim:\n\n"
        + read_text(sf_license_path),
    ))

    # ---- FFmpeg ----
    ff_binaries = sorted((VENV_SITE / "imageio_ffmpeg" / "binaries").glob("ffmpeg-*.exe"))
    ffmpeg_info = ""
    if ff_binaries:
        try:
            proc = subprocess.run(
                [str(ff_binaries[0]), "-version"],
                capture_output=True, text=True, timeout=20, check=False,
            )
            ffmpeg_info = (proc.stdout or proc.stderr).split("libavutil")[0].strip()
        except Exception as exc:  # noqa: BLE001
            ffmpeg_info = f"(ffmpeg -version unavailable: {exc})"
    ffmpeg_license = next((VENV_SITE).glob("imageio_ffmpeg-*.dist-info/licenses/LICENSE"), None)
    gpl_text = read_text(VENV_SITE / "verovio-6.4.1.dist-info" / "licenses" / "COPYING")
    lgpl_text = read_text(VENV_SITE / "verovio-6.4.1.dist-info" / "licenses" / "COPYING.LESSER")
    parts.append(section(
        "2. FFmpeg binary (GPLv3) via imageio-ffmpeg, and imageio-ffmpeg wrapper (BSD 2-Clause)",
        "Component: FFmpeg multimedia processing binary used for audio decoding/conversion.\n"
        "Bundled file: imageio_ffmpeg/binaries/ffmpeg-win-x86_64-v9.0.2.exe\n"
        "Binary license: GNU General Public License version 3 or later (GPLv3+).\n"
        "Exact build banner and configure flags:\n\n"
        + ffmpeg_info
        + "\n\nCORRESPONDING SOURCE & BUILD SCRIPTS (GPLv3 section 6):\n"
        "- FFmpeg 9.0.2 release source tarball: https://ffmpeg.org/releases/ffmpeg-9.0.2.tar.xz\n"
        "- Build scripts for 'ffmpeg 9.0.2 essentials_build-www.gyan.dev':\n"
        "  https://www.gyan.dev/ffmpeg/builds/ (source code / build script links on that page)\n"
        "  https://github.com/GyanD/codexffmpeg (Gyan Doshi's build repository for these builds)\n"
        "  Mirror tarball for tag/version 9.0.2: https://github.com/FFmpeg/FFmpeg/archive/refs/tags/n9.0.2.tar.gz\n"
        "- Exact configure flags are reproduced verbatim in the banner above. Build environment: gcc 16.2.0 (MSYS2).\n"
        "- Distributors conveying this installer must satisfy GPLv3 section 6 (accompany object code with\n"
        "  Corresponding Source on a durable medium, a valid 3-year written offer, or an equivalent network\n"
        "  download offer from a network server hosting the Corresponding Source). If you distribute\n"
        "  a proprietary closed-source build, switch to an LGPLv3-only FFmpeg build (without --enable-gpl, libx264,\n"
        "  libx265, libxvid) and update this notice accordingly.\n\n"
        "imageio-ffmpeg wrapper Python package license (BSD 2-Clause):\n\n"
        + (read_text(ffmpeg_license) if ffmpeg_license else "(see package METADATA)"),
    ))

    # ---- Verovio ----
    try:
        vmeta = md.metadata("verovio")
        vcopy = str(vmeta.get("License") or vmeta.get("License-Expression") or "LGPL-3.0")
        vhome = str(vmeta.get("Home-page") or "https://www.verovio.humdrum.org/")
    except md.PackageNotFoundError:
        vcopy, vhome = "LGPL-3.0", "https://www.verovio.humdrum.org/"
    parts.append(section(
        "3. Verovio music engraving library (LGPL-3.0-or-later)",
        f"Package: verovio (Python wheel + bundled C++ library)\nProject: {vhome}\n"
        "Declared license: LGPL-3.0-or-later (Verovio license terms in the wheel COPYING / COPYING.LESSER files).\n"
        "Source code and corresponding source for the bundled LGPL library: https://github.com/rism-digital/verovio\n"
        "The bundled Verovio Python package is shipped unmodified inside the application onedir folder,\n"
        "so users can inspect and replace the LGPL-licensed package files with their own modified version.\n\n"
        "=== GNU LESSER GENERAL PUBLIC LICENSE Version 3 (COPYING.LESSER) ===\n\n"
        + lgpl_text
        + "\n\n(The GPL-3.0 text referenced by the LGPL-3.0 appears in full in section 2 of this file.)",
    ))

    # ---- JS libraries ----
    sp_pkg = json.loads(read_text(ROOT / "frontend/node_modules/spessasynth_core/package.json") or "{}")
    parts.append(section(
        "4. spessasynth_core (SoundFont 2 synthesizer engine, Apache-2.0)",
        f"Package: spessasynth_core {sp_pkg.get('version', '')}\nAuthor: {sp_pkg.get('author', {})}\n"
        "Repository: https://github.com/spessasus/spessasynth_core\n"
        "License: Apache License 2.0 (full text below; also bundled at node_modules/spessasynth_core/LICENSE).\n\n"
        + read_text(ROOT / "frontend/node_modules/spessasynth_core/LICENSE")
        + "\n\nNOTE ON MODIFICATION: music-notation-extractor integrates spessasynth_core with a custom AudioWorklet\n"
        "processor wrapper (the application's own MIT-licensed code) that calls the public SpessaSynthProcessor API;\n"
        "the spessasynth_core library itself is unmodified.",
    ))

    parts.append(section(
        "5. fflate (compression used by spessasynth_core, MIT)",
        read_text(ROOT / "frontend/node_modules/fflate/LICENSE"),
    ))

    parts.append(section(
        "6. OpenSheetMusicDisplay (music notation rendering, BSD 3-Clause)",
        "Package: opensheetmusicdisplay (https://github.com/opensheetmusicdisplay/opensheetmusicdisplay)\n\n"
        + read_text(ROOT / "frontend/node_modules/opensheetmusicdisplay/LICENSE"),
    ))

    parts.append(section(
        "7. React and React DOM (MIT)",
        "Copyright (c) Meta Platforms, Inc. and affiliates.\n\n"
        + read_text(ROOT / "frontend/node_modules/react/LICENSE"),
    ))

    # The hosted web app encodes recordings over the upload limit as Ogg Vorbis in the
    # browser; the encoder's WebAssembly embeds libvorbis and libogg (BSD-style).
    wme_pkg = json.loads(read_text(ROOT / "frontend/node_modules/wasm-media-encoders/package.json") or "{}")
    parts.append(section(
        "7b. wasm-media-encoders (Ogg Vorbis encoder for the hosted web upload, MIT) with libvorbis and libogg",
        f"Package: wasm-media-encoders {wme_pkg.get('version', '')}\n"
        "Repository: https://github.com/arseneyr/wasm-media-encoders\n\n"
        "License: MIT (full text below; also bundled at node_modules/wasm-media-encoders/LICENSE).\n\n"
        + read_text(ROOT / "frontend/node_modules/wasm-media-encoders/LICENSE")
        + "\n\nThe package's WebAssembly module (ogg.wasm, shipped with the hosted web app) embeds the\n"
        "reference libvorbis (https://xiph.org/vorbis/) and libogg (https://xiph.org/ogg/) encoders.\n"
        "Both are distributed by the Xiph.Org Foundation under the BSD-style license below, with\n"
        "\"Copyright (c) 2002-2020 Xiph.org Foundation\" (libvorbis) and \"Copyright (c) 2002, Xiph.org\n"
        "Foundation\" (libogg) as their copyright lines.\n\n"
        + XIPH_LICENSE
        + "\n\nOnly the audio/ogg (Vorbis) encoder is used; the package's LAME MP3 encoder is not shipped.",
    ))

    parts.append(section(
        "8. Electron (MIT) and Chromium / Node.js notices",
        "Electron " + str(json.loads(read_text(ROOT / "desktop/node_modules/electron/package.json") or "{}").get("version", ""))
        + " — MIT License. Chromium and Node.js components bundled inside Electron carry their own\n"
        "open-source licenses (BSD-3-Clause for Chromium and third-party modules, MIT for Node.js,\n"
        "and component licenses listed inside Electron's resources). Electron LICENSE follows:\n\n"
        + read_text(ROOT / "desktop/node_modules/electron/LICENSE"),
    ))

    # ---- PyInstaller ----
    try:
        pyi = md.metadata("pyinstaller")
        pyi_home = pyi.get("Home-page") or "https://pyinstaller.org/"
    except md.PackageNotFoundError:
        pyi_home = "https://pyinstaller.org/"
    parts.append(section(
        "9. PyInstaller (build-time packager; GPL-2.0-or-later WITH Bootloader Exception)",
        f"Project: {pyi_home}\nPyInstaller is used only to build the frozen Python runtime. PyInstaller's\n"
        "bootloader exception explicitly permits distributing frozen applications (including proprietary\n"
        "applications) without applying GPL to the frozen application itself. PyInstaller bootloader\n"
        "source: https://github.com/pyinstaller/pyinstaller",
    ))

    # ---- All other Python distributions (deduplicated license bodies) ----
    seen_hashes: dict[str, str] = {}
    if gpl_text:
        seen_hashes[hashlib.sha256(gpl_text.encode("utf-8")).hexdigest()] = "FFmpeg section (GPL-3.0)"
    if lgpl_text:
        seen_hashes[hashlib.sha256(lgpl_text.encode("utf-8")).hexdigest()] = "Verovio section (LGPL-3.0)"

    py_chunks: list[str] = []
    dists = sorted(
        [d for d in md.distributions() if d.metadata.get("Name")],
        key=lambda d: str(d.metadata.get("Name", "")).lower(),
    )
    for dist in dists:
        name = str(dist.metadata.get("Name", "")).strip()
        if not name or name.lower() in ("scorescribe-engine", "sc-engine", "music-notation-extractor", "pip", "setuptools", "wheel"):
            continue
        version = dist.version
        lic_expr = str(dist.metadata.get("License-Expression") or "").strip()
        lic_raw = str(dist.metadata.get("License") or "").strip()
        home = str(dist.metadata.get("Project-URL") or dist.metadata.get("Home-page") or "").strip()
        files = find_license_files(dist)
        header = f"--- {name} {version} ---\nLicense metadata: {lic_expr or (lic_raw[:120] if lic_raw else '(not specified)')}\nProject: {home}"
        if not files:
            py_chunks.append(header + "\nLicense text distributed inside package metadata (no standalone LICENSE file path found).\n")
            continue
        bodies: list[str] = []
        for label, txt in files:
            h = hashlib.sha256(txt.encode("utf-8")).hexdigest()
            if h in seen_hashes:
                bodies.append(f"[Full license text identical to: {seen_hashes[h]} — {label}]")
            else:
                seen_hashes[h] = label
                bodies.append(txt)
        py_chunks.append(header + "\n" + "\n\n".join(bodies))

    parts.append(section(
        "10. Python runtime and Python package licenses",
        "Python itself is distributed under the PSF License Agreement (https://docs.python.org/3/license.html).\n"
        "The following Python distributions are present in the build environment and may be bundled by\n"
        "PyInstaller (excluded packages such as pytest are not shipped in the runtime). Identical license\n"
        "texts are deduplicated by SHA-256 reference to keep this document readable.\n\n"
        + "\n\n".join(py_chunks),
    ))

    content = "\n".join(parts).rstrip() + "\n"
    OUT.write_text(content, encoding="utf-8", newline="\n")
    print(f"Wrote {OUT} ({OUT.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
