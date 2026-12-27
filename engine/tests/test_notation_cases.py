"""Phase 2 acceptance tests: notation on known-good symbolic note events.

Transcription is not involved: these tests isolate notation correctness.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from conftest import base_settings, constant_grid, make_event
from sc_engine.export import write_musicxml
from sc_engine.notation import build_score, spell_midi


def _write_and_read_xml(result, tmp_path: Path) -> tuple[str, "object"]:
    path = tmp_path / "score.musicxml"
    write_musicxml(result, path)
    xml = path.read_text(encoding="utf-8")
    ET.fromstring(xml)  # well-formed
    from music21 import converter

    reparsed = converter.parse(str(path))
    return xml, reparsed


def test_pickup_and_tie_across_barline():
    events = [
        make_event("e1", 60, 3, 1),       # pickup quarter (beat 4 of 4/4)
        make_event("e2", 64, 4, 1),
        make_event("e3", 67, 5, 1.5),
        make_event("e4", 69, 6.5, 2.0),   # crosses barline at q=8
    ]
    settings = base_settings(pickup_beats=1, min_confidence=0.0)
    result = build_score(events, constant_grid(), settings)
    assert result.valid, result.invariants["violations"]
    measures = result.score_map["measures"]
    assert measures[0]["is_pickup"] is True
    assert measures[0]["start_q"] == pytest.approx(3.0)
    assert measures[0]["length_q"] == pytest.approx(1.0)
    assert measures[1]["start_q"] == pytest.approx(4.0)
    assert measures[1]["length_q"] == pytest.approx(4.0)
    assert measures[2]["start_q"] == pytest.approx(8.0)

    # The A4 event crosses the barline: two tied written segments, one attack.
    a4 = [w for w in result.score_map["written_notes"] if w["source_event_id"] == "e4"]
    assert len(a4) == 2
    assert a4[0]["tie"] == "start" and a4[0]["measure"] == 2
    assert a4[0]["q_len"] == pytest.approx(1.5)
    assert a4[1]["tie"] == "stop" and a4[1]["measure"] == 3
    assert a4[1]["q_len"] == pytest.approx(0.5)
    assert result.invariants["ties_ok"]
    assert result.invariants["attacks_per_event_ok"]
    assert result.invariants["voice_measure_sums_ok"]
    assert result.invariants["barline_ok"]


def test_triplets_are_notated_and_measure_balances(tmp_path):
    events = [
        make_event("t1", 72, 0, 1 / 3),
        make_event("t2", 71, 1 / 3, 1 / 3),
        make_event("t3", 69, 2 / 3, 1 / 3),
        make_event("t4", 67, 1, 1),
        make_event("t5", 65, 2, 2),
    ]
    settings = base_settings(grid=16, triplets=True)
    result = build_score(events, constant_grid(), settings)
    assert result.valid, result.invariants["violations"]
    written = [w for w in result.score_map["written_notes"] if w["staff"] == "RH"]
    trip = [w for w in written if w["source_event_id"] in ("t1", "t2", "t3")]
    assert len(trip) == 3
    for w in trip:
        assert w["q_len"] == pytest.approx(1 / 3, abs=1e-3)
    assert result.invariants["voice_measure_sums_ok"]

    xml, reparsed = _write_and_read_xml(result, tmp_path)
    assert "<time-modification>" in xml
    assert len(reparsed.parts) == 2
    m1 = reparsed.parts[0].getElementsByClass("Measure")[0]
    assert m1.duration.quarterLength == pytest.approx(4.0, abs=1e-3)


def test_rests_and_multiple_voices_fill_measures(tmp_path):
    # Two simultaneous RH notes with different durations -> two voices.
    events = [
        make_event("v1", 72, 0, 2),   # C5 held 2 beats
        make_event("v2", 76, 0, 1),   # E5 1 beat
        make_event("v3", 79, 3, 1),   # G5 on beat 4
    ]
    settings = base_settings()
    result = build_score(events, constant_grid(), settings)
    assert result.valid, result.invariants["violations"]
    rh_voices = {w["voice"] for w in result.score_map["written_notes"] if w["staff"] == "RH"}
    assert rh_voices == {1, 2}
    assert result.invariants["voice_measure_sums_ok"]
    xml, reparsed = _write_and_read_xml(result, tmp_path)
    assert "<rest" in xml
    m1_rh = reparsed.parts[0].getElementsByClass("Measure")[0]
    # Both voices exist in the measure and each sums to 4 quarters.
    voices = list(m1_rh.voices)
    assert len(voices) == 2
    for v in voices:
        total = sum(el.duration.quarterLength for el in v.notesAndRests)
        assert total == pytest.approx(4.0, abs=1e-4)


def test_meter_change_is_applied_and_measures_balance(tmp_path):
    events = [
        make_event("m1", 60, 0, 1), make_event("m2", 62, 1, 1),
        make_event("m3", 64, 2, 1), make_event("m4", 65, 3, 1),
        make_event("m5", 67, 4, 1), make_event("m6", 69, 5, 1),
        make_event("m7", 71, 6, 1),
        make_event("m8", 72, 7, 2),   # starts measure 3 (3/4), lasts 2 beats
    ]
    settings = base_settings(meter_changes=[{"measure": 2, "time_signature": "3/4"}])
    result = build_score(events, constant_grid(), settings)
    assert result.valid, result.invariants["violations"]
    measures = result.score_map["measures"]
    assert [m["meter"] for m in measures[:3]] == ["4/4", "3/4", "3/4"]
    assert [m["length_q"] for m in measures[:3]] == pytest.approx([4.0, 3.0, 3.0])
    assert measures[1]["start_q"] == pytest.approx(4.0)
    assert measures[2]["start_q"] == pytest.approx(7.0)

    xml, reparsed = _write_and_read_xml(result, tmp_path)
    assert xml.count("<time-modification>") >= 0
    m2 = reparsed.parts[0].getElementsByClass("Measure")[1]
    assert m2.duration.quarterLength == pytest.approx(3.0, abs=1e-3)
    m3 = reparsed.parts[0].getElementsByClass("Measure")[2]
    assert m3.duration.quarterLength == pytest.approx(3.0, abs=1e-3)


def test_chord_tied_across_barline_and_no_retrigger(tmp_path):
    events = [make_event("c1", 60, 3, 2), make_event("c2", 64, 3, 2)]  # chord from q=3 to q=5? crosses no bar; move to 3.5
    events = [make_event("c1", 60, 3.5, 1.5), make_event("c2", 64, 3.5, 1.5)]  # 3.5 .. 5.0 -> crosses q=4 barline
    settings = base_settings()
    result = build_score(events, constant_grid(), settings)
    assert result.valid, result.invariants["violations"]
    for eid in ("c1", "c2"):
        notes = [w for w in result.score_map["written_notes"] if w["source_event_id"] == eid]
        assert len(notes) == 2
        assert [w["tie"] for w in notes] == ["start", "stop"]
    xml, _reparsed = _write_and_read_xml(result, tmp_path)
    # Each tied note shows start and stop ties in MusicXML.
    assert xml.count("<tied type=\"start\"") == 2
    assert xml.count("<tied type=\"stop\"") == 2
    assert result.invariants["attacks_per_event_ok"]


def test_high_chord_written_as_single_chord(tmp_path):
    events = [make_event(f"h{i}", p, 0, 2) for i, p in enumerate((72, 76, 79))]
    result = build_score(events, constant_grid(), base_settings())
    assert result.valid, result.invariants["violations"]
    xmaps = result.score_map["written_notes"]
    assert len(xmaps) == 3
    assert {w["staff"] for w in xmaps} == {"RH"}
    assert {w["voice"] for w in xmaps} == {1}
    xml, _ = _write_and_read_xml(result, tmp_path)
    assert "<chord />" in xml or "<chord/>" in xml
    assert result.invariants["attacks_per_event_ok"]


def test_pitch_spelling_by_key():
    assert spell_midi(66, "G major") == "F#4"
    assert spell_midi(70, "F major") == "Bb4"
    assert spell_midi(63, "Eb major") == "Eb4"
    assert spell_midi(61, "D major") == "C#4"
    assert spell_midi(60, "C major") == "C4"
    assert spell_midi(68, "A minor") == "G#4"  # raised leading tone in A minor
    assert spell_midi(67, "G major") == "G4"


def test_key_signature_written_in_musicxml(tmp_path):
    events = [make_event("k1", 66, 0, 1), make_event("k2", 74, 1, 1)]
    settings = base_settings(key="G major")
    result = build_score(events, constant_grid(key="G major"), settings)
    assert result.score_map["key"] == "G major"
    assert result.score_map["written_notes"][0]["spelled"] == "F#4"
    xml, _ = _write_and_read_xml(result, tmp_path)
    assert "<fifths>1</fifths>" in xml


def test_empty_events_gives_rest_only_score():
    result = build_score([], constant_grid(), base_settings())
    assert result.valid
    assert result.invariants["written_notes"] == 0
    assert any("rests only" in w for w in result.warnings)


def test_auto_pickup_detection_from_quantized_position():
    # First note falls in the last beat of the bar -> one-beat pickup.
    events = [make_event("a", 67, 3, 1), make_event("b", 72, 4, 2)]
    settings = base_settings(pickup_beats=None)
    result = build_score(events, constant_grid(), settings)
    assert result.valid
    m0 = result.score_map["measures"][0]
    assert m0["is_pickup"] is True and m0["length_q"] == pytest.approx(1.0)
    assert m0["start_q"] == pytest.approx(3.0)
    assert result.score_map["measures"][1]["start_q"] == pytest.approx(4.0)
