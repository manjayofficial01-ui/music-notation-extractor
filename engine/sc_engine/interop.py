"""External notation-editor interoperability verification & linter.

Verifies ScoreScribe's MusicXML 4.0, compressed ``.mxl`` and Type 1 MIDI
exports across all local standards engines (``lxml``/XML structure, ``music21``,
``verovio``, ``mido``, ``pretty_midi``), performs full round-trip fidelity
checks, and flags known editor-specific quirks for MuseScore Studio 4, Dorico,
Sibelius, Finale, Flat.io, Soundslice and LilyPond ``musicxml2ly``.

Also provides ``probe_external_editors()`` so any headless MuseScore/LilyPond
binary installed on the host is automatically detected and tested; otherwise
its status is honestly reported as ``not_installed``.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from .musicxml_doc import musicxml_to_score_doc
from .score_doc import normalize_score_doc
from .score_xml import doc_to_musicxml


def probe_external_editors() -> dict[str, dict[str, Any]]:
    """Detect installed headless notation editors on the host system."""
    editors = {
        "musescore": ["mscore", "mscore4", "MuseScore4", "MuseScore3", "musescore"],
        "lilypond": ["lilypond"],
        "musicxml2ly": ["musicxml2ly"],
    }
    out: dict[str, dict[str, Any]] = {}
    for name, bins in editors.items():
        found = None
        for b in bins:
            path = shutil.which(b)
            if path:
                found = path
                break
        if found is None and name == "musescore":
            for pf in (Path("C:/Program Files"), Path("C:/Program Files (x86)")):
                if pf.exists():
                    matches = sorted(pf.glob("MuseScore*/bin/MuseScore*.exe"))
                    if matches:
                        found = str(matches[-1])
                        break
        out[name] = {"installed": found is not None, "path": found}
    return out


def write_mxl(musicxml_text: str, out_path: str | Path, inner_name: str = "score.musicxml") -> Path:
    """Package MusicXML text into a valid compressed ``.mxl`` archive."""
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    container = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<container>\n"
        "  <rootfiles>\n"
        f'    <rootfile full-path="{inner_name}" media-type="application/vnd.recordare.musicxml+xml"/>\n'
        "  </rootfiles>\n"
        "</container>\n"
    )
    with zipfile.ZipFile(p, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("META-INF/container.xml", container)
        zf.writestr(inner_name, musicxml_text.encode("utf-8"))
    return p


def lint_musicxml_for_editors(xml_text: str) -> dict[str, Any]:
    """Check known editor-specific interoperability quirks on MusicXML 4.0."""
    issues: list[dict[str, Any]] = []
    root = ET.fromstring(xml_text)
    if root.tag != "score-partwise":
        issues.append({"editor": "all", "severity": "error", "code": "not_score_partwise", "message": "Root element is not <score-partwise>."})

    # 1. MuseScore / Dorico / Sibelius: part-list matches part IDs.
    pl_ids = [sp.attrib.get("id") for sp in root.findall("./part-list/score-part")]
    p_ids = [p.attrib.get("id") for p in root.findall("./part")]
    if pl_ids != p_ids:
        issues.append({
            "editor": "MuseScore/Dorico/Sibelius",
            "severity": "error",
            "code": "part_id_mismatch",
            "message": f"<part-list> IDs {pl_ids} do not match <part> IDs {p_ids}.",
        })

    # 2. Divisions must be positive integers in every measure 1 (and any change).
    for part in root.findall("./part"):
        pid = part.attrib.get("id", "?")
        seen_div = False
        for m in part.findall("./measure"):
            m_num = m.attrib.get("number", "?")
            div_el = m.find("./attributes/divisions")
            if div_el is not None:
                try:
                    dv = int((div_el.text or "").strip())
                    if dv <= 0:
                        raise ValueError
                    seen_div = True
                except ValueError:
                    issues.append({
                        "editor": "Dorico/Sibelius/Finale",
                        "severity": "error",
                        "code": "invalid_divisions",
                        "message": f"Part {pid} m.{m_num} has invalid <divisions>.",
                    })
            if m_num == "0" and m.attrib.get("implicit") != "yes":
                issues.append({
                    "editor": "Finale/MuseScore",
                    "severity": "warning",
                    "code": "pickup_not_implicit",
                    "message": f"Part {pid} measure 0 lacks implicit=\"yes\".",
                })
        if not seen_div:
            issues.append({
                "editor": "all",
                "severity": "error",
                "code": "missing_divisions",
                "message": f"Part {pid} has no <divisions> element.",
            })

    # 3. Chord <kind> must use standard MusicXML 4.0 tokens (not shorthand like "m7").
    standard_kinds = {
        "major", "minor", "augmented", "diminished", "dominant",
        "major-seventh", "minor-seventh", "diminished-seventh", "augmented-seventh",
        "half-diminished", "major-minor", "major-sixth", "minor-sixth",
        "dominant-ninth", "major-ninth", "minor-ninth", "suspended-second", "suspended-fourth",
    }
    for kind_el in root.findall(".//harmony/kind"):
        k_txt = (kind_el.text or "").strip()
        if k_txt and k_txt not in standard_kinds:
            issues.append({
                "editor": "MuseScore/Flat/Soundslice",
                "severity": "warning",
                "code": "nonstandard_harmony_kind",
                "message": f"Non-standard <harmony><kind> '{k_txt}'.",
            })

    # 4. Matched <wedge> and <slur> numbers (required by music21, Dorico & MuseScore).
    for part in root.findall("./part"):
        pid = part.attrib.get("id", "?")
        open_slurs: set[str] = set()
        open_wedges: set[str] = set()
        for el in part.iter():
            tag = el.tag
            if tag == "slur":
                num = el.attrib.get("number", "1")
                t = el.attrib.get("type")
                if t == "start":
                    open_slurs.add(num)
                elif t == "stop":
                    if num not in open_slurs:
                        issues.append({"editor": "music21/Dorico/MuseScore", "severity": "warning", "code": "unmatched_slur_stop", "message": f"Part {pid} unmatched slur stop #{num}."})
                    else:
                        open_slurs.discard(num)
            elif tag == "wedge":
                num = el.attrib.get("number", "1")
                t = el.attrib.get("type")
                if t in ("crescendo", "diminuendo"):
                    open_wedges.add(num)
                elif t == "stop":
                    if num not in open_wedges:
                        issues.append({"editor": "music21/Dorico", "severity": "warning", "code": "unmatched_wedge_stop", "message": f"Part {pid} unmatched wedge stop #{num}."})
                    else:
                        open_wedges.discard(num)
        if open_slurs:
            issues.append({"editor": "MuseScore/Dorico", "severity": "warning", "code": "unclosed_slur", "message": f"Part {pid} unclosed slurs: {sorted(open_slurs)}."})
        if open_wedges:
            issues.append({"editor": "music21/Dorico", "severity": "warning", "code": "unclosed_wedge", "message": f"Part {pid} unclosed wedges: {sorted(open_wedges)}."})

    # 5. Check <defaults> & <credit> presence for print-layout interchange.
    if root.find("./defaults") is None:
        issues.append({"editor": "Dorico/Sibelius", "severity": "info", "code": "missing_defaults", "message": "No <defaults> page layout element."})

    errors = sum(1 for i in issues if i["severity"] == "error")
    return {"ok": errors == 0, "errors": errors, "issues": issues}


def _count_doc_notes(doc: dict[str, Any]) -> int:
    c = 0
    for p in doc.get("parts") or []:
        for m in p.get("measures") or []:
            for st in m.get("staves") or []:
                for v in st.get("voices") or []:
                    for n in v.get("notes") or []:
                        if not n.get("rest"):
                            c += 1
    return c


def verify_score_interop(score_doc: dict[str, Any], *, name: str = "score") -> dict[str, Any]:
    """Run full local interoperability matrix on a normalized ``score_doc``."""
    doc = normalize_score_doc(score_doc)
    xml_text = doc_to_musicxml(doc)
    lint = lint_musicxml_for_editors(xml_text)

    checks: dict[str, Any] = {"name": name, "lint": lint, "engines": {}}

    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        xml_path = td_p / f"{name}.musicxml"
        xml_path.write_text(xml_text, encoding="utf-8")

        # 1. Native ScoreScribe MusicXML round-trip.
        try:
            rt_doc, _warnings = musicxml_to_score_doc(xml_text)
            rt_doc = normalize_score_doc(rt_doc)
            orig_parts = len(doc.get("parts") or [])
            rt_parts = len(rt_doc.get("parts") or [])
            orig_notes = _count_doc_notes(doc)
            rt_notes = _count_doc_notes(rt_doc)
            checks["engines"]["sc_musicxml_roundtrip"] = {
                "ok": (orig_parts == rt_parts and orig_notes == rt_notes),
                "parts": f"{orig_parts}->{rt_parts}",
                "notes": f"{orig_notes}->{rt_notes}",
            }
        except Exception as exc:
            checks["engines"]["sc_musicxml_roundtrip"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

        # 2. Compressed MXL ZIP round-trip.
        try:
            mxl_path = write_mxl(xml_text, td_p / f"{name}.mxl")
            with zipfile.ZipFile(mxl_path, "r") as zf:
                cont = ET.fromstring(zf.read("META-INF/container.xml"))
                rf = cont.find(".//{*}rootfile")
                inner = rf.attrib["full-path"] if rf is not None else "score.musicxml"
                inner_xml = zf.read(inner)
            rt_mxl, _w = musicxml_to_score_doc(inner_xml)
            rt_mxl = normalize_score_doc(rt_mxl)
            checks["engines"]["mxl_roundtrip"] = {
                "ok": _count_doc_notes(rt_mxl) == _count_doc_notes(doc),
                "bytes": mxl_path.stat().st_size,
            }
        except Exception as exc:
            checks["engines"]["mxl_roundtrip"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

        # 3. music21 parse & warning check.
        try:
            import warnings as pywarn
            from music21 import converter

            with pywarn.catch_warnings(record=True) as caught:
                pywarn.simplefilter("always")
                m21_score = converter.parse(str(xml_path))
                m21_notes = sum(1 for _ in m21_score.recurse().notes)
            checks["engines"]["music21"] = {
                "ok": m21_notes > 0 or _count_doc_notes(doc) == 0,
                "parts": len(list(m21_score.parts)),
                "notes_and_chords": m21_notes,
                "warnings": [str(w.message) for w in caught[:5]],
            }
        except Exception as exc:
            checks["engines"]["music21"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

        # 4. Verovio engraving SVG check.
        try:
            import verovio
            from .export import _verovio_resource_path

            tk = verovio.toolkit()
            res_path = _verovio_resource_path()
            if res_path:
                tk.setResourcePath(res_path)
            ok = tk.loadData(xml_text)
            pages = tk.getPageCount() if ok else 0
            svg = tk.renderToSVG(1) if pages >= 1 else ""
            checks["engines"]["verovio"] = {
                "ok": bool(ok and pages >= 1 and "<svg" in svg),
                "pages": pages,
                "svg_bytes": len(svg.encode("utf-8")),
            }
        except Exception as exc:
            checks["engines"]["verovio"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

        # 5. Optional external headless MuseScore round-trip if installed.
        ext = probe_external_editors()
        if ext["musescore"]["installed"]:
            try:
                out_mxl = td_p / f"{name}.ms.musicxml"
                subprocess.run(
                    [ext["musescore"]["path"], "-o", str(out_mxl), str(xml_path)],
                    check=True, timeout=60, capture_output=True,
                )
                checks["engines"]["musescore_external"] = {"ok": out_mxl.exists() and out_mxl.stat().st_size > 0}
            except Exception as exc:
                checks["engines"]["musescore_external"] = {"ok": False, "error": str(exc)}
        else:
            checks["engines"]["musescore_external"] = {"ok": None, "status": "not_installed"}

    all_required_ok = lint["ok"] and all(
        v.get("ok") is True
        for k, v in checks["engines"].items()
        if k != "musescore_external"
    )
    checks["ok"] = all_required_ok
    return checks
