from __future__ import annotations

import pytest

from sc_engine.sargam import (
    SargamError,
    THAATS,
    build_sargam,
    estimate_thaat,
    key_to_tonic_pc,
    midi_to_swara,
    normalize_tonic,
    sargam_options,
    sargam_to_text,
    tonic_pc,
)


def _score_map(notes, *, key="C major", meter="4/4"):
    measures = sorted({n["measure"] for n in notes}) or [1]
    return {
        "title": "Test Sargam",
        "key": key,
        "meter": meter,
        "measures": [
            {
                "number": m,
                "meter": meter,
                "is_pickup": False,
                "start_sec": float((m - 1) * 2),
                "end_sec": float(m * 2),
            }
            for m in measures
        ],
        "written_notes": notes,
    }


def _wn(pitch, *, measure=1, offset=0.0, q_len=1.0, staff="RH", voice=1, tie=None, spelled=None):
    return {
        "id": f"wn-{pitch}-{measure}-{offset}",
        "measure": measure,
        "staff": staff,
        "voice": voice,
        "pitch": pitch,
        "spelled": spelled or "",
        "q_on": offset,
        "q_len": q_len,
        "offset_in_measure_q": offset,
        "source_event_id": f"ev-{pitch}",
        "tie": tie,
        "edited": False,
    }


def test_twelve_swarasthanas_relative_to_sa():
    expected = [
        ("Sa", "shuddha", 0, "Sa"),
        ("Re", "komal", 0, "re"),
        ("Re", "shuddha", 0, "Re"),
        ("Ga", "komal", 0, "ga"),
        ("Ga", "shuddha", 0, "Ga"),
        ("Ma", "shuddha", 0, "Ma"),
        ("Ma", "tivra", 0, "Ma^"),
        ("Pa", "shuddha", 0, "Pa"),
        ("Dha", "komal", 0, "dha"),
        ("Dha", "shuddha", 0, "Dha"),
        ("Ni", "komal", 0, "ni"),
        ("Ni", "shuddha", 0, "Ni"),
    ]
    for offset, (name, variant, register, text) in enumerate(expected):
        sw = midi_to_swara(60 + offset, 60)
        assert sw["swara"] == name
        assert sw["variant"] == variant
        assert sw["register"] == register
        assert sw["text"] == text
        assert sw["offset"] == offset


def test_octave_registers_and_movable_sa():
    # Sa = C4 (60). C5 is Tar Sa; C3 is Mandra Sa.
    tar = midi_to_swara(72, 60)
    assert (tar["swara"], tar["register"], tar["text"]) == ("Sa", 1, "Sa'")
    mandra = midi_to_swara(48, 60)
    assert (mandra["swara"], mandra["register"], mandra["text"]) == ("Sa", -1, "Sa,")
    # Same absolute pitches, Sa = D4 (62): C4 becomes komal Ni in Mandra,
    # D4 becomes Sa, and F#4 is shuddha Ga in Madhya.
    assert midi_to_swara(60, 62)["text"] == "ni,"
    assert midi_to_swara(62, 62)["text"] == "Sa"
    assert midi_to_swara(66, 62)["text"] == "Ga"
    assert midi_to_swara(68, 62)["text"] == "Ma^"


def test_build_sargam_from_score_map_and_text_export():
    # All notes fit Bilawal (C major): C, C, E, G, C octaves.
    sm = _score_map(
        [
            _wn(64, offset=0.0),  # Ga (E4) with Sa = C4
            _wn(67, offset=1.0),  # Pa (G4)
            _wn(72, offset=2.0, q_len=2.0),  # tar Sa (C5), 2 beats
            _wn(48, measure=2, offset=0.0),  # mandra Sa (C3)
            _wn(61, measure=2, offset=1.0),  # komal Re (C#4)
        ]
    )
    doc = build_sargam(sm)
    assert doc["sa"]["name"] == "C"
    assert doc["sa"]["midi"] == 60
    assert doc["sa"]["source"] == "key_estimate"
    # C# is outside Bilawal; the auto fit therefore prefers a thaat that contains it.
    assert doc["thaat"]["auto"] is True
    m1 = doc["measures"][0]
    cells = m1["rows"][0]["cells"]
    assert [c["swaras"][0]["text"] for c in cells] == ["Ga", "Pa", "Sa'"]
    assert cells[2]["beat_label"] == "2"

    # All-Bilawal melody: auto scale resolves to Bilawal.
    clean = build_sargam(_score_map([_wn(64, offset=0.0), _wn(67, offset=1.0), _wn(72, offset=2.0, q_len=2.0)]))
    assert clean["thaat"]["id"] == "bilawal" and clean["thaat"]["auto"] is True
    clean_text = sargam_to_text(clean)
    assert "Sa = C (C4)" in clean_text
    assert "Scale = Bilawal" in clean_text
    assert "M1: Ga(1) Pa(1) Sa'(2)" in clean_text

    # Manual Bilawal keeps outside notes visible and flags them.
    manual = build_sargam(sm, sa="C", thaat="bilawal")
    text = sargam_to_text(manual)
    assert "M2: Sa,(1) re(1)" in text
    m2_cells = manual["measures"][1]["rows"][0]["cells"]
    assert m2_cells[1]["swaras"][0]["outside_scale"] is True
    assert any("outside the selected scale" in w for w in manual["warnings"])


def test_manual_sa_and_scale_override_and_chromatic():
    sm = _score_map([_wn(62), _wn(66), _wn(68)])
    sm = _score_map([_wn(62, offset=0.0), _wn(66, offset=1.0), _wn(68, offset=2.0)])
    d = build_sargam(sm, sa="D", thaat="kalyan")
    assert d["sa"]["name"] == "D" and d["sa"]["source"] == "manual"
    assert d["thaat"]["id"] == "kalyan" and d["thaat"]["auto"] is False
    texts = [c["swaras"][0]["text"] for c in d["measures"][0]["rows"][0]["cells"]]
    assert texts == ["Sa", "Ga", "Ma^"]
    assert all(sw["outside_scale"] is False for c in d["measures"][0]["rows"][0]["cells"] for sw in c["swaras"])
    chrom = build_sargam(sm, sa="C", thaat="chromatic")
    assert chrom["thaat"]["id"] == "chromatic" and chrom["thaat"]["chromatic"] is True
    assert not any("outside" in w for w in chrom["warnings"])


def test_tie_continuation_and_chord_rows():
    sm = _score_map(
        [
            _wn(60, offset=0.0, q_len=2.0, tie="start"),
            _wn(64, offset=0.0, q_len=2.0, staff="LH", voice=1),
            _wn(60, measure=2, offset=0.0, q_len=1.0, tie="stop"),
            _wn(67, offset=2.0, q_len=1.0),  # second beat, shown as continuation across bar
        ]
    )
    doc = build_sargam(sm)
    # Measure 2 starts with a tied continuation, shown as a held dash.
    m2 = doc["measures"][1]
    first_cell = m2["rows"][0]["cells"][0]
    assert first_cell["continuation"] is True
    assert first_cell["swaras"] == []
    text = sargam_to_text(doc)
    assert "M2: -(1)" in text
    # Two rows produce staff labels in plain text.
    assert "M1 RH:" in text and "M1 LH:" in text


def test_aliases_estimates_and_errors():
    assert normalize_tonic("Db") == "C#"
    assert tonic_pc("Bb") == 10
    assert normalize_tonic("c#") == "C#"
    assert key_to_tonic_pc("F# minor") == 6
    assert key_to_tonic_pc("Bb major") == 10
    assert key_to_tonic_pc("H major") is None
    weights = [0.0] * 12
    weights[0] = 4  # Sa emphasis
    weights[2] = 2  # shuddha Re
    weights[4] = 2  # shuddha Ga
    weights[7] = 2  # Pa
    # Khamaj has komal Ni (10) instead of Ni (11); notes here fit Bilawal/Kalyan/Khamaj.
    assert estimate_thaat(weights, 0) in {t["id"] for t in THAATS}
    with pytest.raises(SargamError):
        build_sargam(_score_map([_wn(60)]), sa="H")
    with pytest.raises(SargamError):
        build_sargam(_score_map([_wn(60)]), thaat="not-a-scale")
    opts = sargam_options()
    assert len(opts["tonics"]) == 12
    assert any(t["id"] == "chromatic" for t in opts["thaats"])
    assert len([t for t in opts["thaats"] if not t["chromatic"]]) == 10
