# ScoreScribe — Notation-Application Architecture Gap Analysis (Two Supplied Reports)

**Report date:** 2026-12-18 · **Baseline:** ScoreScribe with Score Studio (`score_doc.json` 1.0.0, sc-engine Studio pass, desktop 0.3.0 UI not rebuilt) · **Sources:** `Music_Notation_Application_Research_Report.pdf` (3 pp., 18 Dec 2026) and `music.html` (351 lines, Dec 2026) · **Decision:** which recommendations from these two reports to integrate into the next 1–2 releases · **Evidence mode:** local source inspection + direct code inspection + recorded local test/browser results; rival claims are **documented only** · **Companion distillation:** `docs/research/NOTATION_REPORTS_DISTILLATION.md` · **Prior, separate analysis:** `gap-analysis-2026-12-18.md` (transcription-rival set; not superseded)

---

## 1. Executive Summary

**Threat level: LOW for market displacement, HIGH for correctness and data-safety contracts.** The supplied reports describe a *greenfield browser-first notation editor*. ScoreScribe already implements most of their P0 architecture: a versioned canonical score with stable IDs, atomic validated operations, a replaceable OSMD/VexFlow renderer with ID-based hit mapping, a score-time → seconds playback timeline, eight templates, MusicXML/MIDI/PDF/`score_doc` exports, keyboard-first entry and undo/redo (E02–E08, E11, E12). The reports therefore do **not** reveal a missing editor; they reveal specific *contract violations* in an editor that already exists.

**Three findings dominate:**
1. **Written vs sounding pitch is absent.** `INSTRUMENTS` has no transposition field, `build_timeline` uses `note["pitch"]` directly, and `score_xml.py` emits clefs but no `<transpose>` (E09, E06, E22). The PDF calls out the exact failure: "A B-flat clarinet written C should sound B-flat regardless of the displayed layout" (E01). Any ensemble template containing a transposing instrument produces wrong playback and wrong interchange.
2. **Unsupported interchange data can be lost silently.** `importing.py` collects `all_warnings`, but `read_score()` returns `"warnings": []` and MusicXML import flattens multi-part files to one piano part (E10, E23, E20). PDF §6 names "silent data loss" a release blocker and PDF §2 requires warning "by measure rather than silently dropping it" (E01). This is a **Lane A gate**, not a backlog item.
3. **The learning/rehearsal loop is only half-built.** Transport has rate, loop, metronome and count-in (E24), but there is no dedicated Stop, no Practice/challenge/retrieval surface in the Studio's five tabs, and no `challenge` in the template contract (E14, E15, E16). Both reports treat retrieval, precise feedback, spacing and transfer as the mechanism that makes a student/teacher product work (E26, E27).

**Weighted scorecard (own app only; rivals withheld):** ScoreScribe **3.15/5.0** on the seven fixed pillars. Rival cells are `N/A` — the PDF states "This is a documentation-based comparison, not a hands-on performance ranking" (E01), so scoring MuseScore/Dorico/Sibelius on a 1–5 scale from these files would fabricate a ranking. **Coverage: 25% — Total withheld (Provisional)** for cross-product decisions: 7 of 28 scorecard cells are `observed` on our own build; the other 21 are `N/A`. Readiness verdict: **Not ready** on the interchange data-safety gate, **Unverified** on WCAG 2.2 AA, **Conditional** on import part flattening (§4.2).

**Top 3 upgrade priorities:** (1) written/sounding pitch + MusicXML `<transpose>` (G01/G06, Lane C highest correctness item); (2) surface per-measure import warnings through the score API (G02, Lane A, bypasses RICE); (3) close the rehearsal loop with Stop + practice/challenge retrieval (G03/G04/G05, Kano Performance/Attractive). Quick wins first: Stop (RICE 720), practice mode (200), warnings (gate), transposition (240).

**Strengths to protect (do not regress):** detected-note editing with honest `source`/`edited` provenance (S01), strict whole-document validation before normalization and rest-id stability (S02), deterministic timeline playback with repeats/tempo/dynamics (S03), eight templates with starter scores and fresh IDs (S04), local-first offline operation and REST/CLI automation (S05, S06). Lane A carries these as "preserve" with executable regression tests.

**What to do first:** close the silent-data-loss gate, run the accessibility walkthrough, then ship the low-effort rehearsal/correctness items; do **not** copy the PDF's "Defer scanned-score recognition, automated audio transcription" scope into this product (§7, AP1).

---

## 2. Scope & Methods

### 2.1 Decision, horizon, segment, platform

| Item | Value |
| :--- | :--- |
| Decision | Which capabilities and contracts from the two supplied reports should land in ScoreScribe's next 1–2 releases |
| Horizon | Current integration pass (this session) + one verification pass; no calendar commitment assumed |
| Segment | Inherited from the PDF executive recommendation: "students, teachers, and small-ensemble arrangers"; ScoreScribe's actual installed segment is single-user desktop musicians, so the fit is partial (ASSUMED) |
| Platform | Local web UI on 127.0.0.1 + Windows 11 Electron shell; CPU only; offline; browser renderer OSMD 3 / VexFlow |
| Unit of comparison | One complete workflow named in the PDF: "create a short score, correct it, hear the change, save and reopen it, and produce readable sheet music and editable exchange files" (E01) |
| Baseline | `score_doc.json` schema 1.0.0 Studio pass; engine 110 tests, backend 20 tests, frontend build clean, two Playwright browser smokes recorded in `docs/product/VALIDATION.md` §15 (E18, E19) |

### 2.2 Rival set and classification

| Rival | Class | Role in the two reports | Scored? |
| :--- | :--- | :--- | :--- |
| MuseScore Studio | Aspirational reference, direct substitute for the *authoring* job | "end-to-end benchmark"; complete edit-to-export pipeline, linked parts, MusicXML/MIDI exchange, sequencer/synth, GPL-3.0 source (E28) | `N/A` — documented only |
| Dorico Pro | Aspirational reference | Players/flows supply content, layouts determine appearance; reuse separation for full scores and parts; "Defer orchestral condensing until the target audience justifies it" (E29) | `N/A` — documented only |
| Sibelius | Aspirational reference | Fast entry and automatic placement; Magnetic Layout, Dynamic Parts (E30) | `N/A` — documented only |
| Flat | Aspirational reference / adjacent substitute | Simultaneous browser editing and comments; "Start with read-only sharing or snapshots if needed" (E31) | `N/A` — documented only, unscored |
| LilyPond, Finale | Import/method references | Text-driven engraving reproducibility; Finale as "import-testing source, not a greenfield dependency" (E28) | `N/A` — not in scored set |
| "Report blueprint" | Status quo alternative = the target architecture, not a product | The five engines, P0/P1/Defer, template contract, learning design, quality gates (E01, E26, E27) | Used as the criterion source, never as a scored competitor |
| ScoreScribe previous release (pre-Studio) | Own prior version | Benchmarking against your own prior version is a first-class comparison target (06 §4) | S01–S06 record the delta |

### 2.3 Matched core tasks (from the reports)

1. Create a short score from a template, correct rhythm/pitch, hear the change, save/reopen, print and export (PDF exec recommendation, §6 first milestone).
2. Edit the *written* notation produced by detection/import, preserving provenance (user's standing requirement; E11).
3. Transpose a part and listen from bar 9 after a meter change (PDF §1 common benchmark).
4. Exchange through MusicXML with schema validity *and* semantic fidelity, warning about unsupported constructs (PDF §2, §6).
5. Rehearse: loop a selection, change speed without transposition, mute/solo (PDF §4 P1).
6. Learn: retrieve a worked measure, get precise feedback, review after a delay, transfer to an unfamiliar score (PDF §5; HTML §5).

### 2.4 Method per question

| Question | Method | Evidence | Cannot establish |
| :--- | :--- | :--- | :--- |
| What the two reports actually say | Full local read: PDF extracted to markdown and read page 1–3; HTML read lines 1–351 | E01, E26, E27, `NOTATION_REPORTS_DISTILLATION.md` §1 | That the underlying external references are accurate (deferred) |
| What our app actually implements | Direct source inspection of engine, backend and frontend files; no speculation | E02–E16, E20–E25 | Runtime behavior beyond what the recorded tests/browser checks cover |
| Whether our app passes the reports' gates | Recorded engine/backend test results, frontend build, Playwright smokes | E18, E19, E20 | Field telemetry, real-user pilot, WCAG 2.2 AA conformance, audio audition |
| Relative quality of rival products | **Not attempted.** PDF says documentation-based comparison, not a performance ranking | E01 | Any rival 1–5 score, hence `N/A` cells |
| Demand for a gap | No telemetry, no interviews, no review corpus | — | Whether a copied feature improves a user outcome |

### 2.5 Availability, exclusions, assumptions

- Evidence-status vocabulary used: `verified`, `measured`, `observed`, `documented only`, `absent in tested scope`, `unknown`.
- Excluded: hands-on rival trials, account creation, purchases, live collaboration/condensing/VST work, renderer replacement (PDF §3 decision spike is a *method*, not a scored capability), MEI support.
- Assumptions (ASSUMED): the PDF's target segment applies to this product; RICE Reach values are ⚠️ estimates because there is no telemetry; report dates are as printed; "next 1–2 releases" means this integration pass plus verification.
- Independent review: **none**. Same author inspected sources, code and docs. High-risk rows (accessibility, data loss, licensing) did not get a second reviewer (a limitation, §11).

---

## 3. Evidence Log

| ID | Product / build (plan, role, region) | Date | Source type | Artifact / URL | Observation | Confidence | Contradictions / limits |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| E01 | `Music_Notation_Application_Research_Report.pdf` (3 pp.) | 2026-12-18 | documented only | Desktop PDF → `/tmp/pdf-read.J5yRxk/content.md` | Exec recommendation (browser-first editor, one complete workflow, "documentation-based comparison, not a hands-on performance ranking"); §1 rivals + common benchmark; §2 five engines incl. canonical score, written vs sounding pitch ("A B-flat clarinet written C should sound B-flat"), command engine with consistent undo and overwrite/shift/refuse semantics, engraving engine with ID→rendered-element mapping, playback engine (tempo map, audio clock, same timeline for cursor, "Specify seek, pause, stop, ties, repeats, and editing while playing"), storage/interchange ("Warn about unsupported data by measure rather than silently dropping it"); §3 VexFlow/Verovio/OSMD/alphaTab and 32-bar decision spike; §4 P0/P1/Defer, four templates, template contract (ID, schema version, instrument defs, starter score, layout presets, optional challenge, fresh object IDs, style independent of lineup); §5 learning design; §6 first milestone, ~25 fixtures, 4/5 users <10 min as proposed target, "Treat clipping, stuck notes, lost edits, and silent data loss as release blockers", risk controls | high | Documentation-based; external Source-notes links not opened this session; no measured rival data |
| E02 | ScoreScribe Studio (local build) | 2026-12-18 | observed | `engine/sc_engine/score_doc.py` | `score_doc.json` schema 1.0.0; `DIVISIONS = 48` rational quarter grid; `validate_score_doc_strict`, `normalize_score_doc`, `validate_score_doc`, `score_map_from_doc`, `export_score_doc`, `write_score_doc_midi`, `events_from_doc`, `build_timeline` present | high | Source inspection, not a live assertion of every branch |
| E03 | ScoreScribe Studio (local build) | 2026-12-18 | observed | `engine/sc_engine/score_ops.py` (op registry lines 949–975) | 25+ registered atomic operations incl. `add_note` (`chord: true`), `delete_note`, `set_duration`, `set_note`, `toggle_articulation`, `set_chord`, `add_dynamic`, `add_direction`, `set_chord_symbol`, `remove_mark`, `add_slur`, `remove_slur`, `set_repeat`, `set_tempo`, `remove_tempo`, `set_key`, `set_time_signature`, `add_measures`, `delete_measure`, `set_metadata`, `set_part`, `set_staff_clef`, `add_part`, `remove_part`, `transpose`; error prefix `Operation #N (...)` | high | Availability of an op does not prove all edge-case semantics (overwrite/shift/refuse) are specified |
| E04 | ScoreScribe Studio (local build) | 2026-12-18 | observed | `backend/app/jobs.py` · `backend/app/main.py` | `GET/PUT /api/jobs/{id}/score`, `POST /api/jobs/{id}/score/ops`, `GET /api/templates`, `POST /api/jobs/from-template`, `GET /api/jobs/{id}/files/{kind}`; `save_score` calls `validate_score_doc_strict(raw_doc)` before `normalize_score_doc` | high | Local API surface only |
| E05 | ScoreScribe Studio (local build) | 2026-12-18 | observed | `engine/sc_engine/score_ops.py` (`TEMPLATE_DEFS` lines 1198–1276) | 8 templates: `blank_piano`, `solo_melody`, `piano_sketch`, `satb_choir`, `string_quartet`, `rock_band`, `indian_melody`, `practice_scales`; each has id/name/category/description/meter/key/tempo/measures/parts/staves; `STARTERS` gives starter scores | high | Count matches README §"8 built-in templates" |
| E06 | ScoreScribe Studio (local build) | 2026-12-18 | observed | `engine/sc_engine/score_doc.py` (`INSTRUMENTS`, `build_timeline`) | 25 instrument definitions carry only `name`, `program`, `family`, `default_clef`; `clarinet` = `{"name": "Clarinet", "program": 71, "family": "woodwind", "default_clef": "treble"}`. `build_timeline` reads `pitch = int(note["pitch"])` and writes it directly into the event item — no written→sounding conversion | high | `absent in tested scope` for any transposition field |
| E07 | ScoreScribe Studio (local build) | 2026-12-18 | observed | `engine/sc_engine/score_doc.py` (`build_timeline`) | Timeline merges tied notes, applies dynamics/articulations to velocity and duration, unrolls repeats with pass numbers, handles tempo changes, and emits `onset_sec`, `offset_sec`, `duration`, `velocity`, `program`, `family`, `volume`, `muted`, `measure_index`, `pass`, `note_ids` | high | Audio timbres not auditioned (E20) |
| E08 | ScoreScribe Studio (local build) | 2026-12-18 | observed | `frontend/src/components/ScoreViewer.tsx` · `frontend/src/styles.css` | OSMD `GraphicSheet.MeasureList[mi][si].staffEntries[].graphicalVoiceEntries[].notes[]` hit mapping; pitch key `(src.halfTone ?? 0) + 12`; chord members targeted via `path.vf-notehead` + `vfnoteIndex`; `data-note-id` written on hit elements; selected-path highlight CSS | high | Renderer-specific; OSMD bundle behavior verified only via recorded browser smoke (E19) |
| E09 | ScoreScribe Studio (local build) | 2026-12-18 | observed | `engine/sc_engine/score_xml.py` | `_clef_xml` writes `<clef number>` with `<sign>`, `<line>`, optional `<clef-octave-change>`; grep for `transpose` found no transpose element or unsupported-feature warning mechanism | high | `absent in tested scope` |
| E10 | ScoreScribe Studio (local build) | 2026-12-18 | observed | `engine/sc_engine/importing.py` · `backend/app/jobs.py` | Importer builds `all_warnings = list(import_warnings) + list(build.warnings)` with one unsupported meter-change warning `f"Meter change at measure {measure_no} ({ratio or 'unknown'}) is not supported; kept {current}."` and exposes `notation_warnings`; `read_score()` returns `"warnings": []` | high | Studio score response does not carry the existing warnings |
| E11 | ScoreScribe Studio (local build) | 2026-12-18 | observed | `README.md` §Score Studio · `frontend/src/components/Workspace.tsx` | Detected/imported jobs derive `score_doc` from `score_map` on first `GET /score`; edits keep `source: "detected"` and set `edited: true`; `source_event_id` links back; undo/redo via document snapshots | high | Differentiator relative to the reports' greenfield editor brief |
| E12 | ScoreScribe Studio (local build) | 2026-12-18 | observed | `docs/research/NOTATION_SOFTWARE_RESEARCH.md` · `docs/product/SPEC.md` | Studio architecture covers ScoreDoc / operations / timeline / templates / score artifact contracts (S-18–S-22) and API rows; research dossier covers MuseScore, Dorico, Sibelius, Flat, Soundslice, LilyPond, StaffPad, NotePerformer, music21/OSMD/Verovio | high | Same-author docs |
| E13 | ScoreScribe Studio (local build) | 2026-12-18 | observed | `frontend/src/components/SettingsPanel.tsx` · `frontend/src/components/TemplateGallery.tsx` | Settings panel exists; gallery renders 8 cards in a `role="radiogroup"` grid with `role="radio"` cards, `.template-cat` category labels, and options for title/key/meter/tempo/measures. No `challenge` display, no layout presets, no schema version shown | high | `absent in tested scope` for challenge/layout presets |
| E14 | ScoreScribe Studio (local build) | 2026-12-18 | observed | `engine/sc_engine/score_ops.py` (`list_templates`, `template_doc`) | Gallery metadata: `id`, `name`, `category`, `description`, `meter`, `key`, `tempo`, `measures`, `instruments`, `part_count`, `staves`, `has_starter`. No `schema_version`, `challenge`, or `layout_presets` field; `template_doc` takes title/key/meter/tempo/measures overrides | high | Template contract from E01 only partially satisfied |
| E15 | ScoreScribe Studio (local build) | 2026-12-18 | observed | `frontend/src/components/StudioPanel.tsx` | `export type StudioTab = 'note' | 'marks' | 'measure' | 'parts' | 'score'` — five tabs; no Practice/challenge/retrieval tab | high | `absent in tested scope` |
| E16 | ScoreScribe Studio (local build) | 2026-12-18 | observed | `frontend/src/components/Transport.tsx` (lines 395–510, and grep) | `pause()`, `togglePlay()`, `onEnded()`, Play/Pause button with `aria-label`, seek range, Loop button. No dedicated Stop control | high | `absent in tested scope` for Stop |
| E17 | ScoreScribe Studio (local build) | 2026-12-18 | observed | `frontend/src/components/Workspace.tsx` (`handleStudioKey`) · `frontend/src/lib/score.ts` | Keyboard note input A–G, Shift+letter chord, digits 1–7 duration, `.` dotted, `R` repeat, `0` rest, `T` tie, Backspace/Delete, arrows, Shift+arrows octave, `N`/Esc toggle; global `keyHandlerRef` handler | high | Single-character shortcuts are global → WCAG 2.2 AA 2.1.4 concern (E33) |
| E18 | ScoreScribe Studio (local build) | 2026-12-18 | measured | `README.md` §Test commands · `docs/product/VALIDATION.md` §15 | `.venv/Scripts/python -m pytest engine/tests -q` → 110 passed; `backend/tests -q` → 20 passed; `tsc --noEmit && vite build` clean with only a chunk-size warning; coverage highlights list Studio model/ops/timeline/export/template/API tests | high | Test counts are recorded results, not re-run in this analysis pass |
| E19 | ScoreScribe Studio (local build) | 2026-12-18 | measured | `docs/product/VALIDATION.md` §15 · temporary `studio_verify.py`, `studio_detected.py`, `studio-shots` | Playwright smokes: `STUDIO SMOKE OK` and `DETECTED + RESPONSIVE OK`; template creation, note/rest/chord-member selection, inspector edits, keyboard entry, marks, playback advancing, undo/redo, add measure/part, metadata, exports, no failed score calls, no console errors; re-imported score with 17 detected notes and 2 rests keeps provenance after edit and undo; bottom-sheet at 900 and 420 px has no horizontal overflow | medium | Scripts live outside the repo; no committed browser test for the Studio (E20) |
| E20 | ScoreScribe Studio (local build) | 2026-12-18 | observed | `README.md` §Known limitations 7 and 11 · `docs/product/VALIDATION.md` §15 | No drag editing, no engraving/layout controls, chord-member targets are notehead paths, Studio undo history is in-memory (40 snapshots) and lost on reload, no committed browser test, audio not auditioned, synth timbres are per-family approximations, "MusicXML import flattens multi-part files to one piano part, so a two-part export does not round-trip as two parts", desktop 0.3.0 installer not rebuilt after the Studio pass | high | Self-reported by the same author |
| E21 | ScoreScribe Studio (local build) | 2026-12-18 | observed | `README.md` §API summary · `backend/app/main.py` | Allowlisted artifacts: `score_doc`, `musicxml`, `pdf`, `score_midi`, `performance_midi`, `note_events`, `score_map`, `beat_grid`, `timing_csv`, `report`; media Range support 206; `sscribe` CLI | high | Local-only API, no auth/TLS by design |
| E22 | ScoreScribe Studio (local build) | 2026-12-18 | observed | `engine/sc_engine/score_xml.py` · `engine/tests/test_score_doc.py` | MusicXML 4.0 partwise writer with clefs, `<kind text="maj7">major-seventh</kind>` chord symbols, and tests including strict validation before normalization, rest-id stability, MusicXML writer, score MIDI, remove-tempo op | high | No `<transpose>` (E09), no schema-validation step or two-external-editor fidelity check found (E01 §6 requirement) |
| E23 | ScoreScribe Studio (local build) | 2026-12-18 | observed | `backend/app/main.py` (`GET /api/templates`) | Templates endpoint returns the instrument catalogue with `id`, `name`, `family`, `program`, `default_clef` — no transposition metadata and no challenge contract | high | `absent in tested scope` |
| E24 | ScoreScribe Studio (local build) | 2026-12-18 | observed | `frontend/src/components/Transport.tsx` | `rate` state with "Keep the original recording at its natural pitch while changing practice speed", `loopRange`/`loopEnabled`, `metronome`, `countIn`, `sourceMode` original/synth, `setRate`, `seek`, `pause`, `stopClicks` for metronome clicks only | high | Rehearsal primitives exist; no product-level learning loop (E15) |
| E25 | `music.html` (351 lines) | 2026-12-18 | documented only | Desktop HTML, read lines 1–351 | §1 landscape + 6-row app table ("Finale is discontinued, making MusicXML migration and modern playback essential considerations"); §2 SMuFL/VexFlow/Verovio, semantic model vs visual frames, expression maps/articulation curves, ASCII architecture Input Layer → Semantic AST → Layout & Engraving / Playback Scheduler; §3 four principles (single source of truth, keyboard-first ergonomics, part/score synchronization, graceful degradation on import); §4 four template archetypes; §5 four super-learning techniques (deconstruct/isolate, 80/20 loop practice, audio-visual coupling, spaced retrieval & constraints); footer "Verify library versions & licensing before production" | high | No data tables, sample sizes, measurements, or source links |
| E26 | `Music_Notation_Application_Research_Report.pdf` §4–5 | 2026-12-18 | documented only | PDF page 2–3 | P0 Write and correct / P0 Hear and publish / P1 Rehearse and arrange / Defer list; learning design retrieve, precise feedback, space practice, measure transfer; Dunlosky et al. 2013 cited for stronger general evidence for practice testing and distributed practice than interleaving, "does not validate any specific notation tutorial or schedule"; "The 80/20 principle is a prioritization hypothesis, not a measured usage statistic" | high | Proposed targets, not measured outcomes |
| E27 | `Music_Notation_Application_Research_Report.pdf` §6 | 2026-12-18 | documented only | PDF page 3 | First milestone (8-bar piano: edit, hear, undo, save/reopen, print/export without changing the music); ~25-fixture regression corpus (pickups, multiple voices, ties across barlines, transposing instruments, layout stress); validate with two external editors comparing pitch/onset/duration/voice; pilot "As proposed initial targets, have four of five first-time users complete the short assignment in under ten minutes"; release blockers clipping, stuck notes, lost edits, silent data loss; risk controls incl. versioned inventory of code, fonts, samples, fixture licences | high | No evidence any product meets these; no fixture corpus provided |
| E28 | PDF §1, §3 (rival claims) | 2026-12-18 | documented only | PDF page 1–2 | MuseScore Studio: free desktop, GPL-3.0 source, linked parts, MusicXML/MIDI, integrated sequencer/synth, separately installed MuseSounds; Dorico Pro: players/flows vs layouts, defer condensing; Sibelius: Magnetic Layout, Dynamic Parts; Flat: simultaneous browser editing and comments; LilyPond: text-driven reproducibility; Finale discontinued → import-testing source, "do not imply native-file compatibility"; VexFlow MIT, alphaTab MPL-2.0, Verovio LGPL obligations to review | medium | Vendor/documentation claims relayed by the PDF; not independently checked here |
| E29 | PDF §1 (Dorico) | 2026-12-18 | documented only | PDF page 1 | "Players and flows (musical sections such as movements or cues) supply content; layouts determine which content appears and how it is formatted. Reuse this separation for full scores and parts." | medium | Documented only |
| E30 | PDF §1 (Sibelius) | 2026-12-18 | documented only | PDF page 1 | Magnetic Layout adjusts placement to avoid collisions; Dynamic Parts synchronize musical edits between score and parts; benchmark how often a writer stops to fix placement manually | medium | Documented only; no click-count measurements |
| E31 | PDF §1 (Flat) | 2026-12-18 | documented only | PDF page 1 | Supports simultaneous browser-based editing and comments; "Start with read-only sharing or snapshots if needed; add co-editing only when demand and conflict rules are clear" | medium | Documented only; demand `unknown` |
| E32 | PDF §3 (decision spike) | 2026-12-18 | documented only | PDF page 2 | 32-bar piano fixture with multiple voices, cross-bar tie, dynamics or lyrics, system break; measure selection accuracy, edit redraw, cursor mapping, print clipping, supported notation, licensing overhead on target devices | medium | A method, not a rival capability; not executed here |
| E33 | WCAG 2.2 AA criteria (method reference) | 2026-12-08 | documented only | `references/04-scoring.md` in the gap-analysis skill | 2.1.4 Character Key Shortcuts (A): single-character shortcuts must be disableable, remappable, or focus-only; also 1.4.3, 1.4.11, 1.4.10, 2.1.1, 2.1.2, 2.4.3, 2.4.7, 2.4.11, 2.5.7, 2.5.8, 3.2.6, 3.3.7, 3.3.8 | high | A checklist, not a conformance result; no accessibility walkthrough was run for ScoreScribe |
| E34 | ScoreScribe Studio (local build) | 2026-12-18 | observed | `frontend/src/styles.css` · `docs/product/VALIDATION.md` §15 | Bottom-sheet Studio layout at ≤1000 px, docked right panel above; contrast rules, 44 px targets and reduced-motion rules exist from earlier pianist-view work; responsive checks recorded at 900 and 420 px | medium | Responsive DOM checks ≠ keyboard-only or screen-reader pass (E33) |
| E35 | Performance data availability | 2026-12-18 | unknown | No telemetry, no field traces, no lab traces for the Studio pass | Field (p75 LCP/INP/CLS) `unknown`; lab startup/FPS/RAM for the desktop shell `unknown`; prior engine runtime 0.185× realtime applies to transcription, **not** to Studio edit redraw | high | No data; deliberate `unknown`, not a zero score |

---

## 4. Weighted 7-Pillar Scorecard

Scale 1–5 (5 benchmark, 4 strong, 3 parity, 2 friction-heavy, 1 missing/broken, `N/A` unverified — never silently scored). `Gap Delta` = our score − best rival's score; rivals are `N/A` so the delta is `unknown`.

| Pillar | Weight | Our App | MuseScore Studio | Dorico Pro | Sibelius | Gap Delta | Primary Evidence |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| Core Functional Parity | 20% | 3/5 (observed) | N/A | N/A | N/A | unknown | E02, E03, E05, E07, E09, E10, E22 |
| Cutting-Edge & Differentiators | 15% | 4/5 (observed) | N/A | N/A | N/A | unknown | E11, E12, E21 |
| Tools, Toolbars & Ergonomics | 15% | 3/5 (observed) | N/A | N/A | N/A | unknown | E03, E16, E17, E24 |
| Settings & Configuration | 10% | 3/5 (observed) | N/A | N/A | N/A | unknown | E13, E14, E23 |
| UI/UX & Accessibility | 15% | 3/5 (observed) | N/A | N/A | N/A | unknown | E15, E19, E33, E34 |
| Performance & Reliability | 15% | 3/5 (observed) | N/A | N/A | N/A | unknown | E18, E19, E20, E27, E35 |
| Ecosystem & Extensibility | 10% | 3/5 (observed) | N/A | N/A | N/A | unknown | E09, E10, E20, E21, E22 |
| **Weighted Total** | **100%** | **3.15/5.0** | **N/A** | **N/A** | **N/A** | **unknown** | weighted sum of the 7 observed cells |

**Coverage: 25% — Total withheld (Provisional).** 7/28 scorecard cells are `observed` on the local build; 21 rival cells are `N/A` because the PDF disclaims hands-on ranking (E01). Under the coverage gate, this report is **Provisional** and the weighted total is **withheld from cross-product decision use**; the 3.15 figure is a diagnostic of our own build only. Validator citation coverage is 7/7 pillars (every evidence cell carries E-IDs and status markers) — citation coverage is not the same as direct-evidence coverage.

### 4.1 Why each own-app cell was scored

| Pillar | Score | Reason (evidence) |
| :--- | :---: | :--- |
| Core Functional Parity | 3/5 | P0 write/correct and hear/publish are substantially present (E02, E03, E05, E07, E22), but written/sounding pitch (E06), per-measure warnings (E10), Stop (E16), linked parts/layout overrides (E20) and two-editor interchange validation (E27) are missing |
| Cutting-Edge & Differentiators | 4/5 | Editing *detected written notation* with honest provenance, atomic ops, strict PUT, rest-id stability, deterministic score-timeline synth, local-first offline model (E11, E12, E21) — genuinely beyond the greenfield brief |
| Tools, Toolbars & Ergonomics | 3/5 | 25+ ops and keyboard-first Studio entry (E03, E17), rate/loop/metronome/count-in (E24); no Stop (E16), no copy/paste, no drag, no command palette, no practice surface (E15, E20) |
| Settings & Configuration | 3/5 | Settings panel and five template overrides (E13, E14); no schema-version/challenge/layout-preset contract (E14, E23), no exposed document-style independence |
| UI/UX & Accessibility | 3/5 | Responsive bottom sheet documented at 900/420 px, keyboard entry, existing contrast/target/reduced-motion rules (E19, E34); no WCAG 2.2 AA walkthrough, single-character shortcuts are global (E17, E33), no onboarding pilot (E27) |
| Performance & Reliability | 3/5 | 110 + 20 tests, clean build, two browser smokes, strict validation and rest-id fix (E18, E19); no committed Studio browser test, no ~25-fixture corpus, no stuck-note/clipping gate, no field or lab telemetry (E20, E27, E35) |
| Ecosystem & Extensibility | 10% → 3/5 | 10 artifact kinds, REST API, CLI, `score_doc` as an editable artifact (E21); no `<transpose>` (E09), warnings not surfaced (E10), multipart import flattening (E20), no MEI |

### 4.2 Readiness gate verdict (reported separately from scores; a failed gate is a finding, not a deduction)

| Gate | Verdict | Reason | Who decides |
| :--- | :--- | :--- | :--- |
| Interchange data safety | **Not ready** | Confirmed silent data-loss risk: `read_score()` returns empty warnings while the importer has warnings and flattens multipart MusicXML (E10, E20, E27) | Product + engineering |
| Accessibility obligation | **Unverified** | Essential keyboard-only / screen-reader / 2.1.4 criteria remain `unknown` (E17, E33, E34) | QA + design |
| Critical workflow regression | **Conditional** | Material defects (no Stop, no drag, in-memory undo), but the core edit→hear→save→export loop passed browser smoke (E16, E19, E20) | Engineering |
| Strengths to protect | Preserve | S01–S06 must keep executable regression tests (§6.2) | Engineering |

**Lane A release gates bypass RICE entirely**, regardless of reach (see §9.1).

---

## 5. Side-by-Side Deep Comparison

Rival columns are `documented only` from the PDF/HTML; "Our App" is `observed`/`measured`. No click counts or timings were measured for rivals, so those columns say `unknown`, not `0`.

### 5.1 Features

| Capability | Our App (observed) | MuseScore Studio (documented only) | Dorico Pro (documented only) | Sibelius (documented only) | Report blueprint requirement |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Canonical versioned score | `score_doc.json` 1.0.0, stable IDs, 48 divisions (E02) | GPL-3.0 source, full authoring pipeline (E28) | Players/flows vs layouts (E29) | Magnetic Layout / Dynamic Parts (E30) | Versioned model, stable IDs, exact musical time (E01) |
| Written vs sounding pitch | **Absent** (E06) | unknown | unknown | unknown | B♭ clarinet written C sounds B♭ (E01) |
| Explicit validated edit transactions | 25+ atomic ops, strict PUT before normalization (E03, E04) | Full edit-to-export pipeline (E28) | unknown | "Fast entry" (E25) | Insert/duration/transpose/meter/paste as validated transactions with consistent undo (E01) |
| Renderer + ID hit mapping | OSMD/VexFlow, notehead-path hits (E08) | unknown | unknown | unknown | Map rendered elements back to stable IDs (E01) |
| Playback from tempo map | `build_timeline` with repeats/tempo/dynamics (E07) | Sequencer + synth, MuseSounds separately installed (E28) | DAW-style Play mode (E25) | Documented expressive interpretation (E01) | Same timeline for cursor; specify seek/pause/stop/ties/repeats/editing while playing (E01) |
| MusicXML / MIDI / PDF / native | 10 artifacts incl. `score_doc`, `musicxml`, `pdf`, `score_midi` (E21, E22) | MusicXML + MIDI exchange (E28) | unknown | unknown | Versioned native doc for reopening/recovery; schema validation + semantic fidelity separately (E01) |
| Linked parts / part layouts | **Absent**; multipart import flattens (E20) | Linked parts (E28) | Layouts determine which content appears (E29) | Dynamic Parts (E30) | P1 linked parts; small-ensemble template with individual part layouts (E01) |
| Editable exchange warnings | Importer has `notation_warnings`; score API returns `[]` (E10) | unknown | unknown | unknown | Warn about unsupported data **by measure** (E01); graceful degradation (E25) |
| Templates | 8 with starters, fresh IDs (E05, E14) | unknown | unknown | unknown | 4 named templates + template contract with schema version, layout presets, optional challenge (E01) |
| Learning/practice workflow | Loop, rate, metronome, count-in; no challenge/retrieval UI (E24, E15) | unknown | unknown | unknown | Retrieve, precise feedback, space practice, measure transfer (E26); no-mouse keyboard challenges (E25) |

### 5.2 Toolbars & ergonomics

| Criterion | Our App | Rivals | Notes |
| :--- | :--- | :--- | :--- |
| Keyboard-first entry | A–G, digits, `.`, `R`, `0`, `T`, arrows, Shift+arrows, `N`/Esc (E17) | "Fast numpad entry" (E25), "fast entry" (E28) | Our shortcuts are global (2.1.4 concern, E33) |
| Undo granularity | Document snapshots, 40 in-memory, lost on reload (E20) | "consistent undo" required by blueprint (E01) | In-memory history is a lost-edit risk class |
| Contextual vs persistent bar | Persistent Studio panel with 5 tabs (E15) | Magnetic Layout reduces manual placement fixes (E30) | No contextual/dynamic bar, no command palette |
| Stop control | **Absent** (E16) | unknown | Blueprint P0 explicitly "pause/stop" (E26) |
| Click depth to edit a written note | One notehead click → inspector (E08, E19) | unknown for rivals | Ours is measured in a browser smoke, rivals are not |

### 5.3 Settings & configuration

| Criterion | Our App | Report blueprint | Gap |
| :--- | :--- | :--- | :--- |
| Template overrides | title/key/meter/tempo/measures (E14) | ID, schema version, instrument defs, starter score, layout presets, optional challenge (E01) | schema_version, layout presets, challenge missing |
| Document style vs lineup | Not exposed separately (E13, E23) | "Keep document style independent of the instrument lineup" (E01) | Not verifiable as a separable config |
| Instrument metadata | name/program/family/default_clef (E06, E23) | Instrument definitions incl. transposition behavior (E01) | No transposition field |
| Config import/export | Settings panel + `score_doc` artifact (E13, E21) | Versioned native document for faithful reopening (E01) | Partially met |

### 5.4 UI/UX, onboarding & accessibility

| Criterion | Our App | Status | Report requirement |
| :--- | :--- | :--- | :--- |
| Responsive / reflow | Bottom sheet ≤1000 px, checked 900 & 420 px, no horizontal overflow (E19, E34) | observed | WCAG 2.2 AA 1.4.10 reflow at 320 CSS px (E33) |
| Contrast / target size / reduced motion | Rules exist from earlier pianist-view work (E34) | observed (source) | 1.4.3, 1.4.11, 2.5.8 (E33) |
| Keyboard operability & focus | Keyboard note input exists; no keyboard-only walkthrough (E17, E33) | unknown | 2.1.1, 2.1.2, 2.4.3, 2.4.7, 2.4.11 (E33) |
| Single-character shortcuts | Global handler with no disable/remap (E17, E33) | observed | 2.1.4 requires disableable, remappable, or focus-only |
| Onboarding / TTFV | No pilot recorded (E27) | unknown | 4/5 first-time users <10 min as a *proposed initial target* (E27) |
| Four UI states | Loading/empty/error/success not audited | unknown | Scoring reference requires all four (E33) |
| Practice / learning UI | No Practice tab (E15) | absent in tested scope | Retrieve, feedback, spacing, transfer (E26) |

### 5.5 Performance & reliability telemetry — field and lab in separate columns

| Metric | Our App — field | Our App — lab | Rivals — field | Rivals — lab |
| :--- | :--- | :--- | :--- | :--- |
| p75 LCP ≤ 2500 ms / INP ≤ 200 ms / CLS ≤ 0.1 | unknown (E35) | unknown (E35) | unknown | unknown |
| Edit redraw / cursor mapping latency | unknown | unknown; browser smoke confirms playback advancing, not timing (E19) | unknown | unknown |
| Studio-specific lab suite | n/a | 110 engine + 20 backend tests, clean build (E18) | n/a | n/a |
| Regression corpus (fixtures) | n/a | Existing test suite; ~25-fixture interchange corpus with pickups, multivoice, cross-bar ties, transposing instruments not present (E27, E20) | n/a | n/a |
| Release blockers (clipping, stuck notes, lost edits, silent data loss) | unknown | Not tested as a named gate; silent data loss confirmed on multipart import (E10, E20, E27) | unknown | unknown |
| Transcription throughput (prior work) | n/a | 0.185× realtime (prior pass; **not** a Studio metric) (E35) | n/a | n/a |

Field and lab are kept separate deliberately: no Studio field telemetry or lab timing exists, so `unknown` is recorded rather than a zero.

---

## 6. Gap Register and Strengths

Maturity scale **0–4** (0 verified absent, 1 workaround, 2 partial/constrained, 3 meets target, 4 exceeds target). Targets are set from user outcomes, not from rival scores. Severity uses P0–P3 triage. Recheck date: 2027-01-18 (30-day freshness from the 2026-12-18 capture) for every row unless a gate closes sooner.

### 6.1 Gap register

Schema: `ID | user/job | target | own baseline | rival observations | evidence IDs | gap type | severity | affected segment | options | decision | owner | dependencies | success metric | rollout/rollback | recheck`.

| ID | Job / criterion | Target | Own | Rival obs | Evidence | Gap type | Sev. | Segment | Options | Decision | Owner | Deps | Success metric | Rollout / rollback | Recheck |
| :--- | :--- | :---: | :---: | :--- | :--- | :--- | :---: | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| G01 | Small-ensemble arranger adds a B♭ clarinet part; written C sounds B♭ | 3 | 0 | documented only (E01) | E06, E09, E01 | missing capability | P1 | Ensemble arrangers, teachers | Instrument transposition field + timeline sounding conversion + MusicXML transpose | **fix** — engine model, timeline, writer | engine | G06 | Written C on clarinet yields sounding B♭ in `build_timeline` and `<transpose>` in MusicXML; regression test on an ensemble fixture | Feature-flag none; additive JSON field with default 0, old docs keep behavior | 2027-01-18 |
| G02 | Import a score with unsupported constructs; user must see what was dropped | 3 | 1 | documented only (E25) | E10, E20, E27 | performance/reliability shortcoming (data-loss risk) | **P0** | All import users | Surface `notation_warnings` in `GET /score`; add measure-indexed warnings; show in UI | **fix** — Lane A gate, bypass RICE | backend + frontend | E10 warnings already collected | Every known unsupported import element triggers a visible warning with measure number; no silent drops in a two-part fixture | Additive response field; rollback = ignore new field | 2027-01-18 (gate closes earlier) |
| G03 | Rehearsing user stops playback and returns to start | 3 | 1 | unknown | E16, E24, E26 | workflow friction | P2 | Students, teachers | Dedicated Stop that resets to start and clears synth voices, clicks and count-in | **fix** — quick win | frontend | none | Stop returns transport to 0, no stuck voices after repeated play/stop | Additive control | 2027-01-18 |
| G04 | Learner retrieves a worked measure, gets precise feedback, practises at reduced rate | 3 | 2 | documented only (E26, E25) | E15, E24, E26, E27 | strategic opportunity | P2 | Students, teachers | Practice/challenge tab; loop at reduced rate; feedback on wrong beat/duration; retrieval prompt | **differentiate** after quick wins | frontend + product | G03, G05 | Learner can start a keyboard-only challenge on one measure, see wrong-beat feedback, and correct without revealing the answer | Additive tab; can hide via feature flag | 2027-01-18 |
| G05 | Template carries schema version, layout presets, optional challenge | 3 | 2 | documented only (E01) | E13, E14, E23 | configuration limitation | P2 | Template users | Add `schema_version`, `challenge`, `layout_presets` to metadata/gallery | **match** | engine + frontend | G04 | Gallery shows challenge; API returns schema version; fresh IDs still generated | Additive metadata | 2027-01-18 |
| G06 | Exchange a transposing score with semantic fidelity and schema validity | 3 | 1 | documented only (E01, E28) | E09, E22, E27 | missing capability | P1 | Anyone exchanging MusicXML | `<transpose>` in writer; schema validation; two-editor pitch/onset/duration/voice comparison | **investigate** then fix | engine | G01 | Exported ensemble MusicXML validates and reads back with correct sounding pitches in two external editors | Existing exports unchanged for non-transposing docs | 2027-01-18 |
| G07 | Release cannot ship with clipping, stuck notes, lost edits or silent loss | 3 | 2 | documented only (E27) | E18, E19, E20, E27 | performance/reliability shortcoming | P1 (gate) | All users | ~25-fixture corpus; browser regression committed; stuck-note/clipping checks | **fix** — Lane A gate | QA + engineering | G02 | Named blocker checks run in CI; Studio browser test committed to repo | Tests only; no user-facing rollback | 2027-01-18 |
| G08 | Full score and linked parts stay synchronized with local layout overrides | 3 | 1 | documented only (E28, E29, E30, E25) | E20, E01, E29 | missing capability | P2 | Small ensembles | Part-layout derivation; override model | **skip** this pass — conscious non-goal (§9.2) | product | G06 | n/a | n/a | 2027-01-18 |
| G09 | Keyboard-only and screen-reader users can operate the Studio | 3 | 1 | unknown | E17, E33, E34 | accessibility barrier | P1 (gate) | Assistive-tech users | WCAG 2.2 AA walkthrough; disable/remap single-char shortcuts; focus order/visible/obscured | **fix** — Lane A gate | QA + frontend | none | Walkthrough records all 13 listed criteria; shortcuts disableable or focus-only | Additive setting, default unchanged | 2027-01-18 |
| G10 | User edits while playing without stuck notes or lost edits | 3 | 2 | unknown | E07, E19, E27 | performance/reliability shortcoming | P0 (gate) | All Studio users | Define editing-while-playing semantics; test synth voice cleanup on seek/pause/stop/loop | **fix** — Lane A gate | frontend + QA | G03 | Repeated seek/loop/stop during edits leaves no stuck voices; score edits during playback do not desync cursor | Guard existing synth dispose path | 2027-01-18 |
| G11 | User copies/pastes a passage and drags a note with a keyboard alternative | 3 | 1 | documented only (E26) | E03, E20, E33 | workflow friction | P3 | Power users | Copy/paste ops; drag with keyboard alternative (2.5.7) | **skip** this pass — non-goal | product | none | n/a | n/a | 2027-01-18 |

No pillar-scale scores appear in this register; maturity is 0–4 throughout.

### 6.2 Strengths register (separate; Lane A "preserve", not RICE)

| S-ID | Capability | Our evidence | Why it wins | Regression test that must stay green | Owner |
| :--- | :--- | :--- | :--- | :--- | :--- |
| S01 | Edit *detected written notation* with honest provenance | E11, E19 | Beyond the greenfield editor brief; detection → editable score in one product | Detected-note edit keeps `source`/`edited`; undo restores both | engine + frontend |
| S02 | Atomic ops, strict PUT before normalization, rest-id stability | E03, E04, E18, E22 | Transaction semantics the reports demand, with an id-stability defect already fixed | `test_strict_validation_rejects_broken_documents_before_normalization`, `test_normalization_keeps_rest_ids_stable` | engine |
| S03 | Deterministic score-timeline playback (repeats, tempo map, dynamics, mute/volume) | E07, E24 | "Same timeline for cursor" architecture (E01) | Timeline tests for repeats/tempo/dynamics/tie merging | engine |
| S04 | Eight templates with starters and fresh object IDs | E05, E14, E19 | Template creation + keyboard/pointer entry P0 (E26) | Template tests; template-job creation endpoint tests | engine + backend |
| S05 | Ten artifact kinds, REST API, CLI, `score_doc` as an editable artifact | E21, E22 | Versioned native document for reopening/recovery (E01) | MusicXML writer, score MIDI export, files endpoint tests | backend |
| S06 | Local-first offline, single-user, no telemetry | E12, E21 | Privacy moat retained from the pre-Studio baseline | Offline regression pack (sockets patched) | engine |

---

## 7. Patterns to Adopt (3) & Competitor Anti-Patterns to Avoid (3+)

### Patterns to adopt (tied to evidence)

1. **Every engine is a projection of one canonical score.** The PDF's five engines and the HTML's ASCII diagram agree (E01, E25). Our `score_doc` already feeds normalization, `score_map_from_doc`, `build_timeline`, `score_xml.py`, `write_score_doc_midi` and the OSMD hit map (E02, E07, E08, E22). Adopt the *contract*, not a rewrite: keep stable IDs and exact musical time as the invariant; add written/sounding pitch inside this model rather than in the synth (G01).
2. **Warnings are data, not log lines.** Both reports require graceful degradation and by-measure warnings (E01, E25). Our importer already collects them (E10); adopt the pattern of carrying them through the API into the UI so "silent data loss" cannot be a release state (G02).
3. **Gates before features.** Blockers, a fixture corpus, external-editor validation and a pilot outrank feature breadth (E27). Adopt as a release checklist with executable tests (G07, G10) instead of adding notation coverage first (E26 P1/Defer ordering).

### Competitor anti-patterns to avoid

- **AP1 — Copying the greenfield "Defer" list literally.** The PDF defers "scanned-score recognition, automated audio transcription" (E26); that would delete ScoreScribe's core differentiator (E11, E21). Anti-feature-envy check: the defer list describes where a *new* editor spends effort, not what an existing detection product should remove (E01). Recorded as a conscious non-goal: do not act on it.
- **AP2 — Turning a documentation-based comparison into a performance ranking.** The PDF explicitly disclaims hands-on ranking (E01); HTML provides no measurements (E25). Scoring rivals 1–5 from these files would be fabricated precision; hence `N/A` cells and a withheld total (§4).
- **AP3 — Chasing orchestral condensing, full VST hosting, live co-editing or sampled realism before the P0 gates.** PDF §4 defers them and §1 says "add co-editing only when demand and conflict rules are clear" (E26, E31). Our own confirmed data-loss and accessibility gaps (G02, G09) outrank them.
- **AP4 — Letting the renderer become the canonical state.** HTML §3: "Never mutate raw coordinates during note entry" (E25); PDF §3 says OSMD is "not a substitute for an editor model" (E01). Our OSMD hit mapping is ID-based (E08); preserve that boundary when adding practice highlighting.
- **AP5 — Assuming a renderer/print path is "verified" because it renders.** PDF §3 asks to measure print clipping, cursor mapping, selection accuracy and edit redraw on identical fixtures (E32); our browser smoke confirms interaction but not these measures (E19). Do not claim conformance from a screenshot.

---

## 8. Cutting-Edge Radar (leads only)

Rival innovation and roadmap signals as *reported by the two files*; no hiring signals, changelogs or release dates beyond the files were collected, so freshness is limited to the reports' December 2026 date.

| Signal | Direction | Source / status | Lead or decision |
| :--- | :--- | :--- | :--- |
| Finale discontinued → MusicXML migration | Market shift | E25, E28, documented only | Increases value of import fidelity and by-measure warnings (G02, G06) |
| MuseSounds separately installed sampled playback | Playback realism | E28, documented only | PDF defers "high-end sampled realism" (E26) → non-goal |
| Dorico players/flows vs layouts | Architecture | E29, documented only | Confirms canonical-score separation; condensing deferred (E01) |
| Sibelius Magnetic Layout / Dynamic Parts | Automatic placement + linked parts | E30, documented only | Long-term G08 only; no placement measurements exist |
| Flat simultaneous browser editing and comments | Collaboration | E31, documented only | Start with read-only sharing or snapshots (E31) → non-goal now |
| SMuFL / MEI / Verovio engraving stack | Standards | E25, documented only | MEI not in scope; keep renderer replaceable (E01 risk controls) |
| Songscription AI transcription + OMR, browser assistant | AI-assisted notation | E25, documented only | Adjacent to our detection core; no action this pass |
| alphaTab guitar-first (tab, soundfont, play cursor, looping) | Guitar-first products | E28, documented only | Check non-guitar coverage (E28) → non-goal |
| 32-bar renderer decision spike | Method | E32, documented only | Could settle print clipping/cursor mapping (AP5); not executed |
| Versioned inventory of code, fonts, samples, fixture licences | Risk control | E27, documented only | Adopt as a checklist item if a fixture corpus is built (G07) |

**Hiring signals:** `unknown`. **Roadmap dates for rivals:** `unknown`. No signal here justifies a RICE Reach increase.

---

## 9. Prioritized Roadmap

### 9.1 Lane A — release gates (bypass RICE entirely, regardless of reach)

Confirmed data-loss risks, accessibility obligations and critical-workflow regressions ship first **regardless of reach**; strengths-to-protect also live here as "preserve" with executable regression tests (06 §1). Deciders: product + engineering for data safety, QA + design for accessibility.

| Gate | Why it applies | Evidence | Acceptance criterion | Decider |
| :--- | :--- | :--- | :--- | :--- |
| A1 — Surface import warnings by measure | Confirmed silent data-loss risk | E10, E20, E27 | Every known unsupported import element triggers a warning carrying a measure number in `GET /score` and in the UI | Product + engineering |
| A2 — WCAG 2.2 AA walkthrough | Accessibility obligation unverified; global single-char shortcuts | E17, E33, E34 | All 13 criteria from E33 recorded; shortcuts disableable/remappable/focus-only; no keyboard trap | QA + design |
| A3 — Stuck-note / clipping / edit-while-playing checks | Named release blockers | E07, E19, E27 | Browser test exercises seek, loop, pause, stop and edits during playback with no stuck voices or desynced cursor | Engineering + QA |
| A4 — Committed Studio browser regression test | Critical workflow regression protection | E19, E20 | Studio smoke committed to the repo and runnable; prior smokes were external scripts | Engineering |
| A5 — Preserve S01–S06 | Strengths to protect | E11, E18, E22 | Listed regression tests stay green in engine/backend suites | Engineering |

### 9.2 Lane B — Kano classification and conscious non-goals

| Item | Kano class | Reason | Decision |
| :--- | :--- | :--- | :--- |
| Written/sounding pitch + transpose | Must-Be | Wrong pitches on a named instrument break a core task (E01, E06) | fix |
| By-measure warnings | Must-Be | Release blocker (E27) | fix (Lane A) |
| Transport Stop | Must-Be | PDF P0 "pause/stop" (E26), currently absent (E16) | fix |
| Practice/challenge retrieval | Attractive | Product learning loop for the student/teacher segment (E26, E25) | differentiate |
| Template challenge / schema version | Performance | Contract completeness (E01, E14) | match |
| Loop at reduced rate, metronome, count-in | Performance | Already present (E24) | preserve (S03) |
| Linked parts / part layouts | Performance | PDF P1 (E26), but depends on interchange fidelity (G06) | **Conscious non-goal** for this pass — "a non-goal is a decision, not an omission": do not promise part layouts while multipart import still flattens (E20) |
| Live co-editing, orchestral condensing, full VST hosting, sampled realism | Indifferent/Reverse for this segment | PDF §4 Defer, §1 "add co-editing only when demand and conflict rules are clear" (E26, E31); no telemetry | **Conscious non-goal** |
| Scanned-score recognition / automated audio transcription deferral | Reverse for this product | Would remove the differentiator (AP1, E11) | **Conscious non-goal** |
| MEI support, renderer replacement, guitar/tab | Indifferent for this pass | HTML names MEI (E25); PDF renderer spike is a method (E32) | **Conscious non-goal** |
| Drag editing, copy/paste | Performance | P3 polish (G11), keyboard alternative obligations (E33) | defer |

### 9.3 Lane C — RICE for discretionary work

`RICE = (Reach × Impact × Confidence) ÷ Effort`. Reach = ⚠️ estimate of affected job events per quarter (no telemetry, E35). Impact: 3 massive / 2 high / 1 medium / 0.5 low / 0.25 minimal. Confidence: 0.8 medium / 0.5 low. Effort = cross-functional person-months, floor 0.5. Gates A1–A5 are excluded from this lane.

| Upgrade Item | Reach | Impact | Confidence | Effort | RICE Score |
| :--- | :---: | :---: | :---: | :---: | :---: |
| Transport Stop + voice cleanup | 900 | 0.5 | 0.8 | 0.5 | 720 |
| Written/sounding pitch + MusicXML transpose | 300 | 2 | 0.8 | 2 | 240 |
| Practice/challenge retrieval tab | 500 | 1 | 0.8 | 2 | 200 |
| Template challenge + schema version | 250 | 0.5 | 0.8 | 1 | 100 |
| Linked parts / part layouts | 120 | 2 | 0.5 | 4 | 30 |

Ranking: Stop (720) → transposition (240) → practice mode (200) → template contract (100) → linked parts (30, also a non-goal). Override recorded: **transposition is pulled ahead of Stop** in the shipping sequence because it is a Must-Be correctness dependency for the practice/template items, even though its RICE score is lower; the anti-feature-envy check passes because it changes a measurable outcome (correct sounding pitch), not just parity with a rival.

### 9.4 Bucketed backlog

| Upgrade Item | Pillar | Kano Class | Gap Evidence | Bucket | Target Release | Success Metric |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| By-measure import warnings in score API | Core Functional Parity | Must-Be | G02 P0; warnings collected but score API returns empty (E10, E20) | Quick Win | current pass | No known unsupported import element is silently dropped |
| WCAG shortcut disable/remap + walkthrough | UI/UX & Accessibility | Must-Be | A2; global single-char handler (E17, E33) | Quick Win | current pass | 2.1.4 satisfied; walkthrough records 13 criteria |
| Transport Stop | Tools & Ergonomics | Must-Be | G03; Stop absent (E16), P0 requires it (E26) | Quick Win | current pass | Repeated play/stop leaves no stuck voices and returns to 0 |
| Stuck-note / edit-while-playing checks | Performance & Reliability | Must-Be | A3; blockers named (E27), not tested (E20) | Quick Win | current pass | Browser regression committed and green |
| Written/sounding pitch + `<transpose>` | Core Functional Parity | Must-Be | G01/G06; no field, no conversion, no element (E06, E09) | Table Stakes Closure | current pass | Clarinet written C sounds B♭ in timeline and exchange |
| Practice/challenge retrieval tab | Cutting-Edge & Differentiators | Attractive | G04; no Practice tab (E15), loop primitives exist (E24) | Table Stakes Closure | current pass | Keyboard-only challenge on one measure with wrong-beat feedback |
| Template challenge + schema version | Settings & Configuration | Performance | G05; metadata lacks contract fields (E14, E23) | Table Stakes Closure | current pass | Gallery shows challenge; API returns schema version |
| ~25-fixture interchange corpus + two-editor check | Performance & Reliability | Must-Be | G07; corpus and external validation required (E27) | Strategic Bet | next pass | Pitch/onset/duration/voice compared in two external editors |
| Linked parts / part layouts | Ecosystem & Extensibility | Performance | G08; absent (E20), P1 in report (E26) | Conscious Non-Goals | not scheduled | n/a — blocked on multipart import fidelity |
| Live co-editing / condensing / VST / sampled realism | Cutting-Edge & Differentiators | Indifferent/Reverse | AP3, E26, E31, no demand data | Conscious Non-Goals | not scheduled | n/a — no telemetry to justify |

### 9.5 Acceptance criteria shape

| Item | Baseline metric | Target metric | Test fixture | Verification method | Owner | Rollback trigger |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| A1 warnings | `GET /score` warnings = `[]` | 1 visible warning per known unsupported element, with measure | multipart + meter-change MusicXML fixture | API assertion + browser check | backend | Any previously-working import now fails |
| G01 transposition | clarinet written C → sounding C (wrong) | written C → sounding B♭ | small-ensemble / clarinet template fixture | engine unit test + MusicXML export assertion + browser playback timeline | engine | Non-transposing scores change sounding pitch |
| G03 Stop | pause only | Stop → 0, no voices | template score, repeated 10× play/stop | browser test with synth voice count | frontend | Any regression in play/pause/seek |
| G04 practice | no Practice tab | challenge completes on one measure with feedback | 8-bar piano template | browser smoke + unit test on feedback logic | frontend | Studio keyboard entry breaks |
| S01–S06 preserve | 110 engine + 20 backend tests green | still green after all changes | existing suites | `pytest engine/tests -q`, `pytest backend/tests -q` | engineering | Any of the listed regression tests fail |

**Upgrade-specific checks (06 §4):** existing settings and shortcuts must keep working; new JSON fields are additive with defaults so old `score_doc.json` files still open; no auth/role changes; accessibility and performance regressions covered by A2/A3; staged rollout uses additive UI surfaces that can be hidden; rollback is forward-compatible because the native document schema is versioned (E02, E21). **Own prior release as comparison target:** rerun the §6 tasks against the pre-Studio build where applicable; no rival click-count baseline exists.

---

## 10. Cutting-Edge Radar vs. Roadmap Reconciliation

The radar's strongest lead (Finale discontinuation → MusicXML migration, E25/E28) reinforces A1 and G06 rather than opening a new feature. The remaining signals are either deferred by the source itself (MuseSounds realism, condensing, co-editing, alphaTab) or are methods rather than capabilities (E32). No radar item changes the RICE ranking in §9.3.

---

## 11. Limitations & Source Index

### 11.1 Limitations

- **Coverage 25%, Provisional, weighted total withheld** for cross-product decisions (§4). 21 rival cells `N/A` by design (E01's documentation-based caveat).
- **No independent review** occurred. The same author inspected the sources, the code, the docs and the recorded tests; high-risk rows (data loss, accessibility, licensing) did not get a second reviewer.
- **No rival hands-on trials, no accounts, no purchases, no review mining.** The 20–50-reviews heuristic was not met; review themes are `unknown` for all rivals. Demand for every gap is `unknown` (no telemetry, no interviews), so all RICE Reach values are ⚠️ estimates.
- **No fresh performance measurements.** Field p75 LCP/INP/CLS, lab edit-redraw latency, FPS/RAM, 10× payload stress and offline sync integrity are `unknown` (E35). The prior 0.185× realtime transcription figure is not a Studio metric.
- **No audio audition.** Synth timbres are per-family approximations; "test audio events separately from sound quality" (E01) was only partly satisfied by the browser smokes (E19, E20).
- **No WCAG 2.2 AA conformance.** Existing contrast/target/reduced-motion rules and responsive DOM checks are not a keyboard-only or screen-reader pass (E33, E34). WCAG 3.0 is a working draft and is horizon only.
- **External references deferred.** The PDF's Source-notes links (MuseScore GitHub, Steinberg Help, Avid, flat.io, vexflow.com, verovio.org, OSMD, W3C MusicXML 4.0, Dunlosky et al. 2013) were listed but not opened; their claims are relayed as `documented only` (E01, E28).
- **Licensing not verified.** PDF §3 asks to review LGPL obligations for Verovio and GPL distribution for MuseScore (E28); HTML footer says "Verify library versions & licensing before production" (E25). Neither was checked in this pass.
- **Pilot and corpus are proposed targets, not results.** "4/5 first-time users under 10 minutes" and "~25 fixtures" come from E27 as proposals; no pilot was run.
- **Companion scope:** this report evaluates the *notation-application architecture* brief. The earlier `gap-analysis-2026-12-18.md` covers the transcription-rival set (AnthemScore, Klangio, Songscription, Moises, ScoreCloud) and its accuracy findings are not re-litigated here.
- **Validator:** `node scripts/validate-gap-report.mjs gap-analysis-2026-12-18-notation-reports.md` was run; results recorded in §11.3.

### 11.2 Source index (every cited source, with capture date)

| # | Source | Type | Capture / inspection date | Status |
| :--- | :--- | :--- | :--- | :--- |
| S1 | `C:/Users/Manjay Dangol/OneDrive/Desktop/Music_Notation_Application_Research_Report.pdf` (3 pp., 18 Dec 2026); extracted `/tmp/pdf-read.J5yRxk/content.md` | supplied local PDF | 2026-12-18 | inspected in full |
| S2 | `C:/Users/Manjay Dangol/OneDrive/Desktop/music.html` (351 lines, Dec 2026) | supplied local HTML | 2026-12-18 | inspected in full |
| S3 | `docs/research/NOTATION_REPORTS_DISTILLATION.md` | companion distillation | 2026-12-18 | created this pass |
| S4 | `docs/research/NOTATION_SOFTWARE_RESEARCH.md`, `README.md`, `docs/product/SPEC.md`, `docs/product/PROGRESS.md`, `docs/product/VALIDATION.md` §15 | project docs | 2026-12-18 | inspected |
| S5 | `engine/sc_engine/score_doc.py`, `score_ops.py`, `score_xml.py`, `importing.py` | engine source | 2026-12-18 | inspected |
| S6 | `backend/app/jobs.py`, `backend/app/main.py` | backend source | 2026-12-18 | inspected |
| S7 | `frontend/src/components/ScoreViewer.tsx`, `Transport.tsx`, `StudioPanel.tsx`, `TemplateGallery.tsx`, `SettingsPanel.tsx`, `Workspace.tsx`, `frontend/src/styles.css`, `frontend/src/lib/score.ts` | frontend source | 2026-12-18 | inspected |
| S8 | `engine/tests/test_score_doc.py`, `engine/tests`, `backend/tests` | recorded test results | 2026-12-18 | measured (E18) |
| S9 | `gap-analysis-2026-12-18.md` | prior own analysis | 2026-12-18 | referenced only |
| S10 | `references/04-scoring.md`, `05-gap-register.md`, `06-prioritization.md`, `07-report-template.md`, `scripts/validate-gap-report.mjs` (in `app-competitive-gap-analysis-manjay`) | method references | 2026-12-18 | inspected |

**URLs cited by the PDF's Source notes (not fetched this session — deferred; no capture date applies):** github.com/musescore/MuseScore · Steinberg Help "Layouts in Dorico" · avid.com/sibelius · flat.io · Flat "Flat vs LilyPond" · vexflow.com · verovio.org · github.com/rism-digital/verovio · OpenSheetMusicDisplay "Sheet music display libraries for web browsers" · w3.org/2021/06/musicxml40/ (MusicXML 4.0 Final Community Group Report) · Dunlosky et al., *Psychological Science in the Public Interest* 14(1), 2013, DOI 10.1177/1529100612453266. These are listed for traceability from the supplied PDF (dated 2026-12-18); their content was **not** captured or verified here.

### 11.3 Validator result

`node "C:/Users/Manjay Dangol/.workbuddy-ai/skills/app-competitive-gap-analysis-manjay/scripts/validate-gap-report.mjs" gap-analysis-2026-12-18-notation-reports.md` → **0 fail · 3 warn · 14 pass**, `evidence coverage: 100%` on the validator's citation basis. A first run produced 1 fail (a `1–5 /5` phrase inside the gap register tripped the scale-mixing check); the phrase was removed and the run is clean. All 3 remaining WARNs are the intended rival `N/A` columns (`column 4/5/6: only 0/7 numeric pillar scores — total cannot be verified`), which is consistent with withholding rival weighted totals. Validator citation coverage (7/7 pillars) is not the same as direct-evidence coverage (25%).

---

## 12. Verification Footer

**VERIFIED:** Both supplied files were read in full (PDF extracted to markdown pages 1–3; HTML lines 1–351) and their claims inventoried in `NOTATION_REPORTS_DISTILLATION.md`. Engine, backend and frontend sources were inspected directly for the canonical score, 25+ operations, 8 templates, instrument metadata, timeline pitch handling, MusicXML writer, import warnings, score API, transport, Studio tabs, template gallery and keyboard handling. Recorded test results (110 engine, 20 backend, clean frontend build) and two Playwright Studio smokes were read from `README.md` and `docs/product/VALIDATION.md` §15. The seven-pillar scorecard uses only `observed`/`measured` cells for our own build and `N/A` for rivals. Validator run: `0 fail` (see §11.3 footnote, updated after the run).

**ASSUMED:** The PDF's "students, teachers, and small-ensemble arrangers" segment applies to this product; "next 1–2 releases" means the current integration pass plus verification; RICE Reach values are ⚠️ estimates in the absence of telemetry; report dates are as printed; additive JSON fields with defaults preserve backward compatibility; a lower-RICE Must-Be correctness item is pulled ahead of a higher-RICE quick win. No rival behavior was tested.

**NOT VERIFIED:** Hands-on rival trials, WCAG 2.2 AA conformance or a keyboard/screen-reader walkthrough (a QA walkthrough with assistive tech would settle A2), field p75 LCP/INP/CLS and lab edit-redraw/voice-cleanup timing (a browser performance trace would settle E35), audio audition and stuck-note/clipping tests (a browser test with a voice-count assertion would settle A3/G10), MusicXML schema validation and two-external-editor semantic-fidelity comparison (opening exports in two editors would settle G06), the PDF's listed external references and library licences (opening the Source-notes links would settle E28/E25), and the proposed 4/5-under-10-minutes pilot (a first-time-user study would settle it).
