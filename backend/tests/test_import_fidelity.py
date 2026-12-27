"""API tests: multi-part MusicXML imports keep notation in Studio score_doc."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def test_multipart_musicxml_import_exposes_full_score_doc_in_studio(client):
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Flute</part-name></score-part>
    <score-part id="P2"><part-name>Cello</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>4</divisions><key><fifths>1</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <direction placement="below"><direction-type><dynamics><mp/></dynamics></direction-type></direction>
      <direction placement="below"><direction-type><wedge type="crescendo"/></direction-type></direction>
      <note><pitch><step>F</step><alter>1</alter><octave>5</octave></pitch><duration>16</duration><type>whole</type>
        <notations><slur type="start" number="1"/></notations></note>
      <direction placement="below"><direction-type><wedge type="stop"/></direction-type><offset>16</offset></direction>
    </measure>
    <measure number="2">
      <note><pitch><step>G</step><octave>5</octave></pitch><duration>16</duration><type>whole</type>
        <notations><slur type="stop" number="1"/></notations></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>4</divisions><key><fifths>1</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>F</sign><line>4</line></clef></attributes>
      <note><pitch><step>C</step><octave>3</octave></pitch><duration>16</duration><type>whole</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>D</step><octave>3</octave></pitch><duration>16</duration><type>whole</type></note>
    </measure>
  </part>
</score-partwise>
"""
    # Note: <offset>16</offset> at cursor 16 ticks (divisions 4 -> 4 quarters) would stop after bar end;
    # instead use no offset after full-bar note: cursor is already at bar end (4.0).
    xml = xml.replace("<offset>16</offset>", "")
    res = client.post(
        "/api/jobs/import",
        files={"file": ("duet.musicxml", xml.encode("utf-8"), "application/xml")},
        data={"title": "Flute Cello Duet"},
    )
    assert res.status_code == 201, res.text
    jid = res.json()["id"]
    try:
        r = client.get(f"/api/jobs/{jid}/score")
        assert r.status_code == 200, r.text
        data = r.json()
        doc = data["score_doc"]
        assert len(doc["parts"]) == 2
        assert [p["name"] for p in doc["parts"]] == ["Flute", "Cello"]
        assert doc["parts"][1]["staves"][0]["clef"] == "bass"
        p1m1 = doc["parts"][0]["measures"][0]
        assert any(d["mark"] == "mp" for d in p1m1["dynamics"])
        assert len(p1m1["hairpins"]) == 1 and p1m1["hairpins"][0]["type"] == "crescendo"
        assert len(doc["slurs"]) == 1
        # score_doc artifact available immediately without a prior edit
        sd = client.get(f"/api/jobs/{jid}/files/score_doc")
        assert sd.status_code == 200
        # Re-check feature confirms imported notation follows theory rules
        tc = client.get(f"/api/jobs/{jid}/theory-check").json()
        assert tc["report"]["passed"] is True
        xml_dl = client.get(f"/api/jobs/{jid}/files/musicxml")
        assert "<part-list>" in xml_dl.text and xml_dl.text.count("<part id=") == 2
    finally:
        client.delete(f"/api/jobs/{jid}")
