# Distillation — Two Notation Application Analysis Reports

**Date:** 2026-12-18 · **Method:** `super-learning-by-manjay` v4.0.0, "orient or distill" mode (plus optional retrieval prompts, no quiz, no coaching unit, no study pack) · **Workspace:** ScoreScribe / AiMusicNotationDetection

---

## 0. Scope, performance goal and provenance

| Item | Value |
| :--- | :--- |
| Performance goal | Be able to **explain, critique and apply** the reports' architectural and prioritisation claims to a real application upgrade decision. Not a recall quiz, not a lesson, not an assessment of any person. |
| Allowed resources | The two supplied files, plus this repository's own code/docs for checking applicability (used in the companion gap analysis, not to rewrite the sources). |
| Deadline / horizon | Next 1–2 releases of ScoreScribe (inherited from the integration request). |
| What is already known | ScoreScribe already has a semantic `score_doc`, an atomic operation engine, an OSMD/VexFlow renderer, a playback timeline, templates and a Studio UI (see `docs/product/SPEC.md` and `docs/research/NOTATION_SOFTWARE_RESEARCH.md`). |
| Synthesis label | **Source claim** = text in one of the two files. **Explanation** = plain-language mechanism added here. **Inference** = my reasoning about what the claims imply for this app. **Outside fact** = anything from the repository or measured locally. These labels are kept separate below. |

### Supplied / inspected / deferred / unavailable

| Status | Item | Detail |
| :--- | :--- | :--- |
| **Supplied** | `C:/Users/Manjay Dangol/OneDrive/Desktop/Music_Notation_Application_Research_Report.pdf` | 3 pages, 10,158 bytes on disk. "Music Notation Software — Competitive research and application-building report", 18 December 2026, "Product and engineering planning". |
| **Supplied** | `C:/Users/Manjay Dangol/OneDrive/Desktop/music.html` | 351 lines, 12,134 bytes. `<title>Music Notation Software & Architecture Analysis Report (2026)</title>`; H1 "Music Notation Software: Engines, Principles, 80/20 Templates & Super Learning"; meta grid says Report Date December 2026, Target Use "Notation App Architecture", Core Standards "SMuFL · MusicXML · MEI", PDF Export "Print → Save as PDF". |
| **Inspected** | PDF, all 3 pages | Extracted to markdown with the local PDF reader (`-f md`), 10,070 bytes, read end-to-end: executive recommendation, §1 Competitive analysis, §2 Core engines and principles, §3 Build versus reuse, §4 80/20 scope and templates, §5 Learning design, §6 Build order and quality gates, Source notes. |
| **Inspected** | HTML, all 351 lines | All CSS (lines 8–192) treated as presentation, not content. Content read: header/meta grid, §1 Landscape & Software Benchmarking (6-row table), §2 Core Engines & Technical Architecture (two callouts + ASCII architecture block), §3 Core Principles for Application Builders, §4 80/20 Feature Prioritization & Starter Templates (4-row table), §5 Super Learning Technique, footer. |
| **Deferred** | Links inside the PDF's Source notes | MuseScore GitHub, Steinberg Help "Layouts in Dorico", avid.com/sibelius, flat.io, vexflow.com, verovio.org, OSMD, W3C MusicXML 4.0, Dunlosky et al. 2013. Cited by the report; **not opened in this session**. Their claims are treated as *reported by the source*, not verified here. |
| **Deferred** | Library versions and licences named in the HTML | HTML footer: "Verify library versions & licensing before production". Not checked here beyond what the PDF itself asserts about VexFlow (MIT), alphaTab (MPL-2.0), MuseScore (GPL-3.0/GPLv3), Verovio (LGPL obligations to review). |
| **Unavailable** | Any hands-on benchmark, telemetry, user test or review corpus | PDF states explicitly: "This is a documentation-based comparison, not a hands-on performance ranking." HTML has no data tables, sample sizes or measured results. Neither report contains performance measurements of any product. |
| **Unavailable** | Named author, edition or peer-review status of either file | Both are internal-style planning documents; no methodology section for how the competitive claims were collected. |

**Consequence:** every comparative strength/weakness statement below inherits "documentation-based", not "measured". This is the single most important limit when the reports are used to justify engineering work.

---

## 1. Coverage receipts (inventory, batches, order)

**Batch 1 — PDF, pages 1–3 (inventory first, then read).** Sections: exec recommendation; §1 competitive analysis (MuseScore Studio, Dorico Pro, Sibelius, Flat, LilyPond, Finale, common benchmark); §2 core engines (canonical score, command engine, engraving engine, playback engine, storage and interchange); §3 build vs reuse (VexFlow, Verovio, OpenSheetMusicDisplay, alphaTab, MuseScore codebase, decision spike); §4 80/20 scope (P0 Write and correct, P0 Hear and publish, P1 Rehearse and arrange, Defer; four templates; template contract); §5 learning design (retrieve, precise feedback, space practice, measure transfer); §6 build order and quality gates (first milestone, regression corpus, pilot, prioritization after pilot, risk controls); Source notes. **Receipt:** all 3 pages read; all 6 numbered sections and the source-notes list accounted for.

**Batch 2 — HTML, sections 1–5 (inventory first, then read).** §1 landscape (6-row application table), §2 core engines (rendering/engraving stack, interchange/playback stack, ASCII architecture), §3 four core principles, §4 80/20 + 4 template archetypes, §5 four super-learning techniques, footer. **Receipt:** all 5 numbered sections, both callouts, the `<pre>` architecture block, both tables (6 + 4 rows), and the footer note accounted for.

**Batch 3 — cross-reading.** Alignment and divergence between the two reports, recorded in §4 below; applicability to this repository recorded separately in the companion gap analysis. **Receipt:** complete; no section of either file was skipped.

**Reason for the order:** the PDF supplies the engineering contracts, quality gates and an explicit evidence caveat; the HTML supplies the standards/architecture vocabulary and the learning techniques. Reading the PDF first makes the HTML's shorter list interpretable as a compressed restatement rather than an independent dataset. Ranking by leverage (§2 below) then separates the few load-bearing mechanisms from the long lists of features.

---

## 2. 80/20 bottleneck ranking (as a question, not a measured statistic)

> Which few ideas make the rest easier to explain or use? "The 80/20 principle is a prioritization hypothesis, not a measured usage statistic" (PDF §4). No 20%/80% outcome was measured in either file.

Dependency map, in prose: a **versioned canonical score** is a prerequisite for the **command engine** (transactions need stable IDs), the **engraving engine** (derived spacing needs a semantic source), the **playback engine** (score time → tempo map → events), and **interchange** (MusicXML/MIDI/PDF are projections of the same model). The **quality gates** sit downstream of all four engines. **Learning design** is orthogonal to the engines but depends on the playback and rendering engines for its audio-visual coupling and retrieval prompts.

| Rank | Bottleneck idea | Leverage | Dependency position | Transfer | Why it is here |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | **Canonical score = versioned semantic model with stable IDs; separate musical content from presentation** (PDF §2; HTML §2 "Semantic Model vs. Visual Frames"; HTML §3 "Single Source of Truth") | Highest — every other engine is a projection of it | Root prerequisite | Decides architecture of editing, parts, import and playback at once | Without this, "linked parts", "graceful degradation" and "cursor follow" are each separate hacks |
| 2 | **Written vs sounding pitch, exact musical time, pitch spelling** (PDF §2; PDF §6 regression corpus "transposing instruments") | High — a silent correctness bug class | Requires (1); constrains playback and interchange | Transfers to any transposing-instrument or round-trip test | "A B-flat clarinet written C should sound B-flat regardless of the displayed layout" (PDF §2) |
| 3 | **Command engine as validated explicit transactions with consistent undo, plus defined overwrite/shift/refuse semantics** (PDF §2; HTML §3 "Keyboard-First Ergonomics") | High — determines whether editing is reliable | Requires (1) | Transfers to every edit entry point (pointer, keyboard, paste, transpose) | "Define whether extending a note overwrites, shifts, or is refused when it would exceed the available duration" (PDF §2) |
| 4 | **Playback engine: score time → tempo map → timed events on the audio clock, same timeline for cursor** (PDF §2; HTML §2 "Playback Scheduler") | High — couples editing to hearing, which is the app's core loop | Requires (1), (2) | Transfers to seek/pause/stop, repeats, editing-while-playing, cursor | PDF §2 asks to "Specify seek, pause, stop, ties, repeats, and editing while playing" |
| 5 | **Graceful degradation on import / warn about unsupported data by measure** (PDF §2; HTML §3) plus **validate MusicXML against its schema and check semantic fidelity separately** | High for data safety | Requires (1); downstream of interchange | Transfers to every importer and exporter | "Warn about unsupported data by measure rather than silently dropping it" (PDF §2); "silent data loss" is a named release blocker (PDF §6) |
| 6 | **Release blockers + regression corpus + measured pilot** (PDF §6) | High as a gate, not a feature | Downstream of all | Transfers to any release process | Clipping, stuck notes, lost edits, silent data loss; ~25 fixtures; 4/5 first-time users under 10 minutes as a *proposed initial target* |
| 7 | **Learning loop: retrieve, precise feedback, space practice, measure transfer** (PDF §5) and **deconstruct/isolate, 80/20 loop practice, audio-visual coupling, spaced retrieval & constraints** (HTML §5) | Medium-high for a student/teacher audience | Requires (4) and renderer measure highlighting | Transfers to product learning features and to engineering training | PDF cites Dunlosky et al. (2013) for stronger general evidence behind practice testing and distributed practice than interleaving, and explicitly says this "does not validate any specific notation tutorial or schedule" |
| 8 | **Renderer decision spike on identical fixtures** (PDF §3; HTML §2 stack) | Medium — a decision method, not a capability | Requires (1) | Transfers to build-vs-reuse judgement | 32-bar piano fixture, multiple voices, cross-bar tie, dynamics/lyrics, system break; measure selection accuracy, edit redraw, cursor mapping, print clipping, supported notation, licensing overhead |
| 9 | Standards vocabulary: SMuFL, MusicXML, MEI, MIDI, PDF (HTML header/§2; PDF §2–3) | Lookup material | Supporting | Low | Needed to read the rest; not itself a bottleneck |
| 10 | Feature/template/priority lists and rival-by-rival positioning (PDF §1, §4; HTML §1, §4) | Supporting cases | Downstream | Low | Useful as checklists, but derived from (1)–(6) |

**Explicit consequential misconception to keep:** a *documentation-based comparison* cannot be reported as a performance ranking, and a *proposed pilot target* (4/5 users, <10 min) is not a measured usability result. Both appear as claims about how to build, not as evidence that any product — including this one — meets them.

---

## 3. Core capsules (mechanism · terms · assumptions · example · boundary)

Each capsule labels what comes from the sources and what is explanation or inference.

### C1 — Canonical score and separation of content from presentation
- **Source claim (PDF §2):** "Store instruments, staves, measures, voices, pitches, durations, markings, and stable IDs in a versioned model. Use exact musical time. Preserve pitch spelling and distinguish written from sounding pitch." "Keep part-specific visual overrides separate from musical content." **Source claim (HTML §2):** "Store musical intent (voices, meters, flows, hairpins) separately from page breaks." **Source claim (PDF §1, Dorico):** "Players and flows … supply content; layouts determine which content appears and how it is formatted."
- **Explanation:** one semantic document is the source of truth; engraving, playback, parts and exports are derived views. **Terms:** canonical score, layout, flow, staff, voice, stable ID, exact musical time.
- **Assumptions:** the model is versioned; IDs survive edits and re-open.
- **Example (from PDF §1):** a flute/B♭ clarinet/cello small ensemble with individual part layouts — same musical content, different layouts.
- **Boundary / non-example:** storing the rendered SVG coordinates as the editable state (HTML §3: "Never mutate raw coordinates during note entry; compute spacing and collision avoidance deterministically").
- **Inference (mine):** a document that has a semantic score plus a *separate* ID-stable renderer mapping satisfies this contract; a document that stores detected pixel positions does not.

### C2 — Command engine / single source of truth / keyboard-first
- **Source claim (PDF §2):** "Make insert, change duration, transpose, meter change, and paste explicit validated transactions. Each must support consistent undo." "Test pickup bars separately." **Source claim (HTML §3):** "Pitch + duration step entry, numpad modifiers, and instant undo/redo drive speed far more than toolbar clicks" — this is a *claim about ergonomics*, not a measured comparison.
- **Explanation:** edits are discrete, validated operations on the canonical model; undo is a property of the operation stream, not of each UI control.
- **Example:** extend a note past the remaining measure duration — the engine must already have decided *overwrite, shift, or refuse*.
- **Boundary:** "instant undo/redo" is not evidence of a validated transaction model; a UI can have undo over an unvalidated mutation.

### C3 — Engraving engine and renderer ownership
- **Source claim (PDF §2):** derive notation, spacing, system breaks, vertical placement, collision corrections from the score; "Map rendered elements back to stable IDs for selection and cursor display." **Source claim (PDF §3):** with VexFlow "Your team still owns the edit model, hit-testing integration, layout behavior, playback, and interchange"; OSMD is "not a substitute for an editor model". **Source claim (HTML §2):** SMuFL for glyph metrics; VexFlow for interactive SVG/Canvas; Verovio for MusicXML/MEI-to-SVG.
- **Explanation:** the renderer is replaceable; hit-testing and ID mapping are *your* integration work.
- **Example (PDF §3):** 32-bar piano fixture with multiple voices, cross-bar tie, dynamics/lyrics, system break; measure "selection accuracy, edit redraw, cursor mapping, print clipping, supported notation, and licensing overhead".
- **Boundary:** a viewer with reflow does not give you a writable score model.

### C4 — Playback engine and cursor
- **Source claim (PDF §2):** "Convert score time through a tempo map into timed note events. Schedule against the audio clock; use the same timeline for the cursor. Specify seek, pause, stop, ties, repeats, and editing while playing. Test for wrong pitches and stuck notes independently of sample quality." **Source claim (HTML §2):** "Expression Maps · Articulation Curves → Audio/MIDI".
- **Explanation:** there is one timeline; the visible cursor and the audio scheduler consume it. **Terms:** tempo map, score time, audio clock, expression map, articulation curve.
- **Example:** listening from bar 9 after a meter change (PDF §1 common benchmark) requires score-time → seconds conversion that respects the tempo map.
- **Boundary:** "basic instrument sounds" (PDF §4, P0) is deliberately not "high-end sampled realism" (PDF §4, Defer). Test audio events separately from sound quality.

### C5 — Storage, interchange and graceful degradation
- **Source claim (PDF §2):** "Use a versioned native document for faithful reopening and recovery. Use MusicXML for notation interchange, MIDI for performance events, and PDF for fixed pages. Validate MusicXML against its schema and check semantic fidelity separately. Warn about unsupported data by measure rather than silently dropping it." **Source claim (HTML §2):** "MusicXML for cross-app exchange; MEI for archival/scholarly fidelity; MIDI for DAW round-trips." **Source claim (HTML §3):** "Map ambiguous MusicXML/MIDI constructs into warnings/annotations rather than silently dropping voices." **Source claim (PDF §1, Finale):** treat the discontinued app "as an import-testing source, not a greenfield dependency"; "do not imply native-file compatibility".
- **Explanation:** schema validity and semantic fidelity are two different checks; unsupported constructs must survive as *warnings*, not disappear.
- **Example:** imported Finale-origin MusicXML should be checked for "voices, markings, and part readability" (PDF §1).
- **Boundary:** a successful schema validation is not proof of a faithful round-trip. PDF §6: "Validate interchange with two external editors and compare pitch, onset, duration, and voice for supported features."

### C6 — Quality gates and risk controls
- **Source claim (PDF §6):** first milestone = edit 8-bar piano passage, hear correction, undo, save/reopen, print and export supported notation "without changing the music"; regression corpus "about 25 original or permitted fixtures" covering pickups, multiple voices, ties across barlines, transposing instruments, layout stress; pilot "As proposed initial targets, have four of five first-time users complete the short assignment in under ten minutes"; "Treat clipping, stuck notes, lost edits, and silent data loss as release blockers"; "Keep the renderer replaceable, log unsupported exchange features, test audio events separately from sound quality, and maintain a versioned inventory of code, fonts, samples, and fixture licenses".
- **Explanation:** these are *gates*, i.e. pass/fail conditions on a release, not features to prioritise by score.
- **Boundary:** the numbers are proposed initial targets and a starting corpus size, not measured outcomes or validated thresholds.

### C7 — Learning design
- **Source claim (PDF §5):** retrieve (show worked measure, hide steps, recreate; engineers trace an edit from command to engraving, sound, export without notes); precise feedback (identify wrong beat or duration, allow listen-and-correct before revealing; turn engineering failures into regression fixtures); space practice (next day, a few days later, a week later "as a starting experiment"; mix task types after basic entry is stable); measure transfer (similar edit in unfamiliar score after a delay without help). Dunlosky et al., *Psychological Science in the Public Interest* 14(1), 2013, DOI 10.1177/1529100612453266, is cited for "stronger general evidence for practice testing and distributed practice than for interleaving"; the PDF says this "does not validate any specific notation tutorial or schedule".
- **Source claim (HTML §5):** deconstruct & isolate; 80/20 loop practice (isolate difficult measures, hands separately or reduced tempo); audio-visual coupling (scrub playback with synchronized measure highlighting); spaced retrieval & constraints (short daily micro-sessions, interval/clef flash drills, no-mouse keyboard challenges).
- **Explanation:** the two reports describe the same loop at different scopes — PDF at the level of course/assessment design, HTML at the level of product features and practice techniques.
- **Boundary:** a quiz is not professional certification (method constraint); spaced scheduling here is a *suggested* experiment, not a stored review schedule. Nothing in this session assessed a learner.

### C8 — 80/20 scope and templates
- **Source claim (PDF §4):** P0 "Write and correct" (template creation, keyboard/pointer note input, common clefs/keys/meters, notes/rests/chords/ties, copy/paste, transpose, undo/redo, save/recovery); P0 "Hear and publish" (playback from selection, pause/stop, cursor follow, basic instrument sounds, printable output, documented MusicXML import/export subset); P1 "Rehearse and arrange" (loop selection, change playback speed without transposition, mute/solo, linked parts, improved collision handling, read-only sharing); Defer (live co-editing, orchestral condensing, full VST hosting, scanned-score recognition, automated audio transcription, high-end sampled realism).
- **Source claim (PDF §4 templates):** Lead sheet (treble staff, 4/4, 8 bars, title/tempo; chord symbols once interchange supports them; tests input, accidentals, rhythm edits, single-page output); Piano sketch (grand staff, C major, 4/4, 8 bars; tests aligned beats, chords, independently timed staves, ties); Voice and piano (vocal + grand staff, room for lyrics; ship once lyric editing is stable); Small ensemble (flute, B♭ clarinet, cello, individual part layouts; tests transposition and synchronization of score and parts). **Template contract:** "Store a template ID, schema version, instrument definitions, starter score and layout presets, and optional challenge. Instantiate fresh object IDs. Keep document style independent of the instrument lineup."
- **Source claim (HTML §4):** four archetypes — Lead Sheet & Chord Chart, Piano/Keyboard Sketch, SATB Choral/Chamber, Guitar/Tab Duo — with target persona and essential primitives (chord symbols/slash regions/rehearsal marks/transposition; grand staff/voice 1-2 separation/pedal/metronome & loop; linked parts/lyrics alignment/dynamics/rehearsal numbers/PDF; synchronized standard+TAB staves/bends/slides/capo tuning metadata).
- **Explanation:** the PDF's templates are *test fixtures with explicit contracts*; the HTML's archetypes are *persona × primitive checklists*. Same idea, different granularity.
- **Boundary:** "The 80/20 principle is a prioritization hypothesis, not a measured usage statistic" (PDF §4); HTML §4 asserts "a small vital subset drives the majority of value" without data.

---

## 4. Where the two reports agree, diverge and leave gaps

**Agreement (independent restatement, not one source copied into the other):**
1. Semantic model separated from presentation / single source of truth (PDF §2, HTML §2–3).
2. MusicXML as interchange, MIDI for performance/DAW, PDF for fixed output (PDF §2, HTML §2/header).
3. VexFlow and Verovio as the renderer candidates; OSMD as a MusicXML-first viewer on VexFlow (PDF §3, HTML §2).
4. Finale discontinued → MusicXML migration matters (PDF §1 "Legacy migration", HTML §1).
5. Keyboard-first / fast entry, undo/redo, part-score synchronization (PDF §1 Sibelius, §2, §4; HTML §3).
6. Loop/reduced-tempo practice and audio-visual coupling as the learning mechanism (PDF §4 P1, §5; HTML §5).
7. Four template families cover melody/lead sheet, piano, choral/ensemble, and (HTML only) guitar/tab.

**Divergence / complement:**
| Topic | PDF | HTML |
| :--- | :--- | :--- |
| Evidence posture | Explicit caveat: "documentation-based comparison, not a hands-on performance ranking" | No caveat, no data, no sample sizes; footer says "Verify library versions & licensing before production" |
| Rival set | MuseScore, Dorico, Sibelius, Flat, LilyPond, Finale (+ VexFlow/Verovio/OSMD/alphaTab as build-vs-reuse) | MuseScore, Dorico, Sibelius, LilyPond, Flat & Noteflight, Songscription |
| Standards | MusicXML 4.0 Final Community Group Report cited | SMuFL · MusicXML · MEI named as core standards |
| Depth of engineering spec | Five named engines, decision spike, template contract, regression corpus, pilot, release blockers | ASCII architecture block, four principles, four techniques |
| Learning | Retrieval/feedback/spacing/transfer as *assessment design*, with a citation and a scope disclaimer | Techniques as *product features* (scrub with synchronized highlighting, no-mouse challenges, micro-sessions) |
| Licensing | Per-library obligations called out (MIT, MPL-2.0, LGPL review, GPL distribution) | "Verify library versions & licensing before production" only |

**Gaps and uncertainty preserved:**
- Neither report measures performance, latency, accuracy or user success for any product. Both are planning inputs.
- HTML §1's "Heavy orchestral templates can tax RAM/CPU", "Steeper conceptual shift", "Tiered score limits" etc. are undocumented trade-off assertions; no source links are given in the HTML file.
- PDF §5's spacing schedule is explicitly "a starting experiment"; the Dunlosky citation supports general technique evidence, not a notation-specific tutorial.
- PDF §4 "Defer … scanned-score recognition, automated audio transcription" is a scope recommendation for a *greenfield browser editor*; it is in direct tension with this repository's purpose (detection/transcription). **Inference (mine):** treat the defer list as a statement about where to spend *new* effort, not as a reason to remove existing capability. This tension is recorded rather than hidden.
- No named author, edition, or collection method for either document.

---

## 5. Direct answer (the short version)

**Both reports argue the same architecture:** one versioned semantic score with stable IDs; validated explicit edit transactions; engraving and playback as derived views of that score; MusicXML/MIDI/PDF as projections with schema *and* semantic-fidelity checks; and a short, gated P0 loop of "create → correct → hear the change → save/reopen → readable sheet music + editable exchange files" (PDF executive recommendation). The PDF adds the engineering contracts, a renderer decision spike, a template contract, a learning-design section and release blockers; the HTML adds the standards vocabulary (SMuFL, MusicXML, MEI), the architecture diagram, four core principles, four template archetypes and four super-learning techniques. The load-bearing bottleneck ideas are the canonical score, written-vs-sounding pitch and exact musical time, the transaction/undo model, the single playback timeline, graceful-degradation warnings, and the release gates. Everything else is a checklist derived from them. **Both are documentation-based; neither justifies a performance claim.**

---

## 6. Optional retrieval and transfer prompts (no answers, no scores, no assessment)

Offered because the request was "deep research" on these files; these are **prompts only**. Nothing here has been answered, graded, scheduled or stored, and no mastery or review result is claimed.

**Retrieval (closed source, from the reports):**
1. Name the five engines in PDF §2 and say, for each, what it consumes and what it emits.
2. State the PDF's template contract verbatim in your own words, including the two ID/style constraints.
3. What are the four named release blockers in PDF §6, and why are they gates rather than backlog items?
4. Which four core principles does HTML §3 list, and which of them is a warning about import behavior?
5. What does the PDF say is *not* established by the Dunlosky et al. citation?

**Explanation / discrimination (changed premise):**
6. Change one rule: suppose the renderer were also the canonical score. Which of the PDF's five engines become impossible or fragile, and why?
7. A score exports MusicXML that validates against the schema but drops a voice. Which two checks from PDF §2/§6 would catch or fail to catch this?
8. Contrast "written pitch" and "sounding pitch" for a B♭ clarinet: which engine owns each, and what breaks if they are conflated?

**Application (to this application, using local code as the resource):**
9. Trace one real edit from an operation in `engine/sc_engine/score_ops.py` through `score_doc.py` normalization/timeline, the OSMD hit mapping in `frontend/src/components/ScoreViewer.tsx`, and the MusicXML writer in `score_xml.py`, without notes — the exercise described in PDF §5.
10. Identify which of the PDF §6 release blockers can currently be tested with the existing engine/backend suites and which need a browser test.

**Transfer (novel scenario, after a delay, unaided):**
11. In an unfamiliar score containing a pickup bar, a cross-bar tie and a B♭ clarinet part, decide how to add one note at beat 3, hear it from bar 9, then export to MusicXML — and state where the edit would be refused, where the pitch would be transposed, and what warning should appear for any unsupported construct.
12. Critique a proposal to add live collaborative editing before the P0 gates are met, using only the PDF's §4/§6 ordering and the HTML's §3 principles.

**Suggested review (manual plan, not a scheduler receipt):** brief retrieval now on C1–C5, a short next-day retrieval on C6–C8, and a cumulative transfer task (items 11–12) about a week later if the earlier items hold. Fragile ideas — written-vs-sounding pitch and graceful degradation — should come earlier. No review was scheduled in any tool.

---

## 7. What was and was not established

| Axis | Status |
| :--- | :--- |
| Recall / explanation / application / transfer | **Not assessed** on any axis — no learner answered anything, no prompts were administered, no delayed check occurred. This document is a distillation, not a learning record. |
| Source coverage | Complete for both supplied files (see §1 receipts). |
| Source verification | Claims attributed to the sources; external links in the PDF's Source notes were **deferred**, so those underlying references are not verified here. |
| Local applicability | Not decided in this document; that is the job of the companion `gap-analysis-2026-12-18-notation-reports.md`. |
