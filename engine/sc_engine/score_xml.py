"""MusicXML 4.0 (score-partwise) serializer for the editable score document.

The serializer is a pure function of the normalized ``score_doc``: it writes
parts, staves, measures, voices, chords, rests, ties, tuplets, automatic
beams, dynamics, tempo changes, chord symbols, lyrics, slurs and repeat
barlines.  Rendering (OSMD on screen, Verovio for PDF) is left to standards-
compliant consumers.
"""

from __future__ import annotations

from bisect import bisect_right
from datetime import datetime, timezone
from typing import Any
from xml.sax.saxutils import escape

from . import theory as _theory
from .engraving import (
    engraving_style_from_doc,
    style_to_musicxml_credits,
    style_to_musicxml_defaults,
    system_break_before,
)
from .score_doc import (
    DIVISIONS,
    DYNAMIC_VELOCITY,
    INSTRUMENTS,
    ScoreDocError,
    infer_duration_notation,
    key_is_minor,
    meter_quarters,
    normalize_score_doc,
    parse_meter,
    part_transposition,
    spelled_to_parts,
    validate_score_doc,
)

# clef -> (sign, line, octave_change)
_CLEF_XML: dict[str, tuple[str, int | None, int | None]] = {
    "treble": ("G", 2, None),
    "treble-8vb": ("G", 2, -1),
    "bass": ("F", 4, None),
    "alto": ("C", 3, None),
    "tenor": ("C", 4, None),
    "percussion": ("percussion", None, None),
}

_ARTICULATION_XML = {
    "staccato": "staccato",
    "accent": "accent",
    "tenuto": "tenuto",
    "marcato": "strong-accent",
}

_BEAM_LEVELS = {"eighth": 1, "16th": 2, "32nd": 3, "64th": 4}


def _esc(value: Any) -> str:
    return escape(str(value), {'"': "&quot;"})


def _ticks(dur_q: float) -> int:
    return int(round(float(dur_q) * DIVISIONS))


def _tuplet_signature(tuplet: dict[str, int] | None) -> tuple[int, int] | None:
    if not isinstance(tuplet, dict):
        return None
    try:
        actual = int(tuplet.get("actual", 3))
        normal = int(tuplet.get("normal", 2))
    except Exception:
        return None
    if actual <= 0 or normal <= 0:
        return None
    return actual, normal


def _clef_xml(clef: str, staff_number: int, indent: str) -> str:
    sign, line, octave = _CLEF_XML.get(clef, _CLEF_XML["treble"])
    parts = [f'<clef number="{staff_number}">', f"<sign>{sign}</sign>"]
    if line is not None:
        parts.append(f"<line>{line}</line>")
    if octave is not None:
        parts.append(f"<clef-octave-change>{octave}</clef-octave-change>")
    parts.append("</clef>")
    return indent + "".join(parts)


def _key_xml(key_name: str, fifths: int, indent: str) -> str:
    mode = "minor" if key_is_minor(key_name) else "major"
    return f"{indent}<key><fifths>{int(fifths)}</fifths><mode>{mode}</mode></key>"


def _time_xml(meter: str, indent: str) -> str:
    num, den = parse_meter(meter)
    return f"{indent}<time><beats>{num}</beats><beat-type>{den}</beat-type></time>"


# ---------------------------------------------------------------------------
# Voice analysis: chord grouping, notation inference, beams and tuplets
# ---------------------------------------------------------------------------

def _group_voice(notes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group a voice's notes into chord/rest events ordered by onset."""
    events: list[dict[str, Any]] = []
    index: dict[tuple[float, float], dict[str, Any]] = {}
    for note in sorted(notes, key=lambda n: (float(n.get("onset_q", 0.0)), 1 if n.get("rest") else 0, int(n.get("pitch") or 0))):
        onset = round(float(note.get("onset_q", 0.0)), 6)
        dur = round(float(note.get("dur_q", 0.0)), 6)
        key = (round(onset, 4), round(dur, 4))
        existing = index.get(key)
        if note.get("rest"):
            if existing is None:
                ev = {"onset": onset, "dur": dur, "rest": True, "notes": [note]}
                index[key] = ev
                events.append(ev)
            continue
        if existing is None:
            ev = {"onset": onset, "dur": dur, "rest": False, "notes": [note]}
            index[key] = ev
            events.append(ev)
        else:
            existing["notes"].append(note)
    events.sort(key=lambda e: (e["onset"], -e["dur"]))
    return events


def _analyze_voice(notes: list[dict[str, Any]], meter: str, tuplet_counter: list[int] | None = None, *, padding_q: float = 0) -> list[dict[str, Any]]:
    """Attach notation (type, dots, tuplet), beams and tuplet marks to events."""
    events = _group_voice(notes)
    for ev in events:
        probe = None if ev["rest"] else ev["notes"][0]
        try:
            type_name, dots, tuplet = infer_duration_notation(ev["dur"], probe)
        except ScoreDocError:
            type_name, dots, tuplet = "quarter", 0, None
        ev["type"] = type_name
        ev["dots"] = dots
        ev["tuplet"] = tuplet
        ev["tuplet_start"] = False
        ev["tuplet_stop"] = False
        ev["tuplet_number"] = 1
        ev["beam"] = []  # list of (number, value)

    # Tuplet brackets: runs of consecutive same-signature tuplet events.
    # Never draw a bracket around a single isolated tuplet notehead (Gould); a
    # run of >=2 notes gets a bracket with a measure-unique number.
    i = 0
    while i < len(events):
        ev = events[i]
        sig = _tuplet_signature(ev.get("tuplet"))
        if sig is None:
            i += 1
            continue
        run = [ev]
        actual = max(2, sig[0])
        j = i + 1
        while j < len(events) and len(run) < actual:
            nxt = events[j]
            if _tuplet_signature(nxt.get("tuplet")) != sig:
                break
            if abs(nxt["onset"] - (run[-1]["onset"] + run[-1]["dur"])) > 1e-4:
                break
            run.append(nxt)
            j += 1
        if len(run) >= 2:
            if tuplet_counter is not None:
                tuplet_counter[0] += 1
                t_num = tuplet_counter[0]
            else:
                t_num = 1
            for item in run:
                item["tuplet_number"] = t_num
            run[0]["tuplet_start"] = True
            run[-1]["tuplet_stop"] = True
        i = j

    # Beams: consecutive beamable events inside one beat group.
    pulses = _theory.pulse_starts_q(meter)
    idx = 0
    while idx < len(events):
        ev = events[idx]
        level = _BEAM_LEVELS.get(ev["type"]) if not ev["rest"] else None
        if level is None:
            idx += 1
            continue
        run = [ev]
        j = idx + 1
        while j < len(events):
            nxt = events[j]
            nxt_level = _BEAM_LEVELS.get(nxt["type"]) if not nxt["rest"] else None
            if nxt_level is None:
                break
            prev = run[-1]
            if abs(nxt["onset"] - (prev["onset"] + prev["dur"])) > 1e-4:
                break
            if bisect_right(pulses, prev['onset'] + padding_q + 1e-5) != bisect_right(pulses, nxt['onset'] + padding_q + 1e-5):
                break
            run.append(nxt)
            j += 1
        if len(run) >= 2:
            last = len(run) - 1
            for pos, item in enumerate(run):
                value = "begin" if pos == 0 else ("end" if pos == last else "continue")
                item["beam"].append((1, value))
            max_level = max(_BEAM_LEVELS[item["type"]] for item in run)
            for beam_level in range(2, max_level + 1):
                k = 0
                while k < len(run):
                    if _BEAM_LEVELS[run[k]["type"]] < beam_level:
                        k += 1
                        continue
                    run_start = k
                    while k + 1 < len(run) and _BEAM_LEVELS[run[k + 1]["type"]] >= beam_level:
                        k += 1
                    span = k - run_start + 1
                    if span >= 2:
                        for pos in range(run_start, k + 1):
                            value = "begin" if pos == run_start else ("end" if pos == k else "continue")
                            run[pos]["beam"].append((beam_level, value))
                    elif span == 1:
                        value = "forward hook" if run_start == 0 else "backward hook"
                        run[run_start]["beam"].append((beam_level, value))
                    k += 1
        idx = j if len(run) >= 2 else idx + 1
    for ev in events:
        ev["beam"].sort(key=lambda item: item[0])
    return events


# ---------------------------------------------------------------------------
# Marker (direction/harmony) serialization
# ---------------------------------------------------------------------------

def _tempo_direction(bpm: float, staff: int | None, offset_ticks: int, indent: str) -> str:
    per_minute = int(bpm) if abs(bpm - round(bpm)) < 1e-6 else round(bpm, 2)
    out = [
        f'{indent}<direction placement="above">',
        f"{indent}  <direction-type><metronome><beat-unit>quarter</beat-unit>"
        f"<per-minute>{per_minute}</per-minute></metronome></direction-type>",
    ]
    if offset_ticks > 0:
        out.append(f"{indent}  <offset>{offset_ticks}</offset>")
    if staff is not None:
        out.append(f"{indent}  <staff>{staff + 1}</staff>")
    out.append(f'{indent}  <sound tempo="{round(float(bpm), 2)}"/>')
    out.append(f"{indent}</direction>")
    return "\n".join(out)


def _dynamic_direction(mark: str, staff: int | None, offset_ticks: int, indent: str) -> str:
    velocity = DYNAMIC_VELOCITY.get(mark, 76)
    out = [
        f'{indent}<direction placement="below">',
        f"{indent}  <direction-type><dynamics><{mark}/></dynamics></direction-type>",
    ]
    if offset_ticks > 0:
        out.append(f"{indent}  <offset>{offset_ticks}</offset>")
    if staff is not None:
        out.append(f"{indent}  <staff>{staff + 1}</staff>")
    out.append(f'{indent}  <sound dynamics="{velocity}"/>')
    out.append(f"{indent}</direction>")
    return "\n".join(out)


def _wedge_direction(wedge_type: str, staff: int | None, offset_ticks: int, indent: str, number: int = 1) -> str:
    safe_type = "stop" if wedge_type == "stop" else ("diminuendo" if wedge_type == "diminuendo" else "crescendo")
    num_attr = f' number="{max(1, int(number))}"'
    out = [
        f'{indent}<direction placement="below">',
        f'{indent}  <direction-type><wedge type="{safe_type}"{num_attr}/></direction-type>',
    ]
    if offset_ticks > 0:
        out.append(f"{indent}  <offset>{offset_ticks}</offset>")
    if staff is not None:
        out.append(f"{indent}  <staff>{staff + 1}</staff>")
    out.append(f"{indent}</direction>")
    return "\n".join(out)


def _words_direction(text: str, style: str, staff: int | None, offset_ticks: int, indent: str) -> str:
    tag = "rehearsal" if style == "rehearsal" else "words"
    out = [
        f'{indent}<direction placement="above">',
        f"{indent}  <direction-type><{tag}>{_esc(text)}</{tag}></direction-type>",
    ]
    if offset_ticks > 0:
        out.append(f"{indent}  <offset>{offset_ticks}</offset>")
    if staff is not None:
        out.append(f"{indent}  <staff>{staff + 1}</staff>")
    out.append(f"{indent}</direction>")
    return "\n".join(out)


def _harmony_xml(symbol: str, offset_ticks: int, indent: str) -> str | None:
    from .chords import parse_chord_symbol

    parsed = parse_chord_symbol(symbol)
    if parsed is None:
        return None
    root = str(parsed.get("root") or "C")
    step = root[0].upper()
    alter = 1 if root[1:2] == "#" else (-1 if root[1:2] == "b" else 0)
    kind = str(parsed.get("m21_kind") or "major")
    sym_full = str(parsed.get("symbol") or symbol)
    suffix = sym_full[len(root):].split("/", 1)[0]
    out = [f"{indent}<harmony>"]
    out.append(f"{indent}  <root><root-step>{step}</root-step>" + (f"<root-alter>{alter}</root-alter>" if alter else "") + "</root>")
    if suffix:
        out.append(f'{indent}  <kind text="{_esc(suffix)}">{kind}</kind>')
    else:
        out.append(f"{indent}  <kind>{kind}</kind>")
    if parsed.get("bass"):
        b_name = str(parsed["bass"])
        b_step = b_name[0].upper()
        b_alter = int(parsed.get("bass_alter") or 0)
        out.append(
            f"{indent}  <bass><bass-step>{b_step}</bass-step>"
            + (f"<bass-alter>{b_alter}</bass-alter>" if b_alter else "")
            + "</bass>"
        )
    if offset_ticks > 0:
        out.append(f"{indent}  <offset>{offset_ticks}</offset>")
    out.append(f"{indent}</harmony>")
    return "\n".join(out)


def _collect_markers(measure: dict[str, Any], *, is_first_measure: bool, doc_tempo: float) -> list[dict[str, Any]]:
    """Measure-level marks sorted by beat and priority."""
    markers: list[dict[str, Any]] = []
    if is_first_measure:
        markers.append({"beat": 0.0, "kind": "tempo", "bpm": float(doc_tempo), "staff": 0})
    for change in measure.get("tempo_changes") or []:
        markers.append({"beat": float(change.get("beat", 0.0)), "kind": "tempo", "bpm": float(change.get("bpm", doc_tempo)), "staff": 0})
    for direction in measure.get("directions") or []:
        markers.append({
            "beat": float(direction.get("beat", 0.0)),
            "kind": "words",
            "text": str(direction.get("text") or ""),
            "style": str(direction.get("style") or "words"),
            "staff": int(direction.get("staff", 0) or 0),
        })
    for dyn in measure.get("dynamics") or []:
        markers.append({
            "beat": float(dyn.get("beat", 0.0)),
            "kind": "dynamic",
            "mark": str(dyn.get("mark") or "mf"),
            "staff": int(dyn.get("staff", 0) or 0),
        })
    for h_idx, hp in enumerate(measure.get("hairpins") or [], start=1):
        staff_idx = int(hp.get("staff", 0) or 0)
        markers.append({"beat": float(hp.get("beat", 0.0)), "kind": "wedge", "wedge_type": str(hp.get("type") or "crescendo"), "staff": staff_idx, "number": h_idx})
        markers.append({"beat": float(hp.get("end_beat", 0.0)), "kind": "wedge_stop", "wedge_type": "stop", "staff": staff_idx, "number": h_idx})
    for pd in measure.get("pedals") or []:
        p_type = str(pd.get("type") or "start")
        if p_type in ("start", "stop", "change"):
            markers.append({
                "beat": float(pd.get("beat", 0.0)),
                "kind": "pedal",
                "pedal_type": p_type,
                "staff": int(pd.get("staff", 0) or 0),
            })
    for chord in measure.get("chords") or []:
        markers.append({"beat": float(chord.get("beat", 0.0)), "kind": "harmony", "symbol": str(chord.get("symbol") or "")})
    priority = {"tempo": 0, "words": 1, "wedge": 2, "wedge_stop": 3, "dynamic": 4, "pedal": 5, "harmony": 6}
    markers.sort(key=lambda m: (m["beat"], priority.get(m["kind"], 9)))
    return markers


def _render_marker(marker: dict[str, Any], staff: int | None, offset_ticks: int, indent: str) -> str | None:
    kind = marker["kind"]
    if kind == "tempo":
        return _tempo_direction(marker["bpm"], 0 if staff is not None else None, offset_ticks, indent)
    if kind == "dynamic":
        return _dynamic_direction(marker["mark"], marker.get("staff", 0) if staff is not None else None, offset_ticks, indent)
    if kind == "words":
        return _words_direction(marker["text"], marker.get("style", "words"), marker.get("staff", 0) if staff is not None else None, offset_ticks, indent)
    if kind in ("wedge", "wedge_stop"):
        return _wedge_direction(marker["wedge_type"], marker.get("staff", 0) if staff is not None else None, offset_ticks, indent, int(marker.get("number", 1)))
    if kind == "pedal":
        staff_num = int(marker.get("staff", 0) or 0) + 1
        lines = [f'{indent}<direction placement="below">']
        lines.append(f'{indent}  <direction-type><pedal type="{_esc(marker["pedal_type"])}" line="yes"/></direction-type>')
        if offset_ticks > 0:
            lines.append(f"{indent}  <offset>{offset_ticks}</offset>")
        if staff is not None:
            lines.append(f"{indent}  <staff>{staff_num}</staff>")
        lines.append(f"{indent}</direction>")
        return "\n".join(lines)
    if kind == "harmony":
        return _harmony_xml(marker["symbol"], offset_ticks, indent)
    return None


# ---------------------------------------------------------------------------
# Notes
# ---------------------------------------------------------------------------

def _tie_types(tie: str | None) -> list[str]:
    if tie == "start":
        return ["start"]
    if tie == "stop":
        return ["stop"]
    if tie == "continue":
        return ["stop", "start"]
    return []


def _note_xml(
    note: dict[str, Any],
    *,
    chord: bool,
    voice_number: int,
    staff_number: int | None,
    beams: list[tuple[int, str]],
    tuplet_start: bool,
    tuplet_stop: bool,
    slur_start: Any,
    slur_stop: Any,
    type_name: str,
    dots: int,
    tuplet: dict[str, int] | None,
    measure_rest: bool,
    indent: str,
    accidental_glyph: str | None = None,
    tuplet_number: int = 1,
) -> str:
    out: list[str] = [f"{indent}<note>"]
    if chord:
        out.append(f"{indent}  <chord/>")
    if note.get("rest"):
        out.append(f"{indent}  <rest/>" if not measure_rest else f'{indent}  <rest measure="yes"/>')
    else:
        step, alter, octave, _midi = spelled_to_parts(str(note.get("spelled") or "C4"))
        pitch = [f"{indent}  <pitch>", f"<step>{step}</step>"]
        if alter:
            pitch.append(f"<alter>{alter}</alter>")
        pitch.append(f"<octave>{octave}</octave></pitch>")
        out.append("".join(pitch))
    out.append(f"{indent}  <duration>{_ticks(note['dur_q'])}</duration>")
    for tie_type in _tie_types(note.get("tie")):
        out.append(f'{indent}  <tie type="{tie_type}"/>')
    out.append(f"{indent}  <voice>{voice_number}</voice>")
    if not measure_rest:
        out.append(f"{indent}  <type>{type_name}</type>")
        for _ in range(int(dots)):
            out.append(f"{indent}  <dot/>")
    # <accidental> is the printed glyph, computed by the measure accidental
    # state machine (key signature + bar state + tied notes); <alter> inside
    # <pitch> already carries pitch alteration, never a default natural glyph.
    if not note.get("rest") and accidental_glyph:
        out.append(f"{indent}  <accidental>{_esc(_theory.accidental_xml_name(accidental_glyph))}</accidental>")
    sig = _tuplet_signature(tuplet)
    if sig is not None and not measure_rest:
        out.append(f"{indent}  <time-modification><actual-notes>{sig[0]}</actual-notes><normal-notes>{sig[1]}</normal-notes></time-modification>")
    if staff_number is not None:
        out.append(f"{indent}  <staff>{staff_number}</staff>")
    for number, value in beams:
        out.append(f'{indent}  <beam number="{number}">{value}</beam>')

    notations: list[str] = []
    for tie_type in _tie_types(note.get("tie")):
        notations.append(f'<tied type="{tie_type}"/>')
    stop_nums = slur_stop if isinstance(slur_stop, list) else ([1] if slur_stop else [])
    start_nums = slur_start if isinstance(slur_start, list) else ([1] if slur_start else [])
    for sn in sorted(stop_nums, reverse=True):
        notations.append(f'<slur type="stop" number="{int(sn)}"/>')
    for sn in sorted(start_nums):
        notations.append(f'<slur type="start" number="{int(sn)}"/>')
    if tuplet_start:
        notations.append(f'<tuplet type="start" number="{int(tuplet_number)}"/>')
    if tuplet_stop:
        notations.append(f'<tuplet type="stop" number="{int(tuplet_number)}"/>')
    arts = [a for a in (note.get("articulations") or []) if a in _ARTICULATION_XML or a == "fermata"]
    if arts:
        xml_arts = [a for a in arts if a != "fermata"]
        if xml_arts:
            notations.append("<articulations>" + "".join(f"<{_ARTICULATION_XML[a]}/>" for a in xml_arts) + "</articulations>")
        if "fermata" in arts:
            notations.append('<fermata type="upright"/>')
    if notations:
        out.append(f"{indent}  <notations>{''.join(notations)}</notations>")
    lyric = str(note.get("lyric") or "").strip()
    if lyric and not note.get("rest"):
        out.append(f'{indent}  <lyric number="1"><syllabic>single</syllabic><text>{_esc(lyric)}</text></lyric>')
    out.append(f"{indent}</note>")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Measures and parts
# ---------------------------------------------------------------------------

def _measure_number(index: int, first_is_pickup: bool) -> str:
    if index == 0 and first_is_pickup:
        return "0"
    return str(index if first_is_pickup else index + 1)


def _slur_index(doc: dict[str, Any]) -> tuple[dict[str, list[int]], dict[str, list[int]]]:
    """Assign non-colliding MusicXML slur numbers for overlapping slurs."""
    # Locate notes by part and absolute quarter onset.
    pos_by_part: dict[str, dict[str, tuple[float, float]]] = {}
    for part in doc.get("parts") or []:
        pm: dict[str, tuple[float, float]] = {}
        base_q = 0.0
        for m in part["measures"]:
            for v in m["voices"]:
                for n in v["notes"]:
                    if not n.get("rest"):
                        on = base_q + float(n["onset_q"])
                        pm[str(n["id"])] = (on, on + float(n["dur_q"]))
            base_q += float(m["length_q"])
        pos_by_part[str(part["id"])] = pm

    intervals: list[tuple[float, float, str, str, str]] = []
    for slur in doc.get("slurs") or []:
        pid = str(slur.get("part"))
        pm = pos_by_part.get(pid, {})
        f_id, t_id = str(slur.get("from")), str(slur.get("to"))
        if f_id not in pm or t_id not in pm:
            continue
        s_pos = pm[f_id][0]
        e_pos = max(pm[t_id][1], s_pos + 1e-3)
        intervals.append((s_pos, e_pos, pid, f_id, t_id))
    intervals.sort(key=lambda item: (item[0], item[1]))

    starts: dict[str, list[int]] = {}
    stops: dict[str, list[int]] = {}
    active: list[tuple[float, str, int]] = []  # (end_pos, part_id, number)
    for s_pos, e_pos, pid, f_id, t_id in intervals:
        active = [a for a in active if a[0] > s_pos + 1e-6]
        used = {a[2] for a in active if a[1] == pid}
        num = 1
        while num in used:
            num += 1
        active.append((e_pos, pid, num))
        starts.setdefault(f_id, []).append(num)
        stops.setdefault(t_id, []).append(num)
    return starts, stops


def _measure_xml(
    doc: dict[str, Any],
    part: dict[str, Any],
    m_idx: int,
    *,
    first_is_pickup: bool,
    is_last_measure: bool,
    voice_ids: dict[tuple[int, int], int],
    slur_starts: dict[str, list[int]],
    slur_stops: dict[str, list[int]],
    style: dict[str, Any] | None = None,
) -> str:
    measures = part["measures"]
    m = measures[m_idx]
    prev = measures[m_idx - 1] if m_idx > 0 else None
    length = float(m["length_q"])
    meter = str(m["meter"])
    pickup = bool(m.get("pickup"))
    staves = part["staves"]
    multi_staff = len(staves) > 1
    number = _measure_number(m_idx, first_is_pickup)
    out: list[str] = []
    if pickup and m_idx == 0:
        out.append(f'    <measure number="{number}" implicit="yes">')
    else:
        out.append(f'    <measure number="{number}">')

    if style is not None and system_break_before(style, m_idx):
        out.append('      <print new-system="yes"/>')

    if m.get("repeat_start"):
        out.append('      <barline location="left"><bar-style>heavy-light</bar-style><repeat direction="forward"/></barline>')

    # Attributes: first measure always; later measures only on change.
    attr: list[str] = []
    if m_idx == 0:
        attr.append(f"<divisions>{DIVISIONS}</divisions>")
    key_changed = prev is None or int(prev.get("fifths", 0)) != int(m.get("fifths", 0)) or key_is_minor(str(prev.get("key", ""))) != key_is_minor(str(m.get("key", "")))
    if key_changed:
        attr.append(_key_xml(str(m["key"]), int(m.get("fifths", 0)), ""))
    if prev is None or str(prev.get("meter")) != meter:
        attr.append(_time_xml(meter, ""))
    if m_idx == 0 and multi_staff:
        attr.append(f"<staves>{len(staves)}</staves>")
    if m_idx == 0:
        for s_idx, staff in enumerate(staves):
            attr.append(_clef_xml(str(staff.get("clef") or "treble"), s_idx + 1, ""))
        # Written vs sounding pitch (W3C MusicXML 4.0 <transpose>): sounding =
        # written + diatonic staff steps + chromatic semitones + octave-change*12.
        # ``diatonic`` never omits the interval's staff steps (clarinet -2 -> -1,
        # horn -7 -> -4), and <octave-change> is used only for octave intervals.
        transpose = part_transposition(part)
        tp_parts = _theory.musicxml_transpose_parts(transpose)
        if tp_parts is not None:
            d_step, ch_step, oc_step = tp_parts
            oc_xml = f"<octave-change>{oc_step}</octave-change>" if oc_step is not None else ""
            attr.append(
                f"<transpose><diatonic>{d_step}</diatonic><chromatic>{ch_step}</chromatic>{oc_xml}</transpose>"
            )
    for change in m.get("clef_changes") or []:
        s_idx = int(change.get("staff", 0))
        if 0 <= s_idx < len(staves):
            attr.append(_clef_xml(str(change.get("clef") or "treble"), s_idx + 1, ""))
    if attr:
        out.append("      <attributes>")
        for item in attr:
            out.append("        " + item)
        out.append("      </attributes>")

    markers = _collect_markers(m, is_first_measure=(m_idx == 0), doc_tempo=float(doc.get("tempo") or 96.0))
    marker_pos = 0

    voices = sorted(m["voices"], key=lambda v: (int(v["staff"]), int(v["voice"])))
    # Compute accidentals per staff in chronological order across all voices
    # sharing that staff (MusicXML <backup> shares staff accidental state).
    acc_glyphs: dict[str, str] = {}
    for s_idx in range(len(staves)):
        staff_groups = [(s_idx, v["notes"]) for v in voices if int(v["staff"]) == s_idx]
        if staff_groups:
            acc_glyphs.update(_theory.compute_measure_accidentals(staff_groups, int(m.get("fifths", 0))))
    tuplet_counter = [0]
    for v_pos, voice in enumerate(voices):
        if v_pos > 0:
            out.append(f"      <backup><duration>{_ticks(length)}</duration></backup>")
        staff_idx = int(voice["staff"])
        voice_number = voice_ids.get((staff_idx, int(voice["voice"])), v_pos + 1)
        staff_number = staff_idx + 1 if multi_staff else None
        events = _analyze_voice(voice["notes"], meter, tuplet_counter, padding_q=meter_quarters(meter) - length if pickup else 0)
        emit_markers = v_pos == 0
        for ev in events:
            onset = float(ev["onset"])
            dur = float(ev["dur"])
            if emit_markers:
                while marker_pos < len(markers):
                    next_m = markers[marker_pos]
                    # Hairpin stops at an exact event end attach to that event
                    # with an offset landing on its final tick (no negative offset).
                    is_stop_boundary = next_m["kind"] == "wedge_stop" and float(next_m["beat"]) <= onset + dur + 1e-6
                    if not (float(next_m["beat"]) < onset + dur - 1e-6 or is_stop_boundary):
                        break
                    marker = markers[marker_pos]
                    marker_pos += 1
                    offset_ticks = int(round(max(0.0, float(marker["beat"]) - onset) * DIVISIONS))
                    xml = _render_marker(marker, 0 if multi_staff else None, offset_ticks, "      ")
                    if xml:
                        out.append(xml)
            if ev["rest"]:
                rest_note = ev["notes"][0]
                full_bar_rest = (
                    not pickup
                    and abs(dur - length) <= 1e-4
                    and abs(length - meter_quarters(meter)) <= 1e-4
                )
                out.append(_note_xml(
                    rest_note, chord=False, voice_number=voice_number, staff_number=staff_number,
                    beams=[], tuplet_start=ev['tuplet_start'], tuplet_stop=ev['tuplet_stop'],
                    tuplet_number=ev['tuplet_number'], slur_start=False, slur_stop=False,
                    type_name=ev["type"], dots=ev["dots"], tuplet=ev["tuplet"], measure_rest=full_bar_rest,
                    indent="      ",
                ))
                continue
            for n_pos, note in enumerate(ev["notes"]):
                is_first = n_pos == 0
                out.append(_note_xml(
                    note, chord=not is_first, voice_number=voice_number, staff_number=staff_number,
                    beams=ev["beam"] if is_first else [],
                    tuplet_start=is_first and ev["tuplet_start"], tuplet_stop=is_first and ev["tuplet_stop"],
                    slur_start=slur_starts.get(str(note.get("id")), []) if is_first else [],
                    slur_stop=slur_stops.get(str(note.get("id")), []) if is_first else [],
                    type_name=ev["type"], dots=ev["dots"], tuplet=ev["tuplet"], measure_rest=False,
                    indent="      ",
                    accidental_glyph=acc_glyphs.get(str(note.get("id"))),
                    tuplet_number=int(ev.get("tuplet_number") or 1),
                ))
    # Markers after the final event (should not happen for valid docs, but be safe).
    while marker_pos < len(markers):
        marker = markers[marker_pos]
        marker_pos += 1
        xml = _render_marker(marker, 0 if multi_staff else None, 0, "      ")
        if xml:
            out.append(xml)

    repeat_end = int(m.get("repeat_end") or 0)
    if repeat_end > 1:
        out.append(
            f'      <barline location="right"><bar-style>light-heavy</bar-style>'
            f'<repeat direction="backward" times="{repeat_end}"/></barline>'
        )
    elif is_last_measure:
        out.append('      <barline location="right"><bar-style>light-heavy</bar-style></barline>')
    out.append("    </measure>")
    return "\n".join(out)


def _part_xml(
    doc: dict[str, Any],
    part: dict[str, Any],
    part_index: int,
    slur_starts: dict[str, list[int]],
    slur_stops: dict[str, list[int]],
    style: dict[str, Any] | None = None,
) -> str:
    measures = part["measures"]
    first_is_pickup = bool(measures[0].get("pickup"))
    # Stable MusicXML voice numbers across the whole part.
    keys: set[tuple[int, int]] = set()
    for m in measures:
        for voice in m["voices"]:
            keys.add((int(voice["staff"]), int(voice["voice"])))
    voice_ids = {key: idx + 1 for idx, key in enumerate(sorted(keys))}
    out = [f'  <part id="{_esc(part["id"])}">']
    for m_idx in range(len(measures)):
        out.append(_measure_xml(
            doc, part, m_idx,
            first_is_pickup=first_is_pickup,
            is_last_measure=(m_idx == len(measures) - 1),
            voice_ids=voice_ids,
            slur_starts=slur_starts,
            slur_stops=slur_stops,
            style=style,
        ))
    out.append("  </part>")
    return "\n".join(out)


def doc_to_musicxml(doc: dict[str, Any]) -> str:
    """Serialize a score document to MusicXML 4.0 ``score-partwise`` text."""
    clean = normalize_score_doc(doc)
    validate_score_doc(clean)
    title = str(clean.get("title") or "Untitled score")
    subtitle = str(clean.get("subtitle") or "")
    composer = str(clean.get("composer") or "")
    lyricist = str(clean.get("lyricist") or "")
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    slur_starts, slur_stops = _slur_index(clean)
    style = engraving_style_from_doc(clean)

    lines: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" "http://www.musicxml.org/dtds/partwise.dtd">',
        '<score-partwise version="4.0">',
        f"  <work><work-title>{_esc(title)}</work-title></work>",
    ]
    if subtitle:
        lines.append(f"  <movement-title>{_esc(subtitle)}</movement-title>")
    lines.append("  <identification>")
    if composer:
        lines.append(f'    <creator type="composer">{_esc(composer)}</creator>')
    if lyricist:
        lines.append(f'    <creator type="lyricist">{_esc(lyricist)}</creator>')
    lines.append("    <encoding>")
    lines.append("      <software>music-notation-extractor</software>")
    lines.append(f"      <encoding-date>{today}</encoding-date>")
    lines.append("    </encoding>")
    lines.append("  </identification>")
    lines.extend(style_to_musicxml_defaults(style))
    lines.extend(style_to_musicxml_credits(
        style, title=title, subtitle=subtitle, composer=composer, lyricist=lyricist,
    ))

    lines.append("  <part-list>")
    for p_idx, part in enumerate(clean["parts"]):
        meta = INSTRUMENTS.get(part["instrument"], INSTRUMENTS["piano"])
        program = int(part.get("program", meta["program"]))
        channel = 10 if part["instrument"] == "percussion" else (p_idx % 9) + 1
        if channel == 10 and part["instrument"] != "percussion":
            channel = (p_idx % 9) + 1
        volume = int(round(max(0.0, min(1.0, float(part.get("volume", 0.85)))) * 100))
        pan = int(round(max(-1.0, min(1.0, float(part.get("pan", 0.0)))) * 90))
        inst_id = f'{part["id"]}-I1'
        lines.append(f'    <score-part id="{_esc(part["id"])}">')
        lines.append(f"      <part-name>{_esc(part.get('name') or meta['name'])}</part-name>")
        if part.get("abbreviation"):
            lines.append(f"      <part-abbreviation>{_esc(part['abbreviation'])}</part-abbreviation>")
        lines.append(f'      <score-instrument id="{_esc(inst_id)}"><instrument-name>{_esc(meta["name"])}</instrument-name></score-instrument>')
        lines.append(f'      <midi-instrument id="{_esc(inst_id)}">')
        lines.append(f"        <midi-channel>{channel}</midi-channel>")
        lines.append(f"        <midi-program>{max(1, min(128, program + 1))}</midi-program>")
        lines.append(f"        <volume>{volume}</volume>")
        lines.append(f"        <pan>{pan}</pan>")
        lines.append("      </midi-instrument>")
        lines.append("    </score-part>")
    lines.append("  </part-list>")

    for p_idx, part in enumerate(clean["parts"]):
        lines.append(_part_xml(clean, part, p_idx, slur_starts, slur_stops, style=style))

    lines.append("</score-partwise>")
    return "\n".join(lines) + "\n"
