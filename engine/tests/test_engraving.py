"""Engraving template style, MusicXML page defaults, PDF and preflight tests."""

from __future__ import annotations

import re

from sc_engine.engraving import (
    DEFAULT_STYLE,
    ENGRAVING_SCHEMA_VERSION,
    engraving_style_from_doc,
    list_engraving_presets,
    normalize_engraving_style,
    page_dimensions_mm,
    preflight_score_doc,
    style_to_verovio_options,
    system_break_before,
)
from sc_engine.export import musicxml_to_svg_pages, write_pdf
from sc_engine.score_doc import export_score_doc, normalize_score_doc
from sc_engine.score_ops import apply_op, list_templates, template_doc
from sc_engine.score_xml import doc_to_musicxml


def test_default_style_is_complete():
    style = normalize_engraving_style()
    assert style == DEFAULT_STYLE
    assert style["schema_version"] == ENGRAVING_SCHEMA_VERSION
    assert style["page_size"] == "A4"


def test_bad_style_values_fall_back_safely():
    style = normalize_engraving_style({
        "page_size": "us-letter",
        "orientation": "sideways",
        "margin_top": -5,
        "margin_left": 999,
        "staff_height_mm": "not-a-number",
        "measures_per_system": 99,
        "first_system_measures": 0,
        "show_title": "false",
        "show_composer": "yes",
        "preset": "does-not-exist",
    })
    assert style["page_size"] == "Letter"
    assert style["orientation"] == "portrait"
    assert style["margin_top"] == 5.0
    assert style["margin_left"] == 45.0
    assert style["staff_height_mm"] == 7.0
    assert style["measures_per_system"] == 8
    assert style["first_system_measures"] == 1
    assert style["show_title"] is False
    assert style["show_composer"] is True
    assert style["preset"] == "publication"


def test_preset_changes_layout_without_notes():
    doc = template_doc("blank_piano")
    before = [(n["pitch"], n["onset_q"]) for p in doc["parts"] for m in p["measures"]
              for v in m["voices"] for n in v["notes"]]
    changed = apply_op(doc, {"op": "set_engraving_style", "style": {"preset": "manuscript"}})
    after = [(n["pitch"], n["onset_q"]) for p in changed["parts"] for m in p["measures"]
             for v in m["voices"] for n in v["notes"]]
    assert before == after
    assert changed["engraving_style"]["measures_per_system"] == 2
    assert changed["engraving_style"]["margin_top"] == 20.0
    assert changed["engraving_style"]["show_metronome_marks"] is False


def test_partial_style_override_keeps_preset():
    doc = template_doc("blank_piano")
    changed = apply_op(doc, {"op": "set_engraving_style", "style": {"measures_per_system": 3}})
    assert changed["engraving_style"]["measures_per_system"] == 3
    assert changed["engraving_style"]["preset"] == "publication"
    assert changed["engraving_style"]["page_size"] == "A4"


def test_style_survives_normalize_and_document_copies():
    doc = template_doc("blank_piano", measures=6)
    doc["engraving_style"] = {"page_size": "Letter", "orientation": "landscape", "margin_top": 22}
    clean = normalize_score_doc(doc)
    assert clean["engraving_style"]["page_size"] == "Letter"
    assert clean["engraving_style"]["orientation"] == "landscape"
    assert clean["engraving_style"]["margin_top"] == 22.0
    assert engraving_style_from_doc(clean)["page_size"] == "Letter"


def test_musicxml_carries_page_defaults_and_credits():
    doc = template_doc("blank_piano", measures=8)
    doc["title"] = "Quartet Study"
    doc["composer"] = "A. Musician"
    xml = doc_to_musicxml(doc)
    assert "<defaults>" in xml
    assert "<scaling><millimeters>7</millimeters><tenths>40</tenths></scaling>" in xml
    assert "<page-height>" in xml and "<page-width>" in xml
    assert "<staff-distance>" in xml
    assert '<credit-type>title</credit-type>' in xml
    assert "Quartet Study" in xml
    assert "A. Musician" in xml
    assert xml.count('<print new-system="yes"/>') == 1  # 8 bars at 4/system


def test_musicxml_hides_disabled_credits():
    doc = template_doc("blank_piano")
    doc["engraving_style"] = {"show_title": False, "show_composer": False, "show_subtitle": False}
    xml = doc_to_musicxml(doc)
    assert "<credit" not in xml
    assert "<work-title>" in xml  # metadata remains even when the header is hidden


def test_system_break_schedule():
    style = normalize_engraving_style({"measures_per_system": 3, "first_system_measures": 2})
    breaks = [i for i in range(10) if system_break_before(style, i)]
    assert breaks == [2, 5, 8]


def test_verovio_options_are_supported_and_page_aware():
    import json

    import verovio

    available = verovio.toolkit().getAvailableOptions()
    if isinstance(available, str):
        available = json.loads(available)
    supported = set()
    groups = available.get("groups", {})
    group_values = groups.values() if isinstance(groups, dict) else groups
    for group in group_values:
        options = group.get("options", {}) if isinstance(group, dict) else {}
        supported.update(options.keys() if isinstance(options, dict) else options)
    options = style_to_verovio_options(normalize_engraving_style({"page_size": "Letter", "orientation": "landscape"}))
    assert set(options).issubset(supported)
    assert options["pageWidth"] == 2794
    assert options["pageHeight"] == 2159
    assert options["header"] == "auto"
    assert page_dimensions_mm(normalize_engraving_style({"page_size": "A4"})) == (210.0, 297.0)


def test_styled_svg_shows_title_and_part_names():
    doc = template_doc("string_quartet", measures=6)
    doc["title"] = "Quartet Study"
    doc["composer"] = "A. Musician"
    pages = musicxml_to_svg_pages(doc_to_musicxml(doc), doc["engraving_style"])
    assert pages and pages[0].startswith("<svg")
    assert "Quartet Study" in pages[0]
    assert "A. Musician" in pages[0]
    assert "Violin" in pages[0]


def test_pdf_uses_style_page_size(tmp_path):
    doc = template_doc("blank_piano", measures=4)
    doc["engraving_style"] = {"page_size": "Letter", "orientation": "landscape"}
    result = export_score_doc(doc, tmp_path)
    assert result["exports"]["pdf"]["ok"], result["exports"]["pdf"]
    data = (tmp_path / "score.pdf").read_bytes()
    match = re.search(rb"/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)\s*\]", data)
    assert match, "PDF MediaBox not found"
    width, height = float(match.group(1)), float(match.group(2))
    assert width > height, (width, height)


def test_preflight_flags_missing_credits_and_empty_part():
    doc = template_doc("blank_piano")
    doc["title"] = "Untitled score"
    doc["composer"] = ""
    doc["parts"][0]["name"] = ""
    report = preflight_score_doc(doc)
    codes = {f["code"] for f in report["findings"]}
    assert "credits.title_missing" in codes
    assert "credits.part_name_missing" in codes
    assert report["ready"] is True  # advisory findings never block an artistic choice


def test_preflight_flags_out_of_key_spelling():
    doc = template_doc("piano_sketch")
    note = doc["parts"][0]["measures"][0]["voices"][0]["notes"][0]
    note["pitch"] = 61  # C-sharp in C major
    note["spelled"] = "Db"
    note["accidental"] = None
    report = preflight_score_doc(doc)
    assert any(f["code"] == "spelling.out_of_key" and f["measure"] == 1 for f in report["findings"])


def test_preflight_clean_template_has_no_errors():
    doc = template_doc("blank_piano")
    report = preflight_score_doc(doc)
    assert report["ready"] is True
    assert report["counts"]["errors"] == 0
    assert "layout.system_breaks" in {f["code"] for f in report["findings"]}


def test_template_gallery_exposes_style_presets():
    info = list_templates()[0]
    assert info["layout_presets"]["editable"] is True
    assert [p["id"] for p in info["engraving_presets"]] == [p["id"] for p in list_engraving_presets()]
