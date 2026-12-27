# Music Notation Software Research Dossier

**Purpose.** Understand how the strongest notation writing, editing and playing
applications are built — their core engines, features, principles and templates —
and turn that into concrete, buildable decisions for ScoreScribe.

**Date:** 2026-12-18
**Status:** Evidence pass complete; decisions implemented in the "Studio" layer
(`engine/sc_engine/score_doc.py`, `score_xml.py`, `score_ops.py`, backend
`/api/jobs/{id}/score*`, frontend Studio).

**Evidence note.** Findings below come from official product documentation,
handbooks, public repositories and specifications. Vendor marketing claims are
marked as *documented*, not independently benchmarked. We did not license or
run Dorico, Sibelius or NotePerformer for this research; comparisons are
capability-level, not speed or output-quality benchmarks.

---

## 1. Executive summary

1. **Every serious notation app separates four layers**: a *semantic score
   model* (what the music is), an *operation layer* (how edits mutate the
   model), an *engraving/layout layer* (how it is drawn), and a *playback
   layer* (how it sounds). Apps that conflate these — including ScoreScribe's
   current `NoteEvent -> re-engrave` flow — cannot edit written notation
   directly.
2. **The semantic model is measure/voice based, not event-list based.**
   Dorico, MuseScore, Sibelius, MusicXML and LilyPond all model a score as
   parts → staves → measures → voices → notes/chords/rests with exact
   durations that tile each measure. That is the invariant that makes direct
   editing safe.
3. **Direct editing means operations on the written model**, not on detection
   output: enter/delete a notehead, change pitch/duration/accidental/tie,
   build chords, add rests, dynamics, lyrics, slurs, chord symbols, repeats,
   tempo/key/meter changes, and add/remove parts and measures.
4. **Engraving is automatic in modern apps.** Dorico's engraving processors,
   Sibelius Magnetic Layout, MuseScore's layout engine and LilyPond all
   auto-space, auto-beam, avoid collisions and keep parts consistent. We get
   most of this for free by exporting standards-compliant MusicXML to OSMD
   (screen) and Verovio (PDF), while owning spacing/beaming hints in the
   document.
5. **Playback is interpretation, not just pitch + time.** Dynamics, ties,
   articulations, tempo maps, repeats and per-part volume/pan/mute all shape
   the heard result. ScoreScribe can do a credible version in the browser
   synth from a timeline built from the score document.
6. **Standards are the interoperability strategy**: MusicXML 4.0 for exchange,
   SMuFL/Bravura for glyph semantics, MIDI for playback/DAW. We do not need a
   proprietary format to be taken seriously; we need a clean internal model
   and a correct MusicXML writer.
7. **Templates are starting documents, not separate engines.** A template is a
   pre-populated `score_doc` (instruments, staves, clefs, key/meter/tempo,
   rehearsal layout, empty measures, starter rhythm). One engine serves blank
   scores, templates, detected scores and imported files.

---

## 2. Application profiles

### 2.1 MuseScore Studio 4

- **Engine / stack:** open-source (GPL-3.0), C++ with Qt UI; its own score
  model and layout engine. Playback uses MuseSampler (Muse Sounds) for
  sampled instruments plus a built-in synth; soundfonts remain supported.
- **Core model:** `Score` → `Part` → `Staff` → `Measure` → `Chord`/`Rest`
  segments → `Note`s. Each segment holds a duration; chords hold multiple
  notes; ties, slurs, articulations, dynamics, spanners and text are separate
  score elements attached to measures/segments.
- **Editing model:** WYSIWYG with a "note input" mode.
  - `N` toggles note input; `1`–`7` choose duration (64th … whole);
    `A`–`G` type pitches; `Ctrl/Cmd + ↑/↓` moves octaves; `Shift + letter`
    adds a note to the current chord; `R` repeats the last duration;
    `T` ties; accidentals via `-`, `+`, `=` and toolbar; `0` rest.
  - Palettes (dynamics, articulations, lines, repeats, barlines, text,
    tempo) and a Properties panel edit the selected element.
  - Repeats/voltas, transposition, explode/implode, parts, layout breaks and
    page formatting live in dedicated dialogs.
- **Playback:** score following cursor, metronome, count-in, loop, tempo
  change, mixer (volume/pan/mute/solo per part), dynamics and articulation
  interpretation.
- **Exchange:** MusicXML (import/export), MIDI, MEI, MuseScore `.mscz`,
  SVG/PNG/PDF, audio export.
- **Lessons for ScoreScribe:** duration keys + letter keys + chord modifier is
  the fastest learnable note-entry scheme; a properties panel next to the
  score is more effective than a modal editor; palettes map 1:1 to a document
  element list.

### 2.2 Dorico 6 (Steinberg)

- **Engine / philosophy:** a ground-up semantic model with three first-class
  concepts: **Players**, **Flows** and **Layouts**. The same music can be laid
  out differently per layout; flows are separate movements/pieces in one
  project; players own instruments.
- **Modes:** Setup (players, instruments, layouts) → Write (note input and
  editing) → Engrave (graphic adjustments, spacing, casting off) → Play
  (playback, automation) → Print.
- **Automatic engraving:** dedicated engraving processors handle rhythmic
  spacing, collision avoidance, condensing, beaming, stem directions, ties and
  slur routing; the user can override locally. SMuFL/Bravura music font.
- **Note input:** computer keyboard (letters for pitch, numbers for duration),
  MIDI keyboard, step/real-time input, popovers for dynamics, tempo, playing
  techniques and holds.
- **Playback:** expressive playback driven by notation semantics (dynamics,
  articulations, slurs) and optional NotePerformer integration; per-player
  mixer and automation lanes.
- **Exchange:** MusicXML import/export, MIDI, audio, PDF, PNG/SVG.
- **Lessons for ScoreScribe:** separate "what the music is" (players/flows)
  from "how it is shown"; automatic engraving with local overrides beats
  manual positioning; popovers (single text field with smart parsing) are a
  compact UI for dynamics/tempo/technique entry.

### 2.3 Sibelius (Avid)

- **Engine:** long-lived proprietary score model; **Magnetic Layout** keeps
  symbols from colliding automatically; **Dynamic Parts** keep extracted
  parts in sync with the full score; **Review mode** enables tracked
  changes/annotations; **Inspector** edits properties of the selection.
- **Editing:** Keypad-based note entry (durations, accidentals, articulations,
  ties), step-time and Flexi-time input, plugins/ManuScript for automation.
- **Playback:** Avid audio engine with VST3 instruments, mixer, reverb;
  Espressivo interprets notation for phrasing.
- **Exchange:** MusicXML, MIDI, PDF, audio; cloud review/sharing.
- **Lessons for ScoreScribe:** the **Keypad** (one compact grid of duration ×
  accidental × articulation) is the best small-screen palette; Inspector-style
  "edit the selection" is exactly the right mental model for a side panel.

### 2.4 Flat.io and Noteflight (cloud/web editors)

- **Model:** browser-based WYSIWYG editors, real-time multi-user
  collaboration, version history, comments, class/education workflows.
- **Features:** templates and instrument galleries, score library, built-in
  playback with part mute/volume, metronome, loop, transposition, MusicXML and
  MIDI import/export, PDF/PNG/MP3 export, embed/share links, audio/backing
  tracks (Flat).
- **Lessons for ScoreScribe:** templates as first-class "new score" entry
  points; shareable playback; simple toolbar (notes/durations/articulations)
  with keyboard shortcuts; web-native rendering is good enough for daily use.

### 2.5 Soundslice

- **Focus:** notation *synced to recordings* for practice and learning.
- **Features:** upload audio or video and align it with notation, slow down
  without pitch change, loop a selection, focus on a part/hand, wait mode
  (playback pauses until you play the right note), visual keyboard, on-screen
  tab/notation, comments.
- **Lessons for ScoreScribe:** this is the closest analogue to ScoreScribe's
  audio-first workflow. Speed control without pitch change, A/B loop, count-in
  and part focus are already partly present in ScoreScribe's Transport; adding
  **follow-the-score playback from the edited document** and per-part mute is
  the natural next step.

### 2.6 LilyPond

- **Engine:** text input → lexer/parser → music/AST → engraving backends
  (PS/PDF/SVG, MIDI). Automatic engraving quality is its hallmark: spacing,
  collisions, beaming and page breaking are computed.
- **Lessons for ScoreScribe:** a clean intermediate representation plus
  deterministic layout rules produces professional output; text-based tests
  and golden files keep engraving stable. Our `score_doc` JSON is that
  intermediate representation.

### 2.7 StaffPad

- **Focus:** handwriting on tablets and audio/transcription-oriented
  workflows; converts ink or recorded performance into notation that can be
  edited and played back with sampled instruments.
- **Lessons for ScoreScribe:** audio-to-notation is only useful if the result
  is immediately editable as notation; transcription confidence should be
  visible, never a dead end.

### 2.8 NotePerformer (playback engine)

- **Focus:** a virtual instrument/playback engine that interprets notation
  (slurs, dynamics, articulations, phrasing) rather than playing raw MIDI
  velocities. Integrates with Dorico, Sibelius, Finale and MuseScore.
- **Lessons for ScoreScribe:** playback should read notation semantics. Our
  timeline applies dynamics, staccato/accent/marcato/fermata, ties and tempo
  maps; the browser synth maps instrument family to timbre.

### 2.9 Engines ScoreScribe already builds on

- **music21** — used for the detection path's initial engraving and MusicXML
  output; Python toolkit for symbolic music analysis.
- **OpenSheetMusicDisplay (OSMD)** — TypeScript MusicXML renderer used for the
  live sheet (SVG), with cursor, measure list and graphical voice entries.
- **Verovio** — MEI/MusicXML engraving toolkit used to render MusicXML to SVG
  pages for PDF export.
- **SMuFL / Bravura** — standard music font layout used by the renderers.

---

## 3. Core engines compared

| Concern | MuseScore 4 | Dorico 6 | Sibelius | Flat / Noteflight | LilyPond | ScoreScribe (target) |
|---|---|---|---|---|---|---|
| Semantic model | Score/Part/Staff/Measure/Chord/Note | Players/Flows/Layouts + semantic stream | Score/Staff/Bar/Note | Web score model | Music AST | `score_doc` (parts → staves → measures → voices → notes) |
| Direct notation edit | Yes, WYSIWYG + palettes | Yes, Write mode + popovers | Yes, Keypad + Inspector | Yes | Text source | Yes, inspector + note-input keys + palettes |
| Chord entry | `Shift+letter` in note input | Chords via note input | Keypad / MIDI | Yes | `<a c e>` | Chord stack on selected note; multi-note chord object |
| Auto engraving | Layout engine | Engraving processors | Magnetic Layout | Server/client layout | Automatic | Delegated to OSMD (screen) + Verovio (PDF) |
| Parts / multi-instrument | Yes | Yes (Players/Layouts) | Yes (Dynamic Parts) | Yes | Yes | Yes: 1–16 parts, 1–4 staves each, instrument catalogue |
| Dynamics / articulations | Palettes, properties | Popovers + properties | Keypad + Inspector | Toolbar | Text commands | Per-note articulations, per-measure dynamics with playback velocity |
| Lyrics | Lyrics line | Lyrics popover | Lyrics text | Yes | `\lyricmode` | Per-note lyric, MusicXML `<lyric>` |
| Slurs / ties | Lines palette, `T` tie | Smart slurs | Lines/keypad | Yes | `(` `)` `~` | Tie field per note; slur list on doc |
| Repeats | Repeats palette | Repeat bars/popovers | Repeat bars | Yes | `\repeat` | `repeat_start` / `repeat_end` per measure, expanded in playback |
| Chord symbols | Chord symbol popover | Chord symbol popover | Chord symbols | Yes | `\chordmode` | Per-measure chord list, rendered as `<harmony>` |
| Templates | New score wizard | Project templates | Manuscript templates | Template gallery | Templates | `/api/templates` + starter docs |
| Playback | MuseSampler + synth, mixer | Expressive, NotePerformer | Avid engine + VST3 | Built-in | MIDI | Browser synth from `build_timeline(score_doc)`, part mute/volume |
| Audio sync / practice | Some | Limited | Limited | Backing tracks | No | Existing Transport (speed, loop, count-in) + score playback |
| Exchange | MusicXML, MIDI, MEI | MusicXML, MIDI | MusicXML, MIDI | MusicXML, MIDI | MIDI | MusicXML 4.0, MIDI type 1, PDF, JSON |

---

## 4. Core principles distilled

1. **Semantic first, pixels second.** The document describes music, not
   coordinates. Rendering is a pure function of the document (plus layout
   choices). This is why editing, playback and export can all share one
   source of truth.
2. **Measures are the unit of truth.** Every voice must tile every measure
   exactly (notes + rests = measure length; no gaps, no overlaps). All edit
   operations preserve this invariant, and a validator rejects anything that
   breaks it.
3. **Durations are rational, not floating noise.** Use a fixed tick grid
   (`DIVISIONS = 48` per quarter): 64th = 3 ticks, dotted 32nd = 9, triplets
   = 16/8/4. Quantize every edit to the grid so notation inference is
   deterministic.
4. **Chords are simultaneous notes in one voice**, not a special object type:
   same onset, same duration, one voice. This matches MusicXML and makes
   transpose/delete/duration edits uniform.
5. **Selection is the command target.** Like Sibelius Inspector and MuseScore
   Properties, the user selects a note/chord/measure and edits its
   properties; commands never ask for note IDs in the abstract.
6. **Note input is a mode with a keypad.** Letters = pitch, `1`–`7` =
   duration, `Shift+letter` = add to chord, `R` = repeat duration, `T` = tie,
   `0` = rest, arrows = move selection. Escape exits.
7. **Interpretation belongs to playback.** Dynamics, articulations, ties,
   repeats and tempo changes are stored as notation semantics and interpreted
   when building the timeline/MIDI — never baked into note data.
8. **Spelling follows key.** MIDI pitch is the truth; display spelling
   (`F#` vs `Gb`) is derived from the key signature and can be overridden
   explicitly with an accidental.
9. **Templates are data.** A template is just a normalized score document;
   adding a template never requires engine code.
10. **Standards-compliant export.** If the MusicXML is correct, any other
    notation app can open our scores. Export is not a screenshot; it is a
    faithful serialization of the semantic model.
11. **Undo is cheap when edits are pure functions.** Keep an immutable
    document; each operation returns a new document; the client keeps an undo
    stack of documents.
12. **Honest provenance.** Detected notes keep `source_event_id`; user-added
    notes carry `source: "user"`. The user can always tell what the model
    heard from what they wrote.

---

## 5. Template taxonomy

| Template | Parts / staves | Defaults | Starter content |
|---|---|---|---|
| Blank piano (grand staff) | Piano, treble + bass | 4/4, C major, 90 BPM, 8 bars | Empty measures with rests |
| Solo melody (lead sheet) | 1 treble staff | 4/4, C major, 100 BPM, 8 bars | Empty measures + chord-symbol lane |
| Piano + melody sketch | Piano, 2 staves | 4/4, G major, 96 BPM, 4 bars | Simple RH melody / LH whole notes |
| SATB choir | Choir (or 4 voices on 2 staves) | 4/4, C major, 80 BPM, 4 bars | Whole-note chord per bar |
| String quartet | Violin, Viola, Cello (+ Violin II optional) | 4/4, D major, 92 BPM, 4 bars | Whole-note pad per part |
| Rock / pop band | Voice or lead, Electric guitar, Bass, Drums | 4/4, A minor, 110 BPM, 4 bars | Riff / root notes / backbeat |
| Indian melody (sargam) | 1 treble staff, voice/piano | 4/4, C major, 90 BPM, 8 bars | Empty staff; Sargam view maps from score |
| Practice / exercise | 1 treble staff | 4/4, C major, 72 BPM, 4 bars | Scale fragments and rhythm exercises |

Templates in ScoreScribe are generated by `score_ops.template_doc(template_id)`
and returned from `GET /api/templates`; `POST /api/jobs` with
`source=template&template_id=...` creates a finished, editable job without
running audio detection.

---

## 6. Standards notes (what the serializer must get right)

### MusicXML 4.0 (`score-partwise`)

- `<part-list>` with `<score-part id="P1">`, `<part-name>`,
  `<score-instrument>`, `<midi-instrument>` (1-based MIDI program).
- `<attributes>`: `<divisions>48</divisions>`, `<key><fifths>…</fifths>
  <mode>…</mode></key>`, `<time><beats>…</beats><beat-type>…</beat-type></time>`,
  `<staves>`, `<clef number="…"><sign>…</sign><line>…</line></clef>` (plus
  `<clef-octave-change>-1</clef-octave-change>` for treble-8vb).
- `<note>`: `<pitch><step><alter><octave></pitch>` or `<rest/>`,
  `<duration>` in divisions, `<voice>`, `<type>`, `<dot/>` × n,
  `<accidental>`, `<time-modification>` for tuplets, `<chord/>` for chord
  members, `<staff>`, `<tie>` (sound) and `<notations><tied/>` (visual),
  `<beam>` for eighth-and-shorter runs.
- `<backup>` between voices within a measure so every voice starts at the
  barline; `<forward>` is not needed when voices tile the measure.
- `<barline location="left|right">` with `<repeat direction="forward|backward"
  times="N"/>` and `<bar-style>heavy-light|light-heavy</bar-style>`.
- `<direction>` for tempo (`<metronome>` + `<sound tempo>`), dynamics
  (`<dynamics>` + `<sound dynamics>`), words and rehearsal marks, with
  `<offset>` when a mark falls between note onsets.
- `<harmony>` for chord symbols: `<root><root-step>…</root-step>
  <root-alter>…</root-alter></root><kind text="…">…</kind>`.
- `<lyric number="1"><syllabic>single</syllabic><text>…</text></lyric>`.
- Pickup measure: `<measure number="0" implicit="yes">`.

### SMuFL / Bravura

MusicXML is semantic: glyph choice is the renderer's job. We only need to
provide correct note types, dots, tuplets, articulations and accidentals;
OSMD and Verovio map them to Bravura glyphs.

### MIDI

Score MIDI is a quantized type-1 file on a 480 PPQ grid with conductor tempo
and time-signature meta events, one track per part, program change, CC7
volume, CC10 pan, note on/off from the timeline (repeats expanded, ties
merged, articulations/dynamics applied).

---

## 7. What ScoreScribe integrates (and what it deliberately does not)

**Integrated**

- Semantic editable `score_doc` layer (new `engine/sc_engine/score_doc.py`).
- MusicXML writer from `score_doc` (`score_xml.py`) — full 4.0 partwise.
- Operations + templates (`score_ops.py`): convert existing score maps,
  create blank/template scores, and atomic edit operations for notes, chords,
  rests, durations, accidentals, articulations, ties, lyrics, dynamics,
  directions, chord symbols, slurs, tempo/key/meter, repeats, measures,
  parts, transpose, undo snapshots.
- Backend endpoints: `GET/PUT /api/jobs/{id}/score`, `POST
  /api/jobs/{id}/score/ops`, `GET /api/templates`, `POST /api/jobs/from-template`.
- Existing detected jobs are upgraded transparently: `GET /score` derives a
  `score_doc` from the current `score_map`/`note_events` if `score_doc.json`
  is absent, so the user can edit **detected written notation** directly.
- Timeline playback from the score document (`build_timeline`) with repeats,
  dynamics, articulations, tempo map, per-part volume/mute; browser synth
  plays the edited score (Preview score mode).
- Studio UI: written-note selection on the sheet, inspector, note-input
  keypad, palette, chord/slur/repeat tools, templates gallery, undo/redo,
  and score-following playback.

**Verified state (2026-12-18, later pass)** — all of the above is implemented in the repository and was checked as follows (full log: `docs/product/VALIDATION.md` §15): engine **110 tests** (28 in `tests/test_score_doc.py`), backend **20 tests**, frontend build clean; Playwright smoke on a template-created score (`STUDIO SMOKE OK`) and on a re-imported score with detected provenance (`DETECTED + RESPONSIVE OK`). Notes from that pass: OSMD's `Pitch.halfTone` sits an octave below MIDI, so the sheet hit mapping adds 12; rest ids are kept stable across normalization passes; chord members are targeted through their individual `path.vf-notehead` (`vfnoteIndex`) because OSMD returns the shared VexFlow group. Not yet done: a committed browser test, auditioned audio, engraving/layout controls, drag-editing, multi-part MusicXML round-trip on import, and a rebuilt desktop installer containing the Studio.

## 7a. Engraving template layer (2026-12-19 research-book pass)

The supplied 89-page monograph (`The Intelligence of Music Notation`) reaches three conclusions that changed the ScoreScribe design: (1) a score has separate semantic, visual and performance representations (pp. 9–11); (2) professional layout — rhythmic spacing, collision avoidance, linked parts, transposition and page breaks — must work together (pp. 38–40, 83); (3) templates encode instrumentation, engraving rules, sounds and page layouts, and those concerns should be separable (pp. 44–45). Its competitor matrix is explicitly an editorial assessment, not a measured benchmark, so rival capabilities were recorded as `documented only` in [`gap-analysis-2026-12-19.md`](../../gap-analysis-2026-12-19.md).

Implemented consequences:

- `engine/sc_engine/engraving.py` defines a bounded `engraving_style` (page size/orientation, four margins, staff height, staff/system spacing, bars per system, visibility flags) with four presets: `publication`, `manuscript`, `practice`, `lead_sheet`. Invalid values are clamped, never fatal.
- `score_doc` carries the style as a document field, so it survives normalization, saves, ops and reloads. The `set_engraving_style` op is atomic and never changes musical content.
- `score_xml.py` emits MusicXML `<defaults>` (scaling, page layout, system and staff layout), `<credit>` header words and `<print new-system="yes">` breaks. `export.py` maps the same style to Verovio page options and PDF page size.
- A page-accurate **Engraved** view calls `GET /api/jobs/{id}/engraved` and renders the exact SVG pages that feed the PDF; the older three-system OSMD view remains the practice/entry surface. The Studio **Engrave** tab edits the template and shows preflight findings.
- `preflight_score_doc()` reports blocking errors separately from advisory warnings (missing credits, unnamed parts, out-of-key spelling without an accidental, dense systems, empty parts). It never silently rewrites an intentional notation choice.

Verified: engine 131 tests, backend 27 tests, frontend build clean. Not verified: a professional engraver's visual sign-off, an external-editor MusicXML round-trip of the styled page, a browser smoke of the new view, and WCAG 2.2 AA conformance.

**Deliberately not built**

- OMR (scanning printed sheet music) — out of scope; transcription is audio
  based.
- A full engraving engine (manual staff spacing, collision overrides) —
  delegated to OSMD/Verovio.
- Multi-GB commercial sample libraries and virtual-instrument scripting (Muse Sounds/NotePerformer-class) — replaced in 0.6.0 with SoundFont 2 sample playback (GeneralUser GS + custom `.sf2` banks) and notation-driven phrasing (§7b).
- Real-time collaboration / cloud accounts — local-first app.
- Proprietary binary format — JSON `score_doc` + MusicXML are the formats.

---

## 7b. Natural sample-based playback layer (2026-12-23 deployment pass)

Following Principle 7 ("interpretation belongs to playback") and the NotePerformer/Muse Sounds lesson that players read notation semantics rather than raw piano-roll pitches, 0.6.0 split score playback into three layers and replaced oscillator timbres with recorded samples:

1. **Score semantics (`build_timeline` in Python):** repeats, tempo map (explicit tempo marks, `rit.`/`accel.`/`a tempo` text directions, fermata holds that never overlap the next attack), dynamic marks plus text `cresc.`/`dim.` hairpin ramps, articulation duration/velocity factors (staccato, tenuto, marcato, accent), slur continuation flags, and metric `beat_strength` (4/4, 6/8 weighting). Score MIDI export mirrors this with per-part channels, CC7/CC10 and mute=0.
2. **Acoustic phrasing planner (`lib/performance.ts`):** deterministic per-note PRNG (position-independent across seeks) for micro timing/velocity humanization, chord roll with top melody placement, melody lead over accompaniment, legato slur overlap/softening, syncopated legato sustain pedal CC64 restricted to acoustic piano programs (0–5; excluded for harpsichord/clavinet/organ and when hairpin/breath harmony changes require a lift), stereo stage pan, and reverb/chorus levels.
3. **Sample engine (`spessasynth_core` inside custom AudioWorklet `score-scribe-sf2`):** full SoundFont 2 rendering with SF2 modulators (GeneralUser GS bundled; custom `.sf2` supported), effects, 180-voice cap and an explicit `(time, order, seq)` queue owned by our worklet (avoiding `spessasynth_lib` ghost-note queue retention on stop). Pause releases pedal and voices so natural release tails ring; seek/rate/stop applies a 14 ms fade and panic so scheduled future notes never sound at the new position. Offline WAV export runs the exact same `Sf2Engine` + `planPerformance` offline for export parity.

Evidence and limits: `gap-analysis-2026-12-23-deployment.md` and `docs/product/VALIDATION.md` §20. Measured: 287 presets loaded in Chromium AudioWorklet, live synthesis and zero ghost notes (`ghostPeak: 0`), 11 planner/Vitest cases including real SF2 offline WAV renders. Not measured: human listening quality and Muse Sounds/NotePerformer-style deep articulation modelling.

---

## 8. Sources

- MuseScore — https://musescore.org , handbook https://handbook.musescore.org ,
  source https://github.com/musescore/MuseScore
- Dorico — https://www.steinberg.net/dorico/ , documentation
  https://www.steinberg.help/dorico/v6/en/
- Sibelius — https://www.avid.com/sibelius
- Flat — https://flat.io ; Noteflight — https://www.noteflight.com
- Soundslice — https://www.soundslice.com
- LilyPond — https://lilypond.org/doc/v2.24/Documentation/notation/
- StaffPad — https://www.staffpad.net
- NotePerformer — https://www.wallanderinstruments.com/noteperformer/
- MusicXML 4.0 — https://www.w3.org/2021/06/musicxml40/
- SMuFL — https://www.smufl.org/ ; Bravura — https://github.com/steinbergmedia/bravura
- MIDI Association — https://midi.org/specifications
- OpenSheetMusicDisplay — https://opensheetmusicdisplay.org
- Verovio — https://www.verovio.org
- music21 — https://web.mit.edu/music21/
