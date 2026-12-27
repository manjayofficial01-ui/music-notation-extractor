"""Regression tests: invalid score settings must be rejected at the boundary.

Covers the upload/import endpoints (no job is created for an unsupported key or
meter), the worker guard for jobs whose stored settings are invalid, and the
re-engrave path that reads stored settings back from disk.
"""

from __future__ import annotations

import shutil
import threading

import pytest
from fastapi.testclient import TestClient
from music21 import key, meter, note, stream, tempo

from app.jobs import JOBS_DIR, STAGE_ORDER, manager
from app.main import app
from sc_engine.schema import ScoreSettings, TranscriptionConfig


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _musicxml_bytes(tmp_path):
    score = stream.Score()
    part = stream.Part()
    measure = stream.Measure(number=1)
    measure.insert(0, meter.TimeSignature("4/4"))
    measure.insert(0, tempo.MetronomeMark(number=120))
    measure.insert(0, key.Key("C"))
    measure.append(note.Note("C4", quarterLength=4))
    part.append(measure)
    score.append(part)
    path = tmp_path / "valid.musicxml"
    score.write("musicxml", fp=str(path))
    return path.read_bytes()


def test_upload_rejects_invalid_key_and_meter(client):
    before = len(client.get("/api/jobs").json()["jobs"])
    res = client.post(
        "/api/jobs",
        files={"file": ("tiny.wav", b"RIFF0000WAVE", "audio/wav")},
        data={"key": "H major"},
    )
    assert res.status_code == 400
    assert "Invalid score settings" in res.json()["detail"]
    assert "Unsupported key" in res.json()["detail"]

    res = client.post(
        "/api/jobs",
        files={"file": ("tiny.wav", b"RIFF0000WAVE", "audio/wav")},
        data={"time_signature": "11/8"},
    )
    assert res.status_code == 400
    assert "Unsupported time signature" in res.json()["detail"]

    res = client.post(
        "/api/jobs/import",
        files={"file": ("score.musicxml", b"<score-partwise/>", "application/xml")},
        data={"key": "H major"},
    )
    assert res.status_code == 400
    assert "Invalid import settings" in res.json()["detail"]

    after = len(client.get("/api/jobs").json()["jobs"])
    assert after == before, "rejected uploads must not create jobs"


def test_reengrave_reports_corrupt_stored_settings_as_conflict(client, tmp_path):
    res = client.post(
        "/api/jobs/import",
        files={"file": ("valid.musicxml", _musicxml_bytes(tmp_path), "application/xml")},
    )
    assert res.status_code == 201, res.text
    job_id = res.json()["id"]
    try:
        with manager._lock:
            manager._jobs[job_id]["settings"]["key"] = "H major"
        res = client.post(f"/api/jobs/{job_id}/reengrave", json={})
        assert res.status_code == 409, res.text
        assert "Stored job settings are invalid" in res.json()["detail"]
    finally:
        assert client.delete(f"/api/jobs/{job_id}").status_code == 200


def test_worker_marks_job_failed_when_stored_settings_are_invalid():
    job_id = "test-invalid-stored-settings"
    job_dir = JOBS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    job = {
        "id": job_id,
        "title": "bad",
        "filename": "bad.wav",
        "stored_source": "bad.wav",
        "media_type": "audio/wav",
        "size_bytes": 1,
        "created_utc": "2026-01-01T00:00:00Z",
        "updated_utc": "2026-01-01T00:00:00Z",
        "status": "queued",
        "stage": None,
        "stage_progress": 0.0,
        "progress": 0.0,
        "message": "Queued",
        "error": None,
        "config": TranscriptionConfig().to_dict(),
        "settings": {**ScoreSettings().to_dict(), "key": "H major"},
        "stage_states": {s: "pending" for s in STAGE_ORDER},
        "artifacts": {},
        "report": None,
        "runtime_sec": None,
        "revision": 0,
    }
    with manager._lock:
        manager._jobs[job_id] = job
        manager._cancel_events[job_id] = threading.Event()
    try:
        manager._run_job(job_id)
        stored = manager.raw_job(job_id)
        assert stored["status"] == "error"
        assert stored["message"] == "Failed"
        assert "Invalid stored settings" in stored["error"]
        assert "Unsupported key" in stored["error"]
    finally:
        with manager._lock:
            manager._jobs.pop(job_id, None)
            manager._cancel_events.pop(job_id, None)
        shutil.rmtree(job_dir, ignore_errors=True)
