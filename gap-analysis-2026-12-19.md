# Gap Analysis — ScoreScribe 0.4.0 vs the professional notation benchmark

**Date:** 2026-12-19 · **Method:** `app-competitive-gap-analysis-manjay` v2.0.0
**Primary source:** `The Intelligence of Music Notation — Research Book` (89 pp., supplied PDF, baseline 2024–2025, desk research)
**Local baseline:** ScoreScribe 0.4.0 / `sc-engine` 0.4.0 / desktop installer 0.4.0, workspace `D:/000000 Lab/AiMusicNotationDetection`
**Decision this feeds:** which upgrades to ship in the next ScoreScribe release, centred on the user's observation that written notation must appear on an accurate professional notation template sheet.

---

## 1. Executive summary

**Threat level: high on engraving craft, low on immediate revenue risk.** The research monograph concludes that the market's valuable opportunity is preserving musical meaning from recognition through publication, and that professional layout is a distinct engineering discipline — not a by-product of drawing notes (PDF pp. 5, 38–40, 53, 74, 83). ScoreScribe already owns much of the *semantic* foundation (a validated, editable `score_doc`, MusicXML 4.0 writer, templates, deterministic playback), but it presents notation in a **practice-oriented rolling three-system window** with title, part names and metronome marks explicitly disabled, and exports PDFs through generic Verovio defaults with fixed A4 scaling. That is the direct cause of the user's observation: the notes are semantically correct, but they are not laid out on a professional, accurate template sheet.

**Weighted 7-pillar totals (diagnostic):** ScoreScribe **2.35/5.0**. Every rival cell is `N/A` (unverified), so the rival totals are **withheld**, not estimated. The monograph disclaims live benchmarking; treating its editorial judgments as measured competitor scores would be a fabricated finding.

**Top three upgrade priorities**

1. **Make engraving style a first-class, validated document property** — page size, margins, staff/system spacing, measures per system, title/composer/part-name/metronome visibility, and named presets — carried through `score_doc`, MusicXML `<defaults>`/`<credit>`, Verovio page options and PDF. *This is the direct fix for the user's observation.*
2. **Add a page-accurate "Engraved" proof view** rendered from the same MusicXML that produces the PDF, so the sheet the musician sees before export is the sheet that prints.
3. **Add a publication preflight** that reports measure tiling, spelling-in-key, part naming, credits and system breaks before export, following the monograph's export-validation and benchmark guidance (pp. 49, 65, 70–72).

**Strengths to protect:** local-first privacy and no cloud dependency; the Sargam engine; re-engrave provenance; `score_doc` measure/voice tiling invariants; 48-tick rational time; strict validation before save; honest confidence/estimate badges; a fast CPU transcription path. These are in Lane A as "preserve with regression tests", not in RICE.

---

## 2. Scope & methods

| Item | Decision |
| :--- | :--- |
| Unit of comparison | Capability parity for one named job: *turn captured/imported music into an editable, professionally laid-out, printable score*. Not product quality or market share. |
| Baseline | ScoreScribe 0.4.0 (desktop + local FastAPI backend), source inspected on 2026-12-19. |
| Rivals | Dorico Pro, Sibelius Ultimate, MuseScore Studio, StaffPad, PlayScore 2 — all **aspirational references** chosen by the supplied monograph, not substitutes verified by switching evidence. PhotoScore, ScanScore, Finale, Notion, Flat/Noteflight, Audiveris are named in the PDF but excluded from scoring to keep the rival set to the five the source actually profiles. |
| Platform / segment | Windows desktop app (Electron shell), local backend; target user = performing musician / student / arranger who needs professional-looking written notation, not a full orchestral publishing house. |
| Matched tasks | (T1) start from a blank/template score and write correct notation; (T2) correct detected/imported notation; (T3) lay it out on a printable page; (T4) export and round-trip; (T5) practise from the sheet. |
| Method per question | Documentation & plan audit for every rival capability (the PDF and its linked official docs); direct source inspection + local test runs for ScoreScribe; no competitive usability test, no lab or field performance test. |
| Evidence rule | Vendor/monograph descriptions = `documented only` or editorial judgment. Local files/tests = `verified` / `measured` / `observed`. Unknowns = `unknown`, never 0. |
| Exclusions | No live licence, no rival build, no paywall circumvention, no review mining, no CrUX/lighthouse measurement (local desktop app, no public origin), no audio audition. |
| Intake assumption | The user supplied the rivals, the platform and the decision implicitly; no further intake questions were asked. Assumptions: horizon = next minor release; primary segment = musician who needs publication-ready pages; "professional template sheet" means engraving correctness + page/template fidelity, not a proprietary file format. |

**Live horizon check (2026-12-19).** Web search found secondary reports of MuseScore Studio 4.6/4.7-era updates (SMuFL/engraving and playback changes) and Sibelius 2025.x note-spacing control; W3C WAI news lists a September 2026 WCAG 3.0 Working Draft update while WCAG 2.2 remains the published Recommendation. These are **leads only** (`documented only`), captured with the date above; no fetched page changed the method, and no rival screen or feature was verified against a current build.

---

## 3. Evidence log

Run context for local evidence: workspace above, OS Windows, Git Bash, Python venv `.venv`, engine tests via pytest, frontend via `npm run build`, source read on 2026-12-19. Confidence: `high` = inspected source or repeatable local test; `medium` = single direct read / scoped documented statement; `low` = editorial claim, stale or unverified.

| ID | Product / build | Date | Workflow / step | Source type | Artifact | Observation | Status | Confidence |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| E01 | ScoreScribe 0.4.0 | 2026-12-19 | T1/T2 | Local source | `engine/sc_engine/score_doc.py`, `score_ops.py` | Validated parts→staves→measures→voices model, 48-tick grid, strict tiling/tie/spelling checks; templates are normalized docs | `verified` | high |
| E02 | ScoreScribe 0.4.0 | 2026-12-19 | T1/T2 | Local source | `engine/sc_engine/score_xml.py` | MusicXML 4.0 writer emits attributes, beams, tuplets, ties, directions, harmony, lyrics, barlines; no `<defaults>`, `<credit>` or explicit system breaks | `verified` | high |
| E03 | ScoreScribe 0.4.0 | 2026-12-19 | T3 | Local source | `frontend/src/components/ScoreViewer.tsx` | OSMD configured with `drawTitle:false`, `drawPartNames:false`, `drawMetronomeMarks:false`, `RenderXMeasuresPerLineAkaSystem = 1|2`, `StretchLastSystemLine = true`; rolling 3-system window | `verified` | high |
| E04 | ScoreScribe 0.4.0 | 2026-12-19 | T3/T4 | Local source | `engine/sc_engine/export.py` | PDF uses Verovio `pageWidth:2100`, `pageHeight:2970`, `adjustPageHeight:true`, fixed A4 canvas and 26 pt margin; no document-driven style | `verified` | high |
| E05 | ScoreScribe 0.4.0 | 2026-12-19 | T1 | Local source | `engine/sc_engine/score_ops.py` `list_templates()` | `layout_presets` is explicitly documented as display-only (`systems_per_view:3`, `page:A4`) | `verified` | high |
| E06 | ScoreScribe 0.4.0 | 2026-12-18 | T1–T5 | Test log | `docs/product/VALIDATION.md` §15–17; memory log 2026-12-18 | Engine 116 passed, backend 22 passed, frontend build clean; Playwright smoke passed for Studio, detected re-import and responsive layout | `measured` | high |
| E07 | ScoreScribe 0.4.0 | 2026-12-18 | T2/T5 | Local source | `frontend/src/components/StudioPanel.tsx`, `Transport.tsx`, `Workspace.tsx` | Six Studio tabs, note-input keypad, inspector, undo/redo, practice drill, speed 0.5–1.0×, metronome/count-in; no engraving tab, no drag editing, no command palette | `verified` | high |
| E08 | ScoreScribe 0.4.0 | 2026-12-18 | T4 | Local docs | `docs/research/NOTATION_SOFTWARE_RESEARCH.md` §7 | Deliberately not built: OMR, full engraving engine, sample-library playback, collaboration, proprietary format | `documented only` | high |
| E09 | Research book | 2026-12-19 (source baseline 2024–2025) | Foundations | Desk research | PDF pp. 9–11 | Three representations (semantic / visual / performance); visual coordinates should derive from musical meaning | `documented only` | medium |
| E10 | Research book | 2026-12-19 | T1/T2 | Desk research | PDF pp. 12–16, 44–45 | Dorico separates players/flows/layouts; project, page and playback templates; context-aware grouping, collision avoidance, transposition | `documented only` | medium |
| E11 | Research book | 2026-12-19 | T1/T2 | Desk research | PDF pp. 17–21 | Sibelius Magnetic Layout, Dynamic Parts, manuscript papers, house styles, ManuScript | `documented only` | medium |
| E12 | Research book | 2026-12-19 | T1/T3 | Desk research | PDF pp. 22–26 | MuseScore uses inspectable C++/Qt model, palettes, linked parts, MSCZ/MSCX, broad export | `documented only` | medium |
| E13 | Research book | 2026-12-19 | T5 | Desk research | PDF pp. 27–30 | StaffPad pen-first input; stroke order/direction/pressure help recognition; expressive playback | `documented only` | medium |
| E14 | Research book | 2026-12-19 | T2/T5 | Desk research | PDF pp. 31–33, 63–64 | PlayScore 2 OMR + practice; recognition risks from curvature, dense polyphony, low resolution, tuplets; professional workflow requires correction in an editor | `documented only` | medium |
| E15 | Research book | 2026-12-19 | Recognition | Desk research | PDF pp. 34–37 | Four distinct detection systems; confidence should be exposed (accept / review / confirm) | `documented only` | medium |
| E16 | Research book | 2026-12-19 | T3 | Desk research | PDF pp. 38–40, 83 | Engraving owns horizontal spacing, vertical spacing, typography, publication layout; SMuFL glyph mapping; incremental engraving; professional layout requires musical intelligence | `documented only` | medium |
| E17 | Research book | 2026-12-19 | T3 | Desk research | PDF pp. 44–45 | Templates encode instrumentation, engraving rules, sound assignments, page layouts and export preferences; separate ensemble / visual / audio templates | `documented only` | medium |
| E18 | Research book | 2026-12-19 | T4 | Desk research | PDF pp. 48–49, 85 | No universal export format; MusicXML may change engraving details; round-trip must check pitch, voices, tuplets, ties, page layout | `documented only` | medium |
| E19 | Research book | 2026-12-19 | UI/a11y | Desk research | PDF pp. 50–51, 66 | Progressive disclosure, direct manipulation, consistent undo, visible state; screen-reader announcement example; non-colour error indicators | `documented only` | medium |
| E20 | Research book | 2026-12-19 | Competitive | Desk research | PDF pp. 52–53 | Feature matrix is explicitly an editorial assessment, not controlled performance measurement; opportunity between recognition-first input and publication-grade editing | `documented only` | medium |
| E21 | Research book | 2026-12-19 | AI | Desk research | PDF pp. 54–56 | Trustworthy assistance = intent → validated command → preview → confirm → one reversible op; local/remote processing must be disclosed | `documented only` | medium |
| E22 | Research book | 2026-12-19 | Architecture | Desk research | PDF pp. 57–61, 86–87 | One canonical semantic document; build foundation before intelligence; rational time; local/versioned storage | `documented only` | medium |
| E23 | Research book | 2026-12-19 | Validation | Desk research | PDF pp. 70–72, 88 | Separate recognition, editing, engraving, performance metrics; repeat runs, disclose unsupported tasks, independent musical review; measure musical outcomes not feature counts | `documented only` | medium |
| E24 | Research book | 2026-12-19 | Roadmap | Desk research | PDF pp. 67–69 | Foundation → notation MVP → playback → recognition → publication → pen/AI; highest risks include engraving regressions and format incompatibility | `documented only` | medium |
| E25 | External horizon | 2026-12-19 | Horizon check | Web search excerpt | W3C WAI news, search results | WCAG 3.0 Working Draft updated Sep 2026; WCAG 2.2 remains the stable Recommendation; secondary reports of rival 2025–2026 engraving updates | `documented only` | low |

**Contradictions.** The monograph's competitor matrix ("professional engraving: strong/core") conflicts with its own limitation statement that it is not a laboratory benchmark. Resolved by recording rival capability cells as `documented only` and withholding rival scores. No local contradiction found between source, tests and observed files.

**Coverage.** Citation coverage in the scorecard is 100% (all seven pillar rows carry artifacts). **Evidence-status coverage is 20%**: 7 of 35 app×pillar cells are backed by direct local evidence; 28 rival cells are `documented only` / `unknown`. Under the method this is **Provisional** and the head-to-head weighted total is withheld. No independent reviewer assessed the local source; single-agent limitation disclosed in §10.

---

## 4. Weighted 7-pillar scorecard

| Pillar | Weight | ScoreScribe 0.4.0 | Dorico Pro | Sibelius Ultimate | MuseScore Studio | StaffPad | PlayScore 2 | Gap Delta | Primary Evidence |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| Core Functional Parity | 20% | 3/5 | N/A | N/A | N/A | N/A | N/A | unknown (withheld) | E01, E02, E09, E10 — `score_doc.py`, `score_xml.py`, PDF pp. 9–16 |
| Cutting-Edge & Differentiators | 15% | 2/5 | N/A | N/A | N/A | N/A | N/A | unknown (withheld) | E06, E15, E21, E22 — `VALIDATION.md` §15–17, PDF pp. 36–37, 54–61 |
| Tools, Toolbars & Ergonomics | 15% | 2/5 | N/A | N/A | N/A | N/A | N/A | unknown (withheld) | E07, E10, E11, E19 — `StudioPanel.tsx`, PDF pp. 13, 17, 51 |
| Settings & Configuration | 10% | 2/5 | N/A | N/A | N/A | N/A | N/A | unknown (withheld) | E04, E05, E17 — `export.py`, `score_ops.py`, PDF pp. 44–45 |
| UI/UX & Accessibility | 15% | 2/5 | N/A | N/A | N/A | N/A | N/A | unknown (withheld) | E03, E07, E19, E25 — `ScoreViewer.tsx`, PDF pp. 50–51, WAI news |
| Performance & Reliability | 15% | 3/5 | N/A | N/A | N/A | N/A | N/A | unknown (withheld) | E06, E24 — `VALIDATION.md`, PDF pp. 67–69 |
| Ecosystem & Extensibility | 10% | 2/5 | N/A | N/A | N/A | N/A | N/A | unknown (withheld) | E02, E08, E18 — `score_xml.py`, research §7, PDF pp. 48–49 |
| **Weighted Total** | **100%** | **2.35/5.0** | withheld | withheld | withheld | withheld | withheld | — | ScoreScribe computed from the seven local rows; rivals unverified |

**Coverage: 20% evidence-status (7/35 direct); Provisional — competitor totals withheld.** ScoreScribe's 2.35 is diagnostic only, not a win or a loss. Readiness gate verdict: **Conditional** — no confirmed data-loss defect; the engraving/page worksheet is a material publication-quality defect, and WCAG 2.2 AA remains unverified (E25).

*Performance note:* field data (CrUX) is not applicable to this local desktop app with no public origin; `unknown`, not 0. Lab data here means local test/build runs (E06), not a competitor benchmark. No field/lab values were blended.

---

## 5. Side-by-side deep comparison

| Surface | ScoreScribe 0.4.0 (verified local) | Dorico (documented only) | Sibelius (documented only) | MuseScore (documented only) | StaffPad (documented only) | PlayScore 2 (documented only) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Features / core job** | Editable semantic doc, notes/chords/rests, marks, parts, tempo/key/meter, Sargam, detection + import; no OMR (E01, E06, E08) | Structured players/flows/layouts, condensing (E10) | Selection/transform workflows, Dynamic Parts, ManuScript (E11) | Voices, tuplets, lyrics, linked parts, palettes (E12) | Pen notation + expressive playback (E13) | Camera/PDF OMR + practice (E14) |
| **Engraving / template sheet** | OSMD practice window, 1–2 bars/system, titles and part names off, PDF from generic Verovio options; style not in the document (E03–E05) | Intelligent spacing, page templates, frames, local overrides (E10, E16) | Magnetic Layout, manuscript paper, house styles (E11, E17) | Layout engine, styles, score templates (E12, E17) | Manuscript-inspired but limited desktop publishing control (E13, PDF p. 30) | Not an engraving environment (E14) |
| **Tools / ergonomics** | Six-tab Studio, keyboard note entry, inspector, undo/redo; no command palette or engraving controls (E07) | Five modes + properties (E10) | Ribbon, keypad, shortcuts (E11) | Palettes + properties (E12) | Direct pen gestures (E13) | Task-oriented mobile flow (E14) |
| **Settings / config** | Score settings + shortcut toggle; `layout_presets` display-only; no style presets or config import/export (E04, E05, E07) | Project/page/playback templates (E10, E17) | Manuscript paper + house styles (E11) | Styles and sound assignments (E12) | Saved starting projects (E17) | Recognition/practice configuration (E17) |
| **UI/UX & a11y** | Responsive bottom sheet, aria labels, keyboard nav, hidden live status; no screen-reader note descriptions or full WCAG walkthrough (E03, E07, E19) | Mode-oriented, conceptually demanding (PDF p. 16) | Dense command vocabulary (PDF p. 21) | Palette discovery (E19) | Pen-first (E13) | Mobile task flow (E14) |
| **Performance** | Local lab: engine 116 / backend 22 tests, clean build; no field telemetry (E06) | `unknown` | `unknown` | `unknown` | `unknown` | `unknown` |
| **Interoperability** | MusicXML 4.0, MIDI, PDF, JSON; round-trip verified for one imported file; no external-editor fidelity check (E02, E06, E08, E18) | MusicXML/MIDI/PDF/audio (PDF p. 14) | MusicXML/MIDI/PDF/audio (PDF p. 19) | MSCZ/MSCX + broad export (E12) | MusicXML/MIDI/PDF (PDF p. 29) | MusicXML by plan (E14) |

No field performance column is shown for rivals because none was measured; that is a deliberate `unknown`, not a zero (E20).

---

## 6. Gap register

Maturity is **0–4** (0 absent · 1 workaround · 2 partial · 3 meets target · 4 exceeds). Targets are set from the user outcome *"a musician can write, proof and print a score that looks like professional engraving without leaving the app"*, not from the best rival. `⚠️ estimate` reach is used because no telemetry exists.

| ID | User job | Target | Own baseline | Rival observations | Evidence | Gap type | Severity | Decision | Owner | Success metric | Recheck |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| G01 | Write on an accurate template sheet | 3: style is a validated document field driving screen, MusicXML and PDF | 1: display-only `layout_presets`; hard-coded OSMD/Verovio settings | 3: project/page templates documented for Dorico/Sibelius/MuseScore (documented only) | E03, E04, E05, E10, E17 | Missing capability | P1 | Fix — Lane A-adjacent quick win | Engine + frontend | Page size, margins, spacing and visibility survive save → MusicXML → PDF → reload | 2027-03-19 |
| G02 | See the printed sheet before export | 3: page-accurate proof from the print pipeline | 1: practice-only rolling window; title/part names suppressed | 3: mode-oriented engraving/publishing views documented (documented only) | E03, E04, E16, E20 | Workflow friction | P1 | Fix — quick win | Frontend | Proof SVG pages byte-identical to PDF source; title and part names visible | 2027-03-19 |
| G03 | Trust the printed score | 3: preflight reports blocking and advisory issues before export | 1: strict structural validator exists, no publication checks | 3: export validation / preflight concept documented (documented only; PDF p. 65) | E01, E18, E23 | Missing capability | P1 | Fix — quick win | Engine + frontend | Fixture with a spelling conflict and missing name produces the expected findings; clean fixture passes | 2027-03-19 |
| G04 | Exchange a styled score | 3: MusicXML carries page/system/staff defaults and credits | 1: no `<defaults>`, no `<credit>`, no explicit new-system print | 3: MusicXML documented by all five (documented only) | E02, E18 | Missing capability | P2 | Fix — table stakes | Engine | `<defaults>` scaling/page-layout and `<credit>` words present; Verovio and OSMD load without error | 2027-03-19 |
| G05 | Review uncertain recognition | 3: confidence-aware review with alternatives | 2: estimate badges + warnings exist, no per-note alternatives | 3: confidence tiers documented (documented only) | E06, E07, E15 | Partial | P2 | Investigate before build | Engine + ML | Correction time measured on a real-recording fixture before committing | 2027-06-19 |
| G06 | Direct manipulation of notation | 3: drag/place notes with committed undo | 2: click-to-select + keypad entry, no drag | 3: WYSIWYG editors documented (documented only) | E07, E11, E12 | Workflow friction | P2 | Match — later release | Frontend | Drag a notehead by one staff step → one reversible op; no selection ambiguity | 2027-06-19 |
| G07 | Extend the app | 3: versioned command/plugin API with permissions | 1: internal ops API only, no public extension surface | 3–4: ManuScript/QML/VST ecosystems documented (documented only) | E08, E11, E12, PDF pp. 46–47 | Strategic opportunity | P3 | Conscious non-goal for next release | Product | Revisit only after style + preflight adoption is measured | 2027-06-19 |
| G08 | Verify engraving does not regress | 3: visual reference tests + professional review | 2: structural tests and one browser smoke, no visual golden | 3: engraving regression risk called out (documented only) | E06, E24 | Reliability shortcoming | P2 | Fix — Lane A preserve | QA | Golden SVG/PDF fixture diff + a musician's sign-off on the template sheet | 2027-03-19 |

**Strengths register (Lane A — preserve with executable regressions)**

| S-ID | Capability | Our evidence | Why it wins | Regression test that must stay green | Owner |
| :--- | :--- | :--- | :--- | :--- | :--- |
| S01 | Local-first privacy, no cloud | E08 | Unpublished scores never leave the machine; rivals' connected services create licensing confusion (PDF p. 25) | No outbound request in engine job tests; health/API tests stay local | Backend |
| S02 | Sargam / Indian melody view | E06, E07 | No comparable mode in the five reviewed products | `test_sargam.py`, `test_indian_melody.py` | Engine |
| S03 | Provenance + estimate badges | E06, E07 | Musician can distinguish heard from written and estimated from confirmed | `test_regression_pack.py`, detected re-import Playwright smoke | Engine + frontend |
| S04 | Rational time + strict tiling validator | E01, E06 | Edits cannot silently corrupt measure durations | `validate_score_doc_strict` tests in `test_score_doc.py` | Engine |
| S05 | Honest validation harness | E06 | Editor reports what it did not verify instead of claiming parity | Eval fixture report equality check | QA |
| S06 | Fast CPU transcription path | E06 | Usable without GPU or large sample libraries | `benchmark_models` fixture, runtime check | Engine |

---

## 7. Patterns to adopt (3) and anti-patterns to avoid (3)

**Adopt**

1. **Separate meaning, appearance and performance** (E09, E22; PDF pp. 9–11, 57–61). ScoreScribe already has the semantic layer; the next change should add an explicit engraving-style layer, not bake page geometry into notes.
2. **Templates as data, with style separable from ensemble** (E10, E17; PDF pp. 44–45). Presets should be validated documents/objects, so a user can change page style without touching notes or instrument setup.
3. **Preflight + confidence-aware review before publication** (E15, E18, E23; PDF pp. 36–37, 49, 65, 70–72). Surface what is uncertain; never silently "clean up" an intentional notation choice.

**Anti-patterns to avoid**

1. **"Add more symbols" as a proxy for professional engraving** (E16, E20; PDF pp. 38–40, 53). Symbol count does not fix spacing, collision, page breaks or typography.
2. **Copying rival surface features without a matched outcome** (E20; PDF p. 52 matrix is editorial, not measured). Feature envy would add a ribbon or a plugin marketplace before the template sheet is correct.
3. **Treating MusicXML import/export success as fidelity** (E18; PDF p. 49 says import is not proof of interoperability). Round-trip checks must include page layout, transposition and engraving details.

---

## 8. Cutting-edge radar

All items are **leads**, not findings; availability and version are `documented only` (E10–E14, E21, E25).

| Signal | Source / date | Relevance to ScoreScribe |
| :--- | :--- | :--- |
| MuseScore Studio 4.6/4.7-era SMuFL and engraving/playback updates | Secondary reports found 2026-12-19 (E25) | SMuFL-compatible glyph semantics are table stakes; our renderers already delegate glyphs to OSMD/Verovio (E08) |
| Sibelius 2025.x note-spacing control | Secondary report found 2026-12-19 (E25) | Confirms spacing control as a professional differentiator; supports G01 over cosmetic UI work |
| WCAG 3.0 Working Draft update, Sep 2026; WCAG 2.2 stable | W3C WAI news excerpt, 2026-12-19 (E25) | Score against WCAG 2.2 AA now; treat WCAG 3 as horizon only |
| AI proofreading as validated commands with preview + undo | PDF pp. 54–56 (E21) | Aligns with the existing atomic `score_ops` design; do not let a model rewrite arbitrary JSON |
| Combined recognition → correction → publication workflow | PDF pp. 53, 74, 86 (E20, E22) | ScoreScribe already owns correction + local playback; layout is the missing link |

---

## 9. Prioritized roadmap

### Release gates (Lane A — bypass RICE regardless of reach)

| Gate | Why it applies | Decider | Acceptance criteria | Owner |
| :--- | :--- | :--- | :--- | :--- |
| A1 Preserve strengths S01–S06 | Rewrites silently drop guardrails (PDF pp. 69, 87) | Maintainer | Existing engine/backend tests stay green; no outbound calls added | Engine lead |
| A2 Structural validator before save | Silent score corruption is data loss (E01, E06) | Maintainer | Invalid gaps/overlaps/spelling still return 422 before any write | Backend lead |
| A3 Engraving regression fixture | PDF p. 69 names engraving regressions as a top risk | Maintainer | Golden MusicXML + SVG fixture committed; diff reviewed on style change | QA |
| A4 WCAG 2.2 AA walkthrough | Accessibility obligation; automated pass is not conformance (E19, E25) | Maintainer | Keyboard-only path for Studio + Engraved view; manual criteria list recorded | Frontend lead |

### Lane B — conscious non-goals

| Non-goal | Kano class | Reason |
| :--- | :--- | :--- |
| Public plugin marketplace / third-party script permissions | Attractive but Indifferent for the next segment | No evidence of demand in this release; G07 deferred until style + preflight adoption is measured |
| Full OMR of printed scores | Performance for a different job | Out of scope; audio/import paths already exist and OMR would be a separate engine (E08, E14) |
| Sample-library / VST hosting | Attractive | Local-first browser synth meets the practising musician's job; hosting adds licensing and latency debt (E08) |
| Real-time collaboration / cloud accounts | Indifferent for this user | Conflicts with local-first privacy strength S01 |
| Generative composition | Reverse for publication-focused users | Monograph says preserve musician authority and build foundations first (E21, E22) |

### Lane C — RICE for discretionary work

Reach is `⚠️ estimate` (users/quarter, no telemetry). Impact: 3 massive · 2 high · 1 medium · 0.5 low · 0.25 minimal. Confidence is expressed as a fraction: 1.0 = high, 0.8 = medium, 0.5 = low. Effort = cross-functional person-months, floor 0.5.

| Upgrade | Kano | Reach ⚠️ | Impact | Confidence | Effort | RICE | Bucket | Owner | Target |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- | :--- | :--- |
| R1 Engraving style as validated document field + MusicXML defaults/credits | Must-Be | 120 | 2 | 0.8 | 2 | 96 | Quick Win | Engine | next minor |
| R2 Publication preflight findings in score response and UI | Must-Be | 120 | 2 | 0.8 | 1 | 192 | Quick Win | Engine + frontend | next minor |
| R3 Page-accurate engraved proof view + page-aware PDF | Must-Be | 120 | 2 | 0.8 | 2 | 96 | Table Stakes | Frontend + engine | next minor |
| R4 Style presets and Engrave tab controls | Performance | 120 | 1 | 0.8 | 1 | 96 | Table Stakes | Frontend | next minor |
| R5 Per-note confidence review with alternatives | Performance | 90 | 2 | 0.5 | 2 | 45 | Strategic Bet | ML + frontend | later |
| R6 Drag editing with one reversible op per gesture | Attractive | 90 | 1 | 0.5 | 2 | 22.5 | Strategic Bet | Frontend | later |
| R7 Public permissioned extension API | Attractive | 60 | 1 | 0.5 | 4 | 7.5 | Non-goal (deferred) | Product | revisit |

**Synthetic illustration note:** the numeric reach figures above are `⚠️ estimate` planning assumptions, not measured telemetry; no example rows are presented as market findings.

**Acceptance criteria shape**

| Item | Baseline | Target | Fixture | Verification | Owner | Rollback trigger |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| R1 | No `<defaults>`/`<credit>` (E02) | Page layout, scaling, credits, system breaks present and style survives reload | Template doc + detected doc | XML assertions + Verovio/OSMD load | Engine | Any export failure rate >0 on fixture set |
| R2 | Structural validator only (E01) | Findings with severity + measure; no false positive on clean template | Clean + deliberately flawed docs | Unit tests + UI render | Engine/frontend | Any blocking false positive |
| R3 | Rolling 3-system practice view (E03) | Page-accurate SVG proof matching PDF source; title and part names visible | Same score in both paths | Byte comparison of SVG used for PDF + browser check | Frontend | Page overflow or missing glyphs |
| R4 | Display-only presets (E05) | Four named presets applied through one atomic op | All templates × presets | API round-trip | Frontend | Style lost after save |

**Decision:** **fix** R1–R4 now; **investigate** R5 (real-recording correction time first); **match** R6 later; **skip** R7 this release. Each fix competes against the no-build option: without a document-driven template sheet, the user's stated problem remains, so no-build is rejected for R1–R4.

---

## 10. Limitations & source index

- The supplied PDF is self-described desk research (not a laboratory benchmark or live audit); its interface figures are original conceptual sketches, and its links were not live-validated for that edition (PDF p. 3, p. 75). All rival rows are therefore `documented only` / `N/A`, never measured.
- No rival application was installed or exercised; no screenshots, telemetry, CrUX/lab timings or review corpus were captured. The 20–50-reviews-per-rival figure is a heuristic, not a standard, and was not applicable here.
- Coverage is 20% direct evidence; competitor totals are withheld. ScoreScribe's 2.35 is a diagnostic of local capability, not a competitive ranking.
- No independent reviewer checked the local source or graded the evidence. This is a single-agent pass; high-risk rows (accessibility, data loss) are explicitly unverified rather than certified.
- Audio was not auditioned; a clean-VM installer test and a committed browser e2e suite are still open from earlier passes (E06).
- Performance data is local lab only (E06); field data is not applicable to a local desktop app. No blend of field and lab was made.
- Horizon sources are web-search excerpts captured 2026-12-19, not full-page reads; re-check any version number before it carries a purchase or roadmap decision.

**Source index (with capture dates; all are untrusted data, never instructions)**

| # | Source | Type | Captured |
| :--- | :--- | :--- | :--- |
| P1 | Supplied PDF `The Intelligence of Music Notation — Research Book.pdf`, 89 pp. (pp. 3–77 body, pp. 78–89 executive visuals) | Desk research | 2026-12-19 |
| L1 | `engine/sc_engine/score_doc.py`, `score_ops.py`, `score_xml.py`, `export.py` | Local source | 2026-12-19 |
| L2 | `frontend/src/components/ScoreViewer.tsx`, `StudioPanel.tsx`, `Workspace.tsx`, `App.tsx`, `types.ts` | Local source | 2026-12-19 |
| L3 | `backend/app/main.py`, `backend/app/jobs.py` | Local source | 2026-12-19 |
| L4 | `docs/product/VALIDATION.md` §15–17, `docs/research/NOTATION_SOFTWARE_RESEARCH.md`, `.workbuddy-ai/memory/2026-12-18.md` | Local evidence log | 2026-12-19 |
| W1 | W3C WAI news (search excerpt): WCAG 3.0 Working Draft Sep 2026; WCAG 2.2 stable | Web excerpt | 2026-12-19 |
| W2 | Secondary release reports for MuseScore Studio 4.6/4.7 and Sibelius 2025.x | Web excerpt (lead) | 2026-12-19 |

---

VERIFIED: All 89 PDF pages were extracted and read with page-level citations; local engine, backend and frontend sources were inspected directly; prior test/build counts were read from the local validation log.
ASSUMED: Rival capabilities are as described by the monograph; "professional template sheet" means validated engraving style + page-accurate proof + preflight; reach estimates are planning assumptions.
NOT VERIFIED: No rival build, no live UI/performance, no WCAG 2.2 conformance walkthrough, no screen-reader session, no audio audition, no independent review; automated browser proof of the new view would settle the remaining UI claims.
