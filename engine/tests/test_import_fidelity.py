"""MusicXML import fidelity: multi-part, hairpins, dynamics, slurs and spelling."""

from __future__ import annotations

import json
import warnings
import zipfile
from xml.etree import ElementTree as ET

from music21 import converter

from sc_engine import theory_check
from sc_engine.importing import import_score_file
from sc_engine.schema import ScoreSettings
from sc_engine.score_doc import normalize_score_doc, validate_score_doc
from sc_engine.score_xml import doc_to_musicxml


def _rich_source_doc() -> dict:
    return {
        "title": "Ensemble round trip",
        "key": "C major",
        "time_signature": "4/4",
        "tempo": 100,
        "parts": [
            {
                "id": "P1",
                "name": "Piano",
                "instrument": "piano",
                "transpose": 0,
                "staves": [{"id": "RH", "clef": "treble"}, {"id": "LH", "clef": "bass"}],
                "measures": [
                    {
                        "meter": "4/4", "key": "C major", "fifths": 0, "length_q": 4.0,
                        "chords": [{"beat": 0.0, "symbol": "Cmaj7"}],
                        "dynamics": [{"beat": 0.0, "mark": "p", "staff": 0}],
                        "hairpins": [{"type": "crescendo", "beat": 0.5, "end_beat": 3.5, "staff": 0}],
                        "directions": [{"beat": 0.0, "text": "espress.", "style": "words", "staff": 0}],
                        "voices": [
                            {
                                "staff": 0, "voice": 1,
                                "notes": [
                                    {"id": "p1", "onset_q": 0.0, "dur_q": 1.0, "pitch": 67, "spelled": "G4", "articulations": ["staccato"], "lyric": "sing"},
                                    {"id": "p2", "onset_q": 1.0, "dur_q": 3.0, "pitch": 73, "spelled": "Db5", "tie": "start"},
                                ],
                            },
                            {
                                "staff": 0, "voice": 2,
                                "notes": [
                                    {"id": "p1r", "rest": True, "onset_q": 0.0, "dur_q": 4.0},
                                ],
                            },
                            {
                                "staff": 1, "voice": 1,
                                "notes": [
                                    {"id": "p3", "onset_q": 0.0, "dur_q": 4.0, "pitch": 48, "spelled": "C3", "articulations": ["fermata"]},
                                ],
                            },
                        ],
                    },
                    {
                        "meter": "4/4", "key": "C major", "fifths": 0, "length_q": 4.0,
                        "chords": [{"beat": 0.0, "symbol": "G7/B"}],
                        "dynamics": [{"beat": 0.0, "mark": "ff", "staff": 1}],
                        "hairpins": [{"type": "diminuendo", "beat": 0.0, "end_beat": 4.0, "staff": 1}],
                        "voices": [
                            {
                                "staff": 0, "voice": 1,
                                "notes": [
                                    {"id": "p4", "onset_q": 0.0, "dur_q": 2.0, "pitch": 73, "spelled": "Db5", "tie": "stop"},
                                    {"id": "p5", "onset_q": 2.0, "dur_q": 2.0, "pitch": 78, "spelled": "F#5"},
                                ],
                            },
                            {
                                "staff": 1, "voice": 1,
                                "notes": [
                                    {"id": "p6", "onset_q": 0.0, "dur_q": 4.0, "pitch": 43, "spelled": "G2"},
                                ],
                            },
                        ],
                    },
                ],
            },
            {
                "id": "P2",
                "name": "Clarinet in Bb",
                "abbreviation": "Cl.",
                "instrument": "clarinet",
                "transpose": -2,
                "measures": [
                    {
                        "meter": "4/4", "key": "D major", "fifths": 2, "length_q": 4.0,
                        "dynamics": [{"beat": 0.0, "mark": "mp"}],
                        "voices": [
                            {
                                "staff": 0, "voice": 1,
                                "notes": [
                                    {"id": "c1", "onset_q": 0.0, "dur_q": 4.0, "pitch": 62, "spelled": "D4"},
                                ],
                            },
                        ],
                    },
                    {
                        "meter": "4/4", "key": "D major", "fifths": 2, "length_q": 4.0,
                        "voices": [
                            {
                                "staff": 0, "voice": 1,
                                "notes": [
                                    {"id": "c2", "onset_q": 0.0, "dur_q": 4.0, "pitch": 69, "spelled": "A4"},
                                ],
                            },
                        ],
                    },
                ],
            },
        ],
        "slurs": [{"id": "s1", "part": "P1", "from": "p1", "to": "p2"}],
    }


def test_multi_part_musicxml_roundtrip_preserves_all_notation(tmp_path):
    src = normalize_score_doc(_rich_source_doc())
    validate_score_doc(src)
    xml_path = tmp_path / "ensemble.musicxml"
    xml_path.write_text(doc_to_musicxml(src), encoding="utf-8")

    res = import_score_file(xml_path, tmp_path / "imp1")
    assert res["report"]["score_engine"]["mode"] == "native_musicxml"
    assert res["report"]["notation"]["native_musicxml_doc"] is True
    assert res["report"]["artifacts"]["score_doc"] == "score_doc.json"

    doc = json.loads((tmp_path / "imp1" / "score_doc.json").read_text(encoding="utf-8"))
    validate_score_doc(doc)
    theory_rep = theory_check.check_score_theory(doc, include_advisory=False)
    assert theory_rep["passed"], theory_rep["findings"]

    assert len(doc["parts"]) == 2
    p1, p2 = doc["parts"]
    assert p1["name"] == "Piano" and len(p1["staves"]) == 2
    assert p1["staves"][0]["clef"] == "treble" and p1["staves"][1]["clef"] == "bass"
    assert p2["name"] == "Clarinet in Bb" and p2["transpose"] == -2
    # Written keys for each part preserved alongside concert alignment
    assert p1["measures"][0]["key"] == "C major" and p2["measures"][0]["key"] == "D major"
    assert p1["measures"][1]["key"] == "C major" and p2["measures"][1]["key"] == "D major"

    # Hairpins, dynamics, text directions preserved
    hp0 = p1["measures"][0]["hairpins"]
    hp1 = p1["measures"][1]["hairpins"]
    assert [(h["type"], h["beat"], h["end_beat"]) for h in hp0] == [("crescendo", 0.5, 3.5)]
    assert [(h["type"], h["beat"], h["end_beat"]) for h in hp1] == [("diminuendo", 0.0, 4.0)]
    assert hp1[0]["staff"] == 1
    dyn_marks = [d["mark"] for m in p1["measures"] for d in m["dynamics"]]
    assert "p" in dyn_marks and "ff" in dyn_marks
    assert any(d["text"] == "espress." for d in p1["measures"][0]["directions"])

    # Slurs, ties, enharmonic spelling, chord symbols, lyrics, articulations
    assert len(doc["slurs"]) == 1 and doc["slurs"][0]["part"] == "P1"
    notes_flat = [(m_i, n) for m_i, m in enumerate(p1["measures"]) for v in m["voices"] for n in v["notes"] if not n.get("rest")]
    db_notes = [n for _, n in notes_flat if n["pitch"] == 73]
    assert all(n["spelled"] == "Db5" for n in db_notes)
    assert any(n["spelled"] == "F#5" for _, n in notes_flat)
    assert any(n["tie"] == "start" for n in db_notes) and any(n["tie"] == "stop" for n in db_notes)
    chords = [c["symbol"] for m in p1["measures"] for c in m["chords"]]
    assert "Cmaj7" in chords and "G7/B" in chords
    assert any(n.get("lyric") == "sing" for _, n in notes_flat)
    assert any("staccato" in n.get("articulations", []) for _, n in notes_flat)
    assert any("fermata" in n.get("articulations", []) for _, n in notes_flat)

    # Exported MusicXML retains hairpins/dynamics/slurs/transpose and parses in music21
    out_xml = (tmp_path / "imp1" / "score.musicxml").read_text(encoding="utf-8")
    assert "<wedge" in out_xml and "<dynamics>" in out_xml and "<slur" in out_xml and "<transpose>" in out_xml
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        reparsed = converter.parse(str(tmp_path / "imp1" / "score.musicxml"))
    assert not [w for w in caught if "wedge" in str(w.message).lower()]
    # music21 splits a 2-staff piano part into two PartStaffs -> 2 piano staves + 1 clarinet = 3 Part objects
    assert len(reparsed.parts) == 3

    # Round-trip stability: re-importing the exported MusicXML keeps 2 parts & same marks
    res2 = import_score_file(tmp_path / "imp1" / "score.musicxml", tmp_path / "imp2")
    assert res2["report"]["score_engine"]["mode"] == "native_musicxml"
    doc2 = json.loads((tmp_path / "imp2" / "score_doc.json").read_text(encoding="utf-8"))
    assert len(doc2["parts"]) == 2
    assert sum(len(m["hairpins"]) for p in doc2["parts"] for m in p["measures"]) == 2
    assert len(doc2["slurs"]) == 1
    # score_map artifacts consistent and invariant-clean
    score_map = json.loads((tmp_path / "imp1" / "score_map.json").read_text(encoding="utf-8"))
    assert score_map["invariants"]["violations"] == []


def test_cross_bar_hairpin_offsets_and_extra_dynamics(tmp_path):
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Flute</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>8</duration><type>half</type></note>
      <direction placement="below"><direction-type><wedge type="crescendo"/></direction-type></direction>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>8</duration><type>half</type></note>
      <direction placement="below"><direction-type><words>dolce</words></direction-type><offset>-8</offset></direction>
    </measure>
    <measure number="2">
      <note><pitch><step>F</step><octave>5</octave></pitch><duration>8</duration><type>half</type></note>
      <direction placement="below"><direction-type><wedge type="stop"/></direction-type><offset>-4</offset></direction>
      <note><pitch><step>G</step><octave>5</octave></pitch><duration>8</duration><type>half</type></note>
      <direction placement="below"><direction-type><dynamics><fff/></dynamics></direction-type></direction>
      <direction placement="below"><direction-type><wedge type="stop"/></direction-type></direction>
    </measure>
  </part>
</score-partwise>
"""
    xml_path = tmp_path / "wedges.musicxml"
    xml_path.write_text(xml, encoding="utf-8")
    res = import_score_file(xml_path, tmp_path / "w_out")
    doc = json.loads((tmp_path / "w_out" / "score_doc.json").read_text(encoding="utf-8"))
    validate_score_doc(doc)
    m0, m1 = doc["parts"][0]["measures"]
    assert [(h["beat"], h["end_beat"], h["type"]) for h in m0["hairpins"]] == [(2.0, 4.0, "crescendo")]
    assert [(h["beat"], h["end_beat"], h["type"]) for h in m1["hairpins"]] == [(0.0, 1.0, "crescendo")]
    # <offset>-8</offset> at cursor 4.0 (divisions=4 -> -2 quarters) lands dolce at beat 2.0
    assert any(d["text"] == "dolce" and d["beat"] == 2.0 for d in m0["directions"])
    # fff is outside basic 6 dynamics and preserved as text direction
    assert any(d["text"] == "fff" for d in m1["directions"])
    # Unmatched wedge stop is warned about, never crashes import
    assert any("wedge" in w.lower() for w in res["report"]["warnings"])
    out_xml = (tmp_path / "w_out" / "score.musicxml").read_text(encoding="utf-8")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        sc_out = converter.parseData(out_xml, format="musicxml")
    assert not [w for w in caught if "wedge" in str(w.message).lower()]
    assert len(list(sc_out.recurse().getElementsByClass("DynamicWedge"))) == 2


def test_mxl_native_import_preserves_parts(tmp_path):
    src = normalize_score_doc(_rich_source_doc())
    xml_text = doc_to_musicxml(src)
    mxl_path = tmp_path / "ensemble.mxl"
    container_xml = """<?xml version="1.0" encoding="UTF-8"?>
<container><rootfiles><rootfile full-path="score.musicxml" media-type="application/vnd.recordare.musicxml+xml"/></rootfiles></container>"""
    with zipfile.ZipFile(mxl_path, "w") as zf:
        zf.writestr("META-INF/container.xml", container_xml)
        zf.writestr("score.musicxml", xml_text)
    res = import_score_file(mxl_path, tmp_path / "mxl_out")
    assert res["report"]["score_engine"]["mode"] == "native_musicxml"
    doc = json.loads((tmp_path / "mxl_out" / "score_doc.json").read_text(encoding="utf-8"))
    assert len(doc["parts"]) == 2
    assert sum(len(m["hairpins"]) for p in doc["parts"] for m in p["measures"]) == 2


def test_user_meter_override_uses_legacy_override_path(tmp_path):
    xml_path = tmp_path / "override.musicxml"
    xml_path.write_text(doc_to_musicxml(normalize_score_doc(_rich_source_doc())), encoding="utf-8")
    settings = ScoreSettings(time_signature="3/4")
    res = import_score_file(xml_path, tmp_path / "ov_out", settings=settings)
    assert res["report"]["settings"]["time_signature"] == "3/4"
    grid = json.loads((tmp_path / "ov_out" / "beat_grid.json").read_text(encoding="utf-8"))
    assert grid["meter"] == "3/4"
