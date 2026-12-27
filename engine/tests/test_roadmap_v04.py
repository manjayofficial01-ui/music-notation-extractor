"""Tests for the v0.4 roadmap quick wins: hints, hand overrides, CSV and batch."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np
import soundfile as sf

from conftest import base_settings, constant_grid, make_event
from sc_engine import cli
from sc_engine.export import write_timing_csv
from sc_engine.notation import build_score
from sc_engine.sargam import build_sargam
from sc_engine.schema import BeatGrid, ScoreSettings
from sc_engine.timing import analyze_timing


def test_timing_hints_override_estimate_and_clear_ambiguity(tmp_path):
    wav = tmp_path / "silence.wav"
    sf.write(str(wav), np.zeros(22050, dtype=np.float32), 22050)
    grid = analyze_timing(wav, meter_hint="3/4", key_hint="G major")
    assert grid.meter == "3/4"
    assert grid.meter_ambiguous is False
    assert grid.meter_confidence == 1.0
    assert grid.key == "G major"
    assert grid.key_ambiguous is False
    assert grid.key_confidence == 1.0
    assert "User hints applied" in (grid.note or "")

    invalid = analyze_timing(None, meter_hint="11/8", key_hint="H major")
    assert invalid.meter == "4/4" and invalid.meter_ambiguous is True
    assert invalid.key is None and invalid.key_ambiguous is True


def test_auto_hand_separation_and_user_override():
    rh = [make_event(f"r{i}", p, i, 1) for i, p in enumerate((72, 74, 76, 77))]
    lh = [make_event(f"l{i}", p, i, 1) for i, p in enumerate((48, 43, 45, 41))]
    events = rh + lh
    result = build_score(events, constant_grid(), base_settings())
    assert result.valid, result.invariants["violations"]
    staff = {w["source_event_id"]: w["staff"] for w in result.score_map["written_notes"]}
    for ev in rh:
        assert staff[ev.id] == "RH", f"{ev.id} should be right hand"
    for ev in lh:
        assert staff[ev.id] == "LH", f"{ev.id} should be left hand"

    # Explicit user overrides persist through a rebuild.
    rh[0].hand = "LH"
    lh[0].hand = "RH"
    forced = build_score(events, constant_grid(), base_settings())
    staff2 = {w["source_event_id"]: w["staff"] for w in forced.score_map["written_notes"]}
    assert staff2["r0"] == "LH"
    assert staff2["l0"] == "RH"


def test_timing_csv_matches_beat_grid(tmp_path):
    beats = [round(i * 0.5, 4) for i in range(9)]
    grid = BeatGrid(
        method="librosa_dynamic_beat",
        bpm=120.0,
        beats=beats,
        downbeats=[0.0, 2.0, 4.0],
        meter="4/4",
        meter_ambiguous=False,
        key="C major",
        key_ambiguous=False,
        tempo_stability="steady",
    )
    path = write_timing_csv(grid, tmp_path / "timing.csv")
    rows = list(csv.DictReader(Path(path).read_text(encoding="utf-8").splitlines()))
    assert len(rows) == len(beats)
    assert list(rows[0].keys()) == [
        "beat_index", "time_sec", "is_downbeat", "measure", "beat_in_measure",
        "meter", "bpm", "key", "tempo_stability",
    ]
    assert [r["is_downbeat"] for r in rows[:5]] == ["true", "false", "false", "false", "true"]
    assert rows[0]["measure"] == "1" and rows[4]["measure"] == "2"
    assert rows[4]["beat_in_measure"] == "1"
    assert rows[0]["bpm"] == "120.0" and rows[0]["key"] == "C major"

    empty_path = write_timing_csv(
        BeatGrid(method="none", bpm=None, beats=[], meter="3/4", key=None), tmp_path / "empty.csv"
    )
    assert Path(empty_path).read_text(encoding="utf-8").strip().startswith("beat_index,")


def test_batch_cli_processes_ten_files(tmp_path, monkeypatch):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    for i in range(10):
        (inbox / f"take_{i:02d}.wav").write_bytes(b"fake")
    out = tmp_path / "out"
    calls: list[str] = []

    def fake_pipeline(input_path, out_dir, **kwargs):
        calls.append(Path(input_path).name)
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "note_events.json").write_text(json.dumps({"events": [{"id": "ev-0001"}]}), encoding="utf-8")
        report = {
            "timing": {"bpm": 120.0, "meter": "4/4", "key": "C major"},
            "notation": {"measures": 1, "written_notes": 1},
            "exports": {"musicxml": {"ok": True}},
            "warnings": [],
            "total_runtime_sec": 0.1,
        }
        return {"out_dir": str(out_dir), "report": report, "artifacts": {}}

    monkeypatch.setattr(cli, "run_pipeline", fake_pipeline)
    code = cli.main(["batch", str(inbox), "--out", str(out), "--grid", "16"])
    assert code == 0
    assert len(calls) == 10
    summary = json.loads((out / "batch_summary.json").read_text(encoding="utf-8"))
    assert summary["total"] == 10 and summary["done"] == 10 and summary["failed"] == 0
    assert len(list(out.iterdir())) == 11  # 10 folders + batch_summary.json


def test_batch_cli_avoids_output_folder_collisions(tmp_path, monkeypatch):
    """a.wav, a.mp3 and a-2.wav must not share an output folder."""
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    for name in ("a.wav", "a.mp3", "a-2.wav"):
        (inbox / name).write_bytes(b"fake")
    out = tmp_path / "out"
    seen: list[Path] = []

    def fake_pipeline(input_path, out_dir, **kwargs):
        out_dir = Path(out_dir)
        seen.append(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "note_events.json").write_text(json.dumps({"events": []}), encoding="utf-8")
        return {"out_dir": str(out_dir), "report": {"warnings": [], "total_runtime_sec": 0.1}, "artifacts": {}}

    monkeypatch.setattr(cli, "run_pipeline", fake_pipeline)
    code = cli.main(["batch", *[str(inbox / n) for n in ("a.wav", "a.mp3", "a-2.wav")], "--out", str(out)])
    assert code == 0
    assert len(seen) == 3
    assert len(set(seen)) == 3, [str(p.name) for p in seen]


def test_cli_rejects_invalid_key_and_meter():
    import pytest

    with pytest.raises(SystemExit) as exc:
        cli.main(["run", "input.wav", "--out", "out", "--key", "H major"])
    assert "Unsupported key" in str(exc.value)
    with pytest.raises(SystemExit) as exc2:
        cli.main(["run", "input.wav", "--out", "out", "--time-sig", "11/8"])
    assert "Unsupported time signature" in str(exc2.value)


def test_sargam_tonic_confidence_from_key_estimate():
    score_map = {
        "title": "T",
        "key": "C major",
        "key_confidence": 0.42,
        "meter": "4/4",
        "measures": [{"number": 1, "meter": "4/4"}],
        "written_notes": [
            {
                "pitch": 60, "measure": 1, "staff": "RH", "voice": 1,
                "offset_in_measure_q": 0.0, "q_len": 1.0, "tie": None,
            }
        ],
    }
    auto = build_sargam(score_map, sa="auto", thaat="auto")
    assert auto["sa"]["source"] == "key_estimate"
    assert auto["sa"]["confidence"] == 0.42
    manual = build_sargam(score_map, sa="D", thaat="auto")
    assert manual["sa"]["confidence"] == 1.0
    assert manual["sa"]["confidence_kind"] == "manual"


def test_score_map_exposes_ambiguity_flags():
    events = [make_event("a", 60, 0, 1), make_event("b", 64, 1, 1)]
    grid = constant_grid()
    grid.key_ambiguous = True
    grid.meter_ambiguous = True
    result = build_score(events, grid, ScoreSettings(pickup_beats=0, min_confidence=0.0, reduce_harmonic_bleed=False))
    assert result.score_map["key_ambiguous"] is True
    assert result.score_map["meter_ambiguous"] is True
    assert result.score_map["key_confidence"] == grid.key_confidence
