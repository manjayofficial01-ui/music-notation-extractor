"""Editable score API: templates, GET/PUT score, atomic ops, import derivation."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _make_template(client, **payload):
    body = {"template_id": "blank_piano", **payload}
    res = client.post("/api/jobs/from-template", json=body)
    assert res.status_code == 201, res.text
    return res.json()


def _cleanup(client, job_id):
    assert client.delete(f"/api/jobs/{job_id}").status_code == 200


def test_health_and_templates_catalogue(client):
    health = client.get("/api/health").json()
    engine = health["score_engine"]
    assert engine["schema_version"] == "1.0.0"
    assert engine["divisions"] == 48
    assert "staccato" in engine["articulations"]
    assert "mf" in engine["dynamics"]
    assert engine["templates"] >= 8

    data = client.get("/api/templates").json()
    ids = [t["id"] for t in data["templates"]]
    assert {"blank_piano", "piano_sketch", "satb_choir", "string_quartet", "rock_band", "indian_melody"} <= set(ids)
    instruments = {i["id"] for i in data["instruments"]}
    assert {"piano", "violin", "cello", "flute", "electric_guitar", "percussion"} <= instruments


def test_meter_study_reaches_playback_and_exports(client):
    job = _make_template(client, template_id='meter_study', tempo=120, measures=2)
    url = '/api/jobs/' + job['id']
    try:
        data = client.get(url + '/score').json()
        assert data['timeline']['measures'][0]['pulse_times'] == [0, .5, 1]
        assert data['timeline']['measures'][1]['pulse_times'] == [1.75, 2.25, 2.75]
        assert data['theory']['passed']
        assert client.get(url + '/files/musicxml').text.count('>begin</beam>') == 6
        assert client.get(url + '/files/pdf').content.startswith(b'%PDF-')
        assert client.get(url + '/files/score_midi').content.startswith(b'MThd')
    finally:
        _cleanup(client, job['id'])


def test_template_job_creates_editable_score(client):
    job = _make_template(
        client, template_id="piano_sketch", title="My Sketch", key="G major", meter="3/4", tempo=100, measures=2
    )
    job_id = job["id"]
    try:
        assert job["status"] == "done"
        assert job["source_kind"] == "template"
        assert job["title"] == "My Sketch"
        assert job["artifacts"]["score_doc"] == "score_doc.json"
        assert job["artifacts"]["musicxml"] == "score.musicxml"
        assert job["report"]["kind"] == "template"
        assert job["report"]["notation"]["parts"] == 1

        score = client.get(f"/api/jobs/{job_id}/score").json()
        doc = score["score_doc"]
        assert doc["kind"] == "score_doc" and doc["schema_version"] == "1.0.0"
        assert doc["key"] == "G major" and doc["time_signature"] == "3/4" and doc["tempo"] == 100.0
        assert len(doc["parts"][0]["measures"]) == 2
        assert score["timeline"]["notes"], "starter notes should be playable"
        assert score["score_map"]["written_notes"]

        # Existing endpoints keep working for template jobs.
        events = client.get(f"/api/jobs/{job_id}/events").json()
        assert events["events"]
        sargam = client.get(f"/api/jobs/{job_id}/sargam").json()
        assert sargam["measures"]

        xml = client.get(f"/api/jobs/{job_id}/files/musicxml")
        assert xml.status_code == 200 and "<score-partwise" in xml.text
        assert "<fifths>1</fifths>" in xml.text
        assert client.get(f"/api/jobs/{job_id}/files/pdf").content[:5] == b"%PDF-"
        assert client.get(f"/api/jobs/{job_id}/files/score_midi").status_code == 200
        doc_download = client.get(f"/api/jobs/{job_id}/files/score_doc")
        assert doc_download.status_code == 200 and doc_download.json()["kind"] == "score_doc"

        # Template scores refuse detection re-engrave: the written score is the source of truth.
        res = client.post(f"/api/jobs/{job_id}/reengrave", json={"settings": {"key": "D major"}})
        assert res.status_code == 409
        assert "template" in res.json()["detail"].lower()
    finally:
        _cleanup(client, job_id)


def test_template_creation_rejects_bad_options(client):
    res = client.post("/api/jobs/from-template", json={"template_id": "nope"})
    assert res.status_code == 422
    res = client.post("/api/jobs/from-template", json={"template_id": "blank_piano", "meter": "99/7"})
    assert res.status_code == 422
    res = client.post("/api/jobs/from-template", json={"template_id": "blank_piano", "key": "H major"})
    assert res.status_code == 422


def test_direct_edit_ops_on_written_notation(client):
    job = _make_template(client, template_id="blank_piano", title="Edit me", measures=1)
    job_id = job["id"]
    try:
        score = client.get(f"/api/jobs/{job_id}/score").json()
        doc = score["score_doc"]
        assert score["timeline"]["notes"] == []
        revision = job["revision"]

        ops = [
            {"op": "add_note", "measure": 1, "staff": 0, "voice": 1, "onset_q": 0, "dur_q": 1, "pitch": 60},
            {"op": "add_note", "measure": 1, "staff": 0, "voice": 1, "onset_q": 1, "dur_q": 1, "pitch": 64},
            {"op": "add_note", "measure": 1, "staff": 0, "voice": 1, "onset_q": 1, "dur_q": 1, "pitch": 67, "chord": True},
            {"op": "add_note", "measure": 1, "staff": 0, "voice": 1, "onset_q": 2, "dur_q": 2, "pitch": 72},
            {"op": "add_dynamic", "measure": 1, "beat": 0, "mark": "mf"},
            {"op": "set_chord_symbol", "measure": 1, "beat": 0, "symbol": "Cmaj7"},
            {"op": "add_direction", "measure": 1, "beat": 0, "text": "Andante"},
            {"op": "set_repeat", "measure": 1, "repeat_start": True, "repeat_end": 2},
        ]
        res = client.post(f"/api/jobs/{job_id}/score/ops", json={"ops": ops})
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["job"]["revision"] == revision + 1
        new_doc = data["score_doc"]
        rh = next(v for v in new_doc["parts"][0]["measures"][0]["voices"] if v["staff"] == 0)
        pitched = [n for n in rh["notes"] if not n.get("rest")]
        assert [n["pitch"] for n in pitched] == [60, 64, 67, 72]
        assert data["score_map"]["invariants"]["written_notes"] == 4
        assert data["timeline"]["notes"] and len(data["timeline"]["measures"]) == 2  # repeat expanded
        assert "<chord/>" in data["musicxml"] and "<mf/>" in data["musicxml"]
        assert "<harmony>" in data["musicxml"] and "<words>Andante</words>" in data["musicxml"]
        assert '<repeat direction="backward" times="2"/>' in data["musicxml"]
        assert data["exports"]["musicxml"]["ok"] and data["exports"]["pdf"]["ok"]

        # Second edit: change pitch, duration, add articulation and lyric.
        note_id = pitched[0]["id"]
        res2 = client.post(
            f"/api/jobs/{job_id}/score/ops",
            json={"ops": [
                {"op": "set_pitch", "note_id": note_id, "pitch": 62},
                {"op": "set_note", "note_id": note_id, "patch": {"lyric": "La", "articulations": ["accent"]}},
                {"op": "toggle_articulation", "note_id": pitched[-1]["id"], "articulation": "staccato"},
            ]},
        )
        assert res2.status_code == 200, res2.text
        edited = next(n for n in res2.json()["score_doc"]["parts"][0]["measures"][0]["voices"][0]["notes"] if n["id"] == note_id)
        assert edited["pitch"] == 62 and edited["spelled"] == "D4"
        assert edited["lyric"] == "La" and edited["articulations"] == ["accent"]
        assert "<lyric" in res2.json()["musicxml"] and "<accent/>" in res2.json()["musicxml"]

        # Invalid operation is rejected atomically and leaves the saved score untouched.
        before = client.get(f"/api/jobs/{job_id}/score").json()["score_doc"]
        bad = client.post(
            f"/api/jobs/{job_id}/score/ops",
            json={"ops": [{"op": "set_metadata", "title": "Should not apply"}, {"op": "add_note", "measure": 1, "onset_q": 0, "dur_q": 0.3125, "pitch": 60}]},
        )
        assert bad.status_code == 422
        assert "Operation #2" in bad.json()["detail"]
        after = client.get(f"/api/jobs/{job_id}/score").json()["score_doc"]
        assert after["title"] == before["title"]

        # The regenerated score map and Sargam view reflect the edits.
        score_map = client.get(f"/api/jobs/{job_id}/files/score_map").json()
        assert {n["pitch"] for n in score_map["written_notes"]} == {62, 64, 67, 72}
        assert client.get(f"/api/jobs/{job_id}/sargam").status_code == 200
    finally:
        _cleanup(client, job_id)


def test_put_score_replaces_document_and_validates(client):
    job = _make_template(client, template_id="solo_melody", title="Put test", measures=1)
    job_id = job["id"]
    try:
        res = client.post(
            f"/api/jobs/{job_id}/score/ops",
            json={"ops": [{"op": "add_note", "measure": 1, "staff": 0, "onset_q": 0, "dur_q": 1, "pitch": 67}]},
        )
        assert res.status_code == 200
        doc = res.json()["score_doc"]
        doc["title"] = "Replaced title"
        doc["tempo"] = 112.0
        put = client.put(f"/api/jobs/{job_id}/score", json={"score_doc": doc})
        assert put.status_code == 200, put.text
        assert put.json()["score_doc"]["title"] == "Replaced title"
        assert put.json()["job"]["title"] == "Replaced title"
        assert put.json()["timeline"]["bpm"] == 112.0
        assert "<per-minute>112</per-minute>" in put.json()["musicxml"]

        # Broken document (gap in a voice) is rejected.
        broken = res.json()["score_doc"]
        broken["title"] = "Broken"
        voice = broken["parts"][0]["measures"][0]["voices"][0]
        voice["notes"][0]["dur_q"] = 0.5
        bad = client.put(f"/api/jobs/{job_id}/score", json={"score_doc": broken})
        assert bad.status_code == 422
        assert "Invalid score document" in bad.json()["detail"]
        assert client.get(f"/api/jobs/{job_id}/score").json()["score_doc"]["title"] == "Replaced title"

        missing = client.put(f"/api/jobs/{job_id}/score", json={"nope": True})
        assert missing.status_code == 400
    finally:
        _cleanup(client, job_id)


def test_imported_score_derives_editable_document(client, tmp_path):
    # Build a MusicXML file from a template to import as a normal score job.
    import sys
    from pathlib import Path

    engine_root = Path(__file__).resolve().parents[2] / "engine"
    if str(engine_root) not in sys.path:
        sys.path.insert(0, str(engine_root))
    from sc_engine.score_ops import template_doc
    from sc_engine.score_xml import doc_to_musicxml

    xml_text = doc_to_musicxml(template_doc("piano_sketch", title="Imported Sketch"))
    res = client.post(
        "/api/jobs/import",
        files={"file": ("sketch.musicxml", xml_text.encode("utf-8"), "application/xml")},
        data={"title": "Imported Sketch"},
    )
    assert res.status_code == 201, res.text
    job = res.json()
    job_id = job["id"]
    try:
        assert job["source_kind"] == "import"
        score = client.get(f"/api/jobs/{job_id}/score").json()
        doc = score["score_doc"]
        assert doc["source"]["kind"] == "import"
        assert doc["parts"][0]["instrument"] == "piano"
        written = [n for m in doc["parts"][0]["measures"] for v in m["voices"] for n in v["notes"] if not n.get("rest")]
        score_map = client.get(f"/api/jobs/{job_id}/files/score_map").json()
        assert len(written) == len(score_map["written_notes"])
        # The derived document is persisted so subsequent reads are stable.
        assert client.get(f"/api/jobs/{job_id}/files/score_doc").status_code == 200

        # Edit a detected/imported written note directly.
        target = written[0]
        edit = client.post(
            f"/api/jobs/{job_id}/score/ops",
            json={"ops": [
                {"op": "set_pitch", "note_id": target["id"], "pitch": target["pitch"] + 2},
                {"op": "toggle_articulation", "note_id": target["id"], "articulation": "tenuto"},
            ]},
        )
        assert edit.status_code == 200, edit.text
        assert edit.json()["score_doc"]["parts"][0]["measures"][0]["voices"][0]["notes"]
        edited_xml = client.get(f"/api/jobs/{job_id}/files/musicxml").text
        assert "<tenuto/>" in edited_xml

        # Re-engraving from detection settings still works and refreshes the score document.
        reengrave = client.post(f"/api/jobs/{job_id}/reengrave", json={"settings": {"key": "D major"}})
        assert reengrave.status_code == 200, reengrave.text
        refreshed = client.get(f"/api/jobs/{job_id}/score").json()["score_doc"]
        assert refreshed["key"] == "D major"
        refreshed_written = [n for m in refreshed["parts"][0]["measures"] for v in m["voices"] for n in v["notes"] if not n.get("rest")]
        assert len(refreshed_written) == len(reengrave.json()["score_map"]["written_notes"])
    finally:
        _cleanup(client, job_id)


def test_score_endpoints_404_for_unknown_job(client):
    assert client.get("/api/jobs/does-not-exist/score").status_code == 404
    assert client.post("/api/jobs/does-not-exist/score/ops", json={"ops": []}).status_code == 404
    assert client.put("/api/jobs/does-not-exist/score", json={"score_doc": {}}).status_code == 404


def test_template_catalogue_exposes_transposition_and_challenge_contract(client):
    data = client.get("/api/templates").json()
    for template in data["templates"]:
        assert template["schema_version"] == "1.0.0"
        assert "challenge" in template
        assert template["layout_presets"]["systems_per_view"] == 3
    assert any(t["challenge"] for t in data["templates"])
    instruments = {i["id"]: i for i in data["instruments"]}
    assert instruments["clarinet"]["transpose"] == -2
    assert instruments["clarinet"]["transposing"] is True
    assert instruments["piano"]["transpose"] == 0
    assert instruments["piano"]["transposing"] is False


def _meter_change_musicxml():
    from music21 import key, meter, note, stream, tempo

    score = stream.Score()
    part = stream.Part()
    first = stream.Measure(number=1)
    first.insert(0, meter.TimeSignature("3/4"))
    first.insert(0, tempo.MetronomeMark(number=90))
    first.insert(0, key.Key("G"))
    first.append(note.Note("G4", quarterLength=1))
    first.append(note.Note("B4", quarterLength=2))
    second = stream.Measure(number=2)
    second.insert(0, meter.TimeSignature("11/8"))  # unsupported -> import warning
    second.append(note.Note("D5", quarterLength=1))
    second.append(note.Note("G4", quarterLength=1))
    part.append(first)
    part.append(second)
    score.append(part)
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "meter.musicxml"
        score.write("musicxml", fp=str(path))
        return path.read_bytes()


def test_score_warnings_are_measure_indexed_and_survive_edits(client):
    """Unsupported import data must never disappear silently (Lane A gate)."""
    res = client.post(
        "/api/jobs/import",
        files={"file": ("meter.musicxml", _meter_change_musicxml(), "application/xml")},
    )
    assert res.status_code == 201, res.text
    job_id = res.json()["id"]
    try:
        score = client.get(f"/api/jobs/{job_id}/score").json()
        warnings = score["score_warnings"]
        assert warnings, "import warning must reach the score API"
        meter_warning = next(w for w in warnings if "Meter change at measure 2" in w["message"])
        assert meter_warning["measure"] == 2
        assert meter_warning["kind"] == "import"
        assert meter_warning["message"] in score["warnings"]

        # A later score edit rewrites notation_warnings; import warnings must persist.
        doc = score["score_doc"]
        edit = client.post(
            f"/api/jobs/{job_id}/score/ops",
            json={"ops": [{"op": "set_metadata", "title": "Warnings after edit"}]},
        )
        assert edit.status_code == 200, edit.text
        assert "score_warnings" in edit.json()
        assert any(w["measure"] == 2 and w["kind"] == "import" for w in edit.json()["score_warnings"])
        again = client.get(f"/api/jobs/{job_id}/score").json()
        assert any(w["measure"] == 2 and w["kind"] == "import" for w in again["score_warnings"])
        assert again["score_doc"]["title"] == "Warnings after edit"
    finally:
        _cleanup(client, job_id)
