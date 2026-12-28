"""Score exports: MusicXML (editable), PDF (print), score MIDI and performance MIDI."""

from __future__ import annotations

import csv
from io import BytesIO
from pathlib import Path
from typing import Any

from .engraving import engraving_style_from_doc, page_dimensions_mm, style_to_verovio_options
from .notation import ScoreBuildResult
from .schema import BeatGrid, NoteEvent


class ExportError(RuntimeError):
    pass


def write_musicxml(result: ScoreBuildResult, path: str | Path) -> str:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    result.score.write("musicxml", fp=str(path))
    if not path.exists() or path.stat().st_size == 0:
        raise ExportError("MusicXML export produced no file.")
    # music21 writes the title as both work-title and movement-title; some
    # readers (e.g. OSMD) then draw it twice. Drop the exact duplicate.
    import re

    text = path.read_text(encoding="utf-8")
    # Mark measure 0 (anacrusis) as implicit so readers do not count it as bar 1.
    text = text.replace('<measure number="0" implicit="no"', '<measure number="0" implicit="yes"')
    text = re.sub(r'<measure number="0"(?![^>]*implicit=)', '<measure implicit="yes" number="0"', text)
    work = re.search(r"<work-title>(.*?)</work-title>", text, re.S)
    movement = re.search(r"\s*<movement-title>(.*?)</movement-title>", text, re.S)
    if work and movement and work.group(1).strip() == movement.group(1).strip():
        text = text[: movement.start()] + text[movement.end():]
    path.write_text(text, encoding="utf-8")
    return str(path)


def write_score_midi(result: ScoreBuildResult, path: str | Path) -> str:
    """Quantized score MIDI (notation timing), not the performance timing.

    Built from the score document timeline via mido rather than music21's MIDI
    exporter: music21 realizes ``ChordSymbol`` harmony objects as pitched chord
    tones spanning whole measures, which pollutes playback with notes that are
    not in the score. The document timeline merges tie chains, applies the
    measure tempo maps, and writes only real score notes.
    """
    from .score_doc import write_score_doc_midi
    from .score_ops import doc_from_score_map

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = doc_from_score_map(result.score_map, title=result.score_map.get("title"))
    write_score_doc_midi(doc, path)
    if not path.exists() or path.stat().st_size == 0:
        raise ExportError("Score MIDI export produced no file.")
    return str(path)


def write_performance_midi(
    events: list[NoteEvent],
    path: str | Path,
    bpm: float = 120.0,
    pedal_events: list[dict[str, Any]] | None = None,
) -> str:
    """Diagnostic/performance MIDI in original seconds-to-beats mapping.

    When ``pedal_events`` are supplied, writes standard CC64 sustain-pedal
    down (127) and up (0) messages at their detected timestamps.
    """
    import pretty_midi

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pm = pretty_midi.PrettyMIDI(initial_tempo=float(bpm))
    inst = pretty_midi.Instrument(program=0, name="Detected performance")
    for ev in events:
        if ev.offset <= ev.onset:
            continue
        vel = ev.velocity if ev.velocity is not None else 80
        vel = max(1, min(127, int(vel)))
        inst.notes.append(
            pretty_midi.Note(velocity=vel, pitch=int(ev.pitch), start=float(ev.onset), end=float(ev.offset))
        )
    if pedal_events:
        for pev in pedal_events:
            on = pev.get("onset")
            off = pev.get("offset")
            if isinstance(on, (int, float)) and isinstance(off, (int, float)) and off > on:
                inst.control_changes.append(pretty_midi.ControlChange(number=64, value=127, time=float(on)))
                inst.control_changes.append(pretty_midi.ControlChange(number=64, value=0, time=float(off)))
        inst.control_changes.sort(key=lambda c: (c.time, -c.value))
    pm.instruments.append(inst)
    pm.write(str(path))
    if not path.exists() or path.stat().st_size == 0:
        raise ExportError("Performance MIDI export produced no file.")
    return str(path)


def write_timing_csv(grid: BeatGrid, path: str | Path) -> str:
    """Write quarter-grid rows and any intervening bar lines.

    Columns: beat_index,time_sec,is_downbeat,measure,beat_in_measure,meter,bpm,key,tempo_stability
    A partial bar before the first downbeat has measure number 0.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    from .timing import bar_starts
    downbeats = grid.downbeats or bar_starts(grid.beats, grid.meter or '4/4', beat_unit_q=grid.beat_unit_q)
    downbeat_keys = {round(float(t), 4) for t in downbeats}
    times = sorted({round(float(t), 4) for t in grid.beats} | downbeat_keys)
    measure = beat_in_measure = 0
    rows = []
    for index, t in enumerate(times):
        is_down = t in downbeat_keys
        if is_down:
            measure += 1
            beat_in_measure = 0
        beat_in_measure += 1
        rows.append({
            "beat_index": index,
            "time_sec": t,
            "is_downbeat": "true" if is_down else "false",
            "measure": measure,
            "beat_in_measure": beat_in_measure,
            "meter": grid.meter,
            "bpm": grid.bpm if grid.bpm is not None else "",
            "key": grid.key or "",
            "tempo_stability": grid.tempo_stability,
        })
    fields = [
        "beat_index", "time_sec", "is_downbeat", "measure", "beat_in_measure",
        "meter", "bpm", "key", "tempo_stability",
    ]
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    return str(path)


def _verovio_resource_path() -> str | None:
    """Absolute path to Verovio's bundled data dir, or None if unavailable.

    Verovio's import-time default resource path is not inherited by worker
    threads, so a toolkit created outside the main thread fails to load fonts.
    Setting it explicitly per toolkit makes PDF/SVG export thread-safe.
    """
    try:
        from importlib.resources import files

        return str(files("verovio") / "data")
    except Exception:
        try:
            import verovio

            return str(Path(verovio.__file__).resolve().parent / "data")
        except Exception:
            return None


def musicxml_to_svg_pages(xml_text: str, style: dict[str, Any] | None = None) -> list[str]:
    """Render MusicXML to SVG pages with Verovio using the document's page template."""
    import verovio

    resource_path = _verovio_resource_path()
    has_resources = bool(resource_path and Path(resource_path).is_dir())
    # The toolkit loads its music font during construction.  In worker threads
    # the import-time default path is not inherited, so set it before creating
    # the toolkit as well as on the instance itself.
    if has_resources:
        verovio.setDefaultResourcePath(resource_path)
    tk = verovio.toolkit()
    if has_resources:
        tk.setResourcePath(resource_path)
    options = style_to_verovio_options(style if style is not None else engraving_style_from_doc({}))
    try:
        tk.setOptions(options)
    except Exception:  # an unknown Verovio build: fall back to its known-good defaults
        tk.setOptions({
            "pageWidth": 2100, "pageHeight": 2970, "scale": 40,
            "adjustPageHeight": True, "breaks": "auto", "footer": "auto",
        })
    if not tk.loadData(xml_text):
        raise ExportError("Verovio could not load the generated MusicXML.")
    pages = [tk.renderToSVG(i) for i in range(1, tk.getPageCount() + 1)]
    if not pages or not pages[0].strip():
        raise ExportError("Verovio produced no pages.")
    return pages


def write_pdf(
    musicxml_path: str | Path,
    pdf_path: str | Path,
    *,
    style: dict[str, Any] | None = None,
    title: str | None = None,
) -> str:
    """Print export: MusicXML -> styled Verovio SVG pages -> vector PDF."""
    from reportlab.graphics import renderPDF
    from reportlab.lib.pagesizes import letter, A4
    from reportlab.pdfgen import canvas
    from svglib.svglib import svg2rlg

    clean_style = style if style is not None else engraving_style_from_doc({})
    xml_text = Path(musicxml_path).read_text(encoding="utf-8")
    pages = musicxml_to_svg_pages(xml_text, clean_style)
    pdf_path = Path(pdf_path)
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    width_mm, height_mm = page_dimensions_mm(clean_style)
    page_w = width_mm * 72.0 / 25.4
    page_h = height_mm * 72.0 / 25.4
    pagesize = letter if str(clean_style.get("page_size")).lower() == "letter" else A4
    if str(clean_style.get("orientation")) == "landscape":
        pagesize = (page_w, page_h)
    margin = 12.0  # Verovio already applies the template margins inside each SVG.
    c = canvas.Canvas(str(pdf_path), pagesize=pagesize)
    c.setTitle(title or "music-notation-extractor score")
    for svg in pages:
        drawing = svg2rlg(BytesIO(svg.encode("utf-8")))
        if drawing is None or drawing.width <= 0 or drawing.height <= 0:
            raise ExportError("PDF export could not convert an SVG page.")
        scale = min((page_w - 2 * margin) / drawing.width, (page_h - 2 * margin) / drawing.height)
        scale = min(scale, 1.0)
        if scale < 1.0:
            drawing.scale(scale, scale)
            drawing.width *= scale
            drawing.height *= scale
        renderPDF.draw(drawing, c, (page_w - drawing.width) / 2, page_h - margin - drawing.height)
        c.showPage()
    c.save()
    if not pdf_path.exists() or pdf_path.read_bytes()[:5] != b"%PDF-":
        raise ExportError("PDF export did not produce a valid PDF file.")
    return str(pdf_path)
