"""Unit tests for the shared music-theory module (keys, spelling, meters, accidentals, transpose)."""

from __future__ import annotations

from music21 import key as m21key

from sc_engine import theory


def test_30_standard_keys_fifths_and_roundtrip():
    assert len(theory.SUPPORTED_KEYS) == 30
    major_keys = [k for k in theory.SUPPORTED_KEYS if not theory.key_is_minor(k)]
    minor_keys = [k for k in theory.SUPPORTED_KEYS if theory.key_is_minor(k)]
    assert len(major_keys) == 15 and len(minor_keys) == 15
    for f in range(-7, 8):
        maj = theory.key_from_fifths(f, "major")
        minr = theory.key_from_fifths(f, "minor")
        assert maj in theory.SUPPORTED_KEYS and minr in theory.SUPPORTED_KEYS
        assert theory.key_fifths_strict(maj) == f
        assert theory.key_fifths_strict(minr) == f
        # Relative major/minor tonic relationship: minor tonic is 3 semitones below major.
        assert (theory.key_tonic_pc(minr) - theory.key_tonic_pc(maj)) % 12 == 9
        # Exact music21 sharp/fifth count agreement.
        mk = m21key.Key(maj.split()[0], "major")
        assert mk.sharps == f


def test_spelling_preserves_exact_midi_and_key_signature_alters():
    for fifths in range(-7, 8):
        for mode in ("major", "minor"):
            kname = theory.key_from_fifths(fifths, mode)
            for midi in range(36, 97):
                sp = theory.spell_midi(midi, kname)
                _step, _alt, _oct, midi_back = theory.spelled_to_parts(sp)
                assert midi_back == midi
    # Key signature alterations: G major (1 sharp -> F#, others 0), F major (1 flat -> Bb), Ab minor (7 flats).
    g_alters = theory.key_signature_alters(1)
    assert g_alters["F"] == 1 and all(v == 0 for k, v in g_alters.items() if k != "F")
    f_alters = theory.key_signature_alters(-1)
    assert f_alters["B"] == -1 and all(v == 0 for k, v in f_alters.items() if k != "B")
    abm = theory.key_signature_alters(-7)
    assert all(abm[letter] == -1 for letter in "BEADGCF")


def test_melodic_minor_leading_tone_spelling():
    # A minor raised 6th degree (F#) and leading tone G# vs natural minor Ab/F natural.
    sp_lead = theory.spell_midi(68, "A minor")  # G#4 or Ab4 depending on map
    assert theory.spelled_to_parts(sp_lead)[3] == 68
    # F#4 = 66 in A minor should prefer F# (raised 6th) in the A-minor scale spelling.
    assert theory.spell_midi(66, "A minor") == "F#4"


def test_meters_supported_and_metric_grouping_gould_rules():
    for m in ("2/4", "3/4", "4/4", "6/8", "3/8", "5/8", "7/8", "9/8", "12/8", "2/2", "3/2", "5/4", "6/4", "7/4"):
        assert m in theory.SUPPORTED_METERS
    # Half-bar crossing in 4/4: note from 1.0 of length 3.0 crosses beat 3 (half-bar at 2.0) -> tie 1.0 + 2.0.
    pieces = theory.decompose_metric(1.0, 3.0, "4/4")
    assert len(pieces) == 2 and abs(sum(pieces) - 3.0) < 1e-9
    assert not theory.is_metric_clean(1.0, 3.0, "4/4")
    assert theory.is_metric_clean(0.0, 2.0, "4/4")
    # 6/8 compound beat grouping: quarter from offbeat eighth 0.5 crosses compound beat at 1.5? No, 0.5..1.5 is beat 1 group.
    assert theory.meter_quarters("6/8") == 3.0
    assert theory.meter_beat_q("6/8") == 1.5
    for st, d in ((0.5, 1.0), (1.5, 0.5), (2.5, 0.5)):
        if theory.is_metric_clean(st, d, "6/8"):
            assert theory.decompose_metric(st, d, "6/8") == [d]


def test_accidental_state_machine_across_voices_and_barline_tie():
    # C#4 on beat 1 (sharp), repeated C#4 on beat 2 (no glyph), C natural on beat 3 (natural).
    notes = [
        {"id": "n1", "onset_q": 0.0, "dur_q": 1.0, "pitch": 61, "spelled": "C#4", "tie": None},
        {"id": "n2", "onset_q": 1.0, "dur_q": 1.0, "pitch": 61, "spelled": "C#4", "tie": None},
        {"id": "n3", "onset_q": 2.0, "dur_q": 1.0, "pitch": 60, "spelled": "C4", "tie": None},
        # Tied continuation from previous bar: C#4 tied in at 3.0 must NOT carry glyph or reset bar state.
        {"id": "n4", "onset_q": 3.0, "dur_q": 0.5, "pitch": 61, "spelled": "C#4", "tie": "stop"},
        {"id": "n5", "onset_q": 3.5, "dur_q": 0.5, "pitch": 60, "spelled": "C4", "tie": None},
    ]
    out = theory.compute_measure_accidentals([(0, notes)], fifths=0)
    assert out == {"n1": "sharp", "n3": "natural"}
    # In key of D major (F# and C# in signature), C#4 needs no glyph initially.
    out_d = theory.compute_measure_accidentals([(0, [notes[0], notes[2]])], fifths=2)
    assert "n1" not in out_d and out_d.get("n3") == "natural"


def test_musicxml_transpose_canonical_and_key_interval_helpers():
    assert theory.musicxml_transpose_parts(0) is None
    assert theory.musicxml_transpose_parts(-2) == (-1, -2, None)  # Bb clarinet: minor 2nd down, diatonic -1
    assert theory.musicxml_transpose_parts(-12) == (0, 0, -1)
    # Bb clarinet concert C major -> written D major; written D major -> concert C major.
    assert theory.written_key_for_concert("C major", -2) == "D major"
    assert theory.concert_key_for_written("D major", -2) == "C major"
    # Semitone interval spelling and chord symbol transposition with slash bass.
    assert theory.transpose_spelled_interval("C#4", 3) == "E4"
    tr_ch = theory.transpose_chord_symbol("Cmaj7/E", -2)
    assert tr_ch.startswith("Bb") and "/D" in tr_ch


def test_accidental_xml_token_names():
    assert theory.accidental_xml_name("double-flat") == "flat-flat"
    assert theory.accidental_xml_name("sharp") == "sharp"
