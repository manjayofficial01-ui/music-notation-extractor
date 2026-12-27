from __future__ import annotations

from pathlib import Path

import pytest

from conftest import base_settings, constant_grid, make_event
from sc_engine.export import write_musicxml, write_pdf
from sc_engine.notation import build_score


def _build_demo():
    events = []
    # Bar 1: 8 eighth notes (beamed)
    for i in range(8):
        events.append(make_event(f"a{i}", 60 + (i % 5) * 2, i * 0.5, 0.5))
    # Bar 2: half note tied across barline to next bar + quarter notes
    events.append(make_event("b0", 60, 4, 1))
    events.append(make_event("b1", 64, 5, 1))
    events.append(make_event("b2", 67, 6, 3))   # q6..9 crosses barline at 8 (4/4)
    events.append(make_event("b3", 72, 9, 1))
    events.append(make_event("b4", 71, 10, 2))
    return events


def test_musicxml_structure_beams_ties_and_metadata(tmp_path):
    result = build_score(
        _build_demo(), constant_grid(), base_settings(),
        title="Demo Score",
    )
    assert result.valid, result.invariants["violations"]
    path = tmp_path / "demo.musicxml"
    write_musicxml(result, path)
    xml = path.read_text(encoding="utf-8")
    assert "<score-partwise" in xml
    assert "<staves>2</staves>" in xml
    assert "<beam " in xml
    assert '<tied type="start"' in xml and '<tied type="stop"' in xml
    assert "Demo Score" in xml

    from music21 import converter

    score = converter.parse(str(path))
    parts = list(score.parts)
    assert len(parts) == 2
    assert all(type(p).__name__ == "PartStaff" for p in parts)
    measures = list(parts[0].getElementsByClass("Measure"))
    assert len(measures) >= 3
    # Reparse balance: every measure in both staves has the right total length.
    for p in parts:
        for m in p.getElementsByClass("Measure"):
            assert m.duration.quarterLength == pytest.approx(4.0, abs=1e-3)

    # Timeline mapping for the UI: measures have increasing start/end seconds.
    ms = result.score_map["measures"]
    for a, b in zip(ms, ms[1:]):
        assert a["end_sec"] == pytest.approx(b["start_sec"], abs=1e-4)
        assert b["end_sec"] > b["start_sec"]
    assert ms[0]["start_sec"] == pytest.approx(0.0)


def test_pdf_export_is_valid_and_multipage(tmp_path):
    events = []
    for i in range(120):  # 30 measures of quarter notes -> multiple pages
        events.append(make_event(f"n{i}", 60 + (i % 12), i, 1))
    result = build_score(events, constant_grid(), base_settings())
    xml_path = tmp_path / "long.musicxml"
    write_musicxml(result, xml_path)
    pdf_path = tmp_path / "long.pdf"
    write_pdf(xml_path, pdf_path)
    data = pdf_path.read_bytes()
    assert data[:5] == b"%PDF-"
    assert data.count(b"/Type /Page") >= 1
    assert len(data) > 2000


def test_pdf_export_works_from_worker_thread(tmp_path):
    """FastAPI runs sync endpoints in a threadpool; Verovio must find its fonts there too."""
    import threading

    events = [make_event("a", 60, 0, 1), make_event("b", 64, 1, 1), make_event("c", 67, 2, 1)]
    result = build_score(events, constant_grid(), base_settings())
    xml_path = tmp_path / "thread.musicxml"
    write_musicxml(result, xml_path)
    pdf_path = tmp_path / "thread.pdf"
    errors: list[BaseException] = []

    def worker():
        try:
            write_pdf(xml_path, pdf_path)
        except BaseException as exc:  # pragma: no cover - surfaced by the assert below
            errors.append(exc)

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join()
    assert not errors, errors
    assert pdf_path.read_bytes()[:5] == b"%PDF-"


def test_transposed_tempo_and_key_appear_in_score(tmp_path):
    events = [make_event("x", 70, 0, 1), make_event("y", 74, 1, 1)]
    settings = base_settings(key="F major", tempo_bpm=84.0)
    result = build_score(events, constant_grid(key="F major"), settings)
    assert result.score_map["written_notes"][0]["spelled"] == "Bb4"
    path = tmp_path / "f.musicxml"
    write_musicxml(result, path)
    xml = path.read_text(encoding="utf-8")
    assert "<fifths>-1</fifths>" in xml
    assert "<per-minute>84</per-minute>" in xml
