# Product research and engineering blueprint — ScoreScribe

Mode: **FULL** (new app). Run date: **2026-12-17**. Target environment: Windows 11, Python 3.12.14, 16 logical CPUs (Intel64 Family 6 Model 183), no GPU used. Workspace: `D:\000000 Lab\AiMusicNotationDetection` (no Git repository; originals preserved). Research budget: local inspection + bounded web research + local experiments only; no paid services, accounts or uploads of private data.

Decision brief up front: build a **local single-user web app for solo-piano audio → editable grand-staff score**, with Basic Pitch on CPU, a tested music21/Verovio notation layer, and a React/OSMD review workspace. Strongest counterargument: **all accuracy evidence comes from synthetic additive fixtures, and onset+offset accuracy misses the provisional target**, so the product must not claim real-recording or publication-grade accuracy yet. Next action: a real-piano benchmark and an offset-quality decision before any claim beyond the controlled-fixture slice.

---

## G0 · The job and why it matters

**Job statement.** For a **piano student or arranger who has a solo-piano recording**, turn **an audio or video file** into **a grand-staff score whose written notes are linked to the recording timeline and can be reviewed, corrected and exported (MusicXML, PDF, score MIDI, performance MIDI)**, even when **attacks are slightly early/late, chords overlap, or the recording is noisy/soft**, without **inventing notes, presenting uncalibrated confidence as certainty, presenting synthetic-fixture accuracy as real-world accuracy, or losing user edits on re-engrave**.

**Acceptance scene.** Start: `eval_01_minuet_c.wav` (22.1 s synthetic solo-piano minuet). Action: upload → watch real stages → open score → click measure 3 → loop and play → edit a note's pitch → apply → export PDF/MusicXML. Visible result: 8 balanced measures, 97 written notes traceable to 97 events, measure 3 highlighted and looped in the transport, score revision advances without re-detection, exports regenerate. How the user knows it worked: measure/number checks in the Details panel, loop hint, edited tag, non-empty exports and independent renderers (OSMD, Verovio PDF).

**Current route and pain.** A musician today either transcribes by hand (slow, accurate), uses a commercial audio-to-score tool (fast, opaque accuracy, licence/cost), or reads raw pitch tracks/MIDI (unreadable notation). Pain: unreadable raw event dumps, unverifiable guesses, and edits lost when settings change. We did not survey users; this is stated preference/inference from the source prompts, not witnessed market evidence. One owner's repeated task can justify a personal tool; it does not prove market demand.

**Core loop** (remove any one and the product loses its point): listen/detect → quantize & engrave → synchronised review against audio (measure seek/loop, original vs synthesized) → correct notes/settings → re-engrave → export. Supporting: upload validation, background job stages, cancel/retry, deletion/retention, licence/scope disclosure. Optional extensions: MIDI recording input, dynamics, transposition, transposed-instrument parts. **Non-goals for this build**: full-mix transcription, stem separation, accounts, cloud sync, collaboration, title lookup, LLM note guessing, publishing/deploying.

**Personal advantages chosen**: local-only processing and storage; offline-capable once dependencies are installed; open formats (JSON, MusicXML, MIDI, PDF); no telemetry. Costs: CPU-only speed and accuracy limit; local data grows until the user deletes jobs; single worker means one heavy job at a time.

---

## G1 · Engine model before solutions

```
input file (wav/mp3/flac/m4a/ogg/mp4/mov/mkv/webm)
  → validation (extension allowlist, 500 MB cap, non-empty, FFmpeg probe)      [reject with 400/413/422]
  → source of truth: data/jobs/<id>/source/<file> (+ job.json)
  → stage 1 extracting: FFmpeg → analysis.wav + media_info.json; error ⇒ job error at "extracting"
  → stage 2 transcribing: BasicPitchBackend(TranscriptionConfig) → raw events (pitch, onset/offset sec,
        velocity?, model score) → cleaning (min score, min duration, harmonic-bleed rule, overlapping
        duplicate merge) → note_events.json (versioned 1.0.0). Detection NEVER rewritten by timing/notation.
  → stage 3 timing: beat grid + tempo + meter guess + key guess (librosa/K-S) → beat_grid.json; separate layer
  → stage 4 engraving: ScoreSettings + BeatGrid + events → quantization → hand split → ≤2 voices per staff
        → measure spans (pickup, meter changes) → decomposition into notatable/tied pieces → spelling → rests
        → music21 grand staff → score_map.json + invariants
  → stage 5 exporting: score.musicxml → Verovio SVG → reportlab PDF; score.mid (quantized); performance.mid (raw)
  → commit: job.json status=done, artifacts map, report.json (settings, warnings, timings)
  → visible result: workspace (OSMD score, transport, note list, settings, exports)
  → recovery / mutation:
        cancel → cooperative flag checked between stages; status=cancelling→cancelled; retry re-queues same job
        server restart → queued/running/cancelling jobs become error with Retry hint (never look done)
        reengrave → validates incoming settings and events → re-runs ONLY notation+exports from beat_grid.json
        delete → refused while active; otherwise removes job dir; GET then 404
```

- **Source of truth**: `note_events.json` (performance events) and `beat_grid.json` (musical time base) are the durable inputs; `score_map.json`, `score.musicxml`, `score.pdf`, `score.mid` are derived outputs. `job.json` is the durable state record (atomic replace via temp file).
- **Ownership**: `sc-engine` owns schemas, detection, timing, notation, exports, CLI; `backend` owns upload, job store, HTTP; `frontend` owns draft/undo state and rendering. Edited events are persisted back into `note_events.json`; detection provenance (`transcription` block, schema version) is preserved (observed by backend test).
- **Clock/overload**: transport polls `audio.currentTime` or `SynthPlayer` time every 60 ms; loop wraps at measure end; one worker thread (`ThreadPoolExecutor(max_workers=1)`), so later jobs queue with real "queued" status. Audio timebase stays in original seconds; engraving substitutes detected tempo unless overridden.
- **Open question / gap**: cancellation only takes effect at stage boundaries (inference itself is not interrupted); concurrent requests are serialised by a lock, but there is no load shedding/multi-user isolation. Fine for single-user local use; documented as a limitation.

### Scorecard (targets committed before comparing outcomes; measured results are separate)

Protocol unless noted: held-out `engine/fixtures/eval/*` (6 synthetic additive-piano WAVs, 82.55 s total, 293 reference events), config `onset_threshold=0.6`, `frame_threshold=0.75`, `melodia_trick=true`, CPU; matching tolerances: onset ±50 ms; offset ±50 ms or 20% of duration (`engine/fixtures/benchmark_report.json`, `eval_report.json`, `runtime_check.json`). Dev fixtures (`engine/fixtures/dev/*`) were used for tuning only.

| M-ID | User task | Metric, unit, direction, population | Control + evidence | Proposed target & rationale | Guardrail | Result (2026-12-17) | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| M-01 | Recover the played notes (pitch + attack) | Micro pitch+onset P/R/F1, held-out synthetic solo-piano eval (6 files, 293 refs) | Score-free baseline = a raw pitch tracker would not give note events; measured Basic Pitch `E-09` | F1 ≥ 0.85 on held-out synthetic set (sanity for an MVP); real recordings require own target later | Per-fixture spread inspected (avoid hiding a weak slice) | P 0.9139, R 0.8383, **F1 0.8745** (TP 223, FP 21, FN 43). Per-fixture F1: minuet 0.958, waltz 0.794, repeated chords 1.0, rubato 0.818, soft noisy 0.868, octaves 0.571. Dev F1 0.964. | **PASS on synthetic set; UNKNOWN for real recordings** |
| M-02 | Trust written durations | Micro onset+offset F1 (offset within ±50 ms or 20%), same eval set | Same detections with note-level offset matching `E-09` | F1 ≥ 0.70 (durations must be roughly usable); declared provisional before eval | Report failed offset slices, never fold offset errors into onset F1 | P 0.5247, R 0.4398, **F1 0.4785**; dev 0.4638. Weakest: repeated chords 0.0, octaves 0.294, soft noisy 0.314. | **FAIL (below target); scope narrowed/disclosed, improvement open** |
| M-03 | Get tempo/meter/key mostly right on metrical playing | Octave-correct BPM accuracy, meter accuracy, key accuracy; eval fixtures with references | librosa beat tracking + K-S key + 3/4-vs-4/4 heuristic `E-09` | BPM octave-correct on ≥80% of referenced metrical fixtures (4/5); meter ≥5/6; key ≥5/6. Rubato BPM not forced | Ambiguity flags; manual overrides in UI | BPM 4/5 referenced correct (95.7 vs 96; 107.67 vs 108; 83.35 vs 84; 99.38 vs 100; **117.45 vs 92 wrong**; rubato no ref). Meter **4/6** (wrong: eval_02 3/4→4/4, eval_04 4/4→3/4). Key **4/6** (wrong: eval_03 C→G, eval_04 C→G, both flagged ambiguous). | **FAIL (meter, key); partial on tempo; overrides + flags only partial mitigation** |
| M-04 | Read a correct, balanced score | Invariant violations across symbolic notation suite (balanced measures, tie continuity/no retrigger, traceability, ≤2 voices, notatable pieces) | Independent symbolic cases, not ASR output (`tests/test_notation_cases.py`, `test_notation_cleaning.py`, `test_musicxml.py`) | 0 violations on every case; every case executed | Negative/edge cases: pickup, barline ties, tuplets, rests, multiple voices, meter change, minor leading tone, repeated chord | Engine suite: 47 tests pass (last run 2026-12-17; `VALIDATION.md` for command). Case coverage listed in SPEC. | **PASS on symbolic suite** |
| M-05 | Open/edit/print exports | MusicXML parses in independent readers; PDF header + size; MIDI headers | music21 round-trip; Verovio→reportlab PDF; OSMD 3.0.0 in browser `E-05/E-06` | All four exports present, non-empty, parse; OSMD renders SVG; not tested in MuseScore/Sibelius/Dorico | Check title not duplicated; measure count in SVG/number of chips | Demo job: MusicXML 33 KB (`work-title` once, no `movement-title`), PDF 16 KB (`%PDF`), score/performance MIDI `MThd`; OSMD rendered SVG with 8 measure chips; Verovio PDF generated; backend test checks needles. | **PASS for OSMD/Verovio/music21; NOT TESTED in MuseScore/Sibelius/Finale/Dorico** |
| M-06 | Correct without losing work | Written-note traceability; edit survives apply; settings rebuild without re-detection; undo works | API test + browser handler test on demo job `E-10` | 100% written notes have `source_event_id` or `edited`; reengrave keeps edits and provenance; detection report unchanged | Invalid settings rejected 400; revision monotonic | API test: pitch edit + meter/key change → revision 1, 3/4, G major, edited note present, `transcription` provenance unchanged, 0 violations. Browser: E4→F4 edited, Undo restores E4, Apply → revision 4; settings key G major → revision 6 → revert Auto → revision 7, C major, event count 97 and timing unchanged. | **PASS** |
| M-07 | Wait a tolerable time on CPU | Wall seconds for transcription and full pipeline on 16-thread CPU | Basic Pitch ONNX CPU; `runtime_check.json`, demo `report.json` | Interactive single-user target: transcription ≤ 1× realtime; full pipeline ≤ 30 s for a 25 s clip | Report warm vs cold; no GPU claim | Transcribe-only eval (82.55 s): 15.29 s total = 0.185× realtime incl. 6.29 s first-call warm-up; remaining 5 files 1.18–2.72 s each. Demo job (22.1 s audio): full pipeline **9.598 s** (extract 0.203, transcribe 4.594, timing 3.014, engrave 0.399, export 1.388). | **PASS on this machine; UNKNOWN on lower-end hardware** |
| M-08 | Know the limits | Scope/uncertainty disclosures present on every job & export surface | Source audit + UI snapshot `E-10` | Validated-scope badge, uncalibrated-score label, offsets/real-recording disclaimer, licence list, local-data note | Warnings split into transcription vs notation | Observed in UI header, Review box, Details tab, footer, README, SPEC; report has `transcription_warnings`/`notation_warnings`; `confidence_kind="uncalibrated_model_score"`. | **PASS** |
| M-09 | Complete review gestures in browser | Measure seek/loop, play/pause state, synth toggle, note edit/undo/apply, settings change/revert | Browser tab at 127.0.0.1:8000, handler-driven clicks (`VALIDATION.md` §4) | State changes as described; no console errors | No fake progress; audio element time actually advances | Observed: measure 3 → currentTime 5.43 s, chip active, loop enabled; Play → `paused=false`, time 5.43→6.89 s; Pause stops; synth pressed=true with preview hint and loop hint "0:05.4–0:07.9"; edit/undo/apply/settings flows as M-06. Console empty; one `net::ERR_ABORTED` on media fetch. | **PASS via handler-driven interaction; NOT verified with real pointer or audible playback** |

Risks ranked by consequence × uncertainty: (1) real-recording accuracy unknown (critical claim risk); (2) offsets weak (high quality risk); (3) meter/key wrong on some fixtures (high readability risk); (4) octave ghost recall (high for octave passages); (5) ByteDance candidate blocked (medium comparison risk); (6) cancel only between stages (medium operational risk for long files).

**Cheapest probe that could change the choice**: run Basic Pitch and (if unblocked) ByteDance on ≥3 real solo-piano recordings with trusted note/pedal references and compare onset+offset F1. Not executable now: no reference recordings in the workspace and ByteDance checkpoint returns HTTP 500. This is the blocking experiment for any real-world readiness claim.

---

## G2 · Evidence, comparison and contracts

### A. Claim ledger

Checked date is 2026-12-17 unless noted. "Observed" = measured or read in this workspace; "Documented" = official project docs/repo; "Blocked" = attempted and failed.

| E-ID | Specific claim | Source / locator | Product / version / platform | Event & checked date | Evidence kind | Origin group | Confidence, limits, decisions affected |
| --- | --- | --- | --- | --- | --- | --- | --- |
| E-01 | The two supplied prompts require the evidence-first build order and full-stack AMT scope described in `SOURCE_ANALYSIS.md` | `music notation detection.txt`, `music notation detection 2.txt` | Supplied files | Supplied; read 2026-12-17 | Supplied source | Primary | High. Drives G0 scope and build order. |
| E-02 | Basic Pitch is a lightweight polyphonic AMT model usable on CPU via ONNX; package is Apache-2.0; installed version 0.4.0 | https://github.com/spotify/basic-pitch ; installed metadata (`importlib.metadata`); `sscribe backends` | Basic Pitch 0.4.0, onnxruntime 1.32.0, Windows | Release 0.4.0; checked 2026-12-17 | Documented + observed | Model vendor | High for install/licence; model quality only from our local eval (E-09). Drives ADR-01. |
| E-03 | ByteDance high-resolution piano transcription (Kong et al.) is a candidate; Python package 0.0.6 installs, but its documented checkpoint download failed with HTTP 500 | https://github.com/bytedance/piano_transcription ; `https://zenodo.org/record/4034264/files/CRNN_note_F1%3D0.9677_pedal_F1%3D0.9186.pth?download=1` ; `benchmark_stdout.txt` | `piano-transcription-inference` 0.0.6, PyTorch 2.16.0+cpu | Attempted 2026-12-17; HTTP 500 observed | Observed failure + documented model | Model vendor | High confidence in blocker *as of that attempt*; vendor-reported F1s (0.9677 note / 0.9186 pedal) are **CLAIMED**, not reproduced. Decision: do not benchmark or compare numbers. |
| E-04 | music21 writes/reads MusicXML and builds grand-staff parts; BSD-3-Clause; version 10.5.2 | https://github.com/cuthbertLab/music21 ; installed metadata | music21 10.5.2, Python 3.12 | Checked 2026-12-17 | Documented + observed | Library | High for use/licence. Drives ADR-02. |
| E-05 | Verovio converts MusicXML/MEI to SVG and is LGPL-3.0-only; version 6.4.1 | https://www.verovio.org ; installed metadata | Verovio 6.4.1 (Python wheel), Windows | Checked 2026-12-17 | Documented + observed | Library | High for use; LGPL obligations apply to redistribution. Drives ADR-02. |
| E-06 | OpenSheetMusicDisplay renders MusicXML in the browser and exposes SVG; BSD-3-Clause; version 3.0.0 | https://github.com/opensheetmusicdisplay/opensheetmusicdisplay ; `frontend/package.json`; browser snapshot | OSMD 3.0.0, React 19.3.1, Vite 8.4.4 | Checked 2026-12-17 | Documented + observed | Library | High; rendered score observed in browser. Drives ADR-03. |
| E-07 | HTTP range playback of local media works (206 Partial Content) for the media endpoint | RFC 9110 §14 https://www.rfc-editor.org/rfc/rfc9110 ; live GET with `Range` header returned 206 | FastAPI/Starlette FileResponse, uvicorn 0.58.0 | Observed 2026-12-17 | Standard + observed | Standards + local | High; used for seeking audio/video without duplicating files. |
| E-08 | FFmpeg is bundled through imageio-ffmpeg 0.8.2 (BSD-2-Clause); the bundled binary reports v9.0.2; redistribution terms depend on the build's configuration | `imageio_ffmpeg.get_ffmpeg_exe()`; installed metadata | imageio-ffmpeg 0.8.2, ffmpeg v9.0.2 | Observed 2026-12-17 | Observed + documented | Packaging | Medium: the wrapper licence is BSD-2-Clause, but the bundled FFmpeg binary may be LGPL/GPL depending on build flags — **verify before redistribution**. |
| E-09 | Held-out and dev benchmark numbers for Basic Pitch (M-01/M-02), timing summary (M-03) | `engine/fixtures/benchmark_report.json`, `benchmark_stdout.txt`, `eval_report.json`, `runtime_check.json` | Basic Pitch 0.4.0, CPU, 16 threads, Windows 11 | Measured 2026-12-17 | Observed | Local experiment | High for these synthetic fixtures only; **not** evidence about real piano recordings. Drives M-01/M-02/M-03/M-07. |
| E-10 | Demo job end-to-end results and browser flows | `data/jobs/20261217-110220-341852/` (`job.json`, `report.json`, `score_map.json`, `note_events.json`); browser session at 127.0.0.1:8000 | ScoreScribe 0.1.0, engine 0.1.0 | Observed 2026-12-17 | Observed | Local experiment | High for observed flows; browser interactions were handler-driven (DOM click/input events), not real pointer gestures, and audio was not heard. |
| E-11 | librosa provides beat tracking and key features; ISC licence; version 1.0.1 | https://librosa.org ; installed metadata | librosa 1.0.1 | Checked 2026-12-17 | Documented + observed | Library | High for use; accuracy measured only via E-09 (M-03). |
| E-12 | FastAPI + uvicorn serve upload/jobs/exports; MIT/BSD-3-Clause | https://fastapi.tiangolo.com ; installed metadata | FastAPI 0.168.1, uvicorn 0.58.0 | Checked 2026-12-17 | Documented + observed | Library | High; drives ADR-04. |

**Search scope and gaps.** Local package metadata and tests were inspected directly; external primary project pages were used to confirm licences/platform claims. No systematic 90-day defect-history survey of each dependency was completed; specific bug claims about third-party products are therefore **not made**. Vendor accuracy numbers for ByteDance/MT3 are not reproduced.

### B. Comparison matrix

Scenarios are specific to this job. `2` meets the bar; `1` partial; `0` unsupported in the checked scope; `?` unresolved/not measured; `NA` outside the task. No silent zeros.

| Scenario (bar) | Basic Pitch (selected) | ByteDance Piano | MT3 (not installed) | Demucs route (not built) | Manual musician (control) |
| --- | --- | --- | --- | --- | --- |
| **S1** Solo-piano chords & overlapping notes out of the box | **2** (E-02, E-09; chord fixtures 1.0 F1) | **1** (documented piano/pedal model; unmeasured here, E-03) | **?** | **NA** (separation, not transcription) | **2** |
| **S2** Usable note offsets/durations | **1** (offset F1 0.478 < 0.70, E-09) | **?** | **?** | **NA** | **2** |
| **S3** Runs locally on CPU from this workspace | **2** (ready in `sscribe backends`) | **1** (code installed; checkpoint missing, E-03) | **?** | **?** | **2** |
| **S4** Measured on our held-out fixtures | **2** (E-09, full per-fixture report) | **?** | **?** | **?** | **?** |
| **S5** Full mix / stems | **0** (out of scope; experimental warning only) | **0** (single-instrument model) | **?** (multi-instrument reported, unverified) | **?** (separation exists upstream; not evaluated on our set) | **NA** |
| **S6** Traceability + edit/re-engrave loop in this app | **2** (M-06, E-10) | **0** (not integrated) | **0** (not integrated) | **0** (no stem UI/API in this build) | **NA** |

Tally (meets / partial / unsupported / unknown; evidence coverage = known applicable ÷ applicable): Basic Pitch **4 / 1 / 1 / 0, coverage 6/6**; ByteDance **0 / 2 / 2 / 2, coverage 4/6**; MT3 **0 / 0 / 1 / 5, coverage 1/6**; Demucs route **0 / 0 / 1 / 1, coverage 1/2**; manual control **3 / 0 / 0 / 1, coverage 3/4**. This shows only where things stand in the checked scope; it does not prove absence of better options or market opportunity.

### C. Failure patterns and avoidance contracts

Failure clusters (observed here or derived from source requirements; no third-party issue-tracker statistics claimed):
- **FC-1 Offset timing drift**: detected offsets consistently differ from releases (example: eval_01 max offset error 1.029 s; repeated chords offset F1 0.0). Cause unknown (release tails, thresholding, no pedal model). → AC-05, AC-10, M-02.
- **FC-2 Unreadable micro-rest clutter**: observed in first UI render — tiny 16th rests between eighth notes from slightly short durations. Fixed by absorbing gaps ≤ one grid step when the result stays a single notatable duration (`_absorb_small_gap`). → AC-02, AC-06.
- **FC-3 Octave/harmonic ghosts**: eval_06 octave F1 0.571 (recall 0.417, 11/24 detected after cleaning). Mitigated by optional `reduce_harmonic_bleed` + review list, not solved. → AC-05, backlog.
- **FC-4 Confident wrong meter/key**: eval_02/04 meter wrong without ambiguity; key wrong in eval_03/04. → AC-04, AC-07; override controls.
- **FC-5 Model download blocked**: ByteDance checkpoint HTTP 500. → documented blocker; retry later with env var/checkpoint path (`SC_PIANO_CHECKPOINT`).
- **FC-6 Uncalibrated confidence mistaken for probability**: Basic Pitch scores are model scores. → AC-03, UI labels.
- **FC-7 Edit/provenance loss on rebuild**: would violate Phase 2/3. → AC-08.
- **FC-8 Duplicate title in renderer/export**: `work-title` + `movement-title` drew the title twice in OSMD. Fixed in `write_musicxml` by dropping an exact duplicate; observed single title after rebuild. → AC-11.
- **FC-9 Invalid/unsupported input treated as success**: → AC-01.

| AC-ID | Risk / severity | Source | Preconditions & fixture | Trigger | Invariant & expected output | Guard (where) | User-visible recovery | Test / oracle | Status (2026-12-17) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| AC-01 | Invalid or unsupported upload appears complete (critical) | File 1 Phase 1/3 | txt file; broken WAV bytes | Upload | Reject with clear message; no job created/side effects | extension allowlist, FFmpeg probe, empty/size checks (`backend/app/main.py`) | 400/413/422 detail shown by UploadPanel | `backend/tests/test_api.py::test_upload_rejects_unsupported_and_invalid_files` | **PASS** (automated) |
| AC-02 | Ties retrigger or measures unbalanced (critical) | File 1 Phase 2 gate | Symbolic events crossing barline, pickup, tuplets, rests, 2 voices, meter change | Run notation | Balanced measures (pickup length = meter − pickup), tie start/stop continuous, one attack per event, no unwritten gaps | `notation.py` + `check_invariants`; tests | Details panel invariant line; clean error if violated | `tests/test_notation_cases.py`, `test_notation_cleaning.py`, `test_musicxml.py` | **PASS** (automated) |
| AC-03 | Uncalibrated confidence shown as probability, or missing values invented (high) | File 1 Phase 1 item 4 | Any detection | Serialize/display events | `confidence_kind="uncalibrated_model_score"`; missing velocity/confidence/bend = null; warning text present | `schema.py`, UI labels in NoteEditor/Details | N/A (invariant) | `tests/test_schema.py` (11) + UI snapshot | **PASS** |
| AC-04 | Wrong timing silently graded as certain (high) | File 1 Phase 1 item 3, Phase 2 | Fixture with ambiguous/variable tempo | Timing stage | Timing separate from events; ambiguous flags set when evidence weak; override available | `timing.py`, `ScoreSettings` overrides | Score settings panel key/meter/tempo/pickup; reset & re-engrave | `tests/test_timing.py`; browser key override; eval_report | **PARTIAL**: layer separation and overrides verified; flags do not catch every wrong meter (eval_02/04) |
| AC-05 | Offsets treated as reliable (high) | File 1 Phase 1 gate | Any detection | Display/export durations | Offset limitations disclosed; score editable; never claim offset target met | UI notices, README/SPEC, M-02 | Duration edit field | Evidence audit of UI/README; benchmark_report | **PASS (disclosure only)**; quality gap open |
| AC-06 | Engraved score unreadable (high) | File 2 Priority 2 | Demo job / any quantized score | Fill rests after absorption | No rest ≤ 1 grid step between notes in the same voice when a single-duration extension exists; notation suite still passes | `_absorb_small_gap` in `notation.py` | N/A | 47 engine tests; demo SVG height 1286.9→1062.9 px, measure 1 has only 8th/quarter rests | **PASS** (observed after fix; regression test for absorption should be added — see backlog) |
| AC-07 | Wrong meter/key produces unusable score with no way out (high) | File 1 Phase 2 | eval_02-like 3/4 fixture misread as 4/4 | User changes meter/key | Settings apply re-engraves without re-running detection; revision increments; key/meter update; invalid values rejected | `JobManager.reengrave`, `SettingsPanel` | Apply settings & re-engrave; Reset; error banner | Backend test (3/4 + G major, bad grid→400); browser G major→Auto | **PASS** |
| AC-08 | User edits lost, or re-engrave secretly re-runs detection (critical) | File 1 Phase 2, Phase 3 | Job with events; edited pitch; setting change | Apply & re-engrave | Edited events persisted with `edited=true`; provenance/schema preserved; report timing/model unchanged; revision monotonic; invalid payload 400 | `backend/app/jobs.py::reengrave`, `NoteEditor` draft/undo | Undo, Discard changes, error alert | `test_full_job_lifecycle_and_reengrave`; browser E4→F4→undo→apply; G major→revert | **PASS** |
| AC-09 | Synthetic-fixture accuracy presented as real-world (critical) | File 1 Phase 1 gate | Any real recording | User uploads real audio | UI/README/SPEC state fixtures are synthetic-only and real recordings unvalidated; experimental mode labelled | scope badge, Details notice, footer, docs | Experimental warning; delete job | Docs/UI audit | **PASS (disclosure)**; real-recording validation **BLOCKED** (no trusted-reference recordings) |
| AC-10 | Export missing, empty or unreadable (high) | File 1 Phase 2 exports | Finished job | Download MusicXML/PDF/MIDI | Non-empty files with expected headers; MusicXML parses in independent reader; PDF valid; title not duplicated | `export.py`, artifact allowlist in `jobs.py` | Export buttons disabled/hidden until available; job error if PDF fails | Backend test headers; music21 reparse test; XML check (work-title 1, movement-title 0); OSMD/Verovio render | **PASS** for OSMD/Verovio/music21; MuseScore/Sibelius not tested |
| AC-11 | Partial/corrupt job metadata after interruption (high) | Derived (G1 editor/file tool) | job.json | Server restart / concurrent update | job.json written via temp + atomic replace; active jobs on restart become `error` with Retry message, never `done` | `_save_job`, `_load_existing`, `_lock` | Retry button; error text | Code inspection + server restart preserved done job; **no automated restart test** | **PARTIAL** (design + one observed restart; interruption test not automated) |
| AC-12 | Active job deleted or double-run (high) | Derived | Running job | DELETE / retry while active | Delete returns 409 while queued/running/cancelling; retry returns 409 while active; cancel on non-running returns 409 | `jobs.py` guards | Error message | Code inspection | **NOT RUN** (no automated cancel/retry test) |
| AC-13 | Long job cannot be stopped or retried (medium) | File 1 Phase 3 | Long audio | Cancel during transcribe | Status cancelling → cancelled at stage boundary; retry re-queues same job with same source | cancel flag passed to pipeline stages; `cancel_job`/`retry_job` | Cancel/Retry buttons in JobProgress; message "stopping after the current stage" | Code inspection + UI controls present | **NOT RUN** end-to-end (unit/API test missing; see backlog) |
| AC-14 | Media seeking fails or original timeline lost (medium) | File 1 Phase 1 item 1 | Finished job WAV | `Range: bytes=0-` on media; click measure | 206 Partial Content; audio currentTime seeks to measure start; loop wraps | FileResponse; Transport seek/loop logic | Transport error message if `play()` rejects | Live 206 observed; browser measure 3 → 5.43 s and loop hint | **PASS** |

**Contracts not yet executed** are marked NOT RUN / PARTIAL above; none is called a passed test. Media range anti-corruption handling (strong validator, partial-file restart) was **not needed** here because media is served read-only by Starlette from local disk and never appended or downloaded by the client; no contract is claimed for that unused path.

---

## G3 · Alternatives and decisions

**Routes considered.**
1. *Baseline (chosen for slice)*: local web app with list-based note editing + OSMD score preview + measure transport. Straightforward, matches source files, testable.
2. *Contrasting route A*: stem-mixer workstation (Demucs stems, per-stem tracks, mixer) — rejected for this slice: not required by the solo-piano MVP, no stem evidence, unvalidated on mixes, heavy downloads.
3. *Contrasting route B*: direct score-click editing on OSMD notes with "preview before commit" auditioning — attractive but OSMD note hit-testing/timing mapping was unverified and would add risk before the engine was proven; deferred as P2 (list-based editing + audio seek gives the same loop now).

**Storyboard of the decisive moment** (review → correct → re-engrave): open job → score + transport + event table visible → click measure 3 chip (seek + select) → enable "Loop measure 3" → Play/Pause or switch to "Synthesized score preview" (clearly labelled as browser-generated, not the recording) → pick a low-confidence or wrong note in the list → see selected-note panel with pitch/onset/duration, uncalibrated model score and current measure → edit pitch (+/− or type) → "Unsaved edits" pill, Apply enabled → Undo restores, or Apply & re-engrave → revision advances, OSMD re-renders, exports refresh, toast-free error banner if re-engrave fails. Empty state: no jobs yet + upload form. Busy: stage checklist with real stage labels and progress; Cancel available. Failed: stage marked failed, error text, Retry. Restored after restart: done job opens unchanged; interrupted job shows error + Retry. Keyboard: native buttons/inputs/selects/tabs are focusable; no custom key traps observed in markup (not keyboard-walked end-to-end).

**ADRs.**

| ADR-ID | Context | Options incl. reuse | Choice / status | Evidence | Costs | Fallback / migration | Revisit trigger |
| --- | --- | --- | --- | --- | --- | --- | --- |
| ADR-01 | Need polyphonic piano note detection locally on CPU | Basic Pitch; ByteDance Piano; MT3; cloud API | **ADOPT Basic Pitch 0.4.0 (ONNX, CPU)** | E-02, E-09; M-01 pass on synthetic, M-02 fail | Offset accuracy weak; octave recall low; melody-only not enough | Backend registry (`SC_BACKEND`/`TranscriptionConfig.backend`); ByteDance backend already stubbed | Real-piano benchmark or ByteDance checkpoint access |
| ADR-02 | Need standards XML + print PDF + testable notation | music21 + Verovio/svglib; hand-written MusicXML; LilyPond; OSMD-only | **ADOPT music21 10.5.2 + Verovio 6.4.1 + svglib/reportlab** | E-04, E-05; 47 tests; PDF valid | LGPL/BSD obligations; PDF export ~1.4 s; music21 quirks (title duplicate, decomposition) handled | Keep MusicXML as portable artifact; swap PDF renderer | If Verovio licence or PDF layout blocks redistribution |
| ADR-03 | Render score in browser with measure awareness | OSMD 3.0.0; Verovio JS/wasm; static PDF/image | **ADOPT OSMD 3.0.0 in React 19 + Vite 8** | E-06; SVG rendered; measure list from score_map | 1.73 MB JS bundle; title duplicate required XML fix; no note-level click hooks | Render server PDF/SVG as image fallback | If note-level score clicking is required (P2) |
| ADR-04 | Background execution without server ops burden | FastAPI + ThreadPoolExecutor (1 worker); Celery+Redis; RQ; process pool | **ADOPT FastAPI + single-worker in-process queue, on-disk JSON jobs** | E-12; tests; demo job | One job at a time; cooperative cancel only between stages; no multi-user | Swap `JobManager` executor for RQ/Celery while keeping job.json contract | Multi-user/concurrent workload or long-file cancellation complaints |
| ADR-05 | Persist jobs simply | JSON files + atomic rename; SQLite; Postgres | **ADOPT on-disk job dirs + job.json** | AC-11 design; restart observation | No querying/indexing beyond list; no automatic purge | Migrate to SQLite with job.json export | Job volume or retention policy needed |
| ADR-06 | Scope of supported material | Solo piano only; solo piano + experimental flag; full mix with Demucs | **ADOPT solo-piano validated + experimental flag for other inputs; no stem separation** | E-01, E-09; no real-mix data | Experimental mode is only a warning; mixed songs are unreliable | Add Demucs as separate milestone with own benchmark | Availability of labelled real mixes and separated-vs-mix comparison |
| ADR-07 | Dynamics from velocity | Off (default); on with uncalibrated raw velocity; map to pp–ff | **ADOPT off by default (`emit_dynamics=false`)** | E-01 File 1 "do not invent dynamics"; Basic Pitch velocity uncalibrated | No dynamics markings | Calibrate velocity on level-labelled recordings, then enable | Calibration dataset exists |

**Rejected/deferred ideas**: stem mixer; chord-symbol recognition (needs reliable harmony model); transposition controls (not in File 1 MVP; P2); cloud task queue; LLM note correction (forbidden by source); auto title/metadata lookup (forbidden).

---

## G4 · Handoff

```json
{
  "mode": "FULL",
  "scope": "Local single-user web app: solo-piano audio/video -> note events JSON+MIDI -> editable grand-staff score (MusicXML/PDF/MIDI) with synchronized review and edit/re-engrave loop",
  "status": "READY_FOR_SLICE for the controlled-fixture slice; overall real-world claims are RESEARCH_ONLY",
  "gates": {"G0": "PASS", "G1": "PASS with open measurement gaps", "G2": "PASS (limited scope; ledger/contracts recorded)", "G3": "PASS for slice", "G4": "PASS for slice"},
  "contracts": ["AC-01", "AC-02", "AC-03", "AC-04", "AC-05", "AC-06", "AC-07", "AC-08", "AC-09", "AC-10", "AC-11", "AC-12", "AC-13", "AC-14"],
  "target": "On the held-out synthetic solo-piano eval set: pitch+onset F1 >= 0.85 (met: 0.8745); offset F1 >= 0.70 (missed: 0.4785); notation invariants 0 violations (met); exports open in independent renderers (met for OSMD/Verovio/music21); edits survive re-engrave (met)",
  "baseline": "No prior application; control is a musician transcribing by hand and raw pitch tracks (unreadable notation). Basic Pitch is the selected engine (Apache-2.0, CPU).",
  "tests_run": [
    "engine: python -m pytest -q (47 tests, all passed; see VALIDATION.md)",
    "backend: python -m pytest backend/tests -q (3 tests, passed before final notation change; rerun recorded in VALIDATION.md)",
    "frontend: npm run build (passed; OSMD bundle ~1.73 MB)",
    "benchmark: engine/scripts/benchmark_models.py -> engine/fixtures/benchmark_report.json (Basic Pitch dev/eval; ByteDance blocked)",
    "evaluate: sscribe evaluate engine/fixtures/eval -> engine/fixtures/eval_report.json (F1 + timing summary)",
    "runtime: engine/fixtures/runtime_check.json (transcribe-only 15.29 s for 82.55 s audio incl. warm-up, 16 threads)",
    "browser: workspace render, measure seek/loop, play/pause state, synth toggle, note edit/undo/apply, settings key G major->Auto (handler-driven DOM clicks; VALIDATION.md §4)"
  ],
  "blockers": [
    "No real solo-piano recordings with trusted note/offset references: real-recording accuracy is UNKNOWN (blocking experiment for any real-world claim)",
    "Onset+offset F1 0.4785 is below the 0.70 provisional target: improve offsets or keep durations explicitly provisional",
    "ByteDance checkpoint download returned HTTP 500 on 2026-12-17: second candidate not benchmarked",
    "Meter (4/6) and key (4/6) accuracy below provisional targets on synthetic eval; ambiguity flags missed two wrong meters"
  ],
  "next_step": "Run a real-recording benchmark task (>=3 real solo-piano clips with trusted note and release references; compare Basic Pitch vs ByteDance if checkpoint obtained; measure onset+offset F1 and timing), then decide: improve offset estimation or keep durations labelled provisional. In parallel add regression tests for gap absorption and cancel/retry.",
  "fallback": "Keep the app usable as a solo-piano review assistant: Basic Pitch pitch/onset on controlled/clean material, manual overrides for key/meter/tempo/pickup, duration edits, exports. Do not claim real-recording or publication-grade accuracy."
}
```

### Prioritized backlog

| Priority | Item | Effort (days) | Depends on | Acceptance condition |
| --- | --- | --- | --- | --- |
| P0 (delivered) | Engine pipeline, schemas, CLI; notation engine + invariants; exports; backend jobs; React review UI; docs/evidence | done | — | Recorded tests/evidence in `VALIDATION.md` |
| P0 (open) | **Real-recording benchmark**: collect/obtain ≥3 licensed solo-piano recordings with trusted note & release references; run Basic Pitch (and ByteDance if unblocked); report M-01/M-02/M-03 on real data | 2–4 | Data availability; optionally checkpoint access | Report with per-recording P/R/F1, offset F1, timing; decision on scope claim |
| P0 (open) | **Offset-quality decision**: trial an offset refinement (e.g., pedal-aware or energy-decay heuristic) or explicitly limit duration claims; define kill criterion | 2–3 | Real-recording harness | Either offset F1 improves materially on synthetic+real without harming onset F1, or durations remain labelled provisional in all surfaces |
| P1 | Regression tests: gap absorption (tiny rests), cancel/retry, restart with active job, `work-title` dedupe; add fixture test to suite | 0.5–1 | — | New tests fail on old code and pass now |
| P1 | ByteDance/alternate backend benchmark once checkpoint reachable; record comparison in benchmark_report | 1–2 | Checkpoint URL working | Same protocol, same eval tolerances, side-by-side table; no vendor numbers substituted |
| P1 | Meter/key accuracy: improve downbeat/meter heuristic or add explicit warnings on low-confidence tempo/meter; add measure-level beat alignment override | 2–4 | Timing eval data | Meter ≥5/6 and key ≥5/6 on eval, calibrated flags on wrong cases, or clearly disclosed remaining misses |
| P1 | Add "No re-detection" verification test asserting stage timings/transcription block unchanged and revision monotonic; expose stage timestamps | 0.5 | — | Automated test |
| P2 | Score-click note selection in OSMD; keyboard shortcuts; transposition selector; MIDI input | 3–6 | ADR-03 revisit | Interaction verified in browser |
| P2 | Calibrated dynamics from velocity (off by default until calibrated) | 2–3 | Calibration data | Calibrated mapping documented; M-08 style disclosure |
| P2 | Real-recording fixture contribution workflow + project README data licence rules | 1 | Licensing clarity | Documented process; no unlicensed audio committed |
| Won't (this product) | Title lookup, LLM note guessing, demo transcription as real result, account/billing, auto-deploy, guaranteed full-song arrangements from mixes | — | — | Rejected by source prompts and scope |
| Won't (now) | Demucs stem separation, vocals/drums/guitar models, stem mixer | — | Separate milestone brief | Only with labelled real-mix evaluation and separated-vs-mix comparison |

### Pre-mortem (assume abandonment/failure in six months)

1. **Users upload real piano recordings and the score is poor** → synthetic F1 misled expectations. Mitigations: AC-09 scope labels, P0 real-recording harness and offset decision; stop condition: if real pitch+onset F1 < 0.70 on the majority of pilot recordings, narrow the claim to "clean/close-miked piano only" or stop before further UI polish.
2. **Offsets make written durations wrong, users lose trust** → durations look authoritative in PDF. Mitigations: M-02 disclosure, duration editing, P0 offset trial; stop condition: offset F1 stays < 0.55 after one bounded trial → keep durations provisional and market as pitch/onset sketch.
3. **Meter/key wrong on expressive pieces without warning** → unreadable bars, users can't recover. Mitigations: overrides, ambiguity flags, P1 meter/key work; stop condition: >30% wrong on a mixed repertoire sample without flags → force "choose meter/key" step before engraving.
4. **Dependency/licence/environment surprise** (Python 3.15 wheels missing, FFmpeg build terms, Verovio LGPL) → cannot reproduce or redistribute. Mitigations: Python 3.12 pinned via `.venv`, licences documented in README/footer, E-08 flagged; stop condition: redistribution requested while FFmpeg build terms unverified → ship installer only after legal check or require system FFmpeg.
5. **Long jobs block the single worker / cancel is too coarse** → user frustration. Mitigations: single-worker queue disclosed, cooperative cancel between stages, P1 tests; stop condition: typical 5-min song takes > 2 min and cancel requests exceed stage boundary → move to process pool/RQ.
6. **Local data grows without retention controls** → privacy/disk bloat. Mitigations: delete job removes dir; local-only; no auto-purge yet → P2 retention setting; stop condition: user reports missing disk space → add retention policy and startup size notice.

### Vertical slices

| Slice | Scope | Fixtures / interfaces | Acceptance criteria | Verification | Rollback |
| --- | --- | --- | --- | --- | --- |
| **S-1 Engine + eval (delivered)** | Upload/fixture → music extraction → Basic Pitch → events JSON + performance MIDI; CLEAN; evaluation report; candidate comparison; CLI | `engine/fixtures/dev/*`, `engine/fixtures/eval/*` + truth; `sscribe run/transcribe/evaluate/backends` | AC-01, AC-03, AC-05, AC-09(docs); M-01, M-02, M-07, M-08 | benchmark_report.json, eval_report.json, runtime_check.json, 47 engine tests | Remove `engine/fixtures/*` outputs or revert engine package; originals untouched |
| **S-2 Notation + exports (delivered)** | Cleaning, quantization, pickup, bars/meter changes, hand split, ≤2 voices, ties, tuplets, rests, spelling, MusicXML/PDF/MIDI | Symbolic event cases in tests; `sscribe notate`; `reengrave_score` | AC-02, AC-06, AC-10, AC-11(partial) | 47 engine tests; XML/PDF/MIDI checks; OSMD/Verovio render | Keep event JSON as source; re-run from events with previous settings |
| **S-3 Backend + review UI (delivered)** | Upload API, job stages, cancel/retry/delete, re-engrave, exports, transport, note editor, settings, details | Demo job; `backend/tests/test_api.py`; built frontend at 127.0.0.1:8000 | AC-04, AC-07, AC-08, AC-12(code only), AC-13(NOT RUN), AC-14; M-05, M-06, M-09 | 3 backend tests; browser session log (`VALIDATION.md` §4) | Job dirs are derived; delete/reset `data/jobs/<id>`; restart backend |
| **S-4 Real-recording validation (next; research task)** | Real solo-piano recordings vs trusted references; Basic Pitch (ByteDance if unblocked); M-01/M-02/M-03 on real data; decision on scope/offset | New `engine/fixtures/real/*` with `.truth.json`; existing benchmark script | Report exists with per-file P/R/F1 + timing; decision recorded; if targets miss, scope narrowed before any production claim | Re-run benchmark script; inspect raw values and slices | Do not alter app behaviour from this slice; documentation/scope only |
| **S-5 Offset improvement trial (conditional)** | Bounded offset-refinement experiment on synthetic+real set | Same benchmark harness; feature flag in config | Kill criterion: onset F1 drop >1 pt or offset F1 gain <5 pts → reject | Same-oracle evaluation before/after | Feature flag; revert to existing backend code path |
| **S-6 Later (not authorized now)** | Mixed-song stems milestone | Labelled real mixes; Demucs; stem-aware UI | Separate brief; compare separated vs original mix per source prompt | New benchmark protocol | Separate milestone |

### Prompt for the next slice (S-4)

> Run the **real-recording validation** slice for ScoreScribe. Do not change product behaviour except docs/scope labels. Inputs: at least 3 licensed real solo-piano recordings with trusted note onset/offset references (hand-verified or aligned MIDI/score with release times), stored under `engine/fixtures/real/` as `<id>.wav` + `<id>.truth.json` with the same truth schema as `engine/fixtures/eval/*.truth.json`; keep them out of version control if their licence forbids redistribution. Use the existing tolerances (±50 ms onset; ±50 ms or 20% offset), config `onset_threshold=0.6`, `frame_threshold=0.75`, grid 16, `min_confidence=0.35`. Run Basic Pitch via the existing benchmark protocol and record M-01, M-02, M-03 (and M-07) per recording. If the ByteDance checkpoint can be obtained (official source or `SC_PIANO_CHECKPOINT`), run it under the identical protocol; never copy vendor numbers. Verify: `engine/fixtures/real_report.json` exists, IDs reconcile with truth files, those tests still pass, and the report lists per-file raw counts and misses. Stop condition: if real pitch+onset F1 < 0.70 on most recordings or offset F1 < 0.55, label the app "controlled-fixture / clean-signal only" in README and UI and do not claim production readiness; do not tune thresholds on the real evaluation set. Rollback: delete `engine/fixtures/real_report.json` and revert doc edits; no runtime data touched.

### Readiness

**G0–G4 are satisfied for the controlled-fixture slice; that slice is built and verified to the extent recorded in `VALIDATION.md`.** For real-world claims the status is **RESEARCH_ONLY**, blocked on real solo-piano reference recordings and on the missed offset target; ByteDance comparison is blocked by the checkpoint failure. Readiness is not production deployment, certification or user authorization.
