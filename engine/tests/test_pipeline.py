"""Integration tests: Phase 1 -> Phase 2 -> exports on a small audio fixture."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from sc_engine.media import MediaError, probe_media
from sc_engine.pipeline import PipelineCancelled, reengrave_score, run_pipeline
from sc_engine.schema import BeatGrid, ScoreSettings, TranscriptionConfig, load_event_document
from sc_engine.synth import SynthNote, synth_piano


@pytest.fixture(scope="module")
def tiny_audio(tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("audio")
    bpm = 120.0
    q = 60.0 / bpm
    notes = [
        SynthNote(60, 0.2, q * 0.9, 0.75),
        SynthNote(64, 0.2 + q, q * 0.9, 0.75),
        SynthNote(67, 0.2 + 2 * q, q * 0.9, 0.75),
        SynthNote(72, 0.2 + 3 * q, q * 0.9, 0.75),
        SynthNote(48, 0.2, q * 3.8, 0.65),
    ]
    y = synth_piano(notes, seed=42)
    wav = folder / "tiny.wav"
    sf.write(str(wav), y, 44100)
    return wav


def test_unsupported_file_is_rejected(tmp_path):
    bad = tmp_path / "notes.xyz"
    bad.write_text("hello")
    with pytest.raises(MediaError, match="Unsupported"):
        probe_media(bad)


def test_full_pipeline_produces_all_artifacts(tiny_audio, tmp_path):
    out = tmp_path / "job"
    settings = ScoreSettings(time_signature="4/4", key="C major", tempo_bpm=120.0, pickup_beats=0, min_confidence=0.3)
    res = run_pipeline(tiny_audio, out, config=TranscriptionConfig(), settings=settings, title="Tiny Test")

    for name in ("analysis.wav", "media_info.json", "note_events.json", "performance.mid",
                 "beat_grid.json", "timing.csv", "score_map.json", "score.musicxml", "score.mid",
                 "score.pdf", "report.json"):
        assert (out / name).exists(), f"missing {name}"
    assert (out / "score.pdf").read_bytes()[:5] == b"%PDF-"

    events_doc = json.loads((out / "note_events.json").read_text(encoding="utf-8"))
    assert events_doc["schema_version"] == "1.0.0"
    assert len(events_doc["events"]) >= 3
    for ev in events_doc["events"]:
        for key in ("id", "pitch", "onset", "offset", "confidence", "confidence_kind", "instrument"):
            assert key in ev
        assert ev["offset"] > ev["onset"]

    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert report["notation"]["invariants"]["violations"] == []
    assert report["transcription"]["backend"] == "basic_pitch"
    assert report["exports"]["musicxml"]["ok"] is True
    assert report["exports"]["pdf"]["ok"] is True
    assert report["exports"]["timing_csv"]["ok"] is True
    assert report["timing"]["hints_used"] == ["meter", "key"]
    assert report["artifacts"]["timing_csv"] == "timing.csv"

    score_map = json.loads((out / "score_map.json").read_text(encoding="utf-8"))
    assert score_map["measures"], "expected at least one measure"
    assert all(w["source_event_id"] for w in score_map["written_notes"])

    from music21 import converter

    score = converter.parse(str(out / "score.musicxml"))
    assert len(score.parts) == 2


def test_reengrave_does_not_rerun_detection(tiny_audio, tmp_path):
    out = tmp_path / "job"
    settings = ScoreSettings(time_signature="4/4", key="C major", tempo_bpm=120.0, pickup_beats=0, min_confidence=0.3)
    run_pipeline(tiny_audio, out, config=TranscriptionConfig(), settings=settings)
    events_before = (out / "note_events.json").read_text(encoding="utf-8")
    beat_grid_before = (out / "beat_grid.json").read_text(encoding="utf-8")
    events, _meta = load_event_document(json.loads(events_before))
    grid = BeatGrid.from_dict(json.loads(beat_grid_before))

    new_settings = ScoreSettings(time_signature="3/4", key="G major", tempo_bpm=120.0, pickup_beats=0,
                                 grid=8, min_confidence=0.3)
    res = reengrave_score(events, grid, new_settings, out, title="Re-engraved")
    assert res["score_map"]["meter"] == "3/4"
    assert res["score_map"]["measures"][0]["length_q"] == pytest.approx(3.0)
    assert res["invariants"]["violations"] == []
    # Detection and timing files are untouched by a re-engrave.
    assert (out / "note_events.json").read_text(encoding="utf-8") == events_before
    assert (out / "beat_grid.json").read_text(encoding="utf-8") == beat_grid_before


def test_cancellation_before_start_writes_nothing(tiny_audio, tmp_path):
    out = tmp_path / "cancelled"
    ev = threading.Event()
    ev.set()
    with pytest.raises(PipelineCancelled):
        run_pipeline(tiny_audio, out, progress_cb=None, cancel_event=ev)
    assert not (out / "note_events.json").exists()
