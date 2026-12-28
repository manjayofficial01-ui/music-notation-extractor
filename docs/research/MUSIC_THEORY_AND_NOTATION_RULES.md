# Music Theory, Notation Rules, Core-Engine Audit, and the Theory Re-Check System

**Date:** 2026-12-25
**Scope:** ScoreScribe 0.7.0 — `engine/sc_engine/` (`theory.py`, `notation.py`, `score_doc.py`, `score_xml.py`, `export.py`, `importing.py`, `musicxml_doc.py`, `chords.py`, `theory_check.py`, `cli.py`), `backend/app/` (`jobs.py`, `main.py`), and `frontend/src/` (`TheoryTab.tsx`, `StudioPanel.tsx`, `Workspace.tsx`, `App.tsx`). Updated 2026-12-26 for the 0.7.0 MusicXML fidelity, hairpin, broader XML auto-fix and Playwright additions.
**Companion docs:** `NOTATION_SOFTWARE_RESEARCH.md` (engraving/UX principles), `INDIAN_SARGAM.md` (Sargam and thaat mapping), `../product/SPEC.md`, `../product/VALIDATION.md`.

---

## 1. Research method and primary references

This pass asked four questions:

1. What rules do pitch spelling, keys, meters, rhythm grouping, rests, ties/slurs, accidentals, tuplets, chord symbols, and transposition actually follow in Western tonal notation?
2. Are ScoreScribe's two score-producing paths — (A) detection/import pipeline `notation.build_score` → `export.write_musicxml` (music21-backed) and (B) Studio `score_doc` → `score_xml.doc_to_musicxml` (custom MusicXML 4.0 writer) → Verovio SVG/PDF + score MIDI — faithful to those rules?
3. Where do the engines diverge from theory in edge cases, and can those defects be fixed at the source without breaking existing scores or tests?
4. Can an independent **re-check** (a theory validator + safe, contract-preserving auto-fix) be added to the engine, CLI, HTTP API, and Studio UI so a user can audit and repair a score on demand?

Primary theoretical and technical references used throughout:

- **Elaine Gould**, *Behind Bars: The Definitive Guide to Music Notation* (Faber Music, 2011) — beat/half-bar visibility, syncopation legality, rest grouping, ties vs slurs, cautionary accidentals, instrument transposition.
- **Gardner Read**, *Music Notation* (2nd ed., Taplinger, 1979) — clefs, key signatures (order and enharmonic signatures), time-signature classification (simple, compound, asymmetric/irrational), accidental persistence within a bar and staff/voice independence.
- **Stefan Kostka, Dorothy Payne, Byron Almén**, *Tonal Harmony* (8th ed., McGraw-Hill, 2013) — major/minor scale spellings, harmonic and melodic minor alterations, tertian chord spelling in stacked thirds, leading-tone function, parallel perfect consonances.
- **W3C MusicXML 4.0 Specification** (`https://www.w3.org/2021/06/musicxml40/`) — element-level contracts, especially:
  - `reference/elements/pitch/` (`<step>`, `<alter>`, `<octave>`) and `reference/elements/accidental/` (printed glyph values such as `sharp`, `flat`, `natural`, `double-sharp`, and `flat-flat` for double-flat — see §7.2),
  - `reference/elements/tie/` (sound continuation) vs `reference/elements/slur/` (phrasing articulation under `<notations>`),
  - `reference/elements/transpose/` (`<diatonic>`, `<chromatic>`, `<octave-change>` semantics),
  - `reference/elements/time-modification/` (`<actual-notes>`, `<normal-notes>`, `<normal-type>`), `<chord/>` cursor semantics, `<backup>`/`<forward>` multi-voice cursor semantics, `<divisions>`,
  - `attribute implicit="yes"` on `<measure>` (anacrusis / incomplete measures and non-counted bars).
- **Kern's standard circle-of-fifths key signatures**: 15 major keys (`C` through `C#` sharps and `C` through `Cb` flats) and their 15 relative minors, i.e. `fifths` in `−7 … +7`. `music21` 10.5.2 (`key.Key`, `key.KeySignature`) is used as an independent cross-check oracle in tests, not as the source of truth for spelling logic.

---

## 2. Pitch spelling and enharmonic equivalence

### 2.1 Principles

1. **A staff position is (letter, accidental), not just pitch class.** MIDI 61 in `Db major` is `D♭4` (`step=D, alter=-1, octave=4`), not `C#4`. MIDI 70 in `F# major` is `A#4`, not `Bb4`. A correct spelling must satisfy:
   `octave_step_semitones[letter] + alter + 12 * (octave + 1) == midi`.
2. **Pitch class 0 maps to `C` or `B#` or `D𝄫` depending on key.** In sharp keys (`C# major`, `F# major`, `G# minor`) leading tones and scale degrees prefer `B#` (pc 0), `E#` (pc 5), `F𝄪` (pc 7), `C𝄪` (pc 2) when diatonically appropriate; in flat keys they prefer `D𝄫`, `C𝄫`, etc., before double accidentals.
3. **Key signature accidentals are implicit; chromatic alterations need glyphs.** With a key signature of `G major` (`F#`, `fifths = 1`), an F♯ note has `<alter>1</alter>` in `<pitch>` but **must not** print an `<accidental>sharp</accidental>` glyph. Conversely, an F natural in `G major` needs `<alter>0</alter>` (or omitted `alter`, which defaults to 0 in MusicXML) **and** `<accidental>natural</accidental>`.
4. **Enharmonic equivalence never applies inside a sustain tie.** A note C♯4 tied to D♭4 is two different staff positions and two different `<pitch>` values; an instrument sustaining a sounding pitch does not change letter name mid-tie. Tied segments of one sustained event must share `step` and `alter` (and normally `octave`).

### 2.2 How ScoreScribe implements it (and what was verified)

- `theory.SUPPORTED_KEYS` has **all 30 standard keys**: 15 major (`Cb, Gb, Db, Ab, Eb, Bb, F, C, G, D, A, E, B, F#, C#` with `fifths` `−7 … +7`) and 15 minor (`Ab, Eb, Bb, F, C, G, D, A, E, B, F#, C#, G#, D#, A#` minor — exact relative-minor mapping checked against `key.Key(k).parallel.tonic.pitchClass` offset `+9 mod 12` above the major tonic).
- `theory.key_signature_alters(fifths)` returns all seven letters `C D E F G A B` with their signature `alter` (`0` for unaltered letters — a detail the tests assert explicitly). Order of sharps is `F C G D A E B`; order of flats is `B E A D G C F`.
- `theory._spelling_map_cached(key_name)` builds a 12-entry pitch-class → `(letter, alter)` table that prioritizes:
  1. diatonic key signature degrees;
  2. **harmonic-minor leading tone**: scale-degree 7 raised by a semitone and spelled on the **seventh letter** (so in `A minor` pc 8 is `G#4`, never `Ab4`; in `F minor` pc 4 is `E4`, never `Fb4`);
  3. raised 4th (secondary leading tone to the dominant), then raised 1st/5th in sharp keys and lowered 2nd/6th/7th in flat keys.
- `theory.spell_midi(midi, key_name)` solves octave placement algebraically from the chosen letter's natural semitone and `alter`, guaranteeing exact MIDI equality (`test_theory.py` asserts this for MIDI 36–96 across all 30 keys, plus music21 `key.Key` cross-checks).
- `theory.spell_midi_contextual(midi, key_name, prev_midi=…, next_midi=…, chord_midis=…)` adds two refinements used during engraving:
  - **Melodic minor raised 6th**: in a minor key, scale degree ♭6 raised a semitone is spelled on the **sixth letter** (e.g. `F#` in `A minor`, not `Gb`) when rising to the leading tone (`♭6 → 7`) or ascending from the dominant (`5 → ♮6 → ♮7`).
  - **Tertian chord spelling**: when simultaneous pitches form a tertian stack (triads, maj7, min7, dom7, half-dim7, dim7, aug, dim), pitch classes are placed on **stacked letter thirds** from the root (`0, 2, 4, 6` letter steps). Thus `Ab–C–Eb` is never written `G#–C–D#`.

---

## 3. Key signatures and keys

### 3.1 Principles

- A key signature is an ordered set of sharps or flats (`fifths` from −7 to +7 in standard tonal practice; beyond ±7 non-standard microtonal/double-key-signature notations exist and are out of scope).
- A key name and its `<fifths>` number must agree (`"D major"` ↔ `fifths = 2`; `"Bb minor"` ↔ `fifths = -5`).
- **Concert-pitch ensembles share concert keys across parts.** In a full score with a B♭ clarinet playing in concert C major, the clarinet part is written in **D major** (`fifths = 2`) and carries `transpose = -2`, while a flute part is written in C major (`fifths = 0`) and carries `transpose = 0`. Comparing raw `fifths` across parts without adjusting for `part["transpose"]` is therefore a **false-positive bug** — ScoreScribe's checker compares **concert key** (`concert_key_for_written(written_key, transpose)`), not raw `fifths`.

### 3.2 Audit findings

- Initial Studio key changes sometimes changed `key` without syncing `fifths`, or vice versa; non-standard key strings (e.g. from exotic imports or manual JSON) could reach writers.
- Transposing parts needed concert-key alignment rather than identical written `fifths`.
- **Upgrades/fixes:**
  - `score_doc` normalization and `theory_check` enforce `key ↔ fifths` consistency (`key.fifths_mismatch`, fixable by deriving `key_fifths(key)`).
  - `key.cross_part_concert_mismatch` computes reference concert key from part 1 and rewrites other parts' `key` and `fifths` via `written_key_for_concert(concert_key, part_transpose)`.
  - Invalid key strings (`key.invalid_key`, warning, fixable) fall back to part 1's valid key or `"C major"`.

---

## 4. Meter, time signatures, pickup (anacrusis), and barline alignment

### 4.1 Principles

- **Simple meters** have a beat divisible into two equal parts (top number 2, 3, 4 → quarter-note beat: `2/4, 3/4, 4/4`; top 2,3 with `/2` → half-note beat; `/8` → eighth-note beat).
- **Compound meters** have a beat divisible into three equal parts, top number 6, 9, 12, with denominator 8, 4, or 16 (`6/8, 9/8, 12/8, 6/4` etc.). In `6/8` the **beat unit is a dotted quarter (3 eighths = 1.5 quarters)** and the bar has **2 beats**, not 6 beats.
- **Asymmetric / irregular meters** such as `5/4, 5/8, 7/4, 7/8` have irregular beat groups (e.g. `3+2` or `2+3` in `5/8`, felt in unequal beats). Grouping must not blur group boundaries.
- **Anacrusis (pickup):** measure 0 may be incomplete; in MusicXML it carries `<measure number="0" implicit="yes">`. Gould (p. 45–46) also permits incomplete final bars that complement the pickup, and non-counted bars.
- **Ensemble barline alignment:** in a shared-conductor score, all parts must change meter together at the same bar and have equal `length_q` per bar index.

### 4.2 What ScoreScribe supports and checks

- `theory.SUPPORTED_METERS` = **14 meters**: `2/2, 2/4, 3/2, 3/4, 3/8, 4/4, 5/4, 5/8, 6/4, 6/8, 7/4, 7/8, 9/8, 12/8`.
- `score_doc.parse_meter` additionally accepts custom import meters `N/D` with integer `N` in `1..24` and `D` in `{1, 2, 4, 8, 16, 32}` so imported scores (e.g. `11/8`, `13/16`) are not destroyed on load. The validator only flags meters that cannot be parsed (`meter.invalid_meter`), and its auto-fix maps unparseable meters back to part 1's meter or `4/4`.
- `meter.pickup_flag_invalid` checks that pickup bars have `pickup=True` and `0 < length_q < meter_quarters` (and non-pickup bars don't claim pickup).
- `meter.barline_sync` and `meter.measure_count_mismatch` keep parts aligned. Auto-fix only syncs bar lengths when every note fits the reference bar length; it **pads** missing trailing measures with full-bar rests and never silently deletes notes or bars.

---

## 5. Rhythm, metric grouping, rests, tuplets, and note-value decomposition

### 5.1 Gould's metric-grouping principles (Behind Bars, ch. 2)

1. **Show beat units and half-bar divisions.** In `4/4` (half-bar boundary at quarter 2.0), a note starting on beat 1 that extends past beat 3 (e.g. a quarter starting at 1.5 crossing into 2.5) is normally split into tied notes (`quarter tied to quarter` or `dotted-quarter tied to …` as appropriate), or written as a syncopated figure only in conventional patterns (e.g. quarter–half–quarter on beats 1–2–3–4 in `4/4`, `syncopation` rule).
2. **Rests must not cross primary beat or half-bar boundaries where doing so obscures meter.** A 3-beat rest starting on beat 2 of `4/4` is written as quarter rest + half rest (or half + quarter depending on alignment), not a single half + quarter blindly. Whole-bar rests use a **whole rest (semibreve)** regardless of meter length in standard engraving convention (hanging from the fourth line); `score_doc` represents full-bar rests via duration/meter handling and `score_xml` emits `<rest measure="yes"/>` with full `<duration>` where appropriate.
3. **Durations must be representable by real notehead values.** Single notehead values are `{1/2^k} (k = 0..5 or 6)` (whole, half, quarter, eighth, 16th, 32nd, 64th) optionally augmented by 1 or 2 dots, and **triplet-modified** ratios (`2/3` of binary values, e.g. triplet quarter = `2/3` quarter, triplet eighth = `1/3` quarter) with `<time-modification>`.

### 5.2 The concrete decomposition bug found and fixed (engine upgrade)

**Bug (reproduced):** `decompose_metric` in `theory.py` used exact `Fraction` arithmetic for metric rules, but its recursive fallback's smallest grid step was `1/64` **quarter note** — which is a **256th note** (`4` times smaller than a 64th note). When a voice had non-dyadic durations such as `0.7` quarters (`7/10`) or `3.0` quarters starting at beat `0.5` in `4/4`, decomposition produced **micro-pieces** like:

```text
decompose_metric(2.5, 0.7, "4/4")
→ [0.5, 0.166666..., 0.005208..., 0.015625, 0.0125]
```

After `score_doc.qround` (48 ticks per quarter, so quantum = `1/48` quarter ≈ `0.0208333`), those pieces snapped to durations such as `0.0208333` that have **no single notehead representation**. `validate_score_doc` then failed with `Duration 0.020833333333333332 cannot be notated`, leaving `normalize_score_doc` output invalid.

**Fix (two layers, both regression-tested):**

1. **`theory.py`:** `_next_grid_step(cursor, allow_trip)` minimum quantum is now a real **64th note** (`Fraction(1, 16)` quarter for binary, `Fraction(1, 24)` quarter for triplet grid), and `_split_recursive` clamps fallback step to `max(Fraction(1, 16), _next_grid_step(...))`. The 1/64-quarter hallucination is gone.
2. **`score_doc.py`:** `normalize_voice_notes` now validates every candidate piece list with `_pieces_valid(pieces, dur)` (non-empty, exact sum within `1e-4`, every piece on the 48-tick integer grid and passing `infer_duration_notation`). If Gould decomposition fails this check (e.g. `0.7` quarters), it falls back to **`_tick_decompose_fallback`**: a memoized exact integer-tick dynamic-programming solver over `DURATION_TYPES` (binary with 0/1/2 dots plus `2/3` triplet ratios that land on exact integer ticks) constrained by `_theory.is_metric_clean` and single-notehead notatability. A binary split last resort guarantees a non-empty exact tick tiling. Original happy-path `decompose_metric` outputs are preserved whenever valid, which is why all legacy decomposition tests still pass unchanged.

### 5.3 Tuplet notation

- A triplet quarter is `2/3` quarter = `32` ticks at `DIVISIONS = 48`. `score_xml` writes `<type>quarter</type>` plus `<time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification>` (with `<normal-type>` where needed).
- Stored `type`/`dots`/`tuplet` fields can go stale when a user or op changes a note's duration. `rhythm.tuplet_metadata_mismatch` (warning, fixable) removes stale cached fields and lets normalization recompute them from `duration`.
- `theory.is_metric_clean` checks placement against meter beat/half-bar boundaries so ties and syncopation respect Gould's beat-visibility rules while preserving standard syncopated patterns.

### 5.4 Rests and pitches

- A rest must have no `<pitch>` (MusicXML encodes rests via `<rest/>`). `pitch.rest_has_pitch` (error, fixable) strips pitch fields from rests; `tie.rest_tie` (error, fixable) removes sustain ties from rests (a rest cannot be tied; slurs may span rests only as phrase groupings where permitted, but ties never connect rests).

---

## 6. Ties vs slurs and notation links

### 6.1 Principles (Gould ch. 7–8; MusicXML `<tie>` vs `<slur>`)

| Feature | Tie (`<tie type="start"/>` + `<notations><tied type="start"/>`) | Slur (`<notations><slur type="start" number="…"/>`) |
| --- | --- | --- |
| Meaning | Sound continuation of **one** sustained pitch/event | Phrase/legato articulation across **different** (or repeated) notes |
| Pitch rule | Tied notes **must** have identical pitch spelling (`step`, `alter`, octave) and sounding pitch | Notes under a slur may have any pitch |
| Attack count | No re-attack at continuation | Re-attack under legato bow/tongue/breath (or slurred bow stroke on strings) |
| Rest rule | Never ties a rest | May arch over phrase groups including rests in some styles |
| Numbering | Pairwise chain per pitch/voice | Matched `number` attribute from start to stop |

### 6.2 Validator policy

- **Score-doc (`score_doc.py`)** intentionally allows a lone `tie="start"` or `tie="stop"` as a **pending-tie editing state** (a user pressed `T` on a note before choosing its partner); `validate_score_doc` permits this so interactive editing is never blocked. However, `check_score_theory` reports `tie.dangling_start` / `tie.dangling_stop` (warning) so exported scores can be checked, and the auto-fix post-pass resolves broken tie claims:
  - invalid tie values (`tie.invalid_value`) → cleared;
  - ties on rests → cleared;
  - **enharmonic/spelling-mismatched tie chains** (`tie.spelling_mismatch`, error, fixable): propagates the chain head's `spelled` pitch string along verified links so all tied segments share spelling and re-parses cleanly;
  - remaining dangling claims whose partners are missing are cleared in `_autofix_post_pass` and re-analyzed until convergence.
- **Slur rules:** `slur.missing_endpoint` (dangling id reference), `slur.self_reference` (start note == end note on same note), `slur.reversed_endpoints` (end precedes start chronologically — swapped by auto-fix), duplicate slur IDs and simultaneous same-onset duplicate slur pairs (deduplicated in pre-pass).
- **MusicXML (`musicxml_check`):** checks `<slur>` number stack matching (`musicxml.unmatched_slur_stop`, `musicxml.unclosed_slur_start`) and `<tie>` chains (dangling start/stop and pitch mismatch between `<pitch>` of tied notes; reported non-fixable in XML because rewriting `<pitch>` across bars without score context risks altering musical content).

---

## 7. Accidentals: `<pitch><alter>` vs `<accidental>` glyph

### 7.1 The rule (MusicXML 4.0 `reference/elements/accidental/` + Gould p. 88–95)

In MusicXML, `<alter>` is **sounding/semantic pitch alteration** (semitones from natural step), while `<accidental>` is the **printed symbol**. A consumer that ignores `<accidental>` must still get the right pitch from `<step> + <alter>`; a consumer that renders `<accidental>` must print a glyph only when notation rules require it:

1. Note's sounding alteration differs from the current bar's active alteration for that `(step, octave)` (starting from the key signature's alteration for that `step` in every octave).
2. **Tied-in notes do not re-sound and do not print a new accidental glyph** across a barline (Gould: a note sustained across a barline by a tie does not change the accidental state of the new bar for fresh notes, and the tied note itself does not carry a courtesy accidental inside the bar unless editorial practice adds one at the very end of a line — ScoreScribe follows the clean non-printing rule for fresh-attack state).
3. Once altered in a bar, a repeated pitch at the **same octave** on that staff/voice needs no further glyph in the same bar (unless cautionary/courtesy in parentheses); returning to signature pitch needs a `<accidental>natural</accidental>` if previously sharp/flat in that bar.

### 7.2 Double accidentals and XML names

MusicXML's official `<accidental>` element value list uses `double-sharp` and `flat-flat` (not `double-flat`), while internal score_doc accidental tokens use `double-sharp` and `double-flat`. `theory.accidental_xml_name(token)` performs the exact mapping (`double-flat → flat-flat`, `double-sharp → double-sharp`, others pass through).

### 7.3 How `score_xml.py` and `theory_check.py` handle it

- `compute_measure_accidentals(voices_notes, fifths, honor_explicit=False)` simulates a measure's chronological onset order across voices per staff, tracks active alterations per `(letter, octave)` starting from `key_signature_alters(fifths)`, skips tied-in notes (`tie` in `"stop"`, `"continue"`) for glyph requirements and fresh-state resets, and returns the exact required printed glyph per note.
- The MusicXML checker (`check_musicxml_theory`) runs this same state machine over the parsed XML notes in cursor order:
  - **`musicxml.missing_accidental_glyph`** (error, fixable): required glyph is absent → `<accidental>` element inserted immediately after `<type>` and any `<dot>` children (valid MusicXML sequence order: `pitch/rest` → `duration` → `tie*` → `voice?` → `type?` → `dot*` → **`accidental?`** → `time-modification?` → …).
  - **`musicxml.accidental_alter_conflict`** (error, fixable): `<accidental>` text contradicts `<pitch><alter>` → `<accidental>` text rewritten to match the required glyph.
  - **`musicxml.courtesy_accidental`** (info, **not** auto-removed): an extra or cautionary glyph is harmless musically — Gould explicitly allows courtesy accidentals for clarity. The checker reports it at `info` level (and only when `include_advisory=True`), and the fixer deliberately leaves it alone.

---

## 8. Transposition and transposing instruments

### 8.1 Principles and MusicXML `<transpose>` semantics

A transposing instrument's **written** pitch differs from its **sounding (concert)** pitch by a fixed interval:

- B♭ clarinet / B♭ trumpet: written C4 sounds B♭3 (`written MIDI − sounding MIDI = 2`, so `transpose = −2` in ScoreScribe's convention where **sounding = written + transpose**).
- F horn: written C4 sounds F3 (`transpose = −7`).
- Piccolo: written C4 sounds C5 (`transpose = +12`).

In MusicXML (`reference/elements/transpose/`), `<transpose>` describes how to go from **written** pitch to **sounding** pitch:
- `<diatonic>`: number of diatonic scale steps (letter steps) to move,
- `<chromatic>`: number of chromatic semitones to move **excluding** `<octave-change>` octaves,
- `<octave-change>`: additional octaves added on top of `<chromatic>` (so total sounding offset is `chromatic + 12 * octave_change`).

**Normative decomposition:** for total sounding shift `c` semitones, `musicxml_transpose_parts(c)` computes `octave_change = math.trunc(c / 12.0)` (truncation toward zero, so the remainder `rem = c − 12 * octave_change` stays strictly inside `(−12, +12)`), maps `abs(rem)` to the canonical simple-interval diatonic letter steps via `_DIATONIC_FOR_REMAINDER` (`0→0, 1→1, 2→1, 3→2, 4→2, 5→3, 6→3, 7→4, 8→5, 9→5, 10→6, 11→6`, signed with `rem`), and returns `None` when `c == 0` (so `<transpose>` is omitted entirely for non-transposing parts). `<octave-change>` is emitted only when non-zero, and `diatonic` never uses `0` for non-zero chromatic shifts — avoiding the `dd1`/`AA1` enharmonic trap where `<diatonic>0</diatonic><chromatic>-2</chromatic>` looks like a unison-diminution rather than a minor second. `music21` 10.5.2's `MeasureParser().xmlTransposeToInterval(el).chromatic.semitones` was used empirically to verify exact round-trip equality for `c ∈ {−24, −14, −13, −12, −7, −2, 0, 2, 12, 14, 26}`.
For example, **B♭ clarinet (`c = −2`) canonical XML** is:

```xml
<transpose>
  <diatonic>-1</diatonic>
  <chromatic>-2</chromatic>
</transpose>
```

with **no `<octave-change>` element**. Writing `<diatonic>-8</diatonic><chromatic>-14</chromatic>` with no octave change (or putting chromatic = −2 and octave-change = 0 inconsistently with diatonic) creates non-canonical or double-counted transposition.

### 8.2 Engine alignment with `<transpose>` and concert keys

- `score_doc.part["transpose"]` = semitones added to written MIDI to obtain sounding MIDI (clamped to `[-24, 24]` integer; `transpose.out_of_range` auto-fixes by clamping).
- `score_xml` passes `part_transposition(part)` (the sounding-from-written shift, e.g. `-2` for B♭ clarinet) directly to `musicxml_transpose_parts(transpose)`, and `theory_check` verifies `<diatonic>`, `<chromatic>`, and `<octave-change>` in existing XML via `musicxml.transpose_noncanonical` (error, auto-fixable by comparing the declared `<chromatic>` against its canonical decomposition and rewriting `diatonic`/`chromatic`, inserting or updating `<octave-change>` immediately after `<chromatic>` when non-zero, and removing it when zero).
- `written_key_for_concert(concert_key, transpose)` computes the written key signature by shifting in the opposite direction of sounding pitch: for B♭ clarinet (`transpose = -2`, sounding shift −2), written = sounding + 2 semitones, so concert `C major` → written `D major` (`fifths = 2`). `concert_key_for_written` is the exact inverse, and both are unit-tested.
- `theory.transpose_chord_symbol(symbol, semitones)` also shifts slash-chord bass notes (`G7/B` transposed by +2 → `A7/C#`), so transposing an entire score keeps harmony symbols aligned with pitches.
- `transpose.sounding_out_of_range` (warning, non-fixable) flags notes where written MIDI is valid but `written + transpose` falls outside `0..127` (would require an octave change in orchestration, a musical decision left to the user).
- Studio Parts and Measure tab now show explicit hints that switching instrument re-spells written pitches (and transposition) so sounding pitches stay the same, and transpose shifts key signatures and chord symbols together.

---

## 9. Harmony: chord symbols and slash bass

- `theory` / `chords` parse chord symbols into root pitch class, quality (`major`, `minor`, `dominant`, `maj7`, `min7`, `dim`, `aug`, `sus4`, etc.), extensions/alterations, and optional slash bass. MusicXML `<harmony>` requires `<root><root-step>` (+ `<root-alter>`) and `<kind>` using standard MusicXML kind names (earlier abbreviated `<kind>` values like `"Am7"` caused OSMD to render only `"A"` — already fixed in an earlier pass and preserved here).
- `chord.invalid_symbol` (warning, **non-fixable**) flags strings the parser cannot render — a warning rather than an error because non-standard analytic chord labels (e.g. `N6`, `Ger+6` or custom pedagogical labels) may be intentional, and auto-deleting user harmony text would destroy information.
- `chord.beat_out_of_range` (error, fixable) clamps `beat` into the measure (`[0, length_q)` on the 48-tick grid).

---

## 10. Expression marks, dynamics, tempo, and voice leading

- `mark.beat_out_of_range` (error, fixable): chord, dynamic, and direction beats and tempo-change beats must lie in `[0, length_q)` on the 48-tick grid. A real bug was found here during testing: clamping to `length_q - 0.001` (e.g. `3.999`) rounded via `qround` (`round(x * 48) / 48`) **back up to `4.0`** (exact bar end), failing `beat < length_q - EPS`. Fixed in `score_doc.py` by clamping to `max(0, length_q - 2.0 / DIVISIONS)` (2-tick margin) **before** `qround`.
- `mark.invalid_dynamic` (warning, non-fixable): unknown dynamic text; non-fixable so custom markings aren't stripped.
- `mark.invalid_tempo` (warning, fixable): tempo outside `20–400 BPM` or non-positive/non-numeric tempo is clamped/reset to `96.0` BPM default for document tempo.
- **Voice-leading advisory:** `voice.parallel_fifths_octaves` (info, **never** auto-fixed) detects parallel perfect fifths and octaves between outer voices (soprano/highest voice vs bass/lowest voice in homorhythmic motion). Parallel fifths/octaves are a *stylistic* rule of strict common-practice four-part counterpoint (Kostka-Payne ch. 5–7), not a notation validity rule — jazz, folk, organum, and cinematic scores intentionally use parallel perfect intervals. Reporting at `info` level respects Gould's distinction between notation rules and compositional style.

---

## 11. Voice tiling, `<chord/>`, `<backup>`, and MusicXML structure

1. **Voice tiling (`score_doc`):** every voice in every measure tiles `[0, length_q)` contiguously with notes/rests — no gaps, no overlaps, no note extending past `length_q`. `meter.voice_tiling` is reported when broken; note/rest durations are re-decomposed by normalization and auto-fix so voices re-tile.
2. **MusicXML cursor model (critical checker bug fixed during development):** in MusicXML partwise format, child elements of `<measure>` are read in document order: `<note>` advances the time cursor by `<duration>` unless it contains `<chord/>` (plays simultaneously with the previous note — advances cursor by **0**) or `<grace>` (ornament with no metered duration — advances by **0**); `<backup>` subtracts ticks (returns cursor to earlier time so another voice/staff can be encoded); `<forward>` adds ticks. `<voice>` identifies voice number and `<staff>` identifies staff number (**1-based in XML**, converted to 0-based internally).
   - The first implementation of `check_musicxml_theory` ignored `<backup>` and `<forward>`, producing **false `musicxml.overfull_bar` errors on every clean 2-staff piano score** (staff 2's full-bar rest started at cursor 4.0 and ended at 8.0). Fixed with a document-order cursor pre-pass (`note_onsets[ord_idx]`, `voice_ends[(staff0, voice)]`, and true `musicxml.voice_overlap` detection only when notes in the **same** `(staff, voice)` overlap in time).
   - `musicxml.duration_mismatch` compares `<duration>` (in divisions) against `<type>` × dots × `<time-modification>` ratio. It is a **warning, non-fixable** because tuplets, beams, and irregular durations can be deliberately encoded; `musicxml.nonpositive_duration` and `musicxml.missing_divisions` are errors.
   - `musicxml.overfull_bar` skips measures with `implicit="yes"` (pickup measures or unmeasured cadenzas) and warns rather than errors.
   - Malformed XML never raises an exception from `check_musicxml_theory`; it returns a structured report with a single `musicxml.well_formed` error finding.

---

## 12. Indian music context (Sargam and Western notation bridge)

ScoreScribe's Sargam view (`sargam.py`, `docs/research/INDIAN_SARGAM.md`) maps the engraved staff pitches into Sargam (`Sa Re Ga Ma Pa Dha Ni`) relative to a movable tonic (`Sa`), with komal (flat) and tivra (sharp `Ma` tivra) marks and Mandra/Madhya/Tar octave dots.

Where Western staff rules intersect Indian melody notation:
- **Movable Sa ↔ concert key signature:** choosing a concert key `C major` with Sa = C maps `Shuddha Sa Re Ga Ma Pa Dha Ni` onto diatonic C major; Bhatkhande thaat scales (Bilawal, Khamaj, Kafi, Asavari, Bhairavi, Bhairav, Poorvi, Marwa, Kalyan, Todi — 10 thaats plus chromatic) define swara alterations relative to Sa, just as key signatures define letter alterations relative to scale degree.
- **Pitch spelling still matters for display fidelity:** even though a swara is named relative to Sa, the underlying staff notation must preserve exact MIDI and diatonic spelling so the staff and Sargam sheets never disagree on pitch height. `check_score_theory` checks the staff score without imposing Western harmonic progressions on modal/raga melodic lines — importantly, `voice.parallel_fifths_octaves` is advisory-only and chord checks only apply to explicit chord symbols, so monophonic Sargam/melodic lines are never flagged as "missing harmony" or "parallel fifths errors".

---

## 13. Core-engine audit summary (before → after)

| Domain | Engine component | Finding before this pass | Action / upgrade | Verification |
| --- | --- | --- | --- | --- |
| Pitch spelling | `theory.py`, `score_doc.py` | No independent audit that `spelled` matches `pitch` after manual edits; non-key keys could misalign | 30-key exact spelling + `pitch.spelling_midi_mismatch` check & fix preserving `id`, `source_event_id`, `source` | `test_theory.py`, `test_theory_check.py` (30 keys × MIDI 36–96) |
| Keys | `score_doc.py` | `key` and `fifths` could disagree; cross-part comparison ignored instrument transposition | `key.invalid_key`, `key.fifths_mismatch`, `key.cross_part_concert_mismatch` using concert-key math | B♭ clarinet `transpose=-2` test (`D major`, `fifths=2`) |
| Meters | `score_doc.py` | Invalid meter strings or bar lengths > meter cap could enter lenient paths | `meter.invalid_meter`, `meter.pickup_flag_invalid`, `meter.length_mismatch`, `meter.barline_sync`, `meter.measure_count_mismatch` fixes with note-safety guards | Idempotent auto-fix tests |
| Rhythm decomposition | `theory.py`, `score_doc.py` | **Real bug:** `0.7` q durations produced 256th-note micro-pieces that failed validation after `qround` | Minimum grid unit fixed to 64th note (`1/16` q; triplet `1/24` q) + exact integer-tick DP fallback `_tick_decompose_fallback` gated by `_pieces_valid` | All 142 legacy tests + new unnotatable-duration tests pass |
| Mark positions | `score_doc.py` | **Real bug:** `length_q - 0.001` rounded via `qround` to `4.0`, failing `beat < length_q` validation | Clamp to `length_q - 2.0 / DIVISIONS` before `qround` for chords/dynamics/directions/tempo changes | Mark beat range tests + contract validation |
| Ties vs slurs | `score_doc.py`, `theory_check.py` | Enharmonic ties (`C#`→`Db`), ties on rests, invalid tie values, reversed/self slurs unchecked on export | Full tie-chain analyzer + post-pass fixer; slur endpoint/reversal/dedup checks; advisory `tie.unnecessary_merge` | Tie chain & slur tests; idempotence verified |
| Accidentals | `score_xml.py`, `theory_check.py` | `<alter>` and `<accidental>` glyph independent; missing/conflicting glyphs undetected on exported XML | Cursor-accurate MusicXML state machine (`<backup>`/`<forward>`/`<chord/>`/`<grace>` aware) + safe XML glyph insertion | Verovio renders `<g class="accid">` with `<use>`/`<path>` children; music21 reparses exact pitches |
| Transposition | `theory.py`, `score_xml.py` | Non-canonical `<transpose>` combinations risked wrong octave shift | `musicxml_transpose_parts` canonical decomposition verified against music21 `xmlTransposeToInterval`; `musicxml.transpose_noncanonical` check + XML fixer | Round-trip semitone check for 11 shifts incl. −14, −13, −2, 26 |
| Tuplets | `score_doc.py` | Stale `type`/`dots`/`tuplet` metadata after duration edits | `rhythm.tuplet_metadata_mismatch` strips stale cache; normalization recomputes | Tuplet metadata test |
| Chords/marks | `theory_check.py`, Studio | Out-of-bar beats, unparseable chord labels mixed with hard errors | Separate structural errors (fixable) from unparsed labels/dynamics (warnings, never deleted) | Warning-only report `passed == True` |
| Both pipelines | `notation` → `export` and `score_doc` → `score_xml` | No unified post-generation theory verifier | `check_musicxml_theory` validates MusicXML files/bytes directly; all 8 templates clean in both `score_doc` and non-advisory MusicXML checks | Template sweep test |

---

## 14. The theory re-check feature

### 14.1 Architecture and modules

- **Engine core:** `engine/sc_engine/theory_check.py`
  - `RULE_CATALOG`: **47 rules** across **10 categories** (**34 auto-fixable**, 13 report-only/advisory as of 0.7.0).
  - Categories: `pitch_spelling` (3), `meter_barline` (11), `rhythm_grouping` (6), `ties` (6), `slurs` (5), `accidentals_key` (7), `harmony_chords` (2), `transposition` (3), `expression_marks` (3), `voice_leading` (1).
  - Each catalog entry declares `code`, `category`, `default_severity` (`error`, `warning`, `info`), `title`, `principle` (plain-language music-theory explanation), `reference` (Gould, Read, Kostka, or W3C MusicXML URL), and `fixable` (boolean).
  - `check_score_theory(doc, *, codes=None, categories=None, include_advisory=True) -> report`
  - `autofix_score_theory(doc, *, codes=None, categories=None, max_passes=3) -> result`
  - `check_musicxml_theory(xml_text, *, codes=None, categories=None, include_advisory=True) -> report`
  - `autofix_musicxml_theory(xml_text, *, codes=None, categories=None) -> result`
- **Report schema:**
  ```json
  {
    "passed": true,
    "clean": false,
    "counts": {"error": 0, "warning": 2, "info": 1, "fixable": 2, "total": 3},
    "notes_checked": 96,
    "measures_checked": 8,
    "parts_checked": 1,
    "categories": [{"id": "ties", "label": "Ties (sustain ties)", "count": 1}],
    "findings": [
      {
        "code": "tie.dangling_start",
        "severity": "warning",
        "category": "ties",
        "title": "Tie start has no continuation",
        "message": "…",
        "location": "P1 m.1 beat 3.0 · staff 1 · voice 1",
        "part": 0, "measure": 0, "beat": 2.0, "voice": 1, "staff": 0,
        "note_id": "n-…",
        "principle": "…",
        "reference": "Gould (2011), Behind Bars…",
        "fixable": true
      }
    ],
    "rule_catalog": { "…": {"code": "…", "category": "…", "fixable": true} }
  }
  ```
  - `passed = (counts.error == 0)` — warnings and infos never block a musically valid or artistically intentional score.
  - `clean = (counts.total == 0)` (when advisory findings are included).

### 14.2 Safe auto-fix guarantees

1. **Contract preservation is mandatory:** `score_doc` fixes run inside a loop of `_autofix_pre_pass` → `normalize_score_doc` → `_autofix_post_pass` (up to `max_passes`, stopping when deep-equal). At the end, `validate_score_doc(result)` must succeed. If normalization or validation fails for any reason (e.g. the document contains an unfixable `pitch.invalid_midi` of `999` that makes contract validation impossible), `autofix_score_theory` **returns the original `doc` unchanged** with `changed=False`, `contract_valid=False`, and `contract_error` explaining why. It never returns a half-repaired, corrupt document.
2. **Non-destructive by design:** trailing missing measures are padded with rests, never deleted; unparseable chord symbols and non-standard dynamics are warned about, never deleted; courtesy accidentals and parallel fifths are reported or ignored, never auto-deleted; bar lengths are only synced when all notes fit inside the target bar length.
3. **Strict idempotence:** `changes` is computed **only** by `_diff_score_docs(before, after)` comparing final semantic values (part `transpose`, measure `meter`/`length_q`/`pickup`/`key`/`fifths`, voice note signatures via `_voice_signature`, marks, slurs, measure counts) — not intermediate bookkeeping. Therefore running `autofix_score_theory` a second time on its own output yields `changes == []` and `changed == False` and deep-equal `score_doc`. The same idempotence holds for `autofix_musicxml_theory` (which also returns the input XML string verbatim when nothing changes, and preserves `<!DOCTYPE …>` declarations).
4. **Targeted filtering:** both check and fix accept `codes` (specific rule codes) and/or `categories` (category names) so a user can, for example, fix only `pitch_spelling` and `ties` without touching rhythm regrouping. `fixable=False` codes are never modified by the fixer even if explicitly requested.

### 14.3 Complete rule catalog (47 codes)

| Code | Severity | Fixable | Rule |
| --- | --- | --- | --- |
| `pitch.invalid_midi` | error | no | MIDI pitch outside [0, 127] |
| `pitch.rest_has_pitch` | error | yes | Rest carries a pitch |
| `pitch.spelling_midi_mismatch` | error | yes | Spelled pitch does not match MIDI pitch |
| `key.invalid_key` | warning | yes | Non-standard key name |
| `key.fifths_mismatch` | error | yes | Key name and fifths signature disagree |
| `key.cross_part_concert_mismatch` | error | yes | Concert key differs between parts |
| `meter.invalid_meter` | error | yes | Unparseable or unsupported time signature |
| `meter.length_mismatch` | warning | yes | Bar length disagrees with time signature |
| `meter.pickup_flag_invalid` | warning | yes | Invalid pickup/anacrusis flag |
| `meter.barline_sync` | error | yes | Part barlines/meters not aligned across ensemble |
| `meter.measure_count_mismatch` | error | yes | Parts have different measure counts |
| `meter.voice_tiling` | error | yes | Voice does not tile its measure |
| `rhythm.unnotatable_duration` | warning | yes | Duration has no single notehead value |
| `rhythm.unmetric_note` | warning | yes | Note grouping obscures the metric beat |
| `rhythm.rest_grouping` | warning | yes | Rest grouping obscures the metre |
| `rhythm.tuplet_metadata_mismatch` | warning | yes | Stored note type/tuplets disagree with duration |
| `tie.invalid_value` | error | yes | Unknown tie value |
| `tie.rest_tie` | error | yes | Tie attached to a rest |
| `tie.spelling_mismatch` | error | yes | Tied segments spelled differently |
| `tie.dangling_start` | warning | yes | Tie start has no continuation |
| `tie.dangling_stop` | warning | yes | Tie stop has no preceding tied note |
| `tie.unnecessary_merge` | info | no | Tied notes could merge into one note value |
| `slur.missing_endpoint` | error | yes | Slur endpoint missing or invalid |
| `slur.self_reference` | error | yes | Slur starts and ends on the same note |
| `slur.reversed_endpoints` | warning | yes | Slur endpoints in reverse chronological order |
| `accidental.field_alter_mismatch` | warning | yes | Stale accidental override metadata |
| `chord.beat_out_of_range` | error | yes | Chord symbol position outside measure |
| `chord.invalid_symbol` | warning | no | Chord symbol cannot be parsed or rendered |
| `mark.beat_out_of_range` | error | yes | Direction/dynamic/tempo mark outside measure |
| `mark.invalid_dynamic` | warning | no | Unsupported dynamic mark |
| `mark.invalid_tempo` | warning | yes | Tempo outside playable range (20–400 BPM) |
| `transpose.out_of_range` | error | yes | Part transposition offset out of range |
| `transpose.sounding_out_of_range` | warning | no | Transposition pushes sounding pitch beyond MIDI range |
| `voice.parallel_fifths_octaves` | info | no | Parallel perfect fifths or octaves in outer voices |
| `structure.invalid_document` | error | no | Score document structure is not a valid score_doc |
| `musicxml.well_formed` | error | no | MusicXML is not well-formed or not score-partwise |
| `musicxml.missing_divisions` | error | yes | Missing or invalid `<divisions>` |
| `musicxml.nonpositive_duration` | error | no | Non-positive `<duration>` |
| `musicxml.duration_mismatch` | warning | no | `<duration>` disagrees with `<type>/<dot>/<time-modification>` |
| `musicxml.transpose_noncanonical` | error | yes | Non-canonical `<transpose>` decomposition |
| `musicxml.overfull_bar` | warning | no | Voice extends beyond bar duration (skips `implicit="yes"`) |
| `musicxml.voice_overlap` | error | no | Overlapping notes inside one MusicXML voice |
| `musicxml.missing_accidental_glyph` | error | yes | Missing `<accidental>` glyph in MusicXML |
| `musicxml.accidental_alter_conflict` | error | yes | `<accidental>` glyph contradicts `<pitch><alter>` |
| `musicxml.courtesy_accidental` | info | no | Extra/courtesy `<accidental>` glyph (advisory only) |
| `musicxml.unmatched_slur_stop` | warning | yes | MusicXML `<slur type='stop'>` without open start |
| `musicxml.unclosed_slur_start` | warning | yes | Unclosed MusicXML `<slur type='start'>` |

Note that `check_musicxml_theory` also reuses the cross-format codes `tie.dangling_start`, `tie.dangling_stop`, and `tie.spelling_mismatch`. In the XML context `tie.dangling_start` and `tie.dangling_stop` are `fixable=True` (removing only the broken direction's `<tie>`/`<tied>` marker at exact `(measure_index, note_ordinal)`, never touching `<pitch>` or `<duration>`), whereas `tie.spelling_mismatch` stays `fixable=False` in XML because respelling `<pitch>` across bars from XML alone is unsafe.

### 14.4 CLI usage (`sscribe theory-check`)

```bash
# Check a score_doc.json, job folder, .musicxml/.xml, or .mxl archive
sscribe theory-check data/my_run/score_doc.json
sscribe theory-check data/my_run/                     # auto-resolves score_doc.json / score.musicxml
sscribe theory-check score.musicxml --strict          # exit 1 unless completely clean (0 warnings/info too)

# Apply safe auto-fix and write to a new file (original untouched)
sscribe theory-check data/my_run/score_doc.json --fix --out fixed_score.json
sscribe theory-check data/my_run/score_doc.json --fix --out fixed.musicxml   # serializes via score_xml

# Fix in place (JSON or MusicXML, not .mxl) and restrict to specific categories/codes
sscribe theory-check data/my_run/score_doc.json --fix --in-place --categories pitch_spelling,ties
sscribe theory-check score.musicxml --fix --codes musicxml.missing_accidental_glyph
```

Exit codes:
- `0`: `report["passed"]` (no error-severity findings); with `--strict`, `0` only if `report["clean"]` is true.
- `1`: check completed but report failed `passed` (or failed `clean` under `--strict`).
- `2`: usage/input error (missing or unreadable file, invalid `.mxl`, `--out` combined with `--in-place`, writing to `.mxl`, or auto-fix failing `contract_valid`).

When input is a job folder, resolution order is `score_doc.json` → `score_map.json` (with `written_notes`) → `score.musicxml` → first `*.musicxml`/`*.xml`. `.mxl` archives resolve `META-INF/container.xml` rootfile (with fallback to the first non-`META-INF` `.musicxml`/`.xml` entry). Fix results print JSON to stdout (`target, input_format, fixed_applied, report, changes, contract_valid, written_to`) and never write `.mxl` output.

### 14.5 HTTP API (`backend/app/jobs.py`, `main.py`)

| Method & path | Body | Behavior |
| --- | --- | --- |
| `GET /api/jobs/{id}/theory-check` | — | Checks the job's current `score_doc`; no persistence |
| `POST /api/jobs/{id}/theory-check` | `{autofix?: bool, codes?: string[], categories?: string[], score_doc?: object}` | Checks (and optionally auto-fixes) current doc or a supplied dry-run `score_doc` |
| `POST /api/theory-check` | `{score_doc?: object, musicxml?: string, autofix?: bool, codes?: string[], categories?: string[]}` | Stateless check/fix — never touches job storage; works on `score_doc` or raw `musicxml` text |

Rules and error codes:
- `GET /score` and `PUT /score` responses now embed `"theory": check_score_theory(doc)` so the UI receives a fresh theory report on load and after every save automatically.
- Current-job endpoints require a finished job: unknown job → **404**, unfinished/running/failed job → **409**.
- Payload validation: `codes`/`categories` must be lists of strings and `autofix` must be boolean → **422** otherwise. Oversize `score_doc` (> `MAX_DOC_BYTES` = 8 MB) → **413**.
- When `score_doc` is supplied in `POST /api/jobs/{id}/theory-check`, it is a **dry-run** on that document (`persisted=False`); with `autofix=True` and `contract_valid=True` it returns `fixed_score_doc` without writing to disk or bumping revision.
- When checking/fixing the job's stored document with `autofix=True`, persistence only happens if `changed=True`: `_persist_score_doc(..., message="Music theory auto-fix")` increments the revision once and regenerates MusicXML, PDF, score MIDI, score map, and timeline, and the response's `report` reflects the **post-fix** check. Clean scores return `persisted=False`, `changed=False`, and keep the same revision.

Envelope: `{job_id, report, theory, before, changes, changed, contract_valid, contract_error, persisted, fixed_score_doc, score}` (`score` is the full `ScoreSaveResponse` when persisted, otherwise `null`).

### 14.6 Studio UI (`TheoryTab.tsx`, `StudioPanel.tsx`, `Workspace.tsx`, `App.tsx`)

- New **Theory** tab in the Studio drawer (between **Score** and **Engrave**). `ScoreResponse` carries `theory`, so the tab is pre-populated when a score loads; any save refreshes `props.theory` via `useEffect`.
- **Re-check** button calls `api.theoryCheck(job.id, { autofix: false })` and updates the report without changing the score.
- **Auto-fix** button:
  - guarded by `opBusyRef` so double clicks cannot overlap;
  - pushes the pre-fix `doc` onto `undoDocs` and clears `redoDocs`, so the Studio's existing **Undo** (`PUT /score` via `putScore`) reverts an unwanted auto-fix;
  - updates `doc` and calls `props.onScoreUpdated(saved)` when `res.persisted && res.score` so sheet, PDF, timeline, and revision stay in sync;
  - shows a non-persisted dry-run result only in the report (does not claim a save happened unless `persisted` is true).
- UI affordances:
  - status banner (`is-clean` teal when zero findings, `is-passed` when warning/info-only, `is-failed` red when errors exist);
  - 4 clickable summary cards — **Errors**, **Warnings**, **Info / advisory**, **Auto-fixable** — toggling filters on click;
  - category dropdown filter + "Clear filters";
  - expandable finding cards showing severity badge, title, plain-language message, exact location (`P1 m.2 beat 3 · staff 1 · voice 1`), musical principle and source reference, and rule code;
  - **"Go to m.N"** button on each finding jumps to that measure (`onSelectMeasure(measure - 1)`), and selects the specific written note (`onSelectNote(note_id)`) when `note_id` still exists in the current document;
  - collapsible "What rules are checked?" reference panel grouped by category.

---

## 15. Verification results (2026-12-25)

All suites were run separately (because `engine/tests` and `backend/tests` have colliding `conftest` module names):

| Suite | Command (from repo root / subdir) | Result |
| --- | --- | --- |
| Engine pytest | `cd engine && ../.venv/Scripts/python -m pytest tests -q -p no:cacheprovider` | **175 passed** (142 pre-existing + 7 `test_theory.py` + 26 `test_theory_check.py`), exit 0 |
| Backend pytest | `cd backend && ../.venv/Scripts/python -m pytest tests -q -p no:cacheprovider` | **35 passed** (30 pre-existing + 5 functions in `test_theory_api.py`), exit 0 |
| Frontend unit tests | `cd frontend && npm test` (`vitest run`) | **11 passed** (2 files), exit 0 |
| Frontend production build | `cd frontend && npm run build` | `tsc --noEmit` clean, worklet built (638.1 KiB), Vite bundle built (chunk-size warning only), exit 0 |

Additional integration checks performed inside tests:
- **Verovio rendering of auto-fixed XML:** after XML auto-fix inserts missing `<accidental>` glyphs, Verovio renders `<g class="accid">` groups containing actual `<use>`/`<path>` children (verified by XML element-tree traversal of the SVG, not fragile regex over nested `<g>` tags).
- **music21 round-trip of auto-fixed XML:** pitches parse back with exact spelled pitch names and octaves (e.g. `C#4` both tied segments, natural `C4` later in the bar, `F#4`), and `MeasureParser().xmlTransposeToInterval` reads canonical `<transpose>` back as the exact semitone interval (e.g. minor 2nd = `-2`).
- **Idempotence sweep:** all `autofix_score_theory` test scenarios assert `r2["changes"] == []`, `r2["changed"] is False`, `r2["score_doc"] == r1["score_doc"]`, and `validate_score_doc` passing.

### 15.1 Honest limits of the theory checker

1. **Tonal Western common-practice defaults:** enharmonic spelling priorities and chord-symbol validation assume common-practice tonal conventions. Atonal, serial, or non-Western microtonal scores may legitimately prefer spellings or chord labels the checker flags as warnings (`key.invalid_key`, `chord.invalid_symbol`) — these are warnings or info, never blocking, and chord/dynamic labels are never auto-deleted.
2. **Microtonal / beyond-±7 key signatures & tick grid:** key signatures are validated for `fifths` in `−7..+7` (no microtonal 24-TET or `fifths` beyond ±7). Durations in `score_doc` live on `DIVISIONS = 48` ticks per quarter: binary values down to a 32nd (`48/8 = 6` ticks) and double-dotted values up to whole notes land on exact integers, while a binary 64th (`0.75` ticks) is not an integer tick count on the 48 grid and is represented as ties from smaller notatable pieces if ever encountered; triplet eighths (`16` ticks) and triplet quarters (`32` ticks) are exact.
3. **Voice-leading checks are narrow:** parallel fifths/octaves checks only outer voices in homorhythmic pairs (info only); it is not a full species-counterpoint or Roman-numeral harmonic analyzer.
4. **MusicXML auto-fix scope is intentionally conservative about timing and pitches:** the XML fixer repairs `<transpose>` canonicalization, `<accidental>` glyphs, missing/invalid `<divisions>` (inheriting the part's last valid divisions or defaulting to 48, placed in MusicXML schema order inside `<attributes>`), unmatched `<slur type="stop">` / unclosed `<slur type="start">` cleanup (set-based per slur number), and removal of the broken direction's dangling `<tie>`/`<tied>` markers. None of these alter `<pitch>` or `<duration>`. Arbitrary timing rewrites (`<duration>` changes, `<type>`/dot mismatches, voice-overlap or bar-length rewrites) and cross-bar enharmonic respelling of `<pitch>` are still reported with locations rather than rewritten blindly.
5. **External editors:** MusicXML is verified in music21, Verovio, and OSMD (existing); auto-fixed files were not separately opened in MuseScore or Sibelius in this pass.

---

## 16. Additions in ScoreScribe 0.7.0 (2026-12-26)

### 16.1 Native MusicXML → `score_doc` import fidelity (`musicxml_doc.py`)

- `engine/sc_engine/musicxml_doc.py` parses `score-partwise` XML directly with namespace-agnostic ElementTree instead of round-tripping through `music21`'s merged stream model. Entry point: `musicxml_to_score_doc(xml_text, *, title=None) -> (doc, warnings)` and `musicxml_file_to_text(path)` (supports `.musicxml`, `.xml`, and zipped `.mxl` via `META-INF/container.xml`).
- **Wired into `importing.import_score_file`:** when importing `.musicxml`/`.xml`/`.mxl` **without** user meter/key/tempo overrides, the importer builds `score_doc` natively and exports via `export_score_doc` (so `score_doc.json`, multi-part `score.musicxml`, `score.mid`, `score.pdf` and `score_map.json` all come from the structured document, and `GET /api/jobs/{id}/score` serves the multi-part `score_doc` immediately). `note_events.json`, `beat_grid.json`, and `timing.csv` are still produced by the legacy `NoteEvent` path so timing grids and tie-merged event tests stay compatible.
- **Preserved on import:** all `<part>` parts with part names/abbreviations/instruments/MIDI programs, `<staves>` (1–4 staves per part) and clefs (`treble`, `treble-8vb`, `bass`, `alto`, `tenor`), explicit `<transpose>` (`chromatic + 12*octave_change`, explicit `0` kept as `0` rather than replaced by instrument default), exact written `<step>/<alter>/<octave>` spelling, `<tie>` and `<tied>` (kept as tied segments in the score rather than merged, with `normalize_voice_notes` preserving tie flags), slurs paired by `<slur number>`, basic `<dynamics>` (`mp`, `p`, `f`, …) and extended dynamics (`ppp`, `fff`, `sfz` kept as text directions), `<wedge>` hairpins paired by `<wedge number>` and positioned with `<offset>` (cross-bar wedges split into contiguous per-bar segments; orphan stops and unclosed wedges produce import warnings rather than silent corruption), `<words>`/`<rehearsal>` directions, `<sound tempo>` tempo changes, repeat start/stop barlines, articulations (staccato, accent, marcato, etc.), fermatas, lyric text, and `<harmony>` chord symbols (with inferred `score_map` chord symbols merged only into measures that lack explicit `<harmony>`).
- **Cross-part contract alignment:** measure counts and bar lengths/meters are aligned to part 1, and each part's written key is derived from concert `key_fifths` via `concert_key_for_written`/`written_key_for_concert` so `validate_score_doc` (including concert-key equality across transposing parts) and `check_score_theory` pass.
- **Override / fallback path:** if the user supplies `time_signature`, `key`, `tempo`, or key changes (or native parsing/validation fails for any reason), the importer uses the legacy `build_score` event-rebuild path with user settings applied, and records `score_engine.mode = "event_rebuild"` (`"native_musicxml"` for the native path).

### 16.2 First-class `<wedge>` hairpins end to end

- `score_doc` measures now carry a first-class `"hairpins": [{"id", "beat", "end_beat", "type": "crescendo"|"diminuendo", "staff"}]` list alongside `chords`, `dynamics`, and `directions`.
  - Normalization uses integer ticks (`DIVISIONS = 48`) so `0 <= beat < end_beat <= length_q`; padded measures renew hairpin IDs; strict and lenient validators check `type`, `staff`, and beat bounds.
  - `score_xml.py` emits paired `<wedge type="crescendo"|"diminuendo" number="N">` and `<wedge type="stop" number="N">` directions with matching `number` attributes and non-negative `<offset>` values (hairpin stops at an exact note/bar boundary attach before that event). Matching `number` is required by music21's `DynamicWedge` spanner lookup — verified with zero `MusicXMLWarning` on re-import and 2 `DynamicWedge` objects recovered on a two-wedge fixture.
  - `_part_dynamic_ramps` in `score_doc.py` now includes `hairpins` in velocity ramp computation, so `<wedge>` hairpins shape score playback just like `cresc.`/`dim.` text directions.

### 16.3 Broader MusicXML auto-fix and committed Theory tab browser test

- `autofix_musicxml_theory` now performs safe structural repairs in addition to `<transpose>` and `<accidental>` fixes: missing/invalid `<divisions>` repair, unmatched slur stop/start cleanup, and dangling `<tie>`/`<tied>` start/stop removal, all idempotent (`changed=False` and verbatim string return on second run) and verified with music21 and Verovio round-trips and through stateless `POST /api/theory-check`.
- Committed Playwright smoke script: **`scripts/test_theory_tab_browser.py`**. Run after `cd frontend && npm run build` with:
  ```bash
  python scripts/test_theory_tab_browser.py            # uses Python env that has playwright installed
  ```
  It spawns uvicorn from `.venv` on a free loopback port with isolated `SC_DATA_DIR` and `SC_FRONTEND_DIST`, seeds a piano score via API with a fixable key-fifths error (m.2), a fixable dangling tie (m.3 note), and an unfixable chord-symbol warning (m.4), then drives real Chromium through Re-check now, severity summary cards, category filter, Go to m.2/m.3 navigation, Auto-fix persistence, and Studio Undo restoration, asserting zero page and console errors.

---

## 17. Remaining follow-ups (outside the 0.7.0 pass)

- Verify auto-fixed and natively re-exported MusicXML in external desktop editors (MuseScore, Sibelius, Finale) on a desktop test machine.
- Consider an optional "re-check exported MusicXML before download" toggle on the Export bar using `check_musicxml_theory` on `GET /files/musicxml`.
- MIDI (`.mid`) import still uses the `music21` event-rebuild path (MIDI has no native multi-voice engraving/spelling semantics equivalent to MusicXML).

---

## 18. Playback-vs-recording and notation fidelity (2026-12-28 pass)

This pass answered a concrete listening complaint: *"when I compare the extracted music notation with the real music notation and press play, there are lots of differences."* The defects were not in pitch detection alone (raw detected-note onset F1 on the `eval` ground-truth set reached 0.818–1.000), but in how detected performances were turned into barlines, beat units, tempo marks, voices, MIDI, and playback seconds.

### 18.1 Primary theoretical principles revisited

1. **Beat unit and quarter-note BPM (Read ch. 9–10; Gould p. 42, "Time signatures").**
   - A time signature's denominator names the *written beat unit*, not always the conductor's pulse: in **compound meter** (`6/8`, `9/8`, `12/8`), the beat is a dotted quarter (`1.5` quarter notes), divided into three eighths; in **slow simple meter**, a tracker may lock onto half-note pulses (`2.0` quarter notes per pulse).
   - Therefore a single unqualified "BPM" is ambiguous. We enforce a strict convention: `BeatGrid.bpm`, `score_map["bpm"]`, `score_doc.tempo`, MusicXML `<metronome><beat-unit>quarter</beat-unit>` and MIDI `set_tempo` are **always quarter-note BPM**. The tracked pulse length is carried separately as `BeatGrid.beat_unit_q` (`1.0` quarter pulse, `1.5` dotted-quarter pulse, `0.5` eighth-note pulse, `2.0` half-note pulse), and `BeatMap` converts fractional tracked-beat position `b` to musical quarters by `q = b * beat_unit_q`.
   - `bar_starts` steps by `meter_quarters / beat_unit_q` tracked beats so barlines in compound meter fall every 2 dotted-quarter pulses (for `6/8` with `beat_unit_q=1.5`), never every 3 quarter-notes as if 3 quarter notes made a `6/8` bar.

2. **Anacrusis (pickup) vs. complete first bar (Gould p. 45; MusicXML 4.0 `<measure implicit="yes">`).**
   - In an **anacrusis**, the incomplete opening bar contains *only* the missing beats' complement, and the next barline is a true metric downbeat on the lattice `start_q + pickup_q = bar_grid + k*measure_len`. Gould's numbering convention: a pickup bar is not counted as bar 1 of the full-bar sequence (ScoreScribe stores internal sequential `index` starting at 1 and `number = 0` for pickup when serializing numbers; `score_doc` stores `pickup: true` with `length_q = pickup_q`).
   - **Crucial anti-false-pickup rule:** a note starting slightly *after* beat 1 (late entrance after silence, or tracker lag of 30–50 ms) belongs to a **full bar 1** with a rest/short initial gap, never a pickup. An automatic pickup is declared only when the first attack's position `pos` inside the bar lattice satisfies `pos >= measure_len / 2` (anacrusis length `pickup_q <= measure_len / 2`). Bar 1 is anchored to `downbeats[0]` mapped through `BeatMap` with exact quarter phase, and bar 1's `start_sec` is never allowed to be negative (below recording start). Internally `MeasureSpan.number` and `score_doc` measures use consistent sequential `1..N` indices with `is_pickup`/`pickup` flags; both MusicXML writers serialize a pickup bar as `<measure number="0" implicit="yes">` with bar 2 numbered `1` (`export.py` music21 path and `score_xml._measure_number` in the `score_doc` writer).

3. **Performance timing vs. notation timing (two separate layers).**
   - `note_events.json` stores *performance* times in seconds as detected in the recording. Notation (`score_map`, `score_doc`) stores *written* quarter positions `q_on`, durations `dur_q`, ties, rests and tuplets. Written durations should be musically idiomatic (e.g., eighth/quarter values, ties where notation rules require them), not raw millisecond offsets; playback of the *score* follows the written durations and ties, whereas playback of the *recording* follows audio time. Conflating these (or expecting score-MIDI note lengths to equal piano key-release times) is a category error — but **attack times of the score played at its tempo map must match the recording's attacks**.

4. **Voice integrity on a staff (Gould pp. 48–50).**
   - Two voices per staff are preferred, but three or more voices are standard when inner sustained parts overlap. Inside any single voice, notes and rests must tile the measure without overlaps or gaps and sum to exactly `length_q` (including pickup bars whose length is `pickup_q`).
   - **Never truncate a sustaining note to `q_off = next.q_on`** merely to cram it into 2 voices: truncation at the same onset produces zero-length pieces that vanish from expansion, break `attacks_per_event_ok` / `traceability_ok` invariants, and change the music. `_assign_voices` now opens an additional voice (supported by `score_doc` and per-`(staff, voice)` MusicXML `<voice>` numbering) and emits a single informative warning.

5. **Ties, slurs, and why chord symbols are not notes (Gould pp. 57–58, 219–221; MusicXML `<harmony>` vs `<note>`).**
   - A **tie** joins two notes of the same written pitch and staff position to form one sounding duration; enharmonic respelling mid-tie is forbidden. Playback and MIDI export must merge tie chains (`start` → `continue` → `stop`) into one note-on/note-off.
   - `<harmony>` chord symbols are *text/analysis annotations* above the staff. Exporting MIDI through `music21`'s `score.write("midi")` realized `ChordSymbol` objects as extra pitched chord tones spanning whole bars (e.g. phantom `[C3 E3 G3 B3]` notes lasting 4 beats). Both `export.write_score_midi` and the import fallback now export MIDI via `write_score_doc_midi(doc_from_score_map(score_map))` (mido-based), which serializes only real score notes with merged ties and per-measure `tempo_changes` — never chord-symbol realizations.

6. **The three clocks and why playback used to differ from the recording.**
   - Three distinct time coordinates exist in an audio-to-score system, and confusing any two of them causes audible and visible misalignment:
     1. **Audio/recording clock** `t_audio` (seconds): `0` = start of the audio file, *including lead-in silence* (e.g. `0.30 s` or `0.40 s` before the first note). This is the clock of `media.currentTime`, the waveform, and Original-audio playback.
     2. **Score quarter clock** `q` (quarters): `q = 0` at bar 1 beat 1 of `score_doc` (measure 1 `start_q` in `linear_measure_times` is `0.0`).
     3. **MIDI tick clock**: MIDI tick `0` = start of bar 1 of the score (`write_score_doc_midi` writes `tick(q)` from `play_q`, which starts at `0`).
   - The bridge between audio seconds and score quarters is a **piecewise-linear tempo map anchored at bar 1's audio offset**:
     `t_audio(q) = start_offset_sec + sum_{i} (q_{i+1} - q_i) * 60 / bpm_i` (for `q_i <= q < q_{i+1}`),
     and its inverse `q(t_audio)` for mapping detected onsets into quarters.
   - **What was wrong before:** `build_timeline` and `linear_measure_times` started `start_sec`/`play_sec` at `0.0` instead of bar 1's audio start, and used one global constant BPM (`grid.bpm`). As a result, Original playback used `t_audio`, Natural-synth playback and `score.mid` played at a different clock offset and speed, and `Transport.switchMode` (which copies `displayTime` directly between `media.currentTime` and `synthRef.seek(t)`) jumped by `start_offset_sec` plus accumulated tempo error. Bar loops, metronome clicks, note-click seeks, and score cursor highlights all inherited the mismatch.
   - **Fix:** `doc_from_score_map` writes `doc["source"]["timing"]["start_offset_sec"]` (preserved verbatim by `normalize_score_doc`) and derives sparse per-measure `tempo_changes` from `score_map.measures` `pulse_times`/`start_sec`/`end_sec` (emitting beat-0 of bar 1 and segments whose BPM differs from the active tempo by `> max(0.6 BPM, 0.8%)`). `linear_measure_times` and `build_timeline` start `start_sec`/`play_sec` at `_audio_start_offset(doc)`. Now `timeline.notes[].onset_sec`, `timeline.measures[].start_sec` and `score_map.measures[].start_sec` are all on the **recording's audio clock**, while `score.mid` tick 0 = bar 1 and its note onsets shifted by `start_offset_sec` equal `timeline` `onset_sec` to within milliseconds. Switching Original ↔ Natural mid-bar is now seamless.

7. **Beat-grid refinement principles (musical pulse vs. tracker phase).**
   - Librosa's dynamic-programming tracker estimates a periodic grid from spectral flux, which in real recordings can: (a) start on beat 2 or on half-phase beats *between* attacks before locking on; (b) drop the opening downbeat; (c) lock onto background noise (18 dB SNR) at a wrong pulse rate; or (d) track half-note or eighth-note pulses instead of quarter notes.
   - `refine_beats` (shared verbatim by desktop/server `analyze_timing` and hosted `web_backend/timing_web.py`, keeping bit-identical parity) corrects the grid *without* altering a single detected note event:
     - Clusters NoteEvent onsets (`dur >= 0.05 s`) into chord-aware attack clusters (35 ms merge window, capped weights) so chords don't dominate and octave-jittered attacks share one timestamp.
     - Snaps tracked beats within `0.15 * IBI` to those cluster centroids (2 rounds, merging points closer than `0.45 * IBI`) and fills interior gaps whose length is an integer number of missed beats (`k = round(gap/IBI) >= 2`, within `0.28 * IBI`).
     - Drops **off-grid leading beats** before a long onset-locked run when the first musical attack precedes them and the gap from the first attack to the locked run is an integer number of local beats (eliminates half-phase starts like `0.6037, 1.161` before a `1.7067` run in an 84→112 BPM drift recording).
     - **Attack-grid rescue:** if `< 60%` of tracked beats lie near note attacks yet the attacks themselves form a steady pulse (`CV < 12%` of cluster-to-cluster intervals, distinct from tracked IBI), rebuilds the grid from the attack clusters at their pulse period (recovers 80 BPM soft sustained notes under 18 dB noise where librosa tracked a noisy ~114 BPM grid).
     - **Walking-IBI backward extension:** extends backward toward the first attack cluster using a local inter-beat interval updated from the last accepted beat pair (`prev_ibi ← 0.35*prev_ibi + 0.65*step`), stopping within `0.35*IBI` of the first attack and never emitting negative times. Works on grids with as few as 2 tracked beats (3-beat grids previously returned unrefined). Without `>= 4` NoteEvent attack clusters, raw tracker beats are returned unchanged so synthetic click-track tests are never pulled off phase by spectral-flux decay minima.
     - **Triplet auto-detection** is conservative and consistent: enabled only for un-overridden dynamic beat grids with `>= 6` onset clusters and `>= 25%` of clusters within `0.04q` of `{1/6, 1/3, 2/3, 5/6}` and `< 0.55 ×` binary grid distance; the same `allow_triplets` flag is passed to note decomposition, small-gap absorption, and rest decomposition (`_rest_pieces` previously hardcoded `allow_triplets=True`, mixing binary notes with triplet rests).

### 18.2 Measured results (ground-truth fixtures)

Playback timeline and exported `score.mid` were evaluated against the ground-truth note list (`match_notes`, 50 ms onset tolerance). `score.mid` onsets are shifted by bar 1 `start_sec` because Standard MIDI files begin at bar 1 tick 0.

| Fixture | Before `timeline` F1 | After `timeline` F1 | Raw detection F1 | After `score.mid` F1 | MAE (s) | Bar 1 (`pickup`, `start_sec` vs true first onset) |
|---|---:|---:|---:|---:|---:|---|
| `eval_01_minuet_c` (96 BPM 4/4) | 0.156 | **0.958** | 0.958 | **0.958** (n=99 vs 118 before) | 0.0085 | full, 0.4005 vs 0.397 |
| `eval_02_waltz_g` (108 BPM 3/4) | 0.201 | **0.819** | 0.819 | **0.819** | 0.0059 | full, 0.3947 vs 0.397 |
| `eval_03_repeated_chords` | 0.250 | **0.938** | 1.000 | **0.938** | 0.0066 | full, 0.298 vs 0.300 |
| `eval_04_rubato_sustain` (variable) | 0.182 | **0.818** | 0.818 | **0.818** | 0.0057 | full, 0.4992 vs 0.500 |
| `eval_05_soft_noisy` (84 BPM) | 0.370 | **0.909** | 0.909 | **0.909** | 0.0025 | full, 0.4034 vs 0.400 |
| `eval_06_octaves` (100 BPM) | — | **0.889** | 0.889 | **0.889** | 0.0051 | full (false pickup removed), 0.3019 vs 0.300 |
| `dev_01_triad_chords` (half-note triads) | 0.000 | **1.000** | 1.000 | **1.000** | 0.0059 | full, 0.2941 vs 0.300 (`bu=2.0`, qBPM 100.2) |
| `dev_02_scale_96` | 0.000 | **1.000** | 1.000 | **1.000** | 0.0046 | full (false pickup removed), 0.3019 vs 0.300 |
| `dev_03_repeated_notes` | 0.214 | **1.000** | 1.000 | **1.000** | 0.0066 | full, 0.3019 vs 0.300 |
| `dev_04_soft_sustained_noisy` (80 BPM, 18 dB SNR) | 0.000 | **1.000** | 1.000 | **1.000** | 0.0058 | full, 0.3947 vs 0.400 (qBPM 79.5 vs 114.9 before) |
| `dev_05_tempo_drift` (84→112 BPM) | 0.000 | **0.960** | 0.960 | **0.960** | 0.0064 | full, 0.3019 vs 0.300 (was `start_sec = -0.511`) |
| `dev_06_octaves` (3 tracked beats) | 0.000 | **0.933** | 0.933 | **0.933** | 0.0048 | full (false pickup removed), 0.2961 vs 0.300 |

All 12 fixtures have `invariants.violations == []` and zero theory-check findings. Remaining differences from raw detection are musical notation quantization (e.g., written eighth/quarter note values vs. staccato key-release times — `offF1` differs where staccato durations exceed a strict offset tolerance — and `eval_03`'s synthetic fixture that hardcodes a switch from 0.5 s chord spacing to 0.33 s note spacing mid-piece). All 6 fixtures' `score.mid` timing now matches the app playback `timeline` exactly (identical F1, note count, offF1 and MAE).

### 18.3 Verification and parity

- Engine pytest: **260 passed** (includes 12 new regression tests in `engine/tests/test_timing_playback_fidelity.py`).
- Backend pytest: **53 passed**. MCP server pytest (`mcp/`): **9 passed**.
- Frontend: `vitest run` **59 passed**; `npm run build` (`tsc --noEmit` + worklet + Vite) clean.
- Hosted/local parity (`scripts/test_web_parity.py`, real HTTP calls to local FastAPI and the hosted-mode ASGI handler): **6/6 `eval_0*` audio fixtures bit-identical**, **8/8 `dev,indian` audio fixtures bit-identical**, **44/44 imported score files bit-identical**. (`eval_long_205s.wav` exceeds the intentional 4 MB hosted web upload limit and returns HTTP 413 by design.) `engine/tests/test_librosa_port.py` passes with exact `BeatGrid.to_dict()` equality when `events=None`.

