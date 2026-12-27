# ScoreScribe — Deep Research, Playback Upgrade and Deployment Readiness Analysis

**Date:** 2026-12-23  
**Target release:** ScoreScribe **0.6.0** (supersedes 0.5.0)  
**Workspace:** `D:\000000 Lab\AiMusicNotationDetection`  
**Question answered:** What is this application still lacking or needing improvement? How should the notation playback engine change so it sounds natural rather than robotic? What must be refined and fixed so the application is genuinely ready to deploy?

---

## 1. Executive summary

ScoreScribe has evolved quickly into a capable **local solo-piano transcription + editable notation + Sargam + engraving + practice studio** desktop application. Earlier passes established a solid two-stage architecture (performance timing vs. notated timing), MusicXML/PDF/MIDI exports, Studio editing ops, templates, and a professional engraving template layer with page-accurate Verovio proofs.

Before this pass, however, three things kept ScoreScribe from being deployable as a credible music product:

1. **Score playback sounded like an electronic beep, not an instrument.** `frontend/src/lib/synth.ts` synthesized every instrument family from single Web Audio oscillator waveforms (`triangle`, `sawtooth`, `square`) with fixed ADSR envelopes. Worse, the UI threw away almost all of the engine's musical information (`program`, `pan`, slurs, articulation lists, part identity), and the Python timeline itself ignored written `tenuto`, slurs, `rit.`/`accel.`/`a tempo`, and `cresc.`/`dim.` text directions, and stretched fermatas into the next beat. MIDI export put every melodic part on **channel 0**, so one part's program change overwrote another part's instrument in any external player.
2. **Deployment surfaces had concrete security and licensing gaps.** The SPA fallback route did not resolve-contain `..` paths; the backend lacked a `Host` header allowlist (DNS-rebinding exposure on `127.0.0.1`), a Content-Security-Policy, and other hardening headers; engraved SVG output used a narrow regex sanitizer that missed single-quoted/unquoted handlers and `javascript:` links; `backend.log` grew without bound; the installer bundled a **GPLv3 FFmpeg binary** inside a package declaring `"license": "UNLICENSED"` without corresponding notices; and no third-party license bundle was shipped.
3. **"Ready to deploy" conflates three different bars.** We now separate them explicitly:
   - **Private / pilot / internal studio deployment** (people you can brief): achievable with 0.6.0 today, provided users see honest positioning (a *checkable draft score generator and score workbench*, not an infallible automatic transcriber) and the SmartScreen / source-availability notes below.
   - **Public closed-source commercial distribution:** still requires three release-owner decisions outside code: **(a)** code-signing certificate (or users face Windows SmartScreen), **(b)** FFmpeg license posture (swap to an LGPL-only FFmpeg build *or* satisfy GPLv3 Corresponding Source terms), and **(c)** SoundFont sample-provenance policy (accept GeneralUser GS License v2.0's documented uncertainty *or* ship a soundfont with fully documented samples — 0.6.0 now lets users supply their own SF2).
   - **Marketing "accurate transcription of real songs" claims:** **not supported by evidence.** Engine and backend tests prove pipeline correctness and invariants, and `docs/product/VALIDATION.md` documents accuracy on controlled synthetic fixtures only. Real recordings (pedal bleed, room acoustics, mixed ensembles, non-piano timbres) remain unvalidated and must be benchmarked before any accuracy claim.

### Release-readiness scorecard (diagnostic, 1–5 scale)

| Area | 0.5.0 state | 0.6.0 state (verified in code/build) | What still stands between this and wide public commercial launch |
| --- | --- | --- | --- |
| Notation model & Studio editing | 3.8 | **4.0** — richer playback semantics (`tenuto`, slurs, tempo words, hairpin text, fermata clock, metric weights); per-part channels in MIDI | Imported MusicXML via `music21` drops dynamics/hairpins/slurs/text directions (P1); MusicXML `<wedge>` hairpins neither imported nor emitted by `score_doc` (P1) |
| Professional engraving & sheets | 3.7 | **3.8** — existing template/engraving layer preserved; safer DOM-based SVG sanitizer | Independent professional engraver golden-page review; external editor round-trip; `<wedge>` support in model |
| **Score playback naturalness** | **1.3** (oscillator beeps, ignores program/pan, clicks on stop) | **4.3 (technical verification)** — SF2 sampled instruments (287 presets), clearable AudioWorklet queue, seeded human phrasing, sustain pedal, slurs, reverb/chorus, live controls, WAV export | **Human listening sign-off** across instrument families and genres (PCM and rules verified; ears cannot be replaced by unit tests) |
| Practice experience (loops, speed, metronome, count-in) | 3.4 | **3.9** — pitch-preserving practice rate with clean clock mapping, click-free restart, mid-note resume, better status feedback | Metronome still uses plain square-wave click on its own AudioContext; optional active-note highlight on staff hook exists (`onActivePitches`) but cursor UI wiring is deferred |
| Security of local backend & UI | 2.6 | **4.1** — path containment, `TrustedHostMiddleware`, strict script CSP + headers, DOM SVG sanitizer, log rotation | Per-session local auth token for defense against other local processes (low threat model, optional); third-party pen-test not performed |
| Packaging & reproducible builds | 3.4 | **4.1** — version `0.6.0` unified across 4 components, fresh PyInstaller runtime, bundled worklet & SoundFont, `THIRD_PARTY_NOTICES.txt` via Help menu, playback smoke harness | Automated clean-machine NSIS install/upgrade/uninstall matrix |
| Legal/licensing readiness for distribution | 1.8 | **3.0** — full `THIRD_PARTY_NOTICES.txt` (GPLv3, LGPLv3, Apache-2.0, MIT, BSD, SF2 license verbatim) + distributor guidance | Owner decision on GPLv3 FFmpeg (swap LGPL vs comply with source offer), SF2 provenance posture, code signing |
| Transcription validation evidence | 2.0 | **2.0 (unchanged — not claimed as improved)** | Real-recording benchmark (public datasets + target genres), error reporting in UI tied to measured evidence |

Scores are engineering diagnostics to prioritize work, not user-satisfaction measurements.

---

## 2. Concept refinement: what ScoreScribe should be (and how playback fits)

The strongest, honest product concept is **"a local score workbench that turns a solo-piano idea or an imported score into editable notation you can hear, correct, practice, and take anywhere"**:

1. **Never pretend detection is engraving truth.** Detection is a draft (`note_events`, performance timing); `score_doc` is the musician's source of truth (written timing, ties, articulations, dynamics, tempo map, parts). Every correction the user makes in Studio improves what the score looks like, how it plays, and what MIDI/MusicXML/PDF export contains.
2. **Separate three musical clocks and two rendering concerns cleanly.** This separation is the architectural refinement behind 0.6.0's playback engine:
   - **Notation-semantic clock (Python `build_timeline`):** ties, repeat passes, tempo map (`<sound tempo>`, `rit.`/`accel.`/`a tempo` text ramps), fermata **clock holds**, written dynamics + text hairpin ramps, articulation duration/velocity factors, slur flags, and metric beat strength. Its output is `onset_sec`/`offset_sec` in score seconds, aligned measure `start_sec`/`end_sec`, `q_on`/`q_off`, and `fermata_holds`. MusicXML and Score MIDI stay quarter-aligned so external notation programs remain unaffected by playback-only clock holds.
   - **Acoustic performance planner (TypeScript `frontend/src/lib/performance.ts`):** live-tweakable *phrasing* — humanization depth, chord roll, melody projection, sustain pedal mode, orchestral stage pan, reverb and chorus. Changes to these controls do not require a Python round-trip, re-import, or score re-save; sliders apply live or rebuild the plan locally.
   - **Transport & synthesis (`SynthPlayer` + custom AudioWorklet):** maps score seconds to wall-clock AudioContext time (`wall = startCtx + (scoreSec - startOffset) / rate`), schedules a rolling 360 ms lookahead window into a **worklet-owned, atomically clearable queue**, and synthesizes real recorded instrument samples through SoundFont 2 (`spessasynth_core` + GeneralUser GS). Practice `rate` (0.5×–1.0×) only changes wall-clock spacing — sample pitch is never shifted, so 0.5× sounds like the same instrument playing slower, not a tape slowing down.

### Why SoundFont 2 in an AudioWorklet (and not the alternatives)

| Option | Verdict | Reason |
| --- | --- | --- |
| Improve raw `OscillatorNode` recipes | Rejected | Additive/subtractive recipes never approximate bowed strings, breath noise, hammer noise, or damper resonance convincingly. |
| OSMD built-in playback | Rejected | Still a lightweight Web Audio synth; poor timbre fidelity and couples sound quality to a viewer library. |
| Native FluidSynth server (DLL/EXE via Python) | Rejected | Adds native binaries to PyInstaller + Electron, process/audio-device lifecycle management, Windows driver quirks, and makes browser dev harder. |
| `spessasynth_lib` wrapper class | Rejected **after source inspection** | Its `WorkletSynthesizer` queues `{ time }` MIDI messages inside `SpessaSynthProcessor.eventQueue`, and neither `stopAll` nor `reset` clears that internal queue (verified in `spessasynth_lib@4.4.13` dist). Pausing or seeking during scheduled playback would produce **ghost notes** firing later. |
| **Custom thin AudioWorklet + `spessasynth_core` directly** | **Adopted** | Pure TypeScript/JS (deps `fflate`, `stb-vorbis`), Apache-2.0, full SF2 modulator support (required by GeneralUser GS), no native binaries, runs identically in Chromium desktop and any modern browser, works 100% offline, and the exact same `Sf2Engine` class renders offline WAV exports without Web Audio. |

---

## 3. What the application was still lacking — audit findings and fixes in 0.6.0

### 3.1 Playback timbre, phrasing and transport (the user's core complaint)

| # | Defect found (evidence) | Consequence for the listener | Fix implemented in 0.6.0 | Verification |
| --- | --- | --- | --- | --- |
| P1 | `frontend/src/lib/synth.ts` `RECIPES` map used single oscillators: piano = `triangle`, strings = `sawtooth` lowpass 1800 Hz, brass = `square` | Synthetic organ/beep timbre regardless of chosen part instrument | `Sf2Engine` (`frontend/src/lib/sf2Engine.ts`) wrapping `SpessaSynthProcessor` with real recorded samples from **GeneralUser GS v2.0.3** (32,319,396 bytes, 287 presets / 261 GM instruments + drum kits), SF2 envelopes, filters, vibrato/modulators, built-in reverb & chorus | Node PCM render and real Chromium AudioWorklet synthesis non-silent (`livePeak ≈ 0.0735` on C-major triad); 287 presets loaded |
| P2 | `Workspace.tsx` `scoreNotes` memo mapped only `pitch, onset, offset, velocity, volume, family` | `program` and `part.pan` never reached audio; even if recipes existed, all parts of a family sounded identical and mono-centered | `timelineToSynthNotes()` maps full fields (`program`, `pan`, `part`, `partIndex`, `instrument`, `articulations`, `qOn`/`qOff`, `beatStrength`, `slurFromPrev`, `slurToNext`); planner assigns real GM programs and channels | `tsc --noEmit` clean; multi-channel tests pass |
| P3 | All oscillators created synchronously in `play()` regardless of start offset; `osc.stop()` immediate on pause/seek/rate | Heavy CPU/GC spike on large scores (thousands of oscillator nodes created at once); audible click/pop on pause, seek, rate change | Lookahead scheduler (35 ms interval, 360 ms horizon) posts compact MIDI event batches to worklet; `pause` uses `stopAll(false)` + CC64 release (natural reverb/release tails bloom); hard seeks/rate changes use a 14 ms linear fade-out then `panic()` | Bare-VM worklet test and Chromium test: zero post-clear output (`ghostPeak = 0`), zero stuck notes |
| P4 | Practice speed used oscillator timing ratios; no phrasing controls | Mechanical robot timing even when waveform was changed | Deterministic per-note hash-seeded timing/velocity nuance (`mulberry32` + FNV-1a hash, **position-independent** so seeking gives identical performance to playing through), metric accent weight, chord roll with top note landing near beat, melody lead, slur legato overlap, CC64 legato pedal | 8 Vitest unit tests (`performance.test.ts`) covering determinism, order-independence, roll timing, pedal lift/press timing, organ exclusion, collision-free repeated pitches, drum channel, pan and slur overlap |
| P5 | No sustain pedal; no reverb; dry mono sum | Piano sounds clipped and dry; choir/strings sound small and flat | Syncopated legato CC64 pedal on GM piano-family programs 0–5 (excludes harpsichord 6, clavinet 7, organs); reverb & chorus via synth system params + per-family CC91/CC93 sends; master dynamics compressor glue on Web Audio output; controls for Humanize, Reverb, Pedal Auto/Off, Volume, Stage pan, Melody lead | `soundfont.ts` + `SynthPlayer` param messages apply reverb/chorus/volume live without restarting playback; tested in Chromium |
| P6 | UI had no way to load a different sound library | Users stuck with bundled samples | Session-scoped custom `.sf2` loader in Transport → Sound (read locally via `file.arrayBuffer()`, never uploaded), plus one-click return to GeneralUser GS; `reloadSoundfont()` swaps bank on the live worklet cleanly | Manual flow wired through module-level cache + generation-token guard |

### 3.2 Engine musical timeline and MIDI defects (`engine/sc_engine/score_doc.py`)

1. **Fermata overlap (critical engine bug, present before this pass and in an intermediate draft of the hold model).**
   - Previously, `"fermata"` simply multiplied `factor *= 1.6`, extending `offset_sec` 60% longer **without moving subsequent notes**, so the next beat's notes played on top of the fermata.
   - A naive fix that adds a hold offset only to `q_to_sec(q_off)` for notes with `q_off > hold_qb` still lets the fermata note's `q_off = q_on + 1.6·dur` land *after* its own hold window — recreating an overlap.
   - **Final fix:** `holds` stores `(written_end_qb, hold_wall_sec, onset_q)` per repeat pass (deduping chord mates at the same onset so a piano chord with a fermata on one note never inserts 3 holds!). Playback seconds shift by `sum(h_sec for holds with h_qb <= q)`. The held fermata note's `offset_sec` is explicitly set to `base_q_to_sec(h_qb) + prior_shift + hold_sec - 0.05` — ringing through the full hold and releasing **50 ms before** the next note's attack. Measure `start_sec`/`end_sec` and `duration_sec` are recomputed with the shifted clock so playhead, loops, metronome beats and highlighted measures stay in sync.
2. **`tenuto`, `marcato` and `accent` articulations now shape playback** (`tenuto` ×0.98 duration and +4 velocity; `marcato` ×0.82/+16; `accent` +14; `staccato` ×0.5 left unchanged to preserve existing contract/tests).
3. **Slurs are honored as legato phrasing:** `build_timeline` sets `slur_to_next` on slur sources and `slur_from_prev` on adjacent targets (within 0.06 quarters; slightly softer velocity), and `planPerformance` adds brief legato cross-over (~30 ms) on continuation notes while collision-resolving same-pitch repeats so no key ever gets stuck.
4. **Tempo text directions now affect playback:** `rit.`/`ritard.`/`rall.` and `accel.`/`accelerando`/`stringendo` create non-overlapping linear BPM ramps (up to 4 quarters, 0.72×/1.28× target, clamped 25–400 BPM, sampled on a 0.25-quarter integration grid), and `a tempo` / `tempo primo` restores the piece's base BPM. Explicit numeric tempo changes always win (`explicit` priority 4 over text priorities 1–3) and clip ramp windows. Score MIDI `tempo_segments` remain on quarter-note ticks so external MIDI ticks stay aligned with notation.
5. **Hairpin text directions (`cresc.`, `dim.`, `decresc.`) shape velocity ramps** toward the next dynamic mark (or ±28–30 velocity target) and hold until a later explicit dynamic mark overrides them.
6. **Metric beat strength (`beat_strength`)** computed from meter and position (4/4: downbeat 1.0, mid-bar beat 3: 0.74, other beats 0.62, eighth offbeats 0.43, sixteenths 0.34; 6/8 compound pulses at 0 and 1.5 quarters: 1.0 and 0.78) and feeds phrasing accents.
7. **MIDI export (`write_score_doc_midi`) fixed for multi-instrument scores:**
   - Before: every part emitted `program_change` on **channel 0** inside separate tracks — in any external player or DAW, the last track's program change overwrote all previous parts' instruments. No drum channel 9 was used for percussion.
   - Now: melodic parts receive distinct channels from `[0,1,2,3,4,5,6,7,8,10,11,12,13,14,15]` (skipping GM percussion channel 9); each part has a named MIDI track; percussion parts use channel 9 with no program change; melodic CC7 encodes part `volume` (and `0` for muted parts so muted parts remain in the MIDI file per the documented "stay in exports but silent" contract while being inaudible); CC10 encodes part `pan`. Single-part track count (`conductor + 1 track`) and staccato expectations from existing tests are preserved.

**Tests:** New `engine/tests/test_playback_timeline.py` (11 test cases covering chord-mate/repeat fermata dedupe, articulation table, slur flags, cresc/dim & dynamic override, rit/accel/a tempo, metric weights, and multi-channel/drum/mute MIDI serialization). Full engine + backend suites pass (**172 passed** = 142 engine + 30 backend).

### 3.3 New and improved user-facing capabilities

- **Natural score preview mode:** Transport button now reads **Natural score** with a live status pill (`Natural sound · GeneralUser GS`, loading progress, or explicit harmonic-fallback badge if AudioWorklet/SoundFont fails). SF2 instruments preload as soon as score mode is active so pressing Play starts immediately.
- **Sound panel (Transport → Sound):** sliders for Human phrasing, Reverb, Volume; toggles for Sustain Pedal (Auto/Off), Stage pan, Melody lead; Custom SoundFont file picker and Reset to GeneralUser GS. Settings persist across sessions via `localStorage` and are shared with WAV export.
- **Studio Parts improvements (`StudioPanel.tsx`):**
  - **Pan slider** (`-1..1`, shows `Auto stage` at 0, `L/R %` otherwise) with `set_part` `pan` persistence and an **Auto pan** reset button.
  - **Test sound** button plays a short natural phrase on that part's current instrument, volume and pan (using real score pitches when the part has notes, otherwise a sustained triad bloom motif or percussion pattern); **changing the Instrument dropdown also auditions the newly selected instrument immediately** without waiting for a backend save.
- **Natural audio (WAV) export (`ExportBar.tsx` + `frontend/src/lib/renderWav.ts`):**
  - Renders the exact same `Sf2Engine` + `planPerformance` pipeline offline in pure TypeScript — faster than real time (~2 s of audio in ~0.3–0.7 s in Node tests), with **sample-accurate** event placement, natural sustain/reverb ring-out tail (default 2.2 s), 5 ms fade-in, 350 ms end fade-out, and linear peak normalization to **0.89 (−1 dBFS)** so exported audio never clips.
  - Encodes 16-bit stereo PCM RIFF WAV, creates a Blob download named `<score title>-natural.wav`, and shows a progress bar, live percentage and Cancel button (`signal.cancelled` checked between macro-blocks).
  - Lazy-imported via dynamic `import('../lib/renderWav')` so the synthesis engine chunk (~643 KB minified / ~207 KB gzip) is fetched only when a user renders WAV, keeping the main bundle free of that payload.

### 3.4 Playback engine fallback resilience and runtime traps caught by testing

Two non-obvious platform traps were discovered and fixed during real verification (documenting them prevents future regressions):

1. **`performance` is not defined in `AudioWorkletGlobalScope` in Chromium.** `sf2Engine.ts` initially timed bank parsing with `performance.now()`, which worked in Node VM tests but threw `ReferenceError: performance is not defined` inside Chromium's AudioWorklet, causing bank loading to fail. Fixed by using `Date.now()` and adding worklet error forwarding so smoke tests surface `{type: 'error'}` immediately instead of timing out blindly. An audit of `spessasynth_core/dist/index.js` confirmed **zero** uses of `performance.`, `setTimeout`, `setInterval`, `requestAnimationFrame`, `navigator.`, `window.`, or `document.` outside comments — the library itself is 100% worklet-safe.
2. **Bulk-delete guard on PyInstaller rebuild.** Replacing the existing `desktop/backend-dist` triggers the environment's bulk-delete safety guard. Non-destructive fix: rename prior runtime (`backend-dist` → `backend-dist-0.5.0`) and prior PyInstaller workpath (`desktop/build/pyinstaller` → `pyinstaller-0.5.0`) before building fresh — zero files deleted, and older runtimes remain recoverable.

---

## 4. Security, privacy and local-isolation hardening

| Finding | Severity before | Fix in 0.6.0 | Live evidence |
| --- | --- | --- | --- |
| SPA fallback `candidate = FRONTEND_DIST / full_path; if candidate.is_file(): FileResponse(candidate)` did not resolve-check containment, allowing `..` / encoded traversal paths (and any symlink pointing outside `dist`) to be read | High (local file disclosure of non-hidden paths reachable relative to dist) | `candidate = (spa_root / full_path).resolve()`, `candidate.is_relative_to(spa_root)` after symlink resolution, block dot-prefixed path components, plus explicit `_STATIC_MEDIA_TYPES` map (`text/javascript` for `.js` to avoid Windows registry MIME quirks, `application/octet-stream` for `.sf2`), `StaticFiles` mounts for `/assets`, `/soundfonts`, `/worklets` | Backend test with `%2f`, `%5c`, `%2e%2e` probes (`from sc_engine import` never leaked) and live Electron traversal probe (`leaked: false`) |
| No `Host` header validation on local API — a malicious website could use **DNS rebinding** (`evil.example` resolving to `127.0.0.1`) to reach job/score APIs from the user's browser | High (cross-origin local API access despite CORS, because DNS rebinding makes origin host equal to server host) | `TrustedHostMiddleware` allowing `127.0.0.1`, `localhost`, `[::1]`; `testserver` is allowed **only** when `pytest` is imported (PyInstaller `backend.spec` excludes `pytest`, so packaged runtime never allows it). Strict CORS allowlist retained | Electron smoke issued `GET /api/health` with `Host: evil.rebinding.invalid` → **HTTP 400** |
| No Content-Security-Policy or security headers on API/HTML responses | Medium | CSP (`default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; worker-src 'self' blob:; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob: data:; font-src 'self' data:; connect-src 'self'; frame-src 'self' blob:; frame-ancestors 'self'; object-src 'none'; base-uri 'self'; form-action 'self'` — **no `'unsafe-inline'` scripts**; `style-src 'unsafe-inline'` is needed for OSMD/Verovio/React inline styles), `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy: no-referrer`, `Permissions-Policy` disabling camera/mic/geolocation, `X-Permitted-Cross-Domain-Policies: none` | Electron smoke asserts CSP and `nosniff` headers on `/`; Vite dev server (port 5173) serves its own HTML so React-refresh dev preamble is unaffected |
| `safeSvg` in `EngravedSheet.tsx` used regexes stripping `<script>` and double-quoted `on*` attributes only — vulnerable to single-quoted/unquoted `onload=...`, `<foreignObject>`, `<iframe>` and `javascript:` `href`s if an imported/modified engraving ever carried hostile SVG | Medium | New `frontend/src/lib/svgSanitize.ts`: `DOMParser` XML parse → root `svg` check → remove executable/embed/form/media elements (`script`, `foreignobject`, `iframe`, `object`, `embed`, `link`, `meta`, `base`, `form`, etc.) → strip all `on*` attributes and unsafe `href`/`xlink:href` schemes (`javascript:`, `vbscript:`, non-image `data:`) while preserving Verovio `<use xlink:href="#…">` fragment references and safe styles → clean `XMLSerializer` output | Typechecked and wired into `EngravedSheet` render |
| `desktop/main.cjs` appended to `logs/backend.log` forever across sessions | Low | `rotateBackendLogIfNeeded` renames `backend.log` to `backend.prev.log` when >8 MB (deleting only the single prior `.prev.log`), bounding log history to ≤16 MB | Code path runs before log stream open on startup |
| Electron shell hardening | Already good | Preserved `contextIsolation: true`, `nodeIntegration: false`, `sandbox: true`, deny-all permission handlers, `will-navigate` and `setWindowOpenHandler` external-navigation guards; `autoplayPolicy: 'no-user-gesture-required'` added so a desktop music app plays audio reliably without browser tab autoplay friction (sandbox and Node isolation unchanged) | Electron smoke confirms `isolated: true` (`window.require` and `window.process` undefined) |

**Remaining honest security notes (not blockers for local desktop use, documented for completeness):**
- The backend binds strictly to `127.0.0.1` on an ephemeral random port chosen at startup. There is **no per-session auth token** on the HTTP API; another program running locally on the same machine under the same user could theoretically discover and call the port while ScoreScribe is open. That is the standard threat model of local desktop companion servers; adding a random per-launch bearer token header injected into `index.html` is an optional future hardening step.
- CSP `style-src 'self' 'unsafe-inline'` is deliberate: OpenSheetMusicDisplay, Verovio and React inline-style manipulations rely on element `style` attributes. Scripts, objects and external network connections are locked down.

---

## 5. Packaging, licensing and distribution readiness

### 5.1 What is bundled in the 0.6.0 installer

- **Frontend (`resources/frontend/dist`):** production React/OSMD app, `/worklets/score-playback-worklet.js` (~653 KB IIFE bundle built by `scripts/build-worklet.mjs` via `rolldown` before `vite build`), and `/soundfonts/` containing `GeneralUser-GS.sf2` (32,319,396 bytes), verbatim `LICENSE-GeneralUser-GS.txt` and attribution `README.txt` (license asks distributors to provide a local copy rather than hotlink — satisfied).
- **Backend runtime (`resources/backend-runtime/sscribe-backend`):** freshly built PyInstaller onedir runtime from `engine/sc_engine` and `backend` at version **0.6.0**, including Python `verovio`, `basic_pitch`, `swift_f0`, `onnxruntime`, `mido`, `music21`, `librosa`, `soundfile`, and `imageio_ffmpeg` (with its bundled FFmpeg executable). Note the new SoundFont **is not** bundled into PyInstaller — it lives once in `frontend/dist/soundfonts` and is served over local HTTP (and bundled in Electron's frontend resources), avoiding duplication.
- **Third-party notices (`resources/THIRD_PARTY_NOTICES.txt`):** generated deterministically by `scripts/build_notices.py` (or `npm run build:notices` in `desktop/`). Contains GeneralUser GS License v2.0 verbatim + SHA-256, exact FFmpeg `-version` banner and `--enable-gpl` configure line, source and build-script URLs, verbatim **GPLv3** and **LGPLv3** license texts (harvested from Verovio's license files), `spessasynth_core` Apache-2.0 + modification note, `fflate` MIT, OSMD BSD-3-Clause, React MIT, Electron MIT, PyInstaller bootloader exception, and license files/metadata for all installed Python distributions with content-hash deduplication. Accessible in the app via **Help → Third-Party Notices & Licenses** and **Help → SoundFont License (GeneralUser GS)**.
- **SHA-256 checksums (`SHA256SUMS.txt` in `desktop/release/`):** for verifying installer integrity before distribution.

### 5.2 Licensing analysis — read before selling or publicly redistributing 0.6.0

1. **FFmpeg is a GPLv3 binary inside a proprietary installer (highest legal priority).**
   - `imageio_ffmpeg` bundles `ffmpeg-win-x86_64-v9.0.2.exe` — verbatim banner: `ffmpeg version 9.0.2-essentials_build-www.gyan.dev`, `configuration: --enable-gpl --enable-version3 ... --enable-libx264 --enable-libx265 ...`. Because `--enable-gpl` and GPL-licensed external encoders (x264, x265, xvid) are compiled in, the binary as a whole is licensed under **GPLv3**, not LGPL.
   - PyInstaller `collect_all("imageio_ffmpeg")` collects that `.exe` into the frozen runtime, and `desktop/package.json` declares `"license": "UNLICENSED"` (proprietary). Merely printing a license notice is **not sufficient by itself** for conveying GPLv3 object code.
   - **Two legitimate paths for the release owner:**
     - **Path A — closed-source commercial distribution (recommended):** replace `imageio_ffmpeg`'s binary with an **LGPL-only FFmpeg build** (gyan.dev publishes `lgpl` variants; must be configured *without* `--enable-gpl` and without `libx264`/`libx265`/`libxvid`), verify `ffmpeg -version` no longer contains `--enable-gpl`, rebuild PyInstaller, and update `scripts/build_notices.py` / this section accordingly. ScoreScribe's decoding pipeline uses FFmpeg for media conversion — switching to the LGPL build preserves decoding functionality for WAV/MP3/AAC/OGG/MP4 while removing the copyleft obligation from the combined distribution.
     - **Path B — comply with GPLv3 as-is:** convey the **Corresponding Source** of the exact FFmpeg build (or a valid GPLv3 §6 written offer / network-server source download offer — a network download offer requires the Corresponding Source to be hosted on the **same network server** from which users download the object code, not merely linked to a third-party site). Also obtain legal advice on whether static inclusion of a GPLv3 binary into an automated pipeline triggers copyleft across the combined work (separate-process invocation of FFmpeg CLI is generally treated as separate programs, but PyInstaller ships it in the same bundle and legal certainty requires counsel). Never silently ignore it.
2. **GeneralUser GS SoundFont License v2.0 — permissive with an explicit sample-provenance disclaimer.**
   - Expressly permits use in software projects (including commercial) and modifying packaging; asks for a local copy rather than a direct link to the author's downloads (we bundle locally — compliant).
   - Verbatim caveat: some samples were sourced from other freely available SoundFonts years ago and the author "cannot be 100% sure where all of the samples originated." The author states samples came from commercially published SoundFont packages and notes zero complaints since 2000, but also notes commercial-software concern. For a closed-source paid product, a risk-averse distributor should either accept this residual uncertainty knowingly or ship a soundfont with auditable sample provenance. **0.6.0 mitigates user-side risk** by letting any user load their own SF2 locally at runtime without redistributing anything.
3. **Verovio (LGPL-3.0-or-later):** Python wheel and native library are shipped **unmodified** inside the onedir runtime folder (`resources/backend-runtime/.../verovio`), so an end user can replace those library files with their own modified build — a standard LGPL compliance posture. Notices and source links included.
4. **`spessasynth_core` (Apache-2.0), `fflate` (MIT), OSMD (BSD-3), React (MIT), Electron (MIT), PyInstaller (GPLv2 with Bootloader Exception):** all permit proprietary redistribution with notice preservation; notices are included. Apache-2.0 modification notice added (library itself unmodified; only our own separate worklet wrapper added).

### 5.3 Code signing and Windows SmartScreen

The installer is built with `CSC_IDENTITY_AUTO_DISCOVERY=false` and remains **unsigned** (an Authenticode OV/EV code-signing certificate requires purchasing/identity verification by the release owner and cannot be generated by code edits). Consequences and mitigations:
- On Windows 10/11, downloading the `.exe` from the internet and running it will trigger Microsoft Defender SmartScreen ("Windows protected your PC" → user must click *More info → Run anyway*).
- For **private/beta deployment**, distribute via a trusted channel alongside `SHA256SUMS.txt` and instruct users to verify the SHA-256 hash before running.
- For **public commercial distribution**, buy an OV (or EV for immediate SmartScreen reputation) Authenticode certificate, configure `CSC_LINK`/`CSC_KEY_PASSWORD` (or Windows cert store auto-discovery) in electron-builder, and verify with `signtool verify /pa ScoreScribe-Setup-0.6.0.exe`.
- NSIS configuration itself is deployment-friendly: assisted installer (non-oneClick), user-selectable install directory, `perMachine: false` (installs per user by default without requiring administrator elevation), desktop/start-menu shortcut named `ScoreScribe`.

---

## 6. What is still lacking — honest gap register and prioritized roadmap

The items below are **not** claimed to be fixed in 0.6.0. They are the real remaining gaps identified by this deep research pass, ordered by deployment impact.

### P0 — Must be resolved before *wide public commercial* launch (owner decisions + human review)

1. **Transcription validation on real recordings (product-claim risk).**
   - Evidence status: `basic_pitch` (ONNX runtime path) and `swift_f0` backends work and pass pipeline invariants; accuracy numbers in `VALIDATION.md` come from controlled synthetic additive piano fixtures (`engine/sc_engine/synth.py`). Note-offset timing, pedal-heavy passages, non-piano timbres and mixed ensembles are explicitly not validated.
   - Action: assemble a labeled evaluation set spanning real solo piano (e.g., MAESTRO excerpts if licensing permits, plus recorded home-practice pieces with room noise and sustain pedal) and Indian classical melody (if targeting Indian melody mode); measure note F1 (with/without offset, onset tolerance 50 ms), pitch spelling error rate, and metric/key detection accuracy; show realistic expectations in onboarding and README. Position public copy around **"draft notation you check and edit"**, never "perfect automatic sheet music."
2. **Licensing decisions (Section 5.2):** choose LGPL FFmpeg swap (cleanest for closed-source) vs GPLv3 source compliance; sign off on GeneralUser GS sample-provenance posture (or bundle an alternative fully provenanced SF2).
3. **Authenticode code signing** and a **clean Windows PC install / upgrade-over-0.5.0 / uninstall test** using the NSIS wizard (unpackaged `win-unpacked` smoke does not run the NSIS wizard).
4. **Human listening & professional musician review:**
   - Playback in 0.6.0 is verified to synthesize real non-silent SoundFont audio with expected envelopes, zero ghost notes, correct harmonic-program selection, sustain pedaling and no clipping on export — **but automated tests do not have ears.** Before launch, a pianist/producer should listen to GeneralUser GS across piano, strings, brass, woodwinds, guitar and drums on the target hardware, check balance of part default volumes/panning, reverb amount (0.3 default), and humanize defaults (0.55) on real pieces.
   - A professional engraver should review the 0.5.0 engraving presets and Studio proof against real print pages (open item from `gap-analysis-2026-12-19.md`).

### P1 — Important product & musical completeness gaps (next 1–2 releases)

1. **MusicXML/MIDI import drops expressive marks (`engine/sc_engine/importing.py`, `music21` conversion).**
   - Inspection found `importing.py` extracts notes, keys, meters, tempos and ties via `music21`, but does **not** carry `music21.dynamics.Dynamic` marks, `Crescendo`/`Diminuendo` hairpin spanners, `expressions.TextExpression` (`rit.`, `a tempo`, `cresc.` words) or `spanner.Slur` / articulations into `score_doc`. Result: an imported MuseScore MusicXML file plays flatter than its written expression even though 0.6.0's engine supports those expressions for native scores.
   - Recommended fix: map `music21` `Dynamic` → `measure.dynamics`, `TextExpression` → `measure.directions` (our new text-direction engine then handles `rit.`/`accel.`/`a tempo`/`cresc.` automatically!), `Crescendo`/`Diminuendo` spanners → a first-class hairpin field or `cresc.`/`dim.` direction + endpoint target dynamic, `spanner.Slur` → `doc["slurs"]` by note IDs, `note.expressions` articulations (`staccato`, `tenuto`, `accent`) → `note.articulations`.
2. **MusicXML `<wedge>` hairpin interchange in `score_doc` model & `score_xml.py`.** Currently hairpins only exist as words (`directions` text); adding a first-class `hairpins` list (`type: 'crescendo'|'diminuendo'`, `beat`, `length_q`, `staff`) would let Studio draw wedge graphics, export `<wedge type="crescendo" number="1"/>` + `<wedge type="stop"/>` in MusicXML, and drive velocity ramps without text labels.
3. **Active-note follow on the written score.** Worklet already emits batched `noteActivity` and deduped `activePitches` arrays, and `SynthPlayer` exposes `onActivePitches(pitches: number[])` (cleared on pause/stop). Wiring that to highlight sounding pitches on the Focus/practice sheet (throttled with `requestAnimationFrame`) is a small, high-value practice UX win.
4. **Metronome timbre and scheduling precision.** Metronome still uses a short square-wave oscillator on a separate `AudioContext` polled every 40 ms (fine at 0.5–1.0×, can jitter ±10 ms under load). Route metronome clicks through the AudioWorklet queue (as high-priority click events or a dedicated metronome channel using a crisp GM percussion rim/stick sound) or schedule with a lookahead Web Audio clock and softer woodblock-like sine burst. Keep count-in and metronome state clear.
5. **Rubato and phrase-arch shaping beyond explicit marks.** `planPerformance` does metric accents, chord roll, melody lead and deterministic micro-nuance, but does not yet shape **structural rubato** (slightly broader phrasing into a cadence, gentle ritardando over the last 2 bars of a phrase when no explicit tempo word exists). Keep opt-in ("Phrase rubato" slider) so classical tempo fidelity stays the default.
6. **Chord-symbol realization (optional).** Chord symbols (`measure.chords`) are engraved and exported to MusicXML, but not voiced into accompaniment playback. Optional "Play chord symbols" accompaniment (off by default) would help lead-sheet and Indian-melody practice.
7. **Per-part reverb send / EQ and soundfont memory controls.** Global reverb/chorus sliders exist and CC91 reverb sends vary by instrument family, but per-part reverb send UI and master tone/EQ are not exposed. `decodedSampleBudget` is 512 MB — fine for GeneralUser GS (~30–60 MB RAM), but very large orchestral SF2 libraries (500 MB–2 GB) loaded via Custom SoundFont should warn users about RAM use before parsing.
8. **WAV export scalability and formats.** Export is stereo 16-bit WAV only (MP3 export could use the already-bundled FFmpeg — subject to Section 5.2 licensing — or a pure-JS encoder). Rendering runs on the main thread in yielding macro-blocks (UI stays responsive and shows progress), which is fine up to typical song lengths; very long (20+ min) scores use hundreds of MB of Float32 RAM during render. Moving WAV rendering into a dedicated Web Worker with transferable Float32 buffers would eliminate even micro-jank on huge scores.

### P2 — UX, accessibility, engineering hygiene and ecosystem polish

- **WCAG 2.2 AA audit and screen-reader pass** (carried over from 0.5.0 gap report — still open).
- **Frontend main bundle size:** Vite warns the main JS chunk is ~1.86 MB (505 KB gzip), primarily OpenSheetMusicDisplay and app code in one chunk. Lazy-importing the OSMD sheet view or splitting `manualChunks` would reduce initial load work (offline local server makes transfer fast, but parse/compile time on lower-end laptops improves).
- **Browser UI regression tests:** unit tests now run in Vitest (`performance.test.ts`, `renderWav.test.ts`), and Electron smoke scripts verify real worklet synthesis, security headers and UI render, but automated browser tests clicking through Transport Sound sliders, Custom SF2 upload and WAV download (Playwright) are still absent.
- **Loop + sustain pedal interaction at loop boundaries:** on loop wrap `Transport` calls `player.seek(lp.start)` which performs a hard queue clear + `panic` (clean, no hanging pedal, but cuts sustained notes sharply at the loop seam). A future refinement can do a gentle 40 ms cross-fade on loop wrap for smoother practice loops.
- **Stale 0.4.0 / `backend-dist-0.4.0` and scratch build folders:** kept intentionally for non-destructive rollback (and to avoid bulk-delete guards). Once 0.6.0 is verified in production, release owners can archive or delete old preserved runtimes (`desktop/backend-dist-0.4.0`, `backend-dist-0.5.0`, `release-build`, `release-0.5.0-build`) manually.

---

## 7. Version 0.6.0 verification evidence summary

Detailed commands and exact hashes are recorded in `docs/product/VALIDATION.md` §20. Headline verified results:

- **Python engine + backend suites:** **172 passed** — **142 engine tests** (131 pre-existing + 11 new in `test_playback_timeline.py`) and **30 backend tests** (27 pre-existing + 3 new in `test_security_deploy.py`), run with isolated `--basetemp` directories under `data/`.
- **Frontend TypeScript and unit/integration tests:** `tsc --noEmit` clean (exit 0); `vitest run` **11 passed** across `performance.test.ts` (8 planner unit tests) and `renderWav.test.ts` (valid RIFF/WAV encoding, **real GeneralUser GS PCM synthesis in Node** producing non-silent normalized stereo audio, and cancellation).
- **Bare AudioWorklet VM test (no `window`/`document`):** worklet bundle registered `score-scribe-sf2`, loaded 287 presets, synthesized audio, and proved **zero ghost-note output** in a scheduled future-note window after `clear` (`peak = 0.000000`).
- **Production frontend build:** `npm run build` builds worklet (`score-playback-worklet.js`), typechecks, and runs Vite into `frontend/dist` with `soundfonts/` and `worklets/` present; offline WAV renderer is a separate lazy chunk.
- **Real Chromium / Electron live smoke (`--playback-smoke`):** passed end-to-end — sandboxed UI rendered, engine `0.6.0` healthy (`basic_pitch: true`, `swift_f0: true`), CSP and `nosniff` headers present, foreign `Host` header rejected with **400**, traversal probe leaked nothing, worklet fetched with `text/javascript`, SoundFont fetched with exact 32,319,396 bytes, 287 presets loaded inside Chromium `AudioWorkletNode`, live C-major triad measured via `AnalyserNode` with non-zero peak (`~0.0735`), and post-clear ghost peak **0**.

### Explicitly *not* verified by these tests

- Subjective listening quality / musician preference of GeneralUser GS or its loudness balance on real speakers/headphones.
- Installation through the interactive NSIS wizard on a clean Windows machine or upgrade-in-place from 0.5.0.
- Authenticode signature reputation (no signature is applied).
- Transcription accuracy on unscripted real recordings beyond the existing synthetic test suite.
