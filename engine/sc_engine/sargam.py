"""Indian Sargam notation: written notes -> Sa Re Ga Ma tokens.

Scope
-----
This is a *notation mapping*, not a raga classifier. It uses the standard
twelve-swarasthana equal-tempered reference model with a movable Sa:

    Sa, komal Re, Re, komal Ga, Ga, Ma, tivra Ma, Pa, komal Dha, Dha,
    komal Ni, Ni  (semitone offsets 0..11 from Sa)

Registers are relative to Madhya Sa: notes below it are Mandra (dot below),
notes above it are Tar (dot above). Sa is set by the score's key estimate by
default, or by the user; it can be any pitch class. A scale template is one of
the ten Bhatkhande thaats (or all 12 notes); a thaat is a parent scale, not a
raga. Actual performed intonation (shruti) and ornaments (gamaka/meend) are
not inferred here.

Sources are recorded in docs/research/INDIAN_SARGAM.md.
"""

from __future__ import annotations

from typing import Any

SARGAM_SCHEMA_VERSION = "1.0.0"

TONIC_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]

_TONIC_ALIASES: dict[str, str] = {
    "c": "C", "b#": "C",
    "c#": "C#", "db": "C#",
    "d": "D",
    "d#": "D#", "eb": "D#",
    "e": "E", "fb": "E",
    "f": "F", "e#": "F",
    "f#": "F#", "gb": "F#",
    "g": "G",
    "g#": "G#", "ab": "G#",
    "a": "A",
    "a#": "A#", "bb": "A#",
    "b": "B", "cb": "B",
}

# Twelve swarasthanas, indexed by semitone offset from Sa.
_SWARA_ROWS: list[tuple[int, str, str]] = [
    (0, "Sa", "shuddha"),
    (1, "Re", "komal"),
    (2, "Re", "shuddha"),
    (3, "Ga", "komal"),
    (4, "Ga", "shuddha"),
    (5, "Ma", "shuddha"),
    (6, "Ma", "tivra"),
    (7, "Pa", "shuddha"),
    (8, "Dha", "komal"),
    (9, "Dha", "shuddha"),
    (10, "Ni", "komal"),
    (11, "Ni", "shuddha"),
]

SWARAS: list[dict[str, Any]] = [
    {"offset": offset, "name": name, "variant": variant}
    for offset, name, variant in _SWARA_ROWS
]

# Bhatkhande's ten thaats as semitone offsets from Sa. Text pattern uses the
# conventions: uppercase = shuddha, lowercase = komal, ^ = tivra Ma.
THAATS: list[dict[str, Any]] = [
    {"id": "bilawal", "name": "Bilawal", "offsets": (0, 2, 4, 5, 7, 9, 11), "pattern": "Sa Re Ga Ma Pa Dha Ni"},
    {"id": "kalyan", "name": "Kalyan", "offsets": (0, 2, 4, 6, 7, 9, 11), "pattern": "Sa Re Ga Ma^ Pa Dha Ni"},
    {"id": "khamaj", "name": "Khamaj", "offsets": (0, 2, 4, 5, 7, 9, 10), "pattern": "Sa Re Ga Ma Pa Dha ni"},
    {"id": "bhairav", "name": "Bhairav", "offsets": (0, 1, 4, 5, 7, 8, 11), "pattern": "Sa re Ga Ma Pa dha Ni"},
    {"id": "poorvi", "name": "Poorvi", "offsets": (0, 1, 4, 6, 7, 8, 11), "pattern": "Sa re Ga Ma^ Pa dha Ni"},
    {"id": "marwa", "name": "Marwa", "offsets": (0, 1, 4, 6, 7, 9, 11), "pattern": "Sa re Ga Ma^ Pa Dha Ni"},
    {"id": "kafi", "name": "Kafi", "offsets": (0, 2, 3, 5, 7, 9, 10), "pattern": "Sa Re ga Ma Pa Dha ni"},
    {"id": "asavari", "name": "Asavari", "offsets": (0, 2, 3, 5, 7, 8, 10), "pattern": "Sa Re ga Ma Pa dha ni"},
    {"id": "bhairavi", "name": "Bhairavi", "offsets": (0, 1, 3, 5, 7, 8, 10), "pattern": "Sa re ga Ma Pa dha ni"},
    {"id": "todi", "name": "Todi", "offsets": (0, 1, 3, 6, 7, 8, 11), "pattern": "Sa re ga Ma^ Pa dha Ni"},
]

CHROMATIC_ID = "chromatic"
CHROMATIC_NAME = "All 12 notes"
CHROMATIC_PATTERN = "Sa re Re ga Ga Ma Ma^ Pa dha Dha ni Ni"

THAAT_BY_ID: dict[str, dict[str, Any]] = {t["id"]: t for t in THAATS}
_SWARA_BY_OFFSET: dict[int, dict[str, Any]] = {s["offset"]: s for s in SWARAS}

SARGAM_NOTICE = (
    "Sa is movable and follows the score key estimate unless you change it. "
    "The scale is a parent thaat template, not raga identification. "
    "Swara labels use equal-tempered semitones; shruti and ornament detail are not shown."
)


class SargamError(ValueError):
    """Raised when Sargam parameters or score data are invalid."""


def normalize_tonic(value: str) -> str:
    """Return canonical sharp tonic name (C, C#, D, ...) or raise SargamError."""
    key = str(value or "").strip()
    canonical = _TONIC_ALIASES.get(key.lower())
    if canonical is None:
        raise SargamError(f"Unknown Sa pitch class '{value}'. Use one of: {', '.join(TONIC_NAMES)}.")
    return canonical


def tonic_pc(value: str) -> int:
    return TONIC_NAMES.index(normalize_tonic(value))


def key_to_tonic_pc(key_name: str | None) -> int | None:
    """Extract the tonic pitch class from a key name such as 'C major' / 'A minor'."""
    if not key_name:
        return None
    token = str(key_name).strip().split()[0] if str(key_name).strip() else ""
    canonical = _TONIC_ALIASES.get(token.lower())
    if canonical is None:
        return None
    return TONIC_NAMES.index(canonical)


def normalize_thaat(value: str, *, allow_auto: bool = False) -> str:
    key = str(value or "").strip().lower()
    if allow_auto and key in ("auto", ""):
        return "auto"
    if key in ("bilaval",):
        key = "bilawal"
    if key in ("purvi", "pooravi"):
        key = "poorvi"
    if key == CHROMATIC_ID:
        return CHROMATIC_ID
    if key not in THAAT_BY_ID:
        choices = ", ".join([t["id"] for t in THAATS] + [CHROMATIC_ID])
        raise SargamError(f"Unknown scale '{value}'. Use 'auto' or one of: {choices}.")
    return key


def _register_name(register: int) -> str:
    if register == 0:
        return "madhya"
    if register == -1:
        return "mandra"
    if register == 1:
        return "tar"
    return "mandra" if register < 0 else "tar"


def _register_aria(register: int) -> str:
    if register == 0:
        return "madhya (middle) octave"
    if register == -1:
        return "mandra (lower) octave"
    if register == 1:
        return "tar (upper) octave"
    if register < 0:
        return f"{abs(register)} octaves below madhya"
    return f"{register} octaves above madhya"


def midi_to_swara(midi: int, sa_midi: int) -> dict[str, Any]:
    """Map an absolute MIDI pitch to a swara relative to Madhya Sa at ``sa_midi``."""
    rel = int(midi) - int(sa_midi)
    register, offset = divmod(rel, 12)
    row = _SWARA_BY_OFFSET[offset]
    name = str(row["name"])
    variant = str(row["variant"])
    if variant == "komal":
        text_name = name.lower()
        spoken = f"Komal {name}"
    elif variant == "tivra":
        text_name = f"{name}^"
        spoken = f"Tivra {name}"
    else:
        text_name = name
        spoken = name
    suffix = "'" * register if register > 0 else "," * (-register)
    return {
        "offset": offset,
        "swara": name,
        "variant": variant,
        "register": register,
        "register_name": _register_name(register),
        "midi": int(midi),
        "sa_midi": int(sa_midi),
        "label": spoken,
        "text": text_name + suffix,
        "aria": f"{spoken}, {_register_aria(register)}",
    }


def _format_beats(beats: float) -> str:
    """Compact label for a duration in meter beats (denominator-note units)."""
    if beats <= 0:
        return "0"
    for denom, glyphs in (
        (2, {1: "½"}),
        (4, {1: "¼", 2: "½", 3: "¾"}),
        (3, {1: "⅓", 2: "⅔"}),
        (8, {1: "⅛", 3: "⅜", 5: "⅝", 7: "⅞"}),
    ):
        n = round(beats * denom)
        if n > 0 and abs(n / denom - beats) < 0.02:
            whole, rem = divmod(n, denom)
            if rem == 0:
                return str(whole)
            return ("" if whole == 0 else str(whole)) + glyphs[rem]
    return f"{beats:g}"


def _beat_quarters(meter: str | None) -> float:
    """Length of one beat in quarter notes for a meter such as 4/4 or 6/8."""
    text = str(meter or "4/4")
    try:
        _num, den = text.split("/", 1)
        den_i = int(den)
        if den_i > 0:
            return 4.0 / den_i
    except Exception:
        pass
    return 1.0


def _primary_written_notes(score_map: dict[str, Any]) -> list[dict[str, Any]]:
    notes: list[dict[str, Any]] = []
    for wn in score_map.get("written_notes") or []:
        if not isinstance(wn, dict):
            continue
        if wn.get("tie") in ("stop", "continue"):
            continue
        pitch = wn.get("pitch")
        if not isinstance(pitch, (int, float)):
            continue
        notes.append(wn)
    return notes


def _pitch_weights(notes: list[dict[str, Any]]) -> list[float]:
    weights = [0.0] * 12
    for wn in notes:
        pitch = int(wn.get("pitch", 0))
        length = float(wn.get("q_len") or 0.25)
        weights[pitch % 12] += max(0.01, min(length, 8.0))
    return weights


def estimate_thaat(weights: list[float], sa_pc: int) -> str:
    """Pick the thaat template that covers the most note duration for this Sa."""
    total = sum(weights)
    if total <= 0:
        return "bilawal"
    rel = [0.0] * 12
    for pc, weight in enumerate(weights):
        rel[(pc - sa_pc) % 12] += weight
    best_id = THAATS[0]["id"]
    best_score = -1.0
    for thaat in THAATS:
        score = sum(rel[o] for o in thaat["offsets"]) / total
        if score > best_score + 1e-12:
            best_score = score
            best_id = thaat["id"]
    return best_id


def sargam_options() -> dict[str, Any]:
    """Lists for selectors and the health endpoint."""
    return {
        "tonics": [{"pc": i, "name": name} for i, name in enumerate(TONIC_NAMES)],
        "thaats": [
            {"id": t["id"], "name": t["name"], "pattern": t["pattern"], "chromatic": False}
            for t in THAATS
        ]
        + [{"id": CHROMATIC_ID, "name": CHROMATIC_NAME, "pattern": CHROMATIC_PATTERN, "chromatic": True}],
    }


def _resolve_sa(score_map: dict[str, Any], sa: str | None, weights: list[float]) -> dict[str, Any]:
    if sa is None or str(sa).strip().lower() in ("", "auto"):
        pc = key_to_tonic_pc(score_map.get("key"))
        if pc is not None:
            conf = score_map.get("key_confidence")
            return {
                "pc": pc,
                "source": "key_estimate",
                "confidence": float(conf) if isinstance(conf, (int, float)) else None,
                "confidence_kind": "key_estimate",
            }
        if sum(weights) > 0:
            pc = max(range(12), key=lambda i: weights[i])
            total = sum(weights)
            conf = round(float(weights[pc] / total), 4) if total > 0 else None
        else:
            pc = 0
            conf = None
        return {"pc": pc, "source": "note_histogram", "confidence": conf, "confidence_kind": "note_histogram"}
    return {"pc": tonic_pc(str(sa)), "source": "manual", "confidence": 1.0, "confidence_kind": "manual"}


def _resolve_thaat(score_map: dict[str, Any], thaat: str | None, weights: list[float], sa_pc: int) -> dict[str, Any]:
    requested = normalize_thaat(thaat or "auto", allow_auto=True)
    if requested == "auto":
        chosen = estimate_thaat(weights, sa_pc)
        t = THAAT_BY_ID[chosen]
        return {
            "id": t["id"], "name": t["name"], "pattern": t["pattern"],
            "offsets": list(t["offsets"]), "auto": True, "chromatic": False,
        }
    if requested == CHROMATIC_ID:
        return {
            "id": CHROMATIC_ID, "name": CHROMATIC_NAME, "pattern": CHROMATIC_PATTERN,
            "offsets": list(range(12)), "auto": False, "chromatic": True,
        }
    t = THAAT_BY_ID[requested]
    return {
        "id": t["id"], "name": t["name"], "pattern": t["pattern"],
        "offsets": list(t["offsets"]), "auto": False, "chromatic": False,
    }


def _madhya_sa_midi(pitches: list[int], sa_pc: int) -> int:
    """Place Madhya Sa just below the median note so registers stay readable."""
    if not pitches:
        return 60 + sa_pc  # C4..B4 base when there are no notes
    ordered = sorted(int(p) for p in pitches)
    median = ordered[len(ordered) // 2]
    candidate = (median // 12) * 12 + sa_pc
    if candidate > median:
        candidate -= 12
    return candidate


def build_sargam(
    score_map: dict[str, Any],
    *,
    sa: str | None = "auto",
    thaat: str | None = "auto",
) -> dict[str, Any]:
    """Convert a ScoreMap's written notes into a Sargam document."""
    if not isinstance(score_map, dict):
        raise SargamError("Score map is not available.")
    written = _primary_written_notes(score_map)
    weights = _pitch_weights(written)
    sa_info = _resolve_sa(score_map, sa, weights)
    sa_pc = int(sa_info["pc"])
    thaat_info = _resolve_thaat(score_map, thaat, weights, sa_pc)
    scale_offsets = set(int(o) for o in thaat_info["offsets"])

    all_pitches = [int(wn["pitch"]) for wn in (score_map.get("written_notes") or []) if isinstance(wn.get("pitch"), (int, float))]
    sa_midi = _madhya_sa_midi(all_pitches, sa_pc)

    measures_in = [m for m in (score_map.get("measures") or []) if isinstance(m, dict)]
    measures_in.sort(key=lambda m: int(m.get("number") or m.get("index") or 0))
    if not measures_in and (score_map.get("written_notes") or []):
        measures_in = [{"number": 1, "meter": score_map.get("meter") or "4/4"}]

    by_measure: dict[int, list[dict[str, Any]]] = {}
    for wn in score_map.get("written_notes") or []:
        if not isinstance(wn, dict) or not isinstance(wn.get("pitch"), (int, float)):
            continue
        try:
            number = int(wn.get("measure"))
        except (TypeError, ValueError):
            continue
        by_measure.setdefault(number, []).append(wn)

    measures_out: list[dict[str, Any]] = []
    outside_count = 0
    for m in measures_in:
        number = int(m.get("number") or m.get("index") or 0)
        meter = str(m.get("meter") or score_map.get("meter") or "4/4")
        beat_q = _beat_quarters(meter)
        m_notes = [wn for wn in by_measure.get(number, []) if isinstance(wn, dict)]
        # A note attached to a measure number not listed above is handled below.
        row_notes: dict[tuple[str, int], list[dict[str, Any]]] = {}
        for wn in m_notes:
            staff = str(wn.get("staff") or "RH")
            try:
                voice = int(wn.get("voice") or 1)
            except (TypeError, ValueError):
                voice = 1
            row_notes.setdefault((staff, voice), []).append(wn)

        staff_order = {"RH": 0, "LH": 1}
        rows_sorted = sorted(row_notes.keys(), key=lambda k: (staff_order.get(k[0], 2), k[0], k[1]))
        voices_per_staff: dict[str, int] = {}
        for staff, _voice in rows_sorted:
            voices_per_staff[staff] = voices_per_staff.get(staff, 0) + 1

        rows_out: list[dict[str, Any]] = []
        for staff, voice in rows_sorted:
            notes = row_notes[(staff, voice)]
            cells_map: dict[tuple[float, float, str], list[dict[str, Any]]] = {}
            for wn in notes:
                offset_q = wn.get("offset_in_measure_q")
                if not isinstance(offset_q, (int, float)):
                    offset_q = wn.get("q_on") or 0.0
                q_len = wn.get("q_len")
                if not isinstance(q_len, (int, float)) or q_len <= 0:
                    q_len = 0.25
                tie = str(wn.get("tie") or "")
                key = (round(float(offset_q), 4), round(float(q_len), 4), tie)
                cells_map.setdefault(key, []).append(wn)

            cells_out: list[dict[str, Any]] = []
            for (_offset_q, _q_len, tie), cell_notes in sorted(cells_map.items(), key=lambda kv: (kv[0][0], -max(int(n["pitch"]) for n in kv[1]))):
                q_len = float(cell_notes[0].get("q_len") or 0.25)
                beats = round(q_len / beat_q, 4) if beat_q > 0 else round(q_len, 4)
                beat_label = _format_beats(beats)
                continuation = tie in ("stop", "continue")
                swaras_out: list[dict[str, Any]] = []
                if not continuation:
                    for wn in sorted(cell_notes, key=lambda n: -int(n["pitch"])):
                        sw = midi_to_swara(int(wn["pitch"]), sa_midi)
                        outside = sw["offset"] not in scale_offsets
                        if outside:
                            outside_count += 1
                        sw.update({
                            "outside_scale": outside,
                            "spelled": wn.get("spelled"),
                            "source_event_id": wn.get("source_event_id"),
                            "edited": bool(wn.get("edited")),
                        })
                        swaras_out.append(sw)
                beat_word = "beat" if abs(beats - 1.0) < 0.01 else "beats"
                if continuation:
                    aria = f"Held note, {beat_label} {beat_word}"
                else:
                    aria = "; ".join(sw["aria"] for sw in swaras_out) + f"; {beat_label} {beat_word}"
                cells_out.append({
                    "offset_q": _offset_q,
                    "q_len": _q_len,
                    "beats": beats,
                    "beat_label": beat_label,
                    "tie": tie or None,
                    "continuation": continuation,
                    "swaras": swaras_out,
                    "aria": aria,
                })

            label = ""
            if len(rows_sorted) > 1:
                if staff_order.get(staff, 2) < 2:
                    label = staff if voices_per_staff.get(staff, 0) == 1 else f"{staff} v{voice}"
                else:
                    label = staff
            rows_out.append({"label": label, "staff": staff, "voice": voice, "cells": cells_out})

        measures_out.append({
            "number": number,
            "meter": meter,
            "is_pickup": bool(m.get("is_pickup", False)),
            "start_sec": m.get("start_sec"),
            "end_sec": m.get("end_sec"),
            "rows": rows_out,
        })

    listed_numbers = {int(m.get("number") or m.get("index") or 0) for m in measures_in}
    stray_numbers = sorted(n for n in by_measure if n not in listed_numbers)
    if stray_numbers:
        # Defensive: keep notes whose measure number was not in the measure list.
        for number in stray_numbers:
            notes = by_measure[number]
            rows = []
            cells = []
            for i, wn in enumerate(sorted(notes, key=lambda n: (float(n.get("q_on") or 0), -int(n["pitch"])))):
                sw = midi_to_swara(int(wn["pitch"]), sa_midi)
                outside = sw["offset"] not in scale_offsets
                if outside:
                    outside_count += 1
                sw.update({
                    "outside_scale": outside,
                    "spelled": wn.get("spelled"),
                    "source_event_id": wn.get("source_event_id"),
                    "edited": bool(wn.get("edited")),
                })
                beat_label = "1"
                cells.append({
                    "offset_q": float(wn.get("offset_in_measure_q") or 0.0),
                    "q_len": float(wn.get("q_len") or 0.25),
                    "beats": 1.0,
                    "beat_label": beat_label,
                    "tie": None,
                    "continuation": False,
                    "swaras": [sw],
                    "aria": f"{sw['aria']}; {beat_label} beat",
                })
            rows.append({"label": "", "staff": "RH", "voice": 1, "cells": cells})
            measures_out.append({"number": number, "meter": score_map.get("meter") or "4/4", "is_pickup": False,
                                 "start_sec": None, "end_sec": None, "rows": rows})

    warnings: list[str] = []
    if not written:
        warnings.append("No written notes were available for Sargam. Check the score or edit the notes.")
    if outside_count and not thaat_info["chromatic"]:
        warnings.append(
            f"{outside_count} note{'s' if outside_count != 1 else ''} fall outside the selected scale template; "
            "they are marked in terracotta."
        )
    return {
        "kind": "sargam",
        "schema_version": SARGAM_SCHEMA_VERSION,
        "title": score_map.get("title") or "",
        "sa": {
            "pc": sa_pc,
            "name": TONIC_NAMES[sa_pc],
            "midi": sa_midi,
            "octave": sa_midi // 12 - 1,
            "label": f"{TONIC_NAMES[sa_pc]}{sa_midi // 12 - 1}",
            "source": sa_info["source"],
            "confidence": sa_info.get("confidence"),
            "confidence_kind": sa_info.get("confidence_kind"),
        },
        "thaat": thaat_info,
        "measures": measures_out,
        "warnings": warnings,
        "notice": SARGAM_NOTICE,
    }


def _cell_text(cell: dict[str, Any]) -> str:
    if cell.get("continuation"):
        body = "-"
    else:
        body = "/".join(str(sw.get("text") or "") for sw in cell.get("swaras") or [])
        if not body:
            body = "-"
    return f"{body}({cell.get('beat_label')})"


def sargam_to_text(doc: dict[str, Any]) -> str:
    """Plain-text Sargam sheet with a legend; used by the text download."""
    title = doc.get("title") or "ScoreScribe"
    sa = doc.get("sa") or {}
    thaat = doc.get("thaat") or {}
    sa_note = " (estimated from key)" if sa.get("source") == "key_estimate" else (
        " (estimated from notes)" if sa.get("source") == "note_histogram" else ""
    )
    if isinstance(sa.get("confidence"), (int, float)):
        sa_note += f", confidence {float(sa['confidence']):.2f}"
    scale_note = " (estimated)" if thaat.get("auto") else ""
    lines = [
        f"music-notation-extractor Sargam - {title}",
        f"Sa = {sa.get('name', '?')} ({sa.get('label', '?')}){sa_note}",
        f"Scale = {thaat.get('name', '?')}{scale_note}",
        "Marks: lowercase = komal, ^ = tivra Ma, ' = upper octave, , = lower octave, - = held, / = notes together",
        "Durations in ( ) are meter beats. Sa and scale are estimates; a thaat is not a raga.",
        "",
    ]
    measures = doc.get("measures") or []
    if not measures:
        lines.append("(no measures)")
    for measure in measures:
        number = measure.get("number", "?")
        rows = measure.get("rows") or []
        if not rows:
            lines.append(f"M{number}: (no notes)")
            continue
        if len(rows) == 1:
            cells = " ".join(_cell_text(c) for c in rows[0].get("cells") or []) or "(no notes)"
            lines.append(f"M{number}: {cells}")
        else:
            for row in rows:
                label = row.get("label") or "Line"
                cells = " ".join(_cell_text(c) for c in row.get("cells") or []) or "(no notes)"
                lines.append(f"M{number} {label}: {cells}")
    for warning in doc.get("warnings") or []:
        lines.append(f"Note: {warning}")
    lines.append(f"Note: {doc.get('notice') or SARGAM_NOTICE}")
    return "\n".join(lines) + "\n"
