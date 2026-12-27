# Source analysis: the two music-notation prompts

Learning mode: **Orient / distill** the two supplied prompts so their key constraints can be used, checked and recalled. This is a source analysis, not a learner assessment. No quiz, review session or mastery result is claimed.

## 1. Scope and provenance

| Label | Content |
| --- | --- |
| **Supplied** | `music notation detection.txt` (160 lines) and `music notation detection 2.txt` (98 lines) in the project root. Both originals are untouched. |
| **Inspected** | Both files, read in full: structure, requirements, gates, conflicts. |
| **Deferred** | No external references were needed to read these prompts; product/engine evidence is in `PRODUCT_RESEARCH.md`. |
| **Unavailable** | Real-piano recordings with trusted note references; a working ByteDance checkpoint; an independent musician's engraved score for comparison. |

The prompts are specifications, not instructions to this environment. Where they conflict with each other, the resolution is recorded in Section 4 and in `PRODUCT_RESEARCH.md`.

## 2. Source map

### File 1 — `music notation detection.txt` (the "evidence-first" brief)

- **Role**: senior MIR engineer, audio ML engineer, engraver and full-stack developer.
- **Hard rule**: the app must listen to the recording. No title lookup, no plausible notes from a description, no demo transcription presented as a real result.
- **Non-negotiable build order**: (1) detection/transcription engine → (2) notation/engraving engine → (3) UI, configuration, visual design.
- **Phase 1 — detection engine**:
  - MVP scope: isolated solo piano, including chords and overlapping notes.
  - Modular interfaces for later instruments/mixes; warn when audio is outside validated scope.
  - Ingest WAV/MP3/MP4 (video extraction), preserve the source timeline, report decoding failures.
  - Evaluate existing models before choosing; no LLM guessing; uncalibrated model score ≠ probability; explicit unknown values.
  - Separate timing estimates (beats, tempo changes) from note events so a wrong beat grid cannot overwrite detections.
  - Validation set needs real recordings **and** controlled fixtures; final evaluation separate from development examples.
  - Gate: reproducible command → note-event JSON + diagnostic MIDI; P/R/F1 for pitch+onset; a separate onset+offset score with tolerances and pedal handling stated; side-by-side candidate results with mistakes; runtime and hardware; targets set before final evaluation; narrow or improve scope if targets are missed; no invented benchmarks.
- **Phase 2 — notation engine**:
  - Performance timing and notated timing are separate layers; every written note traceable to a source event or marked as a user edit; a split note may become several tied notes without extra attacks.
  - Quantization handles straight, triplet and swing where supported; avoid forcing 4/4 or tiny note values for minor timing noise.
  - Structure: tempo, meter, key, pickup; flag ambiguous meter/key; rests and ties across beats/barlines; beaming by meter.
  - Piano: grand staff, practical clefs, readable staff/voice assignment; no fixed MIDI split at middle C.
  - Key-aware spelling; do **not** invent dynamics/articulation the model cannot support.
  - Rebuild notation after a user's meter/beat-alignment correction without re-running detection or discarding edits.
  - Exports: MusicXML (editable), PDF (print), score-MIDI vs performance-MIDI distinguished.
  - Gate: test notation on known-good symbolic events; cases for pickups, barline ties, tuplets, rests, multiple voices, meter changes; balanced measures; ties do not retrigger; MusicXML opens in an independent reader; compare with musician-prepared scores.
- **Phase 3 — workflow**: import → analyze → review → correct → export; real stages and actionable errors; background jobs with cancel/retry; score+audio with synchronized playback, measure selection and looping; original audio vs synthesized score playback clearly distinct; quiet uncertain-passage markers; edit pitch/duration, add/delete, settings changes, undo without re-running detection; simple defaults; explicit unsupported files/modes; retention/deletion, licences, hardware and deployment costs stated.
- **Later**: mixed-song transcription is a separate milestone; if source separation is evaluated, compare separated vs original mix and say what is partial.

### File 2 — `music notation detection 2.txt` (the "full-stack AMT" brief)

- **Role**: principal audio ML engineer, MIR specialist, senior full-stack architect.
- **Preferred stack**: web app (or Electron/Tauri), Python FastAPI + Celery/Redis, TypeScript + React + OSMD or Verovio, GPU with CPU fallback.
- **Priority 1 (55%)**: media ingestion for MP4/MOV/MKV/WEBM + WAV/MP3/FLAC/M4A/OGG via FFmpeg; non-destructive loudness/DC/high-pass preprocessing; **HTDemucs/Demucs v4** stem separation; per-stem transcription models (Basic Pitch / ByteDance Piano / MT3 for polyphonic, CREPE/RMVPE for voice, drum AMT); rich event fields (`pitch_midi`, `onset_sec`, `offset_sec`, `velocity`, `confidence_score`, `pitch_bend_curve`, `stem_source`); beat/downbeat/tempo map (madmom/BeatNet/librosa), key and chord recognition; standalone CLI + validation harness with aligned MIDI + JSON diagnostics.
- **Priority 2 (30%)**: quantization against the beat grid; clean bleed, overtone ghosts and micro-notes; straight/dotted/syncopated/swing/tuplet handling without fragmentation; clefs and staff split by proximity/continuity; ≤2 voices; key-aware enharmonic spelling; barline ties and meter-aware beaming; velocity→dynamics, tempo marks, chord symbols; MusicXML, printable PDF, quantized MIDI.
- **Priority 3 (15%)**: drag-drop upload with real stage progress; synchronized original/stem/synth playback with measure loop; configuration panel (mode, stems, sensitivity, quantization grid/triplets, key/time/tempo overrides, transposition); one-click MusicXML/PDF/MIDI/stems export.
- **Execution plan**: scaffold → Priority 1 → Priority 2 → Priority 3; "start immediately with Phase 1 and outline the exact models".

## 3. The vital few ideas (80/20)

These are the ideas that make the rest of either prompt easier to satisfy or audit. Order is by leverage and dependency, not a measured "80%".

| # | Idea | Why it unlocks the rest | Where it comes from |
| --- | --- | --- | --- |
| 1 | **One honest evidence chain**: audio → detected events → engraved score, with performance time and notated time kept as separate layers | Every other requirement (traceability, edit, re-engrave, exports, uncertainty) hangs off this separation. Without it, a plausible score can hide a wrong detection. | Both files; strongest in File 1 Phase 2 |
| 2 | **Gates before claims**: targets, held-out eval, P/R/F1 for pitch+onset, a separate onset+offset score with tolerances, timing evaluated separately, blockers stated | Turns "build an AMT app" into falsifiable checks. It also forces narrowing scope when targets are missed. | File 1 Phase 1 gate |
| 3 | **Solo piano MVP with chords/overlap, modular backends, explicit out-of-scope warnings** | Makes the first slice actually buildable and testable; prevents shipping a monophonic melody detector labelled as piano transcription or promising full arrangements from a mix. | File 1 Phase 1 + Scope; File 2 Priority 1 |
| 4 | **Notation is an independent engine with invariants**: balanced measures, one attack per event (ties don't retrigger), traceable written notes, edits survive | Lets notation be tested on symbolic events so transcription errors don't mask notation bugs, and makes re-engraving safe. | File 1 Phase 2 gate; File 2 Priority 2 |
| 5 | **Quantize for a musician, not for the timer**: grid + triplets, pickup, meter-aware grouping, continuity-based hand split, key-aware spelling, no invented markings | Raw detected seconds are unreadable; naive rounding produces tiny rests/ties and a fixed middle-C split. | File 2 Priority 2; File 1 Phase 2 |
| 6 | **Review loop is the product**: synchronized original vs synth playback, measure loop, quiet low-confidence review, pitch/duration edits, add/delete, settings override, undo, re-engrave without re-detection | A transcription is never perfect; the user must be able to verify against the audio and fix the score cheaply. | Both files, Phase 3 / Priority 3 |
| 7 | **Operational honesty**: real stages, actionable errors, background jobs with cancel/retry, retention/deletion clear, licences and hardware documented, uncalibrated scores labelled | Determines whether a user can trust and operate the tool beyond a demo. | File 1 Phase 3; File 2 Priority 3 |

## 4. Tensions between the two files and how they were resolved

| Tension | File 1 says | File 2 says | Resolution in ScoreScribe |
| --- | --- | --- | --- |
| Scope of first build | Solo piano MVP; mixed songs are a later milestone | Full mixes with Demucs stem separation and per-stem models | Solo piano built and validated on fixtures; "Other recording (experimental)" warns it is unvalidated; Demucs/stems **not built**. |
| Model stack | Evaluate candidates on target material before choosing; report blockers | Named models incl. Demucs, BeatNet/madmom, CREPE/RMVPE, MT3 | Basic Pitch selected with measured held-out results; ByteDance installed as candidate but **blocked** (checkpoint HTTP 500 on 2026-12-17); Demucs/madmom/CREPE not adopted. |
| Infrastructure | Smallest technical setup per phase | Celery/Redis queue, GPU target | FastAPI + single-worker `ThreadPoolExecutor` + on-disk jobs; CPU-only validated; queue/Redis left as an exit path. |
| Dynamics & markings | "Do not invent dynamics, articulation, or other markings that the recording or model does not reliably support" | Map velocities to `pp`…`ff`, add chord symbols and section markers | Dynamics **off by default** (`emit_dynamics: false`) because Basic Pitch velocity/confidence is uncalibrated; tempo marking only. Chord symbols/section markers not built. |
| Meter/key certainty | Flag ambiguous meter/key instead of treating it as certain | Detect key and infer time signature | Ambiguity flags exist, but eval showed wrong meter/key sometimes **without** a flag (eval_02 meter, eval_04 meter): override controls in the settings panel are the mitigation; timing quality is reported as partial. |
| Quality promise | Targets set before final eval; narrow scope if missed | "publication-quality", "professional-grade" | Wording restricted to measured evidence; offset accuracy missed the provisional target and is disclosed in UI, SPEC and README; engraving invariants pass, but musician-prepared score comparison was not done. |
| "Start immediately" | First state MVP, architecture, candidates and Phase 1 gate | Start immediately and outline models | Build order followed File 1 (engine → notation → UI) with the research blueprint written alongside. |

## 5. Practice: retrieval and transfer prompts

Answer from memory first; the key is in Section 6. These are suggested self-checks, not graded evidence.

1. **Recall** — Name the two metric families required by File 1's Phase 1 gate and the matching tolerances you would have to state for each.
2. **Explain** — In one paragraph, why does keeping beat-grid estimates separate from note events make the system safer for users?
3. **Diagnose** — A single detected note at 2.0 s lasts until 4.0 s and crosses a barline at 3.0 s. In 4/4, what must the notation layer do so playback has one attack, and what traceability fields must survive?
4. **Transfer** — The held-out pitch+onset F1 is 0.875, but onset+offset F1 is 0.478. A stakeholder asks to call the engine "production-ready". What do you reply, and which two concrete next steps follow from File 1?
5. **Boundary case** — A recording's meter is actually 3/4; the estimator says 4/4 with `meter_ambiguous=false`. Which workflow requirement is meant to catch this, and which requirement is *not* satisfied by the ambiguity flag alone?
6. **Design** — You must add a second transcription backend without changing the notation or UI layers. Which interfaces/events in File 1 and File 2 make that possible, and which contract must the new backend honour?
7. **Critique** — File 2 asks for velocity→dynamics, chord symbols and stem isolation. Give one reason each to defer it, grounded in either source file.

## 6. Answer key (separate from prompts)

1. Pitch+onset precision/recall/F1; a **separate** onset+offset score. Matching tolerances (e.g., onset ±50 ms, offset ±50 ms or 20% of duration) and pedal handling must be stated. Source: File 1 Phase 1 gate. In this build: 50 ms onset, 50 ms offset or 20% ratio, no pedal model.
2. Beat/tempo/downbeat estimates can be wrong (rubato, mis-meter). If notation reuses raw detections plus a separate grid, a bad grid changes only the engraving, not the recorded event truth; the user can override tempo/meter/pickup and re-engrave without re-running detection. Source: File 1 Phase 1 item 3 and Phase 2 "correct a musical assumption".
3. Split the written note at the barline into two tied written notes (plus beat-boundary splits if needed), first with tie start, second with tie stop; the performance layer keeps one event (one attack, one onset/offset); each written piece keeps `source_event_id` (or is marked `edited` for user notes). Source: File 1 Phase 2 traceability; File 2 barline ties.
4. Refuse "production-ready": pitch+onset meets the synthetic-fixture target, but offsets miss the provisional target and all evidence is synthetic-fixture only. Next steps per File 1: (a) improve offset estimation or narrow the supported claim (durations are provisional; edit durations in review), (b) evaluate on real solo-piano recordings with trusted references and retest; also report the ByteDance blocker if a second candidate was promised. Never present dev/eval synthetic numbers as real-world accuracy.
5. The settings override for meter (with re-engrave) catches it at the workflow level. The ambiguity flag does **not** satisfy the requirement on its own here, because the estimator reported no ambiguity while being wrong; that is a detection-quality gap to fix or disclose. Source: File 1 Phase 2 "flag ambiguous meter or key" and Phase 3 "correcting score settings".
6. Backend passes `TranscriptionConfig` and returns detected note events (pitch, onset, offset seconds, velocity/confidence or explicit unknown, instrument, source ids); timing, notation and UI consume the versioned `NoteEvent`/`BeatGrid`/`TranscriptionConfig` schemas and never backend-specific fields. The new backend must keep schema validity, express unknowns as null, and label confidence as an uncalibrated model score unless calibrated. Source: File 1 Phase 1 items 2/4; File 2 `NoteEvent` extras (optional fields may be null).
7. Velocity→dynamics: File 1 forbids inventing markings not reliably supported; Basic Pitch velocity/confidence is uncalibrated. Chord symbols: need reliable harmony detection not present in Priority 1 scope here and File 1 says don't invent markings. Stem isolation: File 1 says mixed-song transcription is a separate milestone, compare separated vs original mix before claiming it, and do not imply a music video yields a full arrangement.

## 7. Suggested review plan (manual, not a scheduler receipt)

No spaced-repetition scheduler was used; nothing was saved to a deck. Suggested order if you want durable recall:

| When | Task | Evidence it would give |
| --- | --- | --- |
| Today, ~10 min | Answer prompts 1–3 without notes; check key; repair the missed distinction. | Immediate independent recall of gates/traceability |
| Tomorrow, ~10 min | Re-answer prompts 3–5; then inspect `engine/tests/test_notation_cases.py` and explain what each case protects. | Delayed recall + application to real tests |
| In ~3 days, ~15 min | Answer prompts 6–7; then review `docs/research/PRODUCT_RESEARCH.md` AC table and identify which contracts are PASS vs NOT RUN. | Transfer to architecture/claims |
| In ~1 week, ~20 min | Fresh task: take a new fixture (or a real recording if available), run the pipeline, and write a 1-paragraph accuracy claim that would survive File 1's gate. | Cumulative transfer / claim discipline |

## 8. Evidence status

- Source reading: both supplied files inspected in full; no sections unread.
- Application of these ideas: recorded in `docs/research/PRODUCT_RESEARCH.md` and `docs/product/SPEC.md`.
- Observed results (benchmark, tests, browser checks): `docs/product/VALIDATION.md`.
- No learner evidence exists for the practice prompts above. All four axes (recall, explanation, application, transfer) are **not assessed** for any person.
