from __future__ import annotations

import json
import time

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from app.main import app  # noqa: E402
from sc_engine.synth import SynthNote, synth_piano  # noqa: E402


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def tiny_wav(tmp_path_factory):
    folder = tmp_path_factory.mktemp("api-audio")
    q = 0.5  # 120 BPM
    notes = [
        SynthNote(60, 0.2, q * 0.9, 0.75),
        SynthNote(64, 0.2 + q, q * 0.9, 0.75),
        SynthNote(67, 0.2 + 2 * q, q * 0.9, 0.75),
        SynthNote(72, 0.2 + 3 * q, q * 0.9, 0.75),
    ]
    y = synth_piano(notes, seed=9)
    wav = folder / "api_tiny.wav"
    sf.write(str(wav), y, 44100)
    return wav


def _wait_for_job(client: TestClient, job_id: str, timeout: float = 120.0) -> dict:
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        res = client.get(f"/api/jobs/{job_id}")
        assert res.status_code == 200
        last = res.json()
        if last["status"] in ("done", "error", "cancelled"):
            return last
        time.sleep(0.4)
    raise AssertionError(f"Job did not finish in time: {json.dumps(last)[:400]}")


def test_model_download_is_offered_only_for_the_piano_engine(client, monkeypatch):
    assert client.post("/api/backends/basic_pitch/download").status_code == 404
    from sc_engine.transcribe import ByteDancePianoBackend

    class _Fake(ByteDancePianoBackend):
        def download(self):
            return self.default_checkpoint()

        def available(self):
            return True

    monkeypatch.setattr("sc_engine.transcribe.ByteDancePianoBackend", _Fake)
    res = client.post("/api/backends/bytedance_piano/download")
    assert res.status_code == 200
    assert res.json()["available"] is True


def test_model_download_failure_is_reported_without_crashing(client, monkeypatch):
    from sc_engine.transcribe import ByteDancePianoBackend

    class _Broken(ByteDancePianoBackend):
        def download(self):
            raise OSError("network unreachable")

    monkeypatch.setattr("sc_engine.transcribe.ByteDancePianoBackend", _Broken)
    res = client.post("/api/backends/bytedance_piano/download")
    assert res.status_code == 502
    assert "network unreachable" in res.json()["detail"]


def test_health_lists_scope_and_backends(client):
    res = client.get("/api/health")
    assert res.status_code == 200
    data = res.json()
    assert data["validated_scope"] == "solo_piano"
    assert "basic_pitch" in data["backends"]
    assert data["backends"]["basic_pitch"]["available"] is True
    assert "swift_f0" in data["backends"]
    assert data["backends"]["swift_f0"]["available"] is True
    assert "indian_melody" in data["supported_modes"]
    assert len(data["sargam"]["tonics"]) == 12
    assert any(t["id"] == "bilawal" for t in data["sargam"]["thaats"])
    assert "wav" in data["supported_extensions"]
    assert "G major" in data["supported_keys"]


def test_upload_rejects_unsupported_and_invalid_files(client, tmp_path):
    res = client.post("/api/jobs", files={"file": ("notes.txt", b"hello", "text/plain")})
    assert res.status_code == 400
    assert "Unsupported" in res.json()["detail"]

    bogus = tmp_path / "broken.wav"
    bogus.write_bytes(b"this is not a wav file" * 10)
    with open(bogus, "rb") as fh:
        res = client.post("/api/jobs", files={"file": ("broken.wav", fh.read(), "audio/wav")})
    assert res.status_code == 422


def test_full_job_lifecycle_and_reengrave(client, tiny_wav):
    with open(tiny_wav, "rb") as fh:
        wav_bytes = fh.read()
    res = client.post(
        "/api/jobs",
        files={"file": ("api_tiny.wav", wav_bytes, "audio/wav")},
        data={
            "mode": "solo_piano",
            "min_confidence": "0.3",
            "grid": "16",
            "time_signature": "4/4",
            "key": "C major",
            "tempo_bpm": "120",
            "pickup_beats": "0",
        },
    )
    assert res.status_code == 201, res.text
    job = res.json()
    job_id = job["id"]
    assert job["status"] in ("queued", "running")

    done = _wait_for_job(client, job_id)
    assert done["status"] == "done", done.get("error")
    assert done["progress"] == 1.0
    assert all(s["status"] == "done" for s in done["stages"])
    assert done["report"]["notation"]["invariants"]["violations"] == []
    assert done["report"]["timing"]["hints_used"] == ["meter", "key"]
    assert done["report"]["artifacts"]["timing_csv"] == "timing.csv"

    # Downloads
    for kind, needle in (
        ("musicxml", b"<score-partwise"),
        ("pdf", b"%PDF-"),
        ("score_midi", b"MThd"),
        ("performance_midi", b"MThd"),
        ("timing_csv", b"beat_index,time_sec,is_downbeat"),
    ):
        r = client.get(f"/api/jobs/{job_id}/files/{kind}")
        assert r.status_code == 200, kind
        assert needle in r.content[:4000] or needle in r.content, kind

    events = client.get(f"/api/jobs/{job_id}/events").json()
    assert len(events["events"]) >= 3
    assert events['config']['refine_offsets'] is True
    assert len(events['original_offsets']) == done['report']['transcription']['refined_offset_count']
    score_map = client.get(f"/api/jobs/{job_id}/files/score_map").json()
    assert score_map["measures"]

    # Sargam view of the same score, with Sa and scale overrides and text export.
    sargam = client.get(f"/api/jobs/{job_id}/sargam", params={"sa": "C", "thaat": "bilawal"})
    assert sargam.status_code == 200, sargam.text
    sdoc = sargam.json()
    assert sdoc["kind"] == "sargam"
    assert sdoc["sa"]["name"] == "C"
    assert sdoc["thaat"]["id"] == "bilawal"
    assert len(sdoc["measures"]) == len(score_map["measures"])
    texts = [
        sw["text"]
        for m in sdoc["measures"]
        for row in m["rows"]
        for cell in row["cells"]
        for sw in cell["swaras"]
    ]
    assert texts, "expected Sargam swaras"
    sargam_text = client.get(f"/api/jobs/{job_id}/sargam", params={"sa": "auto", "thaat": "auto", "format": "text"})
    assert sargam_text.status_code == 200
    assert "music-notation-extractor Sargam" in sargam_text.text
    assert "M1:" in sargam_text.text or "M1 RH:" in sargam_text.text
    assert client.get(f"/api/jobs/{job_id}/sargam", params={"sa": "H"}).status_code == 400
    assert client.get(f"/api/jobs/{job_id}/sargam", params={"thaat": "nope"}).status_code == 400

    # Media endpoint serves the original inline for playback.
    media = client.get(f"/api/jobs/{job_id}/media")
    assert media.status_code == 200
    assert media.headers["content-type"].startswith("audio/")

    # Edit one note and change meter + key, re-engrave without re-detection.
    edited_events = [dict(e) for e in events["events"]]
    edited_events[0]["pitch"] = edited_events[0]["pitch"] + 1
    edited_events[0]["edited"] = True
    edited_events[0]["hand"] = "LH"  # user staff override must persist
    res = client.post(
        f"/api/jobs/{job_id}/reengrave",
        json={"settings": {"time_signature": "3/4", "key": "G major"}, "events": edited_events},
    )
    assert res.status_code == 200, res.text
    payload = res.json()
    assert payload["job"]["revision"] == 1
    assert payload["score_map"]["meter"] == "3/4"
    assert payload["score_map"]["key"] == "G major"
    assert payload["invariants"]["violations"] == []
    assert any(w["edited"] for w in payload["score_map"]["written_notes"])
    assert any(
        w["source_event_id"] == edited_events[0]["id"] and w["staff"] == "LH"
        for w in payload["score_map"]["written_notes"]
    )

    events_after = client.get(f"/api/jobs/{job_id}/events").json()
    assert any(e["edited"] and e["id"] == edited_events[0]["id"] and e["hand"] == "LH" for e in events_after["events"])
    assert client.get(f"/api/jobs/{job_id}/files/timing_csv").status_code == 200
    assert events_after["schema_version"] == events["schema_version"]
    assert events_after["transcription"] == events["transcription"]  # provenance kept
    assert events_after['original_offsets'] == events['original_offsets']

    # New XML reflects the meter change.
    xml = client.get(f"/api/jobs/{job_id}/files/musicxml").text
    assert "<beats>3</beats>" in xml or "3/4" in xml

    # Invalid reengrave payload is rejected with a clear 400.
    bad = client.post(f"/api/jobs/{job_id}/reengrave", json={"settings": {"grid": 12}})
    assert bad.status_code == 400

    # Delete removes job files; second GET is 404.
    assert client.delete(f"/api/jobs/{job_id}").status_code == 200
    assert client.get(f"/api/jobs/{job_id}").status_code == 404
    assert client.get(f"/api/jobs/{job_id}/files/musicxml").status_code == 404
