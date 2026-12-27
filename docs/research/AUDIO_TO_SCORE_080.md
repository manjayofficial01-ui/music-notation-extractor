# ScoreScribe 0.8.0 · From recording to written music

**Engine audit and validation · 26 December 2026 · Windows x64, local CPU**

The clearest improvement is audible note length. On six synthetic piano pieces, 187 of 266 reference notes matched pitch, onset and release after refinement, up from 118 with the unmodified Basic Pitch output. The same 223 attacks matched in both runs. A separate sampled-piano test also improved. These experiments establish behavior on generated music only. [1–5, E1–E3]

**Contents** · 1 Integration audit · 2 Detection experiments · 3 Writing rules · 4 Templates and verification · 5 Research and evidence · 6 MusicXML reference index

## 1. What is integrated?

| Area | Already present in 0.7 | Verified change in 0.8 |
| --- | --- | --- |
| Note detection | Basic Pitch ONNX for polyphony; SwiftF0 for one melodic line. | Local piano decay analysis, original offsets by event ID, upload and CLI opt-out. |
| Tempo, key, meter | librosa beat tracking, chroma and major/minor key profiles, optional hints. | Meter comparison considers competing accents and recurring bass attacks. All 14 hints use their real bar length. |
| Score writing | Quantization, staff assignment, up to two voices per hand, ties, rests, chord labels. | Fixed rhythmic subdivisions, flat-key chord failures, minor-mode export and accidental spelling of chord roots. |
| Editable scores | Native score document, edits, theory checks, MusicXML/MXL import, MIDI and PDF. | Saved fragment recovery, pickup-aware beaming, tuplets with rests, schema-compliant volume. |
| Playback | SoundFont synth, repeats, dynamics and tempo map. | Conducting pulses follow group boundaries, tempo and fermatas. Count-in follows practice speed. |
| Templates | Eight score templates, four engraving presets, Sargam mapping. | Ten score templates, including a real lead sheet and meter exercise. Scale degrees survive meter changes. |

**Implementation evidence:** `engine/sc_engine/{transcribe,timing,notation,theory,score_doc,score_ops,score_xml}.py`, `backend/app/{main,jobs}.py`, `frontend/src/components/{UploadPanel,Workspace,Transport,TemplateGallery}.tsx` and `frontend/src/lib/metronome.ts`. Tests and benchmarks are identified on page 5.

### What the app can infer

An acoustic event supplies a pitch and a time interval. A musician must still decide whether simultaneous tones form a chord, which hand plays them, where the bar starts and how much of a ringing note should be written. ScoreScribe stores detected events and an editable score separately. A score edit can change the notation without a second model run. A new upload runs detection again. The score and performance MIDI files intentionally serve different purposes. [1–4, 9, 16]

The optional high-resolution piano adapter requires a separate checkpoint, absent here. Its published results cannot be attributed to this build. The application still lacks instrument separation, automatic pedal transcription in the default path, optical score recognition and a validated real-performance benchmark. [3, 6, E1]

---

## 2. Detection experiments

### How endings are estimated

Basic Pitch predicts onsets, notes and pitch contours. A common error in the development fixtures was a late ending on detached notes; other sustained tones ended early. One constant time shift would move some estimates further from the reference. The new pass measures the fundamental in an 80 ms Hann window about every 10 ms. It considers candidates from 180 ms before to 360 ms after the model release. It looks for stable preceding energy, a drop after 30 ms and at least about 5 dB of loss after 60 ms. These thresholds are engineering choices. [1–3; `transcribe.refine_piano_offsets`]

The search respects the minimum duration, audio bounds and next same-pitch attack. It skips bass below A1 (MIDI 33), very weak signals, human edits and changes under 20 ms. Pedal resonance, close partials, detuning and room reverberation can mask release. Decay is an acoustic proxy for key-up. **Refine note endings** defaults on for Basic Pitch solo piano only. Compare with it off on heavily pedalled music.

### Six piano fixtures · same detector and tolerances [E1]

| Piece | Reference | Estimates | Attacks matched | Full matches before → after | Full F1 after |
| --- | ---: | ---: | ---: | ---: | ---: |
| Minuet | 93 | 97 | 91 | 63 → 80 | 0.8421 |
| Waltz | 78 | 68 | 58 | 36 → 54 | 0.7397 |
| Repeated chords | 32 | 32 | 32 | 0 → 32 | 1.0000 |
| Rubato and sustain | 11 | 11 | 9 | 6 → 6 | 0.5455 |
| Soft and noisy | 28 | 25 | 23 | 8 → 8 | 0.3019 |
| Octaves | 24 | 11 | 10 | 5 → 7 | 0.4000 |
| **Total** | **266** | **244** | **223** | **118 → 187** | **0.7333** |

**Measurement correction.** The old evaluator used greedy pairing and divided successful releases by matched attacks for precision. That fraction describes conditional accuracy. Following mir_eval's matching principle, each criterion now gets its own maximum one-to-one matching. Pitch must match exactly in MIDI; onset tolerance is 50 ms, release tolerance is the greater of 50 ms or 20% of reference length. Full F1 = 2 × matches / (estimates + references). Raw F1 is **0.4627** on this definition. The old published 0.479 used different accounting. Refined precision is 0.7664 and recall 0.7030. Attack F1 held at 0.8745. [4, 5; `evaluation.py`]

**Cross-check.** On 56 reference notes in three newly rendered GeneralUser GS patterns, full F1 rose from 0.1724 to 0.7069 (10 → 41 matches; 60 estimates). These use scheduled note times, disabled pedal, effects and humanization. The two SwiftF0 fixtures retained 30/30 attacks and 28/30 releases. All examples were available during development. There is no blind or real-piano accuracy claim. [E2–E3]

---

## 3. Writing rules and their limits

### Time is represented in three ways

**Seconds** preserve the original recording. **Quarter lengths** locate beats and durations in the written score. **Conducting pulses** tell performers where the larger groups begin. At quarter = 120, both 3/4 and 6/8 last 1.5 seconds. The first normally has three quarter pulses, the second two dotted-quarter pulses. In 7/8, 2+2+3 puts clicks at 0, 0.5 and 1.0 seconds in a 1.75-second bar. ScoreScribe uses 2+3 for 5/8. These are editable-score defaults; an explicit grouping editor is still absent. A denominator alone cannot determine a performance's accents. [7, 9–11]

The automatic classifier compares 3/4 and 4/4. Weak or competing accent patterns trigger an uncertain 4/4 fallback unless at least three regularly aligned low attacks support one candidate. Under this rule the six piano meters agreed with the labels, including three flagged defaults. **Only three decisions were unambiguous.** Tempo was octave-correct on 4/5 references. Key remained 4/6; both misses were marked ambiguous. Use the key and meter hints for known material. Hint certainty means a supplied value. [7–9, E1]

The audio grid treats a tracked pulse as a quarter note. Fractional bar lines are interpolated between grid points; `timing.csv` includes them as extra rows, keeping the original beat samples intact. Its within-measure column numbers rows. The metronome uses `pulse_times` from the score. A detected pulse could actually represent a different note value, particularly in compound meter. Set the quarter-note tempo manually when needed.

### What the engraver now preserves

- **Rhythm.** Straight sixteenths starting halfway through a beat could be split at the unrelated two-thirds position. On four of six test pieces the tiny fragments then collided when converted to the Studio grid of 48 ticks per quarter. The checker and splitter now share compatible subdivisions. On opening older maps, only contiguous tied fragments with matching source, part context, pitch and spelling in a bar are recombined when they miss the tick grid. Existing files are left in place. [10, 11, E4]
- **Expression.** A tie prolongs one pitch; a slur connects a phrase. MusicXML separates sounding `tie` and printed `tied`. The Studio writer now includes rests in consecutive tuplet groups and can place a bracket endpoint on a rest. Arbitrary nested or mixed-value tuplets require further work. [11, 16]
- **Pitch.** Sound, spelling and display are distinct. D♭ and C♯ share a pitch in equal temperament. D♭–F–A♭ should retain its diatonic letters. The speller now rejects impossible candidate letters without aborting a valid chord. Inferred roots use the active key where representable. Explicit labels win. The audio writer now exports major/minor mode as well as fifths. [12–14, 16]
- **Parts.** Written pitch plus transposition determines sounding pitch. Existing B♭ clarinet and F horn defaults remain. Drum playback uses MIDI channel 10; explicit unpitched MusicXML percussion and a complete set of transposing instruments remain gaps. [16]

---

## 4. Templates, integration and verification

### Starting a score [12–16, E4]

| Gallery selection | What the application creates |
| --- | --- |
| Blank piano, Solo melody, Indian melody | Empty staves with the selected key, meter, tempo and clefs. Indian melody starts a voice staff; use the separate Sargam display for swaras. |
| Piano sketch, SATB choir, String quartet, Rock band | Editable parts and motifs. Short meters compress motifs in powers of two; long bass notes fill the bar. Extra room can remain silent. Percussion pitches do not transpose. |
| Scale practice | Major or natural minor up and down, repeating the top note. Sixteen attacks flow across bar lines. Default length expands as needed. An explicit shorter count intentionally gives an excerpt. |
| **Meter study** | Four bars of eighth notes by default. Start with D minor in 7/8. Follow the beam groups, then change to 5/8 or 6/8 in the gallery and compare the clicks. |
| **Lead sheet** | One editable melody, four symbols and the lead-sheet layout. E♭ minor gives E♭m – A♭m – B♭7 – E♭m. The major dominant in minor suggests the raised leading tone. Chord symbols are visual; playback sounds the written notes. |

**Separate template systems.** The score gallery determines musical material. Publication, manuscript, practice and lead-sheet presets govern page layout. Eleven chord-quality patterns score pitch-class coverage per measure. Ten thaats plus chromatic provide selectable Sargam mappings relative to movable Sa. A thaat does not establish raga identity. Ornament contours, shruti, meend, gamaka and tala recognition remain outside the model. [14–16, E4, E5]

### Verification record

- **Engine 215, API 38, frontend 13:** 266 passing automated tests. Production TypeScript/Vite build passed with a bundle-size advisory. Existing dependency deprecations and a music21 wedge-import warning remain.
- **4,200 template combinations:** each of 10 templates × 30 keys × 14 meters passed strict document validation, timeline construction and MusicXML 4.0 XSD validation. All six evaluation pieces passed the XSD through both writers. Schema acceptance checks structure; print quality and external editor behavior require separate review. [16, E4]
- **35,920 straight-grid spans:** all positive within-bar spans on a sixteenth-of-a-quarter grid in the 14 meters preserved total duration and produced standard binary-grid values. All 12 possible roots × nine tertian stacks × 30 keys preserved MIDI pitches. [E4]
- The **47-rule catalog** marks 34 rules fixable. Timing, pitch, barlines, ties, slurs, harmony, expression and written transposition are checked. The limited voice-leading advisory cannot establish stylistic correctness. User review remains essential. [E4]

**Next validation:** compare against aligned real key and pedal events, stratified by instrument, room and dynamics. Reserve unseen performers. Review noisy passages and octaves first; the release pass cannot recover missing pitches. Use external editors to inspect beaming, transposition, tuplets and print layout. [3, 4, 6, E1]

---

## 5. Research and evidence

Direct sources consulted on 26 December 2026. The web search provider was unavailable; the review used primary paper abstracts, documentation, published schemas, installed code, previous project research and local experiments. The MusicXML index groups pages of one specification. They share an authority and do not constitute independent empirical studies.

### Detection and evaluation

1. Bittner et al., [A Lightweight Instrument-Agnostic Model](https://arxiv.org/abs/2203.09893) and [Spotify Basic Pitch](https://github.com/spotify/basic-pitch) — polyphonic note and pitch activation.
2. Hawthorne et al., [Onsets and Frames](https://arxiv.org/abs/1710.11153) — separating attacks from sustained activity.
3. Kong et al., [High-resolution Piano Transcription with Pedals](https://arxiv.org/abs/2010.01815) — distinct onset, offset and pedal tasks.
4. [mir_eval transcription](https://mir-eval.readthedocs.io/latest/api/transcription.html) — independent matching, offset floors and denominators.
5. [SciPy maximum bipartite matching](https://docs.scipy.org/doc/scipy/reference/generated/scipy.sparse.csgraph.maximum_bipartite_matching.html) — sparse graph implementation.
6. [MAESTRO dataset](https://magenta.tensorflow.org/datasets/maestro) and [dataset paper](https://arxiv.org/abs/1810.12247) — reference for future aligned real-performance validation.
7. [librosa beat tracking](https://librosa.org/doc/0.11.0/generated/librosa.beat.beat_track.html) — strength, tempo, dynamic programming.
8. [librosa constant-Q chroma](https://librosa.org/doc/0.11.0/generated/librosa.feature.chroma_cqt.html), [music21 key analysis](https://www.music21.org/music21docs/moduleReference/moduleAnalysisDiscrete.html) and [SwiftF0 package description](https://pypi.org/pypi/swift-f0/json).

### Notation references and comparisons

9. [music21 TimeSignature](https://www.music21.org/music21docs/moduleReference/moduleMeterBase.html) — beat and beam sequences, unequal groups.
10. [LilyPond beams](https://lilypond.org/doc/v2.24/Documentation/notation/beams) — beat structure and editorial exceptions.
11. [LilyPond writing rhythms](https://lilypond.org/doc/v2.24/Documentation/notation/writing-rhythms) — note values, ties and tuplets.
12. [music21 keys](https://www.music21.org/music21docs/moduleReference/moduleKey.html) — mode and signature context.
13. [music21 scales](https://www.music21.org/music21docs/moduleReference/moduleScale.html) — pitch spelling and degrees.
14. [music21 harmony](https://www.music21.org/music21docs/moduleReference/moduleHarmony.html) — chord symbols and roots.
15. [LilyPond templates](https://lilypond.org/doc/v2.24/Documentation/learning/templates), [Soundslice entry](https://www.soundslice.com/help/en/creating/basics/) and [AnthemScore](https://www.lunaverus.com/) — prepared scores, notation editing and transcription correction. Product documentation only; no comparative performance test.
16. [W3C MusicXML 4.0](https://www.w3.org/2021/06/musicxml40/) and [versioned XSD](https://github.com/w3c/musicxml/tree/v4.0/schema) — structure, serialization and validation.

### Local evidence, relative to this report

**E1** [Piano results](2026-12-26-piano-eval.json) · **E2** [Sampled piano](2026-12-26-sampled-eval.json) · **E3** [SwiftF0 melody](2026-12-26-melody-eval.json). Inspect `raw_model_output`, `detected_events` and `after_notation_cleaning`. The sampled set uses GeneralUser GS; the CLI's generic additive-synthesis scope text applies to the original piano set.

**E4** `engine/tests/test_audio_to_score.py`, `test_evaluation.py`, `test_theory_check.py`, `backend/tests/test_score_api.py`, `frontend/src/lib/metronome.test.ts`, `scripts/test_music_workflow_browser.py` and `scripts/test_theory_tab_browser.py`. **E5** [Sargam research](INDIAN_SARGAM.md) and [previous theory audit](MUSIC_THEORY_AND_NOTATION_RULES.md).

---

## 6. MusicXML 4.0 reference index

The following element pages were checked against the score model and writer responsibilities. Each name resolves under the [W3C element directory](https://www.w3.org/2021/06/musicxml40/musicxml-reference/elements/) at `elements/{name}/`. This is a reading index. Inclusion does not imply the app supports every element or attribute.

| Question | Reference pages |
| --- | --- |
| What sounds and which accidental prints? | note, pitch, step, alter, octave, accidental, key, fifths, mode |
| What is the reading context? | time, beats, beat-type, clef, sign, line, clef-octave-change, transpose, diatonic, chromatic, octave-change |
| What is the elapsed time and written value? | rest, duration, type, dot, divisions, time-modification, tuplet, actual-notes, normal-notes, normal-type, beam |
| What sustains and what is a phrase? | tie, tied, slur, notations, articulations, accent, staccato, tenuto, fermata |
| What is simultaneous and what is a label? | chord, harmony, root, root-step, root-alter, kind, bass, bass-step, bass-alter |
| How do multiple hands and parts align? | voice, staff, staves, backup, forward, part-list, score-part, part-name, part-abbreviation, attributes |
| Which instrument and playback settings? | score-instrument, midi-instrument, midi-program, midi-channel, volume, unpitched, display-step, display-octave |
| Where do marks, repetitions and tempo changes apply? | barline, repeat, ending, direction, direction-type, dynamics, wedge, words, metronome, beat-unit, per-minute, sound, offset, lyric, syllabic, text, pedal |
| How is the page described? | print, defaults, scaling, page-layout, page-margins, system-layout, staff-layout, credit, work, work-title, creator, identification, score-partwise |

**Worked references:** [Notation basics](https://www.w3.org/2021/06/musicxml40/tutorial/notation-basics/), [chord symbols](https://www.w3.org/2021/06/musicxml40/tutorial/chord-symbols-and-diagrams/), [percussion](https://www.w3.org/2021/06/musicxml40/tutorial/percussion/), [MIDI-compatible parts](https://www.w3.org/2021/06/musicxml40/tutorial/midi-compatible-part/), [file structure](https://www.w3.org/2021/06/musicxml40/tutorial/structure-of-musicxml-files/) and [compressed scores](https://www.w3.org/2021/06/musicxml40/tutorial/compressed-mxl-files/).

### Reproducing the measurements

From the repository root, activate the project virtual environment. Run `sscribe evaluate engine/fixtures/eval --out piano.json`, then `sscribe evaluate engine/fixtures/sampled-080 --out sampled.json` and `sscribe evaluate engine/fixtures/indian --backend swift_f0 --out melody.json`. To regenerate the additional samples, run `node scripts/make-piano-eval.mjs <empty-folder>` from `frontend/`. Compare evidence from the same run; runtime depends on warm-up and machine load.

To verify interchange, use the W3C 4.0 schema with its XML and XLink imports resolved locally. `scripts/check_score_matrix.py` runs the 4,200-case matrix. The test does not send scores to any external service. Use the Studio Theory tab and Engraved view to review individual scores.
