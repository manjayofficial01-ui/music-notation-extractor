"""Direct MusicXML -> ``score_doc`` parser that preserves written notation.

Unlike the legacy event pipeline (which flattens everything into one piano part
through ``NoteEvent`` and ``build_score``), this parser reads MusicXML XML
directly and keeps:
- every ``<part>`` (name, abbreviation, instrument, GM program, written staves,
  clefs, explicit ``<transpose>``),
- per-measure ``meter``, ``key``/``fifths`` (written key for transposing parts),
  pickup flags, repeat barlines and clef changes,
- exact written ``<step>``/``<alter>``/``<octave>`` spelling (no enharmonic
  respelling), voices and staves from ``<voice>`` and ``<staff>``, ``<chord/>``
  groupings, sustain ``<tie>`` values, articulations and lyrics,
- ``<slur>`` start/stop pairs (matched by ``number``), ``<dynamics>`` marks,
  ``<wedge>`` hairpins (start/stop pairs matched by ``number`` and split into
  per-measure segments when crossing barlines), text ``<words>``/``<rehearsal>``
  directions, ``<metronome>``/``<sound tempo>`` tempo changes and ``<harmony>``
  chord symbols.

Used by ``importing.import_score_file`` for MusicXML inputs (with a graceful
fallback to the legacy path when a file cannot be represented in ``score_doc``).
"""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from . import theory as _theory
from .chords import parse_chord_symbol
from .score_doc import (
    ACCIDENTALS,
    CLEFS,
    DIVISIONS,
    DYNAMICS,
    INSTRUMENTS,
    MAX_MEASURES,
    MAX_PARTS,
    key_fifths,
    key_from_fifths,
    key_is_minor,
    meter_quarters,
    normalize_score_doc,
    qround,
    spelled_from_parts,
    validate_score_doc,
)

_LETTER_SEMITONES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}

_CLEF_MAP = {
    "treble": "treble",
    "bass": "bass",
    "alto": "alto",
    "tenor": "tenor",
    "percussion": "percussion",
    "treble-8vb": "treble-8vb",
}

_ART_MAP = {
    "staccato": "staccato",
    "accent": "accent",
    "tenuto": "tenuto",
    "strong-accent": "marcato",
    "marcato": "marcato",
}

_KIND_TO_SUFFIX = {
    "major": "",
    "minor": "m",
    "dominant": "7",
    "major-seventh": "maj7",
    "minor-seventh": "m7",
    "diminished": "dim",
    "diminished-seventh": "dim7",
    "half-diminished": "m7b5",
    "augmented": "aug",
    "suspended-fourth": "sus4",
    "suspended-second": "sus2",
}

# Recognised extra dynamics that are outside score_doc's 6 basic marks; they are
# preserved as text directions rather than dropped.
_EXTRA_DYNAMICS = {
    "ppp", "ffff", "fff", "sfz", "sfp", "sfzp", "fp", "fz", "rf", "rfz", "ffp", "poco",
}

_INSTRUMENT_HINTS: list[tuple[str, str]] = [
    ("clarinet", "clarinet"),
    ("flute", "flute"),
    ("piccolo", "flute"),
    ("oboe", "oboe"),
    ("bassoon", "bassoon"),
    ("horn", "horn"),
    ("trumpet", "trumpet"),
    ("cornet", "trumpet"),
    ("trombone", "trombone"),
    ("tuba", "trombone"),
    ("sax", "sax"),
    ("viola", "viola"),
    ("cello", "cello"),
    ("contrabass", "contrabass"),
    ("double bass", "contrabass"),
    ("violin", "violin"),
    ("strings", "strings"),
    ("harp", "harp"),
    ("organ", "organ"),
    ("harpsichord", "harpsichord"),
    ("electric piano", "electric_piano"),
    ("piano", "piano"),
    ("keyboard", "piano"),
    ("guitar", "guitar"),
    ("bass guitar", "bass"),
    ("bass", "bass"),
    ("choir", "choir"),
    ("voice", "voice"),
    ("vocal", "voice"),
    ("drum", "percussion"),
    ("percussion", "percussion"),
    ("timpani", "percussion"),
]


def _local(tag: Any) -> str:
    s = str(tag or "")
    return s.rsplit("}", 1)[-1] if "}" in s else s


def _children(el: ET.Element, name: str) -> list[ET.Element]:
    return [c for c in list(el) if _local(c.tag) == name]


def _child(el: ET.Element, name: str) -> ET.Element | None:
    for c in list(el):
        if _local(c.tag) == name:
            return c
    return None


def _descendants(el: ET.Element, name: str) -> list[ET.Element]:
    return [c for c in el.iter() if _local(c.tag) == name]


def _text(el: ET.Element | None, default: str = "") -> str:
    if el is None or el.text is None:
        return default
    return el.text.strip()


def musicxml_file_to_text(path: str | Path) -> str:
    """Read ``.musicxml``/``.xml`` or ``.mxl`` (compressed zip) into XML text."""
    p = Path(path)
    if p.suffix.lower() != ".mxl":
        return p.read_text(encoding="utf-8-sig")
    with zipfile.ZipFile(p, "r") as zf:
        names = zf.namelist()
        rootfile: str | None = None
        if "META-INF/container.xml" in names:
            try:
                container = ET.fromstring(zf.read("META-INF/container.xml"))
                for rf in _descendants(container, "rootfile"):
                    candidate = rf.get("full-path")
                    if candidate and candidate in names:
                        rootfile = candidate
                        break
            except ET.ParseError:
                rootfile = None
        if rootfile is None:
            candidates = [
                n for n in names
                if not n.startswith("META-INF") and not n.endswith("/") and Path(n).suffix.lower() in (".musicxml", ".xml")
            ]
            if not candidates:
                raise ValueError("MXL archive does not contain a MusicXML score file.")
            rootfile = sorted(candidates)[0]
        return zf.read(rootfile).decode("utf-8-sig")


def _clef_name(clef_el: ET.Element) -> str:
    sign = (_text(_child(clef_el, "sign")) or "G").upper()
    line_txt = _text(_child(clef_el, "line"))
    try:
        line = int(line_txt) if line_txt else 0
    except ValueError:
        line = 0
    oct_change = _text(_child(clef_el, "clef-octave-change"))
    try:
        oc = int(oct_change) if oct_change else 0
    except ValueError:
        oc = 0
    if sign in ("PERCUSSION", "DRUM") or "percussion" in str(clef_el.attrib).lower():
        return "percussion"
    if sign == "G":
        return "treble-8vb" if oc == -1 else "treble"
    if sign == "F":
        return "bass"
    if sign == "C":
        return "alto" if line == 3 else ("tenor" if line >= 4 else "alto")
    return "treble"


def _meter_string(time_el: ET.Element | None, fallback: str) -> str:
    if time_el is None:
        return fallback
    num_t = _text(_child(time_el, "beats"))
    den_t = _text(_child(time_el, "beat-type"))
    try:
        # Support additive meters like "3+2" -> numeric 5, denominator unchanged.
        num = sum(int(part) for part in num_t.replace(" ", "").split("+") if part)
        den = int(float(den_t or "4"))
    except ValueError:
        return fallback
    if den not in (1, 2, 4, 8, 16, 32) or not 1 <= num <= 24:
        return fallback
    return f"{num}/{den}"


def _key_info(attr_el: ET.Element | None, cur_key: str, cur_fifths: int) -> tuple[str, int]:
    if attr_el is None:
        return cur_key, cur_fifths
    k_el = _child(attr_el, "key")
    if k_el is None:
        return cur_key, cur_fifths
    f_txt = _text(_child(k_el, "fifths"))
    try:
        fifths = int(float(f_txt))
    except ValueError:
        return cur_key, cur_fifths
    fifths = max(-7, min(7, fifths))
    mode_t = _text(_child(k_el, "mode")).lower()
    minor = mode_t.startswith("min") if mode_t else key_is_minor(cur_key)
    try:
        k_name = key_from_fifths(fifths, "minor" if minor else "major")
    except Exception:  # noqa: BLE001
        k_name = key_from_fifths(fifths, "major")
    return k_name, fifths


def _instrument_for(name: str, program: int | None, part_name_lower: str) -> str:
    hay = f"{name} {part_name_lower}".lower()
    for needle, inst in _INSTRUMENT_HINTS:
        if needle in hay:
            return inst
    if program is not None:
        for inst, meta in INSTRUMENTS.items():
            if int(meta["program"]) == program:
                return inst
    return "piano"


def _harmony_symbol(h_el: ET.Element) -> str | None:
    root_el = _child(h_el, "root")
    kind_el = _child(h_el, "kind")
    if root_el is None or kind_el is None:
        return None
    step = _text(_child(root_el, "root-step")).upper()
    if not step or step[0] not in _LETTER_SEMITONES:
        return None
    try:
        alter = int(float(_text(_child(root_el, "root-alter"), "0") or "0"))
    except ValueError:
        alter = 0
    root_str = step + ("#" * alter if alter > 0 else "b" * (-alter))
    kind_name = _text(kind_el).lower()
    kind_text = (kind_el.get("text") or "").strip()
    suffix = _KIND_TO_SUFFIX.get(kind_name)
    if kind_text:
        # If kind text is a full canonical suffix we recognise, use it; otherwise
        # keep standard suffix mapping so score_xml <kind text> stays consistent.
        if kind_text in ("", "m", "min", "7", "m7", "maj7", "dim", "dim7", "m7b5", "aug", "+", "sus4", "sus2", "M7"):
            suffix = kind_text if kind_text not in ("M7",) else "maj7"
    if suffix is None:
        return None
    sym = f"{root_str}{suffix}"
    bass_el = _child(h_el, "bass")
    if bass_el is not None:
        b_step = _text(_child(bass_el, "bass-step")).upper()
        if b_step and b_step[0] in _LETTER_SEMITONES:
            try:
                b_alter = int(float(_text(_child(bass_el, "bass-alter"), "0") or "0"))
            except ValueError:
                b_alter = 0
            b_str = b_step + ("#" * b_alter if b_alter > 0 else "b" * (-b_alter))
            sym = f"{sym}/{b_str}"
    parsed = parse_chord_symbol(sym)
    return parsed["symbol"] if parsed else None


def _tie_value(note_el: ET.Element) -> str | None:
    ties = {t.get("type") for t in _children(note_el, "tie")}
    if not ties:
        notations = _child(note_el, "notations")
        if notations is not None:
            ties = {t.get("type") for t in _children(notations, "tied")}
    has_stop = "stop" in ties
    has_start = "start" in ties
    if has_stop and has_start:
        return "continue"
    if has_stop:
        return "stop"
    if has_start:
        return "start"
    return None


def _duration_q(note_el: ET.Element, divisions: float) -> float:
    dur_t = _text(_child(note_el, "duration"))
    if dur_t:
        try:
            return qround(float(dur_t) / divisions)
        except ValueError:
            pass
    type_t = _text(_child(note_el, "type")).lower()
    base = {
        "whole": 4.0, "half": 2.0, "quarter": 1.0, "eighth": 0.5,
        "16th": 0.25, "32nd": 0.125, "64th": 0.0625, "128th": 0.03125,
    }.get(type_t, 1.0)
    dots = len(_children(note_el, "dot"))
    factor = 1.0 + sum(0.5 ** (i + 1) for i in range(dots))
    tm = _child(note_el, "time-modification")
    if tm is not None:
        try:
            act = float(_text(_child(tm, "actual-notes"), "1") or "1")
            norm = float(_text(_child(tm, "normal-notes"), "1") or "1")
            if act > 0 and norm > 0:
                factor *= norm / act
        except ValueError:
            pass
    return qround(base * factor)


def _empty_measure(meter: str, key: str, fifths: int, length_q: float, pickup: bool, staves: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "number": 1,
        "meter": meter,
        "key": key,
        "fifths": fifths,
        "length_q": length_q,
        "pickup": pickup,
        "clef_changes": [],
        "tempo_changes": [],
        "repeat_start": False,
        "repeat_end": 0,
        "chords": [],
        "dynamics": [],
        "directions": [],
        "hairpins": [],
        "pedals": [],
        "_raw_voices": {},  # (staff, voice_num) -> list of {onset, dur, items}
        "voices": [],
    }


def _voice_int(voice_str: str, mapping: dict[str, int]) -> int:
    v = (voice_str or "1").strip()
    if v.isdigit():
        n = int(v)
        if 1 <= n <= 16:
            mapping.setdefault(v, n)
            return n
    if v in mapping:
        return mapping[v]
    used = set(mapping.values())
    for cand in range(1, 17):
        if cand not in used:
            mapping[v] = cand
            return cand
    return 1


def musicxml_to_score_doc(xml_text: str | bytes, *, title: str | None = None) -> tuple[dict[str, Any], list[str]]:
    """Parse MusicXML text into an unnormalized ``score_doc`` dict plus warnings.

    Callers should run ``normalize_score_doc`` and ``validate_score_doc`` (or use
    ``parse_musicxml_score_doc`` below which validates and falls back cleanly).
    """
    root = ET.fromstring(xml_text)
    if _local(root.tag) != "score-partwise":
        raise ValueError("Only score-partwise MusicXML is supported by the direct parser.")

    warnings: list[str] = []
    work_title = ""
    work_el = _child(root, "work")
    if work_el is not None:
        work_title = _text(_child(work_el, "work-title"))
    movement_title = _text(_child(root, "movement-title"))
    composer = ""
    lyricist = ""
    ident = _child(root, "identification")
    if ident is not None:
        for cr in _children(ident, "creator"):
            ctype = (cr.get("type") or "").lower()
            if ctype == "composer" and _text(cr):
                composer = _text(cr)
            elif ctype == "lyricist" and _text(cr):
                lyricist = _text(cr)

    # Part-list metadata
    part_list_meta: dict[str, dict[str, Any]] = {}
    plist = _child(root, "part-list")
    if plist is not None:
        for sp in _children(plist, "score-part"):
            spid = sp.get("id") or ""
            name = _text(_child(sp, "part-name"))
            abbr = _text(_child(sp, "part-abbreviation"))
            program: int | None = None
            mi = _child(sp, "midi-instrument")
            if mi is not None:
                try:
                    program = max(0, min(127, int(float(_text(_child(mi, "midi-program"))) or 1) - 1))
                except ValueError:
                    program = None
            part_list_meta[spid] = {"name": name, "abbr": abbr, "program": program}

    part_els = _children(root, "part")
    if not part_els:
        raise ValueError("MusicXML contains no parts.")

    parts_out: list[dict[str, Any]] = []
    slurs_out: list[dict[str, Any]] = []

    for p_idx, part_el in enumerate(part_els[:MAX_PARTS]):
        xml_pid = part_el.get("id") or f"P{p_idx + 1}"
        p_id = f"P{p_idx + 1}"
        meta = part_list_meta.get(xml_pid, {})
        m_els = _children(part_el, "measure")[:MAX_MEASURES]
        if not m_els:
            continue

        staves_count = 1
        first_attr = _child(m_els[0], "attributes")
        if first_attr is not None:
            st_t = _text(_child(first_attr, "staves"))
            try:
                if st_t:
                    staves_count = max(1, min(4, int(st_t)))
            except ValueError:
                staves_count = 1
        # Also look ahead for <staves> or max <staff> in first few bars (some files omit <staves>).
        if staves_count == 1:
            for m_probe in m_els[:4]:
                for st_tag in _descendants(m_probe, "staff"):
                    try:
                        staves_count = max(staves_count, min(4, int(_text(st_tag) or "1")))
                    except ValueError:
                        pass

        staff_clefs: list[str] = []
        for s_i in range(staves_count):
            clef_name = None
            for attr_el in _children(m_els[0], "attributes"):
                for c_el in _children(attr_el, "clef"):
                    try:
                        c_num = int(c_el.get("number") or "1") - 1
                    except ValueError:
                        c_num = 0
                    if c_num == s_i:
                        clef_name = _clef_name(c_el)
                        break
            staff_clefs.append(clef_name or ("bass" if s_i == 1 else "treble"))

        staves = [{"id": f"S{s_i + 1}", "clef": staff_clefs[s_i], "name": ""} for s_i in range(staves_count)]
        part_name = meta.get("name") or f"Part {p_idx + 1}"
        part_program = meta.get("program")
        inst_name = ""
        transpose_val = 0
        if first_attr is not None:
            tr_el = _child(first_attr, "transpose")
            if tr_el is not None:
                try:
                    ch = int(float(_text(_child(tr_el, "chromatic"), "0") or "0"))
                    oc = int(float(_text(_child(tr_el, "octave-change"), "0") or "0"))
                    transpose_val = max(-24, min(24, ch + 12 * oc))
                except ValueError:
                    transpose_val = 0
        instrument = _instrument_for(inst_name, part_program, part_name.lower())
        part_program_final = int(part_program) if isinstance(part_program, int) and 0 <= part_program <= 127 else int(INSTRUMENTS[instrument]["program"])

        measures: list[dict[str, Any]] = []
        cur_div = 1.0
        cur_meter = "4/4"
        cur_key = "C major"
        cur_fifths = 0
        voice_map: dict[str, int] = {}
        open_wedges: dict[tuple[int, int], list[dict[str, Any]]] = {}
        closed_wedges: list[dict[str, Any]] = []
        open_slurs: dict[int, list[dict[str, Any]]] = {}
        grace_warned = False
        uid_counter = [0]

        def next_id(prefix: str) -> str:
            uid_counter[0] += 1
            return f"{prefix}-{p_id}-{uid_counter[0]}"

        for m_idx, m_el in enumerate(m_els):
            attr = _child(m_el, "attributes")
            if attr is not None:
                d_t = _text(_child(attr, "divisions"))
                if d_t:
                    try:
                        dv = float(d_t)
                        if dv > 0:
                            cur_div = dv
                    except ValueError:
                        pass
            cur_meter = _meter_string(_child(attr, "time") if attr is not None else None, cur_meter)
            cur_key, cur_fifths = _key_info(attr, cur_key, cur_fifths)
            meter_len = meter_quarters(cur_meter)

            m: dict[str, Any] = _empty_measure(cur_meter, cur_key, cur_fifths, meter_len, False, staves)
            # First-bar pickup detection by visible content later
            implicit = m_el.get("implicit") == "yes"

            cursor = 0.0
            max_cursor = 0.0
            lanes: dict[tuple[int, int], list[dict[str, Any]]] = {}
            last_group_by_lane: dict[tuple[int, int], dict[str, Any] | None] = {}

            for child in list(m_el):
                tag = _local(child.tag)
                if tag == "attributes":
                    for cc in _children(attr, "clef") if attr is not None else []:
                        try:
                            c_num = int(cc.get("number") or "1") - 1
                        except ValueError:
                            c_num = 0
                        if m_idx == 0 and c_num < len(staves):
                            # Update initial staff clef if it appeared in attributes
                            staves[c_num]["clef"] = _clef_name(cc)
                        elif 0 <= c_num < len(staves):
                            m["clef_changes"].append({"staff": c_num, "clef": _clef_name(cc)})
                    continue
                if tag == "backup":
                    bt = _text(_child(child, "duration"), "0") or "0"
                    try:
                        cursor = max(0.0, cursor - float(bt) / cur_div)
                    except ValueError:
                        pass
                    continue
                if tag == "forward":
                    ft = _text(_child(child, "duration"), "0") or "0"
                    try:
                        cursor += float(ft) / cur_div
                        max_cursor = max(max_cursor, cursor)
                    except ValueError:
                        pass
                    continue
                if tag == "direction":
                    off_q = 0.0
                    off_el = _child(child, "offset")
                    if off_el is not None and _text(off_el):
                        try:
                            off_q = float(_text(off_el)) / cur_div
                        except ValueError:
                            off_q = 0.0
                    beat_raw = max(0.0, cursor + off_q)
                    st_el = _child(child, "staff")
                    try:
                        staff0 = max(0, min(len(staves) - 1, (int(_text(st_el) or "1") - 1) if st_el is not None else 0))
                    except ValueError:
                        staff0 = 0
                    dt_el = _child(child, "direction-type")
                    sound_el = _child(child, "sound")
                    tempo_found = False
                    if sound_el is not None and sound_el.get("tempo"):
                        try:
                            bpm_v = float(sound_el.get("tempo") or "0")
                            if 20.0 <= bpm_v <= 400.0:
                                m["tempo_changes"].append({"beat": beat_raw, "bpm": round(bpm_v, 2)})
                                tempo_found = True
                        except ValueError:
                            pass
                    if dt_el is not None:
                        if not tempo_found:
                            met_el = _child(dt_el, "metronome")
                            if met_el is not None:
                                pm = _text(_child(met_el, "per-minute"))
                                try:
                                    bpm_v = float(pm)
                                    if 20.0 <= bpm_v <= 400.0:
                                        m["tempo_changes"].append({"beat": beat_raw, "bpm": round(bpm_v, 2)})
                                except ValueError:
                                    pass
                        dyn_el = _child(dt_el, "dynamics")
                        if dyn_el is not None:
                            handled_dyn = False
                            for d_sub in list(dyn_el):
                                d_tag = _local(d_sub.tag).lower()
                                if d_tag in DYNAMICS:
                                    m["dynamics"].append({"beat": beat_raw, "mark": d_tag, "staff": staff0, "id": next_id("dy")})
                                    handled_dyn = True
                                    break
                                if d_tag in _EXTRA_DYNAMICS and d_tag != "poco":
                                    m["directions"].append({"beat": beat_raw, "text": d_tag, "style": "words", "staff": staff0})
                                    handled_dyn = True
                                    break
                            if not handled_dyn and _child(dyn_el, "poco") is not None:
                                pass
                        wedge_el = _child(dt_el, "wedge")
                        if wedge_el is not None:
                            w_type = (wedge_el.get("type") or "").lower()
                            try:
                                w_num = int(wedge_el.get("number") or "1")
                            except ValueError:
                                w_num = 1
                            key_w = (w_num, staff0)
                            if w_type in ("crescendo", "diminuendo"):
                                open_wedges.setdefault(key_w, []).append({
                                    "m_idx": m_idx, "beat": beat_raw, "type": w_type, "staff": staff0,
                                })
                            elif w_type == "stop":
                                stack = open_wedges.get(key_w) or []
                                if stack:
                                    start_info = stack.pop()
                                    closed_wedges.append({
                                        "type": start_info["type"],
                                        "start_m": start_info["m_idx"],
                                        "start_beat": start_info["beat"],
                                        "stop_m": m_idx,
                                        "stop_beat": beat_raw,
                                        "staff": staff0,
                                    })
                                else:
                                    warnings.append(f"{part_name} bar {m_idx + 1}: <wedge type='stop'> without an open hairpin was ignored.")
                        pedal_el = _child(dt_el, "pedal")
                        if pedal_el is not None:
                            p_type = (pedal_el.get("type") or "").lower()
                            if p_type in ("start", "stop", "change"):
                                m["pedals"].append({
                                    "beat": beat_raw,
                                    "type": p_type,
                                    "staff": staff0,
                                    "source": "musicxml",
                                })
                        for tag_name in ("words", "rehearsal"):
                            t_el = _child(dt_el, tag_name)
                            if t_el is not None and _text(t_el):
                                m["directions"].append({
                                    "beat": beat_raw,
                                    "text": _text(t_el)[:120],
                                    "style": "rehearsal" if tag_name == "rehearsal" else "words",
                                    "staff": staff0,
                                })
                    continue
                if tag == "harmony":
                    off_q = 0.0
                    off_el = _child(child, "offset")
                    if off_el is not None and _text(off_el):
                        try:
                            off_q = float(_text(off_el)) / cur_div
                        except ValueError:
                            off_q = 0.0
                    sym = _harmony_symbol(child)
                    beat_raw = max(0.0, cursor + off_q)
                    if sym:
                        m["chords"].append({"beat": beat_raw, "symbol": sym, "id": next_id("ch")})
                    continue
                if tag == "barline":
                    for r_el in _children(child, "repeat"):
                        direction = r_el.get("direction")
                        if direction == "forward":
                            m["repeat_start"] = True
                        elif direction == "backward":
                            try:
                                times = int(r_el.get("times") or "2")
                            except ValueError:
                                times = 2
                            m["repeat_end"] = max(2, min(16, times))
                    continue
                if tag != "note":
                    continue

                # --- Note handling ---
                dur_q = _duration_q(child, cur_div)
                is_chord = _child(child, "chord") is not None
                is_grace = _child(child, "grace") is not None
                if is_grace:
                    if not grace_warned:
                        warnings.append(f"{part_name}: grace notes were omitted on import (Score Studio uses metered notes).")
                        grace_warned = True
                    continue
                if dur_q <= 0:
                    continue

                v_el = _child(child, "voice")
                voice_num = _voice_int(_text(v_el) or "1", voice_map)
                st_n_el = _child(child, "staff")
                try:
                    staff0 = int(_text(st_n_el) or "1") - 1 if st_n_el is not None else 0
                except ValueError:
                    staff0 = 0
                staff0 = max(0, min(len(staves) - 1, staff0))
                lane_key = (staff0, voice_num)

                if is_chord and last_group_by_lane.get(lane_key) is not None:
                    grp = last_group_by_lane[lane_key]
                    onset_q = grp["onset"]
                else:
                    onset_q = cursor
                    cursor += dur_q
                    max_cursor = max(max_cursor, cursor)
                    grp = None

                notations = _child(child, "notations")
                arts: list[str] = []
                slur_starts: list[int] = []
                slur_stops: list[int] = []
                if notations is not None:
                    art_parent = _child(notations, "articulations")
                    if art_parent is not None:
                        for a_sub in list(art_parent):
                            a_name = _ART_MAP.get(_local(a_sub.tag))
                            if a_name and a_name not in arts:
                                arts.append(a_name)
                    if _child(notations, "fermata") is not None and "fermata" not in arts:
                        arts.append("fermata")
                    for s_el in _children(notations, "slur"):
                        try:
                            s_num = int(s_el.get("number") or "1")
                        except ValueError:
                            s_num = 1
                        if s_el.get("type") == "start":
                            slur_starts.append(s_num)
                        elif s_el.get("type") == "stop":
                            slur_stops.append(s_num)

                lyric_text = ""
                for l_el in _children(child, "lyric"):
                    tx = _text(_child(l_el, "text"))
                    if tx:
                        lyric_text = tx
                        break

                if grp is None:
                    # Pre-allocate group; first item's id serves as slur anchor for chord.
                    grp = {
                        "onset": onset_q, "dur": dur_q, "items": [], "rest": False,
                        "first_note_id": None, "chord_members": [],
                        "_slur_starts": slur_starts, "_slur_stops": slur_stops,
                    }
                    lanes.setdefault(lane_key, []).append(grp)
                    last_group_by_lane[lane_key] = grp

                if _child(child, "rest") is not None:
                    if not is_chord:
                        grp["rest"] = True
                        grp["first_note_id"] = next_id("r")
                else:
                    p_el = _child(child, "pitch")
                    if p_el is None:
                        continue
                    step = (_text(_child(p_el, "step")) or "C").upper()
                    if step not in _LETTER_SEMITONES:
                        continue
                    try:
                        alter = int(float(_text(_child(p_el, "alter"), "0") or "0"))
                        octave = int(float(_text(_child(p_el, "octave"), "4") or "4"))
                    except ValueError:
                        alter, octave = 0, 4
                    midi = (octave + 1) * 12 + _LETTER_SEMITONES[step] + alter
                    if not 0 <= midi <= 127:
                        continue
                    spelled = spelled_from_parts(step, alter, octave)
                    existing_pitches = {it["pitch"] for it in grp["items"] if not it.get("rest")}
                    if midi in existing_pitches:
                        # Still process slurs for duplicate-pitch chord members via first_note_id fallback.
                        continue
                    n_id = next_id("n")
                    if grp["first_note_id"] is None:
                        grp["first_note_id"] = n_id
                    grp["chord_members"].append({
                        "id": n_id, "rest": False, "pitch": midi, "spelled": spelled,
                        "accidental": None, "tie": _tie_value(child),
                        "articulations": arts, "lyric": lyric_text,
                        "velocity": None, "source": "import", "source_event_id": None, "edited": False,
                    })
                    # Track slurs on any notehead of this group: map group first_note_id at close time.
                    grp.setdefault("_pending_slur_starts", []).extend(slur_starts)
                    grp.setdefault("_pending_slur_stops", []).extend(slur_stops)

                # For rests or chord-attached slurs, accumulate onto group
                if _child(child, "rest") is not None or is_chord:
                    grp.setdefault("_pending_slur_starts", []).extend(slur_starts)
                    grp.setdefault("_pending_slur_stops", []).extend(slur_stops)

            m["_lanes"] = lanes
            m["_max_cursor"] = max_cursor
            m["_implicit"] = implicit
            m["_meter_len"] = meter_len
            # Compute measure length now (pickup uses visible span; normal bars fill to meter).
            visible_end = max(
                (float(g["onset"]) + float(g["dur"]) for lane_items in lanes.values() for g in lane_items),
                default=0.0,
            )
            max_end = max(visible_end, max_cursor if implicit else 0.0)
            if m_idx == 0 and (implicit or (0.0 < max_end < meter_len - 1e-3)):
                m["pickup"] = True
                m["length_q"] = qround(max_end) if max_end > 1e-4 else meter_len
            else:
                # Non-pickup bars: match meter length unless bar content clearly exceeds it.
                m["length_q"] = qround(max(meter_len, min(16.0, visible_end)))
                if not pickup_length_ok(m["length_q"], meter_len):
                    m["length_q"] = meter_len
            length_q = m["length_q"]
            # Clamp marks into [0, length_q)
            m["tempo_changes"] = [
                {"beat": qround(min(max(0.0, tc["beat"]), max(0.0, length_q - 2.0 / DIVISIONS))), "bpm": tc["bpm"]}
                for tc in m["tempo_changes"]
            ]
            for field in ("chords", "dynamics", "directions"):
                for item in m[field]:
                    item["beat"] = qround(min(max(0.0, item["beat"]), max(0.0, length_q - 2.0 / DIVISIONS)))
            # Keep slur open/close tracking with real note ids of group chord_members[0]
            for lane_items in lanes.values():
                for grp in lane_items:
                    anchor = grp.get("first_note_id")
                    if not anchor and grp.get("chord_members"):
                        anchor = grp["chord_members"][0]["id"]
                    if anchor:
                        for s_num in grp.pop("_pending_slur_stops", []):
                            stack = open_slurs.get(s_num) or []
                            if stack:
                                start_info = stack.pop()
                                if start_info["note_id"] != anchor:
                                    slurs_out.append({"id": next_id("sl"), "part": p_id, "from": start_info["note_id"], "to": anchor})
                            elif m_idx > 0 or p_idx >= 0:
                                warnings.append(f"{part_name}: an unpaired slur stop (number {s_num}) was ignored.")
                        for s_num in grp.pop("_pending_slur_starts", []):
                            open_slurs.setdefault(s_num, []).append({"note_id": anchor, "m_idx": m_idx})
            measures.append(m)

        # Close wedges into per-measure hairpins (staff numbers from the wedge)
        for cw in closed_wedges:
            _emit_hairpin_span(
                measures, cw["type"], cw["start_m"], cw["start_beat"],
                cw["stop_m"], cw["stop_beat"], staff=cw["staff"],
            )
        for key_w, stack in open_wedges.items():
            for start_info in stack:
                start_m = start_info["m_idx"]
                stop_m = len(measures) - 1
                stop_b = float(measures[stop_m]["length_q"])
                warnings.append(f"{part_name}: closed an unclosed <wedge> hairpin at the end of the part.")
                _emit_hairpin_span(measures, start_info["type"], start_m, start_info["beat"], stop_m, stop_b, staff=start_info["staff"])

        # Build tiled voices from raw lanes
        for m in measures:
            length_q = float(m["length_q"])
            voices_out: list[dict[str, Any]] = []
            lanes = m.pop("_lanes", {})
            for (st0, vnum), lane_groups in sorted(lanes.items()):
                raw_notes: list[dict[str, Any]] = []
                lane_groups_sorted = sorted(lane_groups, key=lambda g: (float(g["onset"]), -float(g["dur"])))
                prev_end = 0.0
                for grp in lane_groups_sorted:
                    on = max(0.0, qround(float(grp["onset"])))
                    dur = qround(float(grp["dur"]))
                    if on < prev_end - 1e-4:
                        # Overlap inside one voice: trim or drop so tiling stays valid.
                        if on + dur <= prev_end + 1e-4:
                            continue
                        dur = qround(prev_end - on) if prev_end < on else qround(dur)
                    if on >= length_q - 1e-5 or dur <= 1e-5:
                        continue
                    dur = min(dur, qround(length_q - on))
                    if dur <= 1e-5:
                        continue
                    if grp.get("rest") or not grp.get("chord_members"):
                        raw_notes.append({
                            "id": next_id("r"), "rest": True, "pitch": None, "spelled": None,
                            "accidental": None, "tie": None, "articulations": [], "lyric": "",
                            "velocity": None, "source": "user", "source_event_id": None, "edited": False,
                            "onset_q": on, "dur_q": dur,
                        })
                    else:
                        for cm in grp["chord_members"]:
                            item = dict(cm)
                            item["onset_q"] = on
                            item["dur_q"] = dur
                            raw_notes.append(item)
                    prev_end = max(prev_end, on + dur)
                voices_out.append({"staff": st0, "voice": vnum, "notes": raw_notes})
            # Ensure every staff has a voice
            for s_i in range(len(staves)):
                if not any(v["staff"] == s_i for v in voices_out):
                    voices_out.append({"staff": s_i, "voice": 1, "notes": []})
            m["voices"] = sorted(voices_out, key=lambda v: (v["staff"], v["voice"]))

        # Store unclosed slur warnings for any remaining open slurs
        leftover_slurs = sum(len(v) for v in open_slurs.values())
        if leftover_slurs:
            warnings.append(f"{part_name}: {leftover_slurs} unclosed slur(s) at end of part were omitted.")

        parts_out.append({
            "id": p_id,
            "name": str(part_name)[:80],
            "abbreviation": str(meta.get("abbr") or "")[:24],
            "instrument": instrument,
            "program": part_program_final,
            "transpose": transpose_val,
            "staves": staves,
            "measures": measures,
        })

    # Unify bar counts, lengths, meters, pickup flags and concert keys with part 1
    if not parts_out:
        raise ValueError("MusicXML contained no usable measures.")
    n_bars = max(len(p["measures"]) for p in parts_out)
    for p in parts_out:
        while len(p["measures"]) < n_bars:
            last = p["measures"][-1]
            filler = _empty_measure(
                last["meter"], last["key"], last["fifths"], last["length_q"], False, p["staves"],
            )
            filler["voices"] = [{"staff": s_i, "voice": 1, "notes": []} for s_i in range(len(p["staves"]))]
            p["measures"].append(filler)
        p["measures"] = p["measures"][:n_bars]
        for m_i, m in enumerate(p["measures"]):
            m["number"] = m_i + 1

    ref_measures = parts_out[0]["measures"]
    for m_i in range(n_bars):
        ref = ref_measures[m_i]
        ref_len = float(ref["length_q"])
        ref_meter = str(ref["meter"])
        ref_pickup = bool(ref.get("pickup"))
        # Reference concert key from part 1's written key
        ref_mode_minor = key_is_minor(str(ref.get("key") or "C major"))
        try:
            ref_concert_key = _theory.concert_key_for_written(
                key_from_fifths(int(ref.get("fifths", 0)), "minor" if ref_mode_minor else "major"),
                int(parts_out[0].get("transpose", 0)),
            )
        except Exception:  # noqa: BLE001
            ref_concert_key = "C major"
        ref_concert_fifths = key_fifths(ref_concert_key)

        for p_idx, p in enumerate(parts_out):
            m = p["measures"][m_i]
            m["length_q"] = ref_len
            m["meter"] = ref_meter
            m["pickup"] = ref_pickup
            t_part = int(p.get("transpose", 0))
            # Compute concert key of this measure under current written fifths/key
            try:
                ck = _theory.concert_key_for_written(
                    key_from_fifths(int(m.get("fifths", 0)), "minor" if key_is_minor(str(m.get("key") or "C major")) else "major"),
                    t_part,
                )
                c_f = key_fifths(ck)
            except Exception:  # noqa: BLE001
                c_f = ref_concert_fifths
            if c_f != ref_concert_fifths:
                # Align written key so concert keys match part 1 across ensemble.
                written_k = _theory.written_key_for_concert(ref_concert_key, t_part)
                m["key"] = written_k
                m["fifths"] = key_fifths(written_k)
            # Re-tile voices after length adjustments
            for v in m["voices"]:
                for n in v["notes"]:
                    if float(n["onset_q"]) >= ref_len - 1e-5:
                        n["onset_q"] = max(0.0, ref_len - 0.5)
                    if float(n["onset_q"]) + float(n["dur_q"]) > ref_len:
                        n["dur_q"] = max(0.05, ref_len - float(n["onset_q"]))

    first_m = parts_out[0]["measures"][0]
    tempo0 = 96.0
    for tc in first_m.get("tempo_changes") or []:
        if abs(float(tc["beat"])) <= 1e-5:
            tempo0 = float(tc["bpm"])
            break
    doc = {
        "schema_version": "1.0.0",
        "kind": "score_doc",
        "title": (title or work_title or movement_title or "Imported score")[:200],
        "composer": composer[:200],
        "lyricist": lyricist[:200],
        "tempo": tempo0,
        "key": first_m["key"],
        "time_signature": first_m["meter"],
        "source": {"kind": "import", "format": "musicxml"},
        "parts": parts_out,
        "slurs": slurs_out,
    }
    return doc, warnings


def pickup_length_ok(length_q: float, meter_len: float) -> bool:
    return length_q <= meter_len + 1e-4


def _emit_hairpin_span(
    measures: list[dict[str, Any]],
    h_type: str,
    start_m: int,
    start_beat: float,
    stop_m: int,
    stop_beat: float,
    *,
    staff: int = 0,
) -> None:
    for m_i in range(max(0, start_m), min(len(measures), stop_m + 1)):
        length_q = float(measures[m_i]["length_q"])
        b = max(0.0, float(start_beat)) if m_i == start_m else 0.0
        e = min(length_q, float(stop_beat)) if m_i == stop_m else length_q
        if e - b > 1.0 / DIVISIONS:
            measures[m_i]["hairpins"].append({
                "beat": qround(b), "end_beat": qround(min(length_q, max(b + 1.0 / DIVISIONS, e))),
                "type": h_type, "staff": int(staff or 0),
            })
