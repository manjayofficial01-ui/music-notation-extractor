# Indian Sargam notation and melody engine research

Date: 2026-12-17. Scope: add a Sa Re Ga Ma (Sargam) view to ScoreScribe and choose a better pitch engine for monophonic Indian melody. This document records the notation rules, the engine comparison, the integration decisions and the limits. All accuracy numbers below are from **synthetic additive fixtures** unless marked as reported by another project.

## 1. Short answer

- Sargam is a **notation mapping**, not a raga classifier. ScoreScribe maps written MIDI notes to the 12 equal-tempered swarasthanas relative to a movable Sa, shows three registers (Mandra, Madhya, Tar), and marks komal/tivra variants and notes outside the selected scale.
- The scale selector uses the ten Bhatkhande **thaats** plus "All 12 notes". A thaat is a parent scale template, not a raga. Raga identification is a separate, unsolved problem here.
- For monophonic melody, ScoreScribe now integrates **SwiftF0 0.3.0** (MIT, ONNX, CPU) as backend `swift_f0` and mode `indian_melody`. Basic Pitch remains the backend for solo piano. SwiftF0 is small, fast on CPU and ranked well in its authors' pitch benchmark, but it is **not trained on Indian music**.
- On two synthetic Sargam fixtures (15 notes each), SwiftF0 with `pitch_hold_ms=120` found **30/30 notes, 0 false positives, 0 misses** (pitch+onset F1 1.0; onset+offset F1 0.933; tempo/meter/key 2/2). These are controlled synth tones, not real Indian recordings.
- No open-source end-to-end audio → Sargam tool was found that is both maintained and permissively licensed. The practical path is a strong monophonic F0 tracker + our own Sargam mapping + user controls for Sa and scale.

## 2. Sargam notation rules used

### 2.1 Seven swaras and twelve positions

| Semitones from Sa | Swara | Variant | Text form | Visual mark |
| --- | --- | --- | --- | --- |
| 0 | Sa | shuddha | `Sa` | none |
| 1 | Re | komal | `re` | lowercase + underline |
| 2 | Re | shuddha | `Re` | none |
| 3 | Ga | komal | `ga` | lowercase + underline |
| 4 | Ga | shuddha | `Ga` | none |
| 5 | Ma | shuddha | `Ma` | none |
| 6 | Ma | tivra | `Ma^` | overline |
| 7 | Pa | shuddha | `Pa` | none |
| 8 | Dha | komal | `dha` | lowercase + underline |
| 9 | Dha | shuddha | `Dha` | none |
| 10 | Ni | komal | `ni` | lowercase + underline |
| 11 | Ni | shuddha | `Ni` | none |

Sa and Pa are always shuddha in this model. Re, Ga, Dha and Ni each have a komal and a shuddha position; Ma has shuddha and tivra. This is the standard 12-swarasthana equal-tempered reference used for notation. It does **not** represent shruti (fine intonation) or ornaments.

### 2.2 Registers

- **Mandra** (lower): dot below the swara.
- **Madhya** (middle): no dot.
- **Tar** (upper): dot above the swara.

ScoreScribe places Madhya Sa just below the median written note, so most notes stay in Madhya or Tar and the register stays readable. The text export uses `'` for each octave above Madhya and `,` for each octave below (for example `Sa'` and `re,`). Extreme registers get repeated marks.

### 2.3 Sa is movable

Sa is not fixed to C. It can be any pitch class. By default ScoreScribe takes Sa from the score's key estimate (for example "C major" → C); if no key is available it uses the most frequent pitch class. The user can override Sa in the Sargam view. Changing Sa re-labels the same notes; it does not re-run detection.

### 2.4 Thaats (parent scales)

Ten Bhatkhande thaats as semitone offsets from Sa:

| Thaat | Offsets from Sa | Pattern |
| --- | --- | --- |
| Bilawal | 0, 2, 4, 5, 7, 9, 11 | Sa Re Ga Ma Pa Dha Ni |
| Kalyan | 0, 2, 4, 6, 7, 9, 11 | Sa Re Ga Ma^ Pa Dha Ni |
| Khamaj | 0, 2, 4, 5, 7, 9, 10 | Sa Re Ga Ma Pa Dha ni |
| Bhairav | 0, 1, 4, 5, 7, 8, 11 | Sa re Ga Ma Pa dha Ni |
| Poorvi | 0, 1, 4, 6, 7, 8, 11 | Sa re Ga Ma^ Pa dha Ni |
| Marwa | 0, 1, 4, 6, 7, 9, 11 | Sa re Ga Ma^ Pa Dha Ni |
| Kafi | 0, 2, 3, 5, 7, 9, 10 | Sa Re ga Ma Pa Dha ni |
| Asavari | 0, 2, 3, 5, 7, 8, 10 | Sa Re ga Ma Pa dha ni |
| Bhairavi | 0, 1, 3, 5, 7, 8, 10 | Sa re ga Ma Pa dha ni |
| Todi | 0, 1, 3, 6, 7, 8, 11 | Sa re ga Ma^ Pa dha Ni |
| All 12 notes (chromatic) | 0–11 | Sa re Re ga Ga Ma Ma^ Pa dha Dha ni Ni |

The auto scale picks the thaat that covers the largest share of written note duration for the current Sa. Ties keep the earlier table order. Notes outside the chosen thaat are shown in terracotta and counted in a warning. The user can override the scale at any time.

### 2.5 Rhythm and text conventions

- Durations are shown in **meter beats** (denominator-note units), not Western note names. For 4/4 one beat is a quarter note; for 6/8 one beat is an eighth note. Labels use fractions such as `1`, `½`, `¼`, `¾`, `⅛`.
- A tie continuation is shown as `–` with its beat length; it is not a new attack.
- Notes that start together (chords) are shown as `Sa/Pa` in text and stacked in the sheet.
- In the text export: lowercase = komal, `^` = tivra Ma, `'` = upper octave, `,` = lower octave, `-` = held, `/` = notes together.
- Sources differ on whether a dash means "hold" or "rest" in hand-written Sargam. ScoreScribe uses `–` only for a held (tied) note and does not print rests as dashes. Matra is not treated as a fixed Western note value; the beat label comes from the engraved score's meter.

## 3. Engine research

### 3.1 Requirements

- Monophonic melody with continuous pitch (voice, flute, veena, sarangi, harmonium, synth).
- CPU-only local app, small download, permissive licence, Python-friendly.
- Good pitch accuracy and note boundaries; tolerance for vibrato/ornaments is a bonus, not assumed.
- Must not claim raga or tonic accuracy it cannot support.

### 3.2 Candidates considered

| Option | Type / licence | Why considered | Why not chosen as the default |
| --- | --- | --- | --- |
| Basic Pitch 0.4.0 | Polyphonic AMT, Apache-2.0 | Already in ScoreScribe; good for piano chords | Designed for polyphonic piano; less suited to a single expressive melody line |
| ByteDance high-resolution piano | Polyphonic piano, checkpoint blocked | Strong piano candidate | Piano-specific; checkpoint URL returned HTTP 500 |
| **SwiftF0 0.3.0** | Monophonic F0, MIT, ONNX | Tiny (~135 KB model), CPU, fast, top score in its authors' benchmark | Not Indian-specific; no raga/tonic output |
| CREPE / torchcrepe | Monophonic F0, MIT | Well-known, accurate | Larger/slower; heavier dependency |
| FCPE | Monophonic F0, MIT | Strong benchmark result | Larger model and dependency footprint |
| RMVPE | Monophonic F0, MIT | Strong benchmark result | Larger model; built for vocal separation pipelines |
| pYIN (librosa) | Classical F0, ISC | No extra model | Weaker on noisy/expressive material and slower in practice |
| Essentia tonic / multi-pitch | MIR toolkit, AGPL-3.0 | Has Indian tonic and multi-pitch algorithms | AGPL is a redistribution burden for a desktop app; heavy dependency |
| compIAM / FTA-Net-Carnatic | Carnatic vocal/violin transcription research, AGPL-3.0 | Closest to Indian classical transcription | AGPL; research stack; not a drop-in local CPU component |
| SCMS / DEEPSRGM / Hindustani swara research | Research code/papers | Directly study swara transcription | Not packaged as a maintained permissive library; reported accuracy still limited |
| Saraga / Indian art music datasets | Data (various licences) | Needed for real validation | No real recordings in this workspace; licence review needed before bundling |

### 3.3 SwiftF0 evidence (reported by its authors, not re-run here)

- Repository: <https://github.com/lars76/swift-f0> · PyPI: <https://pypi.org/project/swift-f0> · paper: <https://arxiv.org/abs/2508.18440> · benchmark: <https://github.com/lars76/pitch-benchmark>.
- Reported pitch F1@50 cents: SwiftF0 **0.781**, RMVPE 0.768, FCPE 0.728, torchcrepe 0.691, CREPE 0.689.
- Reported speed: about 180× realtime on CPU; range 46.875–2093.75 Hz; model about 135 KB; MIT licence.
- Installed here: `swift-f0==0.3.0` in `.venv` (wheel about 116 KB plus ONNX model about 135 KB). Runtime uses `SwiftF0(threads=4, spin=False)` and `segment_notes(pitch_hold_ms=...)`.

### 3.4 Why SwiftF0 for Indian melody mode

1. A melody recording is monophonic; a dedicated F0 tracker fits better than a polyphonic piano model.
2. Small download and CPU speed keep the local desktop app practical.
3. MIT licence is compatible with the existing distribution approach.
4. The note segmentation and tuning-offset correction can be handled in our engine, and the Sargam mapping stays independent of the model.

### 3.5 What SwiftF0 does not solve

- **Tonic (Sa)**: SwiftF0 outputs Hz, not Sa. ScoreScribe uses the score key estimate or the user's choice. Tonic estimation on real Indian recordings is not validated.
- **Raga**: a thaat template is not a raga. Raga depends on phrases, ascent/descent rules, emphasis and ornaments; this build does not classify ragas.
- **Ornaments**: gamaka, meend, kan-swar and shruti are not transcribed. A continuous glide is quantized to equal-tempered semitones by the notation stage.
- **Real recordings**: no real Indian classical recording with trusted references is in the workspace. All numbers below are synthetic.
- **Polyphony**: Indian melody mode expects one main melodic line. Accompaniment (tanpura, tabla) can confuse the tracker; no source separation is applied.

## 4. Integration in ScoreScribe

### 4.1 Engine

- New module `engine/sc_engine/sargam.py`: swara table, thaat table, `midi_to_swara`, `estimate_thaat`, `build_sargam`, `sargam_to_text`, `sargam_options`.
- `TranscriptionConfig`: backend `swift_f0`, mode `indian_melody`, `pitch_hold_ms` default **120 ms** (validated 0–1000). The default was raised from 80 ms after the Bhairavi synthetic fixture showed brief octave/harmonic spikes at 80 ms; at 120 ms both fixtures gave 15/15 notes.
- `SwiftF0Backend` in `engine/sc_engine/transcribe.py`: loads audio at 16 kHz, normalizes quiet input, runs SwiftF0, segments notes, estimates and corrects tuning offset in cents, and reports mean voicing confidence. Instrument is `"melody"`; confidence kind is `"mean_voicing_confidence"`.
- `resolve_backend_name`: `auto` → `swift_f0` for `indian_melody`, otherwise `basic_pitch`.
- `tuning_cents` is written to `note_events.json.transcription`.
- CLI: `--backend swift_f0`, `--mode indian_melody`, `--pitch-hold-ms`.

### 4.2 Backend API

- `GET /api/health` now includes `supported_modes` and `sargam` (12 tonics, 10 thaats + chromatic).
- `GET /api/jobs/{job_id}/sargam?sa=auto|C|C#|…&thaat=auto|bilawal|…|chromatic&format=json|text` returns the Sargam document or a plain-text download (`scorescribe_sargam.txt`). Invalid Sa/thaat returns 400; a job without a score returns 409.
- Backend version 0.2.0; engine version 0.2.0; desktop/frontend version 0.3.0.

### 4.3 Frontend

- New `SargamView` component: Sa and Scale selectors, context line, legend, three-line rolling window (previous/playing/next), measure buttons that seek and loop, Left/Right arrow keys, beat labels, komal underline, tivra overline, octave dots, terracotta outside-scale marks, warnings and retry.
- Workspace has a Staff / Sargam toggle. Indian melody jobs open in Sargam by default; other jobs open in Staff. Sa and scale choices persist across the toggle.
- Export drawer adds "Sargam notes (TXT)" using the current Sa and scale.
- Upload panel adds "Indian melody (Sa Re Ga Ma) — experimental" (disabled if `swift_f0` is unavailable).
- Home copy, limits and licences updated (SwiftF0 MIT).

## 5. Synthetic evaluation

Fixtures generated by `engine/scripts/make_indian_fixtures.py` (additive synthesis, 96 BPM, 4/4, C):

- `engine/fixtures/indian/indian_01_sargam_bilawal_c.wav`: 15 notes, Bilawal scale up and down.
- `engine/fixtures/indian/indian_02_bhairavi_phrase.wav`: 15 notes, komal phrase (Bhairavi).

Command: `sscribe evaluate engine/fixtures/indian --backend swift_f0 --out engine/fixtures/indian_report.json`.

| Metric | Result |
| --- | --- |
| Notes | 30 refs / 30 estimated; TP 30, FP 0, FN 0 |
| Pitch+onset P / R / F1 | 1.0 / 1.0 / **1.0** |
| Onset+offset P / R / F1 | 0.933 / 0.933 / **0.933** |
| BPM octave-correct | 2/2 |
| Meter correct | 2/2 |
| Key correct | 2/2 |
| Per-fixture pitch+onset F1 | Bilawal 1.0; Bhairavi 1.0 |

Live job checks (API + browser):

- `20261217-150722-d4a9b9` (Bilawal fixture): backend `swift_f0`, 15 notes, tuning +8.7 cents, Sa C4 from key, scale Bilawal auto, tokens `Sa Re Ga Ma | Pa Dha Ni Sa' | Ni Dha Pa Ma | Ga Re Sa –`.
- `20261217-151623-67341c` (Bhairavi fixture): backend `swift_f0`, 15 notes, tuning +7.8 cents, Sa C4, scale Bhairavi auto, no warnings, tokens `Sa re ga Ma | Pa dha ni Sa' | ni dha Pa Ma | ga re Sa –`.
- Browser: Sargam sheet rendered with underline on komal swaras and a dot above `Sa'`; Sa/Scale changes re-fetched the sheet; measure click sought to 0:05; ArrowRight moved to measure 2; Export link carried `sa=auto&thaat=chromatic`; Staff/Sargam toggle kept the scale selection; 1440×1000, 1366×650 and 390×844 layouts had no horizontal overflow.

**Caveat:** these fixtures are clean synth tones with exact equal-tempered pitches. They prove the mapping, API and UI path, not real-world Indian music accuracy.

## 6. Limitations and validation plan

1. **Real recordings**: collect licensed real Indian classical recordings with trusted swara/note references (for example a small slice from Saraga or a user-owned recording with manual annotation). Check tonic, swara accuracy, note boundaries and ornament handling.
2. **Tonic and thaat**: measure Sa and thaat accuracy separately from pitch accuracy. Keep manual overrides.
3. **Raga**: do not claim raga identification. If added later, it needs a separate model and validation.
4. **Ornaments and shruti**: consider pitch-contour display or ornament-aware segmentation before claiming gamaka/meend support.
5. **Accompaniment**: test with tanpura/tabla; consider a melody-isolation step only if measurements justify it.
6. **Fast passages**: `pitch_hold_ms=120` may merge very short notes in fast taan; expose or tune this parameter after real tests.

## 7. Sources

Notation and theory:

- NCERT, *An Introduction to Indian Music* (class XI): <https://ncert.nic.in/textbook/pdf/iemr108.pdf>
- Open Book Publishers, *Music and Digital Media* / Indian music chapters: <https://books.openbookpublishers.com/10.11647/obp.0313/ch1.xhtml> and <https://books.openbookpublishers.com/10.11647/obp.0313/ch2.xhtml>
- NIOS, *Hindustani Music* (242), Book 1: <https://www.nios.ac.in/media/documents/Hindustani_Music_242/Hindustani_Music_ThBook1_Eng.pdf>
- NIOS, *Carnatic Music* (243), Book 1: <https://www.nios.ac.in/media/documents/Carnatic_Music_243/Carnatic%20Music%20Book1%20(Complete).pdf>
- Humdrum representation of Bhatkhande thaats: <https://www.humdrum.org/rep/bhatk>
- RagaNet, "Nisargam": <https://raganet.com/Issues/1/nisargam.html>
- *Basic Principles of Hindustani Music* (Apnaorg): <https://apnaorg.com/books/english/basic-principles-of-hindustani-music/basic-principles-of-hindustani-music.pdf>
- librosa svara conversion helpers: <https://librosa.org/doc/latest/api/generated/librosa.midi_to_svara_h.html>
- Sargam editors reviewed for conventions: <https://sargam.pro>, <https://swarnotation.com>, <https://swaranotebook.com>

Engines and Indian music MIR:

- SwiftF0: <https://github.com/lars76/swift-f0>, <https://pypi.org/project/swift-f0>, paper <https://arxiv.org/abs/2508.18440>, benchmark <https://github.com/lars76/pitch-benchmark>
- Basic Pitch: <https://github.com/spotify/basic-pitch>
- CREPE: <https://arxiv.org/abs/1802.06182>
- FCPE: <https://arxiv.org/abs/2509.15140>
- RMVPE: <https://arxiv.org/abs/2306.15412>
- pYIN (librosa): <https://librosa.org/doc/latest/api/generated/librosa.pyin.html>
- Essentia (AGPL) and tonic algorithm: <https://github.com/MTG/essentia>, <https://essentia.upf.edu/reference/std_TonicIndianArtMusic.html>
- compIAM (AGPL): <https://github.com/MTG/compIAM>
- SCMS paper: <https://transactions.ismir.net/articles/10.5334/tismir.137>
- Hindustani swara transcription study: <https://dl.acm.org/doi/fullHtml/10.1145/3625135.3625137>
- DEEPSRGM: <https://archives.ismir.net/ismir2019/paper/000064.pdf>
- Saraga dataset and licence: <https://mtg.github.io/saraga>, <https://github.com/MTG/saraga/blob/master/LICENSE.md>
- Raga dataset: <https://zenodo.org/records/7278506>
- Tonic dataset: <https://zenodo.org/records/1257114>
- miditosargam (JS): <https://www.npmjs.com/package/miditosargam>
- WICMusic: <https://github.com/MangeshSonawane/WICMusic>
