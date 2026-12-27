"""Engraving style, page templates and publication preflight for ``score_doc``.

This module is deliberately independent of the rest of the engine at import
time: it normalizes a small, validated style object and translates it into the
three outputs ScoreScribe actually uses — MusicXML page defaults, Verovio
options (screen proof and PDF) and human-readable preflight findings.

The style is *not* musical content.  Changing it never changes pitch, rhythm,
voice assignment or provenance; it only changes how the same semantic document
is laid out on a page.
"""

from __future__ import annotations

from typing import Any

ENGRAVING_SCHEMA_VERSION = "1.0.0"

# Millimetres; Verovio uses 10 units per mm and MusicXML uses tenths.
PAGE_SIZES_MM: dict[str, tuple[float, float]] = {
    "a4": (210.0, 297.0),
    "letter": (215.9, 279.4),
}

DEFAULT_STYLE: dict[str, Any] = {
    "schema_version": ENGRAVING_SCHEMA_VERSION,
    "preset": "publication",
    "page_size": "A4",
    "orientation": "portrait",
    "margin_top": 15.0,
    "margin_bottom": 15.0,
    "margin_left": 15.0,
    "margin_right": 15.0,
    "staff_height_mm": 7.0,
    "staff_distance": 12.0,
    "system_distance": 20.0,
    "measures_per_system": 4,
    "first_system_measures": 4,
    "justify_last_system": True,
    "show_title": True,
    "show_subtitle": True,
    "show_composer": True,
    "show_lyricist": False,
    "show_part_names": True,
    "show_part_abbreviations": True,
    "show_measure_numbers": True,
    "show_metronome_marks": True,
}

STYLE_PRESETS: dict[str, dict[str, Any]] = {
    "publication": {},
    "manuscript": {
        "page_size": "A4",
        "margin_top": 20.0, "margin_bottom": 20.0, "margin_left": 20.0, "margin_right": 20.0,
        "staff_height_mm": 8.0, "staff_distance": 14.0, "system_distance": 28.0,
        "measures_per_system": 2, "first_system_measures": 2,
        "show_metronome_marks": False, "justify_last_system": False,
    },
    "practice": {
        "page_size": "A4",
        "margin_top": 12.0, "margin_bottom": 12.0, "margin_left": 12.0, "margin_right": 12.0,
        "measures_per_system": 2, "first_system_measures": 2,
        "show_composer": False, "show_part_names": False, "show_part_abbreviations": False,
        "system_distance": 16.0,
    },
    "lead_sheet": {
        "page_size": "letter",
        "margin_top": 18.0, "margin_bottom": 18.0, "margin_left": 18.0, "margin_right": 18.0,
        "measures_per_system": 4, "first_system_measures": 4,
        "staff_distance": 14.0, "system_distance": 24.0,
        "show_lyricist": False,
    },
}

_NUMERIC_RANGES: dict[str, tuple[float, float]] = {
    "margin_top": (5.0, 45.0),
    "margin_bottom": (5.0, 45.0),
    "margin_left": (5.0, 45.0),
    "margin_right": (5.0, 45.0),
    "staff_height_mm": (5.0, 12.0),
    "staff_distance": (4.0, 24.0),
    "system_distance": (8.0, 60.0),
}
_BOOL_KEYS = (
    "justify_last_system", "show_title", "show_subtitle", "show_composer", "show_lyricist",
    "show_part_names", "show_part_abbreviations", "show_measure_numbers", "show_metronome_marks",
)


def _clamp(value: Any, low: float, high: float, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number or number in (float("inf"), float("-inf")):  # NaN / inf
        return default
    return round(min(high, max(low, number)), 3)


def _int_clamp(value: Any, low: int, high: int, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return min(high, max(low, number))


def _bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        if value.strip().lower() in ("true", "1", "yes", "on"):
            return True
        if value.strip().lower() in ("false", "0", "no", "off"):
            return False
    return default


def normalize_engraving_style(raw: Any = None) -> dict[str, Any]:
    """Return a complete, bounded engraving style.  Bad values fall back safely."""
    base = dict(DEFAULT_STYLE)
    if isinstance(raw, dict):
        preset = str(raw.get("preset") or "").strip().lower()
        if preset in STYLE_PRESETS:
            base.update(STYLE_PRESETS[preset])
            base["preset"] = preset
        elif preset and preset not in STYLE_PRESETS:
            base["preset"] = "publication"
        source = raw
    else:
        source = {}

    out: dict[str, Any] = dict(base)
    out["schema_version"] = ENGRAVING_SCHEMA_VERSION
    page = str(source.get("page_size") or base["page_size"]).strip().lower()
    out["page_size"] = "Letter" if page in ("letter", "us-letter") else "A4"
    orientation = str(source.get("orientation") or base["orientation"]).strip().lower()
    out["orientation"] = "landscape" if orientation == "landscape" else "portrait"
    for key, (low, high) in _NUMERIC_RANGES.items():
        out[key] = _clamp(source.get(key, base.get(key)), low, high, float(base[key]))
    for key in _BOOL_KEYS:
        out[key] = _bool(source.get(key, base.get(key)), bool(base[key]))
    per_system = _int_clamp(
        source.get("measures_per_system", base["measures_per_system"]), 1, 8, int(base["measures_per_system"])
    )
    first = _int_clamp(
        source.get("first_system_measures", base["first_system_measures"]), 1, 8, int(base["first_system_measures"])
    )
    out["measures_per_system"] = per_system
    out["first_system_measures"] = first
    return out


def engraving_style_from_doc(doc: Any) -> dict[str, Any]:
    """Read the style from a score document, applying defaults when absent."""
    if not isinstance(doc, dict):
        return normalize_engraving_style()
    raw = doc.get("engraving_style")
    return normalize_engraving_style(raw if isinstance(raw, dict) else None)


def list_engraving_presets() -> list[dict[str, Any]]:
    """Metadata for UI presets — the values returned are already normalized."""
    return [
        {
            "id": preset_id,
            "name": preset_id.replace("_", " ").title(),
            "style": normalize_engraving_style({"preset": preset_id}),
        }
        for preset_id in STYLE_PRESETS
    ]


def page_dimensions_mm(style: dict[str, Any]) -> tuple[float, float]:
    """Physical page width and height in millimetres, orientation applied."""
    width, height = PAGE_SIZES_MM["letter" if str(style.get("page_size")).lower() == "letter" else "a4"]
    if str(style.get("orientation")) == "landscape":
        width, height = height, width
    return width, height


def _tenths(mm: float, staff_height_mm: float) -> float:
    return round(float(mm) * 40.0 / max(1.0, float(staff_height_mm)), 2)


def style_to_musicxml_defaults(style: dict[str, Any]) -> list[str]:
    """MusicXML `<defaults>` lines (scaling, page, system and staff layout)."""
    clean = normalize_engraving_style(style)
    width_mm, height_mm = page_dimensions_mm(clean)
    staff_mm = float(clean["staff_height_mm"])
    return [
        "  <defaults>",
        f"    <scaling><millimeters>{staff_mm:g}</millimeters><tenths>40</tenths></scaling>",
        "    <page-layout>",
        f"      <page-height>{_tenths(height_mm, staff_mm):g}</page-height>",
        f"      <page-width>{_tenths(width_mm, staff_mm):g}</page-width>",
        "      <page-margins type=\"both\">",
        f"        <left-margin>{_tenths(float(clean['margin_left']), staff_mm):g}</left-margin>",
        f"        <right-margin>{_tenths(float(clean['margin_right']), staff_mm):g}</right-margin>",
        f"        <top-margin>{_tenths(float(clean['margin_top']), staff_mm):g}</top-margin>",
        f"        <bottom-margin>{_tenths(float(clean['margin_bottom']), staff_mm):g}</bottom-margin>",
        "      </page-margins>",
        "    </page-layout>",
        "    <system-layout>",
        "      <system-margins>",
        f"        <left-margin>0</left-margin><right-margin>0</right-margin>",
        "      </system-margins>",
        f"      <top-system-distance>{float(clean['system_distance']):g}</top-system-distance>",
        "    </system-layout>",
        "    <staff-layout>",
        f"      <staff-distance>{float(clean['staff_distance']):g}</staff-distance>",
        "    </staff-layout>",
        "  </defaults>",
    ]


def style_to_musicxml_credits(
    style: dict[str, Any],
    *,
    title: str,
    subtitle: str = "",
    composer: str = "",
    lyricist: str = "",
) -> list[str]:
    """MusicXML `<credit>` lines for the visible page header."""
    from xml.sax.saxutils import escape

    clean = normalize_engraving_style(style)
    width_mm, height_mm = page_dimensions_mm(clean)
    staff_mm = float(clean["staff_height_mm"])
    right_x = _tenths(width_mm - float(clean["margin_right"]), staff_mm)
    left_x = _tenths(float(clean["margin_left"]), staff_mm)
    top_y = _tenths(height_mm - float(clean["margin_top"]), staff_mm)
    lines: list[str] = []

    def add(credit_type: str, text: str, x: float, y: float, justify: str, size: int) -> None:
        if not text.strip():
            return
        lines.append(f'  <credit page="1"><credit-type>{credit_type}</credit-type>')
        lines.append(
            f'    <credit-words default-x="{x:g}" default-y="{y:g}" justify="{justify}" '
            f'valign="top" font-size="{size}">{escape(text)}</credit-words>'
        )
        lines.append("  </credit>")

    center = _tenths(width_mm / 2.0, staff_mm)
    if clean["show_title"]:
        add("title", title, center, top_y, "center", 20)
    if clean["show_subtitle"]:
        add("subtitle", subtitle, center, top_y - 10, "center", 13)
    if clean["show_composer"]:
        add("composer", composer, right_x, top_y - 10, "right", 12)
    if clean["show_lyricist"]:
        add("lyricist", lyricist, left_x, top_y - 10, "left", 12)
    return lines


def system_break_before(style: dict[str, Any], measure_index: int) -> bool:
    """True when a `<print new-system="yes"/>` belongs before this 0-based measure."""
    clean = normalize_engraving_style(style)
    index = int(measure_index)
    if index <= 0:
        return False
    first = int(clean["first_system_measures"])
    if index < first:
        return False
    return (index - first) % int(clean["measures_per_system"]) == 0


def style_to_verovio_options(style: dict[str, Any]) -> dict[str, Any]:
    """Verovio options for the page-accurate proof and PDF export."""
    clean = normalize_engraving_style(style)
    width_mm, height_mm = page_dimensions_mm(clean)
    return {
        "pageWidth": round(width_mm * 10),
        "pageHeight": round(height_mm * 10),
        "pageMarginTop": round(float(clean["margin_top"]) * 10),
        "pageMarginBottom": round(float(clean["margin_bottom"]) * 10),
        "pageMarginLeft": round(float(clean["margin_left"]) * 10),
        "pageMarginRight": round(float(clean["margin_right"]) * 10),
        "scale": 40,
        "adjustPageHeight": False,
        # Verovio's spacingStaff is measured in staff spaces (default 12) and
        # spacingSystem in 1/5 of our tenth-based system distance (default 4).
        "spacingStaff": float(clean["staff_distance"]),
        "spacingSystem": round(float(clean["system_distance"]) / 5.0, 3),
        "breaks": "auto",
        "footer": "auto",
        "header": "auto" if clean["show_title"] or clean["show_composer"] else "none",
    }


def preflight_score_doc(doc: dict[str, Any], style: dict[str, Any] | None = None) -> dict[str, Any]:
    """Publication-readiness checks derived from the score and engraving style.

    Findings are advisory by design: a musician may intentionally use an
    enharmonic spelling or leave a composer blank.  ``ready`` is false only for
    blocking errors, so the UI never silently rejects a valid artistic choice.
    """
    clean_style = normalize_engraving_style(style if style is not None else engraving_style_from_doc(doc))
    findings: list[dict[str, Any]] = []

    def add(severity: str, code: str, message: str, measure: int | None = None, part: str | None = None) -> None:
        findings.append({
            "severity": severity, "code": code, "message": message,
            "measure": measure, "part": part,
        })

    title = str((doc or {}).get("title") or "").strip()
    if clean_style["show_title"] and (not title or title.lower() == "untitled score"):
        add("warning", "credits.title_missing", "Give the score a title before publication.")
    if clean_style["show_composer"] and not str((doc or {}).get("composer") or "").strip():
        add("info", "credits.composer_missing", "No composer credit is set; the page header will omit it.")

    parts = (doc or {}).get("parts") if isinstance(doc, dict) else None
    if not isinstance(parts, list) or not parts:
        add("error", "structure.no_parts", "The score has no parts.")
        parts = []
    for part in parts:
        if not isinstance(part, dict):
            continue
        pname = str(part.get("name") or "").strip()
        if clean_style["show_part_names"] and not pname:
            add("warning", "credits.part_name_missing", "A part has no name for the first system.", part=str(part.get("id") or ""))
        if clean_style["show_part_abbreviations"] and not str(part.get("abbreviation") or "").strip():
            add("info", "credits.part_abbreviation_missing", "A part has no short name for later systems.", part=str(part.get("id") or ""))
        sounding = 0
        for m_idx, measure in enumerate(part.get("measures") or []):
            if not isinstance(measure, dict):
                continue
            key = str(measure.get("key") or (doc or {}).get("key") or "C major")
            for voice in measure.get("voices") or []:
                if not isinstance(voice, dict):
                    continue
                for note in voice.get("notes") or []:
                    if not isinstance(note, dict) or note.get("rest"):
                        continue
                    sounding += 1
                    if note.get("accidental") is not None:
                        continue
                    spelled = str(note.get("spelled") or "")
                    try:
                        from .score_doc import spelling_map_for_key

                        expected = spelling_map_for_key(key).get(int(note.get("pitch", 0)) % 12)
                    except Exception:  # unknown key or malformed note: structural validator owns this
                        expected = None
                    if expected and spelled:
                        head, alter = spelled[0].upper(), 1 if "#" in spelled else (-1 if "b" in spelled else 0)
                        if head != expected[0] or alter != int(expected[1]):
                            add(
                                "warning", "spelling.out_of_key",
                                f"{spelled} is spelled outside {key}; add an accidental if this is intentional.",
                                measure=m_idx + 1, part=str(part.get("id") or ""),
                            )
                            break
        if sounding == 0:
            add("info", "content.empty_part", "This part contains only rests.", part=str(part.get("id") or ""))

    count = max((len(p.get("measures") or []) for p in parts if isinstance(p, dict)), default=0)
    if count > int(clean_style["first_system_measures"]):
        add(
            "info", "layout.system_breaks",
            f"{count} measures will be cast across systems of "
            f"{clean_style['first_system_measures']}/{clean_style['measures_per_system']} bars.",
        )
    if int(clean_style["measures_per_system"]) >= 6:
        add("warning", "layout.dense_system", "Six or more bars per system can be hard to read in print.")

    errors = [f for f in findings if f["severity"] == "error"]
    warnings = [f for f in findings if f["severity"] == "warning"]
    return {
        "ready": not errors,
        "preset": clean_style["preset"],
        "page_size": clean_style["page_size"],
        "counts": {"errors": len(errors), "warnings": len(warnings), "info": len(findings) - len(errors) - len(warnings)},
        "findings": findings,
    }
