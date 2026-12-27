"""Import-path regression tests: key signatures, 6/8 beat grid and tied notes."""

from __future__ import annotations

import csv
import json

import numpy as np
import soundfile as sf
from music21 import key, meter, note, stream, tempo, tie

from sc_engine.importing import import_score_file
from sc_engine.timing import analyze_timing


def _write(score, tmp_path, name):
    path = tmp_path / name
    score.write("musicxml", fp=str(path))
    return path


def _one_note_score(key_obj, ts="4/4"):
    score = stream.Score()
    part = stream.Part()
    measure = stream.Measure(number=1)
    measure.insert(0, meter.TimeSignature(ts))
    measure.insert(0, tempo.MetronomeMark(number=120))
    measure.insert(0, key_obj)
    measure.append(note.Note("C4", quarterLength=4))
    part.append(measure)
    score.append(part)
    return score


def test_import_preserves_all_standard_key_signatures(tmp_path):
    cases = [
        ("G-", "major", "Gb major"),  # Gb major (6 flats) must stay Gb major, not F# major
        ("D#", "minor", "D# minor"),  # D# minor (6 sharps) must stay D# minor
        ("C#", "major", "C# major"),  # C# major (7 sharps) must stay C# major
        ("A-", "minor", "Ab minor"),  # Ab minor (7 flats) must stay Ab minor
        ("C-", "major", "Cb major"),  # Cb major (-7) and A# minor (+7)
        ("A#", "minor", "A# minor"),
    ]
    for i, (tonic, mode, expected) in enumerate(cases):
        xml = _write(_one_note_score(key.Key(tonic, mode)), tmp_path, f"key{i}.musicxml")
        res = import_score_file(xml, tmp_path / f"out{i}", title="Key test")
        assert res["report"]["notation"]["key_used"] == expected, (tonic, mode)


def test_import_6_8_beat_grid_and_timing_csv(tmp_path):
    score = stream.Score()
    part = stream.Part()
    for mnum in (1, 2):
        m = stream.Measure(number=mnum)
        if mnum == 1:
            m.insert(0, meter.TimeSignature("6/8"))
            m.insert(0, tempo.MetronomeMark(number=120))
            m.insert(0, key.Key("C"))
        for i in range(6):
            m.append(note.Note("C4" if i % 2 == 0 else "D4", quarterLength=0.5))
        part.append(m)
    score.append(part)
    xml = _write(score, tmp_path, "six_eight.musicxml")
    out = tmp_path / "out68"
    import_score_file(xml, out, title="Six eight")

    grid = json.loads((out / "beat_grid.json").read_text(encoding="utf-8"))
    assert grid["meter"] == "6/8"
    # A 6/8 measure is 3 quarter-note beats in the notation layer (6 eighth notes).
    assert grid["downbeats"] == [0.0, 1.5]
    assert len(grid["beats"]) == 6  # beats strictly inside the two measures, no phantom end beat
    rows = list(csv.DictReader((out / "timing.csv").read_text(encoding="utf-8").splitlines()))
    assert [(r["measure"], r["beat_in_measure"], r["is_downbeat"]) for r in rows] == [
        ("1", "1", "true"), ("1", "2", "false"), ("1", "3", "false"),
        ("2", "1", "true"), ("2", "2", "false"), ("2", "3", "false"),
    ]
    score_map = json.loads((out / "score_map.json").read_text(encoding="utf-8"))
    assert [m["number"] for m in score_map["measures"]] == [1, 2]
    assert score_map["invariants"]["violations"] == []


def test_import_merges_tied_notes_into_one_event(tmp_path):
    score = stream.Score()
    part = stream.Part()
    m1 = stream.Measure(number=1)
    m1.insert(0, meter.TimeSignature("4/4"))
    m1.insert(0, tempo.MetronomeMark(number=120))
    m1.insert(0, key.Key("C"))
    first = note.Note("C4", quarterLength=4)
    first.tie = tie.Tie("start")
    m1.append(first)
    m2 = stream.Measure(number=2)
    second = note.Note("C4", quarterLength=2)
    second.tie = tie.Tie("stop")
    m2.append(second)
    m2.append(note.Note("D4", quarterLength=2))
    part.append(m1)
    part.append(m2)
    score.append(part)
    xml = _write(score, tmp_path, "tied.musicxml")
    out = tmp_path / "outtie"
    import_score_file(xml, out, title="Tied")

    events = json.loads((out / "note_events.json").read_text(encoding="utf-8"))["events"]
    assert len(events) == 2, [(e["pitch"], e["onset"], e["offset"]) for e in events]
    c4 = next(e for e in events if e["pitch"] == 60)
    assert c4["onset"] == 0.0 and c4["offset"] == 3.0  # whole tied to half = 6 quarters at 120 BPM
    score_map = json.loads((out / "score_map.json").read_text(encoding="utf-8"))
    tied = [w for w in score_map["written_notes"] if w["pitch"] == 60]
    assert [(w["measure"], w["q_on"], w["q_len"], w["tie"]) for w in tied] == [
        (1, 0.0, 4.0, "start"),
        (2, 4.0, 2.0, "stop"),
    ]
    assert score_map["invariants"]["violations"] == []


def test_import_settings_overrides_drive_beat_grid(tmp_path):
    from sc_engine.schema import ScoreSettings

    xml = _write(_one_note_score(key.Key("C"), ts="4/4"), tmp_path, "override.musicxml")
    settings = ScoreSettings.from_dict({"time_signature": "6/8", "key": "D major", "tempo_bpm": 60.0})
    out = tmp_path / "outoverride"
    res = import_score_file(xml, out, settings=settings, title="Override")
    grid = json.loads((out / "beat_grid.json").read_text(encoding="utf-8"))
    assert grid["meter"] == "6/8"
    assert grid["key"] == "D major"
    assert grid["bpm"] == 60.0
    assert grid["downbeats"] == [0.0, 3.0]
    assert len(grid["beats"]) == 4  # four quarter notes at 60 BPM
    assert res["report"]["timing"]["meter"] == "6/8"
    assert res["report"]["timing"]["key"] == "D major"
    assert res["report"]["notation"]["key_used"] == "D major"


def test_import_merges_same_pitch_ties_separately_per_voice(tmp_path):
    score = stream.Score()
    part = stream.Part()
    m1 = stream.Measure(number=1)
    m1.insert(0, meter.TimeSignature("4/4"))
    m1.insert(0, tempo.MetronomeMark(number=120))
    m1.insert(0, key.Key("C"))
    v1 = stream.Voice(id="1")
    v2 = stream.Voice(id="2")
    a1 = note.Note("C4", quarterLength=4)
    a1.tie = tie.Tie("start")
    a2 = note.Note("C4", quarterLength=4)
    a2.tie = tie.Tie("start")
    v1.append(a1)
    v2.append(a2)
    m1.insert(0, v1)
    m1.insert(0, v2)
    m2 = stream.Measure(number=2)
    b1 = note.Note("C4", quarterLength=2)
    b1.tie = tie.Tie("stop")
    b2 = note.Note("C4", quarterLength=4)
    b2.tie = tie.Tie("stop")
    v1b = stream.Voice(id="1")
    v2b = stream.Voice(id="2")
    v1b.append(b1)
    v1b.append(note.Rest(quarterLength=2))
    v2b.append(b2)
    m2.insert(0, v1b)
    m2.insert(0, v2b)
    part.append(m1)
    part.append(m2)
    score.append(part)
    xml = _write(score, tmp_path, "two_voice_ties.musicxml")
    out = tmp_path / "outvoices"
    import_score_file(xml, out, title="Two voice ties")

    events = json.loads((out / "note_events.json").read_text(encoding="utf-8"))["events"]
    c4 = sorted((e["onset"], e["offset"]) for e in events if e["pitch"] == 60)
    assert c4 == [(0.0, 3.0), (0.0, 4.0)], c4
    score_map = json.loads((out / "score_map.json").read_text(encoding="utf-8"))
    assert score_map["invariants"]["violations"] == []


def test_import_honours_tempo_change(tmp_path):
    score = stream.Score()
    part = stream.Part()
    m1 = stream.Measure(number=1)
    m1.insert(0, meter.TimeSignature("4/4"))
    m1.insert(0, tempo.MetronomeMark(number=120))
    m1.insert(0, key.Key("C"))
    for p in ("C4", "D4", "E4", "F4"):
        m1.append(note.Note(p, quarterLength=1))
    m2 = stream.Measure(number=2)
    m2.insert(0, tempo.MetronomeMark(number=60))
    for p in ("G4", "A4", "B4", "C5"):
        m2.append(note.Note(p, quarterLength=1))
    part.append(m1)
    part.append(m2)
    score.append(part)
    xml = _write(score, tmp_path, "tempo_change.musicxml")
    out = tmp_path / "outtempo"
    import_score_file(xml, out, title="Tempo change")

    grid = json.loads((out / "beat_grid.json").read_text(encoding="utf-8"))
    assert grid["bpm"] == 120.0
    assert grid["tempo_stability"] == "variable"
    assert grid["beats"] == [0.0, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 5.0]
    assert grid["downbeats"] == [0.0, 2.0]
    events = json.loads((out / "note_events.json").read_text(encoding="utf-8"))["events"]
    g4 = next(e for e in events if e["pitch"] == 67)
    assert (g4["onset"], g4["offset"]) == (2.0, 3.0)
    score_map = json.loads((out / "score_map.json").read_text(encoding="utf-8"))
    assert [m["number"] for m in score_map["measures"]] == [1, 2]
    assert [round(m["start_sec"], 3) for m in score_map["measures"]] == [0.0, 2.0]
    assert [round(m["end_sec"], 3) for m in score_map["measures"]] == [2.0, 6.0]
    written_g4 = next(w for w in score_map["written_notes"] if w["pitch"] == 67)
    assert written_g4["measure"] == 2 and written_g4["offset_in_measure_q"] == 0.0
    assert score_map["invariants"]["violations"] == []
    rows = list(csv.DictReader((out / "timing.csv").read_text(encoding="utf-8").splitlines()))
    assert [(r["measure"], r["beat_in_measure"], r["time_sec"]) for r in rows] == [
        ("1", "1", "0.0"), ("1", "2", "0.5"), ("1", "3", "1.0"), ("1", "4", "1.5"),
        ("2", "1", "2.0"), ("2", "2", "3.0"), ("2", "3", "4.0"), ("2", "4", "5.0"),
    ]


def test_import_honours_meter_change_and_user_override(tmp_path):
    score = stream.Score()
    part = stream.Part()
    m1 = stream.Measure(number=1)
    m1.insert(0, meter.TimeSignature("4/4"))
    m1.insert(0, tempo.MetronomeMark(number=120))
    m1.insert(0, key.Key("C"))
    for p in ("C4", "D4", "E4", "F4"):
        m1.append(note.Note(p, quarterLength=1))
    m2 = stream.Measure(number=2)
    m2.insert(0, meter.TimeSignature("3/4"))
    for p in ("G4", "A4", "B4"):
        m2.append(note.Note(p, quarterLength=1))
    m3 = stream.Measure(number=3)
    m3.insert(0, meter.TimeSignature("4/4"))
    for p in ("C5", "B4", "A4", "G4"):
        m3.append(note.Note(p, quarterLength=1))
    part.append(m1)
    part.append(m2)
    part.append(m3)
    score.append(part)
    xml = _write(score, tmp_path, "meter_change.musicxml")
    out = tmp_path / "outmeter"
    res = import_score_file(xml, out, title="Meter change")

    assert res["report"]["settings"]["meter_changes"] == [
        {"measure": 2, "time_signature": "3/4"},
        {"measure": 3, "time_signature": "4/4"},
    ]
    grid = json.loads((out / "beat_grid.json").read_text(encoding="utf-8"))
    assert grid["meter"] == "4/4"
    assert grid["downbeats"] == [0.0, 2.0, 3.5]
    assert len(grid["beats"]) == 11
    score_map = json.loads((out / "score_map.json").read_text(encoding="utf-8"))
    assert [(m["meter"], round(m["start_sec"], 3), round(m["end_sec"], 3)) for m in score_map["measures"]] == [
        ("4/4", 0.0, 2.0), ("3/4", 2.0, 3.5), ("4/4", 3.5, 5.5),
    ]
    assert score_map["invariants"]["violations"] == []
    rows = list(csv.DictReader((out / "timing.csv").read_text(encoding="utf-8").splitlines()))
    assert [(r["measure"], r["beat_in_measure"]) for r in rows] == [
        ("1", "1"), ("1", "2"), ("1", "3"), ("1", "4"),
        ("2", "1"), ("2", "2"), ("2", "3"),
        ("3", "1"), ("3", "2"), ("3", "3"), ("3", "4"),
    ]

    # An explicit user meter override wins over meter changes in the file.
    from sc_engine.schema import ScoreSettings

    out2 = tmp_path / "outmeter_override"
    res2 = import_score_file(xml, out2, settings=ScoreSettings.from_dict({"time_signature": "4/4"}), title="Override")
    assert res2["report"]["settings"]["meter_changes"] == []
    grid2 = json.loads((out2 / "beat_grid.json").read_text(encoding="utf-8"))
    assert grid2["downbeats"] == [0.0, 2.0, 4.0]


def test_timing_hint_6_8_places_downbeats_every_three_beats(tmp_path):
    sr = 22050
    bpm = 120.0
    step = 60.0 / bpm
    y = np.zeros(int(sr * 4.5), dtype=np.float32)
    for i in range(9):
        start = int(i * step * sr)
        y[start:start + 400] += 0.9 * np.sin(2 * np.pi * 880 * np.arange(400) / sr)
    wav = tmp_path / "clicks.wav"
    sf.write(str(wav), y, sr)
    grid = analyze_timing(wav, duration_sec=len(y) / sr, meter_hint="6/8")
    assert grid.meter == "6/8"
    assert len(grid.downbeats) >= 2
    ibi = grid.beats[1] - grid.beats[0]
    gap = grid.downbeats[1] - grid.downbeats[0]
    assert round(gap / ibi) == 3, f"downbeat gap {gap:.3f}s over beat {ibi:.3f}s"
