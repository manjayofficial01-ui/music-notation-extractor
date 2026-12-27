"""Engraving style API: presets, page-accurate proof and preflight in responses."""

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


def test_presets_exposed_in_health_and_templates(client):
    health = client.get("/api/health").json()
    assert {"publication", "manuscript", "practice", "lead_sheet"} <= set(health["score_engine"]["engraving_presets"])
    data = client.get("/api/templates").json()
    presets = {p["id"]: p for p in data["engraving_presets"]}
    assert presets["manuscript"]["style"]["measures_per_system"] == 2
    assert presets["publication"]["style"]["page_size"] == "A4"
    assert data["templates"][0]["layout_presets"]["editable"] is True


def test_score_response_carries_style_and_preflight(client):
    job = _make_template(client, title="Engraving API test")
    job_id = job["id"]
    try:
        score = client.get(f"/api/jobs/{job_id}/score").json()
        assert score["engraving_style"]["preset"] == "publication"
        assert score["preflight"]["ready"] is True
        assert isinstance(score["preflight"]["findings"], list)
    finally:
        _cleanup(client, job_id)


def test_engraved_proof_is_page_accurate_and_matches_pdf_source(client):
    job = _make_template(client, title="Proof Test", measures=6)
    job_id = job["id"]
    try:
        meta = client.post(
            f"/api/jobs/{job_id}/score/ops",
            json={"ops": [{"op": "set_metadata", "composer": "A. Musician"}]},
        )
        assert meta.status_code == 200, meta.text
        res = client.get(f"/api/jobs/{job_id}/engraved")
        assert res.status_code == 200, res.text
        proof = res.json()
        assert proof["page_count"] >= 1
        assert proof["pages"][0].startswith("<svg")
        assert "Proof Test" in proof["pages"][0]
        assert "A. Musician" in proof["pages"][0]
        assert proof["preflight"]["counts"]["errors"] == 0
    finally:
        _cleanup(client, job_id)


def test_style_op_updates_exports_and_proof(client):
    job = _make_template(client, title="Style Op Test", measures=8)
    job_id = job["id"]
    try:
        res = client.post(
            f"/api/jobs/{job_id}/score/ops",
            json={"ops": [{"op": "set_engraving_style", "style": {"preset": "manuscript", "page_size": "Letter"}}]},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["engraving_style"]["measures_per_system"] == 2
        assert body["engraving_style"]["page_size"] == "Letter"
        assert body["engraving_style"]["show_metronome_marks"] is False
        assert "<defaults>" in body["musicxml"]
        assert body["musicxml"].count('<print new-system="yes"/>') >= 3
        assert body["exports"]["pdf"]["ok"]

        proof = client.get(f"/api/jobs/{job_id}/engraved").json()
        assert proof["page_size"] == "Letter"
        assert proof["engraving_style"]["measures_per_system"] == 2
    finally:
        _cleanup(client, job_id)


def test_invalid_style_values_are_clamped_not_rejected(client):
    job = _make_template(client)
    job_id = job["id"]
    try:
        res = client.post(
            f"/api/jobs/{job_id}/score/ops",
            json={"ops": [{"op": "set_engraving_style", "style": {"margin_top": 999, "measures_per_system": -2}}]},
        )
        assert res.status_code == 200, res.text
        style = res.json()["engraving_style"]
        assert style["margin_top"] == 45.0
        assert style["measures_per_system"] == 1
    finally:
        _cleanup(client, job_id)
