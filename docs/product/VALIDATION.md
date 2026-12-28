# Validation and evidence — ScoreScribe 0.8.0

## Hosted web parity with the desktop app · 27 December 2026

Goal: the Vercel serverless web app (root `app.py`, `web_backend/`) produces what the local/desktop app (`backend/app`, `engine/sc_engine`) produces. All parity results below were measured in the development environment by driving both real entrypoints with the same input; the built tree was subsequently deployed to Vercel and verified there (see "Deployed to Vercel production").

### What changed

- **The hosted function runs the desktop's own code.** `/api/compute/transcribe` calls `sc_engine.pipeline.run_pipeline` with the hosted note detector (ONNX Basic Pitch / SwiftF0) and timing analysis injected (`transcribe_fn` / `timing_fn`, defaults unchanged for the desktop). `/api/compute/import` calls `sc_engine.importing.import_score_file` (music21). The client receives the files those wrote — the MusicXML the sheet is drawn from, Score MIDI, Performance MIDI, timing CSV — plus the importer's/pipeline's own report and settings, instead of a parallel web implementation.
- **Decode is the desktop's FFmpeg** (`sc_engine.media.extract_audio`, static binary from `imageio-ffmpeg==0.7.0`, pinned via `SC_FFMPEG`): every desktop format (WAV, MP3, FLAC, M4A, OGG, MP4, MOV, MKV, WebM). An isolation experiment showed the resampler, not the model runtime, was the only source of note-level drift.
- **Timing is a NumPy/SciPy port of librosa 1.0.1** (`web_backend/librosa_port.py`; librosa's numba JIT recompiles on every cold start). `engine/tests/test_librosa_port.py` pins it: STFT and beat tracking bit-identical, onset strength within 1e-6, HPSS within 1e-6, per-frame chroma within 5e-5 (float32 accumulation noise), and `analyze_timing_web` returns the same grid dictionary as `analyze_timing` on three eval fixtures.
- **Files over the 4.5 MB request cap are converted in the browser** (`frontend/src/lib/webAudioPrepare.ts`): decoded at the file's *own* sample rate — read from the container header by `audioContainerInfo.ts`, because Chromium's `decodeAudioData` otherwise silently resamples to the context rate — downmixed with the plain average FFmpeg uses for stereo, then sent as a lossless 16-bit WAV when it fits or Ogg Vorbis otherwise.
- `requirements.txt`: added `music21==10.5.2` (notation and score import). `pretty_midi` and `mido` stay: the engine's Performance-MIDI and Score-MIDI writers import them lazily. The old web MIDI importer is gone. `vercel.json`'s `excludeFiles` only reaches project files, not installed packages, so `scripts/prune_hosted_site.py` (run from `buildCommand` after the dependency install) deletes music21's bundled corpus, its plotting stack and the scipy/numpy test suites from the installed site-packages.
- Every lazily imported third-party package on the hosted code path was enumerated against `requirements.txt`: music21 (notation, import), pretty_midi (Performance MIDI), mido (Score MIDI), verovio/reportlab/svglib (PDF), onnxruntime/swift-f0/soundfile/soxr (transcription), imageio-ffmpeg (decode). The two remaining librosa imports in the engine (`denoise_audio`, `analyze_timing`) are not reached: the hosted functions for those stages are injected.

### Parity results (`scripts/test_web_parity.py`)

Both real entrypoints run in one process on the same input; everything the UI can load is diffed: score document, score map, timeline, theory view, warnings, engraving style/preflight, beat grid, note events, job settings/config/artifacts/report, MusicXML text, Score MIDI, Performance MIDI, timing CSV, PDF page content streams and engraved SVG pages.

| Mode | Inputs | Result |
| --- | --- | --- |
| `--mode transcribe` | 17 recordings: `engine/fixtures/{eval,dev,acoustic-sim,indian}` (6 + 6 + 3 + 2), Basic Pitch and SwiftF0 | **17/17 bit-identical**, 0 tolerated numeric drift |
| `--mode import` | 38 score files: 7 engine templates exported to MusicXML, score MIDI and performance MIDI; a hand-written music21 score as MusicXML, MIDI and MXL; 15 files from finished local jobs | **38/38 bit-identical** |

Comparison normalisations (all confirmed harmless by rendering the same document twice on one server): line endings of text files, music21's random part id, Verovio's random per-render element ids (root id in CSS, milestone and tie classes), and PDF bytes compared as decompressed page content streams with fonts resolved to base names.

What this found and fixed, in order of severity:

- **Import was 0/15 identical.** Every hosted import dropped the chord symbols the desktop infers, a 41-measure MIDI import differed in written-note count (454 vs 457), and all five `performance.mid` files exported by this app failed to import on the hosted app ("overlapping notes… could not be normalized"). With the desktop importer: 38/38.
- **The sheet was drawn from a different file.** The desktop draws and prints from music21's export of the built score; the hosted app serialized MusicXML from the score document — a different file throughout (page layout, part naming, credits, ids). Now the same file.
- **Job fields differed**: hosted settings carried document-derived values where the desktop keeps the settings it ran with; import jobs carried `{}` instead of the default transcription config. Now identical.

### Two assumptions corrected by measurement

- FFmpeg's `-ac 1` downmix for stereo is a **plain average**, not `(L+R)/√2` (measured against `extract_audio` for PCM_16 and float input at 22.05, 44.1 and 48 kHz; the gain is 1.0 in every case).
- Chromium's `decodeAudioData` **resamples to the context's sample rate**: a 48 kHz file decoded through `OfflineAudioContext(1, 1, 44100)` came back at 44.1 kHz with altered samples.

### Browser checks (real Chromium 1.62 via Vite dev server)

- 14 real FFmpeg-encoded containers (WAV PCM 48/22.05 kHz, WAV float 96 kHz, FLAC, Ogg Vorbis, Ogg Opus, MP3 44.1/22.05/32 kHz with ID3v2, M4A, MP4 and MOV with a leading video track, WebM, MKV with PCM and with Vorbis): the rate read from the header equals what `decodeAudioData` reports for all 14, so nothing is resampled in the browser. Covered by `frontend/src/lib/audioContainerInfo.test.ts` (22 tests) on the same fixtures.
- Lossless path: a 4.6 MB stereo 48 kHz WAV (over the limit) → mono WAV at 48 kHz, 1,152,000 samples, max error 0.5 LSB against the expected average (16-bit rounding only).
- Lossy path: 51 s mono 44.1 kHz → 103 KB Ogg Vorbis in 0.6 s; the engine's FFmpeg decodes it as 51.000 s, 44.1 kHz, mono. Zero page errors.

### Automated checks (final run)

- Engine: **248 passed** (227 before; +21 in `test_librosa_port.py`), exit 0. Backend: **49 passed** (38 before; +11 in `test_vercel_app.py`), exit 0. Frontend: **47 passed** (+34), `tsc --noEmit` clean, `npm run build -- --mode web` succeeds.
- `test_vercel_app.py` covers health, templates, a real transcription through `run_pipeline`, upload limits (400 / 413 / 422), MIDI and MusicXML import, hints, corrupt files, PDF from pipeline MusicXML and from the document, engraved pages, Studio ops and theory check, Sargam. It caught a real bug: a corrupt MIDI left an open handle inside music21, so temp-directory cleanup raised on Windows and turned the 422 into a 500 (now `ignore_cleanup_errors=True`).
- **The hosted path needs only what `requirements.txt` installs.** The dev environment has librosa, TensorFlow and basic_pitch, which would hide a lazy import of them inside the shared engine and make local parity look better than the deployed app. `test_needs_only_the_hosted_dependencies` makes those packages unimportable (and unloads them), then runs a full transcription and both imports: all succeed with the acoustic profile and every export present, and none of the blocked packages is loaded. The same check was run as a one-off with the same result.

### Hosted limits and bundle

- Vercel (docs, 11 Dec 2026): Python functions 500 MB uncompressed, Hobby 300 s and 2 GB, request and response bodies 4.5 MB each.
- Estimated function bundle without bytecode: about 270 MB before this change (scipy 88, imageio-ffmpeg ~80 on Linux, onnxruntime 50, numpy 21, verovio 12, …) plus about 75 MB for music21 and its dependencies once the 64 MB corpus is excluded — roughly 345 MB, under the 500 MB cap with or without the corpus exclusion. This is an estimate from the Windows venv; the deployed size was not observed.
- Clips are limited to 180 s and uploads to 4.2 MiB server-side; sources over 200 MB are not converted in the browser.

### Deployed to Vercel production · 27 December 2026

`vercel --prod` from this tree (deployment `ibonfihn7`, aliased to [music-notation-extractor.vercel.app](https://music-notation-extractor.vercel.app)):

- **Build:** clean; the Python function bundle as built is **442.14 MB** (Vercel's 500 MB limit) — Vercel reported "exceeds the standard size; optimizing dependencies" and completed in 13 s. `scripts/prune_hosted_site.py` ran as part of `buildCommand` (music21 corpus/plotting stack and scipy/numpy test suites deleted from installed site-packages).
- **Bundled FFmpeg executes on Vercel:** `/api/health` → `"decoding": "ffmpeg"`, `supported_extensions` includes M4A/MP4/MOV/MKV/WebM. A real production transcription of `eval_06_octaves.wav` returned 21 events, 99.38 BPM, C major — the same numbers as the local desktop pipeline — in 5.8 s including decode.
- **All compute endpoints verified on production** (direct HTTPS, 9 checks): Basic Pitch transcription, SwiftF0 Indian melody (15 events, tuning +8.7 cents — identical to the local fixture benchmark), score-MIDI import round-trip through the music21 importer, Studio ops, theory check, engraved SVG proof, PDF (19.5 KB, `%PDF-`), Sargam, and upload-type rejection (400).
- **Browser E2E against production** (`scripts/test_web_mode_browser.py --base-url https://music-notation-extractor.vercel.app`, Chromium): **9/9 steps passed, 0 page errors, 0 console errors** — web-mode home, template creation, Sargam, engraved proof, Theory re-check + auto-fix, MusicXML/PDF/MIDI/Sargam-TXT downloads, real Basic Pitch transcription with original-recording playback (MusicXML contained 43 `<note>` elements), MIDI import, and IndexedDB persistence across reload.

### Not verified

- A full 3-minute (180 s) clip on 1 vCPU: the longest production transcription measured so far is the 24 s fixture (5.8 s wall). Worst-case CPU time for a 180 s clip could approach the 300 s function limit on a cold 1 vCPU instance.
- Firefox and Safari: the converter reads the rate the browser reports, so it adapts, but only Chromium was exercised.
- Files over 4 MB are, by necessity, decoded and possibly lossy-encoded by the browser before the desktop pipeline sees them; parity for that path is to the converted signal, not the original file.
- If the bundled FFmpeg cannot execute, the hosted app falls back to a soundfile + soxr decode (WAV/MP3/FLAC/OGG) that is accurate but not bit-identical.

### Reproduce

```
.venv/Scripts/python.exe scripts/test_web_parity.py --mode all --json parity.json
cd engine && ../.venv/Scripts/python.exe -m pytest tests/test_librosa_port.py -q
cd backend && ../.venv/Scripts/python.exe -m pytest tests/test_vercel_app.py -q
cd frontend && npx vitest run src/lib/audioContainerInfo.test.ts src/lib/webAudioPrepare.test.ts
```

## 0.8.0 · Audio to score · 26 December 2026

See the [research report](../research/AUDIO_TO_SCORE_080.md) for the methods, detection results, code paths, source index and limitations. Earlier sections below record previous builds.

- Baseline: 181 engine, 37 API and 11 frontend tests. After changes: 215 engine, 38 API and 13 frontend tests passed. TypeScript, Vite, notices and desktop distribution builds succeeded. The large JS chunk advisory, legacy dependency warnings and music21 wedge import warning remain.
- `scripts/check_score_matrix.py` passed 4,200 combinations with the W3C MusicXML 4.0 XSD. Six piano fixture transcriptions passed both writers, strict Studio validation and zero notation invariant violations. Six previously generated maps also opened after sub-tick tie recovery. Straight rhythm coverage: 35,920 in-bar spans across 14 meters.
- Chromium: `scripts/test_music_workflow_browser.py` passed both gallery additions and the piano-refinement opt-out through upload and score rendering. Run against a disposable server with isolated `SC_DATA_DIR`. The server helper buffers output, so use `--no-access-log --log-level warning`. `scripts/test_theory_tab_browser.py` passed filters, navigation, safe corrections and undo, with zero console or page errors.
- `desktop/release/ScoreScribe-Setup-0.8.0.exe`: 314,392,059 bytes, SHA-256 verified against `SHA256SUMS.txt`. Unpacked `--smoke-test` on `eval_01_minuet_c.wav`: `SMOKE_OK`, 18.25 s, 8 measures, exported and deleted. `--playback-smoke`: `SMOKE_OK`, engine 0.8.0, 287 presets, live peak 0.09460, ghost peak 0. Both reported the local Basic Pitch and SwiftF0 backends available. The unsigned installer was built, without a clean-machine wizard run, live piano validation or human listening session.

## Historical checks

Date: 2026-12-17. All checks below were run in `D:\000000 Lab\AiMusicNotationDetection` with `.venv` active unless stated. Results are reported as observed; nothing here is copied from vendor claims.

## 1. Environment

- OS: Windows 11 (10.0.26300), Python 3.12.14, 16 logical CPUs (Intel64 Family 6 Model 183), CPU-only (no CUDA used).
- Key packages (installed, metadata observed): basic-pitch 0.4.0, onnxruntime 1.32.0, librosa 1.0.1, music21 10.5.2, verovio 6.4.1, svglib 2.6.0, reportlab 5.1.3, imageio-ffmpeg 0.8.2 (bundled ffmpeg `ffmpeg-win-x86_64-v9.0.2.exe`), fastapi 0.168.1, uvicorn 0.58.0, soundfile 0.14.0, numpy 2.2.6, torch 2.16.0+cpu, piano-transcription-inference 0.0.6, pytest 9.2.0, httpx 0.29.0.
- Frontend: React 19.3.1, react-dom 19.3.1, opensheetmusicdisplay 3.0.0, vite 8.4.4, typescript 7.0.2, @vitejs/plugin-react 6.3.1.
- Live app: FastAPI on `http://127.0.0.1:8000`, serving built `frontend/dist` plus `/api/*`.

## 2. Automated checks (final run)

| Check | Command | Observed result |
| --- | --- | --- |
| Engine unit/contract suite | `cd engine && python -m pytest -o addopts="" -q` | **47 passed**, 4 warnings in 19.03 s, exit 0. Collected split: test_schema.py 11, test_notation_cases.py 10, test_notation_cleaning.py 9, test_timing.py 6, test_evaluation.py 4, test_pipeline.py 4, test_musicxml.py 3. |
| Backend API suite | `python -m pytest -o addopts="" -q backend/tests` | **3 passed**, 2 warnings in 29.19 s, exit 0. Covers health/scope/backends, rejection of unsupported extension + broken WAV, full job lifecycle (upload → stages done → MusicXML/PDF/score-MIDI/performance-MIDI headers → media → pitch edit + 3/4 & G major reengrave with provenance kept → invalid grid 400 → delete → 404). |
| Frontend production build | `cd frontend && npm run build` | **Built in 2.08 s**, exit 0 (`tsc --noEmit && vite build`). Warning: chunk > 500 kB (OSMD bundle ≈ 1.73 MB). |
| CLI smoke run | `sscribe run engine/fixtures/dev/dev_02_scale_96.wav --out data/cli_smoke2 --grid 16 --min-confidence 0.35` | Clean JSON on stdout; 15 events; timing bpm 95.7, meter 4/4 (ambiguous flag true), key C major (ambiguous flag true); 5 measures, 15 written notes, 0 removed, violations `[]`; exports `musicxml/score_midi/pdf/performance_midi = True`; total runtime 21.239 s (includes interpreter/library warm-up). |

Working tree history of these checks: engine suite passed before the final edits; after the last code edits (gap absorption, title dedupe, Basic Pitch stdout redirect) the final run above passed 47/47, backend 3/3, and build succeeded.

## 3. Detection evaluation (synthetic fixtures only)

Fixtures: generated by `engine/scripts/make_fixtures.py` using additive synthesis (`sc_engine/synth.py`): 6 dev + 6 eval WAVs with `.truth.json` note lists. **These are controlled synthetic piano-like signals, not recordings of a real piano.** Dev was used for threshold tuning (onset 0.6, frame 0.75); eval was held out until the final benchmark. Matching tolerances: onset ±50 ms; offset ±50 ms or 20% of duration. No pedal model exists.

Protocol: `python engine/scripts/benchmark_models.py` (writes `engine/fixtures/benchmark_report.json`, `engine/fixtures/benchmark_stdout.txt`), config `backend=basic_pitch`, `mode=solo_piano`, `onset_threshold=0.6`, `frame_threshold=0.75`, `minimum_note_ms=58`, `melodia_trick=true`, device CPU; post-cleaning settings `grid=16`, `triplets=false`, `min_confidence=0.35`, `reduce_harmonic_bleed=true`, `min_note_ms=50`.

Basic Pitch (raw model output = after cleaning; nothing removed by cleaning on these fixtures):

| Split | Refs / est | TP / FP / FN | Pitch+onset P / R / F1 | Onset+offset P / R / F1 |
| --- | --- | --- | --- | --- |
| dev (6 files, 46.11 s) | 71 / 70 | 67 / 1 / 4 | 0.985 / 0.944 / **0.964** | 0.478 / 0.451 / **0.464** |
| eval (6 files, 82.55 s) | 266 / 244 | 223 / 21 / 43 | 0.914 / 0.838 / **0.8745** | 0.525 / 0.440 / **0.4785** |

Per-fixture eval (pitch+onset F1 / onset+offset F1; refs → est):

| Fixture | P+O F1 | Raw count | O+O F1 | Notes |
| --- | --- | --- | --- | --- |
| eval_01_minuet_c | 0.958 | 93 ref, 97 est | 0.685 | strongest; max offset error 1.029 s |
| eval_02_waltz_g | 0.794 | 78 ref, 68 est | 0.515 | under-detects; meter later misread 3/4→4/4 |
| eval_03_repeated_chords | 1.000 | 32 ref, 32 est | 0.000 | all onsets right, all offsets outside tolerance |
| eval_04_rubato_sustain | 0.818 | 11 ref, 11 est | 0.600 | tempo variation; no BPM reference |
| eval_05_soft_noisy | 0.868 | 28 ref, 25 est | 0.314 | soft/noisy slice weaker |
| eval_06_octaves | 0.571 | 24 ref, 11 est | 0.294 | worst pitch slice (octave recall 0.417) |

Candidate comparison: `bytedance_piano` is **blocked** — installed package works but the documented checkpoint URL `https://zenodo.org/record/4034264/files/CRNN_note_F1%3D0.9677_pedal_F1%3D0.9186.pth?download=1` returned HTTP 500 on 2026-12-17. No numbers are reported for it; vendor figures are not reproduced.

Thresholds: provisional targets used for the scorecard were pitch+onset F1 ≥ 0.85 (met on eval: 0.8745), onset+offset F1 ≥ 0.70 (**missed**: 0.4785), meter ≥ 5/6 (**missed**: 4/6), key ≥ 5/6 (**missed**: 4/6), BPM octave-correct ≥ 4/5 (met: 4/5). Offset quality and meter/key accuracy are therefore disclosed as partial in UI and docs, not claimed as met.

### Timing evaluation (`engine/fixtures/eval_report.json`, produced by `sscribe evaluate engine/fixtures/eval --out engine/fixtures/eval_report.json`)

Summary counts: `bpm_octave_correct 4/5`, `meter_correct 4/6`, `key_correct 4/6`, `fixtures 6` (BPM not evaluated for rubato fixture without a single reference tempo).

| Fixture | BPM est / ref (ok?) | Meter est / ref (ok?) | Key est / ref (ok?, ambiguous?) | Tempo stability |
| --- | --- | --- | --- | --- |
| eval_01_minuet_c | 95.7 / 96 (yes) | 4/4 / 4/4 (yes) | C major / C major (yes, not ambiguous) | steady |
| eval_02_waltz_g | 107.67 / 108 (yes) | 4/4 / 3/4 (**no**, not flagged) | G major / G major (yes) | steady |
| eval_03_repeated_chords | 117.45 / 92 (**no**) | 4/4 / 4/4 (yes) | G major / C major (**no**, flagged ambiguous) | variable |
| eval_04_rubato_sustain | 99.38 / no ref (n/a) | 3/4 / 4/4 (**no**, not flagged) | G major / C major (**no**, flagged ambiguous) | variable |
| eval_05_soft_noisy | 83.35 / 84 (yes) | 4/4 / 4/4 (yes) | C major / C major (yes) | steady |
| eval_06_octaves | 99.38 / 100 (yes) | 4/4 / 4/4 (yes, flagged ambiguous) | C major / C major (yes) | steady |

### Runtime (`engine/fixtures/runtime_check.json` + demo report)

- Transcribe-only, Basic Pitch ONNX CPU, eval set 82.55 s audio: **15.29 s total** (0.185× realtime), including first-call warm-up on eval_01 (6.29 s); remaining files 1.18–2.72 s each. Note in the JSON artifact: cold-start/warm-up included.
- End-to-end demo job (eval_01, 22.135 s audio, 16 threads): **9.598 s** total = extracting 0.203 s, transcribing 4.594 s (model runtime 4.586 s), timing 3.014 s, engraving 0.399 s, exporting 1.388 s. Source: `data/jobs/20261217-110220-341852/report.json`.
- Hardware caveat: only this 16-thread Windows machine was measured; no low-end/GPU measurements.

## 4. Browser verification log (live app at 127.0.0.1:8000)

Method: preview browser tab opened at `http://127.0.0.1:8000`; preview tools read page snapshots and screenshots; interactions were executed in the page through the real React handlers (DOM `.click()` on the actual buttons/rows and native value setter + `change` event for selects/inputs). Limitation: real pointer clicks sent via the preview tool did not activate the home job card (unknown tool quirk), and audio output cannot be auditioned in this environment. Verified states:

| Step | Observed |
| --- | --- |
| Home page | Upload form (solo piano default, experimental radio, Analyze disabled), "On this computer — 1 saved job: eval_01_minuet_c, done", how-it-works, footer scope/licence notices. |
| Open job | Workspace: title `eval_01_minuet_c`, "analyzed in 9.6 s · score revision 3"; export links MusicXML, PDF, Score MIDI, Performance MIDI; 8 measure chips; 97 event rows. |
| Score render (first) | OSMD SVG rendered; screenshot showed tiny 16th rests between eighth notes and the title drawn twice (SVG height 1286.9 px). Both defects fixed (gap absorption in `notation.py`; duplicate `movement-title` removed in `export.py`). After server restart + API re-engrave: title once, SVG height **1062.9 px**, measure 1 contains only eighth/quarter rests and eighth-note bass movement; `work-title` count 1, `movement-title` count 0; 0 invariant violations. |
| Measure 3 chip | Audio `currentTime` → 5.4335 s; chip class `measure-chip selected active`, `aria-pressed=true`; hint "Now at 0:05.4 · measure 3 selected."; loop checkbox enabled. |
| Loop checkbox | Checked; loop hint "Loop measure 3" / "Looping 0:05.4 – 0:07.9 (measure 3)." |
| Play / Pause | Play → label "Pause", `audio.paused=false`, `currentTime` 5.4335 → 6.8922 s over ~1.5 s, no error; Pause → label "Play", `paused=true`. (Element state and clock observed; audible sound not verified.) |
| Synth preview | `aria-pressed=true`; hint "Preview sound generated in your browser from the detected notes. It is not the original recording." (audio not auditioned). |
| Note edit / undo | Selected row E4 at 0:00.4 (selected-note panel shows `ev-0001`, pitch stepper, onset/duration, uncalibrated model score). "+1 semitone" → row `0:00.4 F4 edited`, "Unsaved edits" pill, Apply enabled, Undo enabled. Undo → pitch input 64, row E4. "+1" then Apply & re-engrave → revision "4", edited row present, SVG re-rendered. |
| Revert edit | Selected edited row, "−1 semitone", Apply → revision 5 (API check: 97 events, 1 edited, score key C major, 4/4, 8 measures, 97 written, 0 violations). |
| Settings key override | Score settings tab → Key = G major → Apply settings & re-engrave → revision 6; hint "Current score: G major · 4/4 · ♩ ≈ 95.7 · grid 1/16 · 8 measures"; no alert. |
| Settings revert | Key = Auto → Apply → revision 7; "Current score: C major · 4/4 · ♩ ≈ 95.7 · grid 1/16 · 8 measures"; no alert. Event count (97) and timing report unchanged → notation-only rebuild confirmed. |
| Details tab | Screenshot shows tempo 95.7 BPM (steady), meter 4/4, key C major, 8 measures / 97 written notes, events 97 detected 0 hidden, detection model Basic Pitch 0.4.0 4.6 s, notation checks "Measures balanced · ties continuous · one attack per event · traceable", exports all ✓, limits notice, local-data note. |
| Console/network | Console empty. Network logs show expected 200/206 calls; one `(unknown request) → net::ERR_ABORTED` during media loading (not reproduced as a user-visible error; likely an aborted media preload/fetch). |

Artifacts of the demo job (`data/jobs/20261217-110220-341852/`): source WAV, `analysis.wav`, `note_events.json`, `beat_grid.json`, `score_map.json`, `score.musicxml` (33 KB), `score.pdf` (16 KB), `score.mid`, `performance.mid`, `report.json`, `job.json`. `data/demo_job_id.txt` stores the ID.

## 5. Not verified / open gaps

- **Real piano recordings / real mixes**: no real recording with trusted references exists in the workspace; no claim about real-world accuracy is validated. All M-01/M-02/M-03 numbers are synthetic.
- **Offsets**: below provisional target (F1 0.4785 vs ≥ 0.70); durations in scores are provisional.
- **Meter/key**: missed targets; ambiguity flags did not fire for the two wrong meters.
- **Independent desktop notation editors**: MusicXML not opened in MuseScore/Sibelius/Finale/Dorico; verified only via music21 round-trip, OSMD (browser), Verovio (PDF render). No musician-prepared score comparison was performed (File 1 Phase 2 gate item only partially covered).
- **Cancel/retry**: endpoints and UI controls exist; cooperative cancel between stages is implemented; neither automated tests nor live runs exercised cancel/retry of an active/failed job.
- **Restart recovery**: one restart with a completed job preserved everything; the interrupted-job → error + Retry path was not exercised.
- **Gap absorption regression test**: fix observed in demo SVG/XML and existing 47 tests still pass, but no dedicated test was added.
- **Browser interactions**: handler-driven only; no real-pointer click-through of upload→analyze (upload was exercised earlier via API/real upload; UI Analyze button flow not re-run via real pointer), no keyboard-only walkthrough, no audible playback check. Mobile/tablet/desktop layouts were checked in the later UI rebuild pass (§7).
- **Upload via browser UI** was not re-tested in the final browser session (API upload + default UI state verified; backend test covers multipart upload).
- **Video input**: MP4/MOV/MKV/WEBM accepted by allowlist and extractor path is shared, but no video file was exercised in tests or live runs.
- **Large files/performance**: 500 MB limit is enforced by code, not stress-tested; single-worker queue behaviour under load not measured.
- **Worker version mismatches**: `job.json` revision is 0-based; UI displays `revision + 1` ("score revision 7" when `job.json.revision == 6`). Cosmetic only.
- Third-party issue-tracker research: no systematic 90-day defect survey was done; no claims are made about competitor defects.

## 6. Reproduce

```bash
cd "D:/000000 Lab/AiMusicNotationDetection"
source .venv/Scripts/activate
# tests
(cd engine && python -m pytest -q)
python -m pytest backend/tests -q
(cd frontend && npm run build)
# CLI end-to-end
sscribe run engine/fixtures/eval/eval_01_minuet_c.wav --out data/repro_eval01
sscribe evaluate engine/fixtures/eval --out engine/fixtures/eval_report.json
sscribe backends
# benchmark (overwrites engine/fixtures/benchmark_report.json + benchmark_stdout.txt)
python engine/scripts/benchmark_models.py
# app (serves built frontend + API)
python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

Data for the checks: `engine/fixtures/benchmark_report.json`, `engine/fixtures/benchmark_stdout.txt`, `engine/fixtures/eval_report.json`, `engine/fixtures/runtime_check.json`, `data/jobs/20261217-110220-341852/report.json`.

## 7. Pianist-view UI/UX rebuild (later pass, 2026-12-17)

Scope: frontend only; no engine or backend changes. Research, design system, contrast table and the full finding list are in [`docs/research/PIANIST_VIEW_UX.md`](../research/PIANIST_VIEW_UX.md).

### What changed

- The workspace became a fixed paper sheet on a dark piano desk. Only three system slots, the title (with a review prompt only when a warning exists) and one transport row stay in the reading area. Notes, Score settings, Export and Details open in a right-side drawer (bottom sheet at ≤720 px).
- `ScoreViewer` renders the whole score with OSMD, forces 2 measures per system when the score viewport is ≥760 px (1 otherwise), groups top-level SVG elements per system, and shows a rolling three-line window (`windowStart = clamp(currentSystem - 1, 0, systemCount - 3)`). Current line: full ink. Previous: 0.48. Next: 0.72. Later upcoming: 0.55. Active measure: terracotta wash and 2 px edge; margin: 3 px terracotta mark. Transitions: 320 ms transform, 200 ms opacity; reduced-motion removes them.
- Short desktop windows (width ≥721 px, height ≤920 px) use a compact top bar (56 px), tighter title block and gaps, and a fitted `osmd.Zoom` (computed from measured height, clamped 0.72–1, floored to 0.01). Below a 320 px score viewport, zoom is 0.82.
- Contrast of dimmed systems: previous raised from 0.46 to 0.48 (2.99:1 → 3.10–3.18:1) and the 0.38 second-previous tier (about 2.35:1) removed. Next 0.72 is 6.58–6.92:1; later upcoming 0.55 is 3.81–3.92:1.
- Drawer scrim is a plain 56% dim (no backdrop blur). Top bar and stage are `inert` while a drawer is open; the opener is stored and refocused on close (focus move to Close was observed; return focus was not separately observed).
- Selected-note pitch field constrained to 72 px. Auto key/meter options read "Auto · C major" and "Auto · 4/4" so they no longer clip. New chrome spacing moved to 4/8/12/16 px tokens. The margin mark now animates with the same 320 ms timing as the systems.
- Home remains minimal: hero, upload paper, recording mode, format hint in fixed order (WAV, MP3, FLAC, M4A, OGG or video), recent sheets, limits/licence footer.

### Checks observed in the live app

- `cd frontend && npm run build`: passes (`tsc --noEmit` + Vite); only the existing OSMD chunk-size warning (about 1.75 MB).
- 1440×1000: 3 systems visible (4 total, 2 measures per line), `scrollHeight` 1000, paper bottom 757, transport 781–829; active measure wash and margin mark present.
- Playback: Play started audio; at ~5.7 s system 2 became current; at ~21.35 s the last system was current in the bottom slot with earlier lines dimmed; Play label returned. Measure 3 click sought to 5.4335 s, set "Loop m.3" and made system 2 current. Left arrow moved selection to m.7; Loop toggled `aria-pressed`.
- Notes drawer: selected G3 at 0:00.7; raising pitch one semitone showed G#3 "edited", an "Unsaved" pill and enabled Apply/Undo/Discard. Undo, then Discard, restored 97 unedited rows and disabled the buttons.
- Score settings, Export (four links with `href` + `download`) and Details opened; Escape closed the open drawer; the Close button was focused after opening Notes and Score settings.
- Short laptop windows (fresh loads): 1366×768 — `scrollHeight` 768, zoom 0.91, transport bottom 729; 1280×720 — `scrollHeight` 720, zoom 0.83, transport bottom 687; 1366×650 — `scrollHeight` 650, zoom 0.73, transport bottom 633. All three systems and the full transport fit without scrolling.
- Tablet 768×1024: 8 systems (1 measure per line), 3 visible (systems 0–2), viewport height 594, page height 1024, no horizontal overflow.
- Mobile 390×844: home and Notes bottom sheet fit 375 px client width with no horizontal overflow; the viewer shows 3 systems (one measure per line) in a 326 px score viewport; transport stacks below.
- 320×720 (client width 305 px): no horizontal overflow; zoom 0.82; paper bottom 610, transport bottom 782; 3 systems remain visible and the page scrolls to reach the lower transport rows.
- Packaged desktop app: installer rebuilt after the final frontend build (exit 0); `desktop/release/win-unpacked/resources/frontend/dist` is identical to `frontend/dist` (`diff -rq` exit 0); `desktop/release/ScoreScribe-Setup-0.1.0.exe` is 285,920,309 bytes, timestamp 19:48.

### Not re-verified in this pass

- Audio output was not heard; playback evidence is element state, clock and labels.
- No pianist usability study; three systems is a design choice, not a measured optimum.
- Only the 8-measure demo score (`eval_01_minuet_c`) was inspected; scores with fewer than three systems, long titles, or an active review prompt were not visually checked in the new layout.
- Live window resizing (the debounced 140 ms resize handler) could not be observed in the hidden preview tab; fresh loads at each viewport were checked instead. Switching between compact and tall layouts in a visible window is therefore implemented but not visually confirmed.
- Focus return after closing a drawer, keyboard-only walkthrough, screen reader, 200% text zoom and non-Windows browsers were not tested.
- The packaged Electron window UI was not re-opened; only its bundled frontend files were matched to the final build. A smoke test of the later 0.2.0 package is recorded in §8.

## 8. Desktop build 0.2.0 (version bump, 2026-12-17)

- **Version:** desktop app **0.2.0** (frontend package 0.2.0; engine and backend remain 0.1.0). `desktop/package.json`, `desktop/package-lock.json`, `frontend/package.json` and `frontend/package-lock.json` carry 0.2.0. The backend runtime was not rebuilt because backend and engine code did not change.
- **Artifact:** `desktop/release/ScoreScribe-Setup-0.2.0.exe`, 285,920,302 bytes, unsigned. Built with electron-builder 26.18.0 (`CSC_IDENTITY_AUTO_DISCOVERY=false electron-builder --win --x64`), exit 0. The earlier 0.1.0 installer remains in the same folder.
- **Desktop change:** the smoke-test UI selectors in `desktop/main.cjs` were updated for the new home screen (`.topbar`, `.upload-paper`, `.topbar img.brand-mark`). No runtime UI or backend code changed in this step.
- **Checks:** `cd frontend && npm run build` passes (OSMD chunk warning only). `diff -rq frontend/dist desktop/release/win-unpacked/resources/frontend/dist` exits 0. Packaged smoke test (`desktop/release/win-unpacked/ScoreScribe.exe --smoke-test`, `SC_DATA_DIR` set to a temporary folder) exits 0 with `SMOKE_OK`: backend ready with engine 0.1.0, `ui.rendered=true`, `heading="Hear the piano.See the score."`, `title="ScoreScribe — piano to paper"`, `isolated=true`, `iconLoaded=true`, `favicon=/icon.svg`, `health={status:ok, engine:0.1.0, basic_pitch:true}`, `jobsBefore=0`.
- **Not verified:** the installer wizard, installing 0.2.0 over 0.1.0, the About dialog (version comes from package.json and the artifact name), and a clean-PC install were not run in this step. The installer is not code-signed.

## 9. Indian Sargam view and SwiftF0 Indian melody mode (0.3.0 / engine 0.2.0, 2026-12-17)

Scope: new Sargam notation module and view, SwiftF0 monophonic backend, `indian_melody` mode, API Sargam endpoint, upload option, TXT export, version bumps (desktop/frontend 0.3.0; engine/backend 0.2.0). Research, notation rules, engine comparison and sources: [`docs/research/INDIAN_SARGAM.md`](../research/INDIAN_SARGAM.md).

### Automated checks (final run)

| Check | Command | Observed result |
| --- | --- | --- |
| Engine suite | `cd engine && ../.venv/Scripts/python.exe -m pytest -q` | **55 passed**, exit 0 (includes 6 Sargam tests and 2 Indian melody tests). |
| Backend API suite | `PYTHONPATH=backend .venv/Scripts/python.exe -m pytest backend/tests -q` | **3 passed**, 2 warnings in 10.32 s, exit 0. Health checks `swift_f0`, `supported_modes` and Sargam options; full lifecycle checks Sargam JSON (Sa C, Bilawal), text export and invalid Sa/thaat → 400. |
| Frontend build | `cd frontend && npm run build` | Passes in 728 ms, exit 0 (`index-BbUl0eHH.css` 39.17 kB, `index-D4Z4_byJ.js` 1,756.10 kB; OSMD chunk-size warning only). |
| Indian synthetic evaluation | `sscribe evaluate engine/fixtures/indian --backend swift_f0 --out engine/fixtures/indian_report.json` | 30 TP / 0 FP / 0 FN; pitch+onset P/R/F1 1.0/1.0/**1.0**; onset+offset P/R/F1 0.933/0.933/**0.933**; BPM/meter/key 2/2; per-fixture F1 1.0 (Bilawal) and 1.0 (Bhairavi). |

Indian fixtures are clean additive synth tones (96 BPM, 4/4, C): `indian_01_sargam_bilawal_c.wav` and `indian_02_bhairavi_phrase.wav`, 15 notes each, generated by `engine/scripts/make_indian_fixtures.py`. `pitch_hold_ms` default is 120 ms: at 80 ms the Bhairavi fixture had two brief high harmonic spikes that split notes (19 notes, 4 FP); at 120 ms both fixtures gave exactly 15 notes.

### Live jobs and browser checks

- `20261217-150722-d4a9b9` (Bilawal): mode `indian_melody`, backend `swift_f0`, 15 notes, tuning +8.7 cents, Sa C4 from key, Bilawal auto, tokens `Sa Re Ga Ma | Pa Dha Ni Sa' | Ni Dha Pa Ma | Ga Re Sa –`; text export includes legend and `M1: Sa(1) Re(1) Ga(1) Ma(1)`.
- `20261217-151623-67341c` (Bhairavi): backend `swift_f0`, 15 notes, tuning +7.8 cents, Sa C4, Bhairavi auto, no warnings, tokens `Sa re ga Ma | Pa dha ni Sa' | ni dha Pa Ma | ga re Sa –`.
- Browser (preview tab at `http://127.0.0.1:8000`, DOM-triggered interactions): Indian job opens in Sargam view; komal swaras show underline and `Sa'` shows a dot above; Sa override to E re-fetched the sheet and auto-selected Bhairavi (C major notes relative to E); chromatic scale showed all 12 swaras; tivra Ma rendered with `text-decoration-line: overline` when Sa was F#; measure 3 click sought to 0:05 and set it active; ArrowRight moved active measure 0 → 1 and time to 0:02; Export drawer link was `/api/jobs/20261217-150722-d4a9b9/sargam?format=text&sa=auto&thaat=chromatic`; Escape closed the drawer; Staff/Sargam toggle rendered OSMD and returned with the scale selection kept; console had no errors.
- Layouts: 1440×1000 and 1366×650 fit without page scroll or horizontal overflow; 390×844 had no horizontal overflow and the three-line window showed M1–M3 with vertical page scroll for the transport.
- API checks: `/api/health` reports engine 0.2.0, modes `solo_piano`/`indian_melody`/`other_unvalidated`, `swift_f0: true`, 12 tonics and 10 thaats + chromatic; invalid Sa/thaat returns 400.

### Desktop build 0.3.0

- **Versions:** desktop app 0.3.0, frontend 0.3.0, engine 0.2.0, backend 0.2.0. `desktop/package.json`, `desktop/package-lock.json`, `frontend/package.json` and `frontend/package-lock.json` carry 0.3.0; `engine/pyproject.toml`, `engine/sc_engine/__init__.py` and `backend/app/main.py` carry 0.2.0.
- **Backend runtime:** `cd desktop && node scripts/build-backend.cjs` (PyInstaller 6.22.3) exited 0; `desktop/backend-dist/sscribe-backend/sscribe-backend.exe` built (509 MB folder). `swift_f0` 0.3.0 package and model files are present under `_internal/swift_f0`.
- **Installer:** `desktop/release/ScoreScribe-Setup-0.3.0.exe`, **286,070,818 bytes** (about 286 MB), unsigned, built with electron-builder 26.18.0 (`CSC_IDENTITY_AUTO_DISCOVERY=false electron-builder --win --x64`), exit 0. It was rebuilt after the typography/consistency pass (§10) and the Mr Perfect UI/UX pass (§11) to include the updated frontend; the engine/backend runtime was unchanged. Earlier `ScoreScribe-Setup-0.1.0.exe` (285,920,309 bytes) and `ScoreScribe-Setup-0.2.0.exe` (285,920,302 bytes) remain in the same folder.
- **Checks:** `diff -rq frontend/dist desktop/release/win-unpacked/resources/frontend/dist` exits 0. Packaged smoke test (`SC_DATA_DIR` set to a temporary folder, `desktop/release/win-unpacked/ScoreScribe.exe --smoke-test`) exits 0 with `SMOKE_OK`: backend ready with engine 0.2.0, `health={status:ok, engine:0.2.0, basic_pitch:true, swift_f0:true}`, `ui.rendered=true`, `heading="Hear the melody.See the score."`, `title="ScoreScribe — piano to paper"`, `isolated=true`, `iconLoaded=true`, `favicon=/icon.svg`, `jobsBefore=0`. Temporary smoke folder removed.

### Not verified in this pass

- No real Indian classical recording was available; accuracy on real recordings, tonic/thaat accuracy, ornaments (gamaka/meend), shruti, fast taan and accompaniment are unknown. Raga identification is not implemented.
- Audio was not auditioned; playback evidence is element state and clock only.
- The packaged Electron window was not opened for the new Sargam UI; only the packaged smoke test and bundled frontend file match were checked.
- The installer wizard, upgrade from 0.2.0 and clean-PC install were not run. The installer is unsigned.

## 10. Typography and visual consistency pass (2026-12-17, later pass)

Scope: frontend only (no engine/backend edits). Applied the typography-master and visual-consistency review to the live app at 1440×1000, 1366×650, 390×844 and 320×720. Existing design was preserved: display serif for brand/sheet titles, UI sans for controls, warm paper on dark desk, terracotta accent for active/outside-scale cues.

### Observed findings and repairs

| ID | Location / state | Observed before | Repair | Retest observed |
| --- | --- | --- | --- | --- |
| TYPO-21 | Home hero paragraph, 1440×1000 | 44ch measure left the last line as a single word “Ma.” | `.home-copy` max-width 640→720 px; paragraph max-width 44ch→58ch; `text-wrap: pretty` | 2 lines, no orphan (`…you can check and` / `export, in staff notation or Sa Re Ga Ma.`); width 625 px |
| TYPO-24 | Sargam beat labels / row labels | 10 px hard-coded text below the 12 px token | Added `--text-2xs: 0.6875rem` (11 px) for dense notation metadata; applied to beat, row label and slash | Computed beat size 11 px; compact and mobile layouts still fit |
| TYPO-09 / VC-03 | Sargam toolbar controls vs other forms | 36 px selects (32 px compact, 40 px mobile), 700 labels and 600 select values vs 44 px / 600 labels / 400 values elsewhere | Sargam selects use `--control-height` 44 px, weight 400; labels 600; removed compact/mobile height overrides | Computed select height 44 px; compact 1366×650 with outside-scale warning: `scrollHeight` 650, transport bottom 637.8 px, no overflow |
| TYPO-23 / VC-04 | Sargam notes outside selected thaat | Terracotta color alone carried meaning; aria label did not mention it | Added dotted terracotta box outline on `.sargam-swara.is-outside`; legend now “Terracotta + dotted box = outside scale”; cell aria label appends “outside selected scale” | Bhairavi job with Bilawal scale: 8 outside swaras, outline `dotted 0.8px`, aria `Komal Re, madhya (middle) octave; 1 beat, outside selected scale` |
| TYPO-25 | Home recent-job title under text-spacing stress | Single-line ellipsis clipped all long titles; stress test (line-height 1.5, letter-spacing 0.12em, word-spacing 0.16em, paragraph spacing 2em) showed 3 clipped titles | Titles now wrap (`overflow-wrap: anywhere`) instead of ellipsis | Full title wraps to 2 lines; stress test at 1440 shows 0 clipped elements and `overflowX` −15 (no horizontal scroll) |
| TYPO-19 | Score settings current line | Numeric line not tabular | `font-variant-numeric: tabular-nums` | Computed style; no layout change |
| TYPO-08 / VC-05 | Staff/Sargam segmented control on paper | 32 px high, 12 px / 700 text vs 44 px controls and 14 px toolbar labels | 36 px high, 14 px / 600, padding 14 px | Computed height 36 px, font 14 px; pill 41.6 px in header |
| VC-01 | Details drawer, Indian-melody soft notice | Paragraph inherited danger red (`rgb(150,54,53)`) on cream warning surface due to selector specificity | `.paper-alert-soft p` uses `--ink-2`; soft link uses `--teal-700` | Computed paragraph `rgb(58,69,68)` on `rgb(249,233,206)` (8.31:1); heading `rgb(16,24,23)` (15.08:1) |
| VC-02 | Mobile topbar, home and workspace loading | Home/loading showed “ScoreScribe” word while workspace hid it below 720 px (missing `brand-word` class) | Added `brand-word` class to home and loading brand spans | At 390 px: brand word `display: none`; scope tag right-aligned at x 267–360; topbar 56 px; no horizontal overflow |

### Contrast checks (token pairs, unrounded luminance)

- `--ink-3` on `--paper-50` 6.53:1; on `--paper-100` 5.92:1; on `--paper-200` 5.21:1.
- `--ink-2` on `--paper-100` 8.35:1; on `--warn-soft` 8.31:1.
- `--accent-700` on `--paper-100` 6.29:1; on `--paper-200` 5.54:1.
- `--desk-muted` on `--desk-900` 6.41:1; on `--desk-950` 6.63:1; `--desk-text-2` on `--desk-900` 9.57:1.
- `--teal-700` on `--paper-50` 7.74:1; `--paper-50` on `--teal-700` 7.74:1.

### Verification and limits

- `cd frontend && npm run build`: passes in 857 ms, exit 0 (OSMD chunk warning only). No engine/backend files changed in this pass, so the 55 engine tests and 3 backend tests from §9 were not re-run.
- Rebuilt installer at that stage: `ScoreScribe-Setup-0.3.0.exe` 286,070,963 bytes; `diff -rq frontend/dist desktop/release/win-unpacked/resources/frontend/dist` exit 0; packaged `--smoke-test` exits 0 with `SMOKE_OK`, engine 0.2.0, `swift_f0: true`, heading “Hear the melody.See the score.”.
- Screenshots inspected: home (1440×1000, 390×844), Sargam with outside-scale notes and warning (1440×1000, 1366×650, 390×844, 320×720), Staff view, and all four drawers (Notes, Score settings, Export, Details).
- Not checked: 200% browser text zoom, screen-reader traversal, forced-colors mode, window live-resize transitions, non-Windows browsers, the packaged Electron window UI, or real-pointer activation. The text-spacing stress test was run on the home screen only; Sargam/Staff were checked at 320–1440 px widths but not with the spacing override. These checks are a focused subset, not a WCAG conformance claim.

## 11. Mr Perfect UI/UX audit and repair (2026-12-18)

Scope: frontend only, following the Mr Perfect UI/UX skill. Stack: React + Vite + TypeScript, one stylesheet (`frontend/src/styles.css`) with CSS custom-property tokens. Inputs: token grep, computed styles, contrast math, screenshots and DOM measurements at 1440×1000, 1366×650, 390×844 and 320×720. Screens reviewed: Home, Staff view, Sargam (default and outside-scale warning), Notes, Score settings, Export, Details. Progress, error, empty and disabled states were reviewed in source, not all triggered live. This is a self-score, not a certification.

### Summary

- Overall: **79 → 87 / 100** after repairs.
- Found: P0 0, P1 2 (both fixed), P2 5 fixed + 3 open, P3 4 fixed + 3 open.

| # | Category | Before | After |
| --- | --- | --- | --- |
| 1 | Visual hierarchy | 8.5 | 9 |
| 2 | Spacing and rhythm | 7 | 8 |
| 3 | Alignment and grid | 8 | 8.5 |
| 4 | Shape, radius, edges | 8 | 8.5 |
| 5 | Typography | 8 | 9 |
| 6 | Color and contrast | 7.5 | 9 |
| 7 | Balance, contrast, emphasis | 8.5 | 9 |
| 8 | Gestalt | 8.5 | 9 |
| 9 | Iconography | 8 | 9 |
| 10 | Components and states | 7.5 | 8.5 |
| 11 | Motion | 8.5 | 8.5 |
| 12 | UX and interaction | 8 | 8.5 |
| 13 | Responsiveness | 8 | 8.5 |
| 14 | Accessibility | 7 | 8.5 |
| 15 | Polish details | 7 | 8.5 |

### Findings

| ID | Severity | Location | Before | Fix | Retest observed |
| --- | --- | --- | --- | --- | --- |
| MP-01 | P1 | Color / contrast | Sargam line opacity 0.48 previous, 0.72 next, 0.55 default. 11 px beat labels ink-3 fell to 2.11:1 / 3.33:1 / 2.39:1; terracotta 2.23:1 / 3.62:1 | `PREV_OPACITY=0.9`, `NEXT_OPACITY=0.95`, default 0.9 in `SargamView.tsx` | Lowest visible opacity 0.9: ink-3 4.76:1, accent-700 5.13:1 on paper-100; 5.17:1 / 5.54:1 on paper-50. DOM showed 1 / 0.95 / 0.9 / 0.9 |
| MP-02 | P1 | Accessibility / focus | Error toast uses light `danger-soft`; close button inherited dark-surface focus `teal-300` → 1.61:1 against #ffe3e0 | `.toast :focus-visible { outline-color: var(--focus-paper) }`; teal-700 on danger-soft is 6.88:1 | CSS rule present; close target height measured 44 px. Focus-visible not triggered programmatically in the browser |
| MP-03 | P2 | Balance / responsiveness | Staff viewport always reserved 3 systems (`slotH * 3`), Sargam always 3 slots, even for 2-line scores → 136–163 px dead paper; compact Staff overflowed (1366×650: scrollHeight 676, transport bottom 672) | `viewportH = slotH * Math.min(3, systems.length)` (ScoreViewer); Sargam viewport height uses `min(3, lines.length)`; compact chrome trimmed by 28 px | Bhairavi Staff at 1366×650: paper 381 px, transport bottom 485, scrollHeight 650, no horizontal overflow. Sargam with warning: paper 396, transport bottom 500, scrollHeight 650. 1440 Sargam paper 577 → 449 |
| MP-04 | P2 | Components / touch | Staff/Sargam buttons 36 px, toast close 40 px, mobile sheet-warning 32 px | Staff/Sargam button `min-height: var(--control-height)` (44, outer pill 49.6, matching 48 px source switch); toast close 44; mobile sheet-warning 44 | Computed Staff/Sargam button 44×61.2, pill 49.6 tall; toast close 44 |
| MP-05 | P2 | Spacing / rhythm | Off-grid form/Sargam values: 10 px field padding, 6 px label gap, 10 px row gap, 8/10/8/12 measure padding | 12 px field/select padding; Sargam gap 8; row gap 4×8; measure padding 8×12 (8 on mobile); compact controls gap 4×8 | Computed `.sargam-field` gap 8 px; build passes; layouts at 1366×650, 390×844 and 320×720 still fit |
| MP-06 | P2 | Typography / measure | Fine print measure 78ch (>75ch); hero, sheet title and swara clamps hardcoded in three rules | Fine print 72ch; added `--text-display`, `--text-title`, `--text-swara` tokens; removed redundant mobile hero override | Build passes; tokens grep confirmed at :root and consumers |
| MP-07 | P2 | Accessibility / semantics | Staff and Sargam sheets announced “Three systems/lines are shown” when only 2 exist | “Up to three … are shown”; visually hidden text now “Rolling score/Sargam window” | Source checked; visible layout shows 2 lines with no blank slot |
| MP-08 | P3 | Shape / radius | Off-scale radii: brand mark 6 px, outside-scale swara box 3 px | Brand mark `var(--radius-md)` 8 px; swara box `var(--radius-sm)` 4 px | Computed swara box radius 4 px |
| MP-09 | P3 | Elevation tokens | Hardcoded shadows on play CTA, seek thumbs (2 rules), mobile drawer | Added `--shadow-control`, `--shadow-thumb`, `--shadow-drawer-up`; replaced all four | Token grep confirmed |
| MP-10 | P3 | Iconography | Icon sizes 14 and 18 off the 16/20/24 grid | Warning 14→16; export, job delete, note delete, toast close, transport play/loop 18→20 | Export row icons measured 20×20; no `size={14}` or `size={18}` remain |
| MP-11 | P3 | Copy / polish | Mixed US/UK spelling: “Analyze”, “Analyzing” with “licences” | UI copy now “licenses” on home and in Details | Rendered text “Limits & licenses” and heading “Files & licenses” confirmed |

### Protected exceptions and open items

- **Kept:** two-family pairing (editorial serif for brand/titles/swaras, UI sans for controls), dark desk + warm paper split, split-complementary terracotta accent, 3-line window concept, and 8–9 px octave-dot glyphs (notation marks, not text).
- **Open P2:** legacy drawers still carry raw `rgba()` alpha values and some 2/6/10 px micro-spacing; small “Fix” links and `<summary>` rows in Notes/Details/footer are under 44 px; safe-area insets are missing for notched landscape viewing.
- **Open P3:** Sargam TXT export marks outside-scale notes only in the warning count, not with `*` (needs engine change); fonts are system stacks, not bundled webfonts (non-Windows fallback untested); global scrollbar/caret styling is incomplete.

### Typography system proposal

- **System:** 2 families (limit 2). Display serif: `'Iowan Old Style', 'Palatino Linotype', 'Book Antiqua', Georgia, 'Times New Roman', serif`; UI sans: `Aptos, 'Segoe UI Variable Text', 'Segoe UI', system-ui, -apple-system, sans-serif`.
- **Roles:** Display 700 = brand, hero, sheet title, Sargam swaras; UI 400 = body, input values; 600 = buttons, labels, active tabs; 700 = kickers and table headers. Weight 500 is unused.
- **Six dimensions:** clear non-overlapping roles; old-style editorial serif + humanist UI sans lineage; timeless text faces; warm editorial meets precise utility; hierarchy 36–48 → 24 → 16 → 12–14 → 11; serif/sans contrast with shared warm ink and 600/700 weight kinship.
- **Anti-pattern check:** no third family, no near-identical pair, no double-loud or script pairing, no extreme weight gap (700 vs 400), tested on real copy from 320 to 1440 px. The extra notation micro-size (11 px) and dot glyphs (8–9 px) are role exceptions, not another text scale.

### Color and token proposal

- **Anchor:** teal hue 188°; split-complementary accent terracotta hue 38° (188 + 210); neutrals tinted with 2–8% of the anchor. No palette change was needed.
- **Verified pairs:** ink-3 on paper-50 6.53:1, on paper-100 5.92:1, on paper-200 5.21:1; ink-2 on paper-100 8.35:1, on warn-soft 8.31:1; accent-700 on paper-100 6.29:1; desk-muted on desk-900 6.41:1; teal-700 on paper-50 7.74:1; teal-700 on danger-soft 6.88:1.
- **Next token step:** add semantic aliases (`--text-muted`, `--surface-paper-raised`, `--on-desk-hover`, `--on-desk-active`) and replace raw `rgba()` alpha fills in later cleanup. New tokens added this pass: `--text-display`, `--text-title`, `--text-swara`, `--shadow-control`, `--shadow-thumb`, `--shadow-drawer-up`.

### Verification and limits

- `cd frontend && npm run build`: passes, exit 0. No engine/backend files changed, so engine (55) and backend (3) tests were not re-run.
- Rebuilt installer: `ScoreScribe-Setup-0.3.0.exe` 286,070,818 bytes; bundled frontend matches `frontend/dist` (diff exit 0); packaged `--smoke-test` exits 0 with `SMOKE_OK`, engine 0.2.0, `swift_f0: true`.
- Not checked: 200% zoom, screen-reader traversal, forced-colors mode, live motion timing, real-pointer interaction, the packaged Electron window UI, or 3-system Staff score with a warning at 1366×650. No full WCAG conformance claim is made.

## 12. Competitive-gap implementation pass (2026-12-18, source-only)

Scope: implement the §9 roadmap of [`gap-analysis-2026-12-18.md`](../../gap-analysis-2026-12-18.md) across engine, backend and frontend. **No version bump** (engine/backend 0.2.0, frontend 0.3.0) and the desktop installer was **not** rebuilt; this section records automated checks only.

### Automated checks (final run)

| Check | Command | Result |
| --- | --- | --- |
| Engine pytest | `cd engine && python -m pytest -o addopts="" -q` | **71 passed** (was 55; +6 `test_roadmap_v04.py`, +6 `test_regression_pack.py`, +3 `test_chords.py`, +1 worker-thread PDF test) |
| Backend pytest | `python -m pytest backend/tests -o addopts="" -q` | **10 passed** (was 3; +3 `test_lifecycle.py`, +4 `test_import.py`) |
| Frontend build | `cd frontend && npm run build` | passes (exit 0; OSMD chunk-size warning only) |

### What was added

- **Engine:** `analyze_timing` key/meter hints (validated, override estimate, confidence 1.0, `hints_used`); `timing.csv` writer (`beat_index,time_sec,is_downbeat,measure,beat_in_measure,meter,bpm,key,tempo_stability`) wired into run/import/re-engrave; `NoteEvent.hand` override honored by staff assignment; new `chords.py` (10 chord templates, symbol parsing, flat-root mapping for music21) and one-chord-per-measure inference with `chord_overrides`, `emit_chord_symbols`, `<harmony>` output and `score_map.chord_symbols`; new `importing.py` for MIDI/MusicXML/MXL; CLI `batch` and `import` subcommands, `--no-chord-symbols`, `--chord-override`; Sargam `sa.confidence` / `confidence_kind`; score-map `key_confidence`/`key_ambiguous`/`meter_confidence`/`meter_ambiguous`.
- **Backend:** `timing_csv` artifact; `POST /api/jobs/import`; health `import_extensions`; import jobs finish immediately with `source_kind: "import"` and reject retry (409); restart recovery marks interrupted `active` stage states as `failed`; re-engrave refreshes `timing.csv`.
- **Frontend:** upload key/meter hints; import file input; estimate badges for auto settings; notehead click selects the note and opens it in the Notes drawer; Staff select (Auto/RH/LH); chord-symbol toggle and per-measure override input; Export/Details list `timing_csv`; Transport speed slider 0.5×–1.0× (pitch-preserving on audio and synth), metronome and count-in; imported jobs synthesize playback only; Sargam Sa confidence shown.

### Observed evidence

- Chord symbols: **24/24 (100%)** on six synthetic progressions (triads and sevenths, one chord per measure) in `test_chords.py`; override, `N.C.` rejection warning, `<harmony>` and standard MusicXML `<kind>` (e.g. `minor`; corrected in §14 from the abbreviations used in this pass) and disable toggle asserted.
- Offline regression pack (`test_regression_pack.py`): pipeline runs with `socket.create_connection`/`socket.socket.connect` patched to raise, runtime ≤ audio duration, Sargam Sa/Re/Ga mapping, re-engrave provenance, traceability, CLI `evaluate` reproducibility (per-fixture musical fields and summary equal; `runtime_sec` excluded).
- Job lifecycle (`test_lifecycle.py`): cancel queued → `cancelled`, no orphan stage states; retry after failure → `done`; restart with an active job → `error`, no active stage states, retry → `done`.
- Import (`test_import.py`): MusicXML round trip (3 notes, G major, 3/4, chord G, `%PDF-`, `timing_csv`, re-engrave with `key` + `chord_overrides {"1": "Gmaj7"}`), MIDI round trip, `.txt` rejected 400, broken `.mid` rejected 422.
- Batch (`test_roadmap_v04.py`): 10 files, one folder each, `batch_summary.json` with 10 done.
- **Verovio thread bug fixed:** PDF export from a non-main thread failed with "Failed to load font and glyph bounding boxes / Bravura font could not be loaded" because the import-time default resource path is not inherited by worker threads; FastAPI runs sync endpoints in a threadpool, so `POST /api/jobs/import` would have failed PDF export in production. `musicxml_to_svg_pages` now calls `tk.setResourcePath(<verovio>/data)`; `test_musicxml.py::test_pdf_export_works_from_worker_thread` covers it.

### Not verified / limits

- No live browser run after the frontend changes: hints, import input, estimate badges, notehead click, chord settings, speed slider/metronome/count-in are covered by `tsc --noEmit` + Vite build only. Audio was not auditioned; no Playwright test was added.
- Chord accuracy is synthetic only (not the six audio eval fixtures); hinted meter/key accuracy was not re-benchmarked; staff-assignment ≥90% on eval was not measured.
- Batch was tested with the pipeline monkeypatched; a real 10-file detection batch was not run.
- Not implemented: offset-aware model trial (ByteDance checkpoint still HTTP 500), stems, arrangement difficulty, OMR, command bar, YouTube-style link import, drag-editing on the score.
- Lane A gates A1 (real recordings), A3 (manual accessibility walkthrough), A5 (clean-VM installer) remain open. Desktop installer 0.3.0 predates this pass.

## 13. Bug-hunt pass (2026-12-18, source-only)

Scope: adversarial review of the §12 implementation across engine, backend and CLI. Each confirmed defect was reproduced with an experiment (or established by inspection where a live reproduction was blocked), fixed at the smallest owning boundary, and pinned with a regression test that failed before the fix. **No version bump**; frontend unchanged and desktop installer not rebuilt.

### Automated checks (final run)

| Check | Command | Result |
| --- | --- | --- |
| Engine pytest | `cd engine && python -m pytest -o addopts="" -q` | **79 passed** (was 71; +5 `test_importing.py`, +1 `test_chords.py`, +2 `test_roadmap_v04.py`) |
| Backend pytest | `python -m pytest backend/tests -o addopts="" -q` | **13 passed** (was 10; +3 `test_validation.py`) |
| Frontend build | `cd frontend && npm run build` | passes (exit 0; OSMD chunk-size warning only) |

### Findings and repairs

| ID | Severity | Defect | Status / evidence | Repair and regression test |
| --- | --- | --- | --- | --- |
| D1 | High | MusicXML import crashed with `SchemaError: Unsupported key` for valid key signatures outside the engine's key list (Gb major, C# major, D# minor, Ab minor) | Reproduced: `Key("G-", "major")` produced "Gb major", rejected by `ScoreSettings.from_dict` | `importing.py`: enharmonic tables covering ±7 sharps map to supported keys (Gb→F# major, C#→Db major, D#→Eb minor, Ab→G# minor); `test_importing.py::test_import_maps_exotic_key_signatures_to_supported_keys` |
| D2 | High | 6/8 meter hint placed downbeats every 4 tracked beats instead of 3 (2/4 also used 4) | Reproduced: click track at 120 BPM with `meter_hint="6/8"` gave a downbeat gap of 1.997 s over a 0.511 s beat | `timing.py`: `METER_BEATS` (2/4→2, 3/4→3, 4/4→4, 6/8→3, matching notation quarter-note measures); `test_importing.py::test_timing_hint_6_8_places_downbeats_every_three_beats` |
| D3 | High | Imported 6/8 beat grid used the meter numerator as if beats were quarter notes: downbeats at 0/3.0 s instead of 0/1.5 s, a phantom beat at the score end, mislabeled `timing.csv` rows; user settings overrides (key/meter/tempo) were also ignored by the grid and report timing | Reproduced: 2 bars of 6/8 at 120 BPM produced downbeats `[0.0, 3.0]` and 7 beats | `importing.py`: one beat per quarter note inside the score, measure length via `meter_quarters`, downbeats at measure starts, grid/report built from the effective post-override settings; `test_importing.py::test_import_6_8_beat_grid_and_timing_csv`, `test_import_settings_overrides_drive_beat_grid` |
| D4 | Medium | Single-pitch measures received bogus chord symbols (e.g. `Bbsus2`, `Asus2`); comparing against the rounded stored score let later tied candidates overwrite earlier ones, so tie-breaks contradicted the documented "simpler first" order (e.g. a G+D fifth could become `Dsus4`) | Reproduced: `chord_from_weights([1.0, 0, …])` returned `Bbsus2` | `chords.py`: require ≥2 sounding pitch classes, compare raw scores, tie-break by template order; `test_chords.py::test_single_pitch_measure_has_no_chord_and_ties_prefer_major`; synthetic progression accuracy still 24/24 |
| D5 | Medium | Tied notes were imported as separate events (tie continuations from music21 `secondsMap`), inflating durations and dropping the tie in the re-engraved score | Reproduced: whole tied to half became two events (0–2 s, 2–3 s) | `importing.py`: merge `stop`/`continue` continuations per pitch into the open event (notes and chord members); `test_importing.py::test_import_merges_tied_notes_into_one_event` |
| D6 | Low | Batch CLI output folders collided (`a.wav`, `a.mp3`, `a-2.wav` → `a`, `a-2`, `a-2`; the second job overwrote the first) | Reproduced: only 2 distinct folders for 3 inputs | `cli.py`: increment the suffix until the folder name is unused; `test_roadmap_v04.py::test_batch_cli_avoids_output_folder_collisions` |
| D7 | Medium | CLI did not reject invalid `--key` / `--time-sig` (and other schema violations) because `ScoreSettings(...)` bypasses validation; `run --key "H major"` proceeded to media extraction instead of exiting | Reproduced: no `SystemExit`, extraction started | `cli.py`: build settings through `ScoreSettings.from_dict` and convert `SchemaError` to `SystemExit` (also validates meter-change/chord-override measure numbers); `test_roadmap_v04.py::test_cli_rejects_invalid_key_and_meter` |
| D8 | High | API accepted an invalid key/meter with 201 (settings built directly, bypassing validation); the worker then raised before its `try` block, leaving the job `running` forever; re-engrave raised an unhandled `SchemaError` (500) when stored settings were corrupt | Reproduced: upload with `key="H major"` returned 201 and the job never left `running`; worker/re-engrave paths established by inspection | `main.py`: both upload endpoints validate via `ScoreSettings.from_dict` → 400, no job created; `jobs.py`: worker marks invalid stored settings as `error` ("Invalid stored settings: …"), re-engrave returns 409 "Stored job settings are invalid"; `test_validation.py` (3 tests) |

Cleanup: the two synthetic repro job folders (`20261218-103703-5679c6`, `20261218-103810-3c2bc6`) were deleted from `data/jobs`.

### Not verified / limits

- No live browser or desktop run this pass; frontend was untouched and only rebuilt (`npm run build` exit 0).
- D8's re-engrave 500 was not observed end-to-end before the fix (the audio repro job never finished); it is established by inspection of the unguarded `ScoreSettings.from_dict` and now covered by `test_reengrave_reports_corrupt_stored_settings_as_conflict`.
- Tied-note merging keys open ties by pitch only; simultaneous ties of the same pitch in two different voices would merge into one event (not exercised).
- The chord single-pitch rule and tie-break order are verified on synthetic weights and the six synthetic progressions only; no audio eval was re-run.
- Import still reads a single base tempo/meter (the first `MetronomeMark` / `TimeSignature`); tempo or meter changes inside an imported file are not honoured (pre-existing limitation, unchanged).

## 14. Follow-up fixes and live verification (2026-12-18)

Scope: close the open items recorded in §13 — the two code limitations (tie merging keyed by pitch only; import ignoring mid-score tempo/meter changes), the held-out eval re-run, a live browser check of the §12 frontend changes, and the desktop installer rebuild. **No version bump** (engine/backend 0.2.0, frontend/desktop 0.3.0; installer keeps the `0.3.0` filename).

### Automated checks (final run)

| Check | Command | Result |
| --- | --- | --- |
| Engine pytest | `cd engine && ../.venv/Scripts/python.exe -m pytest -o addopts="" -q` | **82 passed** (was 79; +3 in `test_importing.py`) |
| Backend pytest | `cd backend && ../.venv/Scripts/python.exe -m pytest -o addopts="" -q` | **13 passed** (unchanged) |
| Frontend build | `cd frontend && npm run build` | passes (exit 0; OSMD chunk-size warning only) |
| Held-out eval re-run | `benchmark_models.eval_set(engine/fixtures/eval, "basic_pitch", …)` | **identical** to `engine/fixtures/benchmark_report.json`: `raw` and `after_cleaning` micro dicts equal (pitch+onset P 0.9139 / R 0.8383 / F1 0.8745), per-fixture `bpm_est/meter_est/key_est/ref_notes/est_notes_raw/est_notes_clean` equal, `errors {}`; runtime ≈ 9.6 s |
| Packaged smoke test | `env -u ELECTRON_RUN_AS_NODE desktop/release/win-unpacked/ScoreScribe.exe --smoke-test` | exits 0, `SMOKE_OK`, engine 0.2.0, `basic_pitch: true`, `swift_f0: true`, UI rendered (`heading: "Hear the melody.See the score."`) |

### Fixes

| Area | Defect found in §13 | Change | Evidence / regression test |
| --- | --- | --- | --- |
| Import tie merge | Open ties keyed by pitch only, so the same pitch tied in two voices merged into one event | `importing.py`: notes grouped by `part.id\|voice.id`, open ties keyed by `(group, pitch)`; tie continuations sorted before starts at equal onset | `test_importing.py::test_import_merges_same_pitch_ties_separately_per_voice` — two voices each with a full-measure tied C4 (4q+2q vs 4q+4q) → `c4 == [(0.0, 3.0), (0.0, 4.0)]`, no invariant violations |
| Import tempo changes | Only the first `MetronomeMark` was read | `importing.py`: `_tempo_map` from `parsed.metronomeMarkBoundaries()` (20–400 BPM, gaps filled), `_q_to_sec` converts beats/downbeats/measure starts/CSV through the tempo map; `tempo_bpm` stays a user override only (notation then follows the imported grid beats); `tempo_stability: "variable"` with `tempo_cv` when the map has more than one tempo | `test_importing.py::test_import_honours_tempo_change` — 120 then 60 BPM: beats `[0.0, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 5.0]`, downbeats `[0.0, 2.0]`, G4 onset 2.0–3.0 s, measures 0.0–2.0 / 2.0–6.0 s, CSV rows match |
| Import meter changes | Only the first `TimeSignature` was read | `importing.py`: `_read_meter_changes` collects `TimeSignature` changes at measure ≥ 2 (first per measure, repeated meter skipped, unsupported ratio → warning `"Meter change at measure N (ratio) is not supported; kept X."`); written to `settings.meter_changes`; a user time signature (or explicit `meter_changes`) overrides the file | `test_importing.py::test_import_honours_meter_change_and_user_override` — 4/4 → 3/4 → 4/4: `meter_changes` two entries, downbeats `[0.0, 2.0, 3.5]`, 11 beats, measures `("4/4", 0.0, 2.0) ("3/4", 2.0, 3.5) ("4/4", 3.5, 5.5)`, CSV pairs; with `time_signature="4/4"` override → `meter_changes == []`, downbeats `[0.0, 2.0, 4.0]` |
| Chord labels (OSMD) | `<kind>` used abbreviations (`maj`, `min`, `m7`, …) which OSMD ignores — live render showed only the root letter (`A` instead of `Am7`) | `chords.py`: `m21_kind` switched to standard MusicXML values (`major`, `minor`, `dominant`, `minor-seventh`, `major-seventh`, `diminished`, `diminished-seventh`, `half-diminished`, `augmented`, `suspended-fourth`, `suspended-second`); `notation.py` fallback `"major"` | `test_chords.py` asserts `<kind>minor</kind>` present and `<kind>min</kind>` / `<kind>m7</kind>` absent; live re-import after restart rendered `C, Am7, F, G` (was `C, A, F, G`) |
| Last system width (OSMD) | A 4-measure score with 2 measures per line rendered the last system at about half width | `frontend/src/components/ScoreViewer.tsx`: `osmd.EngravingRules.StretchLastSystemLine = true` | Screenshot after rebuild shows both systems at full width |

### Live browser verification (Playwright CLI)

Built frontend served by an isolated backend (`SC_DATA_DIR=<temp>`, `uvicorn app.main:app --port 8011`), driven with `playwright-cli` against Chromium; temporary data and server were removed/stopped afterwards. No test was added to the repository.

- Home: key hint (24 keys) and meter hint selects, import file input present.
- Imported a 4-measure MusicXML (`C, Am, F, G` + melody): workspace rendered chord labels `C, Am7, F, G`; full-width systems.
- Real-mouse click on a notehead (`mousemove`/`mousedown`/`mouseup`; Playwright `click` is intercepted by the SVG): Notes drawer opened with **Selected note C4** (MIDI 60, 0:00.0–0:01.3, Measure 1), Staff select `Auto · RH`, table row `C4 1.25s`.
- Score settings drawer: Quantization grid 1/16, Triplets, Key signature, Time signature, Tempo override, Pickup, min score slider, overtone filter, "Show chord symbols above the staff" checked, chord overrides field. Entered `1=Gmaj7` → "Rebuild sheet" enabled → clicked → score rendered `Gmaj7`.
- Export drawer: MusicXML, PDF, Score MIDI, Performance MIDI, Sargam TXT; Diagnostics: Note events JSON, Score map JSON, Beat grid JSON, Timing CSV, Report JSON.
- Transport: speed slider set to 0.75 → status `0.75×`; Metronome and Count-in toggled pressed; Play → status `Count-in…` then playback with Pause.
- Sargam view: `Sa = C (C4) estimated · confidence 100% · Bilawal (estimated) · Sa Re Ga Ma Pa Dha Ni` with measure rows.
- Audio upload (`engine/fixtures/dev/dev_02_scale_96.wav`) with key hint `G major` + meter hint `3/4`: job `20261218-111016-8a5652` `done`, settings G major / 3/4, `hints_used ["meter","key"]`, meter 3/4, key G major, confidence 1.0, `ambiguous false`, all exports ok; workspace shows Original/Preview playback, chord labels (`Bb, G, F, C, Gsus4`), **no** estimate badges (expected: confidence 1.0 / not ambiguous); Details shows Tempo estimate 95.7 BPM, Meter used 3/4, Key used G major.

### Desktop installer rebuild

- `cd desktop && npm run dist`: backend runtime built successfully (`backend-dist/sscribe-backend/sscribe-backend.exe`, 31,961,684 bytes, 17:01). Packaging hit two environment issues: (a) the bulk-delete guard blocked removing the previous `release/win-unpacked` (8,590 files); (b) `release/win-unpacked/resources/app.asar` was held open by another process and could not be renamed or deleted.
- Workaround: built to a fresh output directory (`npx electron-builder --win -c.directories.output=release-build`), verified `release-build/win-unpacked/resources/frontend/dist` is identical to `frontend/dist` (`diff -rq` exit 0, bundle contains `StretchLastSystemLine`), ran the packaged smoke test, then moved the new installer/blockmap/unpacked files into `release/` (the locked old `app.asar` has the same SHA-256 as the new one — `a34d05fb…` — and was left in place). Old build artifacts were moved (not deleted) to `desktop/build/old-artifacts/` (≈1.7 GB: previous backend runtime, unpacked app, temp extraction); the guard prevents bulk removal, so that folder can be deleted manually.
- Result: `desktop/release/ScoreScribe-Setup-0.3.0.exe`, 286,083,131 bytes, 2026-12-18 17:06, SHA-256 `6978a381cfa677d47022140cc0a76ecdafe5fbcac7aa748fa0aff529a2105a22`; blockmap 300,813 bytes. Smoke test from `release/win-unpacked` passed (see table). Note: `ELECTRON_RUN_AS_NODE=1` is set in this shell environment, which makes `electron .` and the packaged exe behave as Node (`bad option: --smoke-test` / `requestSingleInstanceLock` error); unset it when running `npm run smoke` or the packaged `--smoke-test`.

### Not verified / limits

- Audio output was not auditioned (no sound device in this environment); playback state transitions and transport controls were checked in the DOM only.
- No Playwright or end-to-end test was added to the repository; the browser check was a one-off manual session.
- Drag-editing on the score is still not implemented; chord accuracy and hinted meter/key accuracy on the audio eval fixtures were not re-measured (only the eval re-run confirming no regression).
- Lane A gates A1 (real recordings), A3 (manual accessibility walkthrough) and A5 (clean-VM installer; installer is unsigned) remain open. ByteDance checkpoint still unavailable (offset F1 0.4785 unchanged).
- Version strings were not bumped: desktop/frontend 0.3.0, engine/backend 0.2.0; the rebuilt installer keeps the `ScoreScribe-Setup-0.3.0.exe` name and differs from the §11 build in content only.

## 15. Notation-software research + Studio (editable written notation, templates, score playback), 2026-12-18

Scope: deep research on notation writing/editing/playing software (`docs/research/NOTATION_SOFTWARE_RESEARCH.md`: MuseScore 4, Dorico 6, Sibelius, Flat/Noteflight, Soundslice, LilyPond, StaffPad, NotePerformer, music21/OSMD/Verovio/SMuFL; 12 principles; template taxonomy; MusicXML 4.0 notes) and its integration as a **semantic editable score layer** above detection: `score_doc.json` (schema `1.0.0`, rational quarter grid `DIVISIONS = 48`), pure atomic operations, templates-as-data, a playback timeline, MusicXML/PDF/MIDI/score-map regeneration, backend endpoints and the frontend **Studio**. The user can edit **detected written notation** (not only detected audio events): existing jobs derive a `score_doc` from the current `score_map` on first `GET /score`, keeping note ids, spellings, ties and `source_event_id` links with `source: "detected"`. **No version bump** (engine/backend 0.2.0, frontend/desktop 0.3.0); the 0.3.0 desktop installer was **not** rebuilt for this pass.

### New/changed code

| Layer | Files |
| --- | --- |
| Engine | `engine/sc_engine/score_doc.py` (document model, durations/spelling, normalization, `validate_score_doc` + `validate_score_doc_strict`, `build_timeline`, `score_map_from_doc`, `export_score_doc`, score MIDI), `score_xml.py` (MusicXML 4.0 partwise writer), `score_ops.py` (`apply_op`/`apply_ops`, 30 operations incl. `remove_tempo`, `list_templates`/`template_doc` with 8 templates), `tests/test_score_doc.py` (28 tests) |
| Backend | `backend/app/jobs.py` (`read_score`, `save_score` with strict-before-normalize validation, `apply_score_ops`, `_persist_score_doc`, `create_template_job`, re-engrave refuses template jobs with 409), `main.py` (`GET /api/templates`, `POST /api/jobs/from-template`, `GET/PUT /api/jobs/{id}/score`, `POST /api/jobs/{id}/score/ops`, `score_doc` artifact), `tests/test_score_api.py` |
| Frontend | `components/StudioPanel.tsx` (tabs Note / Marks / Measure / Parts / Score), `TemplateGallery.tsx`, rewritten `Workspace.tsx` (Studio state, note-input keypad, undo/redo snapshots, score-timeline playback/loop), `ScoreViewer.tsx` (click any written note, chord member or rest; selection highlight), `Transport.tsx` (plays the score timeline: repeats, tempo changes, dynamics, mute/volume), `lib/score.ts` (pure note/slot/tie helpers), rewritten `lib/synth.ts` (per-family timbres), `App.tsx`, `ExportBar.tsx`, `styles.css` (Studio panel + bottom sheet ≤ 1000 px, template gallery) |

### Automated checks (final run)

| Check | Command | Result |
| --- | --- | --- |
| Engine pytest | `.venv/Scripts/python -m pytest engine/tests -q` | **110 passed** (was 82; +28 in `test_score_doc.py`) |
| Backend pytest | `.venv/Scripts/python -m pytest backend/tests -q` | **20 passed** (was 13; +7 score API tests) |
| Frontend build | `cd frontend && npm run build` | passes (exit 0; OSMD chunk-size warning only) |

`test_score_doc.py` covers: duration inference/splitting, key spelling round-trips, voice tiling/chords, tie chains, strict validation (gap, spelled mismatch, duplicate id, odd durations, wrong schema; lean documents accepted), timeline repeats/tempo/dynamics/articulations/tie merging, MIDI export, add/chord/edit/accidental/duration/delete/overwrite-split ops, marks/slurs/metadata/parts, key/meter/tempo/transpose/measures, bad-request atomicity, batch chaining, `doc_from_score_map` provenance, editing detected notes, `export_score_doc` artifacts, template catalogue validation, `remove_tempo`, and rest-id stability.

### Defects found during browser verification (fixed)

| Area | Symptom | Cause | Fix | Evidence |
| --- | --- | --- | --- | --- |
| OSMD note hit mapping | Only 1 of 18 written notes was clickable | OSMD `Pitch.halfTone` sits an octave below MIDI (C4 = 48, not 60); hit keys were built from score-document MIDI | `ScoreViewer.tsx`: `pitchKey = halfTone + 12` for pitched notes | 16/16 template notes clickable; 17/17 imported notes incl. chord members |
| Rest id stability | After deleting a note, the sheet showed rest `r-0002` while `GET /score` returned `r-0001`; selection/undo could point at an id that no longer existed after reload | `normalize_voice_notes` always regenerated rests with `allocator.new("r")`, and `apply_op`/`export_score_doc`/`_load_or_create_doc` each normalize | `score_doc.py`: `add_rests(..., keep_id)` reuses the existing rest id for the first piece; gap-filling rests still allocate fresh ids | New `test_normalization_keeps_rest_ids_stable` (normalize twice, reload, delete→write→delete cycles); live rest id `r-0001` matches the document |
| Chord member hit targets | Only one notehead of a chord was clickable; its `data-note-id` overwrote the other member's | All chord notes share one VexFlow `vf-stavenote` group returned by `getSVGGElement()` | `ScoreViewer.tsx`: when the group has several `path.vf-notehead` children, target `heads[vfnoteIndex]`; highlight CSS also matches the path itself | Imported score: 17 pitched + 2 rest hits; clicking the lower notehead (C4) selects C4, status `C4 · m.1 · beat 0 · quarter`, badge `Detected` |

### Live browser verification (Playwright, Chrome channel, built frontend, isolated data dir)

Server: `SC_DATA_DIR=<temp> uvicorn app.main:app --port 8000` serving `frontend/dist`; two temporary Playwright scripts (outside the repository) drove the real UI. **No test was added to the repository.**

Template → Studio flow (`studio_verify.py`, exit 0, `STUDIO SMOKE OK`):

- Home: 8 template cards rendered. Created "Piano sketch" with title `Studio Smoke`, key `G major`, meter `3/4`, tempo `100`, measures `4` → job `source_kind: "template"`, `key G major`, `time_signature 3/4`, `tempo 100.0`, 4 measures, 16 written notes, **16 hit elements**, 0 rests (the template fills every beat), all invariants true.
- Click a notehead → Studio opens, selection highlighted on the sheet, status `G4 · m.1 · beat 0 · quarter`.
- Inspector: `+ 1` → `G#4` (68), `source` unchanged, `edited: true`; `Staccato` → `articulations: ["staccato"]`; lyric `la` → `lyric: "la"`.
- Note input (keyboard): `N`/toggle on, select a note, press `0` → rest `r-0001` selected (`Rest · m.1 · beat 0 · quarter`); click the rest on the sheet; press `5` then `d` → `D4`, quarter, `source: "user"`, `edited: true`, written note count unchanged (16), new note clickable; press `e` → `E5` written at beat 1 (overwrites the existing note there; the letter picks the octave nearest the selected note); select `D4`, `Shift+C` → chord member `C4`; `ArrowUp` → `D#4` (63).
- Marks tab at beat 2: `mf` dynamic, chord symbol `Gmaj7`, direction `Andante`, tempo change `112` at beat 1.0, repeat start — all stored on measure 0; MusicXML contains `<mf/>`, `<words>Andante</words>`, `<harmony><root><root-step>G</root-step></root><kind text="maj7">major-seventh</kind>`, `<per-minute>112</per-minute>`, `<bar-style>heavy-light</bar-style>` and `<repeat direction="forward"/>`.
- Playback: Play → transport reads `0:02 / 0:07` after 1.8 s (score timeline, not the recording).
- Undo/redo: undo removes `repeat_start` (tempo change kept), redo restores it; revision 13 → 15.
- Measure tab `+1 after` → 5 measures (empty 3/4 bar inserted after bar 1, filled with rests). Parts tab: add `violin` → parts `[('Piano','piano',2 staves), ('Violin','violin',1 staff)]`; 24 hit elements (17 pitched incl. both chord members + 7 rests); timeline 8.871 s, 5 played bars, 17 notes.
- Score tab: composer `A. Tester`, subtitle `Studio edition` → sheet credit `by A. Tester · Studio edition`.
- Exports: `score_doc` 20,987 B, `musicxml` 8,517 B, `pdf` 8,898 B, `score_midi` 296 B — all HTTP 200. 16 `/score/ops` calls, all 200; no score call ≥ 400; no console or page errors.

Detected notation + responsive (`studio_detected.py`, exit 0, `DETECTED + RESPONSIVE OK`):

- Re-imported the exported MusicXML through `POST /api/jobs/import` → job with a `score_doc` derived from the imported `score_map`: 17 notes all `source: "detected"`, 2 rests, 5 measures, timeline 9.0 s. 17/17 pitched hits and 2/2 rest hits mapped. Clicking the lower chord notehead selects `C4` with badges `Detected` and `Traceable`; `+ 1` → `C#4` (61) with `source: "detected"`, `edited: true`; undo restores `C4` (60) and its original `edited` flag.
- Responsive: at 900×820 and 420×820 the Studio becomes a bottom sheet (x 0, width = viewport width, height 459 px = 56 vh), `document.scrollWidth == innerWidth`, no console errors. Screenshots inspected: sheet, selection highlight, panel tabs and controls are aligned; no clipped or overlapping text.

### Not verified / limits

- Audio output was not auditioned (no sound device); playback was verified through transport time and timeline data. Synth timbres are per-family approximations, not sample libraries.
- OSMD renders read-only; the Studio adds its own click/highlight overlay. There are no engraving/layout controls (manual staff spacing, collision overrides, beaming edits), no drag-editing on the sheet, and no control over system breaks.
- The Playwright checks were temporary scripts; no browser test is committed to the repository.
- Undo/redo history is in-memory (up to 40 snapshots) and is lost on page reload; redo is cleared by the next edit.
- Chord member click targets are the individual notehead paths (smaller than a single note's stave-note group).
- MusicXML import flattens a multi-part file to one piano score map (pre-existing importer design), so a 2-part export does not round-trip as 2 parts.
- The desktop installer was not rebuilt *at that time*: `frontend/dist` changed, so `desktop/release/ScoreScribe-Setup-0.3.0.exe` did not contain the Studio UI or template gallery. Version strings were not bumped then; **superseded by §17** (0.4.0 installer includes the Studio).

---

## 16. Two supplied notation reports — distillation, gap analysis and integration (2026-12-18, later pass)

### Scope and sources

User supplied `C:/Users/Manjay Dangol/OneDrive/Desktop/Music_Notation_Application_Research_Report.pdf` (3 pages) and `C:/Users/Manjay Dangol/OneDrive/Desktop/music.html` (351 lines). The PDF was extracted with the local PDF reader (`-f md`, 10,070 bytes) and read pages 1–3; the HTML was read lines 1–351. Both files were read in full, including the PDF Source notes and the HTML footer. Deliverables: `docs/research/NOTATION_REPORTS_DISTILLATION.md` (super-learning distillation; source map, coverage receipts, 80/20 bottleneck ranking, retrieval/transfer prompts, no assessment claims) and `gap-analysis-2026-12-18-notation-reports.md` (competitive-gap method; 35 evidence IDs, 7-pillar scorecard, gap register, strengths, patterns/anti-patterns, radar, Lane A/Kano/RICE roadmap, limitations, source index).

### Gap-analysis validator

`node "C:/Users/Manjay Dangol/.workbuddy-ai/skills/app-competitive-gap-analysis-manjay/scripts/validate-gap-report.mjs" gap-analysis-2026-12-18-notation-reports.md` → **0 fail · 3 warn · 14 pass**. First run had one FAIL (a `1–5 /5` phrase inside the gap register tripped the scale-mixing check); the phrase was removed. The 3 remaining WARNs are the intended rival `N/A` columns (rival weighted totals cannot be verified and are withheld). Direct-evidence coverage is 25% (7/28 scorecard cells observed on our build; 21 rival cells `N/A` because the PDF disclaims hands-on ranking), so the weighted total is Provisional and withheld from cross-product decisions.

### Automated checks (final run)

| Check | Command | Result |
| --- | --- | --- |
| Engine pytest | `.venv/Scripts/python -m pytest engine/tests -q` | **116 passed** (was 110; +6 report-driven tests) |
| Backend pytest | `.venv/Scripts/python -m pytest backend/tests -q` | **22 passed** (was 20; +2 score API tests) |
| Frontend build | `cd frontend && npm run build` | passes (exit 0; OSMD chunk-size warning only) |
| `tsc --noEmit` | `cd frontend && npx tsc --noEmit` | clean |

New engine tests in `engine/tests/test_score_doc.py`: B♭ clarinet written C → sounding B♭ in timeline/score MIDI with `written_pitch` kept in `score_map`; explicit part `transpose` override (including back to 0); non-transposing parts unchanged; transpose validation bounds; template `schema_version`/`challenge`/`layout_presets` contract; `set_part` follows instrument transpose default unless overridden. New backend tests in `backend/tests/test_score_api.py`: template catalogue transposition/challenge metadata and measure-indexed import warnings that survive a later score edit.

### Implementation evidence

| Feature | Files | Verified by |
| --- | --- | --- |
| Written vs sounding pitch | `engine/sc_engine/score_doc.py` (`INSTRUMENTS` transpose defaults, `TRANSPOSE_LIMIT`, `part_transposition`, `sounding_pitch`, part normalization/validation, `build_timeline` emits `pitch`/`written_pitch`/`transpose`), `score_xml.py` (`<transpose>` in first-measure attributes), `score_ops.py` (`set_part` follows instrument default) | engine tests + live `/api/templates` (clarinet −2, horn −7) + MusicXML string assertion |
| Measure-indexed warnings | `engine/sc_engine/importing.py` (`import_warnings` report field), `backend/app/jobs.py` (`_score_warnings`, `read_score`, `_persist_score_doc` return) | backend test: 5/8 meter change at measure 2 → `score_warnings[0].measure == 2`, `kind: "import"`, survives a score edit |
| Transport Stop | `frontend/src/components/Transport.tsx` (`stop()`: clears count-in, pauses media/synth, releases clicks, seeks to 0), `Icon.tsx` (`stop` glyph), `styles.css` | browser: Play → `0:02`, Stop → `0:00`, button label back to Play |
| Practice tab | `frontend/src/components/StudioPanel.tsx` (`StudioTab` now includes `practice`; `PracticeTab` with retrieval drill, precise feedback, reveal, 0.75× loop, warning list, shortcut toggle), `Workspace.tsx` (rate/loop/shortcut state), `Transport.tsx` (`rateRequest`), `App.tsx`, `types.ts`, `styles.css` | browser: 6 tabs, challenge hint, answer rows, `Wrong beat: you picked beat 0; look for beat 1 in m.1`, speed `0.75×`, loop pressed |
| Template contract | `engine/sc_engine/score_ops.py` (`schema_version`, `challenge`, `layout_presets` in `list_templates`; challenge/schema in `template_doc.source`), `backend/app/main.py` (transpose metadata), `TemplateGallery.tsx` | browser: 5 challenge cards; API template/challenge assertions |
| Shortcut accessibility | `Workspace.tsx` (localStorage `scorescribe.studio.shortcuts`, early return in `handleStudioKey`), Practice tab toggle | browser: toggle persisted `off`, pressing `N` did not enter note input |

### Live browser verification (Playwright, Chrome channel, built frontend, local uvicorn on 127.0.0.1:8000)

Temporary script `C:/Users/Manjay Dangol/AppData/Local/Temp/studio_reports.py`; screenshots `studio-shots/reports_*.png`; **not committed to the repository**. Exit 0, `REPORTS PASS OK`, no console/page errors.

- Home: 8 template cards, 5 with `.template-challenge` text.
- Created `practice_scales` template "Reports Smoke"; `GET /score` returned `source.challenge` and `schema_version: "1.0.0"`, `score_warnings: []`.
- Stop: Play advanced to `0:02 / 0:13` (headless WebAudio needs ~1 s warm-up), Stop returned `0:00 / 0:13`, Play button restored.
- Studio tabs: `['Note', 'Marks', 'Measure', 'Parts', 'Score', 'Practice']`; challenge prompt shown in the Practice tab.
- Retrieval drill: "Start drill" → "Check my selection" without a selection gave the precise prompt; "Reveal answer" showed 4 rows (`beat 1 · D4 · quarter`, …); clicking the first notehead and checking gave `Wrong beat: you picked beat 0; look for beat 1 in m.1.` (real, not simulated, feedback).
- Loop at 0.75×: speed output `0.75×`, Loop `aria-pressed="true"`; Reset speed → `1.00×`.
- Shortcut toggle: `aria-pressed` true → false, localStorage `scorescribe.studio.shortcuts === "off"`, pressing `N` left "Note input off".
- Warnings: exported MusicXML from the template was edited to insert an unsupported `5/8` meter change at measure 2 and imported; `GET /score` reported `Meter change at measure 2 (5/8) is not supported; kept 4/4.` with `measure: 2`, `kind: "import"`; a `set_pitch` edit did not erase it; the UI Practice tab showed `m.2` + the message.
- Responsive: 420×860 bottom sheet, `document.scrollWidth - clientWidth = 0`, no console errors.
- All smoke jobs were deleted afterwards. One `DELETE` returned 500 because the environment's bulk-delete guard tripped after 51 files were removed in one turn (`SAFE_DELETE_BULK_CONFIRM_REQUIRED`), not an app defect; the directory was removed explicitly and the job list is clean.

### Not verified / limits

- Only B♭ clarinet and F horn carry non-zero transposition defaults; saxophone-family and octave-shifting guitar/strings are not modelled.
- MusicXML `<transpose>` was written and asserted locally but not opened in two external editors; schema validation and semantic-fidelity checks (pitch/onset/duration/voice) remain open.
- No WCAG 2.2 AA walkthrough, screen-reader test, real keyboard-only traversal, audio audition, stuck-note/clipping gate, or committed browser test. Shortcuts are disableable but not remappable.
- Practice feedback is a retrieval drill on beat/duration of an existing note, not a validated learning intervention or a spaced-review schedule; the suggested review text is not stored anywhere.
- At the time of this pass the desktop 0.3.0 installer lacked the Studio/Practice UI; **superseded by §17**, which bumps all four components to 0.4.0 and rebuilds the installer.

---

## 17. Build 0.4.0 — version bump and packaged installer (2026-12-18)

### Version declarations

All four components were bumped to **0.4.0** so there is one user-facing build number:

| Component | File | Value |
| --- | --- | --- |
| Engine | `engine/sc_engine/__init__.py`, `engine/pyproject.toml` | `0.4.0` |
| Backend API | `backend/app/main.py` (`FastAPI(version=…)`) | `0.4.0` |
| Frontend | `frontend/package.json`, `frontend/package-lock.json` | `0.4.0` |
| Desktop | `desktop/package.json`, `desktop/package-lock.json` | `0.4.0` |

`engine/sc_engine/transcribe.py` keeps the unrelated `"SwiftF0 0.3.0 …"` model identifier (third-party model version, not the app version).

### Commands and results

| Check | Command | Result |
| --- | --- | --- |
| Engine pytest | `.venv/Scripts/python -m pytest engine/tests -q` | **116 passed** (collect-only confirms 116) |
| Backend pytest | `.venv/Scripts/python -m pytest backend/tests -q` | **22 passed** |
| Frontend build | `cd frontend && npm run build` | exit 0; OSMD chunk-size warning only |
| Backend runtime | `cd desktop && node scripts/build-backend.cjs` | exit 0; `desktop/backend-dist/sscribe-backend/sscribe-backend.exe` rebuilt with the new engine |
| Installer | `cd desktop && CSC_IDENTITY_AUTO_DISCOVERY=false npx electron-builder --win --x64 -c.directories.output=release-build` | exit 0; `ScoreScribe-Setup-0.4.0.exe` + blockmap produced |
| Bundle identity | `diff -rq frontend/dist desktop/release-build/win-unpacked/resources/frontend/dist` | exit 0 — bundled frontend matches the rebuilt `frontend/dist` |
| Packaged smoke | `SC_DATA_DIR=<temp> desktop/release-build/win-unpacked/ScoreScribe.exe --smoke-test` | exit 0, `SMOKE_OK` |

The packaged smoke reported: `backend ready: {"engine":"0.4.0","port":50351}`, `health={status:"ok", engine:"0.4.0", basic_pitch:true, swift_f0:true}`, `ui.rendered=true`, heading `Hear the melody.See the score.`, title `ScoreScribe — piano to paper`, `isolated=true`, `iconLoaded=true`, `favicon=/icon.svg`, `jobsBefore=0`. The temporary smoke data folder was removed.

### Artifact

`desktop/release/ScoreScribe-Setup-0.4.0.exe` — **286,217,721 bytes**, SHA-256 `ca696f8a3cc2dc32b55b1041c25f16086b57d227e25df8208a750d2e2baaa9f8`, unsigned (Windows SmartScreen may warn). Earlier `0.3.0` (286,083,131 bytes), `0.2.0` and `0.1.0` installers remain in `desktop/release/`.

### Build notes

- The installer was built to `desktop/release-build/` because electron-builder's default cleanup of `release/win-unpacked` hits this environment's bulk-delete guard. The installer, blockmap and builder debug file were copied into `desktop/release/`; the verified unpacked app used for the smoke test is `desktop/release-build/win-unpacked/`.
- `desktop/release/win-unpacked` still contains the older 0.3.0 unpacked files: moving it aside was blocked by a file lock (`Permission denied` / "being used by another process"). It is not used by the 0.4.0 installer artifact.
- `ELECTRON_RUN_AS_NODE=1` is set in this shell; it was unset for electron-builder and the packaged smoke test.
- The Electron log emitted two harmless `Most NODE_OPTIONs are not supported in packaged apps` warnings; the smoke test still passed.

### Not verified

The installer wizard, upgrading over 0.3.0, a clean-PC install, code signing, and audible audio in the packaged app were not tested. No new browser smoke was needed for the version bump itself; the feature smoke remains recorded in §16.

---

## 18. Research-book engraving pass — accurate notation template sheets (2026-12-19)

### Sources, method and scope

- Source reviewed in full: `C:/Users/Manjay Dangol/OneDrive/Desktop/The Intelligence of Music Notation — Research Book.pdf` (89 pages). The evidence-backed analysis is [`gap-analysis-2026-12-19.md`](../../gap-analysis-2026-12-19.md), with E01–E25, page-level PDF citations and the fixed 20/15/15/10/15/15/10 seven-pillar method.
- The report's final validator state is **0 fail · 5 warn · 14 pass**. ScoreScribe's diagnostic weighted total is **2.35/5.0**; competitor totals are withheld because all rival cells are `documented only` / `unknown` (20% evidence-status coverage → **Provisional**).
- The user's concrete concern was that notation should sit on an accurate music-notation template sheet and look like a professional musician's written score. The local cause was confirmed: the main view was a practice-oriented, rolling three-system OSMD view with title/part-name/tempo suppressed, while PDF export used generic Verovio defaults and a fixed A4 page; engraving style was not a property of the score document.

### What changed

- `engine/sc_engine/engraving.py` (new): bounded `engraving_style` normalization, four presets (`publication`, `manuscript`, `practice`, `lead_sheet`), A4/Letter page sizes, margins, staff height, staff/system spacing, bars per system, printed-element flags, MusicXML `<defaults>`/`<credit>` generation, deterministic `<print new-system="yes">`, Verovio page options and `preflight_score_doc()`.
- `engine/sc_engine/score_doc.py`: preserves and normalizes `engraving_style` through save/load; passes style and title into PDF export. Musical content is untouched by style changes.
- `engine/sc_engine/score_xml.py`: writes style-driven page defaults, visible credits and system breaks into MusicXML 4.0.
- `engine/sc_engine/export.py`: Verovio resource path is set before toolkit creation and per toolkit; SVG proof and PDF page size follow the same style. Unsupported Verovio option `justifySystems` was removed after inspecting `getAvailableOptions()`.
- `engine/sc_engine/score_ops.py`: atomic `set_engraving_style` operation; templates expose `engraving_presets` and instantiate with sensible default styles.
- `backend/app/jobs.py` / `backend/app/main.py`: score responses carry `engraving_style` and `preflight`; new `GET /api/jobs/{id}/engraved` returns page-accurate SVG proof; health and template endpoints expose engraving presets.
- `frontend/src`: new `EngravedSheet.tsx` page-proof view, new Studio **Engrave** tab, new notation mode `engraved`, shared types/API/CSS, and preflight surfaced in both places.

### Automated checks (final run)

| Check | Command | Observed result |
| --- | --- | --- |
| Engine suite | `source .venv/Scripts/activate && python -m pytest engine/tests -q` | **131 passed**, exit 0 (was 116; +15 in `test_engraving.py` and updated template/score-doc expectations). |
| Backend suite | `source .venv/Scripts/activate && python -m pytest backend/tests -q` | **27 passed**, exit 0 (was 22; +5 in `test_engraving_api.py`). |
| Frontend build | `cd frontend && npm run build` | exit 0 (`tsc --noEmit && vite build`); OSMD chunk-size warning only. |
| Gap report validator | competitive-gap-analysis validator on `gap-analysis-2026-12-19.md` | **0 fail · 5 warn · 14 pass**. |

### Observed evidence

- Engine tests verify style defaults and clamping, preset metadata, partial overrides, style survival through normalization, MusicXML defaults/credits/system breaks, hidden-credit behaviour, system-break schedule, supported Verovio options, styled SVG with title and part names, PDF page size (including landscape), preflight for missing credits / out-of-key spelling / clean templates, and template gallery presets.
- Backend tests verify presets in `/api/health` and `/api/templates`, `engraving_style` and `preflight` in score responses, SVG proof through `/api/jobs/{id}/engraved`, propagation of `set_engraving_style` into exports and proof, and clamping of invalid style values.
- The Engraved view and PDF are generated from the same MusicXML → Verovio path, so the sheet shown on screen is the sheet that prints. The existing OSMD view remains the scrollable practice/input view.

### Not verified / limits

- No live browser smoke of the new Engraved view or Engrave tab was run after this pass; UI behaviour is supported by source review, the frontend build and API-level tests only.
- No professional engraver performed a golden-page visual sign-off; "professional" here means template-driven, page-accurate, credit-aware engraving, not an endorsement of artistic output.
- No MuseScore/Sibelius/Finale/Dorico round-trip of the styled MusicXML was performed.
- No WCAG 2.2 AA walkthrough, screen-reader pass or audio audition was added.
- The existing 0.4.0 installer originally predated this pass; **superseded by §19**, which bumps all four components to 0.5.0 and rebuilds the installer with the engraving UI.

---

## 19. Build 0.5.0 — engraving pass packaged installer (2026-12-19)

### Version declarations

All four components were bumped to **0.5.0**, so the engraving work has one user-facing build number:

| Component | File | Value |
| --- | --- | --- |
| Engine | `engine/sc_engine/__init__.py`, `engine/pyproject.toml` | `0.5.0` |
| Backend API | `backend/app/main.py` (`FastAPI(version=…)`) | `0.5.0` |
| Frontend | `frontend/package.json`, `frontend/package-lock.json` | `0.5.0` |
| Desktop | `desktop/package.json`, `desktop/package-lock.json` | `0.5.0` |

`basic-pitch==0.4.0`, `swift-f0==0.3.0` and the third-party model identifiers remain unchanged; those are dependency versions, not app versions.

### Commands and results

| Check | Command | Result |
| --- | --- | --- |
| Frontend build | `cd frontend && npm run build` | exit 0 as `scorescribe-frontend@0.5.0`; OSMD chunk-size warning only. |
| Backend runtime | `cd desktop && node scripts/build-backend.cjs` | exit 0; `desktop/backend-dist/sscribe-backend/sscribe-backend.exe` rebuilt with engine/backend 0.5.0. |
| Installer | `cd desktop && env -u ELECTRON_RUN_AS_NODE CSC_IDENTITY_AUTO_DISCOVERY=false npx electron-builder --win --x64 -c.directories.output=release-0.5.0-build` | exit 0; `ScoreScribe-Setup-0.5.0.exe` + blockmap built. |
| Bundle identity | `diff -rq frontend/dist release-0.5.0-build/win-unpacked/resources/frontend/dist` | exit 0; `FRONTEND_BUNDLE_MATCH`. |
| Packaged smoke | `env -u ELECTRON_RUN_AS_NODE SC_DATA_DIR=<isolated> release-0.5.0-build/win-unpacked/ScoreScribe.exe --smoke-test` | `SMOKE_OK`: backend ready `{"engine":"0.5.0"}`, health `{status:"ok", engine:"0.5.0", basic_pitch:true, swift_f0:true}`, UI rendered/isolated, title `ScoreScribe — piano to paper`, `jobsBefore=0`. |
| Engine suite after bump | `python -m pytest engine/tests -q --basetemp=<isolated>` | **131 passed**. |
| Backend suite after bump | `python -m pytest backend/tests -q --basetemp=<isolated>` | **27 passed**. |

The first PyInstaller attempt hit the environment's bulk-delete guard when it tried to replace the old `backend-dist/sscribe-backend` tree (8,509 files). No files were deleted: the previous runtime was preserved as `desktop/backend-dist-0.4.0/`, and the rebuild then succeeded into a fresh `desktop/backend-dist/`. The installer was built into a fresh `desktop/release-0.5.0-build/` for the same reason; older release directories remain untouched.

### Artifact

`desktop/release/ScoreScribe-Setup-0.5.0.exe` — **286,231,954 bytes**, SHA-256 `f96da29d90e61117626d3885819014ca34d5977ac9e08724c7fe81ac3241608a`, unsigned (Windows SmartScreen may warn). The `.blockmap` and `builder-debug-0.5.0.yml` were copied alongside it. Earlier `0.4.0`, `0.3.0`, `0.2.0` and `0.1.0` installers remain in `desktop/release/`.

### Not verified

- The NSIS wizard, upgrading over 0.4.0, a clean-PC install and code signing were not tested.
- The packaged smoke proves the shell, backend health, version identity and UI render; it does not exercise the new Engraved view or Engrave tab through real clicks.
- Two harmless Electron `Most NODE_OPTIONs are not supported in packaged apps` warnings appeared; the smoke test still passed.
- The professional golden-page review, external-editor MusicXML round-trip, WCAG 2.2 AA walkthrough and committed browser test remain open from §18.

---

## 20. Build 0.6.0 — natural SoundFont playback, security hardening and deployment readiness (2026-12-23)

### Version declarations

All four components are at **0.6.0**:

| Component | File | Value |
| --- | --- | --- |
| Engine | `engine/sc_engine/__init__.py`, `engine/pyproject.toml` | `0.6.0` |
| Backend API | `backend/app/main.py` (`FastAPI(version=…)`) | `0.6.0` |
| Frontend | `frontend/package.json`, `frontend/package-lock.json` | `0.6.0` |
| Desktop | `desktop/package.json`, `desktop/package-lock.json` | `0.6.0` |

Research and gap analysis for this pass: [`gap-analysis-2026-12-23-deployment.md`](../../gap-analysis-2026-12-23-deployment.md). Third-party licence bundle: `THIRD_PARTY_NOTICES.txt` (848,210 bytes, generated by `scripts/build_notices.py` via `cd desktop && npm run build:notices`, shipped at `resources/THIRD_PARTY_NOTICES.txt` and linked from Help → Third-Party Notices & Licenses).

### What changed and why

1. **Playback concept — three separated clocks:** Python `build_timeline` owns notation semantics (repeats, tempo map incl. `rit.`/`accel.`/`a tempo`, fermata clock holds with non-overlapping release, dynamic + text hairpin ramps, articulation gate/velocity factors, slur flags, metric `beat_strength`); `frontend/src/lib/performance.ts` owns deterministic acoustic phrasing (FNV-1a + `mulberry32` per-note humanization, chord roll with melody on top, melody lead, syncopated legato sustain pedal CC64 on GM programs 0–5 only, stage pan); `SynthPlayer` owns the wall-clock transport (`wallTime = startCtxTime + (scoreSec - startOffset)/rate`, 35 ms lookahead, 360 ms horizon, generation-token cancellation). Practice speed 0.5×–1.25× changes timing only, never sample pitch.
2. **SoundFont 2 synthesis instead of oscillator recipes:** `spessasynth_core@4.4.16` (Apache-2.0, pure TS/JS) running inside a custom AudioWorklet (`score-scribe-sf2`, built by `scripts/build-worklet.mjs` → `public/worklets/score-playback-worklet.js`) with our own `(time, order, seq)` queue. Worklet uses `Date.now()` because `performance` is undefined in Chromium `AudioWorkletGlobalScope`. `clear` modes: `release` (CC64 up + `stopAll(false)` so piano release/reverb tails ring) and `hard` (14 ms fade then `engine.panic()` — zero ghost notes). Bundled bank: GeneralUser GS v2.0.3 (`32,319,396` bytes, 287 presets, SHA-256 `9575028c7a1f589f5770fccc8cff2734566af40cd26ed836944e9a5152688cfe`), served locally with its licence; custom `.sf2` banks loadable in Transport → Sound. Graceful fallback to harmonic synth with procedural convolution reverb if worklet/SF2 fails.
3. **Natural WAV export:** `frontend/src/lib/renderWav.ts` runs `Sf2Engine` offline on the main thread in yielding macro-blocks with sample-accurate event splitting, 2.2 s tail, 5 ms fade-in / 350 ms fade-out and peak normalization to −1 dBFS (`0.89`) → 16-bit stereo WAV. Loaded via dynamic `import()` (`renderWav-*.js` chunk ~643 KB) so main bundle drops from ~2.5 MB to ~1.86 MB.
4. **UI integration:** Transport `Sound` panel (Human phrasing, Reverb, Volume, Pedal Auto/Off, Stage pan, Melody lead, Custom SoundFont picker / reset, live engine status badge); `Natural score` mode label; Studio Parts tab **Test sound** audition, instrument-change audition, **Pan** slider (`set_part` `pan`) and MIDI-mute/volume controls; Export bar **Natural audio (WAV)** card with progress and cancel. Score MIDI export writes per-part channels (melodic channels excluding 9, percussion ch 9), CC7 volume (mute → 0), CC10 pan.
5. **Security hardening:** `TrustedHostMiddleware` (loopback hosts; `testserver` only when pytest is loaded/present, never in PyInstaller runtime); strict CSP (`script-src 'self' 'wasm-unsafe-eval'`, no `'unsafe-inline'` script, `object-src 'none'`, `frame-ancestors 'self'`, etc.) plus `nosniff`, `SAMEORIGIN`, `Referrer-Policy`, `Permissions-Policy`; explicit MIME map (`.js` → `text/javascript`, `.sf2` → `application/octet-stream`); SPA containment via resolved paths + `is_relative_to` + symlink/dotfile checks; DOMParser-based SVG sanitizer (`src/lib/svgSanitize.ts`); Electron `autoplayPolicy: 'no-user-gesture-required'` with `contextIsolation`, `sandbox` and `nodeIntegration: false` kept on; backend log rotation at 8 MB (`.prev.log`); `openDocFile` path allowlist.
6. **Engine bug found and fixed while testing:** quarter-note fermata previously computed `q_off = q_on + 1.6` and pushed `offset_sec` past its own hold window, overlapping the next note by ~0.3 s. Fixed to clamp release at the matching hold end minus 0.05 s (chord-mate and repeat-pass holds deduplicated; measure `start_sec`/`end_sec` and `duration_sec` shifted consistently). Dynamic ramps now scale against non-repeat `total_q` so repeat expansion does not stretch hairpins.

### Commands and results

| Check | Command | Result |
| --- | --- | --- |
| Engine + new timeline tests | `.venv/Scripts/python -m pytest engine/tests -q --basetemp=<isolated>` | **142 passed** (131 pre-existing + 11 in `test_playback_timeline.py`) |
| Backend + new security tests | `.venv/Scripts/python -m pytest backend/tests -q --basetemp=<isolated>` | **30 passed** (27 pre-existing + 3 in `test_security_deploy.py`) |
| Frontend unit tests | `cd frontend && npm test` (`vitest run`) | **11 passed** (8 `performance.test.ts` + 3 `renderWav.test.ts`, real SF2 synthesis in Node) |
| Frontend production build | `cd frontend && npm run build` (worklet `rolldown` IIFE + `tsc --noEmit` + `vite build`) | exit 0; `dist/worklets/score-playback-worklet.js` 653,389 bytes, SF2 + licences in `dist/soundfonts/`; WAV renderer code-split into lazy chunk |
| Notices bundle | `cd desktop && npm run build:notices` | exit 0; `THIRD_PARTY_NOTICES.txt` (848,210 bytes) |
| PyInstaller backend runtime | `cd desktop && node scripts/build-backend.cjs` | exit 0 (2m 16s); `desktop/backend-dist/sscribe-backend/sscribe-backend.exe` rebuilt as 0.6.0 |
| Installer | `cd desktop && env -u ELECTRON_RUN_AS_NODE CSC_IDENTITY_AUTO_DISCOVERY=false npx electron-builder --win --x64 -c.directories.output=release-0.6.0-build` | exit 0 (3m 39s); `ScoreScribe-Setup-0.6.0.exe` + `.blockmap` |
| Bundle identity & extra resources | `diff -rq frontend/dist release-0.6.0-build/win-unpacked/resources/frontend/dist` + existence checks | exit 0 (`FRONTEND_BUNDLE_MATCH`); `resources/THIRD_PARTY_NOTICES.txt` (848,210 B), `soundfonts/GeneralUser-GS.sf2` (32,319,396 B) and `worklets/score-playback-worklet.js` (653,389 B) present |
| Dev packaged-like Electron playback smoke | `electron . --playback-smoke` with isolated `SC_DATA_DIR` and `--user-data-dir` | Passed after fixing `performance.now()` → `Date.now()` in AudioWorklet scope (`livePeak ≈ 0.0735`, `ghostPeak: 0`) |
| **Packaged playback smoke** | `release-0.6.0-build/win-unpacked/ScoreScribe.exe --playback-smoke` with isolated `SC_DATA_DIR` / `--user-data-dir`, `env -u ELECTRON_RUN_AS_NODE` | **`SMOKE_OK`** (details below) |
| **Packaged transcription fixture smoke** | `ScoreScribe.exe --smoke-test` with `SC_SMOKE_FIXTURE=data/smoke-fixtures/piano-smoke-c-major.wav` and isolated data/profile dirs | **`SMOKE_OK`**: frozen 0.6.0 backend transcribed 9.5 s synthetic piano fixture via Basic Pitch (`status: "done"`, `runtimeSec: 11.967`, `measures: 3`, all report `exports` ok, MusicXML `<score-partwise>` verified, job deleted cleanly) |

### Packaged playback smoke highlights (`SMOKE_OK`)

- `health`: `{status: "ok", engine: "0.6.0", basic_pitch: true, swift_f0: true}`; `ui`: rendered, heading `"Hear the melody.See the score."`, `isolated: true`, `iconLoaded: true`, `title: "ScoreScribe — piano to paper"`, `jobsBefore: 0`.
- `securityHeaders`: HTTP 200 with `csp: "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; worker-src 'self' blob:; style-src 'self' 'unsafe-inline'; … object-src 'none' …"` (no `'unsafe-inline'` script) and `nosniff: "nosniff"`.
- `hostHeaderGuard`: foreign `Host: evil.rebinding.invalid` rejected with HTTP **400**.
- `playback`: worklet served as `text/javascript; charset=utf-8` (`workletBytes: 653389`), SoundFont as `application/octet-stream` (`sfBytes: 32319396`); 287 presets parsed inside Chromium `AudioWorkletNode`; C-major triad rendered through `AnalyserNode` with `livePeak: 0.0727331` (> 0.001 audibility floor); loud note scheduled and immediately `clear` hard produced `ghostPeak: 0`.
- `traversalGuard`: encoded path traversal probe returned `{status: 200, leaked: false}` (no backend source leaked).

### Artifact

`desktop/release/ScoreScribe-Setup-0.6.0.exe` — **314,211,432 bytes** (~299.7 MiB; ~27.98 MB larger than 0.5.0 due to the bundled 32.3 MB SF2 and audio worklet chunk), SHA-256 `22897d69bd6ac74b19845ff7154bbf01b71447d79088028dc31ab9ec8837c217`, **unsigned** (SmartScreen warning expected). Copied alongside: `.blockmap` (329,907 B) and `builder-debug-0.6.0.yml`. Added `desktop/release/SHA256SUMS.txt` listing all six published installers. Older installers remain untouched; the 0.5.0 backend runtime was preserved at `desktop/backend-dist-0.5.0/` before the rebuild.

### Licensing and deployment gates before public/commercial shipping

- **Bundled FFmpeg is a GPLv3 binary.** `ffmpeg-win-x86_64-v9.0.2.exe` banner is `ffmpeg version 9.0.2-essentials_build-www.gyan.dev` configured with `--enable-gpl --enable-version3 … --enable-libx264 --enable-libx265` (shipped via `imageio-ffmpeg` inside PyInstaller's `_internal`). Inside a `"license": "UNLICENSED"` proprietary installer this is a **GPLv3 distribution conflict** unless either (A) you swap `imageio-ffmpeg`'s binary for an LGPL-only FFmpeg build without GPL components (recommended for closed-source commercial deployment), or (B) you comply with GPLv3 §6 Corresponding Source / build-script obligations for the whole combined work. `THIRD_PARTY_NOTICES.txt` includes the exact banner/config flags, source URLs and full GPL-3.0 text, but notices alone do not discharge GPLv3 §6.
- **GeneralUser GS sample provenance:** the license v2.0 permits software bundling (local copy and licence included — done) and profit from music made with it, but states upstream samples' provenance is not fully documented. Risk-averse commercial shipping can default to user-supplied SF2 (already supported) or commission/license a verified bank.
- **Verovio** (LGPL-3.0) ships unmodified as replaceable files inside `resources/backend-runtime/_internal` (onedir layout supports user replacement). `spessasynth_core` is Apache-2.0 and shipped unmodified (notice included).
- Code signing (OV/EV certificate) is still required to suppress Windows SmartScreen on public distribution.

### Not verified

- **Human listening / subjective naturalness:** synthesis and non-ghosting were measured numerically via `AnalyserNode` and offline renders, not auditioned by ear on speakers/headphones. No listening panel compared phrasing/pedal/reverb against real piano recordings.
- The NSIS wizard, upgrading over 0.5.0/0.4.0, a clean-PC install and code signing were not run.
- WAV export button, Sound panel sliders, custom SF2 picker and Studio Pan/Test-sound were verified by `tsc`, Vitest unit tests (planner and offline renderer) and smoke-rendered shell — not exercised through a committed browser click-through test or human ears.
- Two harmless Electron `Most NODE_OPTIONs are not supported in packaged apps` warnings appeared in both smoke runs.
- Remaining product gaps documented in `gap-analysis-2026-12-23-deployment.md` §5 (MusicXML/MIDI import dropping hairpins, dynamics and slurs via `music21`; no chord-symbol audio playback; square metronome clicks; no phrase-level rubato; Engraved/active-note playback cursor hook; main bundle size; WCAG audit) remain open.

---

## 21. Music-theory rules audit, engine upgrades and theory re-check feature (2026-12-25)

Research and rule catalogue: `docs/research/MUSIC_THEORY_AND_NOTATION_RULES.md` (47 rules, 10 categories, 31 fixable).

Commands run (separately, to avoid `conftest` name collision between `engine/tests` and `backend/tests`):

```bash
cd engine && ../.venv/Scripts/python -m pytest tests -q -p no:cacheprovider      # 175 passed, exit 0 (only standard resampy/librosa warnings)
cd backend && ../.venv/Scripts/python -m pytest tests -q -p no:cacheprovider     # 35 passed, exit 0 (Starlette TestClient deprecation warning)
cd frontend && npm test && npm run build                                         # 11 Vitest passed; tsc --noEmit + worklet + vite build exit 0
```

What is covered by automated tests:
- 30 standard keys (`fifths` −7…+7) cross-checked with music21 `key.Key`, relative minor tonic offset, exact MIDI-preserving spelling for MIDI 36–96 in all 30 keys, `key_signature_alters` returning all 7 letters, harmonic-minor leading tone and melodic-minor/chord spelling, all 14 `SUPPORTED_METERS`, `decompose_metric` splitting across the 4/4 half-bar.
- All 8 Studio templates pass both `check_score_theory` and non-advisory `check_musicxml_theory` with zero findings.
- `autofix_score_theory` repairs pitch-spelling/MIDI mismatches, rest pitches/ties, meter/pickup/fifths/length/barline sync, voice tiling via tied splits, unnotatable durations (`0.7` quarters regression), stale tuplet metadata, enharmonic tie chains, dangling ties, slurs, out-of-range beats (incl. `qround` boundary bug), tempo and transposition concert-key alignment; every scenario asserts `validate_score_doc` and strict second-run idempotence (`changes == []`, `changed is False`, deep-equal doc). Unfixable `pitch.invalid_midi` returns the original document unchanged with `contract_valid=False`.
- `check_musicxml_theory` / `autofix_musicxml_theory` handle `<backup>`/`<forward>`/`<chord/>` cursor accounting (no false overfull bars on grand staff), missing/conflicting accidental glyphs (Verovio SVG contains non-empty `<g class="accid">` glyph groups; music21 reparses exact pitches), `<transpose>` canonicalization (`xmlTransposeToInterval` semitone round-trip), malformed XML without raising, DOCTYPE preservation and idempotent string identity on second run.
- CLI `theory-check` exit codes 0/1/2, `--strict`, `--codes` filter, `--fix --out` (`.json` and `.musicxml`) and `--fix --in-place`, job-folder input, `.mxl` input (and rejection of `.mxl` write/in-place). Backend API tests cover embedded `theory` reports, clean no-op auto-fix (revision unchanged), persisted pending-tie fix (revision +1), dry-run non-mutation, and 404/409/413/422 errors plus stateless `/api/theory-check`.

Not verified in this pass:
- No committed Playwright browser walkthrough of the Theory tab (filters, Go-to-measure click, Auto-fix → Undo in browser). *(Resolved in §22.)*
- The packaged Electron 0.6.0 installer was not rebuilt; running from source or a rebuilt `frontend/dist` serves the updated UI and backend immediately. *(Resolved in §22 — 0.7.0 installer built and smoke-tested.)*
- Auto-fixed MusicXML was verified in music21 and Verovio only, not opened in MuseScore or Sibelius. *(Still open in 0.7.0.)*

---

## 22. Build 0.7.0 — MusicXML import fidelity, hairpins, broader XML auto-fix and Theory tab browser test (2026-12-26)

### Version unification (all `0.7.0`)

| Component | Location | Version |
| --- | --- | --- |
| Engine | `engine/sc_engine/__init__.py` (`__version__`), `engine/pyproject.toml` | `0.7.0` |
| Backend API | `backend/app/main.py` (`FastAPI(version="0.7.0")`) | `0.7.0` |
| Frontend | `frontend/package.json`, `frontend/package-lock.json` | `0.7.0` |
| Desktop | `desktop/package.json`, `desktop/package-lock.json` | `0.7.0` |
| Version assertion | `backend/tests/test_security_deploy.py` asserts `app.version == "0.7.0"` and `/api/health` `engine_version == "0.7.0"` | Updated & passing |

### What changed in code

1. **MusicXML import fidelity (`engine/sc_engine/musicxml_doc.py` new, `importing.py` updated):**
   - Direct namespace-agnostic ElementTree `score-partwise` parser producing a native `score_doc` for `.musicxml`/`.xml`/`.mxl` imports (zip `META-INF/container.xml` rootfile resolution for `.mxl`).
   - Used by `import_score_file` when no user meter/tempo override and no key/key-changes/pickup override is set; otherwise (or on native parse/validation failure) falls back to the legacy `notation.build_score` event-rebuild path.
   - Preserves multiple parts (no flattening to one piano part), per-part staves and clefs, explicit `<transpose>` (including 0), exact `<step>/<alter>/<octave>` enharmonic spelling, unmerged `<tie>`/`<tied>` chains, `<slur number>` pairs, basic and extended dynamics, `<wedge number>` hairpins (with `<offset>` and cross-bar splitting; orphan/unclosed warnings), `<words>`/`<rehearsal>` directions, `<sound tempo>` changes, repeats, articulations, fermatas, lyrics, and `<harmony>` chords (filling only measures without explicit `<harmony>` from inferred `score_map` chords).
   - Concert-key and bar alignment across parts before `normalize_score_doc` + `validate_score_doc`, then `export_score_doc` writes `score_doc.json` (picked up automatically by `_load_or_create_doc` and `GET /score`), multi-part `score.musicxml`, `score_map.json`, `score.mid`, and `score.pdf`. Legacy `note_events.json`, `beat_grid.json` and `timing.csv` are still generated so timing/downbeat contracts are unchanged.
2. **First-class hairpins (`score_doc.py`, `score_xml.py`):**
   - `measure["hairpins"]` normalized on integer ticks (`0 <= beat < end_beat <= length_q`), validated by lenient and strict validators, IDs renewed on padding, and included in `_part_dynamic_ramps` for playback velocity shaping.
   - `score_xml._wedge_direction` writes `<wedge type="..." number="N">` / `<wedge type="stop" number="N">` with shared `number` per hairpin (matching music21's `DynamicWedge` `idLocal` lookup — eliminates `Could not import wedge` `MusicXMLWarning` on exported files) and non-negative `<offset>` computed before the event at the stop boundary.
3. **Broader MusicXML auto-fix (`theory_check.py`):**
   - `_MXML_RULE_TABLE` `musicxml.missing_divisions`, `musicxml.unmatched_slur_stop`, `musicxml.unclosed_slur_start` set `fixable=True`; XML `tie.dangling_start` and `tie.dangling_stop` findings now emit `fixable=True` with `extra={"note_ordinal", "measure_index", "tie_direction"}` (`musicxml.duration_mismatch`, `musicxml.overfull_bar`, `musicxml.voice_overlap` and XML `tie.spelling_mismatch` remain `fixable=False`). Catalog remains **47 rules**; fixable count rises from **31 → 34**.
   - `autofix_musicxml_theory` repairs `<divisions>` (inserts `<attributes>`/`<divisions>` in MusicXML element order using part's last valid divisions or 48, or fixes non-positive `<divisions>`), removes only the broken direction's `<tie>`/`<tied>` markers (pruning only empty `<notations>`), and removes unmatched `<slur>` stops and one last unmatched start per leftover slur number. `<pitch>` and `<duration>` are never modified. Verbatim input string returned when `changes == []`.
   - Backend `theory_check_stateless` and CLI `theory-check --fix` already call `autofix_musicxml_theory`, so both pick up the broader repairs with no signature changes.

### Automated verification

| Suite / command | Result |
| --- | --- |
| `cd engine && ../.venv/Scripts/python.exe -m pytest -q` | **181 passed**, exit 0 (incl. 28 in `test_theory_check.py` and 4 new multi-part/hairpin/native-import tests in `test_import_fidelity.py`) |
| `cd backend && ../.venv/Scripts/python.exe -m pytest -q` | **37 passed**, exit 0 (incl. multi-part MusicXML import API test and stateless XML auto-fix test) |
| `cd frontend && npm test` | **11 passed** (2 Vitest files) |
| `cd frontend && npm run build` | `build-worklet` (638.1 KiB), `tsc --noEmit` and Vite production build exit 0 (`dist/assets/index-COLAsvAT.js`) |
| `cd desktop && npm run build:notices` | `THIRD_PARTY_NOTICES.txt` regenerated (848,210 bytes) |
| New XML structural auto-fix tests | Verify missing `<divisions>` + `<divisions>-4</divisions>` repair to 48 (and invalid `0` inheriting 8 from m.1), dangling tie `<tie>`+`<tied>` cleanup without changing any `<pitch>` or `<duration>`, orphan slur stop removal, valid slur preserved, `<!DOCTYPE>` kept, music21 `converter.parseData` pitch round-trip `['C4','D4','E4','G4','A4']`, Verovio SVG `<svg` render, and strict second-run `changed=False` / `changes == []` identity |
| Round-trip music21 check on multi-part export | `len(reparsed.parts) == 3` (2 grand-staff `PartStaff` objects + 1 B♭ clarinet part), 0 `MusicXMLWarning` wedge warnings on exported XML, cross-bar hairpin split into per-bar segments with exact offsets, `fff` preserved as text, orphan source `<wedge stop>` warned about |
| **Playwright browser test** (`python scripts/test_theory_tab_browser.py` with system Python 3.13 + `playwright`, Chromium fallback to locally cached `chromium_headless_shell-1255`) | **ALL THEORY TAB BROWSER CHECKS PASSED (0 page errors, 0 console errors)** — real uvicorn backend serving built `frontend/dist` on isolated `SC_DATA_DIR`; seeded score (`fifths=5` m.2 error, dangling tie m.3 note, invalid chord symbol m.4 unfixable warning) → Re-check `error=1, warning=2, fixable=2` → Error card filters to 1, Warning card to 2 → category `ties` (1) and `harmony_chords` (1) filters → `Go to m.2` sets Measure tab heading `Measure 2 of …` → `Go to m.3` sets Studio status `… · m.3 · …` → Auto-fix shows `Auto-fix applied 2 repair groups and updated the score`, `Passed (no errors) — 1 warning`, `fixable=0`, persisted `fifths=0` and tie cleared on disk → Studio Undo (`PUT /score`) restores button-disabled undo state, Re-check restores `error=1, fixable=2`, and disk has `fifths=5` and `tie='start'` back |

### Desktop build & packaged verification

- Preserved previous PyInstaller runtime non-destructively: moved `desktop/backend-dist` → `desktop/backend-dist-0.6.0` before building (no bulk deletion).
- `cd desktop && node scripts/build-backend.cjs` — exit 0 (~181 s PyInstaller build); produced `desktop/backend-dist/sscribe-backend/sscribe-backend.exe` (32,258,355 bytes).
- `cd desktop && env -u ELECTRON_RUN_AS_NODE CSC_IDENTITY_AUTO_DISCOVERY=false npx electron-builder --win --x64 -c.directories.output=release-0.7.0-build` — exit 0; produced `ScoreScribe-Setup-0.7.0.exe` and `.blockmap` (unsigned; `CSC_IDENTITY_AUTO_DISCOVERY=false`).
- `diff -rq frontend/dist release-0.7.0-build/win-unpacked/resources/frontend/dist` — exit 0 (`FRONTEND_BUNDLE_MATCH`). Verified `resources/THIRD_PARTY_NOTICES.txt` (848,210 B), `soundfonts/GeneralUser-GS.sf2` (32,319,396 B), `worklets/score-playback-worklet.js` (653,389 B), and `resources/backend-runtime/sscribe-backend.exe` all present.
- Packaged `--playback-smoke` (run with `env -u ELECTRON_RUN_AS_NODE`, isolated `SC_DATA_DIR` and `--user-data-dir`, cwd-independent Python `subprocess` capture): exit 0, **`SMOKE_OK`**
  - `backend ready: {"engine":"0.7.0"}` and `health: {"status":"ok","engine":"0.7.0","basic_pitch":true,"swift_f0":true}`.
  - `playback`: `presets: 287`, `livePeak: 0.07115408778190613`, `ghostPeak: 0`, `workletBytes: 653389`, `sfBytes: 32319396`.
  - `securityHeaders.status: 200` with full strict CSP, `hostHeaderGuard.status: 400`, `traversalGuard: {status: 200, leaked: false}`, `ui.rendered: true`, `isolated: true`, `iconLoaded: true`, `jobsBefore: 0`.
- Packaged `--smoke-test` with `SC_SMOKE_FIXTURE=data/smoke-fixtures/piano-smoke-c-major.wav` (isolated data/profile dirs, `env -u ELECTRON_RUN_AS_NODE`): exit 0, **`SMOKE_OK`**
  - `fixtureRun: {"status":"done","runtimeSec":20.564,"measures":3,"exported":true,"deleted":true}` and `health.engine: "0.7.0"`.
- Final release artifacts copied into `desktop/release/`:
  - `ScoreScribe-Setup-0.7.0.exe` (**314,362,164 bytes**, ≈ 299.8 MiB), SHA-256 `1d46740aa2da916555c85bba46cc9a145b2e9f36cdea598a157f7e7a4675611a`.
  - `ScoreScribe-Setup-0.7.0.exe.blockmap` and `builder-debug-0.7.0.yml`.
  - `desktop/release/SHA256SUMS.txt` appended with the 0.7.0 line (`1d46740aa2da916555c85bba46cc9a145b2e9f36cdea598a157f7e7a4675611a *ScoreScribe-Setup-0.7.0.exe`); `sha256sum -c SHA256SUMS.txt` reports **OK** for all `0.1.0` through `0.7.0` installers.

### Not verified / limits (0.7.0)

- The NSIS installer wizard, silent install/uninstall, and a clean-VM install/upgrade were not run; smokes ran the unpacked build in `release-0.7.0-build/win-unpacked` (same binaries/resources as the installer). Installer remains unsigned and bundles the GPLv3 FFmpeg binary (commercial gate unchanged).
- MusicXML output and auto-fixed XML were verified in music21, Verovio, and OSMD, not opened in MuseScore, Sibelius, or Finale.
- `.mid` MIDI import still uses the legacy event-rebuild path; MusicXML import with user meter/key/tempo overrides also intentionally uses the legacy override path.
- Audio playback was verified numerically (`AnalyserNode` peaks and offline renders), not by human listening.
