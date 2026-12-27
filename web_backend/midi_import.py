"""Pure-Python MIDI -> ScoreDoc importer using `mido` (no music21).

Preserves tracks, GM programs, time/key signatures, tempo marks and quarter-note
positions; maps tracks onto single-staff instrument parts (or a grand-staff piano
part for piano/single-track input) and lets `normalize_score_doc` assign rests and
metric-clean tied durations in DIVISIONS=48 ticks per quarter note.
"""

from __future__ import annotations

import io
import math
from collections import defaultdict
from typing import Any

import mido

from sc_engine.score_doc import (
    INSTRUMENTS,
    MAX_MEASURES,
    MAX_PARTS,
    ScoreDocError,
    key_fifths,
    key_from_fifths,
    meter_quarters,
    normalize_meter,
    normalize_score_doc,
    spell_midi,
    validate_score_doc,
)
from sc_engine.schema import ScoreSettings

_MAJOR_FIFTHS = {
    "Cb": -7, "Gb": -6, "Db": -5, "Ab": -4, "Eb": -3, "Bb": -2, "F": -1,
    "C": 0, "G": 1, "D": 2, "A": 3, "E": 4, "B": 5, "F#": 6, "C#": 7,
}
_MINOR_FIFTHS = {
    "Ab": -7, "Eb": -6, "Bb": -5, "F": -4, "C": -3, "G": -2, "D": -1,
    "A": 0, "E": 1, "B": 2, "F#": 3, "C#": 4, "G#": 5, "D#": 6, "A#": 7,
}


def _key_from_mido_key(text: str) -> str:
    raw = str(text or "C").strip()
    try:
        if raw.endswith("m") and len(raw) > 1 and raw[:-1] in _MINOR_FIFTHS:
            return key_from_fifths(_MINOR_FIFTHS[raw[:-1]], "minor")
        if raw in _MAJOR_FIFTHS:
            return key_from_fifths(_MAJOR_FIFTHS[raw], "major")
    except ScoreDocError:
        pass
    return "C major"


def _instrument_for_program(program: int, track_name: str = "") -> tuple[str, dict[str, Any]]:
    prog = int(program) if isinstance(program, int) else 0
    lname = (track_name or "").lower()
    for kw, inst_id in (
        ("flute", "flute"), ("clarinet", "clarinet"), ("violin", "violin"),
        ("cello", "cello"), ("bassoon", "bassoon"), ("trumpet", "trumpet"),
        ("trombone", "trombone"), ("horn", "horn"), ("harp", "harp"),
        ("choir", "choir"), ("voice", "voice"), ("vocal", "voice"),
        ("guitar", "guitar"), ("bass", "bass"), ("strings", "strings"), ("organ", "organ"),
        ("piano", "piano"),
    ):
        if kw in lname and kw != "bass" or (kw == "bass" and "bassoon" not in lname):
            meta = INSTRUMENTS.get(inst_id)
            if meta:
                return inst_id, meta
    best_id = "piano"
    best_dist = 999
    for inst_id, meta in INSTRUMENTS.items():
        if inst_id == "percussion":
            continue
        d = abs(int(meta.get("program", 0)) - prog)
        # Slight preference for exact program family over cross-family neighbors.
        if d < best_dist:
            best_dist = d
            best_id = inst_id
    return best_id, INSTRUMENTS[best_id]


def _assign_voice_lanes(notes: list[dict[str, Any]], measure_len: float, n_measures: int) -> dict[int, list[list[dict]]]:
    """Distribute notes into (voice_num, measure_idx) lanes with no overlaps."""
    lanes: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
    lane_ends: dict[tuple[int, int], float] = {}
    ordered = sorted(notes, key=lambda n: (n["onset_q"], -int(n["pitch"])))
    EPS = 1e-4
    for item in ordered:
        o = float(item["onset_q"])
        m_idx = int(math.floor((o + EPS) / measure_len))
        m_idx = max(0, min(n_measures - 1, m_idx))
        # Split notes crossing a barline into tied segments.
        pos = o
        remaining_end = min(float(item["onset_q"] + item["dur_q"]), n_measures * measure_len)
        seg_idx = 0
        segments: list[tuple[int, float, float]] = []
        cur_m = m_idx
        while remaining_end - pos > EPS and cur_m < n_measures:
            m_end = (cur_m + 1) * measure_len
            e = min(remaining_end, m_end)
            seg_len = e - pos
            if seg_len > EPS:
                segments.append((cur_m, round(pos - cur_m * measure_len, 6), round(seg_len, 6)))
            pos = e
            cur_m += 1

        # Assign a voice number on this staff where every segment is non-overlapping.
        max_existing = max([v for (m_i, _st, v) in [(0, 0, k[1]) for k in lane_ends.keys()]] + [1])
        chosen_voice = 1
        for candidate in range(1, max_existing + 4):
            ok = True
            for s_m, s_off, s_dur in segments:
                k = (s_m, candidate)
                if abs(lane_ends.get(k, 0.0) - s_off) > EPS and k in lane_ends:
                    ok = False
                    break
                # Check against existing notes in this lane.
                for prev in lanes.get(k, []):
                    p_o, p_e = float(prev["onset_q"]), float(prev["onset_q"] + prev["dur_q"])
                    if s_off < p_e - EPS and s_off + s_dur > p_o + EPS:
                        ok = False
                        break
                if not ok:
                    break
            if ok:
                chosen_voice = candidate
                break

        for s_m, s_off, s_dur in segments:
            note = dict(item)
            note["onset_q"] = s_off
            note["dur_q"] = s_dur
            k = (s_m, chosen_voice)
            lanes[k].append(note)
            lane_ends[k] = round(s_off + s_dur, 6)

    by_measure: dict[int, dict[int, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    for (m_idx, voice_num), notes_list in lanes.items():
        notes_list.sort(key=lambda n: float(n["onset_q"]))
        by_measure[m_idx][voice_num] = notes_list
    return {m: dict(vs) for m, vs in by_measure.items()}


def _clean_note_dict(item: dict[str, Any], key_name: str) -> dict[str, Any]:
    pitch = int(item["pitch"])
    o_ticks = round(float(item["onset_q"]) * 48.0)
    d_ticks = max(1, round(float(item["dur_q"]) * 48.0))
    return {
        "rest": False,
        "onset_q": round(o_ticks / 48.0, 6),
        "dur_q": round(d_ticks / 48.0, 6),
        "pitch": pitch,
        "spelled": spell_midi(pitch, key_name),
        "velocity": int(item.get("velocity") or 80),
        "source": "import",
        "edited": False,
    }


def midi_bytes_to_score_doc(
    data: bytes,
    *,
    title: str | None = None,
    settings: ScoreSettings | None = None,
) -> tuple[dict[str, Any], list[str]]:
    warnings: list[str] = []
    try:
        mid = mido.MidiFile(file=io.BytesIO(data))
    except Exception as exc:
        raise ValueError(f"Could not parse MIDI file: {exc}") from exc

    tpb = int(mid.ticks_per_beat) if mid.ticks_per_beat and mid.ticks_per_beat > 0 else 480

    meter = "4/4"
    meter_found = False
    key_name = "C major"
    key_found = False
    tempo_bpm = 120.0
    tempo_found = False
    # (track_key, program, track_name, channel) -> list of note dicts in quarter units
    groups: dict[tuple[int, int, int], dict[str, Any]] = {}
    skipped_drums = 0

    for t_idx, track in enumerate(mid.tracks):
        abs_tick = 0
        programs: dict[int, int] = {}
        track_name = track.name or f"Track {t_idx + 1}"
        open_notes: dict[tuple[int, int], list[tuple[int, int]]] = defaultdict(list)
        for msg in track:
            abs_tick += int(msg.time)
            mt = msg.type
            if mt == "track_name" and getattr(msg, "name", ""):
                track_name = str(msg.name)
            elif mt == "program_change":
                ch = int(getattr(msg, "channel", 0))
                programs[ch] = int(msg.program)
            elif mt == "time_signature" and not meter_found:
                meter_candidate = f"{int(msg.numerator)}/{int(msg.denominator)}"
                try:
                    meter = normalize_meter(meter_candidate)
                    meter_found = True
                except ScoreDocError:
                    pass
            elif mt == "key_signature" and not key_found:
                key_name = _key_from_mido_key(getattr(msg, "key", "C"))
                key_found = True
            elif mt == "set_tempo" and not tempo_found:
                if int(msg.tempo) > 0:
                    tempo_bpm = round(mido.tempo2bpm(int(msg.tempo)), 2)
                    tempo_found = True
            elif mt == "note_on":
                ch = int(msg.channel)
                if ch == 9:
                    skipped_drums += 1
                    continue
                note = int(msg.note)
                vel = int(msg.velocity)
                if vel <= 0:
                    stack = open_notes.get((ch, note)) or []
                    if stack:
                        st_tick, st_vel = stack.pop(0)
                        if abs_tick > st_tick:
                            gkey = (t_idx, programs.get(ch, 0), ch)
                            g = groups.setdefault(gkey, {"program": programs.get(ch, 0), "name": track_name, "notes": []})
                            g["notes"].append({
                                "onset_q": st_tick / tpb,
                                "dur_q": (abs_tick - st_tick) / tpb,
                                "pitch": note,
                                "velocity": st_vel,
                            })
                    continue
                open_notes[(ch, note)].append((abs_tick, vel))
            elif mt == "note_off":
                ch = int(msg.channel)
                note = int(msg.note)
                stack = open_notes.get((ch, note)) or []
                if stack:
                    st_tick, st_vel = stack.pop(0)
                    if abs_tick > st_tick:
                        gkey = (t_idx, programs.get(ch, 0), ch)
                        g = groups.setdefault(gkey, {"program": programs.get(ch, 0), "name": track_name, "notes": []})
                        g["notes"].append({
                            "onset_q": st_tick / tpb,
                            "dur_q": (abs_tick - st_tick) / tpb,
                            "pitch": note,
                            "velocity": st_vel,
                        })
        # Close any unterminated notes at the end of the track.
        end_tick = abs_tick
        for (ch, note), stack in open_notes.items():
            for st_tick, st_vel in stack:
                if end_tick <= st_tick:
                    continue
                gkey = (t_idx, programs.get(ch, 0), ch)
                g = groups.setdefault(gkey, {"program": programs.get(ch, 0), "name": track_name, "notes": []})
                g["notes"].append({
                    "onset_q": st_tick / tpb,
                    "dur_q": (end_tick - st_tick) / tpb,
                    "pitch": note,
                    "velocity": st_vel,
                })

    if skipped_drums:
        warnings.append(f"Skipped {skipped_drums} percussion-track note messages (channel 10) during MIDI import.")

    groups = {k: g for k, g in groups.items() if g["notes"]}
    if not groups:
        raise ValueError("No melodic notes were found in this MIDI file.")

    base_settings = settings or ScoreSettings()
    if base_settings.time_signature:
        meter = normalize_meter(base_settings.time_signature)
    else:
        meter = normalize_meter(meter)
    if base_settings.key:
        key_name = base_settings.key
    if base_settings.tempo_bpm:
        tempo_bpm = float(base_settings.tempo_bpm)

    try:
        meter_q = meter_quarters(meter)
    except ScoreDocError:
        meter = "4/4"
        meter_q = meter_quarters("4/4")
        warnings.append("Unsupported meter in MIDI; using 4/4.")

    total_q = max(float(n["onset_q"] + n["dur_q"]) for g in groups.values() for n in g["notes"])
    n_measures = max(1, int(math.ceil(total_q / meter_q - 1e-6)))
    if n_measures > MAX_MEASURES:
        warnings.append(f"MIDI score exceeds {MAX_MEASURES} measures; truncated to the first {MAX_MEASURES} bars.")
        n_measures = MAX_MEASURES

    fifths = key_fifths(key_name)
    measure_templates = [
        {
            "length_q": meter_q,
            "meter": meter,
            "key": key_name,
            "fifths": fifths,
        }
        for _ in range(n_measures)
    ]

    ordered_groups = sorted(groups.items(), key=lambda kv: (-len(kv[1]["notes"]), kv[0][0]))
    group_list = [g for _k, g in ordered_groups]
    programs_seen = {int(g["program"]) for g in group_list}
    all_piano_like = programs_seen.issubset({0, 1, 2, 3, 4, 5, 6, 7})

    parts: list[dict[str, Any]] = []

    def _build_part_notes(notes: list[dict[str, Any]], staff_split: bool) -> list[dict[str, Any]]:
        # Returns per-measure voice lists with staff index.
        if staff_split:
            rh_notes = [n for n in notes if int(n["pitch"]) >= 60]
            lh_notes = [n for n in notes if int(n["pitch"]) < 60]
            rh_lanes = _assign_voice_lanes(rh_notes, meter_q, n_measures)
            lh_lanes = _assign_voice_lanes(lh_notes, meter_q, n_measures)
            out: list[dict[str, Any]] = []
            for m_idx in range(n_measures):
                voices: list[dict[str, Any]] = []
                for v_num, v_notes in sorted(rh_lanes.get(m_idx, {}).items()):
                    voices.append({"staff": 0, "voice": v_num, "notes": [_clean_note_dict(n, key_name) for n in v_notes]})
                for v_num, v_notes in sorted(lh_lanes.get(m_idx, {}).items()):
                    voices.append({"staff": 1, "voice": v_num, "notes": [_clean_note_dict(n, key_name) for n in v_notes]})
                out.append({"voices": voices})
            return out
        lanes = _assign_voice_lanes(notes, meter_q, n_measures)
        out = []
        for m_idx in range(n_measures):
            voices = [
                {"staff": 0, "voice": v_num, "notes": [_clean_note_dict(n, key_name) for n in v_notes]}
                for v_num, v_notes in sorted(lanes.get(m_idx, {}).items())
            ]
            out.append({"voices": voices})
        return out

    if len(group_list) == 1 or (all_piano_like and len(group_list) <= 2):
        merged_notes = [n for g in group_list for n in g["notes"]]
        per_m = _build_part_notes(merged_notes, staff_split=True)
        measures = []
        for m_idx in range(n_measures):
            m = dict(measure_templates[m_idx])
            m["voices"] = per_m[m_idx]["voices"]
            measures.append(m)
        parts.append({
            "id": "P1",
            "name": "Piano",
            "abbreviation": "Pno.",
            "instrument": "piano",
            "program": 0,
            "staves": [
                {"id": "RH", "name": "", "clef": "treble"},
                {"id": "LH", "name": "", "clef": "bass"},
            ],
            "measures": measures,
        })
    else:
        capped = group_list[:MAX_PARTS]
        if len(group_list) > MAX_PARTS:
            warnings.append(f"MIDI has many tracks; imported the first {MAX_PARTS} non-empty parts.")
        for p_idx, g in enumerate(capped):
            inst_id, meta = _instrument_for_program(int(g["program"]), str(g.get("name") or ""))
            notes = g["notes"]
            avg_pitch = sum(int(n["pitch"]) for n in notes) / len(notes)
            clef = meta.get("default_clef", "treble")
            if clef == "treble" and avg_pitch < 53 and inst_id in ("guitar", "electric_guitar", "strings", "organ"):
                clef = "bass"
            pname = str(g.get("name") or meta["name"])[:80]
            per_m = _build_part_notes(notes, staff_split=False)
            measures = []
            for m_idx in range(n_measures):
                m = dict(measure_templates[m_idx])
                m["voices"] = per_m[m_idx]["voices"]
                measures.append(m)
            parts.append({
                "id": f"P{p_idx + 1}",
                "name": pname,
                "abbreviation": pname[:12],
                "instrument": inst_id,
                "program": int(meta["program"]),
                "staves": [{"id": "S1", "name": "", "clef": clef}],
                "measures": measures,
            })

    tempo_clamped = max(20.0, min(400.0, float(tempo_bpm)))
    raw_doc: dict[str, Any] = {
        "schema_version": "1.0.0",
        "kind": "score_doc",
        "title": (title or "Imported MIDI score")[:200],
        "subtitle": "",
        "composer": "",
        "lyricist": "",
        "tempo": round(tempo_clamped, 2),
        "key": key_name,
        "time_signature": meter,
        "source": {"kind": "import", "schema_version": "1.0.0"},
        "parts": parts,
        "slurs": [],
    }
    try:
        clean = normalize_score_doc(raw_doc)
        validate_score_doc(clean)
    except ScoreDocError as exc:
        raise ValueError(f"Imported MIDI could not be normalized into a valid score: {exc}") from exc
    return clean, warnings
