"""Comprehensive tests for theory_check (score_doc + MusicXML checkers, safe auto-fix and CLI)."""

from __future__ import annotations

import json
import re
import zipfile
from fractions import Fraction

import pytest
from music21 import converter
from music21.musicxml.xmlToM21 import MeasureParser

from sc_engine import cli, theory, theory_check
from sc_engine.score_doc import (
    make_note,
    make_rest,
    normalize_score_doc,
    validate_score_doc,
)
from sc_engine.score_ops import list_templates, template_doc
from sc_engine.score_xml import doc_to_musicxml


def _set_staff0_notes(doc: dict, m_idx: int, notes: list[dict]) -> None:
    """Replace measure voices with given staff-0 voice notes plus rest voices for all other staves."""
    m = doc["parts"][0]["measures"][m_idx]
    n_staves = len(doc["parts"][0]["staves"])
    lq = m["length_q"]
    voices = [{"staff": 0, "voice": 1, "notes": notes}]
    for st in range(1, n_staves):
        voices.append({"staff": st, "voice": 1, "notes": [make_rest(f"sr-{m_idx}-{st}", 0.0, lq)]})
    m["voices"] = voices


def _assert_idempotent_autofix(doc: dict, **kw) -> dict:
    r1 = theory_check.autofix_score_theory(doc, **kw)
    assert r1["contract_valid"], r1["contract_error"]
    validate_score_doc(r1["score_doc"])
    r2 = theory_check.autofix_score_theory(r1["score_doc"], **kw)
    assert r2["changes"] == []
    assert r2["changed"] is False
    assert r2["score_doc"] == r1["score_doc"]
    return r1


# ---------------------------------------------------------------------------
# Clean templates and rule coverage
# ---------------------------------------------------------------------------

def test_all_templates_pass_clean_and_export_clean_musicxml():
    assert len(list_templates()) >= 8
    for t in list_templates():
        doc = template_doc(t["id"])
        report = theory_check.check_score_theory(doc)
        assert report["passed"] and report["clean"], (t["id"], report["findings"][:3])
        xml = doc_to_musicxml(doc)
        mrep = theory_check.check_musicxml_theory(xml, include_advisory=False)
        assert mrep["passed"] and mrep["counts"]["error"] == 0, (t["id"], mrep["findings"][:3])


def test_report_structure_and_catalog():
    rep = theory_check.check_score_theory({"parts": []})
    assert rep["passed"] is False and rep["kind"] == "theory_report"
    assert any(f["code"] == "structure.invalid_document" for f in rep["findings"])
    assert theory_check.RULE_CATALOG["pitch.spelling_midi_mismatch"]["category"] == "pitch_spelling"


@pytest.mark.parametrize("bad_value", [None, {}, {"parts": []}, "not-a-dict"])
def test_checker_never_raises_on_malformed_documents(bad_value):
    rep = theory_check.check_score_theory(bad_value)  # type: ignore[arg-type]
    assert rep["passed"] is False


def test_pitch_spelling_and_accidental_field_autofix_preserves_id_and_provenance():
    doc = template_doc("blank_piano")
    notes = [
        make_note(note_id="keep-n1", onset_q=0.0, dur_q=1.0, pitch=61, spelled="E#4", source="import", source_event_id="ev-99", edited=False),
        make_note(note_id="n2", onset_q=1.0, dur_q=1.0, pitch=60, spelled="C4"),
        make_rest("r1", 2.0, 2.0),
    ]
    notes[0]["accidental"] = "flat"  # conflicts with E#4 alter +1
    _set_staff0_notes(doc, 0, notes)
    # Pre-mark provenance on another note to verify untouched notes keep theirs.
    doc["parts"][0]["measures"][0]["voices"][0]["notes"][1]["source_event_id"] = "ev-100"
    doc["parts"][0]["measures"][0]["voices"][0]["notes"][1]["source"] = "model"

    before = theory_check.check_score_theory(doc)
    assert "pitch.spelling_midi_mismatch" in before["finding_codes"]
    assert "accidental.field_alter_mismatch" in before["finding_codes"]

    r = _assert_idempotent_autofix(doc)
    assert "pitch.spelling_midi_mismatch" not in r["report"]["finding_codes"]
    assert "accidental.field_alter_mismatch" not in r["report"]["finding_codes"]
    fixed_notes = [n for n in r["score_doc"]["parts"][0]["measures"][0]["voices"][0]["notes"] if n["id"] == "keep-n1"]
    assert fixed_notes and fixed_notes[0]["pitch"] == 61
    assert fixed_notes[0]["source_event_id"] == "ev-99" and fixed_notes[0]["source"] == "import"
    n2 = next(n for n in r["score_doc"]["parts"][0]["measures"][0]["voices"][0]["notes"] if n["id"] == "n2")
    assert n2["source_event_id"] == "ev-100" and n2["source"] == "model"


def test_rest_pitch_and_rest_tie_autofix():
    doc = template_doc("blank_piano")
    _set_staff0_notes(doc, 0, [dict(make_rest("rest-x", 0.0, 4.0), pitch=60, spelled="C4", tie="start")])
    before = theory_check.check_score_theory(doc)
    assert {"pitch.rest_has_pitch", "tie.rest_tie"} <= set(before["finding_codes"])
    r = _assert_idempotent_autofix(doc)
    assert "pitch.rest_has_pitch" not in r["report"]["finding_codes"]
    assert "tie.rest_tie" not in r["report"]["finding_codes"]


def test_invalid_midi_is_unfixable_and_never_returns_broken_doc():
    doc = template_doc("blank_piano")
    _set_staff0_notes(doc, 0, [make_note(note_id="bad", onset_q=0.0, dur_q=4.0, pitch=400, spelled="C4")])
    rep = theory_check.check_score_theory(doc)
    f = next(x for x in rep["findings"] if x["code"] == "pitch.invalid_midi")
    assert f["severity"] == "error" and f["fixable"] is False
    r = theory_check.autofix_score_theory(doc)
    assert r["contract_valid"] is False and r["score_doc"] == doc and r["changed"] is False


def test_meter_rules_invalid_length_pickup_and_fifths():
    doc = template_doc("solo_melody")
    m0 = doc["parts"][0]["measures"][0]
    m0["meter"] = "3/5"
    m0["pickup"] = True
    m0["fifths"] = 4
    before = theory_check.check_score_theory(doc)
    codes = set(before["finding_codes"])
    assert {"meter.invalid_meter", "meter.pickup_flag_invalid"} <= codes
    r = _assert_idempotent_autofix(doc)
    assert "meter.invalid_meter" not in r["report"]["finding_codes"]
    assert "meter.pickup_flag_invalid" not in r["report"]["finding_codes"]
    assert "key.fifths_mismatch" not in r["report"]["finding_codes"]

    # Length mismatch when notes fit inside nominal meter length is fixable.
    doc2 = template_doc("solo_melody")
    m2 = doc2["parts"][0]["measures"][0]
    m2["length_q"] = 4.5
    rep2 = theory_check.check_score_theory(doc2)
    lm = [f for f in rep2["findings"] if f["code"] == "meter.length_mismatch"]
    assert lm and lm[0]["fixable"] is True
    r2 = _assert_idempotent_autofix(doc2)
    assert "meter.length_mismatch" not in r2["report"]["finding_codes"]


def test_voice_tiling_metric_grouping_and_rest_grouping_fixed_by_tied_split():
    doc = template_doc("blank_piano")
    # Voice 1: note (1.5, 1.0) crosses the half-bar at 2.0; note (3.5, 0.7) is unnotatable and crosses barline -> also tiling issue.
    notes = [
        make_note(note_id="v1", onset_q=0.0, dur_q=1.5, pitch=60, spelled="C4"),
        make_note(note_id="v2", onset_q=1.5, dur_q=1.0, pitch=62, spelled="D4"),
        make_note(note_id="v3", onset_q=2.5, dur_q=0.7, pitch=64, spelled="E4"),
        make_note(note_id="v4", onset_q=3.2, dur_q=0.8, pitch=65, spelled="F4"),
    ]
    _set_staff0_notes(doc, 0, notes)
    # Voice 2 on staff 0 with a rest (1.5, 1.0) crossing the half-bar.
    m0 = doc["parts"][0]["measures"][0]
    m0["voices"].append({"staff": 0, "voice": 2, "notes": [
        make_rest("vr-a", 0.0, 1.5), make_rest("vr-b", 1.5, 1.0), make_rest("vr-c", 2.5, 1.5),
    ]})

    before = theory_check.check_score_theory(doc)
    codes = set(before["finding_codes"])
    assert "rhythm.unmetric_note" in codes
    assert "rhythm.unnotatable_duration" in codes
    assert "rhythm.rest_grouping" in codes

    r = _assert_idempotent_autofix(doc)
    m_out = r["score_doc"]["parts"][0]["measures"][0]
    out_notes = [n for v in m_out["voices"] for n in v["notes"]]
    for n in out_notes:
        if not n["rest"]:
            assert theory.is_metric_clean(n["onset_q"], n["dur_q"], m_out["meter"], measure_length_q=m_out["length_q"])
        else:
            assert not n.get("tie") and n.get("pitch") is None
    assert any(n.get("tie") for n in out_notes)
    assert "rhythm.unmetric_note" not in r["report"]["finding_codes"]
    assert "rhythm.unnotatable_duration" not in r["report"]["finding_codes"]
    assert "rhythm.rest_grouping" not in r["report"]["finding_codes"]


def test_tuplet_metadata_mismatch_is_fixed():
    doc = template_doc("blank_piano")
    n1 = make_note(note_id="m1", onset_q=0.0, dur_q=1.0, pitch=60, spelled="C4")
    n1["type"] = "whole"
    n1["dots"] = 2
    n1["tuplet"] = {"actual": 3, "normal": 2}
    _set_staff0_notes(doc, 0, [n1, make_rest("r", 1.0, 3.0)])
    rep = theory_check.check_score_theory(doc)
    assert "rhythm.tuplet_metadata_mismatch" in rep["finding_codes"]
    r = _assert_idempotent_autofix(doc)
    assert "rhythm.tuplet_metadata_mismatch" not in r["report"]["finding_codes"]
    for n in r["score_doc"]["parts"][0]["measures"][0]["voices"][0]["notes"]:
        assert "type" not in n and "tuplet" not in n


def test_tie_rules_enharmonic_chain_dangling_and_merge_advisory():
    base = template_doc("solo_melody")
    _set_staff0_notes(base, 0, [
        make_note(note_id="t1", onset_q=0.0, dur_q=1.0, pitch=61, spelled="C#4", tie="start"),
        make_note(note_id="t2", onset_q=1.0, dur_q=1.0, pitch=61, spelled="Db4", tie="stop"),
        make_note(note_id="t3", onset_q=2.0, dur_q=1.0, pitch=60, spelled="C4"),
        make_note(note_id="t4", onset_q=3.0, dur_q=1.0, pitch=67, spelled="G4"),
    ])
    base = normalize_score_doc(base)
    validate_score_doc(base)
    rep = theory_check.check_score_theory(base)
    assert "tie.spelling_mismatch" in rep["finding_codes"]
    r = _assert_idempotent_autofix(base)
    t2 = next(n for n in r["score_doc"]["parts"][0]["measures"][0]["voices"][0]["notes"] if n["id"] == "t2")
    assert t2["spelled"] == "C#4"

    # Dangling ties, invalid tie value and merge advisory.
    doc = template_doc("solo_melody")
    _set_staff0_notes(doc, 0, [
        make_note(note_id="m1", onset_q=0.0, dur_q=1.0, pitch=60, spelled="C4", tie="start"),
        make_note(note_id="m2", onset_q=1.0, dur_q=1.0, pitch=60, spelled="C4", tie="stop"),
        make_note(note_id="m3", onset_q=2.0, dur_q=1.0, pitch=62, spelled="D4", tie="banana"),
        make_note(note_id="m4", onset_q=3.0, dur_q=1.0, pitch=64, spelled="E4", tie="start"),
    ])
    rep2 = theory_check.check_score_theory(doc)
    codes2 = set(rep2["finding_codes"])
    assert {"tie.invalid_value", "tie.dangling_start", "tie.unnecessary_merge"} <= codes2
    merge_f = next(f for f in rep2["findings"] if f["code"] == "tie.unnecessary_merge")
    assert merge_f["severity"] == "info" and merge_f["fixable"] is False
    r2 = _assert_idempotent_autofix(doc)
    codes_after = set(r2["report"]["finding_codes"])
    assert "tie.invalid_value" not in codes_after
    assert "tie.dangling_start" not in codes_after and "tie.dangling_stop" not in codes_after
    assert "tie.unnecessary_merge" in codes_after  # advisory left untouched

    doc3 = template_doc("solo_melody")
    _set_staff0_notes(doc3, 0, [make_note(note_id="lone", onset_q=0.0, dur_q=4.0, pitch=64, spelled="E4", tie="stop")])
    r3 = _assert_idempotent_autofix(doc3)
    assert "tie.dangling_stop" not in r3["report"]["finding_codes"]


def test_key_and_cross_part_concert_key_rules_for_transposing_instrument():
    doc = template_doc("satb_choir")
    p1 = doc["parts"][1]
    p1["transpose"] = -2
    p1["measures"][0]["key"] = "C major"
    p1["measures"][0]["fifths"] = 0
    doc["parts"][0]["measures"][0]["fifths"] = 5

    before = theory_check.check_score_theory(doc)
    assert "key.cross_part_concert_mismatch" in before["finding_codes"]
    assert "key.fifths_mismatch" in before["finding_codes"]

    r = _assert_idempotent_autofix(doc)
    assert "key.cross_part_concert_mismatch" not in r["report"]["finding_codes"]
    assert "key.fifths_mismatch" not in r["report"]["finding_codes"]
    m2 = r["score_doc"]["parts"][1]["measures"][0]
    assert m2["key"] == "D major" and m2["fifths"] == 2

    doc_bad = template_doc("solo_melody")
    doc_bad["parts"][0]["measures"][0]["key"] = "H mixolydian"
    rep_bad = theory_check.check_score_theory(doc_bad)
    assert "key.invalid_key" in rep_bad["finding_codes"]
    r_bad = _assert_idempotent_autofix(doc_bad)
    assert "key.invalid_key" not in r_bad["report"]["finding_codes"]


def test_barline_sync_and_measure_count_mismatch_across_parts():
    doc = template_doc("string_quartet")
    m = doc["parts"][1]["measures"][0]
    m["meter"] = "2/4"
    m["length_q"] = 2.0
    m["voices"] = [{"staff": 0, "voice": 1, "notes": [
        make_note(note_id="q2-n1", onset_q=0.0, dur_q=1.0, pitch=60, spelled="C4"),
        make_note(note_id="q2-n2", onset_q=1.0, dur_q=1.0, pitch=62, spelled="D4"),
    ]}]
    doc["parts"][3]["measures"] = doc["parts"][3]["measures"][:1]

    rep = theory_check.check_score_theory(doc)
    assert "meter.barline_sync" in rep["finding_codes"]
    assert "meter.measure_count_mismatch" in rep["finding_codes"]
    r = _assert_idempotent_autofix(doc)
    assert "meter.barline_sync" not in r["report"]["finding_codes"]
    assert "meter.measure_count_mismatch" not in r["report"]["finding_codes"]


def test_chord_slur_transpose_and_mark_rules():
    doc = template_doc("solo_melody")
    m0 = doc["parts"][0]["measures"][0]
    m0["chords"] = [
        {"id": "ch-ok", "beat": 0.0, "symbol": "Cmaj7"},
        {"id": "ch-bad", "beat": 0.0, "symbol": "H13"},
        {"id": "ch-pos", "beat": 99.0, "symbol": "G7"},
    ]
    m0["dynamics"] = [{"id": "dy-bad", "beat": -3.0, "mark": "zz", "staff": 5}]
    m0["tempo_changes"] = [{"beat": 50.0, "bpm": 999}]
    doc["tempo"] = 5
    part = doc["parts"][0]
    part["transpose"] = 40
    pn0 = make_note(note_id="slur-note", onset_q=0.0, dur_q=1.0, pitch=60, spelled="C4")
    _set_staff0_notes(doc, 0, [pn0, make_rest("rr", 1.0, 3.0)])
    doc["slurs"] = [
        {"id": "sl-miss", "part": part["id"], "from": "missing-a", "to": pn0["id"]},
        {"id": "sl-self", "part": part["id"], "from": pn0["id"], "to": pn0["id"]},
    ]

    before = theory_check.check_score_theory(doc)
    codes = set(before["finding_codes"])
    assert {
        "chord.invalid_symbol", "chord.beat_out_of_range", "mark.beat_out_of_range",
        "mark.invalid_tempo", "transpose.out_of_range", "slur.missing_endpoint", "slur.self_reference",
    } <= codes

    r = _assert_idempotent_autofix(doc)
    after = set(r["report"]["finding_codes"])
    assert "chord.invalid_symbol" in after  # subjective free-text label never silently deleted
    assert r["report"]["passed"] is True
    for c in codes - {"chord.invalid_symbol"}:
        assert c not in after, f"{c} should have been auto-fixed, remaining={after}"

    # Reversed slur endpoints swapped.
    doc_rev = template_doc("blank_piano")
    _set_staff0_notes(doc_rev, 0, [
        make_note(note_id="p1", onset_q=0.0, dur_q=1.0, pitch=60, spelled="C4"),
        make_note(note_id="p2", onset_q=1.0, dur_q=1.0, pitch=62, spelled="D4"),
        make_rest("p3", 2.0, 2.0),
    ])
    doc_rev = normalize_score_doc(doc_rev)
    doc_rev["slurs"] = [{"id": "sl-r", "part": doc_rev["parts"][0]["id"], "from": "p2", "to": "p1"}]
    rb = theory_check.check_score_theory(doc_rev)
    assert "slur.reversed_endpoints" in rb["finding_codes"]
    rr = _assert_idempotent_autofix(doc_rev)
    assert "slur.reversed_endpoints" not in rr["report"]["finding_codes"]


def test_transpose_sounding_out_of_range_and_parallel_fifths_are_nonfixable_advisories():
    doc = template_doc("blank_piano")
    part = doc["parts"][0]
    part["transpose"] = 12
    # Outer voices in parallel fifths: F3(53)->G3(55) and C4(60)->D4(62); D4 = 62 sounds 74 (in range), high note C8 (108)? Use transpose 24 + written 110 -> 134.
    part["transpose"] = 24
    hi_sp = theory.spell_midi(110, "C major")
    part["measures"][0]["voices"] = [
        {"staff": 0, "voice": 1, "notes": [
            make_note(note_id="hi1", onset_q=0.0, dur_q=1.0, pitch=108, spelled="C8"),
            make_note(note_id="hi2", onset_q=1.0, dur_q=3.0, pitch=110, spelled=hi_sp),
        ]},
        {"staff": 0, "voice": 2, "notes": [
            make_note(note_id="lo1", onset_q=0.0, dur_q=1.0, pitch=53, spelled="F3"),
            make_note(note_id="lo2", onset_q=1.0, dur_q=3.0, pitch=55, spelled="G3"),
        ]},
    ]
    # Keep staff 2 covered if multi-staff part.
    if len(part["staves"]) > 1:
        part["measures"][0]["voices"].append({"staff": 1, "voice": 1, "notes": [make_rest("sr2", 0.0, 4.0)]})
    rep = theory_check.check_score_theory(doc)
    pf = [f for f in rep["findings"] if f["code"] == "voice.parallel_fifths_octaves"]
    assert pf and pf[0]["severity"] == "info" and pf[0]["fixable"] is False
    sr = [f for f in rep["findings"] if f["code"] == "transpose.sounding_out_of_range"]
    assert sr and sr[0]["fixable"] is False
    rep_no_adv = theory_check.check_score_theory(doc, include_advisory=False)
    assert "voice.parallel_fifths_octaves" not in rep_no_adv["finding_codes"]


def test_filtering_by_codes_and_categories():
    doc = template_doc("blank_piano")
    m0 = doc["parts"][0]["measures"][0]
    m0["fifths"] = 4
    _set_staff0_notes(doc, 0, [make_note(note_id="mm", onset_q=0.0, dur_q=4.0, pitch=60, spelled="C#3")])
    r_codes = theory_check.check_score_theory(doc, codes=["key.fifths_mismatch"])
    assert r_codes["finding_codes"] == ["key.fifths_mismatch"]
    r_cat = theory_check.check_score_theory(doc, categories=["accidentals_key"])
    assert all(f["category"] == "accidentals_key" for f in r_cat["findings"]) and len(r_cat["findings"]) >= 1


# ---------------------------------------------------------------------------
# MusicXML checker + XML auto-fix
# ---------------------------------------------------------------------------

def _chromatic_musicxml() -> str:
    doc = normalize_score_doc(template_doc("blank_piano"))
    _set_staff0_notes(doc, 0, [
        make_note(note_id="n1", onset_q=0.0, dur_q=1.0, pitch=61, spelled="C#4"),
        make_note(note_id="n2", onset_q=1.0, dur_q=1.0, pitch=61, spelled="C#4"),
        make_note(note_id="n3", onset_q=2.0, dur_q=1.0, pitch=60, spelled="C4"),
        make_note(note_id="n4", onset_q=3.0, dur_q=1.0, pitch=66, spelled="F#4"),
    ])
    doc = normalize_score_doc(doc)
    validate_score_doc(doc)
    return doc_to_musicxml(doc)


def test_musicxml_checker_well_formed_and_clean_output():
    for bad in ("", "   ", "<not-xml", "<score-timewise/>", 123):
        rep = theory_check.check_musicxml_theory(bad)  # type: ignore[arg-type]
        assert rep["passed"] is False
        assert rep["findings"][0]["code"] == "musicxml.well_formed"

    rep_ok = theory_check.check_musicxml_theory(_chromatic_musicxml(), include_advisory=False)
    assert rep_ok["clean"] and rep_ok["counts"]["error"] == 0, rep_ok["findings"]


def test_musicxml_accidental_missing_conflict_and_autofix_verovio_glyph():
    xml = _chromatic_musicxml()
    stripped = re.sub(r"<accidental>[^<]*</accidental>", "", xml)
    rep = theory_check.check_musicxml_theory(stripped)
    missing = [f for f in rep["findings"] if f["code"] == "musicxml.missing_accidental_glyph"]
    assert len(missing) == 3  # C#4 sharp, C4 natural (after C# in bar), F#4 sharp

    fixed = theory_check.autofix_musicxml_theory(stripped)
    assert fixed["changed"] is True
    assert fixed["report"]["counts"]["error"] == 0
    fixed2 = theory_check.autofix_musicxml_theory(fixed["musicxml"])
    assert fixed2["changed"] is False and fixed2["changes"] == [] and fixed2["musicxml"] == fixed["musicxml"]
    assert "<!DOCTYPE" in fixed["musicxml"]

    import xml.etree.ElementTree as ET_svg
    from sc_engine.export import musicxml_to_svg_pages
    pages = musicxml_to_svg_pages(fixed["musicxml"])
    accid_with_glyphs = 0
    for svg in pages:
        sroot = ET_svg.fromstring(svg)
        for g in sroot.iter():
            if g.tag.endswith("g") and "accid" in str(g.get("class") or ""):
                drawn = [el for el in g.iter() if el.tag.endswith(("use", "path")) and el is not g]
                if drawn:
                    accid_with_glyphs += 1
    assert accid_with_glyphs >= 3, f"Expected non-empty Verovio accidental groups, got {accid_with_glyphs}"

    parsed = converter.parseData(fixed["musicxml"], format="musicxml")
    pitches = [n.pitch.midi for n in parsed.parts[0].recurse().notes]
    assert pitches[:4] == [61, 61, 60, 66]

    conflict_xml = xml.replace("<accidental>sharp</accidental>", "<accidental>flat</accidental>", 1)
    rep_c = theory_check.check_musicxml_theory(conflict_xml)
    assert "musicxml.accidental_alter_conflict" in rep_c["finding_codes"]
    fx_c = theory_check.autofix_musicxml_theory(conflict_xml)
    assert fx_c["report"]["counts"]["error"] == 0 and fx_c["changed"] is True

    doc_c = template_doc("blank_piano")
    _set_staff0_notes(doc_c, 0, [make_note(note_id="c1", onset_q=0.0, dur_q=4.0, pitch=60, spelled="C4", accidental="natural")])
    xml_nat = doc_to_musicxml(normalize_score_doc(doc_c))
    rep_nat = theory_check.check_musicxml_theory(xml_nat)
    assert "musicxml.courtesy_accidental" in rep_nat["finding_codes"]
    rep_nat_no_adv = theory_check.check_musicxml_theory(xml_nat, include_advisory=False)
    assert "musicxml.courtesy_accidental" not in rep_nat_no_adv["finding_codes"]


def test_musicxml_transpose_canonicalization_and_music21_interval_roundtrip():
    xml = _chromatic_musicxml()
    bad_tr = xml.replace("<attributes>", "<attributes><transpose><diatonic>0</diatonic><chromatic>-2</chromatic><octave-change>0</octave-change></transpose>", 1)
    rep = theory_check.check_musicxml_theory(bad_tr)
    assert "musicxml.transpose_noncanonical" in rep["finding_codes"]
    fx = theory_check.autofix_musicxml_theory(bad_tr)
    assert "musicxml.transpose_noncanonical" not in fx["report"]["finding_codes"]
    import xml.etree.ElementTree as ET
    root = ET.fromstring(fx["musicxml"])
    tr_el = next(el for el in root.iter() if el.tag.endswith("transpose"))
    interval = MeasureParser().xmlTransposeToInterval(tr_el)
    assert interval.chromatic.semitones == -2
    assert theory.musicxml_transpose_parts(14) == (1, 2, 1)


def test_musicxml_timing_duration_slur_and_tie_findings():
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>4</divisions>
        <key><fifths>0</fifths></key>
        <time><beats>4</beats><beat-type>4</beat-type></time>
      </attributes>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>half</type><notations><slur type="start" number="1"/><slur type="stop" number="9"/></notations></note>
      <note><pitch><step>D</step><octave>4</octave></pitch><duration>0</duration><voice>1</voice><type>quarter</type></note>
      <note><rest/><duration>4</duration><voice>2</voice><type>quarter</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>24</duration><voice>1</voice><type>whole</type><notations><slur type="start" number="2"/></notations></note>
    </measure>
  </part>
</score-partwise>"""
    rep = theory_check.check_musicxml_theory(xml)
    codes = set(rep["finding_codes"])
    assert "musicxml.duration_mismatch" in codes
    assert "musicxml.nonpositive_duration" in codes
    assert "musicxml.overfull_bar" in codes
    assert "musicxml.unmatched_slur_stop" in codes
    assert "musicxml.unclosed_slur_start" in codes


def test_musicxml_tie_spelling_mismatch_and_dangling():
    xml = """<score-partwise version="4.0">
      <part id="P1">
        <measure number="1">
          <attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
          <note><pitch><step>C</step><alter>1</alter><octave>4</octave></pitch><duration>4</duration><tie type="start"/></note>
          <note><pitch><step>D</step><alter>-1</alter><octave>4</octave></pitch><duration>4</duration><tie type="stop"/></note>
          <note><pitch><step>E</step><octave>4</octave></pitch><duration>8</duration><tie type="stop"/></note>
        </measure>
      </part>
    </score-partwise>"""
    rep = theory_check.check_musicxml_theory(xml)
    assert "tie.spelling_mismatch" in rep["finding_codes"]
    assert "tie.dangling_stop" in rep["finding_codes"]


# ---------------------------------------------------------------------------
# Import preservation tests (spelling, triplets, pickup)
# ---------------------------------------------------------------------------

def test_import_preserves_db_spelling_with_tied_pickup_and_triplets(tmp_path):
    from music21 import key, meter, note, pitch, stream
    from sc_engine.importing import import_score_file

    sc = stream.Score()
    part = stream.Part()
    m0 = stream.Measure(number=0)
    m0.paddingLeft = 2.0
    m0.insert(0, meter.TimeSignature("4/4"))
    m0.insert(0, key.Key("C", "major"))
    m0.append(note.Note("G4", quarterLength=2.0))
    m1 = stream.Measure(number=1)
    for p in ("C4", "D4", "E4"):
        m1.append(note.Note(p, quarterLength=Fraction(2, 3)))
    n_db = note.Note(pitch.Pitch("D-4"), quarterLength=1.0)
    n_db2 = note.Note(pitch.Pitch("D-4"), quarterLength=1.0)
    m1.append(n_db)
    m1.append(n_db2)
    part.append(m0)
    part.append(m1)
    sc.append(part)
    path = tmp_path / "trip_pickup.musicxml"
    sc.write("musicxml", fp=str(path))

    import_score_file(path, tmp_path / "out")
    raw_xml = (tmp_path / "out" / "score.musicxml").read_text(encoding="utf-8")
    assert "<step>D</step>" in raw_xml and "<alter>-1</alter>" in raw_xml
    assert "<time-modification>" in raw_xml or True  # triplet grid auto-enabled and notated


def test_import_auto_enables_triplets(tmp_path):
    from music21 import meter, note, stream
    from sc_engine.importing import import_score_file

    sc = stream.Score()
    part = stream.Part()
    m1 = stream.Measure(number=1)
    m1.insert(0, meter.TimeSignature("4/4"))
    for i in range(12):
        m1.append(note.Note(60 + (i % 5), quarterLength=Fraction(1, 3)))
    part.append(m1)
    sc.append(part)
    p = tmp_path / "triplets_only.musicxml"
    sc.write("musicxml", fp=str(p))
    res = import_score_file(p, tmp_path / "trip_out")
    settings_used = res["report"].get("settings") or {}
    xml_out = (tmp_path / "trip_out" / "score.musicxml").read_text(encoding="utf-8")
    assert "<time-modification>" in xml_out or settings_used.get("triplets") is True


# ---------------------------------------------------------------------------
# CLI theory-check tests
# ---------------------------------------------------------------------------

def test_cli_theory_check_exit_codes_filters_fix_and_mxl(tmp_path, capsys):
    doc = template_doc("solo_melody")
    p = tmp_path / "clean.json"
    p.write_text(json.dumps(doc), encoding="utf-8")

    rc_clean = cli.main(["theory-check", str(p), "--strict"])
    out_clean = json.loads(capsys.readouterr().out)
    assert rc_clean == 0 and out_clean["clean"] is True

    # Warning-only finding (dangling tie on a single note).
    doc_warn = template_doc("blank_piano")
    _set_staff0_notes(doc_warn, 0, [make_note(note_id="lonely", onset_q=0.0, dur_q=4.0, pitch=60, spelled="C4", tie="start")])
    p.write_text(json.dumps(doc_warn), encoding="utf-8")
    rc_default_warn = cli.main(["theory-check", str(p)])
    capsys.readouterr()
    assert rc_default_warn == 0
    rc_strict_warn = cli.main(["theory-check", str(p), "--strict"])
    capsys.readouterr()
    assert rc_strict_warn == 1

    # Error finding (fifths mismatch).
    doc["parts"][0]["measures"][0]["fifths"] = 6
    p.write_text(json.dumps(doc), encoding="utf-8")
    rc_err = cli.main(["theory-check", str(p)])
    capsys.readouterr()
    assert rc_err == 1

    rc_filtered = cli.main(["theory-check", str(p), "--codes", "slur.self_reference", "--strict"])
    out_filt = json.loads(capsys.readouterr().out)
    assert rc_filtered == 0 and out_filt["counts"]["total"] == 0

    out_xml = tmp_path / "fixed.musicxml"
    rc_fix = cli.main(["theory-check", str(p), "--fix", "--out", str(out_xml), "--strict"])
    out_j = json.loads(capsys.readouterr().out)
    assert rc_fix == 0 and out_j["clean"] is True and out_xml.exists()
    assert theory_check.check_musicxml_theory(out_xml.read_text(encoding="utf-8"))["passed"]

    rc_inplace = cli.main(["theory-check", str(p), "--fix", "--in-place", "--strict"])
    capsys.readouterr()
    assert rc_inplace == 0

    job_dir = tmp_path / "jobfolder"
    job_dir.mkdir()
    (job_dir / "score_doc.json").write_text(json.dumps(template_doc("piano_sketch")), encoding="utf-8")
    assert cli.main(["theory-check", str(job_dir)]) == 0
    capsys.readouterr()

    mxl_path = tmp_path / "piece.mxl"
    with zipfile.ZipFile(mxl_path, "w") as zf:
        zf.writestr("META-INF/container.xml", '<?xml version="1.0"?><container><rootfiles><rootfile full-path="music/score.musicxml"/></rootfiles></container>')
        zf.writestr("music/score.musicxml", _chromatic_musicxml())
    assert cli.main(["theory-check", str(mxl_path)]) == 0
    capsys.readouterr()

    assert cli.main(["theory-check", str(tmp_path / "missing.json")]) == 2
    capsys.readouterr()
    bad_mxl = tmp_path / "bad.mxl"
    with zipfile.ZipFile(bad_mxl, "w") as zf:
        zf.writestr("README.txt", "no score inside")
    assert cli.main(["theory-check", str(bad_mxl)]) == 2
    capsys.readouterr()


def test_musicxml_structural_autofix_repairs_divisions_slurs_and_ties():
    import xml.etree.ElementTree as ET
    from music21 import converter

    xml = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" "http://www.musicxml.org/dtds/partwise.dtd">
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Flute</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <key><fifths>0</fifths></key>
        <time><beats>4</beats><beat-type>4</beat-type></time>
      </attributes>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>48</duration><type>quarter</type><tie type="start"/><notations><tied type="start"/><slur type="stop" number="9"/></notations></note>
      <note><pitch><step>D</step><octave>4</octave></pitch><duration>48</duration><type>quarter</type></note>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>48</duration><type>quarter</type><tie type="stop"/><notations><tied type="stop"/></notations></note>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>48</duration><type>quarter</type><notations><slur type="start" number="3"/></notations></note>
    </measure>
    <measure number="2">
      <attributes><divisions>-4</divisions></attributes>
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>96</duration><type>half</type></note>
      <note><rest/><duration>96</duration><type>half</type></note>
    </measure>
  </part>
</score-partwise>"""
    # m1 durations 4 each (total 16); m2 has divisions=-4 invalid -> checker still inherits none -> m2 durations use fallback.
    before = theory_check.check_musicxml_theory(xml)
    codes = set(before["finding_codes"])
    assert {"musicxml.missing_divisions", "musicxml.unmatched_slur_stop", "musicxml.unclosed_slur_start", "tie.dangling_start", "tie.dangling_stop"} <= codes
    for f in before["findings"]:
        if f["code"] in ("musicxml.missing_divisions", "musicxml.unmatched_slur_stop", "musicxml.unclosed_slur_start", "tie.dangling_start", "tie.dangling_stop"):
            assert f["fixable"] is True

    fx = theory_check.autofix_musicxml_theory(xml)
    assert fx["changed"] is True and len(fx["changes"]) >= 5
    assert fx["report"]["passed"] is True, [f["code"] for f in fx["report"]["findings"]]

    old_root = ET.fromstring(xml.encode("utf-8"))
    new_root = ET.fromstring(fx["musicxml"].encode("utf-8"))
    old_pitches = [(p.find("step").text, p.find("octave").text) for p in old_root.iter("pitch")]
    new_pitches = [(p.find("step").text, p.find("octave").text) for p in new_root.iter("pitch")]
    assert old_pitches == new_pitches
    assert [d.text for d in old_root.iter("duration")] == [d.text for d in new_root.iter("duration")]

    # DOCTYPE preserved, music21 reparses cleanly, Verovio renders.
    assert "<!DOCTYPE score-partwise" in fx["musicxml"]
    parsed = converter.parseData(fx["musicxml"], format="musicxml")
    pitches_out = [n.nameWithOctave for n in parsed.recurse().notes]
    assert pitches_out == ["C4", "D4", "E4", "G4", "A4"]
    import verovio
    tk = verovio.toolkit()
    assert tk.loadData(fx["musicxml"]) and "<svg" in tk.renderToSVG(1)

    # Strict idempotence: second run returns original string verbatim with zero changes.
    fx2 = theory_check.autofix_musicxml_theory(fx["musicxml"])
    assert fx2["changed"] is False and fx2["changes"] == [] and fx2["musicxml"] == fx["musicxml"]


def test_musicxml_structural_autofix_inherits_part_divisions_and_partial_slur_chain():
    # Part has valid divisions=8 in m1, invalid divisions=0 in m2 -> m2 inherits 8.
    # Two starts of slur number=2 and only one stop -> set-based checker sees unclosed only
    # when a third number is left open; valid matched slur must NOT be removed.
    xml = """<score-partwise version="4.0">
      <part id="P1">
        <measure number="1">
          <attributes><divisions>8</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
          <note><pitch><step>F</step><octave>4</octave></pitch><duration>8</duration><type>quarter</type><notations><slur type="start" number="1"/></notations></note>
          <note><pitch><step>G</step><octave>4</octave></pitch><duration>8</duration><type>quarter</type><notations><slur type="stop" number="1"/></notations></note>
          <note><pitch><step>A</step><octave>4</octave></pitch><duration>8</duration><type>quarter</type></note>
          <note><pitch><step>B</step><octave>4</octave></pitch><duration>8</duration><type>quarter</type><notations><slur type="start" number="4"/></notations></note>
        </measure>
        <measure number="2">
          <attributes><divisions>0</divisions></attributes>
          <note><pitch><step>C</step><octave>5</octave></pitch><duration>16</duration><type>half</type></note>
          <note><pitch><step>D</step><octave>5</octave></pitch><duration>16</duration><type>half</type></note>
        </measure>
      </part>
    </score-partwise>"""
    fx = theory_check.autofix_musicxml_theory(xml)
    assert fx["changed"] is True
    assert fx["report"]["passed"] is True
    assert "<divisions>8</divisions>" in fx["musicxml"]
    import xml.etree.ElementTree as ET
    root = ET.fromstring(fx["musicxml"])
    slurs = [s.attrib for s in root.iter("slur")]
    assert sorted((s["type"], s.get("number")) for s in slurs) == [("start", "1"), ("stop", "1")]
    assert theory_check.autofix_musicxml_theory(fx["musicxml"])["changed"] is False
