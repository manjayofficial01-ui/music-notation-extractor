# music-notation-extractor

[![MITNC-1.0 License](https://img.shields.io/badge/license-MITNC--1.0-blue.svg)](LICENSE)
[![Web App](https://img.shields.io/badge/web-live-brightgreen.svg)](https://music-notation-extractor.vercel.app)
[![Release](https://img.shields.io/badge/release-0.10.0-teal.svg)](https://github.com/manjayofficial01-ui/music-notation-extractor/releases)
[![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey.svg)](#installation)

🇳🇵 Made in Nepal by ViboCoder — Manjay Dongol

- **Author / VibeCoder:** Manjay Dongol
- **Country:** Nepal 🇳🇵
- **GitHub Profile:** <https://github.com/manjayofficial01-ui>
- **Web App:** <https://music-notation-extractor.vercel.app> — hosted on Vercel ([Installation → Web (hosted)](#web-hosted))
- **Repository:** <https://github.com/manjayofficial01-ui/music-notation-extractor>

**music-notation-extractor** (version **0.10.0**) turns solo-piano or monophonic melody recordings, audio/video files, MIDI and MusicXML into sheet music you can inspect, edit, re-check and export — in the [live hosted web app](https://music-notation-extractor.vercel.app), in a local browser, or offline in the desktop app. It combines ONNX transcription (Basic Pitch for piano, SwiftF0 for monophonic melody), timing/meter/key estimation, engraving with Verovio (and music21 in the desktop/local engine), a full **Score Studio** score editor, **Sa Re Ga Ma (Sargam)** notation for Indian melody, sampled **SoundFont 2** playback with natural WAV rendering, and a **47-rule music-theory checker** with safe, undoable auto-fix. Desktop and local-web runs are 100% offline; the hosted web app sends only short audio clips to serverless functions for transcription and stores your scores in your browser.

## Features

- **Audio & video → sheet music (100% local in desktop/local web):** transcribe WAV, MP3, FLAC, M4A, OGG and audio extracted from MP4, MOV, MKV, WEBM (up to 500 MB). Solo piano defaults to a **high-resolution piano model** (Kong et al. 2021, MIT — notes, velocity and sustain-pedal intervals; ~20× slower on CPU, one-time 172 MB model download verified by SHA-256) with **Basic Pitch** (`basic_pitch`, Apache-2.0) as the lightweight option, and **SwiftF0** (`swift_f0`, MIT) handles monophonic melody. On a real Disklavier recording (MAESTRO test split) the high-resolution engine matched 92% of attacks (F1) against 45% for Basic Pitch. The hosted web app accepts the same formats for clips up to 3 minutes — files over 4 MB are converted to mono WAV/Ogg in your browser first — and runs the desktop's own pipeline on Vercel serverless CPU, so results match. Optional key and meter hints are applied *before* analysis, and experimental piano **Refine note endings** adjusts uncertain release times from audio decay (preserving original seconds in `note_events.json`).
- **Engraving & exports:** MusicXML 4.0 (`.musicxml`), PDF, quantized score MIDI (`.mid`), unquantized performance MIDI, beat-grid `timing.csv`, `score_map.json`, `score_doc.json`, and offline **Natural audio (WAV)** rendering. Engraving templates support A4/Letter page size, orientation, margins, staff/system spacing, bars per system, four presets, system breaks, and an **Engraved** page-proof view with publication preflight.
- **Score Studio (full score editing):** editable `score_doc` for detected, imported and template scores with 10 built-in templates (Blank piano, Solo melody, Piano sketch, SATB choir, String quartet, Rock band, Indian melody, Scale practice, Meter study, Lead sheet). Edit notes, chords, rests, ties, slurs, articulations, lyrics, dynamics, hairpins, text directions, chord symbols, tempo changes, keys, meters, repeats, measures, parts, instrument transposition and stereo pan — with keyboard note input, whole-score transpose, and **undo/redo**.
- **High-fidelity MusicXML/MXL/MIDI import:** native MusicXML/MXL parsing preserves multiple parts (no flattening to one piano part), staves/clefs, `<transpose>` (including explicit `0`), written enharmonic spelling, unmerged ties, slurs, `<wedge>` hairpins, dynamics, text/tempo directions, repeats, articulations, lyrics and `<harmony>` chords (falls back cleanly to the legacy event rebuild when manual meter/key/tempo overrides are requested).
- **Music theory re-check & auto-fix:** 47 rules across 10 categories (**34 auto-fixable**) covering keys and key signatures, enharmonic spelling, `<alter>` vs `<accidental>` state, meters and metric grouping, ties vs slurs, canonical `<transpose>`, transposing concert-key sync, chord symbols and basic counterpoint advisories. Available in **Score Studio → Theory** (Re-check now, severity cards, category filter, "Go to m.N" navigation, Auto-fix and Studio Undo), CLI (`theory-check`) and HTTP API (`/api/jobs/{id}/theory-check`, `/api/theory-check`).
- **Direct MusicXML auto-fix beyond accidentals:** in addition to `<accidental>` glyphs and canonical `<transpose>`, XML auto-fix safely inserts/repairs missing or invalid `<divisions>`, removes unmatched `<slur>` starts/stops and dangling `<tie>`/`<tied>` markers — never changing `<pitch>` or `<duration>`, and strictly idempotent.
- **Sargam (Sa Re Ga Ma) & Indian melody tools:** Sargam sheet with movable Sa (estimated tonic confidence or manual override), 10 thaats + chromatic scale template, komal/tivra marks, octave dots and TXT export. Engine/API layers also provide 22-shruti cents reference, ornament detection (meend, gamaka, andolan, khatka, kan), 9 tala templates and 28 raga *ranked candidates* with transparent evidence (research-level, not guaranteed identification). See [`docs/research/INDIAN_SARGAM.md`](docs/research/INDIAN_SARGAM.md) and [`engine/sc_engine/indian_classical.py`](engine/sc_engine/indian_classical.py).
- **Natural SoundFont playback & practice tools:** GeneralUser GS (287 presets) rendered through `spessasynth_core` inside a custom AudioWorklet, with human phrasing, chord roll, syncopated sustain pedal on acoustic piano, stage pan, reverb/chorus, custom `.sf2` picker, 0.5×–1.0× pitch-preserving playback speed, measure loop, metronome (compound-meter groupings), count-in, **Practice** retrieval drill and a pianist-focused three-line rolling sheet.
- **Deeper analysis & interop APIs (0.9.0):** acoustic recording diagnostics (`/acoustic`: SNR, noise floor, clipping, DC offset, rumble, reverberation proxy and conservative mic cleanup), local DSP HPSS/spectral stem separation with multi-part assembly (`engine/sc_engine/separate.py`, clearly labelled with its limitations), heuristic sustain-pedal proxy (`pedal.py` tagged with provenance), harmonic analysis (`/harmony`: extended chords, Roman numerals, cadences, modulation, non-chord tones and counterpoint checks), and standards interoperability verification (`/interop`: MusicXML/MXL/MIDI round-trip checks plus detection of locally installed MuseScore/LilyPond binaries).
- **CLI & batch workflows:** `sscribe` (also installed as `music-notation-extractor`) supports `run`, `transcribe`, `notate`, `import`, `batch`, `evaluate`, `backends` and `theory-check` (with `--fix`, `--in-place`, `--strict`, `--categories`).
- **MCP server for AI assistants:** [`mcp/server.py`](mcp/README.md) exposes 12 local, offline tools over stdio (JSON-RPC 2.0) — transcription, score import, templates, score ops, 47-rule theory check and auto-fix, harmony, Sargam, acoustic diagnostics and MusicXML/PDF/MIDI export — so WorkBuddy, Claude Desktop, Cursor, VS Code and other MCP clients can drive the engine directly. Zero extra Python dependencies; `node mcp/install.mjs` registers it across IDEs.

**Honest accuracy scope:** synthetic-fixture benchmarks are joined by a first real-recording measurement ([`docs/research/DETECTION_ENGINE_010.md`](docs/research/DETECTION_ENGINE_010.md), [`2026-12-28-engine-comparison.json`](docs/research/2026-12-28-engine-comparison.json)): on a held-out MAESTRO v3 test clip the high-resolution piano engine scored attack F1 0.9211 / full-note F1 0.3271 (Basic Pitch: 0.4469 / 0.0782). On the synthetic evaluation set the previous refined Basic Pitch pipeline scores full-note F1 0.7333, the high-resolution engine 0.8433; SwiftF0 matched 30/30 attacks and 28/30 releases on two synthetic melodies. Real recordings, sustain pedal, noisy rooms, octave doubling and full mixes still require human review. Automatic meter classification focuses on 3/4 vs 4/4 (use the meter hint for other meters). See [`docs/research/AUDIO_TO_SCORE_080.md`](docs/research/AUDIO_TO_SCORE_080.md) and [`docs/research/MUSIC_THEORY_AND_NOTATION_RULES.md`](docs/research/MUSIC_THEORY_AND_NOTATION_RULES.md).

## Screenshots

![music-notation-extractor home with local upload, recent sheets and template entry](docs/screenshots/01-home.png)

![Transcribed solo piano score in the review workspace with transport and chord symbols](docs/screenshots/02-score-review.png)

![Score Studio note editor beside the live sheet](docs/screenshots/03-studio-editor.png)

![Theory re-check tab with severity cards, category filter and Go-to-measure finding details](docs/screenshots/04-theory-check.png)

![Sargam (Sa Re Ga Ma) sheet with movable Sa and thaat selectors](docs/screenshots/05-sargam-sheet.png)

## Installation

### Desktop

1. Open [**GitHub Releases**](https://github.com/manjayofficial01-ui/music-notation-extractor/releases) and download **`music-notation-extractor-Setup-0.10.0.exe`** (Windows x64).
2. Run the installer (non-one-click NSIS wizard; you can choose the install folder) and launch **`music-notation-extractor`** from the Start menu or desktop shortcut.
3. The installer bundles the local FastAPI backend runtime, Basic Pitch and SwiftF0 ONNX models, the high-resolution piano engine, Verovio, music21 and the GeneralUser GS SoundFont — transcription and playback work offline after installation. The high-resolution piano checkpoint ships inside the installer; without it (source installs), the upload panel offers a one-time verified download, or run `sscribe backends --download-piano`.

Verified build details for `music-notation-extractor-Setup-0.10.0.exe`:
- Size: **423,638,724 bytes** (~404.0 MiB)
- SHA-256: `bd359e3ff83c2ca6c1447fd4dfd1e86ba52c736b30071756cf4dab94191e6fb0`
- The installer is **unsigned**: Windows SmartScreen will show a warning ("More info → Run anyway").
- `THIRD_PARTY_NOTICES.txt` is bundled in `resources/` and opens from **Help → Third-Party Notices & Licenses**.

### Web (hosted)

Open **[music-notation-extractor.vercel.app](https://music-notation-extractor.vercel.app)** in any modern browser — no install or account required. It is a real functional build of the same React UI and core notation engine, backed by stateless Vercel Python serverless functions (`app.py`, `web_backend/`):

- **Supported uploads:** WAV, MP3, FLAC, M4A, OGG and video (MP4, MOV, MKV, WebM) for clips up to **3 minutes**; plus MIDI (`.mid`, `.midi`) and MusicXML (`.musicxml`, `.xml`, `.mxl`) score imports. Hosted requests are capped at 4.5 MB, so a recording over 4 MB is first converted to mono in your browser — a lossless 16-bit WAV when it fits, otherwise Ogg Vorbis — at the file's own sample rate (never resampled there); anything smaller is uploaded untouched.
- **Same results as the desktop app:** the function runs the desktop's own pipeline and score importer — the same bundled FFmpeg decode, the same note-detection weights, the same music21 notation and Verovio/ReportLab exports — so the score document, the MusicXML the sheet is drawn from, both MIDI files and the PDF match the desktop's. `scripts/test_web_parity.py` measures this against both real entrypoints (see [Validation](docs/product/VALIDATION.md)).
- **Everything else works:** Basic Pitch transcription, SwiftF0 Indian melody mode, Score Studio editing with undo/redo, Sargam sheet + TXT export, Engraved page proof, 47-rule theory re-check & auto-fix, SoundFont playback, MusicXML/PDF/MIDI downloads and Natural audio (WAV) rendering.
- **Privacy on hosted web:** your uploaded audio clip is sent to the serverless backend only for transcription; generated scores, note events and your original audio stay in **this browser's IndexedDB** until you delete them. No accounts, no server-side job history.
- **Need more?** For recordings over 3 minutes or 200 MB, stem separation, the ByteDance piano candidate, or 100% offline processing, use the [Desktop](#desktop) or [Web (local browser)](#web-local-browser) version.

### Web (local browser)

The web interface is served by the local **FastAPI** backend and runs in any modern browser on the same machine. This is the **100% offline** browser option: transcription, engraving, PDF rendering and audio analysis all run in the local Python engine (CPU ONNX inference, Verovio, music21, FFmpeg).

Prerequisites:
- **Python 3.11 or 3.12** (tested on Python 3.12.14)
- **Node.js 20+** (for building the frontend)
- **FFmpeg** — found automatically via `SC_FFMPEG`, `ffmpeg` on `PATH`, or the binary bundled by the `imageio-ffmpeg` wheel (installed automatically)

Steps (bash / Git Bash — on Windows PowerShell activate with `.venv\Scripts\Activate.ps1`; on macOS/Linux activate with `source .venv/bin/activate`):

```bash
git clone https://github.com/manjayofficial01-ui/music-notation-extractor.git
cd music-notation-extractor

python -m venv .venv
source .venv/Scripts/activate   # Windows Git Bash (macOS/Linux: source .venv/bin/activate)

python -m pip install -U pip "setuptools<81"
python -m pip install -e "engine[dev]"
python -m pip install -r backend/requirements.txt

cd frontend
npm ci
npm run build
cd ..
```

Start the server from the repository root:

```bash
# macOS/Linux
./.venv/bin/python backend/serve.py

# Windows
.venv\Scripts\python.exe backend/serve.py
```

Then open `http://127.0.0.1:8000` in your browser (bound to loopback only; port configurable with `SC_PORT`). Runtime job files are stored under `data/` in the repo root unless `SC_DATA_DIR` is set.

> Using `uv` instead of `venv`? Run `uv venv --python 3.12 .venv` and `uv pip install --python .venv/Scripts/python.exe -e "engine[dev]" -r backend/requirements.txt` (uv-created environments may not include `pip` by default). If `basic-pitch` pulls conflicting dependency extras on your platform, install it with `--no-deps` and install its runtime requirements (`onnxruntime`, `librosa`, `resampy`, `pretty_midi`, `mido`, `scikit-learn`, `soundfile`, `scipy`, `numpy`) explicitly.

### From source (development & CLI)

With `.venv` active and dependencies installed as above:

```bash
# Run engine and backend test suites in separate invocations (their conftest names overlap):
(cd engine && python -m pytest -p no:warnings)
(cd backend && python -m pytest)

# CLI — both entry names call the same engine CLI:
sscribe backends
sscribe backends --download-piano   # one-time fetch of the high-resolution piano model (~172 MB, SHA-256 verified)
music-notation-extractor run engine/fixtures/eval/eval_01_minuet_c.wav --out data/my_run

# Frontend hot-reload development server (proxies /api to port 8000):
# Terminal 1 (backend on port 8000):
python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
# Terminal 2 (frontend dev server on port 5173):
cd frontend && npm ci && npm run dev

# Electron desktop window in development (uses frontend/dist and .venv backend):
cd desktop && npm ci && npm start
```

Optional ByteDance high-resolution piano candidate (`engine[piano-candidate]`) is disabled until its PyTorch checkpoint is placed at `~/piano_transcription_inference_data/note_F1=0.9677_pedal_F1=0.9186.pth` or `SC_PIANO_CHECKPOINT` is set; `sscribe backends` reports availability truthfully.

## Usage

1. **Upload or import:** drop a solo-piano/melody audio or video file into **Drop a piano or melody recording here**, or use **Import a score file** for MIDI (`.mid`, `.midi`) or MusicXML (`.musicxml`, `.xml`, `.mxl`). You can also pick one of the **10 templates** and click **Create**.
2. **Choose mode & hints:** select **Solo piano**, **Indian melody (Sa Re Ga Ma)** (SwiftF0 monophonic) or **Other — experimental**. Optionally choose a **Key hint** and **Meter hint** and toggle **Refine note endings**, then click **Analyze recording**.
3. **Review the sheet:** click a notehead to inspect/edit it. Switch between **Staff**, **Sargam** (Sa and scale selectors + TXT export) and **Engraved** (print-accurate page proof). Use **Staff tools** (top right) for Notes, Score settings, Export and Details; re-engraving applies meter/key/tempo/grid overrides without re-running detection.
4. **Listen & practise:** press **Play** with **Original** (pitch-preserving 0.5×–1.0× speed of the recording) or **Natural score** (SoundFont synthesis with human phrasing). Open **Sound** for reverb, pedal and humanize controls; use **Loop**, **Metronome**, **Count-in** and Studio's **Practice** tab to drill one measure.
5. **Edit in Score Studio:** click **Studio** to edit notes (`A–G`, digits for duration, `.` dotted, `Shift+letter` chord, `R` repeat, `0` rest, `T` tie), marks, slurs, dynamics, hairpins, lyrics, chord symbols, measures and parts. Use **Undo / Redo** in the Studio header. In **Engrave**, apply page layout presets and run publication preflight.
6. **Run the music-theory re-check:** open **Studio → Theory** and click **Re-check now**. Filter by severity summary cards or category, expand a finding and click **Go to m.N** to jump straight to the measure/note. Click **Auto-fix safe issues** to apply only non-destructive, theory-valid repairs — **Undo** restores the previous score. Engine analysis endpoints (`/harmony`, `/acoustic`, `/interop`, `/indian`) are also available under `/api/jobs/{id}/...`.
7. **Export:** open **Export** to download MusicXML, PDF, score MIDI, performance MIDI, Natural audio (`.wav`), `timing.csv` or `score_doc.json` (Sargam TXT is exported from the Sargam view).
8. **CLI examples (with `.venv` active):**

   ```bash
   sscribe run input.wav --out data/my_run
   sscribe run melody.wav --key "G major" --time-signature 3/4 --out data/my_run
   sscribe run input.wav --no-refine-offsets --out data/raw_timing
   sscribe batch engine/fixtures/dev engine/fixtures/eval --out data/batch_runs
   sscribe import score.musicxml --out data/imported
   sscribe theory-check data/my_run --strict
   sscribe theory-check score.musicxml --fix --out fixed.musicxml
   sscribe theory-check score.musicxml --fix --in-place --categories meter_barline,slurs,ties
   ```

9. **Drive the app from an AI assistant (MCP):** register the local stdio server with `node mcp/install.mjs` (or paste the JSON snippet from [`mcp/README.md`](mcp/README.md) into your IDE's MCP config), then ask the assistant to transcribe a local recording, check theory rules, generate Sargam or export MusicXML/PDF/MIDI. All processing stays offline on the same `sc_engine` code as the desktop app; see [`mcp/README.md`](mcp/README.md) for the full tool list.

## Build from source

`frontend/public/worklets/` and `frontend/dist/` are build outputs (regenerated by `npm run build`), and `desktop/assets/icon.ico` is committed so a fresh clone can package without extra icon tooling.

```bash
# 1. Build the playback worklet + React frontend into frontend/dist
cd frontend
npm ci
npm test
npm run build
cd ..

# 2. Regenerate THIRD_PARTY_NOTICES.txt from your installed dependency metadata
#    (macOS/Linux: .venv/bin/python scripts/build_notices.py)
.venv/Scripts/python scripts/build_notices.py

# 3. Build PyInstaller backend runtime and Electron NSIS installer (Windows x64)
cd desktop
npm ci
node scripts/build-backend.cjs

# Git Bash (Windows):
env -u ELECTRON_RUN_AS_NODE CSC_IDENTITY_AUTO_DISCOVERY=false npx electron-builder --win --x64
```

Build outputs (gitignored):
- Standalone backend: `desktop/backend-dist/music-notation-extractor-backend/music-notation-extractor-backend.exe`
- Unpacked Electron app: `desktop/release/win-unpacked/music-notation-extractor.exe`
- Installer: `desktop/release/music-notation-extractor-Setup-0.10.0.exe`

Packaged smoke tests (run on `desktop/release/win-unpacked/music-notation-extractor.exe`):
- `music-notation-extractor.exe --playback-smoke` — verifies AudioWorklet SoundFont synthesis, security headers, Host-header guard, traversal containment and UI render; prints `SMOKE_OK`.
- Set `SC_SMOKE_FIXTURE` to a short piano WAV and run `music-notation-extractor.exe --smoke-test` — runs an end-to-end transcription + export smoke job in a fresh job folder and prints `SMOKE_OK`.

**Internal naming kept for compatibility:** the Python import package remains `sc_engine`, environment variables keep the `SC_*` prefix (`SC_DATA_DIR`, `SC_PORT`, `SC_FFMPEG`, …), the legacy `sscribe` CLI entry point and `score_doc`/`score.musicxml` artifact filenames are unchanged, and browser `localStorage` keys keep their `scorescribe.*` prefix so existing user preferences survive the rename. The application display name, installer, window/shortcut names, package names, appId, FastAPI title, MusicXML `<software>` tag and Sargam export header all use **`music-notation-extractor`**.

## Project structure

```text
music-notation-extractor/
├── engine/
│   ├── pyproject.toml           # sc-engine package metadata + sscribe & music-notation-extractor CLIs
│   ├── sc_engine/               # core Python engine (transcription, timing, notation, engraving, theory)
│   │   ├── pipeline.py          # end-to-end audio -> note events -> score pipeline
│   │   ├── transcribe.py        # Basic Pitch & SwiftF0 backends + backend_status
│   │   ├── notation.py          # rhythm quantization, staff assignment, key/meter spelling
│   │   ├── score_doc.py         # editable score document model, validation & timeline
│   │   ├── score_ops.py         # Score Studio operations + 10 built-in templates
│   │   ├── score_xml.py         # MusicXML 4.0 partwise writer (hairpins, transpose, defaults)
│   │   ├── musicxml_doc.py      # native MusicXML/MXL -> score_doc parser (multi-part fidelity)
│   │   ├── importing.py         # MIDI/MusicXML import (native score_doc + legacy fallback)
│   │   ├── theory.py            # keys, meters, pitch spelling, intervals
│   │   ├── theory_check.py      # 47-rule re-checker + safe idempotent auto-fixer (score_doc & XML)
│   │   ├── harmony.py           # extended chords, Roman numerals, cadences, NCTs, counterpoint
│   │   ├── sargam.py            # Sargam swara mapping, thaats, TXT export
│   │   ├── indian_classical.py  # shruti, ornaments, tala & raga ranked candidates
│   │   ├── acoustics.py         # recording diagnostics (SNR, noise, rumble, reverb proxy)
│   │   ├── separate.py          # local DSP stem separation + multi-part transcription
│   │   ├── pedal.py             # sustain-pedal proxy estimation with provenance
│   │   ├── interop.py           # MusicXML/MXL/MIDI round-trip & external editor checks
│   │   └── cli.py               # CLI entrypoint
│   ├── scripts/                 # benchmark, fixture and evaluation scripts
│   └── tests/                   # engine pytest suite (248 tests)
├── backend/
│   ├── app/                     # FastAPI app (uploads, job store, queue, score ops, security middleware)
│   ├── serve.py                 # standalone uvicorn launcher (also PyInstaller entry)
│   ├── requirements.txt
│   └── tests/                   # backend pytest suite (49 tests — run separately from engine)
├── app.py                       # Vercel serverless entrypoint (stateless FastAPI /api/compute/* + static SPA)
├── requirements.txt             # minimal Vercel Python runtime dependencies (root only)
├── .python-version              # Python 3.12 for Vercel
├── web_backend/                 # stateless serverless compute adapters (ONNX Basic Pitch, SwiftF0, FFmpeg decode, timing port, bundles)
│   └── models/                  # vendored Basic Pitch nmp.onnx + Apache-2.0 license & NOTICE
├── frontend/
│   ├── src/                     # React 19 + TypeScript UI (Workspace, StudioPanel, TheoryTab, SargamView…)
│   │   ├── api.ts               # runtime switch: local HTTP vs browser-persisted serverless webApi
│   │   ├── webApi.ts            # IndexedDB job store + stateless /api/compute/* client
│   │   └── lib/runtime.ts       # IS_WEB_SERVERLESS flag (vite build --mode web)
│   ├── worklet/                 # SoundFont AudioWorklet TypeScript source
│   ├── public/soundfonts/       # bundled GeneralUser-GS.sf2 (GeneralUser GS license)
│   └── scripts/                 # worklet bundler & evaluation helpers
├── desktop/
│   ├── main.cjs                 # hardened Electron shell, backend lifecycle, smokes, menus
│   ├── loading.html             # local splash screen while backend starts
│   ├── backend.spec             # PyInstaller onedir spec
│   ├── assets/                  # app icon (PNG, SVG, ICO)
│   └── scripts/                 # backend & notices build wrappers
├── mcp/                         # local stdio MCP server (server.py), install.mjs, README, tests
├── scripts/                     # notices generator, Playwright E2E & screenshot scripts, checks
├── docs/
│   ├── screenshots/             # five app-only screenshots shown above
│   ├── product/                 # SPEC, PROGRESS, VALIDATION and plan notes
│   └── research/                # music theory, notation, engraving, Sargam and audio research
├── THIRD_PARTY_NOTICES.txt      # bundled third-party & model/SoundFont license notices
├── LICENSE                      # MITNC-1.0 License (Manjay Dongol / ViboCoder, Nepal 🇳🇵)
├── vercel.json                  # Python framework preset + Vite --mode web build into root dist/
└── README.md
```

## Tests

Run engine and backend pytest **in separate commands/directories** (both define a top-level `conftest` module).

```bash
# With .venv activated from the repository root:
(cd engine && python -m pytest -p no:warnings)     # verified: 248 passed
(cd backend && python -m pytest)                   # verified: 49 passed

(cd frontend && npm ci && npm test)                # verified: 47 Vitest tests passed
(cd frontend && npm run build)                     # worklet bundler + tsc --noEmit + vite build
.venv/Scripts/python.exe -m pytest mcp/tests       # MCP stdio protocol & tools
(cd desktop && npm run build:notices)              # regenerates THIRD_PARTY_NOTICES.txt
```

Browser end-to-end tests (Playwright):
- `scripts/test_theory_tab_browser.py` exercises Studio **Theory** in real Chromium: Re-check now, severity summary cards, category dropdown, Go to m.N navigation + note selection, Auto-fix persistence and Studio **Undo** — with an isolated temporary `SC_DATA_DIR` and zero page/console errors allowed.
- `scripts/test_music_workflow_browser.py` verifies template creation (Meter study 7/8, Lead sheet) and audio upload with Refine note endings opt-out (expects a running server base URL argument).
- `scripts/capture_readme_screenshots.py` regenerates the five `docs/screenshots/01-*.png`–`05-*.png` images from an isolated demo server.
- `scripts/test_web_mode_browser.py` verifies the hosted web build end to end (`python scripts/test_web_mode_browser.py --base-url https://music-notation-extractor.vercel.app`): web-mode home, template creation, Sargam, Engraved proof, Theory re-check/auto-fix, MusicXML/PDF/MIDI/Sargam TXT downloads, real Basic Pitch transcription with original-recording playback, MIDI import, and IndexedDB persistence across reload.
- `scripts/test_web_parity.py` drives the local job API and the hosted `app.py` in one process with the same inputs and diffs everything the UI can load — score document, score map, timeline, theory, warnings, beat grid, note events, job settings/report, the MusicXML the sheet is drawn from, Score and Performance MIDI, timing CSV, PDF page content and engraved pages. `--mode transcribe` (default) uses the `engine/fixtures` recordings, `--mode import` builds MIDI/MusicXML/MXL files from the engine's templates and imports those (`.venv/Scripts/python.exe scripts/test_web_parity.py --mode all`).

Run them with a Python interpreter that has `playwright` installed (the project `.venv` only needs to exist for the backend subprocess — pass `--venv-python` to override):

```bash
cd frontend && npm run build && cd ..
python scripts/test_theory_tab_browser.py
# Hosted web build: cd frontend && npm run build -- --mode web && cd ..
# python scripts/test_web_mode_browser.py --base-url http://127.0.0.1:8000
```

**Latest verified results on the renamed 0.9.0 build:**
- Engine: **248 passed**; backend: **49 passed**; frontend: **47 passed**; production build clean; `THIRD_PARTY_NOTICES.txt` regenerated.
- **Hosted web parity with the desktop app** (`scripts/test_web_parity.py`, both real entrypoints on the same input): **17/17 recordings** and **38/38 imported score files** bit-identical across everything the UI loads — score document, score map, timeline, theory, warnings, beat grid, events, job settings and report, MusicXML, Score and Performance MIDI, timing CSV, PDF page content and engraved pages. Measured locally against `app.py` and **deployed**: the parity build is live on [music-notation-extractor.vercel.app](https://music-notation-extractor.vercel.app) (details in [Validation](docs/product/VALIDATION.md)).
- Playwright Theory tab E2E: **all checks passed, 0 page errors, 0 console errors**.
- Live hosted web app, parity build ([music-notation-extractor.vercel.app](https://music-notation-extractor.vercel.app)): **9/9 browser E2E steps passed** (`scripts/test_web_mode_browser.py --base-url https://music-notation-extractor.vercel.app`; 0 page/console errors, real Basic Pitch transcription + MIDI import + IndexedDB persistence), all serverless `/api/compute/*` endpoints verified on production (transcription, SwiftF0 melody, MIDI import, Studio ops, theory, engraved proof, PDF, Sargam), and `/api/health` reports `"decoding": "ffmpeg"` with every desktop format accepted (WAV, MP3, FLAC, M4A, OGG, MP4, MOV, MKV, WebM). Deployed function bundle: 442 MB (Vercel limit 500 MB).
- Packaged Windows build (from the renamed build tree): both `--playback-smoke` and `--smoke-test` returned **`SMOKE_OK`** with document title `music-notation-extractor — hear it, see the score`, `health.engine` `0.9.0`, `basic_pitch` and `swift_f0` available, 287 SoundFont presets (`ghostPeak: 0`, live signal peak ≈ 0.095), CSP / Host-header `400` / path-traversal guards passing, and synthetic piano transcription finishing cleanly (3 measures, exported and deleted). Not yet verified: NSIS wizard on a clean VM, code signing, and human audio listening sign-off.

## Privacy

- **Desktop and local-web: everything runs on your device.** Audio/video decoding, ONNX note/pitch inference (Basic Pitch and SwiftF0 model weights ship inside their Python wheels and inside the desktop installer — no model download is needed at runtime), tempo/meter/key estimation, engraving, PDF export and SoundFont synthesis all execute locally in the Electron process tree or the local Python server.
- **Hosted web ([Vercel](https://music-notation-extractor.vercel.app)): audio clips leave your browser only for transcription.** Clips up to 3 minutes are processed by stateless Vercel Python functions and are not retained on the server; a recording over 4 MB is converted to mono WAV or Ogg Vorbis in your browser before upload. Scores, note events and the original audio remain in your browser's IndexedDB until you delete them. No accounts, no analytics, no server-side job history.
- **No uploads, no accounts, no telemetry.** The app never sends recordings, scores, filenames or analytics to a cloud API, and it has no accounts or cloud sync. Network access is only needed during initial dependency installation (`pip`/`npm`) or if you explicitly fetch optional external model checkpoints yourself.
- **Loopback-only and hardened (single-user):** the backend binds to `127.0.0.1`, enforces a loopback/`Host` allowlist (DNS-rebinding protection), strict Content-Security-Policy (no inline scripts), `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, path-traversal containment on static routes, and sanitizes parsed SVG before rendering. It is a **single-user local service without login authentication** — do not expose port `8000` to a LAN or the public internet without an authenticated reverse proxy.
- **Local storage under your control:** uploaded files and generated artifacts stay in `data/jobs/<id>/` (source/web runs) or your per-user application data folder (`%APPDATA%\music-notation-extractor\data` by default in the Windows desktop build, overridable with `SC_DATA_DIR`) **until you delete them** via Recent sheets → Delete or by removing the files yourself. There is no automatic expiry. Logs stay in the corresponding `logs` subfolder. One background job runs at a time (later jobs queue; Stop/Delete is cooperative at stage boundaries).

## License

[MITNC-1.0](LICENSE) © 2026 Manjay Dongol (ViboCoder), Nepal 🇳🇵

Third-party components, models and sound libraries retain their own licenses, listed in full in [`THIRD_PARTY_NOTICES.txt`](THIRD_PARTY_NOTICES.txt) (including Basic Pitch — Apache-2.0, SwiftF0 — MIT, `spessasynth_core` — Apache-2.0, music21 — BSD-3-Clause, OpenSheetMusicDisplay — BSD-3-Clause, Verovio — LGPL-3.0-only, GeneralUser GS SoundFont — GeneralUser GS License v2.0, and the bundled `imageio-ffmpeg` binary — FFmpeg **GPLv3** build with `--enable-gpl`). If you redistribute installers containing that GPLv3 FFmpeg binary, comply with GPLv3 source-offer obligations or replace it with an LGPL-only FFmpeg build.
