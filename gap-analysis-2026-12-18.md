# ScoreScribe — Core-Engine Competitive Gap Analysis

**Report date:** 2026-12-18 · **Baseline:** ScoreScribe 0.3.0 (sc-engine 0.2.0, desktop 0.3.0) · **Rivals:** AnthemScore 6, Klangio (Transcription Studio / Piano2Notes), Songscription, Moises, ScoreCloud · **Decision:** v0.4–v0.5 upgrade and engine-integration roadmap · **Evidence mode:** desk research (user-confirmed intake)

---

## 1. Executive Summary

**Threat level: HIGH.** ScoreScribe has a genuinely differentiated core (local-first privacy, a Sargam/Indian notation engine no rival ships, re-engrave-without-re-detection, event-level traceability) but sits **last on Core Functional Parity** among the six products: it transcribes solo piano and monophonic melody only, its note-offset quality is below its own provisional target (0.478 vs 0.70, E01), and none of its accuracy numbers have been validated on real recordings (E01, E05). Meanwhile AnthemScore shipped five releases between May and November 2026 adding a new neural beat/meter network, swing detection, chord symbols, instrument detection and arrangement difficulty (E09), and Klangio published a 130-clip benchmark in which its engine leads every rival on score-level F1 (E13).

**Weighted scorecard (diagnostic, desk research, 1–5 per pillar):** ScoreScribe **2.85** · AnthemScore **3.75** · Klangio **4.45** · Songscription **3.65** · Moises **4.15** · ScoreCloud **3.50**. Coverage is **17% direct-evidence** (7/42 cells verified/measured/observed; the other 35/42 are documented only) — the report is **Provisional** and the weighted totals are withheld from decision use under the coverage gate (see §4).

**Top 3 upgrade priorities (engine-level):**
1. **Offset/duration accuracy + real-recording validation gate** — raise onset+offset F1 to ≥ 0.70 on held-out eval and measure real recordings before any GA accuracy claim (G02, G03; E01, E13, E21).
2. **Key/meter hints + ambiguity flags + whole-song rhythm fitting** — the cheapest accuracy lift in the category: Klangio's key accuracy goes 49% → 100% and time-signature 92% → 98% when the user supplies hints (E13); AnthemScore fits beats and notes across the whole song and writes swing as eighths (E09).
3. **Score-level editing + practice playback** — ScoreScribe edits through an event list and cannot select a notehead (E07); every rival offers direct score editing, slow-down without pitch change, or both (E08, E09, E14, E16).

**Strengths to protect (do not regress):** local-first privacy (S01), Sargam sheet engine (S02), re-engrave without re-detection (S03), event traceability and score-MIDI/performance-MIDI split (S04), measured CPU throughput 0.185× realtime (S05), honest validation disclosure and reproducible eval harness (S06), local REST API + `sscribe` CLI (S07).

**What to do first:** ship the four v0.4 quick wins (hints + ambiguity flags; practice playback; auto hand separation; Sargam real-recording validation), close the two Lane A gates (real-recording validation, accessibility walkthrough), and start the offset-aware backend trial with a kill criterion.

---

## 2. Scope & Methods

### 2.1 Decision, horizon, segment, platform

| Item | Value |
| :--- | :--- |
| Decision | Which competitor core-engine capabilities to integrate or match in ScoreScribe v0.4–v0.5 (next 1–2 releases, ~30–90 days) |
| Horizon | Releases v0.4.0 (quick wins), v0.5.0 (table stakes), v0.6.0+ (strategic bets) |
| Segment | Prosumer musicians: pianists, music students and teachers, Indian classical learners; single-user desktop |
| Platform | Windows 11 desktop (Electron) + local web UI on 127.0.0.1; CPU only; offline |
| Unit of comparison | Capability parity for one named job: **audio recording → readable, editable, exportable score** |

### 2.2 Rival set (user-confirmed top 5) and classification

| Rival | Class | Core engine claim | Why it is in the set | Threat |
| :--- | :--- | :--- | :--- | :--- |
| AnthemScore 6 | Direct substitute (desktop, one-time purchase) | In-house ML detects notes, percussion, beats and instruments; new neural network for beat/downbeat/time signature (6.2.0) (E08, E09) | Same job, same desktop buyer, strongest editing depth | High — closest direct rival on workflow |
| Klangio (Transcription Studio / Piano2Notes) | Direct substitute (cloud + mobile + plugin) | Instrument-specific cloud models, 25+ instruments, multi-instrument full songs, choir beta, since 2018 (E11, E13) | Category benchmark on accuracy, breadth, ecosystem | **Primary threat** — leads score F1 and ecosystem |
| Songscription | Direct substitute (cloud web) | Research-derived model (Beyer / Dai) with OMR input, tabs, piano roll, Annie AI editor, trills/staccato (E14, E28) | Strongest solo-piano raw-note F1 tie and most polished AI-assisted review | High |
| Moises | Indirect substitute (practice/stem platform) | 27 stem types, chord/key/BPM/lyrics detection, no notation engine (E16, E17) | Huge installed base (80M+ claimed, E24); wins the practice workflow without producing a score | Medium for notation, high for mindshare |
| ScoreCloud (Studio / Songwriter / Express) | Direct substitute (desktop + iOS + cloud) | Real-time polyphonic audio recognition (20 years research); Songwriter separates voice+instrument into a lead sheet with lyrics and chords (E18, E19) | Same job with live-input and lead-sheet angle | Medium |
| Status quo | The real alternative | Manual transcription, or free single-model tools (Basic Pitch web) plus a notation editor | What most users do instead of buying | Baseline for RICE reach assumptions |

**Aspirational references (not in the scored set):** MuseScore (notation ecosystem and MusicXML round-trip standard), open-source engines MuScriptor, YourMT3+ and ByteDance high-resolution piano transcription (E21, E13, E04).

### 2.3 Matched core tasks (the jobs a user would switch for)

1. First value: upload a solo-piano recording and get a readable score in under 5 minutes.
2. Recurring core job: correct wrong notes/rhythm in the score and re-export.
3. Power-user job: control key, meter, tempo, pickup, grid and triplets; re-engrave without re-running detection.
4. Adjacent job: turn a mixed song or a melody recording into a part (piano, melody, lead sheet).
5. Failure recovery: cancel, retry, restart with an interrupted job.
6. Export/migration: MusicXML, PDF, score MIDI, performance MIDI; round-trip into MuseScore-class editors.

### 2.4 Method per question

| Question | Method | Evidence | Cannot establish |
| :--- | :--- | :--- | :--- |
| Capability availability, limits, tiers | Documentation and plan audit (official sites, changelogs, pricing) | E08–E22, E24, E25 | Actual usability or account-specific rollout |
| Relative accuracy of engines | Secondary analysis of the vendor-authored Klangio 2026 benchmark + own measured eval artifacts | E01–E03, E13 | Head-to-head accuracy on matched recordings (no lab run) |
| Ergonomics and editing depth | Desk review of documented flows + own local validation notes | E07, E08, E09, E11, E14, E16 | Whether real users succeed; click counts not measured for rivals |
| Speed and latency | Own measured local runtime; vendor-reported cloud latency | E02, E13 | Field telemetry for any product (all `unknown`) |
| Demand for a gap | Not collected — no telemetry, no interviews | — | Whether copying a rival changes a user outcome |

### 2.5 Availability, exclusions, assumptions

- Every rival capability row is **documented only** (vendor states it; not reproduced). Own-product rows are **measured** or **observed** on the local build.
- Review mining was attempted but Trustpilot blocked automated fetch (E23); the 20–50-reviews heuristic was **not** met. Review themes are `unknown` for all rivals.
- Excluded: live trials, purchases, account creation, paywall circumvention, mobile installs, MuseScore/DAW notation apps (not transcription products), Chinese-market tools outside the user-confirmed set.
- Assumptions recorded: baseline is ScoreScribe 0.3.0 / sc-engine 0.2.0; prices are quoted in the currency displayed at capture (SGD/USD) and not converted; RICE Reach values are ⚠️ estimates because ScoreScribe has no telemetry; the Klangio benchmark is treated as a vendor lead (medium confidence).

---

## 3. Evidence Log

| ID | Product / build (plan, role, region) | Date | Source type | Artifact / URL | Observation | Confidence | Contradictions / limits |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| E01 | ScoreScribe 0.3.0 / sc-engine 0.2.0 (local build) | 2026-12-17 | measured | engine/fixtures/eval_report.json · README.md §Measured results | Held-out synthetic eval (6 fixtures): pitch+onset P 0.9139 / R 0.8383 / F1 0.8745; onset+offset P 0.5247 / R 0.4398 / F1 0.4785; tolerances 50 ms onset, 50 ms offset, 20% offset ratio; BPM 4/5, meter 4/6, key 4/6 | high | Offset target F1 ≥ 0.70 missed; synthetic fixtures only |
| E02 | ScoreScribe 0.3.0 (local build) | 2026-12-17 | measured | engine/fixtures/runtime_check.json · README.md | 15.29 s transcribe for 82.55 s eval audio (incl. 6.29 s warm-up); demo full pipeline 9.60 s for 22.1 s audio; CPU, 16 threads | high | Single machine; no large-file stress test |
| E03 | ScoreScribe Indian melody (SwiftF0 0.3.0) | 2026-12-17 | measured | engine/fixtures/indian_report.json · README.md | 2 synthetic Sargam fixtures, 30 notes: pitch+onset F1 1.0, onset+offset F1 0.933, BPM/meter/key 2/2 | medium | Clean additive tones; real Indian recordings unvalidated |
| E04 | ScoreScribe 0.3.0 docs (public README) | 2026-12-17 | observed | README.md (scope, limitations, API, licences) | Solo piano + monophonic melody; Sargam sheet; exports MusicXML, PDF, score MIDI, performance MIDI; out of scope: stems, mixes, transposition, chord symbols, raga; ByteDance checkpoint URL returned HTTP 500 | high | Self-reported; code inventory confirms module list (E27) |
| E05 | ScoreScribe 0.3.0 validation notes | 2026-12-17 | observed | docs/product/PROGRESS.md · docs/product/VALIDATION.md | Cancel/retry and restart recovery untested; installer unsigned, not tested on clean PC; browser checks via DOM-triggered events; no keyboard-only or screen-reader test; audio not auditioned | high | Same author as build; no independent QA |
| E06 | ScoreScribe backend + CLI | 2026-12-17 | observed | backend/app/main.py, jobs.py · engine/sc_engine/cli.py · README.md API summary | Local FastAPI API: health, jobs, sargam, reengrave, cancel, retry, delete, allowlisted files, media Range; `sscribe` CLI; single background worker; no auth/TLS; no telemetry | high | Single-user local server by design |
| E07 | ScoreScribe pianist-view UI | 2026-12-17 | observed | docs/research/PIANIST_VIEW_UX.md · VALIDATION.md §10–11 | Three-line rolling score window; contrast raised ≥4.5:1; 44 px targets; reduced-motion rules; layouts checked 320–1440 px; notes edited via event list; notehead click does not select a note | medium | DOM-triggered interactions only; no real pointer or screen-reader pass |
| E08 | AnthemScore 6 (public site, not signed in) | 2026-12-18 | documented only | https://www.lunaverus.com/ | ML detects notes, percussion, beats, instruments; instrument-specific formatting (key, range, staff, tablature); PDF, MusicXML, MIDI; one-time purchase; Windows, Mac, Linux; trial limited to 30 s per song and 100 transcriptions | high | Vendor claims |
| E09 | AnthemScore 6 version history | 2026-12-18 | documented only | https://www.lunaverus.com/versionHistory | 6.0.0 (2026-05-07) accuracy/speed slider, drum detection; 6.2.0 (2026-09-04) new neural network for beat/downbeat/time signature, time-signature changes, compound meters, chord symbols, arrangement difficulty, auto left/right hand; 6.3.0 (2026-09-29) swing detection, rolled chords, 8va/clef changes; 6.4.0 (2026-11-16) better melody detection, text notes, mute groups | high | Vendor changelog; performance not independently verified |
| E10 | AnthemScore purchase page | 2026-12-18 | documented only | https://www.lunaverus.com/purchase | Lite SGD44.90 (PDF only); Professional SGD60.38 (PDF, MIDI, MusicXML, ASDT; full note editing); Studio SGD153.26 (batch, lifetime updates) | high | Prices as displayed for the capture locale |
| E11 | Klangio (public site) | 2026-12-18 | documented only | https://klang.io/ · https://klang.io/transcription-studio/ | 25+ instruments; modes (solo, full songs, rock, ensembles, arrangements, lead sheets); export PDF, MIDI quantized or unquantized, MusicXML, Guitar Pro, LilyPond; browser editor; plugin for Logic/Ableton/FL Studio; API; bulk; Scan2Notes; 1.7M+ users; 15M+ transcriptions; engine since 2018; choir beta | high | Vendor claims |
| E12 | Klangio pricing | 2026-12-18 | documented only | https://klang.io/transcription-studio/ | Free 30 s; Pro $5.83/month annual (list $8.33), 50 transcriptions/month, 15 min; Ultimate $8.75/month annual (list $12.50), 250/month, plugin | high | Winter sale −30% active at capture |
| E13 | Klangio-authored benchmark 2026 | 2026-10-22 | documented only | https://klang.io/blog/music-transcription-benchmark-2026/ | 130 one-minute clips, 13 sets: Score F1 Klangio 0.67, Songscription 0.47, AnthemScore 0.43, MuScriptor 0.29, YourMT3+ 0.19; raw note F1 (100 ms) 0.82 / 0.77 / 0.76 / 0.73 / 0.72; score-note F1 0.78 / 0.44 / 0.64 / 0.14 / 0.08; bar F1 0.72 / 0.47 / 0.47; time-signature 92% / 78% / 85%; Klangio key 49% → 100% and time-sig 92% → 98% with hints; median 7 s per 1-min clip (RTF 0.3); Songscription median 31 s | medium | Authored by Klangio, ranks Klangio first; Moises and ScoreCloud not included |
| E14 | Songscription (public site) | 2026-12-18 | documented only | https://songscription.ai/ | Inputs: audio, video, YouTube/Instagram/TikTok link, microphone, PDF/photo of sheet music, MusicXML/MIDI; outputs: sheet music, piano roll, guitar tabs (standard tuning); trills, staccato; Annie AI editor; automatic piano fingering; arrange for piano at level; export MIDI, MusicXML, PDF, Guitar Pro | high | Vendor claims |
| E15 | Songscription pricing | 2026-12-18 | documented only | https://songscription.ai/pricing | Free: 30 s per song, 1 OMR page/day, Annie Mini; Plus $8.33/month annual ($99.90/yr), 600 credits (60 min audio, 120 Mini pages, 20 Studio pages); Pro $24.99/month ($299.90/yr), 3,000 credits; Enterprise API and bulk | high | Plans page updated 2026-12-18 |
| E16 | Moises (public site) | 2026-12-18 | documented only | https://moises.ai/ · https://moises.ai/features/ | 27 stem types; stem separation; chords and lyrics view; capo mode; key and chord detection; smart metronome; pitch and transpose; AI Studio; Moises Studio real-time collaboration; voice conversion; mastering; video recording; DAW plugin; no notation or sheet-music feature listed | high | Vendor claims |
| E17 | Moises pricing and details (secondary) | 2026-12-18 | documented only | https://www.stork.ai/en/moises-ai (citing App Store listing) | Free 5 uploads/month, 5 min; Premium $5.99/month ($39.99/yr), 20 min, 5 instruments; Pro $29.99/month, Hi-Fi models, drum parts, VST; Moi assistant; API via Music.AI | medium | Secondary source; web prices require login |
| E18 | ScoreCloud (public site) | 2026-12-18 | documented only | https://scorecloud.com/ | Studio: audio and MIDI transcription, multi-staff, articulations, dynamics, repeats, lyrics, chord symbols, MusicXML/MIDI/PDF export, share links; Songwriter: MP3/YouTube/live take → lead sheet with melody, lyrics, chords, separation, backing styles; Express iOS; Free 10 songs; Plus $5.99/month; Songwriter $11.99/month; Pro $20.99/month | high | Vendor claims |
| E19 | ScoreCloud Studio and Songwriter pages | 2026-12-18 | documented only | https://scorecloud.com/studio/ · https://scorecloud.com/songwriter/ | 20 years research; real-time polyphonic audio recognition; AI separates audio, transcribes lyrics, combines into lead sheet; Windows and Mac | high | Vendor claims |
| E20 | Piano2Notes page (Klangio) | 2026-12-18 | documented only | https://piano2notes.com/ | Hand separation, clef changes, arrangement difficulty, edit mode in desktop browser, piano roll, playback original or synthesized, iOS and Android, 15 min / 100 MB limits, 5 min in-app recording, free 30 s preview PDF | high | Vendor claims |
| E21 | MuScriptor (Kyutai, Mirelo, IRCAM) | 2026-12-18 | documented only | arXiv:2607.08168 · Baidu Baike entry | Open-source multi-instrument transcription, 60M/100M/300M/1.3B parameters, DSynth ~1.45M MIDI files, DReal ~170k recordings (>11k hours); July 2026 | medium | Secondary summaries; benchmark run by Klangio (E13) |
| E22 | AnthemScore 6.2.0 changelog line | 2026-12-18 | documented only | https://www.lunaverus.com/versionHistory | "Link an AnthemScore Web subscription to use the desktop app at no extra cost" | medium | Web product details not captured |
| E23 | Review-mining attempt | 2026-12-18 | unknown | Trustpilot pages for klang.io and moises.ai | Automated fetch blocked by bot verification; no systematic review sample captured; 20–50-reviews heuristic not met | high | Review themes remain unknown for all rivals |
| E24 | Moises scale (secondary) | 2026-12-18 | documented only | Baidu Baike entry (secondary) | 80,000,000+ musicians, 33 languages, $52M raised, Charlie Puth Chief Music Officer (March 2026) | low | Secondary source; not corroborated |
| E25 | Klangio Transcription Studio launch (secondary) | 2026-12-18 | documented only | Baidu Baike entry (secondary) | Launched 2026-03-24; Windows/macOS, iPad/iPhone; VST3/AU; modes General, Classical, Rock; cloud processing within 30 s | low | Secondary source; consistent with E11 |
| E26 | ScoreScribe Indian Sargam research | 2026-12-17 | observed | docs/research/INDIAN_SARGAM.md | Sargam rules, 12 swarasthanas, 10 thaats + chromatic, movable Sa, Mandra/Madhya/Tar registers, komal/tivra marks; SwiftF0 integration; real-recording validation absent | high | Local doc |
| E27 | ScoreScribe code inventory | 2026-12-18 | observed | engine/sc_engine/ · backend/app/ · frontend/src/ · desktop/ | 12 engine modules (schema, media, transcribe, timing, evaluation, notation, sargam, export, synth, pipeline, cli); 3 backends (basic_pitch, bytedance_piano unavailable, swift_f0); FastAPI backend; React 19 + OSMD 3.0.0, 12 components; Electron desktop 0.3.0 | high | Local inspection |
| E28 | Songscription engine background (secondary) | 2026-12-18 | documented only | Baijiahao 2025-07-01 article · Hypebot 2025-07-03 update | Model based on a paper by co-founders Tim Beyer and researcher Angela Dai; training data from partner musicians, public-domain scores and mostly synthetic score-to-audio pairs; free to try, bulk for a fee | low | Secondary; dated 2025 |

---

## 4. Weighted 7-Pillar Scorecard

Scale: 5 benchmark · 4 strong · 3 parity · 2 friction-heavy · 1 missing or broken. Gap Delta = ScoreScribe score − best rival score (negative means ScoreScribe trails).

| Pillar | Weight | ScoreScribe | AnthemScore | Klangio | Songscription | Moises | ScoreCloud | Gap Delta | Primary Evidence |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| Core Functional Parity | 20% | 2/5 | 4/5 | 5/5 | 4/5 | 2/5 | 4/5 | -3 | E01, E04 (own measured/observed); E08, E09, E11, E13, E14, E16, E18 (rivals documented only) |
| Cutting-Edge & Differentiators | 15% | 4/5 | 4/5 | 5/5 | 4/5 | 5/5 | 4/5 | -1 | E03, E26 (own measured/observed); E09, E11, E13, E14, E16, E19, E21 (documented only) |
| Tools, Toolbars & Ergonomics | 15% | 3/5 | 4/5 | 4/5 | 4/5 | 5/5 | 3/5 | -2 | E05, E07 (own observed); E08, E09, E11, E14, E16, E20 (documented only) |
| Settings & Configuration | 10% | 3/5 | 4/5 | 4/5 | 3/5 | 4/5 | 3/5 | -1 | E04 (own observed); E09, E11, E12, E14, E16, E18 (documented only) |
| UI/UX & Accessibility | 15% | 3/5 | 3/5 | 4/5 | 4/5 | 5/5 | 4/5 | -2 | E05, E07 (own observed); E08, E11, E14, E16, E18, E24 (documented only) |
| Performance & Reliability | 15% | 3/5 | 4/5 | 4/5 | 3/5 | 4/5 | 3/5 | -1 | E02 (own measured); E09, E13 (documented only); field data unknown for all |
| Ecosystem & Extensibility | 10% | 2/5 | 3/5 | 5/5 | 3/5 | 5/5 | 3/5 | -3 | E06 (own observed); E10, E11, E15, E16 (documented only) |
| **Weighted Total** | **100%** | **2.85** | **3.75** | **4.45** | **3.65** | **4.15** | **3.50** | — | recomputed from the seven rows above |

**Coverage: 17% direct-evidence coverage** (7/42 scored cells are verified/measured/observed; 35/42 are documented only). Citation coverage: 100% (7/7 pillar rows cite logged evidence). **Status: Provisional diagnostic — weighted totals are withheld from decision use** under the coverage gate (<50%); they orient the roadmap, they do not rank the products.

**Readiness gates (reported separately from scores, no double counting):** **NOT READY** for a GA accuracy claim on real recordings (E01, E05); **CONDITIONAL** on accessibility verification (no keyboard-only or screen-reader test, E05, E07), job-lifecycle reliability tests (E05) and installer clean-machine re-test (E05).

**Why the scores look like this (short rationale per pillar):**
- **Core Functional Parity — 2/5.** The solo-piano pipeline is complete end-to-end (upload → score → edit → export) but scoped to one instrument family; no mixed songs, no chord symbols, no transposition, no OMR/MIDI import, no hand separation; offset F1 0.478 below target (E01, E04). Klangio is the benchmark at 5/5 (25+ instruments, multi-instrument full songs, 5 export families, E11).
- **Cutting-Edge & Differentiators — 4/5.** Sargam sheet with movable Sa, 10 thaats and komal/tivra marks is unique across the five rivals; local-first + re-engrave without re-detection + traceability are real moats (E03, E04, E26). Held back from 5 by experimental validation status (E03).
- **Tools, Toolbars & Ergonomics — 3/5.** Pianist-desk three-line window, transport, loop and settings re-engrave are strong; event-list-only editing and no notehead selection are friction (E05, E07). Moises sets the ergonomics benchmark (E16, E24).
- **Settings & Configuration — 3/5.** Per-job score settings with re-engrave and Sargam Sa/thaat selectors exist, but no pre-analysis hints, no confidence flags, no config export (E04, E07). Rivals add accuracy/speed sliders, arrangement difficulty, modes and hints (E09, E11, E13).
- **UI/UX & Accessibility — 3/5.** Contrast fixes, 44 px targets, reduced-motion, responsive 320–1440 px; but no screen-reader or keyboard-only verification and no real-phone test (E05, E07).
- **Performance & Reliability — 3/5.** Measured 0.185× realtime transcribe on CPU and 9.6 s demo pipeline are strong (E02); cancel/retry/restart are untested and the installer is unsigned (E05).
- **Ecosystem & Extensibility — 2/5.** Local REST API and `sscribe` CLI exist (E06), but no batch, plugin, public API contract, cloud sync or collaboration; Klangio and Moises both ship API + plugin + mobile + bulk (E11, E15, E16).

---

## 5. Side-by-Side Deep Comparison (Core Engines & Features)

### 5.1 Engine anatomy — seven layers across six products

| Engine layer | ScoreScribe 0.3.0 | AnthemScore 6 | Klangio | Songscription | Moises | ScoreCloud |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Detection / transcription model** | Basic Pitch 0.4.0 ONNX for solo piano; SwiftF0 0.3.0 for monophonic melody; ByteDance high-res piano candidate blocked (checkpoint HTTP 500); CPU only; per-note confidence (E01, E04) | In-house ML detects notes, percussion, beats, instruments; new neural network for beat/downbeat/time signature (6.2.0); local desktop (E08, E09) | Cloud GPU, instrument-specific models, 25+ instruments, multi-instrument full songs, choir beta, since 2018 (E11, E13, E25) | Research-derived cloud model (Beyer / Dai); piano, flute, guitar/bass tabs; single-line; articulation marks such as trills and staccato (E14, E28) | 27 stem types with Hi-Fi models; chord/key/BPM/lyrics detection; no notation model (E16) | Real-time polyphonic audio recognition (20 years research); single-instrument audio + MIDI; Songwriter AI separation + lyric transcription (E18, E19) |
| **Timing / beat engine** | Separate beat grid (librosa); tempo/meter/key estimated separately from note events; BPM 4/5, meter 4/6, key 4/6 on synthetic eval; no ambiguity flag (E01) | New NN beat/downbeat/time-sig; time-signature changes; compound meters; swing detection; whole-song fitting; 85% time-sig in vendor benchmark (E09, E13) | 92% time-sig; bar F1 0.72; key 49% auto → 100% with user hints; time-sig 92% → 98% with hints (E13) | Bar F1 0.47; time-sig 78%; score F1 0.47 in vendor benchmark (E13) | BPM detection, smart metronome, count-in, auto-detected song sections (E16) | Real-time notation with no click track; lead-sheet quantization; accuracy numbers not published (`unknown`) (E18, E19) |
| **Notation / engraving engine** | music21 10.5 + Verovio 6.4 engraving; MusicXML; grand staff, ≤2 voices per staff; pickups, ties, tuplets, rests, meter changes; Sargam mapping engine (E04, E27) | Built-in engraving; instrument-specific key/range/staff/tab; arrangement difficulty; auto 8va/clef changes; chord symbols; drum parts; in-browser viewers (E08, E09) | Browser sheet editor; instrument-specific notation (tabs, lyrics); modes for classical, rock, ensembles, arrangements, lead sheets; Guitar Pro and LilyPond export (E11, E25) | Sheet music with trills/staccato; piano roll; guitar tabs; automatic piano fingering (E14) | None — chord chart and lyrics view only (E16) | Full-score notation: multi-staff, articulations, dynamics, repeats, lyrics, chord symbols; lead sheets (E18) |
| **Review / editing engine** | Pianist-desk three-line window; Notes drawer event-list editing; undo/discard/apply; measure seek/loop; re-engrave without re-detection; no notehead selection (E05, E07) | Spectrogram editor: click add/remove notes, threshold slider, copy/paste sections, tap downbeats, slow playback, per-measure time/key/tempo, triplets, bookmarks, mute groups (E08, E09) | Browser editor for notes, rhythm, tempo, time-sig, key, hand-split point; sheet vs piano-roll toggle; original vs synth playback; mobile viewing only (E11, E20) | Editor + Annie AI plain-language edits; piano roll; transposition; left/right hand split; playback speed (E14) | Mixer-style stems, chord chart, capo mode, metronome, sections/loops, setlists (E16) | Drag-drop editing, lyrics/chord insertion, soundtrack tools, cloud sync (E18) |
| **Export / interchange** | MusicXML, PDF, score MIDI, performance MIDI, Sargam TXT, note_events / score_map / beat_grid / report JSON (E04) | PDF, MIDI, MusicXML, ASDT project, timing CSV; MIDI import (E08, E09, E10) | PDF, MIDI (quantized or unquantized), MusicXML, Guitar Pro, LilyPond (E11) | MIDI, MusicXML, PDF, Guitar Pro; OMR, MusicXML and MIDI input (E14) | Stems in MP3/WAV/FLAC/M4A/OGG; no score export (E16, E17) | MusicXML, MIDI, PDF, share links and web player (E18) |
| **Deployment & compute** | Local CPU only; offline; no telemetry; Electron Windows x64; unsigned installer; single-user, no auth (E02, E05, E06) | Local desktop, Windows/Mac/Linux, offline; optional AnthemScore Web subscription link (E08, E09, E22) | Cloud GPU; web + iOS/Android + desktop plugin (VST3/AU) + API; network required (E11, E13, E25) | Cloud web app; 31 s median upload-to-result (E13, E14) | Cloud; web, desktop, iOS, Android, TV, plugin (E16) | Desktop Windows/Mac + iOS + cloud sync and sharing (E18) |
| **Pricing (captured 2026-12-18)** | Free local build; no paid services; no ongoing cost (E04) | One-time: Lite SGD44.90, Professional SGD60.38, Studio SGD153.26; trial 30 s × 100 (E10) | Free 30 s; Pro $5.83/month annual (list $8.33), 50/month; Ultimate $8.75/month annual (list $12.50), 250/month (E12) | Free 30 s; Plus $8.33/month annual ($99.90/yr); Pro $24.99/month ($299.90/yr); Enterprise API (E15) | Free 5 uploads/month; Premium $5.99/month; Pro $29.99/month (E17) | Free 10 songs; Plus $5.99/month; Songwriter $11.99/month; Pro $20.99/month (E18) |

### 5.2 Capability parity matrix

Legend: ✓ GA / documented · ◐ beta or partial · — absent in captured documentation · ? unknown.

| Capability | ScoreScribe | AnthemScore | Klangio | Songscription | Moises | ScoreCloud | Evidence |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| Solo piano polyphonic transcription | ✓ | ✓ | ✓ | ✓ | — | ✓ | E01, E08, E11, E14, E18 |
| Monophonic melody / vocal line | ✓ (SwiftF0) | ✓ (vocals instrument) | ✓ (Sing2Notes) | ✓ (single-line) | — | ✓ (Express sing/hum) | E03, E08, E11, E14, E18 |
| Mixed song / multi-instrument parts | — | ✓ (instrument detection) | ✓ (25+ instruments) | ◐ (piano, flute, tabs) | ✓ (stems, no notation) | ◐ (voice + instrument lead sheet) | E04, E09, E11, E14, E16, E19 |
| Stem separation | — | — | — | — | ✓ (27 stem types) | — | E16 |
| Chord symbols | — | ✓ (from audio) | ✓ | ✓ (chord symbols) | ✓ (chord detection) | ✓ | E09, E11, E14, E16, E18 |
| Lyrics | — | ✓ (vocals instrument, notes only) | ✓ (vocals) | — | ✓ (33 languages claimed) | ✓ (Songwriter) | E09, E11, E16, E19, E24 |
| Transposition | — | ✓ (instrument formatting) | ✓ (arrangements) | ✓ (piano roll) | ✓ | ✓ | E08, E11, E14, E16, E18 |
| Arrangement difficulty | — | ✓ (Beginner → Advanced) | ✓ | ✓ (at your level) | — | — | E09, E11, E14 |
| Hand separation / auto L-R hand | ◐ (grand staff, no auto split) | ✓ (6.2.0) | ✓ | ✓ | — | ? | E04, E09, E14, E20 |
| OMR from PDF/photo | — | — | ✓ (Scan2Notes) | ✓ (1 page/day free) | — | — | E11, E15 |
| Link import (YouTube/TikTok) | — | — | ✓ | ✓ | ✓ (public URL) | ✓ (Songwriter) | E11, E14, E16, E18 |
| MIDI / MusicXML import | — | ✓ (MIDI) | — | ✓ | — | ✓ (MIDI) | E08, E14, E18 |
| MusicXML export | ✓ | ✓ (Professional) | ✓ | ✓ | — | ✓ | E04, E10, E11, E14, E18 |
| PDF export | ✓ | ✓ (Lite and above) | ✓ | ✓ | — | ✓ | E04, E10, E11, E14, E18 |
| Score MIDI + performance MIDI split | ✓ | ✓ (MIDI; timing CSV) | ✓ (quantized / unquantized) | ✓ (MIDI) | — | ✓ (MIDI) | E04, E09, E11, E14, E18 |
| Guitar tabs / Guitar Pro | — | ✓ (tablature, ASDT) | ✓ (Guitar Pro) | ✓ (Guitar Pro) | — | — | E08, E11, E14 |
| Batch processing | — | ✓ (Studio) | ✓ (bulk) | ✓ (Enterprise) | — | ✓ (Pro MIDI batch) | E10, E11, E15, E18 |
| Public API | ◐ (local REST + CLI) | — | ✓ | ✓ (Enterprise) | ✓ (Music.AI) | — | E06, E11, E15, E17 |
| DAW plugin | — | — | ✓ (VST3/AU) | — | ✓ (VST/AU) | — | E11, E16 |
| Mobile app | — | — | ✓ | — | ✓ | ✓ (Express iOS) | E11, E16, E18 |
| Offline / local processing | ✓ | ✓ | — (cloud) | — (cloud) | — (cloud) | ◐ (desktop + sync) | E04, E08, E11, E14, E16, E18 |
| Sargam / Indian notation | ✓ | — | — | — | — | — | E03, E26 |
| Published accessibility conformance | ? | ? | ? | ? | ? | ? | E23 |

### 5.3 Ergonomics, settings, UX and accessibility comparison

| Dimension | ScoreScribe | AnthemScore | Klangio | Songscription | Moises | ScoreCloud |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| Entry flow | Upload → analyze → review in one local workspace (E04, E07) | Open file → spectrogram → edit → save (E08) | Upload/link/record → wizard (mode, instruments, settings) → edit → export (E11, E20) | Drop file/link/photo → pick instrument → edit → export (E14) | Upload → stems + chords auto-generated → practice (E16) | Play/sing or import → notation appears (E18, E19) |
| Editing model | Event list in Notes drawer; measure chips; undo/discard/apply; re-engrave (E07) | Spectrogram click editing; threshold slider; copy/paste; per-measure panel (E08, E09) | Browser score editor; hand-split point; piano roll toggle (E11, E20) | Editor + Annie plain-language commands; piano roll (E14) | Stem mixer, chord chart, capo, metronome, loops (E16) | Drag-drop notation editing; lyrics/chords (E18) |
| Settings depth | Key, meter, tempo, pickup, grid, triplets, sensitivity; Sargam Sa/thaat (E04, E07) | Accuracy/speed slider 1–10; arrangement difficulty; basic/advanced toggle; per-measure time/key/tempo (E09) | Modes, instrument selection, key/meter hints, difficulty, hand separation (E11, E13) | Instrument, arrangement level, Annie Mini/Studio, transposition (E14, E15) | Chord difficulty levels, speed, pitch, count-in, capo (E16) | Plan features, editing options, soundtrack tools (E18) |
| Onboarding evidence | Free local app; demo job preloaded (E04) | Free trial 30 s × 100 (E08) | Free 30 s, no account needed (E11, E12) | Free 30 s + examples (E14, E15) | iPad App of the Year 2024; 80M+ users claimed (E24) | Free tier 10 songs (E18) |
| Accessibility evidence | Contrast ≥4.5:1, 44 px targets, reduced-motion; no keyboard-only or screen-reader test (E05, E07) | Light theme, shortcut tooltips, 6+ languages (E09) | No public conformance statement (E23) | No public conformance statement (E23) | No public conformance statement (E23) | No public conformance statement (E23) |
| Keyboard / shortcuts | Arrow keys on measures, Escape closes drawers (E07) | Keyboard shortcuts shown in tooltips; more shortcuts in 5.0.0 (E09) | Not documented (E23) | Not documented (E23) | Not documented (E23) | Not documented (E23) |

### 5.4 Performance — field data separated from lab data

| Product | Field data (real users) | Lab / vendor-reported | Our measured local run |
| :--- | :--- | :--- | :--- |
| ScoreScribe | `unknown` — no telemetry by design (E06) | — | 15.29 s transcribe for 82.55 s eval audio incl. 6.29 s warm-up; demo pipeline 9.60 s for 22.1 s audio; CPU 16 threads (E02) |
| AnthemScore | `unknown` | Faster startup and crash fixes in 6.4.0; no published benchmark numbers (E09) | not run |
| Klangio | `unknown` | Median 7 s per 1-min clip (mean 13 s, RTF 0.3), single GPU, vendor-authored benchmark (E13); ≤30 s cloud claim (E25) | not run |
| Songscription | `unknown` | Median 31 s upload-to-result including queue (E13) | not run |
| Moises | `unknown` | ~30 s for a 3-minute track claimed in secondary source (E17) | not run |
| ScoreCloud | `unknown` | No published latency numbers (E18) | not run |

Field telemetry (CrUX-equivalent) exists for none of the six products; every field cell is `unknown`, never 0.

### 5.5 ScoreScribe core-engine audit (own baseline, measured)

- **Detection:** Basic Pitch 0.4.0 ONNX (solo piano) and SwiftF0 0.3.0 (monophonic melody) behind one `transcribe.py` interface with three backends; ByteDance high-resolution piano candidate is wired but unavailable (E04, E27). Held-out synthetic eval: pitch+onset F1 0.8745, onset+offset F1 0.4785 (E01).
- **Timing:** separate beat-grid estimation; 4/5 BPM, 4/6 meter, 4/6 key; overrides trigger re-engraving without re-running detection (E01, E04).
- **Notation:** music21 + Verovio engraving with invariant tests; pickups, ties, tuplets, rests, two voices, meter changes, spelling; Sargam mapping (12 swarasthanas, 10 thaats + chromatic, movable Sa, komal/tivra, octave dots) (E04, E26).
- **Review workspace:** React 19 + OSMD 3.0.0; three-line pianist window; transport with loop and synth preview; Notes drawer event editing with undo; 12 components (E07, E27).
- **Backend/desktop:** FastAPI local API, on-disk job store, single background worker; Electron 0.3.0 Windows installer, unsigned (E05, E06, E27).
- **Test status:** 55 engine tests, 3 backend tests; cancel/retry/restart untested; no clean-PC installer test (E05).

---

## 6. Gap Register & Strengths Register

Maturity scale (0–4): 0 — verified absent · 1 — workaround exists · 2 — partial or materially constrained · 3 — meets target · 4 — exceeds target. Targets are set from user outcomes, not from the best rival's score.

### 6.1 Gap register

| ID | Capability / user job | Target (user outcome) | Own maturity | Rival observations | Evidence | Gap type | Severity | Decision | Owner | Success metric | Recheck |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :---: | :--- | :--- | :--- | :--- |
| G01 | Mixed-song / multi-instrument transcription | 3 — user gets separate editable parts from a mixed recording | 0 — verified absent (solo piano + monophonic only; other recordings flagged unvalidated) | Klangio 4 (25+ instruments, full songs, modes); Moises 4 (27 stems, no notation); Songscription 3 (piano, flute, guitar tabs; single-line); AnthemScore 3 (instrument detection, drums, vocals); ScoreCloud 2 (single-instrument polyphonic + voice-and-instrument lead sheet) | E04, E08, E11, E14, E16, E18 | missing capability | P1 | Differentiate — stem pre-pass into existing piano pipeline | Engine lead | Piano-stem pitch+onset F1 ≥ 0.75 on 10 mixed fixtures; actionable failure state | 2027-03-18 |
| G02 | Note offset / duration accuracy | 3 — onset+offset F1 ≥ 0.70 on held-out eval (provisional target) | 1 — measured 0.4785; manual edit workaround | Klangio rhythm F1 0.59; AnthemScore score-note F1 0.64 (best timing retention); Songscription rhythm F1 0.45 (vendor benchmark) | E01, E13 | performance/reliability shortcoming | P1 | Fix — offset-aware model or refinement pass | Engine lead | F1 ≥ 0.70; pitch+onset F1 ≥ 0.875 no regression | 2027-03-18 |
| G03 | Real-recording validation | 3 — accuracy measured on ≥20 licensed real recordings with trusted references | 0 — verified absent (synthetic fixtures only) | All rivals claim real-recording use; vendor benchmark uses real public sets (ASAP, MOSA, URMP, BSED) | E01, E03, E05, E13 | missing capability (evidence gap) | P1 | Investigate — build the S-4 validation slice | QA/eval lead | Report published; scope widened or narrowed by decision | 2027-03-18 |
| G04 | Beat/downbeat/meter/key accuracy + ambiguity flags + user hints | 3 — meter ≥5/6 and key ≥5/6 on eval; low confidence flagged; pre-analysis hints accepted | 2 — 4/6 meter, 4/6 key; override only after the fact; no ambiguity flag | Klangio time-sig 92%, key 49% auto → 100% with hints; AnthemScore new NN beat/downbeat/time-sig, 85% time-sig, compound meters, time-sig changes | E01, E09, E13 | configuration limitation | P1 | Match — hints + flags + joint beat fit | Engine lead | Key/meter ≥5/6 with hints; ambiguity badge visible; re-engrave tests green | 2027-03-18 |
| G05 | Chord symbols (detect, display, edit) | 3 — chord symbols above staff, editable, consistent with detected notes | 0 — verified absent | AnthemScore 6.2/6.3 chord symbols from audio; Klangio chord symbols; Moises chord detection 3 levels + capo; ScoreCloud chord symbols | E04, E09, E11, E16, E18 | missing capability | P2 | Match — from note events + chroma | Engine lead | ≥80% chord-symbol accuracy on 6 eval fixtures vs reference | 2027-06-18 |
| G06 | Hand separation / left-right hand assignment | 3 — ≥90% notes on correct staff on fixtures; user override persists | 2 — grand staff with ≤2 voices; no auto hand split documented | Klangio hand separation + clef detection; AnthemScore auto left/right hand (6.2.0, 6.3.0); Songscription split notes left/right | E04, E09, E14, E20 | missing capability | P2 | Match — pitch + voice-leading heuristic | Engine lead | ≥90% staff assignment on eval fixtures | 2027-06-18 |
| G07 | Arrangement difficulty / simplify score | 3 — beginner and advanced arrangements from one transcription | 0 — verified absent | AnthemScore arrangement Beginner → Advanced (6.2.0); Klangio arrangement difficulty; Songscription arrange at your level + fingering | E09, E11, E14 | missing capability | P3 | Investigate — after hand separation | Product lead | 3 difficulty levels; note count monotonic; melody retained | 2027-06-18 |
| G08 | Score-level direct editing (select, add, delete, drag notes) | 3 — click notehead selects; add/delete/edit by keyboard; undo granularity | 2 — event-list editing in Notes drawer; notehead click does not select (README limitation 7) | AnthemScore click add/remove, threshold slider, copy/paste, tap downbeats, per-measure edits, triplets; Klangio browser editor for notes, rhythm, tempo, key, time-sig, hand split; Songscription Annie plain-language edits | E05, E08, E09, E11, E14 | workflow friction | P1 | Fix — score selection model + edit operations | Frontend lead | Playwright: click notehead selects; edit/delete/undo pass; provenance kept | 2027-03-18 |
| G09 | Practice playback (slow-down without pitch change, metronome/count-in, original vs synth) | 3 — 0.5×–1.0× rate without pitch change; click aligned to detected BPM | 2 — measure loop + original/synth preview; no rate control or metronome | AnthemScore slow playback without pitch change; Moises speed/pitch, smart metronome, count-in, sections; Songscription playback speed; Klangio original vs synth | E04, E08, E14, E16 | workflow friction | P2 | Match | Frontend lead | Rate 0.5×–1.0×, pitch preserved; metronome aligned; no console errors | 2027-03-18 |
| G10 | Input breadth: links, OMR, MIDI/MusicXML import, in-app recording | 3 — at least link import + MIDI/MusicXML import | 1 — file upload only | Klangio YouTube/Instagram/TikTok + record + Scan2Notes OMR; Songscription PDF/photo + MusicXML/MIDI + mic; AnthemScore MIDI import + mic; ScoreCloud YouTube import | E04, E08, E11, E14, E18 | missing capability | P2 | Match selective — link and MIDI/MusicXML import first; OMR investigate | Backend lead | Import round-trip fixture passes; failure messages actionable | 2027-06-18 |
| G11 | Export and interchange breadth | 3 — MusicXML, PDF, score MIDI, performance MIDI + timing CSV | 3 — meets target; lacks Guitar Pro, LilyPond, timing CSV | Klangio adds Guitar Pro, LilyPond, quantized/unquantized MIDI; AnthemScore ASDT + timing CSV; Songscription Guitar Pro | E04, E09, E11, E14 | missing capability (minor) | P3 | Match selective — timing CSV quick; Guitar Pro later | Engine lead | CSV columns match beat grid; MusicXML round-trips in MuseScore | 2027-06-18 |
| G12 | Platform breadth (macOS/Linux, mobile, plugin) | 3 — macOS build or hosted web mode | 2 — Windows desktop + local web UI only | AnthemScore Windows/Mac/Linux; Klangio web + iOS/Android + plugin; Moises all platforms + TV + plugin; ScoreCloud Windows/Mac/iOS | E08, E11, E16, E18 | missing capability | P2 | Differentiate later — local-first desktop first | Product lead | macOS build smoke-tested on clean machine | 2027-09-18 |
| G13 | Accessibility verification (keyboard-only, screen reader, WCAG 2.2 AA walkthrough) | 3 — manual criteria walkthrough passed for workspace flows | 2 — contrast fixes, 44 px targets, reduced-motion; no keyboard-only or screen-reader test | No rival publishes accessibility conformance — unknown for all five | E05, E07 | accessibility barrier | P1 | Fix — manual walkthrough + fixes | Design lead | Keyboard-only upload→analyze→review→export; focus visible; contrast ≥4.5:1; reflow at 320 px | 2027-03-18 |
| G14 | Job lifecycle reliability (cancel, retry, restart recovery) | 3 — automated tests green; interrupted job recovers to error + Retry | 2 — implemented, untested; cooperative cancel; no auto-expiry | Not documented by rivals — unknown | E05, E06 | performance/reliability shortcoming | P1 | Fix — tests + recovery | Backend lead | 3 tests: cancel mid-queue, retry after failure, restart with active job | 2027-03-18 |
| G15 | Ecosystem and extensibility (batch, public API contract, plugin, integrations) | 3 — batch + documented local API contract + plugin | 2 — local REST API + CLI `sscribe`; no batch, plugin or public contract | Klangio API + bulk + DAW plugin; Moises VST/AU + Music.AI API; AnthemScore batch + ASDT; Songscription Enterprise API and bulk | E06, E10, E11, E15, E16 | strategic opportunity | P2 | Differentiate — offline-first API/CLI + batch | Product lead | Batch 10 files; OpenAPI schema published; API tests green | 2027-06-18 |
| G16 | AI assistant editing (plain-language edits) | 3 — 10 common edit commands execute offline | 0 — verified absent | Songscription Annie (Mini/Studio); Moises Moi assistant | E14, E17 | strategic opportunity | P3 | Investigate — deterministic command bar, no cloud LLM | Product lead | 10 commands pass on fixtures; zero network calls | 2027-09-18 |
| G17 | Indian/Sargam depth: real-recording validation, tonic confidence, ornaments | 3 — tonic/swara accuracy measured on ≥10 real Indian recordings; experimental label removed or kept by result | 2 — synthetic-only validation; Sargam mapping complete; no raga identification; ornaments unvalidated | No rival offers Sargam or Indian notation (absent in tested scope of five) | E03, E04, E26 | missing capability (validation) | P1 | Differentiate — validate + tonic confidence | Engine lead | Tonic accuracy and swara F1 reported; label decision documented | 2027-03-18 |

### 6.2 Strengths register (protect — Lane A "preserve", not RICE)

| S-ID | Capability | Our evidence | Why it wins | Regression test that must stay green | Owner |
| :--- | :--- | :--- | :--- | :--- | :--- |
| S01 | Local-first privacy: offline, no telemetry, no cloud upload | E04, E06 | Four of five rivals are cloud-dependent; no account needed | Pipeline runs with network disabled; no outbound HTTP in tests | Backend lead |
| S02 | Sargam sheet engine: movable Sa, 10 thaats + chromatic, komal/tivra, octave dots, TXT export | E03, E26 | No rival offers Sargam; absent in tested scope of all five | Sargam tests stay green (12 swarasthanas, 10 thaats, register dots) | Engine lead |
| S03 | Re-engrave without re-detection; edits and provenance kept | E04, E06 | Faster correction loop than re-transcribing | Backend test: edit + meter/key re-engrave keeps provenance | Backend lead |
| S04 | Traceability: score_map links every written note to its source event; performance MIDI vs score MIDI separated | E04 | Trust and audit; rivals do not document event-level traceability | MusicXML invariant tests + score_map tests | Engine lead |
| S05 | Measured local throughput: 0.185× realtime transcribe on CPU (15.29 s for 82.55 s audio) | E02 | Runs on ordinary laptops; no cloud latency or subscription | runtime_check ≤ 1× realtime | Engine lead |
| S06 | Honest validation disclosure + deterministic eval harness | E01 | Rivals market single accuracy numbers; their benchmark is self-authored | `sscribe evaluate` reproduces eval_report.json | QA/eval lead |
| S07 | Local REST API + CLI (`sscribe`) with allowlisted artifacts | E06 | Scriptable without cloud; base for batch and automation | API lifecycle tests + CLI smoke | Backend lead |

---

## 7. Patterns to Adopt (3) & Anti-Patterns to Avoid (3)

### Patterns to adopt

1. **Hints before decode (Klangio).** Let the user supply key and meter before analysis and let those hints condition timing and spelling. Klangio's own benchmark shows key accuracy 49% → 100% and time-signature 92% → 98% with hints, with no set losing Score F1 (E13). ScoreScribe already accepts overrides after the fact; moving them before detection is a half-person-month quick win (G04).
2. **Whole-song joint rhythm fitting + swing + arrangement difficulty (AnthemScore 6.2–6.4).** AnthemScore fits notes and beats across the whole song ("so even 16th notes no longer turn into 16th + 32nd"), writes swing as straight eighths with a swing marking, and ships Beginner → Advanced arrangement difficulty (E09). ScoreScribe's per-note quantization should become a joint fit, and a difficulty pass is a natural extension of the existing notation engine (G02, G07).
3. **Stem pre-pass → instrument-specific model (Moises 27 stems, Klangio 25+ instruments, MuScriptor open source).** The category's route from solo piano to full songs is separation followed by a per-instrument model (E11, E16, E21). For ScoreScribe this is a new `stems` stage that feeds the existing Basic Pitch piano pipeline — no new notation engine required (G01).

### Anti-patterns to avoid

1. **Cloud-only black box with no offline path.** Klangio, Songscription and Moises all require network and accounts; Songscription's median upload-to-result is 31 s (E13) and Klangio's cloud is a single-GPU service (E13). Copying this would trade away ScoreScribe's strongest moat (S01) for latency and privacy costs.
2. **Vendor-authored "we win" benchmarks and single accuracy numbers.** The Klangio benchmark that ranks Klangio first was written by Klangio (E13); Moises' 80M-user and 33-language figures come from secondary sources (E24). Do not counter with a marketing number — keep the reproducible eval harness and publish tolerances and fixtures (S06).
3. **Feature sprawl into adjacent jobs.** Moises ships mastering, voice conversion, lyric writer, video recording and generative stems alongside transcription (E16, E17); ScoreCloud runs a community and sharing network (E18). Breadth without depth shows up as Songscription's single-line choir limitation (E13). ScoreScribe should deepen the audio-to-score engine before widening the job.
4. **Unscoped "accept any file" modes.** ScoreScribe's own "Other recording (experimental)" accepts any file and flags the result unvalidated (E04). Keep the warning, but do not let unvalidated modes dilute the accuracy claim — gate them behind explicit scope flags and separate eval rows.

---

## 8. Cutting-Edge Radar (last 6 months + leads)

| Date | Product / project | What shipped | Why it matters for ScoreScribe's engines | Evidence | Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 2026-03-24 | Klangio Transcription Studio | All-in-one multi-instrument app, modes (General, Classical, Rock), VST3/AU, mobile, cloud ≤30 s | Single workspace for 25+ instruments is the category's new baseline | E25, E11 | GA (secondary) |
| 2026-05-07 → 2026-11-16 | AnthemScore 6.0 → 6.4 | Accuracy/speed slider, drum detection; new NN for beat/downbeat/time-sig, compound meters, time-sig changes, chord symbols, arrangement difficulty; swing, rolled chords, 8va/clef changes, auto left/right hand; text notes, mute groups | Direct roadmap template for timing, notation and editing upgrades | E09 | GA |
| 2026-07 | MuScriptor (Kyutai + Mirelo + IRCAM) | Open-source multi-instrument transcription, 60M–1.3B parameters, DSynth ~1.45M MIDI, DReal ~170k recordings | Candidate open engine to benchmark for the mixed-song path | E21, E13 | Research / OSS |
| 2026-07 | Songscription Annie | Plain-language AI editing assistant (Mini/Studio) plus OMR from PDF/photo | Review-friction pattern; scoped offline alternative is a deterministic command bar | E14, E15 | GA |
| 2026-09 → 2026-11 | Moises | Moises Studio real-time collaboration, Moi assistant, 27 stem types with Hi-Fi models | Collaboration and assistant patterns; stem taxonomy is the indirect rival's moat | E16, E17, E24 | GA |
| 2026-06 | ScoreCloud 4.3.2 | Batch MIDI analysis, synced lyrics (2025) | Batch and lyrics for the songwriter workflow | E18 | GA (secondary) |
| 2026-10-22 | Klangio benchmark 2026 | 130 clips, 13 sets, Score F1 0.67 vs 0.47 / 0.43 / 0.29 / 0.19; key/meter hints | Category measurement baseline (vendor-authored) | E13 | GA |
| 2026-07 | YourMT3+ open checkpoint | Multi-instrument MIDI model; Score F1 0.19 in vendor benchmark | Open baseline for comparison | E13 | Research / OSS |
| 2026-12-17 | ByteDance high-resolution piano model | Checkpoint URL returned HTTP 500 in the ScoreScribe environment | Offset/pedal heads candidate; blocked until checkpoint is reachable | E04 | Blocked |

**Roadmap and hiring signals (leads only, never findings):** AnthemScore's 6.2.0 opt-in to "share your edits and song audio to help train future versions" (E09) is a data-flywheel lead; Klangio's API, bulk and education pages (E11) are an ecosystem-expansion lead; Moises' March 2026 leadership and funding signals (E24) are a scale lead.

---

## 9. Prioritized Roadmap

### 9.1 Lane A — Release gates (bypass RICE entirely)

| Gate | Why it applies | Acceptance criteria | Owner | Target release |
| :--- | :--- | :--- | :--- | :--- |
| A1 Real-recording validation gate (S-4) | No GA accuracy claim on real piano until measured; all current numbers are synthetic (E01, E05) | ≥20 licensed real solo-piano recordings with trusted references; pitch+onset and onset+offset F1 reported with tolerances; scope-widening or narrowing decision recorded | QA/eval lead | v0.4 |
| A2 Strengths regression pack (S01–S07) | Upgrades can silently drop guardrails (offline, Sargam, provenance) | 7 regression tests green in CI: offline run, Sargam mapping, re-engrave provenance, traceability, runtime ≤1× realtime, eval reproducibility, API lifecycle | Engine lead | v0.4 |
| A3 Accessibility verification gate | WCAG 2.2 AA obligation; no keyboard-only or screen-reader test exists (E05, E07) | Manual walkthrough of the WCAG 2.2 AA criteria list; keyboard-only upload→analyze→review→export; focus visible; contrast ≥4.5:1; reflow at 320 px; findings logged in VALIDATION.md | Design lead | v0.4 |
| A4 Job lifecycle reliability tests | Interrupted jobs can strand queued/running states (data-loss-adjacent) (E05) | cancel mid-queue, retry after failure, restart with active job tests green; no orphan states | Backend lead | v0.4 |
| A5 Installer clean-machine re-test | Unsigned installer never tested on a clean second PC (E05) | Install and smoke test on a clean Windows VM; SmartScreen guidance documented | Release lead | v0.4 |

### 9.2 Lane B — Conscious non-goals (Kano Indifferent / Reverse)

| Non-goal | Kano class | Why not now |
| :--- | :--- | :--- |
| Cloud LLM natural-language editing | Reverse for offline users | Conflicts with local-first (S01); deterministic command bar (G16) is the scoped alternative |
| Stems mixer, voice conversion, mastering | Reverse | Different job; Moises territory (E16) |
| Social community and real-time collaboration | Reverse | Needs accounts and cloud; out of scope (E18) |
| Full localisation (33 languages) | Indifferent | Defer until post-validation (E24) |
| Guitar tabs and drum notation | Indifferent | Piano-first; revisit after multi-instrument (G01) |
| Mobile app | Indifferent | Desktop-first; responsive web covers 320–1440 px (E07) |

### 9.3 Lane C — RICE table (discretionary work; Reach is ⚠️ estimate — no telemetry)

RICE = (Reach × Impact × Confidence) ÷ Effort. Reach is estimated users affected per quarter (⚠️ estimate); Confidence is 0.8 medium or 0.5 low; Effort is cross-functional person-months.

| Item | Reach (per quarter) | Impact | Confidence | Effort | RICE | Rationale |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| Key/meter hints + ambiguity flags | 400 | 2 | 0.8 | 0.5 | 1280 | Cheapest accuracy lift in the category (E13) |
| Practice playback: rate + metronome | 350 | 1 | 0.8 | 0.5 | 560 | Everyday review ergonomics; low effort |
| Offset-aware transcription upgrade | 300 | 3 | 0.8 | 2 | 360 | Fixes the biggest measured quality gap (E01) |
| Score-level direct editing | 400 | 2 | 0.8 | 2 | 320 | Removes the main editing friction (E07) |
| Auto hand separation | 300 | 1 | 0.8 | 1 | 240 | Required for readable grand staff at scale (E09) |
| Batch processing + CSV timing export | 150 | 1 | 0.8 | 0.5 | 240 | Power-user and teacher workflow; cheap |
| Link import + MIDI/MusicXML import | 250 | 2 | 0.5 | 1.5 | 166.67 | Input breadth parity; confidence low (legal/tech) |
| Chord symbols | 300 | 1 | 0.5 | 1 | 150 | Table-stakes for accompaniment users (E09) |
| Sargam/Indian real-recording validation | 200 | 3 | 0.5 | 2 | 150 | Defends the unique differentiator (S02, G17) |
| Stem pre-pass + multi-instrument mode | 250 | 3 | 0.5 | 4 | 93.75 | Strategic; highest effort, highest upside (E16, E21) |
| Arrangement difficulty / simplify | 200 | 1 | 0.5 | 2 | 50 | Nice-to-have after hand separation (E09) |
| OMR ingest (PDF/photo) | 150 | 1 | 0.5 | 2 | 37.5 | Competitive only; not core to audio-to-score |
| Public plugin / DAW bridge | 100 | 2 | 0.5 | 3 | 33.33 | Long-horizon ecosystem bet (E11, E16) |

### 9.4 Backlog by bucket

| Upgrade Item | Pillar | Kano Class | Gap Evidence | Bucket | Target Release | Owner | Acceptance Criteria | Success Metric |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| Key/meter hints before analysis + ambiguity badge | Core Functional Parity | Performance | G04, E01, E13 | Quick Win | v0.4.0 | Engine lead | Hinted key/meter accepted in upload flow; low-confidence result shows a visible badge; re-engrave tests stay green | Key and meter ≥5/6 on eval with hints; badge visible on 2 ambiguous fixtures |
| Practice playback: 0.5×–1.0× without pitch change + metronome/count-in | Tools, Toolbars & Ergonomics | Performance | G09, E08, E14, E16 | Quick Win | v0.4.0 | Frontend lead | Rate slider preserves pitch; click aligned to detected BPM; keyboard operable | Rate 0.5×–1.0× verified by WebAudio test; no console errors |
| Auto hand separation (left/right staff assignment) | Core Functional Parity | Performance | G06, E09, E14, E20 | Quick Win | v0.4.0 | Engine lead | Notes assigned to staves by pitch + voice-leading; user override persists | ≥90% staff assignment on eval fixtures |
| Sargam/Indian real-recording validation + tonic confidence | Cutting-Edge & Differentiators | Attractive | G17, E03, E26 | Quick Win | v0.4.0 | Engine lead | ≥10 real Indian recordings annotated; tonic and swara accuracy reported; label decision documented | Tonic accuracy + swara F1 reported; label kept or removed by result |
| Batch processing (10 files) + CSV timing export | Ecosystem & Extensibility | Attractive | G11, G15, E09, E10 | Quick Win | v0.4.0 | Backend lead | CLI batch over 10 files; CSV columns match beat grid | 10-file batch completes; CSV validated against beat_grid.json |
| Offset-aware transcription upgrade (high-res piano model trial) | Core Functional Parity | Must-Be | G02, E01, E13, E21 | Table Stakes | v0.5.0 | Engine lead | ByteDance checkpoint retried or MuScriptor evaluated; offset refinement pass behind flag | Onset+offset F1 ≥ 0.70; pitch+onset F1 ≥ 0.875; runtime ≤1× realtime |
| Score-level direct editing (select, add, delete, drag, undo) | Tools, Toolbars & Ergonomics | Must-Be | G08, E05, E08, E09, E11 | Table Stakes | v0.5.0 | Frontend lead | Clicking a notehead selects it and shows pitch/duration; edit, delete, add, undo via keyboard | Playwright test passes; provenance kept in backend test |
| Chord symbols from detected notes + chroma | Core Functional Parity | Performance | G05, E09, E11, E16 | Table Stakes | v0.5.0 | Engine lead | Symbols above staff, editable, consistent with notes | ≥80% chord-symbol accuracy on 6 eval fixtures |
| Link import (YouTube-style) + MIDI/MusicXML import | Core Functional Parity | Performance | G10, E11, E14, E18 | Table Stakes | v0.5.0 | Backend lead | Import round-trip fixture passes; clear failure messages | Round-trip fixture passes for MIDI and MusicXML |
| Stem separation pre-pass + multi-instrument mode | Core Functional Parity | Attractive | G01, E11, E16, E21 | Strategic Bet | v0.6.0 | Engine lead | Stems stage before transcription; piano stem feeds existing pipeline; never overwrites original results | Piano-stem pitch+onset F1 ≥ 0.75 on 10 mixed fixtures |
| Arrangement difficulty (beginner → advanced) | Cutting-Edge & Differentiators | Attractive | G07, E09, E11, E14 | Strategic Bet | v0.6.0 | Engine lead | Three levels; melody retained; note count monotonic | 3 levels pass fixture checks |
| OMR ingest (PDF/photo → MusicXML) | Core Functional Parity | Attractive | G10, E11, E15 | Strategic Bet | v0.6.0 | Backend lead | One-page fixture round-trips into the workspace | Round-trip fixture passes |
| Deterministic offline command bar ("transpose +2", "set 3/4") | Tools, Toolbars & Ergonomics | Attractive | G16, E14 | Strategic Bet | v0.6.0 | Frontend lead | 10 commands execute offline; zero network calls | 10 commands pass on fixtures |

### 9.5 Core-engine integration map (what to take from whom)

| Rival engine capability | Source evidence | What to integrate into ScoreScribe | Target engine module | Effort | Priority |
| :--- | :--- | :--- | :--- | :---: | :--- |
| Key/meter hints + confidence flags | E13 (Klangio) | Pre-decode hints in timing and spelling; ambiguity badge in score settings | timing.py, SettingsPanel | 0.5 | Quick win |
| Whole-song joint beat/rhythm fitting + swing | E09 (AnthemScore 6.2–6.4) | Replace per-note quantization with a joint fit across the song; swing written as eighths | notation.py, timing.py | 2 | Table stakes |
| Offset-aware piano transcription | E01, E21, E13 (ByteDance, MuScriptor) | Benchmark high-resolution piano model; add offset refinement pass behind a flag | transcribe.py, evaluation.py | 2 | Table stakes |
| Stem separation pre-pass | E16 (Moises), E11 (Klangio), E21 (MuScriptor) | New `stems` stage before transcription; per-instrument modes | new stems.py, pipeline.py | 4 | Strategic bet |
| Chord symbols | E09 (AnthemScore), E11, E16 | Chord estimation from note events + chroma; editable symbols above staff | new chords.py, notation.py | 1 | Table stakes |
| Hand separation + arrangement difficulty | E20 (Klangio), E09 (AnthemScore) | Voice assignment heuristic and simplify pass | notation.py | 1–2 | Quick win / strategic |
| Direct score editing + practice playback | E09, E16, E14 | Notehead selection, edit ops, playback rate, metronome | ScoreViewer.tsx, Transport.tsx | 2–2.5 | Table stakes / quick win |
| Plain-language edit assistant | E14 (Songscription Annie) | Offline deterministic command bar (no cloud LLM) | NoteEditor.tsx, backend | 1 | Investigate |
| OMR and link ingest | E11 (Scan2Notes), E14, E18 | Import pipeline for links, PDF/photo, MIDI/MusicXML | new ingest.py | 2 | Strategic bet |
| Open multi-instrument model | E21 (MuScriptor), E13 (YourMT3+) | Evaluate in the existing eval harness before adopting | evaluation.py | 2 | Investigate |

### 9.6 Rollout, rollback and prior-version benchmark

- **Feature flags** for every engine change (hints, offset pass, stems, chords); default off until the acceptance fixture passes.
- **Staged rollout:** v0.4.0 quick wins → v0.5.0 table stakes → v0.6.0 strategic bets; each release re-runs the v0.3.0 workflows as a first-class benchmark (prior-version regression).
- **Rollback triggers:** any drop in pitch+onset F1 below 0.875 on the eval set; runtime above 1× realtime; any Sargam or re-engrave provenance regression; any job stranded in running state.
- **Instrumentation:** local-only counters written to the job report (no telemetry upload) to track adoption, failure rate and completion time.

---

## 10. Limitations & Source Index

### 10.1 Limitations

- **Desk research only.** No rival was installed, purchased, logged into or lab-tested; all 35 rival cells are documented only. Own-product cells (7/42) are measured/observed on the local build. Direct-evidence coverage is 17%, so the report is Provisional and the weighted totals are diagnostic only.
- **Vendor-authored benchmark.** The only head-to-head accuracy data (E13) was written by Klangio and ranks Klangio first; Moises and ScoreCloud were not included. Treat every number as a lead.
- **Secondary sources.** Moises scale/pricing details (E17, E24), the Klangio Studio launch date (E25) and Songscription's engine background (E28) come from secondary summaries or dated 2025 articles.
- **Review mining failed.** Trustpilot blocked automated fetch (E23); the 20–50-reviews heuristic was not met; user-sentiment themes are unknown for all rivals.
- **No field telemetry** exists for any of the six products; all field cells are unknown.
- **No independent review occurred.** Single-agent analysis; high-risk rows (accessibility, privacy, pricing) were not second-reviewed.
- **Own eval is synthetic.** ScoreScribe's 0.8745 / 0.4785 numbers come from six synthetic fixtures; real piano and real Indian recordings are unvalidated (E01, E03, E05).
- **Freshness.** Rival capability claims decay; pricing and AI features use a 90-day ceiling. Recheck dates are in the gap register; evidence older than 90 days should be re-captured before it carries a decision.

### 10.2 Source index

| ID | Source | URL | Tier | Captured | Recheck by |
| :--- | :--- | :--- | :--- | :--- | :--- |
| E01–E07 | ScoreScribe local artifacts (README.md, docs/product/VALIDATION.md, docs/product/PROGRESS.md, docs/research/PIANIST_VIEW_UX.md, docs/research/INDIAN_SARGAM.md, engine/fixtures/*.json) | local workspace | primary (local) | 2026-12-17 | 2027-03-18 |
| E08 | AnthemScore homepage | https://www.lunaverus.com/ | primary (vendor) | 2026-12-18 | 2027-03-18 |
| E09, E22 | AnthemScore version history | https://www.lunaverus.com/versionHistory | primary (vendor) | 2026-12-18 | 2027-03-18 |
| E10 | AnthemScore purchase | https://www.lunaverus.com/purchase | primary (vendor) | 2026-12-18 | 2027-03-18 |
| E11, E12 | Klangio site and Transcription Studio | https://klang.io/ · https://klang.io/transcription-studio/ | primary (vendor) | 2026-12-18 | 2027-03-18 |
| E13 | Klangio Music Transcription Benchmark 2026 | https://klang.io/blog/music-transcription-benchmark-2026/ | vendor study (lead) | 2026-12-18 | 2027-03-18 |
| E14, E15 | Songscription site and pricing | https://songscription.ai/ · https://songscription.ai/pricing | primary (vendor) | 2026-12-18 | 2027-03-18 |
| E16 | Moises features | https://moises.ai/ · https://moises.ai/features/ | primary (vendor) | 2026-12-18 | 2027-03-18 |
| E17 | Moises review and pricing summary | https://www.stork.ai/en/moises-ai | secondary | 2026-12-18 | 2027-03-18 |
| E18, E19 | ScoreCloud site, Studio, Songwriter | https://scorecloud.com/ · https://scorecloud.com/studio/ · https://scorecloud.com/songwriter/ | primary (vendor) | 2026-12-18 | 2027-03-18 |
| E20 | Piano2Notes | https://piano2notes.com/ | primary (vendor) | 2026-12-18 | 2027-03-18 |
| E21 | MuScriptor (arXiv:2607.08168) | arXiv:2607.08168 | research / secondary summary | 2026-12-18 | 2027-03-18 |
| E24, E25 | Moises scale and Klangio Studio launch | Baidu Baike entries | secondary | 2026-12-18 | 2027-03-18 |
| E28 | Songscription background | Baijiahao 2025-07-01 · Hypebot 2025-07-03 | secondary | 2026-12-18 | 2027-03-18 |

---

## 11. Implementation status (2026-12-18 pass)

Status of the §9 roadmap after the implementation pass. **Source-only:** engine 0.2.0 / backend 0.2.0 / frontend 0.3.0 version strings were not bumped and the desktop installer was not rebuilt. Automated evidence: engine 71 passed, backend 10 passed, frontend build exit 0.

| Roadmap item | Bucket | Status | Evidence and limits |
| :--- | :--- | :--- | :--- |
| Key/meter hints before analysis + ambiguity badge | Quick Win | **Implemented** | `analyze_timing(..., meter_hint, key_hint)` validates hints, overrides the estimate, sets confidence 1.0 / `ambiguous=false`, records `timing.hints_used`; upload form sends hints; workspace shows estimate badges for auto settings. Tests: `test_roadmap_v04.py` (hints override, invalid hints ignored), `test_api.py` (`hints_used == ["meter","key"]`). **Not measured:** hinted meter/key accuracy on the 6 eval fixtures; badge not re-checked in a live browser. |
| Practice playback: 0.5×–1.0× without pitch change + metronome/count-in | Quick Win | **Implemented** | `Transport.tsx` rate slider applied to `<audio>` (`playbackRate`, `preservesPitch`) and to `SynthPlayer.setRate` (pitch preserved); WebAudio metronome clicks per measure with downbeat accent; one-measure count-in. **Not verified:** no audible/WebAudio test, no live browser or keyboard-operability check in this pass. |
| Auto hand separation + override | Quick Win | **Implemented** | Existing pitch-proximity/continuity assignment kept; `NoteEvent.hand` ("RH"/"LH"/null) override wins and persists through re-engrave; Notes drawer has a Staff select; `written_notes[].staff` reflects it. Tests: `test_roadmap_v04.py`, `test_api.py`. **Not measured:** ≥90% staff assignment on eval fixtures. |
| Sargam/Indian real-recording validation + tonic confidence | Quick Win | **Partial** | Tonic confidence implemented (`sa.confidence`, `confidence_kind` = `key_estimate` / `note_histogram` / `manual`) and shown in `SargamView` and text export. **Not done:** ≥10 real Indian recordings annotated, tonic/swara accuracy — no real recordings available (G17 still open). |
| Batch processing (10 files) + CSV timing export | Quick Win | **Implemented** | `sscribe batch <files/folders...> --out DIR` writes per-file folders + `batch_summary.json` (exit 0 only if all done and none missing); `timing.csv` artifact (`beat_index,time_sec,is_downbeat,measure,beat_in_measure,meter,bpm,key,tempo_stability`) written by run/import/reengrave and downloadable as `timing_csv`. Tests: `test_roadmap_v04.py` (10 files, pipeline monkeypatched), `test_pipeline.py`, `test_api.py`, `test_import.py`. **Not done:** a real 10-file end-to-end batch through detection (test stubs the pipeline). |
| Offset-aware transcription upgrade | Table Stakes | **Not implemented** | Blocked: ByteDance checkpoint URL still returns HTTP 500; no MuScriptor evaluation. Onset+offset F1 remains 0.4785. |
| Score-level direct editing | Table Stakes | **Partial** | Clicking a notehead selects the matching `written_notes` entry and opens it in the Notes drawer (pitch, length, staff, delete, add, undo/discard; provenance kept). **Not done:** drag on the score, Playwright end-to-end test. |
| Chord symbols from detected notes | Table Stakes | **Implemented** | New `chords.py` (10 templates: maj, m, 7, m7, maj7, dim, dim7, m7b5, aug, sus4, sus2); one symbol per measure by duration-weighted pitch classes; `chord_overrides` (unparseable or unknown measure → warning); `emit_chord_symbols` toggle; MusicXML `<harmony>`; Settings drawer controls; shown in workspace. Tests: `test_chords.py` — **24/24 (100%)** on six synthetic progressions (≥80% criterion met on synthetic only; not measured on the 6 audio eval fixtures). |
| Link import + MIDI/MusicXML import | Table Stakes | **Partial** | MIDI/MusicXML/MXL import implemented: `importing.py`, `sscribe import`, `POST /api/jobs/import`, upload-panel file input; imported jobs are `done` immediately, play through the synth only, and reject retry (409). Tests: `test_import.py` (MusicXML round trip incl. reengrave + chord override, MIDI round trip, bad type 400, broken file 422), `test_roadmap_v04.py`. **Not done:** YouTube-style link import (network/third-party download; conflicts with local-first scope). |
| Stem separation pre-pass + multi-instrument mode | Strategic Bet | **Not implemented** | — |
| Arrangement difficulty (beginner → advanced) | Strategic Bet | **Not implemented** | — |
| OMR ingest (PDF/photo → MusicXML) | Strategic Bet | **Not implemented** | — |
| Deterministic offline command bar | Strategic Bet | **Not implemented** | — |
| Lane A gate A2 — strengths regression pack | Lane A | **Implemented** | `engine/tests/test_regression_pack.py` (6 tests): offline run with sockets patched, runtime ≤ audio duration, Sargam mapping, re-engrave provenance, traceability, evaluation reproducibility. |
| Lane A gate A4 — job lifecycle reliability | Lane A | **Implemented** | `backend/tests/test_lifecycle.py` (3 tests): cancel queued job leaves no orphan states; retry after failure completes; restart with active job → error, no active stage states, retry succeeds. Fixed `_load_existing` to mark interrupted `active` stage states as `failed`. |
| Lane A gates A1 / A3 / A5 | Lane A | **Not done** | A1 needs ≥20 licensed real recordings; A3 needs a manual WCAG 2.2 AA walkthrough; A5 needs a clean Windows VM install. |

**Bug fixed during validation:** Verovio's import-time default resource path is not inherited by worker threads, so PDF export from a FastAPI threadpool thread failed with "Bravura font could not be loaded". `musicxml_to_svg_pages` now sets the resource path on every toolkit; regression test `test_musicxml.py::test_pdf_export_works_from_worker_thread`.

**Post-pass update (2026-12-18, later):** the table above records the source-only state. Since then a bug-hunt pass (8 defects fixed) and a follow-up pass landed: per part/voice tie merge, imported mid-score tempo and meter changes, standard MusicXML chord `<kind>` values, OSMD last-system stretch; live browser verification of the UI flows above was done; held-out eval re-run matched `benchmark_report.json`; and the desktop installer was rebuilt (`ScoreScribe-Setup-0.3.0.exe`, 286,083,131 bytes, packaged smoke test passed). Engine 82 passed, backend 13 passed. Remaining open items are unchanged: A1 real recordings, A3 accessibility walkthrough, A5 clean-VM install, offset-aware model (ByteDance checkpoint), Playwright e2e, drag editing, link import. Evidence: `docs/product/VALIDATION.md` §13–§14.

---

VERIFIED: ScoreScribe's local artifacts (eval_report.json, runtime_check.json, indian_report.json, README, VALIDATION.md, PROGRESS.md, PIANIST_VIEW_UX.md, INDIAN_SARGAM.md, code inventory); official pages and changelogs for AnthemScore, Klangio, Songscription, Moises and ScoreCloud fetched on 2026-12-18; Klangio's 130-clip benchmark page fetched 2026-12-18; MuScriptor secondary summaries.
ASSUMED: ScoreScribe 0.3.0 / sc-engine 0.2.0 is the baseline; the user-confirmed rival set and desk-research mode stand; prices are in the currency displayed at capture; RICE Reach values are ⚠️ estimates because no telemetry exists; the Klangio benchmark is a medium-confidence vendor lead.
NOT VERIFIED: any rival's real accuracy, usability, accessibility or performance (no live trials, no installs, no purchases); user-review sentiment (Trustpilot blocked); Moises and ScoreCloud accuracy (not in the vendor benchmark); ScoreScribe accuracy on real piano or real Indian recordings (synthetic fixtures only); field telemetry for all six products; independent review of high-risk rows. Tools that would settle these: licensed real-recording eval sets, a moderated task test, axe-core plus a manual WCAG 2.2 AA walkthrough, and a matched-condition head-to-head transcription benchmark.
