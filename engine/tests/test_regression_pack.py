"""Lane A gate A2: strengths regression pack.

Covers the seven guardrails the roadmap says must not silently regress:
1. offline run, 2. Sargam mapping, 3. re-engrave provenance, 4. traceability,
5. runtime <= 1x realtime, 6. evaluation reproducibility, 7. API lifecycle
(covered in backend/tests/test_api.py and test_lifecycle.py).
"""

from __future__ import annotations

import json
import shutil
import socket
import time
from pathlib import Path
from unittest import mock

import pytest
import soundfile as sf

from conftest import base_settings, constant_grid, make_event
from sc_engine import cli
from sc_engine.notation import build_score
from sc_engine.pipeline import reengrave_score, run_pipeline
from sc_engine.sargam import build_sargam
from sc_engine.schema import ScoreSettings, TranscriptionConfig

ENGINE_ROOT = Path(__file__).resolve().parents[1]
EVAL_01 = ENGINE_ROOT / "fixtures" / "eval" / "eval_01_minuet_c.wav"
DEV_06 = ENGINE_ROOT / "fixtures" / "dev" / "dev_06_octaves.wav"


@pytest.fixture(scope="module")
def offline_eval_run(tmp_path_factory):
    """Run the full pipeline on a real eval fixture with network blocked."""
    if not EVAL_01.exists():
        pytest.skip("eval fixture missing")
    out = tmp_path_factory.mktemp("offline-run") / "job"
    duration = float(sf.info(str(EVAL_01)).duration)

    def no_network(*args, **kwargs):
        raise AssertionError("network access attempted during offline run")

    t0 = time.perf_counter()
    with mock.patch.object(socket, "create_connection", no_network), \
            mock.patch.object(socket.socket, "connect", no_network):
        res = run_pipeline(
            EVAL_01,
            out,
            config=TranscriptionConfig(),
            settings=ScoreSettings(
                time_signature="4/4", key="C major", tempo_bpm=120.0,
                pickup_beats=0, min_confidence=0.3,
            ),
            title="Offline regression",
        )
    elapsed = time.perf_counter() - t0
    return {"res": res, "out": out, "duration": duration, "elapsed": elapsed}


def test_offline_run_has_no_network_and_writes_artifacts(offline_eval_run):
    out = offline_eval_run["out"]
    for name in ("note_events.json", "beat_grid.json", "timing.csv", "score_map.json",
                 "score.musicxml", "score.pdf", "score.mid", "report.json"):
        assert (out / name).exists(), f"missing {name}"
    report = offline_eval_run["res"]["report"]
    assert report["notation"]["invariants"]["violations"] == []
    assert report["timing"]["key"] == "C major"
    assert report["timing"]["meter"] == "4/4"


def test_runtime_at_or_below_realtime(offline_eval_run):
    report = offline_eval_run["res"]["report"]
    runtime = float(report["total_runtime_sec"])
    duration = float(offline_eval_run["duration"])
    assert runtime <= duration, f"pipeline {runtime:.2f}s exceeded audio {duration:.2f}s"


def test_sargam_mapping_is_stable():
    score_map = {
        "title": "Sargam",
        "key": "C major",
        "key_confidence": 0.9,
        "meter": "4/4",
        "measures": [{"number": 1, "meter": "4/4"}],
        "written_notes": [
            {"pitch": 60, "measure": 1, "staff": "RH", "voice": 1, "offset_in_measure_q": 0.0, "q_len": 1.0, "tie": None},
            {"pitch": 62, "measure": 1, "staff": "RH", "voice": 1, "offset_in_measure_q": 1.0, "q_len": 1.0, "tie": None},
            {"pitch": 64, "measure": 1, "staff": "RH", "voice": 1, "offset_in_measure_q": 2.0, "q_len": 1.0, "tie": None},
        ],
    }
    doc = build_sargam(score_map, sa="auto", thaat="bilawal")
    texts = [
        sw["text"]
        for m in doc["measures"] for row in m["rows"] for cell in row["cells"] for sw in cell["swaras"]
    ]
    assert texts == ["Sa", "Re", "Ga"]
    assert doc["sa"]["name"] == "C"
    assert doc["sa"]["confidence"] == 0.9


def test_reengrave_preserves_detection_provenance(tmp_path):
    events = [make_event("a", 60, 0, 1), make_event("b", 64, 1, 1), make_event("c", 67, 2, 1)]
    grid = constant_grid()
    out = tmp_path / "job"
    out.mkdir()
    events_doc = {
        "schema_version": "1.0.0",
        "kind": "note_events",
        "events": [e.to_dict() for e in events],
        "transcription": {"backend": "basic_pitch", "model": "fixture-model"},
    }
    (out / "note_events.json").write_text(json.dumps(events_doc, indent=2), encoding="utf-8")
    (out / "beat_grid.json").write_text(json.dumps(grid.to_dict(), indent=2), encoding="utf-8")
    before_events = (out / "note_events.json").read_text(encoding="utf-8")
    before_grid = (out / "beat_grid.json").read_text(encoding="utf-8")

    res = reengrave_score(
        events, grid,
        base_settings(time_signature="3/4", key="G major"),
        out,
        title="Re-engraved",
    )
    assert res["invariants"]["violations"] == []
    assert (out / "note_events.json").read_text(encoding="utf-8") == before_events
    assert (out / "beat_grid.json").read_text(encoding="utf-8") == before_grid
    assert all(w["source_event_id"] for w in res["score_map"]["written_notes"])


def test_written_notes_are_traceable_to_events():
    events = [make_event(f"e{i}", 60 + i, i, 1) for i in range(4)]
    result = build_score(events, constant_grid(), base_settings())
    kept = set(result.score_map["kept_event_ids"])
    written = result.score_map["written_notes"]
    assert written
    assert {w["source_event_id"] for w in written} <= kept
    assert {w["source_event_id"] for w in written} == kept


def test_evaluation_is_reproducible(tmp_path):
    if not DEV_06.exists():
        pytest.skip("dev fixture missing")
    dataset = tmp_path / "dataset"
    dataset.mkdir()
    shutil.copy(DEV_06, dataset / DEV_06.name)
    truth = DEV_06.with_suffix(".truth.json")
    if not truth.exists():
        pytest.skip("truth fixture missing")
    shutil.copy(truth, dataset / truth.name)
    out1 = tmp_path / "report1.json"
    out2 = tmp_path / "report2.json"
    assert cli.main(["evaluate", str(dataset), "--out", str(out1), "--backend", "basic_pitch"]) == 0
    assert cli.main(["evaluate", str(dataset), "--out", str(out2), "--backend", "basic_pitch"]) == 0
    r1 = json.loads(out1.read_text(encoding="utf-8"))
    r2 = json.loads(out2.read_text(encoding="utf-8"))
    assert r1["raw_model_output"] == r2["raw_model_output"]
    assert r1["after_notation_cleaning"] == r2["after_notation_cleaning"]
    # Runtime is expected to vary; every musical measurement must be identical.
    def musical_timing(report):
        rows = {}
        for name, row in report["timing"]["per_fixture"].items():
            rows[name] = {k: v for k, v in row.items() if k != "runtime_sec"}
        return rows

    assert musical_timing(r1) == musical_timing(r2)
    assert r1["timing"]["summary"] == r2["timing"]["summary"]
