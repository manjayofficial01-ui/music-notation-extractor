from __future__ import annotations

import json

import pytest

from conftest import base_settings, constant_grid, make_event
from sc_engine import score_ops
from sc_engine.notation import build_score
from sc_engine.sargam import build_sargam
from sc_engine.score_doc import (
    ScoreDocError,
    expand_repeat_sequence,
    export_score_doc,
    infer_duration_notation,
    key_fifths,
    normalize_score_doc,
    score_map_from_doc,
    spell_midi,
    split_duration,
    validate_score_doc,
    write_score_doc_midi,
)
from sc_engine.score_xml import doc_to_musicxml


def timeline_of(doc, **kwargs):
    from sc_engine.score_doc import build_timeline

    return build_timeline(doc, **kwargs)


def _first_voice(doc, measure=1, staff=0, part=0):
    m = doc["parts"][part]["measures"][measure - 1]
    for v in m["voices"]:
        if v["staff"] == staff:
            return v
    raise AssertionError("voice not found")


def _pitched(doc, measure=1, staff=0, part=0):
    return [n for n in _first_voice(doc, measure, staff, part)["notes"] if not n.get("rest")]


def _demo_doc():
    doc = score_ops.template_doc("blank_piano", measures=2, title="Demo")
    doc = score_ops.apply_op(doc, {"op": "add_note", "measure": 1, "staff": 0, "onset_q": 0, "dur_q": 1, "pitch": 60})
    doc = score_ops.apply_op(doc, {"op": "add_note", "measure": 1, "staff": 0, "onset_q": 1, "dur_q": 1, "pitch": 64})
    doc = score_ops.apply_op(doc, {"op": "add_note", "measure": 1, "staff": 0, "onset_q": 1, "dur_q": 1, "pitch": 67, "chord": True})
    doc = score_ops.apply_op(doc, {"op": "add_note", "measure": 1, "staff": 0, "onset_q": 2, "dur_q": 2, "pitch": 72})
    doc = score_ops.apply_op(doc, {"op": "add_note", "measure": 1, "staff": 1, "onset_q": 0, "dur_q": 4, "pitch": 48})
    return doc


# ---------------------------------------------------------------------------
# Document model, durations, spelling
# ---------------------------------------------------------------------------

def test_duration_inference_and_split_cover_grid():
    assert infer_duration_notation(1.0) == ("quarter", 0, None)
    assert infer_duration_notation(1.5) == ("quarter", 1, None)
    assert infer_duration_notation(0.75) == ("eighth", 1, None)
    assert infer_duration_notation(1.75) == ("quarter", 2, None)
    assert infer_duration_notation(1.0 / 3.0) == ("eighth", 0, {"actual": 3, "normal": 2})
    assert infer_duration_notation(2.0 / 3.0) == ("quarter", 0, {"actual": 3, "normal": 2})
    for dur in (4.0, 3.0, 2.5, 1.25, 0.3125, 0.875):
        pieces = split_duration(dur)
        assert sum(pieces) == pytest.approx(dur, abs=1e-6)
        for piece in pieces:
            infer_duration_notation(piece)  # must be notatable
    # Explicit imported notation is respected when consistent.
    assert infer_duration_notation(1.0 / 3.0, {"type": "eighth", "dots": 0, "tuplet": {"actual": 3, "normal": 2}}) == (
        "eighth", 0, {"actual": 3, "normal": 2},
    )


def test_key_spelling_and_roundtrip():
    assert key_fifths("G major") == 1
    assert key_fifths("F major") == -1
    assert key_fifths("A minor") == 0
    assert key_fifths("D minor") == -1
    assert spell_midi(66, "G major") == "F#4"
    assert spell_midi(70, "F major") == "Bb4"
    assert spell_midi(61, "C major") == "C#4"
    assert spell_midi(61, "Db major") == "Db4"


def test_normalization_tiles_voices_and_groups_chords():
    doc = _demo_doc()
    validate_score_doc(doc)
    rh = _first_voice(doc, 1, 0)["notes"]
    assert [n["onset_q"] for n in rh] == [0.0, 1.0, 1.0, 2.0]
    assert all(n["dur_q"] > 0 for n in rh)
    total = sum(n["dur_q"] for n in rh if n["onset_q"] == 0.0)
    # Every voice tiles the measure exactly.
    for voice in doc["parts"][0]["measures"][0]["voices"]:
        events = {}
        for n in voice["notes"]:
            events.setdefault((n["onset_q"], n["dur_q"]), []).append(n)
        ordered = sorted(events.items(), key=lambda kv: kv[0][0])
        cursor = 0.0
        for (onset, dur), group in ordered:
            assert onset == pytest.approx(cursor)
            assert all(n["rest"] for n in group) or all(not n["rest"] for n in group)
            cursor = onset + dur
        assert cursor == pytest.approx(4.0)
    # Ids are unique and positive-length.
    ids = []
    for voice in doc["parts"][0]["measures"][0]["voices"]:
        ids.extend(n["id"] for n in voice["notes"])
    assert len(ids) == len(set(ids))


def test_normalization_splits_unnotatable_durations_into_tied_pieces():
    raw = score_ops.template_doc("blank_piano", measures=1)
    voice = _first_voice(raw, 1, 0)
    voice["notes"] = [{
        "id": "n-0001", "rest": False, "onset_q": 0.0, "dur_q": 1.25,
        "pitch": 60, "spelled": "C4", "accidental": None, "tie": None,
        "articulations": [], "lyric": "", "velocity": None, "source": "user",
        "source_event_id": None, "edited": True,
    }]
    clean = normalize_score_doc(raw)
    validate_score_doc(clean)
    notes = _first_voice(clean, 1, 0)["notes"]
    pitched = [n for n in notes if not n.get("rest")]
    assert [(n["onset_q"], n["dur_q"]) for n in pitched] == [(0.0, 1.0), (1.0, 0.25)]
    assert [n["tie"] for n in pitched] == ["start", "stop"]
    assert pitched[0]["id"] == "n-0001" and pitched[1]["id"] != pitched[0]["id"]


def test_validation_rejects_broken_contracts():
    doc = _demo_doc()
    broken = json.loads(json.dumps(doc))
    _first_voice(broken, 1, 0)["notes"][0]["dur_q"] = 0.5  # leaves a gap / overlap
    with pytest.raises(ScoreDocError):
        validate_score_doc(broken)
    # Normalization repairs gaps by writing rests, so the repaired doc is valid.
    validate_score_doc(normalize_score_doc(broken))
    broken2 = json.loads(json.dumps(doc))
    _first_voice(broken2, 1, 0)["notes"][0]["spelled"] = "D4"  # mismatch with pitch 60
    with pytest.raises(ScoreDocError):
        validate_score_doc(broken2)
    with pytest.raises(ScoreDocError):
        validate_score_doc({**doc, "schema_version": "0.0.0"})


def test_score_doc_limits():
    with pytest.raises(ScoreDocError):
        score_ops.template_doc("does-not-exist")
    doc = score_ops.template_doc("blank_piano")
    with pytest.raises(ScoreDocError):
        score_ops.apply_ops(doc, [{"op": "add_measures", "count": 999}])


# ---------------------------------------------------------------------------
# MusicXML
# ---------------------------------------------------------------------------

def test_musicxml_contains_structure_for_demo_doc(tmp_path):
    doc = _demo_doc()
    doc = score_ops.apply_op(doc, {"op": "toggle_articulation", "note_id": _pitched(doc)[0]["id"], "articulation": "staccato"})
    doc = score_ops.apply_op(doc, {"op": "add_dynamic", "measure": 1, "beat": 0, "mark": "mf"})
    doc = score_ops.apply_op(doc, {"op": "set_chord_symbol", "measure": 1, "beat": 0, "symbol": "Cmaj7"})
    doc = score_ops.apply_op(doc, {"op": "add_direction", "measure": 1, "beat": 0, "text": "Allegro"})
    ids = [n["id"] for n in _pitched(doc)]
    doc = score_ops.apply_op(doc, {"op": "add_slur", "from": ids[0], "to": ids[1]})
    xml = doc_to_musicxml(doc)
    assert "<score-partwise" in xml
    assert "<staves>2</staves>" in xml
    assert "<chord/>" in xml
    assert '<clef number="1"><sign>G</sign><line>2</line></clef>' in xml
    assert '<clef number="2"><sign>F</sign><line>4</line></clef>' in xml
    assert "<mf/>" in xml and "<harmony>" in xml and "<kind" in xml
    assert "<words>Allegro</words>" in xml
    assert '<slur type="start" number="1"/>' in xml and '<slur type="stop" number="1"/>' in xml
    assert "<staccato/>" in xml
    assert '<metronome><beat-unit>quarter</beat-unit><per-minute>90</per-minute></metronome>' in xml
    assert "<backup>" in xml
    assert "<bar-style>light-heavy</bar-style>" in xml

    path = tmp_path / "demo.musicxml"
    path.write_text(xml, encoding="utf-8")
    from music21 import converter

    score = converter.parse(str(path))
    parts = list(score.parts)
    assert len(parts) == 2
    for part in parts:
        for m in part.getElementsByClass("Measure"):
            assert float(m.duration.quarterLength) == pytest.approx(4.0, abs=1e-3)
    # music21 reads the chord and the pitch set.
    from music21 import chord as m21chord, harmony as m21harmony

    rh_notes = parts[0].flatten().notes
    chords = [n for n in rh_notes if isinstance(n, m21chord.Chord) and not isinstance(n, m21harmony.ChordSymbol)]
    assert chords and sorted(p.midi for p in chords[0].pitches) == [64, 67]


def test_musicxml_pickup_ties_tuplets_beams_and_repeats(tmp_path):
    doc = score_ops.template_doc("blank_piano", measures=2, title="Pickup & ties")
    doc = score_ops.apply_op(doc, {"op": "set_repeat", "measure": 2, "repeat_end": 2, "repeat_start": True})
    # Make measure 1 a pickup: rebuild with a short first measure via normalize.
    raw = json.loads(json.dumps(doc))
    raw["parts"][0]["measures"][0]["pickup"] = True
    raw["parts"][0]["measures"][0]["length_q"] = 1.0
    for voice in raw["parts"][0]["measures"][0]["voices"]:
        voice["notes"] = []
    doc = normalize_score_doc(raw)
    validate_score_doc(doc)
    doc = score_ops.apply_op(doc, {"op": "add_note", "measure": 1, "staff": 0, "onset_q": 0, "dur_q": 1, "pitch": 67, "tie": "start"})
    doc = score_ops.apply_op(doc, {"op": "add_note", "measure": 2, "staff": 0, "onset_q": 0, "dur_q": 1, "pitch": 67, "tie": "stop"})
    # Eighth-note run in measure 2 after the tied quarter.
    for i, pitch in enumerate([69, 71, 72, 74, 76, 77]):
        doc = score_ops.apply_op(doc, {"op": "add_note", "measure": 2, "staff": 0, "onset_q": 1 + i * 0.5, "dur_q": 0.5, "pitch": pitch})
    xml = doc_to_musicxml(doc)
    assert '<measure number="0" implicit="yes">' in xml
    assert '<measure number="1">' in xml
    assert '<repeat direction="backward" times="2"/>' in xml
    assert '<tie type="start"/>' in xml and '<tie type="stop"/>' in xml
    assert '<tied type="start"/>' in xml and '<tied type="stop"/>' in xml
    assert '<beam number="1">begin</beam>' in xml
    assert '<beam number="1">end</beam>' in xml

    path = tmp_path / "pickup.musicxml"
    path.write_text(xml, encoding="utf-8")
    from music21 import converter

    score = converter.parse(str(path))
    first_part = list(score.parts)[0]
    measures = list(first_part.getElementsByClass("Measure"))
    assert float(measures[0].duration.quarterLength) == pytest.approx(1.0, abs=1e-3)
    assert float(measures[1].duration.quarterLength) == pytest.approx(4.0, abs=1e-3)


def test_musicxml_triplet_gets_time_modification():
    doc = score_ops.template_doc("solo_melody", measures=1)
    for i, pitch in enumerate([60, 62, 64]):
        doc = score_ops.apply_op(doc, {"op": "add_note", "measure": 1, "staff": 0, "onset_q": i / 3.0, "dur_q": 1 / 3.0, "pitch": pitch})
    xml = doc_to_musicxml(doc)
    assert "<time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification>" in xml
    assert '<tuplet type="start" number="1"/>' in xml and '<tuplet type="stop" number="1"/>' in xml
    assert '<type>eighth</type>' in xml


def test_musicxml_multipart_choir_and_transposing_clef():
    doc = score_ops.template_doc("satb_choir")
    xml = doc_to_musicxml(doc)
    assert xml.count("<score-part ") == 4
    assert "<part-name>Soprano</part-name>" in xml
    assert "<clef-octave-change>-1</clef-octave-change>" in xml
    assert "<staves>" not in xml  # every part has a single staff
    from music21 import converter

    score = converter.parseData(xml)
    assert len(list(score.parts)) == 4


# ---------------------------------------------------------------------------
# Timeline, repeats, MIDI
# ---------------------------------------------------------------------------

def test_timeline_repeats_tempo_dynamics_and_articulations():
    doc = _demo_doc()
    doc = score_ops.apply_op(doc, {"op": "set_repeat", "measure": 1, "repeat_start": True, "repeat_end": 0})
    doc = score_ops.apply_op(doc, {"op": "set_repeat", "measure": 2, "repeat_end": 2})
    doc = score_ops.apply_op(doc, {"op": "add_dynamic", "measure": 1, "beat": 0, "mark": "pp"})
    first = _pitched(doc)[0]
    doc = score_ops.apply_op(doc, {"op": "toggle_articulation", "note_id": first["id"], "articulation": "staccato"})
    doc = score_ops.apply_op(doc, {"op": "set_tempo", "bpm": 120})
    tl = timeline_of(doc)
    # Two measures, first repeated once -> 4 measure entries in playback order.
    assert [(e["index"], e["pass"]) for e in tl["measures"]] == [(0, 0), (1, 0), (0, 1), (1, 1)]
    assert tl["bpm"] == 120.0
    assert tl["duration_sec"] == pytest.approx(8.0, abs=1e-3)  # 4 bars at 120 bpm in 4/4
    first_pass = [n for n in tl["notes"] if n["measure_index"] == 0 and n["pass"] == 0]
    assert len(first_pass) == 5  # 4 RH notes (chord counted per note) + 1 LH note
    c4 = next(n for n in first_pass if n["pitch"] == 60 and n["part"] == "P1")
    assert c4["velocity"] == 38  # pp dynamic overrides default
    assert c4["dur_sec"] == pytest.approx(0.25, abs=1e-3)  # staccato halves quarter at 120 bpm
    assert any(n["pass"] == 1 for n in tl["notes"])
    # Repeated occurrences get distinct playback ids.
    ids = [n["id"] for n in tl["notes"]]
    assert len(ids) == len(set(ids))


def test_timeline_merges_ties_and_tempo_change():
    doc = score_ops.template_doc("blank_piano", measures=2)
    doc = score_ops.apply_op(doc, {"op": "set_tempo", "bpm": 96})
    doc = score_ops.apply_op(doc, {"op": "add_note", "measure": 1, "staff": 0, "onset_q": 3, "dur_q": 1, "pitch": 60, "tie": "start"})
    doc = score_ops.apply_op(doc, {"op": "add_note", "measure": 2, "staff": 0, "onset_q": 0, "dur_q": 1, "pitch": 60, "tie": "stop"})
    doc = score_ops.apply_op(doc, {"op": "set_tempo", "measure": 2, "beat": 0, "bpm": 60})
    tl = timeline_of(doc, expand_repeats=False)
    tied = [n for n in tl["notes"] if n["pitch"] == 60]
    assert len(tied) == 1
    assert tied[0]["q_on"] == pytest.approx(3.0) and tied[0]["q_off"] == pytest.approx(5.0)
    # Bar 1 at 96 bpm (2.5 s) + bar 2 at 60 bpm (4 s)
    assert tl["duration_sec"] == pytest.approx(4 * 60 / 96 + 4 * 60 / 60, abs=1e-3)
    assert tl["measures"][1]["start_bpm"] == 60.0


def test_expand_repeat_sequence_nested_sections():
    measures = [
        {"repeat_start": True, "repeat_end": 0},
        {"repeat_start": False, "repeat_end": 2},
        {"repeat_start": False, "repeat_end": 0},
        {"repeat_start": True, "repeat_end": 3},
    ]
    seq = [idx for idx, _pass in expand_repeat_sequence(measures)]
    assert seq == [0, 1, 0, 1, 2, 3, 3, 3]


def test_midi_export_has_tempo_notes_and_tracks(tmp_path):
    import mido

    doc = _demo_doc()
    doc = score_ops.apply_op(doc, {"op": "set_tempo", "bpm": 120})
    path = tmp_path / "score.mid"
    write_score_doc_midi(doc, path)
    midi = mido.MidiFile(str(path))
    assert midi.type == 1
    assert len(midi.tracks) == 2  # conductor + piano
    tempo = [m for m in midi.tracks[0] if m.type == "set_tempo"]
    assert tempo and abs(mido.tempo2bpm(tempo[0].tempo) - 120.0) < 0.01
    note_ons = [m for m in midi.tracks[1] if m.type == "note_on" and m.velocity > 0]
    assert sorted(m.note for m in note_ons) == [48, 60, 64, 67, 72]


# ---------------------------------------------------------------------------
# Edit operations
# ---------------------------------------------------------------------------

def test_ops_add_chord_edit_pitch_accidental_duration_delete():
    doc = score_ops.template_doc("blank_piano", measures=1)
    doc = score_ops.apply_op(doc, {"op": "add_note", "measure": 1, "staff": 0, "onset_q": 0, "dur_q": 1, "pitch": 60})
    doc = score_ops.apply_op(doc, {"op": "add_note", "measure": 1, "staff": 0, "onset_q": 1, "dur_q": 1, "pitch": 64})
    doc = score_ops.apply_op(doc, {"op": "add_note", "measure": 1, "staff": 0, "onset_q": 1, "dur_q": 1, "pitch": 67, "chord": True})
    chord = [n for n in _pitched(doc) if n["onset_q"] == 1.0]
    assert len(chord) == 2
    e4 = next(n for n in chord if n["pitch"] == 64)

    doc = score_ops.apply_op(doc, {"op": "set_pitch", "note_id": e4["id"], "pitch": 65})
    e4 = next(n for n in _pitched(doc) if n["id"] == e4["id"])
    assert (e4["pitch"], e4["spelled"]) == (65, "F4")
    doc = score_ops.apply_op(doc, {"op": "set_accidental", "note_id": e4["id"], "accidental": "sharp"})
    e4 = next(n for n in _pitched(doc) if n["id"] == e4["id"])
    assert (e4["pitch"], e4["spelled"], e4["accidental"]) == (66, "F#4", "sharp")

    # Chord duration change moves both chord members; a 3-beat span starting on
    # beat 2 (q=1.0) crosses the 4/4 half-bar at q=2.0, so Gould's metric grouping
    # writes quarter tied to half (1.0 + 2.0 = 3.0) rather than an obscuring dotted half.
    doc = score_ops.apply_op(doc, {"op": "set_duration", "note_id": e4["id"], "dur_q": 3.0})
    events = [(n["onset_q"], n["dur_q"]) for n in _pitched(doc)]
    assert (0.0, 1.0) in events
    for p in (e4["pitch"], 67):
        chain = sorted(
            (n["onset_q"], n["dur_q"], n["tie"]) for n in _pitched(doc) if n["pitch"] == p
        )
        assert chain == [(1.0, 1.0, "start"), (2.0, 2.0, "stop")]
        assert abs(sum(d for _o, d, _t in chain) - 3.0) < 1e-6
    assert all(n.get("rest") for n in _first_voice(doc)["notes"] if n["onset_q"] >= 3.0)

    # Deleting one chord member keeps the other; deleting the last leaves a rest.
    f_sharp = next(n for n in _pitched(doc) if n["pitch"] == 66)
    doc = score_ops.apply_op(doc, {"op": "delete_note", "note_id": f_sharp["id"]})
    assert [n["pitch"] for n in _pitched(doc) if n["onset_q"] == 1.0] == [67]
    g4 = next(n for n in _pitched(doc) if n["pitch"] == 67)
    doc = score_ops.apply_op(doc, {"op": "delete_note", "note_id": g4["id"]})
    # The deleted G4 head's 1.0 slot becomes a rest; the untied stop-segment
    # survivor at q=2.0 is intentionally kept as its own note (see _clear_tie_counterparts).
    assert all(n.get("rest") for n in _first_voice(doc)["notes"] if n["onset_q"] == 1.0)


def test_ops_overwrite_splits_sustained_notes_with_ties():
    doc = score_ops.template_doc("blank_piano", measures=1)
    doc = score_ops.apply_op(doc, {"op": "add_note", "measure": 1, "staff": 0, "onset_q": 0, "dur_q": 4, "pitch": 60})
    doc = score_ops.apply_op(doc, {"op": "add_note", "measure": 1, "staff": 0, "onset_q": 1.5, "dur_q": 1, "pitch": 67})
    notes = [n for n in _first_voice(doc)["notes"] if not n.get("rest")]
    # G4 at q=1.5 ("and of 2") to q=2.5 crosses the half-bar beat at q=2.0,
    # so it is written eighth tied to eighth; C4 sustains cleanly around it.
    assert [(n["onset_q"], n["dur_q"], n["pitch"], n["tie"]) for n in notes] == [
        (0.0, 1.5, 60, None),
        (1.5, 0.5, 67, "start"),
        (2.0, 0.5, 67, "stop"),
        (2.5, 1.5, 60, None),
    ]
    # Now force a non-notatable remainder: insert at 0.3125? Use 0.75 -> before 0.75, after 2.25 splits.
    doc = score_ops.template_doc("blank_piano", measures=1)
    doc = score_ops.apply_op(doc, {"op": "add_note", "measure": 1, "staff": 0, "onset_q": 0, "dur_q": 4, "pitch": 60})
    doc = score_ops.apply_op(doc, {"op": "add_note", "measure": 1, "staff": 0, "onset_q": 0.75, "dur_q": 1, "pitch": 67})
    notes = [n for n in _first_voice(doc)["notes"] if not n.get("rest")]
    assert [(n["onset_q"], n["dur_q"], n["tie"]) for n in notes] == [
        (0.0, 0.75, None),
        (0.75, 0.25, "start"),
        (1.0, 0.75, "stop"),
        (1.75, 0.25, "start"),
        (2.0, 1.0, "continue"),
        (3.0, 0.75, "continue"),
        (3.75, 0.25, "stop"),
    ]
    # Every tie segment connects to a contiguous segment of identical pitch.
    for i, n in enumerate(notes):
        if n["tie"] in ("start", "continue"):
            nxt = notes[i + 1]
            assert nxt["pitch"] == n["pitch"] and abs(nxt["onset_q"] - (n["onset_q"] + n["dur_q"])) < 1e-6
            assert nxt["tie"] in ("stop", "continue")
        if n["tie"] in ("stop", "continue"):
            prv = notes[i - 1]
            assert prv["pitch"] == n["pitch"] and prv["tie"] in ("start", "continue")


def test_ops_set_chord_replaces_members():
    doc = _demo_doc()
    target = next(n for n in _pitched(doc) if n["onset_q"] == 1.0 and n["pitch"] == 64)
    doc = score_ops.apply_op(doc, {"op": "set_chord", "note_id": target["id"], "pitches": [60, 64, 67, 71]})
    chord = sorted(n["pitch"] for n in _pitched(doc) if n["onset_q"] == 1.0)
    assert chord == [60, 64, 67, 71]
    assert all(n["spelled"] for n in _pitched(doc))


def test_ops_marks_slurs_metadata_and_parts():
    doc = _demo_doc()
    doc = score_ops.apply_op(doc, {"op": "add_dynamic", "measure": 1, "beat": 2, "mark": "f"})
    doc = score_ops.apply_op(doc, {"op": "add_dynamic", "measure": 1, "beat": 2, "mark": "p"})  # replaces same beat
    dyns = doc["parts"][0]["measures"][0]["dynamics"]
    assert len(dyns) == 1 and dyns[0]["mark"] == "p"
    doc = score_ops.apply_op(doc, {"op": "add_direction", "measure": 1, "beat": 0, "text": "A", "style": "rehearsal"})
    doc = score_ops.apply_op(doc, {"op": "set_chord_symbol", "measure": 1, "beat": 0, "symbol": "Am7"})
    doc = score_ops.apply_op(doc, {"op": "set_chord_symbol", "measure": 1, "beat": 0, "symbol": ""})
    assert doc["parts"][0]["measures"][0]["chords"] == []
    ids = [n["id"] for n in _pitched(doc)]
    doc = score_ops.apply_op(doc, {"op": "add_slur", "from": ids[0], "to": ids[-1]})
    slur_id = doc["slurs"][0]["id"]
    with pytest.raises(ScoreDocError):
        score_ops.apply_op(doc, {"op": "add_slur", "from": ids[0], "to": ids[-1]})
    doc = score_ops.apply_op(doc, {"op": "remove_slur", "id": slur_id})
    assert doc["slurs"] == []
    doc = score_ops.apply_op(doc, {"op": "set_metadata", "title": "New title", "composer": "A. Composer"})
    assert doc["title"] == "New title" and doc["composer"] == "A. Composer"
    dyn_id = doc["parts"][0]["measures"][0]["dynamics"][0]["id"]
    doc = score_ops.apply_op(doc, {"op": "remove_mark", "id": dyn_id})
    assert doc["parts"][0]["measures"][0]["dynamics"] == []

    doc = score_ops.apply_op(doc, {"op": "add_part", "instrument": "cello"})
    assert len(doc["parts"]) == 2 and doc["parts"][1]["staves"][0]["clef"] == "bass"
    assert len(doc["parts"][1]["measures"]) == len(doc["parts"][0]["measures"])
    doc = score_ops.apply_op(doc, {"op": "set_part", "part": "P2", "patch": {"name": "Low strings", "volume": 0.6, "pan": -0.4, "muted": True}})
    assert doc["parts"][1]["name"] == "Low strings" and doc["parts"][1]["muted"] is True
    doc = score_ops.apply_op(doc, {"op": "set_staff_clef", "part": "P1", "staff": 0, "clef": "alto"})
    assert doc["parts"][0]["staves"][0]["clef"] == "alto"
    doc = score_ops.apply_op(doc, {"op": "remove_part", "part": "P2"})
    assert len(doc["parts"]) == 1


def test_ops_key_meter_tempo_transpose_measures():
    doc = score_ops.template_doc("practice_scales", measures=4)
    first_note = _pitched(doc)[0]
    assert first_note["spelled"] == "C4"
    doc = score_ops.apply_op(doc, {"op": "set_key", "key": "G major"})
    assert doc["key"] == "G major" and doc["parts"][0]["measures"][0]["fifths"] == 1
    assert _pitched(doc)[0]["spelled"] == "C4"  # pitch class 0 stays C in G major
    doc = score_ops.apply_op(doc, {"op": "transpose", "semitones": 2})
    assert _pitched(doc)[0]["pitch"] == 62 and _pitched(doc)[0]["spelled"] == "D4"

    doc = score_ops.apply_op(doc, {"op": "set_time_signature", "meter": "3/4"})
    assert all(m["length_q"] == 3.0 for m in doc["parts"][0]["measures"])
    validate_score_doc(doc)
    doc = score_ops.apply_op(doc, {"op": "set_time_signature", "meter": "4/4"})

    doc = score_ops.apply_op(doc, {"op": "set_tempo", "bpm": 110})
    assert doc["tempo"] == 110.0
    doc = score_ops.apply_op(doc, {"op": "set_tempo", "measure": 2, "beat": 2, "bpm": 72})
    assert doc["parts"][0]["measures"][1]["tempo_changes"] == [{"beat": 2.0, "bpm": 72.0}]

    count = len(doc["parts"][0]["measures"])
    doc = score_ops.apply_op(doc, {"op": "add_measures", "count": 2})
    assert len(doc["parts"][0]["measures"]) == count + 2
    doc = score_ops.apply_op(doc, {"op": "delete_measure", "measure": 2})
    assert len(doc["parts"][0]["measures"]) == count + 1
    assert [m["number"] for m in doc["parts"][0]["measures"]] == list(range(1, count + 2))


def test_ops_reject_bad_requests_without_mutating_original():
    doc = _demo_doc()
    snapshot = json.dumps(doc, sort_keys=True)
    cases = [
        {"op": "add_note", "measure": 1, "staff": 0, "onset_q": 3.5, "dur_q": 1, "pitch": 60},
        {"op": "add_note", "measure": 1, "staff": 0, "onset_q": 0, "dur_q": 1, "pitch": 200},
        {"op": "add_note", "measure": 1, "staff": 0, "onset_q": 0, "dur_q": 0.3125, "pitch": 60},
        {"op": "set_duration", "note_id": _pitched(doc)[0]["id"], "dur_q": 0.3125},
        {"op": "set_pitch", "note_id": "missing", "pitch": 60},
        {"op": "add_dynamic", "measure": 1, "beat": 0, "mark": "fff"},
        {"op": "set_chord_symbol", "measure": 1, "beat": 0, "symbol": "H13"},
        {"op": "set_key", "key": "H major"},
        {"op": "set_time_signature", "meter": "17/4"},
        {"op": "transpose", "semitones": 100},
        {"op": "remove_part", "part": "P1"},
        {"op": "delete_measure", "measure": 99},
        {"op": "unknown"},
    ]
    for bad in cases:
        with pytest.raises(ScoreDocError):
            score_ops.apply_op(doc, bad)
    assert json.dumps(doc, sort_keys=True) == snapshot
    with pytest.raises(ScoreDocError):
        score_ops.apply_ops(doc, [{"op": "set_metadata", "title": "ok"}, {"op": "add_note", "measure": 1, "onset_q": 0, "dur_q": 9, "pitch": 60}])


def test_apply_ops_batch_is_atomic_and_chains():
    doc = score_ops.template_doc("blank_piano", measures=1)
    ops = [
        {"op": "add_note", "measure": 1, "staff": 0, "onset_q": 0, "dur_q": 1, "pitch": 60},
        {"op": "add_note", "measure": 1, "staff": 0, "onset_q": 1, "dur_q": 1, "pitch": 64},
        {"op": "add_note", "measure": 1, "staff": 0, "onset_q": 2, "dur_q": 1, "pitch": 67},
        {"op": "add_note", "measure": 1, "staff": 0, "onset_q": 3, "dur_q": 1, "pitch": 72},
    ]
    out = score_ops.apply_ops(doc, ops)
    assert [n["pitch"] for n in _pitched(out)] == [60, 64, 67, 72]


# ---------------------------------------------------------------------------
# Conversion from detected scores, score_map bridge, Sargam, export bundle
# ---------------------------------------------------------------------------

def _detected_score_map():
    events = [make_event(f"e{i}", 60 + (i % 7) * 2, i * 0.5, 0.5) for i in range(16)]
    result = build_score(events, constant_grid(bpm=120.0), base_settings(), title="Detected Demo")
    return result.score_map


def test_doc_from_score_map_preserves_written_notes_and_source_ids():
    sm = _detected_score_map()
    doc = score_ops.doc_from_score_map(sm, source_kind="detected", job_id="job-1")
    validate_score_doc(doc)
    assert doc["title"] == "Detected Demo"
    assert doc["tempo"] == pytest.approx(120.0)
    assert doc["source"]["kind"] == "detected" and doc["source"]["job_id"] == "job-1"
    written = [n for m in doc["parts"][0]["measures"] for v in m["voices"] for n in v["notes"] if not n.get("rest")]
    assert len(written) == len(sm["written_notes"])
    sm_ids = {wn["id"] for wn in sm["written_notes"]}
    assert {n["id"] for n in written} == sm_ids
    assert all(n["source"] == "detected" for n in written if n.get("source_event_id"))
    assert any(n["source_event_id"] for n in written)
    # The bridge back to score_map keeps the same note ids and sargam still builds.
    sm2 = score_map_from_doc(doc)
    assert {wn["id"] for wn in sm2["written_notes"]} == sm_ids
    sargam = build_sargam(sm2)
    assert sargam["measures"]


def test_detected_notes_can_be_edited_directly():
    sm = _detected_score_map()
    doc = score_ops.doc_from_score_map(sm)
    first = next(n for m in doc["parts"][0]["measures"] for v in m["voices"] for n in v["notes"] if not n.get("rest"))
    doc = score_ops.apply_op(doc, {"op": "set_pitch", "note_id": first["id"], "pitch": first["pitch"] + 1})
    doc = score_ops.apply_op(doc, {"op": "delete_note", "note_id": first["id"]})
    after = [n for m in doc["parts"][0]["measures"] for v in m["voices"] for n in v["notes"] if not n.get("rest")]
    assert first["id"] not in {n["id"] for n in after}
    validate_score_doc(doc)
    sm2 = score_map_from_doc(doc)
    assert sm2["invariants"]["written_notes"] == len(after)


def test_export_score_doc_writes_all_artifacts(tmp_path):
    doc = _demo_doc()
    res = export_score_doc(doc, tmp_path, previous_score_map=None)
    for name in ("score_doc.json", "score.musicxml", "score_map.json", "score.mid", "score.pdf"):
        path = tmp_path / name
        assert path.exists() and path.stat().st_size > 0, name
    assert res["exports"]["musicxml"]["ok"]
    assert res["exports"]["score_midi"]["ok"]
    assert res["exports"]["pdf"]["ok"], res["exports"].get("pdf")
    assert (tmp_path / "score.pdf").read_bytes()[:5] == b"%PDF-"
    saved = json.loads((tmp_path / "score_doc.json").read_text(encoding="utf-8"))
    assert saved["kind"] == "score_doc" and saved["schema_version"] == "1.0.0"
    assert res["score_map"]["invariants"]["written_notes"] == len(_pitched(doc)) + len(_pitched(doc, 1, 1))


def test_templates_cover_catalogue_and_validate():
    templates = score_ops.list_templates()
    ids = [t["id"] for t in templates]
    assert {"blank_piano", "solo_melody", "piano_sketch", "satb_choir", "string_quartet", "rock_band", "indian_melody", "practice_scales"} <= set(ids)
    for t in templates:
        doc = score_ops.template_doc(t["id"])
        validate_score_doc(doc)
        assert doc["title"]
        xml = doc_to_musicxml(doc)
        assert "<score-partwise" in xml
    custom = score_ops.template_doc("piano_sketch", title="Mine", key="D major", meter="3/4", tempo=104, measures=2)
    assert custom["title"] == "Mine" and custom["key"] == "D major" and custom["tempo"] == 104.0
    assert all(m["meter"] == "3/4" and m["length_q"] == 3.0 for m in custom["parts"][0]["measures"])
    assert len(custom["parts"][0]["measures"]) == 2
    scale = score_ops.template_doc("practice_scales", key="G major")
    first = _pitched(scale)[0]
    assert first["spelled"] == "G4" and first["pitch"] == 67


def test_strict_validation_rejects_broken_documents_before_normalization():
    from sc_engine.score_doc import validate_score_doc_strict

    doc = score_ops.template_doc("practice_scales")
    validate_score_doc_strict(doc)  # normalized documents pass untouched

    gap = json.loads(json.dumps(doc))
    gap["parts"][0]["measures"][0]["voices"][0]["notes"][0]["dur_q"] = 0.5
    with pytest.raises(ScoreDocError, match="gap|voice length"):
        validate_score_doc_strict(gap)

    spelled = json.loads(json.dumps(doc))
    spelled["parts"][0]["measures"][0]["voices"][0]["notes"][0]["spelled"] = "D4"
    with pytest.raises(ScoreDocError, match="does not match MIDI pitch"):
        validate_score_doc_strict(spelled)

    duplicate = json.loads(json.dumps(doc))
    notes = duplicate["parts"][0]["measures"][0]["voices"][0]["notes"]
    notes[1]["id"] = notes[0]["id"]
    with pytest.raises(ScoreDocError, match="Duplicate id"):
        validate_score_doc_strict(duplicate)

    odd_duration = json.loads(json.dumps(doc))
    odd = odd_duration["parts"][0]["measures"][0]["voices"][0]["notes"]
    odd[0]["dur_q"] = 0.7
    odd[1]["onset_q"] = 0.7
    odd[1]["dur_q"] = 0.3
    with pytest.raises(ScoreDocError, match="cannot be notated|duration"):
        validate_score_doc_strict(odd_duration)

    wrong_schema = json.loads(json.dumps(doc))
    wrong_schema["schema_version"] = "0.0.1"
    with pytest.raises(ScoreDocError, match="schema_version"):
        validate_score_doc_strict(wrong_schema)

    # Optional collections may be omitted; defaults are filled by normalization.
    lean = {
        "parts": [
            {
                "id": "P1",
                "instrument": "piano",
                "staves": [{"id": "RH", "clef": "treble"}],
                "measures": [
                    {
                        "meter": "4/4",
                        "voices": [{"staff": 0, "voice": 1, "notes": [{"id": "r1", "rest": True, "onset_q": 0, "dur_q": 4}]}],
                    }
                ],
            }
        ]
    }
    validate_score_doc_strict(lean)
    validate_score_doc(normalize_score_doc(lean))


def test_remove_tempo_operation():
    doc = score_ops.template_doc("practice_scales", measures=4)
    doc = score_ops.apply_op(doc, {"op": "set_tempo", "bpm": 120, "measure": 2, "beat": 2})
    assert any(c["beat"] == 2.0 and c["bpm"] == 120 for c in doc["parts"][0]["measures"][1]["tempo_changes"])
    doc = score_ops.apply_op(doc, {"op": "remove_tempo", "measure": 2, "beat": 2})
    assert doc["parts"][0]["measures"][1]["tempo_changes"] == []
    with pytest.raises(ScoreDocError, match="No tempo change"):
        score_ops.apply_op(doc, {"op": "remove_tempo", "measure": 2, "beat": 2})


def test_normalization_keeps_rest_ids_stable():
    """Rest ids must survive normalization so responses, reloads and undo agree."""
    doc = score_ops.template_doc("practice_scales", measures=2)
    first = _pitched(doc)[0]
    deleted = score_ops.apply_op(doc, {"op": "delete_note", "note_id": first["id"]})
    rest = next(n for n in _first_voice(deleted)["notes"] if n["rest"])
    assert rest["id"].startswith("r-")

    def ids(d):
        return [n["id"] for p in d["parts"] for m in p["measures"] for v in m["voices"] for n in v["notes"]]

    assert ids(normalize_score_doc(deleted)) == ids(deleted)
    assert normalize_score_doc(deleted) == deleted
    # A reloaded document (normalized again) keeps the very same rest id.
    reloaded = normalize_score_doc(json.loads(json.dumps(deleted)))
    assert next(n for n in _first_voice(reloaded)["notes"] if n["rest"])["id"] == rest["id"]

    # Writing over the rest replaces it; the remaining rests still keep their ids.
    doc2 = score_ops.apply_op(deleted, {"op": "add_note", "measure": 1, "staff": 0, "onset_q": rest["onset_q"], "dur_q": rest["dur_q"], "pitch": 62})
    doc3 = score_ops.apply_op(doc2, {"op": "delete_note", "note_id": next(n for n in _first_voice(doc2)["notes"] if not n["rest"] and n["onset_q"] == rest["onset_q"])["id"]})
    new_rest = next(n for n in _first_voice(doc3)["notes"] if n["rest"] and n["onset_q"] == rest["onset_q"])
    assert normalize_score_doc(doc3) == doc3
    assert next(n for n in _first_voice(normalize_score_doc(doc3))["notes"] if n["onset_q"] == rest["onset_q"])["id"] == new_rest["id"]


# ---------------------------------------------------------------------------
# Report-driven pass: written vs sounding pitch and template contract
# ---------------------------------------------------------------------------

def _clarinet_doc():
    doc = score_ops.template_doc("solo_melody", measures=1)
    doc["parts"][0]["instrument"] = "clarinet"
    doc["parts"][0]["program"] = 71
    # Drop the explicit concert-pitch value so the instrument default applies.
    doc["parts"][0].pop("transpose", None)
    return normalize_score_doc(doc)


def test_transposing_instrument_sounds_at_written_pitch_minus_two():
    """A B-flat clarinet written C must sound B-flat (PDF §2)."""
    from sc_engine.score_doc import part_transposition, sounding_pitch

    doc = _clarinet_doc()
    assert doc["parts"][0]["transpose"] == -2
    assert part_transposition(doc["parts"][0]) == -2
    assert sounding_pitch(doc["parts"][0], 60) == 58

    doc = score_ops.apply_op(doc, {"op": "add_note", "measure": 1, "staff": 0, "onset_q": 0, "dur_q": 1, "pitch": 60})
    written = _pitched(doc)[0]
    assert written["pitch"] == 60
    timeline = timeline_of(doc)
    note = next(n for n in timeline["notes"] if written["id"] in n["note_ids"])
    assert note["pitch"] == 58
    assert note["written_pitch"] == 60
    assert note["transpose"] == -2
    # The score map still describes the written notation, not the sounding one.
    assert score_map_from_doc(doc)["written_notes"][0]["pitch"] == 60
    # MusicXML keeps written <pitch> and declares the chromatic offset.
    xml = doc_to_musicxml(doc)
    assert "<transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose>" in xml


def test_explicit_part_transpose_overrides_instrument_default():
    doc = _clarinet_doc()
    doc["parts"][0]["transpose"] = 0  # concert-pitch override
    doc = normalize_score_doc(doc)
    assert doc["parts"][0]["transpose"] == 0
    edited = score_ops.apply_op(doc, {"op": "add_note", "measure": 1, "staff": 0, "onset_q": 0, "dur_q": 1, "pitch": 60})
    assert timeline_of(edited)["notes"][0]["pitch"] == 60
    assert "<transpose>" not in doc_to_musicxml(edited)


def test_non_transposing_parts_keep_concert_pitch():
    """Do not regress the piano/detected-score default."""
    doc = score_ops.template_doc("piano_sketch", measures=1)
    assert doc["parts"][0]["transpose"] == 0
    timeline = timeline_of(doc)
    assert all(n["pitch"] == n["written_pitch"] for n in timeline["notes"])
    assert all(n["transpose"] == 0 for n in timeline["notes"])
    assert "<transpose>" not in doc_to_musicxml(doc)


def test_transpose_validation_bounds():
    doc = _clarinet_doc()
    doc["parts"][0]["transpose"] = 999
    assert normalize_score_doc(doc)["parts"][0]["transpose"] == 24
    bad = score_ops.template_doc("solo_melody", measures=1)
    bad["parts"][0]["transpose"] = "flat"
    with pytest.raises(ScoreDocError, match="transpose"):
        validate_score_doc(bad)


def test_template_contract_exposes_schema_challenge_and_layout_presets():
    templates = score_ops.list_templates()
    assert len(templates) == 10
    assert {'meter_study', 'lead_sheet'} <= {item['id'] for item in templates}
    for item in templates:
        assert item["schema_version"] == "1.0.0"
        assert "challenge" in item
        assert item["layout_presets"]["systems_per_view"] == 3
        assert item["layout_presets"]["page"] == "A4"
        assert item["layout_presets"]["editable"] is True
        assert [p["id"] for p in item["engraving_presets"]] == ["publication", "manuscript", "practice", "lead_sheet"]
    assert any(t["challenge"] for t in templates)
    doc = score_ops.template_doc("practice_scales", measures=2)
    assert doc["source"]["schema_version"] == "1.0.0"
    assert doc["source"]["challenge"]
    assert doc["source"]["challenge"] == next(t["challenge"] for t in templates if t["id"] == "practice_scales")




def test_set_part_instrument_updates_written_sounding_offset():
    doc = score_ops.template_doc("solo_melody", measures=1)
    part_id = doc["parts"][0]["id"]
    doc = score_ops.apply_op(doc, {"op": "set_part", "part": part_id, "patch": {"instrument": "clarinet"}})
    assert doc["parts"][0]["transpose"] == -2
    assert "<transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose>" in doc_to_musicxml(doc)
    back = score_ops.apply_op(doc, {"op": "set_part", "part": part_id, "patch": {"instrument": "flute"}})
    assert back["parts"][0]["transpose"] == 0
    explicit = score_ops.apply_op(doc, {"op": "set_part", "part": part_id, "patch": {"transpose": 3}})
    assert explicit["parts"][0]["transpose"] == 3
    with pytest.raises(ScoreDocError, match="transpose"):
        score_ops.apply_op(doc, {"op": "set_part", "part": part_id, "patch": {"transpose": 99}})
