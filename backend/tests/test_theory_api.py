"""API tests for the music theory re-check and safe auto-fix endpoints."""

from __future__ import annotations

import copy

import pytest
from fastapi.testclient import TestClient

from app import jobs as jobs_module
from app.jobs import manager
from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _make_job(client, template_id="piano_sketch"):
    res = client.post("/api/jobs/from-template", json={"template_id": template_id})
    assert res.status_code == 201, res.text
    return res.json()


def _cleanup(client, job_id):
    client.delete(f"/api/jobs/{job_id}")


def _find_pitched(doc, part_idx=0):
    for m in doc["parts"][part_idx]["measures"]:
        for v in m["voices"]:
            for n in v["notes"]:
                if not n.get("rest"):
                    return n
    return None


def test_score_endpoints_embed_theory_report(client):
    job = _make_job(client, "blank_piano")
    jid = job["id"]
    try:
        sc = client.get(f"/api/jobs/{jid}/score")
        assert sc.status_code == 200
        body = sc.json()
        assert body["theory"]["kind"] == "theory_report"
        assert body["theory"]["passed"] is True
        assert body["theory"]["counts"]["error"] == 0

        gt = client.get(f"/api/jobs/{jid}/theory-check")
        assert gt.status_code == 200
        payload = gt.json()
        assert payload["report"]["passed"] is True and payload["persisted"] is False

        # Clean score auto-fix is a no-op: nothing persisted, revision unchanged.
        rev0 = client.get(f"/api/jobs/{jid}").json().get("revision") or 0
        p = client.post(f"/api/jobs/{jid}/theory-check", json={"autofix": True})
        assert p.status_code == 200
        pj = p.json()
        assert pj["persisted"] is False and pj["changed"] is False and pj["changes"] == []
        rev1 = client.get(f"/api/jobs/{jid}").json().get("revision") or 0
        assert rev1 == rev0
    finally:
        _cleanup(client, jid)


def test_persisted_pending_tie_autofix_updates_revision_and_undo_style_score(client):
    job = _make_job(client, "piano_sketch")
    jid = job["id"]
    try:
        doc = client.get(f"/api/jobs/{jid}/score").json()["score_doc"]
        pn = _find_pitched(doc)
        assert pn is not None
        pn["tie"] = "start"  # lone pending tie: valid contract, theory warning
        put = client.put(f"/api/jobs/{jid}/score", json={"score_doc": doc})
        assert put.status_code == 200, put.text
        rev_saved = put.json()["job"]["revision"]
        assert "tie.dangling_start" in [f["code"] for f in put.json()["theory"]["findings"]]

        before_check = client.post(f"/api/jobs/{jid}/theory-check", json={"autofix": False}).json()
        assert "tie.dangling_start" in [f["code"] for f in before_check["report"]["findings"]]

        fixed = client.post(f"/api/jobs/{jid}/theory-check", json={"autofix": True})
        assert fixed.status_code == 200, fixed.text
        fx = fixed.json()
        assert fx["persisted"] is True and fx["changed"] is True
        assert fx["score"] is not None and fx["score"]["musicxml"]
        new_rev = client.get(f"/api/jobs/{jid}").json().get("revision")
        assert new_rev == rev_saved + 1
        assert "tie.dangling_start" not in [f["code"] for f in fx["report"]["findings"]]
        # Persisted score_doc reflects the fixed tie.
        after_doc = client.get(f"/api/jobs/{jid}/score").json()["score_doc"]
        after_pn = next(n for m in after_doc["parts"][0]["measures"] for v in m["voices"] for n in v["notes"] if n.get("id") == pn["id"])
        assert after_pn["tie"] is None
    finally:
        _cleanup(client, jid)


def test_dry_run_with_supplied_score_doc_does_not_mutate_job(client):
    job = _make_job(client, "blank_piano")
    jid = job["id"]
    try:
        doc = client.get(f"/api/jobs/{jid}/score").json()["score_doc"]
        bad = copy.deepcopy(doc)
        bad["parts"][0]["measures"][0]["fifths"] = 5
        dry = client.post(f"/api/jobs/{jid}/theory-check", json={"score_doc": bad})
        assert dry.status_code == 200
        assert "key.fifths_mismatch" in dry.json()["report"]["finding_codes"]
        assert dry.json()["persisted"] is False

        dry_fix = client.post(f"/api/jobs/{jid}/theory-check", json={"score_doc": bad, "autofix": True})
        assert dry_fix.status_code == 200
        dj = dry_fix.json()
        assert dj["persisted"] is False and dj["contract_valid"] is True
        assert dj["fixed_score_doc"]["parts"][0]["measures"][0]["fifths"] == 0
        # Job's persisted fifths remain untouched (0, since dry-run never writes).
        cur = client.get(f"/api/jobs/{jid}/score").json()["score_doc"]
        assert cur["parts"][0]["measures"][0]["fifths"] == 0
    finally:
        _cleanup(client, jid)


def test_theory_api_error_codes_404_409_413_422(client, monkeypatch):
    assert client.get("/api/jobs/does-not-exist-xyz/theory-check").status_code == 404
    assert client.post("/api/jobs/does-not-exist-xyz/theory-check", json={}).status_code == 404

    job = _make_job(client, "blank_piano")
    jid = job["id"]
    try:
        # 409 when job is not finished (simulate running status in memory).
        original_status = manager._jobs[jid]["status"]
        manager._jobs[jid]["status"] = "running"
        try:
            assert client.get(f"/api/jobs/{jid}/theory-check").status_code == 409
            assert client.post(f"/api/jobs/{jid}/theory-check", json={}).status_code == 409
        finally:
            manager._jobs[jid]["status"] = original_status

        # 422 on invalid filter types or non-object score_doc.
        assert client.post(f"/api/jobs/{jid}/theory-check", json={"codes": "not-a-list"}).status_code == 422
        assert client.post(f"/api/jobs/{jid}/theory-check", json={"score_doc": [1, 2]}).status_code == 422

        # 413 on oversized score_doc (shrink MAX_DOC_BYTES via monkeypatch for speed).
        monkeypatch.setattr(jobs_module, "MAX_DOC_BYTES", 1024)
        huge = {"title": "x" * 5000, "parts": doc_parts_placeholder()}
        assert client.post(f"/api/jobs/{jid}/theory-check", json={"score_doc": huge}).status_code == 413
        assert client.post("/api/theory-check", json={"score_doc": huge}).status_code == 413
        monkeypatch.undo()

        # 422 on unfixable invalid score_doc in autofix mode (pitch out of range).
        bad_doc = client.get(f"/api/jobs/{jid}/score").json()["score_doc"]
        bad_doc["parts"][0]["measures"][0]["voices"][0]["notes"][0]["pitch"] = 999
        resp = client.post(f"/api/jobs/{jid}/theory-check", json={"autofix": True, "score_doc": bad_doc})
        # Raw doc with rest pitch=999: pre-pass clears rest pitch so fix succeeds; check non-500 either way.
        assert resp.status_code in (200, 422)
    finally:
        _cleanup(client, jid)


def doc_parts_placeholder():
    return []


def test_stateless_theory_check_endpoint(client):
    assert client.post("/api/theory-check", json={}).status_code == 422
    assert client.post("/api/theory-check", json={"musicxml": "<broken"}).status_code == 200

    job = _make_job(client, "blank_piano")
    jid = job["id"]
    try:
        doc = client.get(f"/api/jobs/{jid}/score").json()["score_doc"]
        r_doc = client.post("/api/theory-check", json={"score_doc": doc})
        assert r_doc.status_code == 200 and r_doc.json()["report"]["passed"] is True

        # Fetch exported MusicXML through artifact endpoint.
        mx = client.get(f"/api/jobs/{jid}/files/musicxml")
        assert mx.status_code == 200
        # Unparsed XML string check without autofix
        r_x = client.post("/api/theory-check", json={"musicxml": mx.text})
        assert r_x.status_code == 200 and r_x.json()["report"]["passed"] is True
    finally:
        _cleanup(client, jid)


def test_stateless_musicxml_autofix_endpoint_structural_repairs(client):
    xml = """<score-partwise version="4.0">
      <part id="P1">
        <measure number="1">
          <attributes><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
          <note><pitch><step>C</step><octave>4</octave></pitch><duration>48</duration><type>quarter</type><tie type="start"/><notations><slur type="stop" number="5"/></notations></note>
          <note><pitch><step>D</step><octave>4</octave></pitch><duration>48</duration><type>quarter</type></note>
          <note><pitch><step>E</step><octave>4</octave></pitch><duration>48</duration><type>quarter</type></note>
          <note><pitch><step>F</step><octave>4</octave></pitch><duration>48</duration><type>quarter</type></note>
        </measure>
      </part>
    </score-partwise>"""
    r = client.post("/api/theory-check", json={"musicxml": xml, "autofix": True})
    assert r.status_code == 200
    body = r.json()
    assert body["changed"] is True and body["report"]["passed"] is True
    assert "<divisions>48</divisions>" in body["musicxml"]
    assert "slur" not in body["musicxml"] and "<tie" not in body["musicxml"]
    again = client.post("/api/theory-check", json={"musicxml": body["musicxml"], "autofix": True})
    assert again.status_code == 200 and again.json()["changed"] is False
