"""Chord-symbol inference, override and MusicXML rendering tests."""

from __future__ import annotations

from pathlib import Path

from conftest import base_settings, constant_grid, make_event
from sc_engine.chords import chord_from_weights, parse_chord_symbol
from sc_engine.export import write_musicxml
from sc_engine.notation import build_score

# Six synthetic progressions (one chord per measure) used as the chord eval set.
PROGRESSIONS = [
    [("C", (60, 64, 67)), ("F", (53, 57, 60)), ("G", (55, 59, 62)), ("C", (60, 64, 67))],
    [("G", (55, 59, 62)), ("C", (60, 64, 67)), ("D7", (50, 54, 57, 60)), ("G", (55, 59, 62))],
    [("Am", (57, 60, 64)), ("Dm", (50, 53, 57)), ("E7", (52, 56, 59, 62)), ("Am", (57, 60, 64))],
    [("F", (53, 57, 60)), ("Bb", (46, 50, 53)), ("C7", (48, 52, 55, 58)), ("F", (53, 57, 60))],
    [("Dm", (50, 53, 57)), ("Gm", (55, 58, 62)), ("A7", (57, 61, 64, 67)), ("Dm", (50, 53, 57))],
    [("C", (60, 64, 67)), ("Am", (57, 60, 64)), ("F", (53, 57, 60)), ("G7", (55, 59, 62, 65))],
]


def _progression_events(progression):
    events = []
    for m, (_symbol, pitches) in enumerate(progression):
        for p in pitches:
            events.append(make_event(f"m{m + 1}-{p}", p, m * 4, 4))
    return events


def test_chord_template_matching_and_parsing():
    def match(pcs):
        w = [0.0] * 12
        for pc in pcs:
            w[pc] = 1.0
        return chord_from_weights(w)

    assert match((0, 4, 7))["symbol"] == "C"
    assert match((9, 0, 4))["symbol"] == "Am"
    assert match((7, 11, 2, 5))["symbol"] == "G7"
    assert match((2, 5, 9, 0))["symbol"] == "Dm7"
    assert match((6, 9, 0))["symbol"] == "F#dim"
    assert match((10, 2, 5))["symbol"] == "Bb"
    assert chord_from_weights([0.0] * 12) is None

    assert parse_chord_symbol("Am7")["symbol"] == "Am7"
    assert parse_chord_symbol("Bb")["m21_root"] == "B-"
    assert parse_chord_symbol("F#dim")["quality"] == "diminished"
    assert parse_chord_symbol("N.C.") is None
    assert parse_chord_symbol("Hmajor") is None


def test_chord_symbol_accuracy_on_six_progressions():
    correct = 0
    total = 0
    for progression in PROGRESSIONS:
        result = build_score(_progression_events(progression), constant_grid(), base_settings())
        assert result.valid, result.invariants["violations"]
        symbols = {c["measure"]: c["symbol"] for c in result.score_map["chord_symbols"]}
        for i, (expected, _pitches) in enumerate(progression, start=1):
            total += 1
            if symbols.get(i) == expected:
                correct += 1
    accuracy = correct / total
    assert total == 24
    assert accuracy >= 0.8, f"chord accuracy {accuracy:.2%} below 80%"


def test_single_pitch_measure_has_no_chord_and_ties_prefer_major():
    # One sounding pitch class (including octave doublings) is not enough evidence for a chord.
    assert chord_from_weights([1.0] + [0.0] * 11) is None
    assert chord_from_weights([0.0] * 9 + [3.0, 0.0, 0.0]) is None
    # Open fifth C+G: equal-scoring major/minor/sus templates; the first (major) must win.
    fifth = [0.0] * 12
    fifth[0] = 1.0
    fifth[7] = 1.0
    assert chord_from_weights(fifth)["symbol"] == "C"

    # A melody of one note per measure must not invent chord symbols.
    events = [make_event(f"m{i}", pitch, i * 4, 4) for i, pitch in enumerate((60, 69, 64, 67))]
    result = build_score(events, constant_grid(), base_settings())
    assert result.score_map["chord_symbols"] == []


def test_chord_override_and_disable(tmp_path):
    progression = PROGRESSIONS[0]
    events = _progression_events(progression)
    settings = base_settings(chord_overrides={"1": "Am", "2": "N.C."})
    result = build_score(events, constant_grid(), settings)
    symbols = {c["measure"]: c for c in result.score_map["chord_symbols"]}
    assert symbols[1]["symbol"] == "Am"
    assert symbols[1]["overridden"] is True
    assert 2 in symbols and symbols[2]["symbol"] == "F"  # N.C. override is ignored with a warning
    assert any("could not be parsed" in w for w in result.warnings)

    xml_path = tmp_path / "chords.musicxml"
    write_musicxml(result, xml_path)
    xml = xml_path.read_text(encoding="utf-8")
    assert "<harmony>" in xml
    # Standard MusicXML kind values (not abbreviations like "min"/"m7") so
    # other notation apps (OSMD, MuseScore) render the chord quality.
    assert "<kind>minor</kind>" in xml
    assert "<kind>min</kind>" not in xml
    assert "<kind>m7</kind>" not in xml

    off = build_score(events, constant_grid(), base_settings(emit_chord_symbols=False))
    assert off.score_map["chord_symbols"] == []
    off_path = tmp_path / "no-chords.musicxml"
    write_musicxml(off, off_path)
    assert "<harmony>" not in off_path.read_text(encoding="utf-8")
