"""MIDI/MusicXML import endpoint round-trip and error-message tests."""

from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient
from music21 import chord, key, meter, note, stream, tempo

from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _score():
    score = stream.Score()
    part = stream.Part()
    measure = stream.Measure(number=1)
    measure.insert(0, meter.TimeSignature("3/4"))
    measure.insert(0, tempo.MetronomeMark(number=90))
    measure.insert(0, key.Key("G"))
    measure.append(note.Note("G4", quarterLength=1))
    measure.append(chord.Chord(["B4", "D5"], quarterLength=2))
    part.append(measure)
    score.append(part)
    return score


def _musicxml_bytes(tmp_path):
    path = tmp_path / "import.musicxml"
    _score().write("musicxml", fp=str(path))
    return path.read_bytes()


def _midi_bytes(tmp_path):
    path = tmp_path / "import.mid"
    _score().write("midi", fp=str(path))
    return path.read_bytes()


def test_health_lists_import_extensions(client):
    data = client.get("/api/health").json()
    assert "mid" in data["import_extensions"]
    assert "musicxml" in data["import_extensions"]


def test_musicxml_import_round_trip(client, tmp_path):
    res = client.post(
        "/api/jobs/import",
        files={"file": ("import.musicxml", _musicxml_bytes(tmp_path), "application/xml")},
        data={"title": "Imported Test"},
    )
    assert res.status_code == 201, res.text
    job = res.json()
    assert job["status"] == "done"
    assert job["source_kind"] == "import"
    assert job["title"] == "Imported Test"
    job_id = job["id"]
    try:
        assert job["report"]["kind"] == "import"
        assert job["report"]["notation"]["written_notes"] == 3
        events = client.get(f"/api/jobs/{job_id}/events").json()
        assert [e["pitch"] for e in events["events"]] == [67, 71, 74]
        assert events["transcription"]["backend"] == "import"
        score_map = client.get(f"/api/jobs/{job_id}/files/score_map").json()
        assert score_map["meter"] == "3/4"
        assert score_map["key"] == "G major"
        assert score_map["chord_symbols"][0]["symbol"] == "G"

        xml = client.get(f"/api/jobs/{job_id}/files/musicxml")
        assert xml.status_code == 200 and "<score-partwise" in xml.text
        assert client.get(f"/api/jobs/{job_id}/files/pdf").content[:5] == b"%PDF-"
        assert client.get(f"/api/jobs/{job_id}/files/timing_csv").status_code == 200

        # Re-engrave works on imported scores without audio.
        reengrave = client.post(
            f"/api/jobs/{job_id}/reengrave",
            json={"settings": {"key": "C major", "chord_overrides": {"1": "Gmaj7"}}},
        )
        assert reengrave.status_code == 200, reengrave.text
        assert reengrave.json()["score_map"]["key"] == "C major"
        assert reengrave.json()["score_map"]["chord_symbols"][0]["symbol"] == "Gmaj7"
    finally:
        assert client.delete(f"/api/jobs/{job_id}").status_code == 200


def test_midi_import_round_trip(client, tmp_path):
    res = client.post(
        "/api/jobs/import",
        files={"file": ("import.mid", _midi_bytes(tmp_path), "audio/midi")},
    )
    assert res.status_code == 201, res.text
    job = res.json()
    job_id = job["id"]
    try:
        assert job["status"] == "done"
        events = client.get(f"/api/jobs/{job_id}/events").json()
        assert sorted(e["pitch"] for e in events["events"]) == [67, 71, 74]
        score_map = client.get(f"/api/jobs/{job_id}/files/score_map").json()
        assert score_map["measures"]
        assert score_map["meter"] == "3/4"
    finally:
        assert client.delete(f"/api/jobs/{job_id}").status_code == 200


def test_import_rejects_bad_extension_and_broken_file(client):
    res = client.post("/api/jobs/import", files={"file": ("notes.txt", b"hello", "text/plain")})
    assert res.status_code == 400
    assert "Unsupported score file type" in res.json()["detail"]

    res = client.post("/api/jobs/import", files={"file": ("broken.mid", b"not a midi file", "audio/midi")})
    assert res.status_code == 422
    assert "Could not read" in res.json()["detail"] or "No notes" in res.json()["detail"]
