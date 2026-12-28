# Detection engine research and upgrade — 0.10.0 (28 December 2026)

This pass answers one question with measurements: **which piano detection engine should the app run by default**, and what else in the detection → notation → playback chain is worth upgrading today. Every number below was measured on this machine; nothing is quoted from a vendor page without a note.

## 1. What was evaluated

| Candidate | Scope | License | Verdict |
| --- | --- | --- | --- |
| **Kong et al. 2021 high-resolution piano** (`piano_transcription_inference`) | solo piano: notes, velocity, **sustain pedal** | MIT code, public checkpoint | **Adopted as an available engine and the UI default.** |
| Spotify Basic Pitch (ICASSP 2022) | polyphonic, lightweight | Apache-2.0 | Kept; remains default for *synthetic-quality* material and the hosted web build. |
| Transkun V2 (ISMIR 2024) | solo piano | MIT | Rejected for this machine: `ncls` dependency has no Windows wheel; could not be benchmarked. |
| Aria-AMT (EleutherAI, 2024) | solo piano, noise-robust | Apache-2.0 | Rejected: released inference path is CUDA-only; this app is CPU-first. |
| MuScriptor (Kyutai, 2026) | multi-instrument | code MIT, **weights CC BY-NC 4.0 (gated)** | Rejected: non-commercial weights, multi-GB, GPU-first — out of scope for an offline desktop app. |
| MuseScore General .sf3 bank | playback | MIT | Rejected after measurement: its Ogg-compressed samples decode to **silence** in `spessasynth_core` 4.4.16 (piano/violin/strings/flute all zero-peak). GeneralUser GS stays. |
| Verovio 6.5.0 | engraving | LGPL-3.0 | Verified compatible (all 258 engine tests pass; identical engraved element counts on a real score). Pin stays 6.4.1 until the next clean rebuild because running local server processes hold the Windows DLL. |
| SwiftF0 0.3.0 | monophonic melody | MIT | Kept; already the best-measured monophonic tracker (lars76/pitch-benchmark ranks it first). |

## 2. Measurements

Metric: pitch+onset F1 / onset+offset ("full note") F1; 50 ms onset tolerance, offset tolerance max(50 ms, 20 % of reference duration). Raw JSON: [`2026-12-28-engine-comparison.json`](2026-12-28-engine-comparison.json).

### Synthetic fixtures (this repo, known to development)

| Set | Basic Pitch | High-resolution |
| --- | --- | --- |
| dev (6 piano pieces) | 0.9859 / **0.9577** | 0.9041 / 0.8219 |
| eval (6 piano pieces) | 0.907 / 0.8197 | 0.9284 / **0.8433** |
| sampled (3 GeneralUser patterns) | 0.9244 / 0.6387 | 0.918 / **0.8852** |

The high-resolution model also emits **velocity** (Basic Pitch does not) and **sustain-pedal intervals**.

### A real recording, for the first time

The blocked "real-recording validation" item finally got its first data point: MAESTRO v3.0.0's **held-out test split** is public per-file audio plus a MIDI archive. I extracted one test recording (Scarlatti, K. 132, Disklavier 2014), took the first 38 s, and scored both engines against the paired MIDI (tempo-map time walk, 250 reference notes):

| Engine | Attack F1 | Full-note F1 |
| --- | --- | --- |
| Basic Pitch | 0.4469 | 0.0782 |
| **High-resolution** | **0.9211** | **0.3271** |

The high-resolution model recovers **more than twice as many real attacks**. Full-note F1 remains low for both — offset accuracy on expressive playing is the known hard part — which is exactly what the app's editable score, release refinement (Basic Pitch path) and theory checker are for. One real clip is evidence, not a benchmark; the protocol lives in `.zwork/scratch/real_eval.py` and should be promoted to a committed script over more recordings next.

Runtime on the 38 s clip (CPU): Basic Pitch 3.1 s, high-resolution 61 s (~20×). Acceptable for a desktop job; the hosted web build keeps Basic Pitch.

## 3. What was integrated

- `engine/sc_engine/safe_checkpoint.py` — restricted loader for the legacy (pre-PyTorch-1.6) checkpoint format. `torch.load(weights_only=True)` refuses it; the naive fallback (`weights_only=False`) executes arbitrary pickle. The loader allowlists exactly four types (`OrderedDict`, `_rebuild_tensor_v2`, `_rebuild_parameter`, `Size`); anything else aborts. Tested with genuinely hostile legacy files.
- `ByteDancePianoBackend` rebuilt on that loader: same 10 s/50 % overlap segmentation as upstream, regression post-processor, per-note confidence = mean frame activity over the sounding span (uncalibrated, disclosed), velocity, and pedal events preserved.
- **Release-echo suppression** (`suppress_release_echoes`, default on): the model reports a second, much softer attack a few milliseconds after the key-up on short detached notes (8 confirmed on the fixture sets: gaps 5–9 ms, durations 53–72 ms, velocities 25–36 vs 66–72). A same-pitch fragment is dropped only when it starts within 50 ms of the release, lasts ≤ 200 ms and is ≤ 80 % as loud — real fast repeats survive (tested).
- **Checkpoint acquisition**: `sscribe backends --download-piano` (CLI) and `POST /api/backends/bytedance_piano/download` (backend), fetching from the public Hugging Face mirror with SHA-256 verification (`c3fa9730…`), discarding on mismatch. The upload panel shows a one-time download button when the checkpoint is missing (desktop/local web only).
- Upload panel: "Piano detection engine" selector (high-resolution ↔ lightweight) shown when the checkpoint is present; engine flows through local API, web API, CLI and MCP tool schemas.
- Score pipeline verified end to end: 0.10.0 report shows 90/90 events kept, 96 written notes, 9 measures, zero invariant violations; repeated-chord fixture through the live HTTP API produced 6 measures with 7 echo fragments removed and disclosed in warnings.

## 4. What was measured and NOT adopted

- **MuseScore General soundfont**: loads (309 presets) but renders silence for every tested preset through the app's synth — the samples are Ogg-compressed and the engine cannot decode them in this build. Keeping GeneralUser GS (287 presets, renders correctly); users who want MuseScore sounds can already load any `.sf2` via the Sound panel.
- **Verovio 6.5.0**: byte-different but structurally identical engraving, all tests pass. The Windows DLL is locked by the running local server and MCP sessions, so the in-place upgrade failed with access-denied and the pin stays 6.4.1 (which is what the desktop runtime bundles). Bump it on the next clean environment rebuild.
- **Transkun / Aria-AMT / MuScriptor**: see table above.

## 5. Honest scope after this pass

- Default piano engine is now the high-resolution model **when its checkpoint is installed** (the installer and `--download-piano` both provide it); Basic Pitch remains the fallback and the hosted-web engine.
- Real-recording evidence: 1 clip, 38 s, one piano. More recordings, rooms and players are the next validation slice.
- The 20× CPU runtime is disclosed in the UI copy for the engine selector.
- Offset (note-length) accuracy on real expressive playing remains the weakest measured area for every candidate.
