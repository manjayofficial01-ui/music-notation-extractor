# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the music-notation-extractor backend runtime (Windows onedir).

Build from desktop/:  node scripts/build-backend.cjs
Output:               desktop/backend-dist/music-notation-extractor-backend/music-notation-extractor-backend.exe
"""

import os
from PyInstaller.utils.hooks import collect_all, collect_data_files

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

datas = []
binaries = []
hiddenimports = []

# Packages that load non-code assets at runtime.
for package in ("basic_pitch", "swift_f0", "verovio", "imageio_ffmpeg", "piano_transcription_inference", "torchlibrosa"):
    pkg_datas, pkg_binaries, pkg_hidden = collect_all(package)
    datas += pkg_datas
    binaries += pkg_binaries
    hiddenimports += pkg_hidden

# music21 reads some data files (instrument tables, musicxml schema, ...).
datas += collect_data_files(
    "music21",
    excludes=["**/__pycache__/**", "corpus/**", "**/corpus/**", "**/*.pyc"],
)

# Uvicorn selects its loop, HTTP and WebSocket implementations dynamically.
hiddenimports += [
    "app.main",
    "app.jobs",
    "app.config",
    "multipart",
    "python_multipart",
    "uvicorn.logging",
    "uvicorn.loops.auto",
    "uvicorn.loops.asyncio",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.http.httptools_impl",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.protocols.websockets.websockets_impl",
    "uvicorn.protocols.websockets.wsproto_impl",
    "uvicorn.lifespan.on",
    "uvicorn.lifespan.off",
    "sc_engine.pipeline",
    "sc_engine.notation",
    "sc_engine.export",
    "sc_engine.transcribe",
    "sc_engine.safe_checkpoint",
    "sc_engine.sargam",
    "sc_engine.timing",
    "sc_engine.synth",
    "swift_f0",
    "swift_f0.core",
    "swift_f0.music",
]

# Heavy frameworks not used by the desktop backend.
excludes = [
    "torchaudio",
    "torchvision",
    "tensorflow",
    "coremltools",
    "tflite_runtime",
    "tensorflow.lite",
    "IPython",
    "pytest",
    "tkinter",
    "setuptools._distutils",
]

a = Analysis(
    [os.path.join(ROOT, "backend", "serve.py")],
    pathex=[os.path.join(ROOT, "backend"), os.path.join(ROOT, "engine")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="music-notation-extractor-backend",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="music-notation-extractor-backend",
)
