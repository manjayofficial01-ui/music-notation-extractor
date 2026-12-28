"""Templates and edit operations for the editable score document.

Every operation is a pure function: ``apply_op(doc, op)`` returns a new,
normalized and validated document.  The client keeps an undo stack of
documents, so no server-side history is required.

Edit semantics
--------------
- Notes and rests always tile each measure.  Inserting a note overwrites the
  time it occupies (overlapping notes are trimmed or split into tied pieces,
  never dropped silently unless fully covered); deleting a note leaves a rest.
- Chord members are notes sharing onset and duration in one voice.  Duration
  and articulation edits apply to the whole chord event; pitch, accidental,
  tie and lyric edits apply to the selected note.
- All durations must be standard, dotted or triplet values on the 1/48
  quarter grid; the UI only offers legal values, and the engine rejects the
  rest with a clear message.
"""

from __future__ import annotations

import copy
import math
from typing import Any

from . import theory as _theory
from .chords import parse_chord_symbol
from .engraving import list_engraving_presets, normalize_engraving_style
from .score_doc import (
    ACCIDENTALS,
    ARTICULATIONS,
    CLEFS,
    DYNAMICS,
    EPS,
    INSTRUMENTS,
    SCORE_DOC_SCHEMA_VERSION,
    TIES,
    TRANSPOSE_LIMIT,
    IdAllocator,
    ScoreDocError,
    collect_ids,
    infer_duration_notation,
    key_fifths,
    make_note,
    meter_quarters,
    normalize_meter,
    normalize_score_doc,
    normalize_voice_notes,
    parse_meter,
    part_transposition,
    qround,
    spell_midi,
    spelled_from_parts,
    spelled_to_parts,
    split_duration,
    validate_score_doc,
)

# ---------------------------------------------------------------------------
# Small coercion helpers
# ---------------------------------------------------------------------------

def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except Exception:
        return default


def _as_int(value: Any, what: str) -> int:
    if isinstance(value, bool):
        raise ScoreDocError(f"{what} must be an integer")
    try:
        return int(value)
    except Exception as exc:  # noqa: BLE001
        raise ScoreDocError(f"{what} must be an integer") from exc


def _clean_arts(raw: Any) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ScoreDocError("articulations must be a list")
    out: list[str] = []
    for item in raw:
        if item not in ARTICULATIONS:
            raise ScoreDocError(f"Unknown articulation '{item}'")
        if item not in out:
            out.append(item)
    return out


def _part_by_id(doc: dict[str, Any], part_id: Any) -> dict[str, Any]:
    if part_id in (None, ""):
        return doc["parts"][0]
    for part in doc["parts"]:
        if part.get("id") == part_id:
            return part
    raise ScoreDocError(f"Part '{part_id}' was not found")


def _measure_index(part: dict[str, Any], measure: Any) -> int:
    number = _as_int(measure if measure is not None else 1, "measure")
    if not 1 <= number <= len(part["measures"]):
        raise ScoreDocError(f"Measure {number} does not exist in part {part['id']} (1-{len(part['measures'])})")
    return number - 1


def _find_note(doc: dict[str, Any], note_id: Any) -> tuple[dict[str, Any], int, int, int]:
    wanted = str(note_id or "")
    if not wanted:
        raise ScoreDocError("note_id is required")
    for part in doc["parts"]:
        for m_idx, measure in enumerate(part["measures"]):
            for v_idx, voice in enumerate(measure["voices"]):
                for n_idx, note in enumerate(voice["notes"]):
                    if note.get("id") == wanted:
                        return part, m_idx, v_idx, n_idx
    raise ScoreDocError(f"Note '{wanted}' was not found")


def _find_voice(measure: dict[str, Any], staff: int, voice_num: int) -> dict[str, Any] | None:
    for voice in measure["voices"]:
        if int(voice["staff"]) == staff and int(voice["voice"]) == voice_num:
            return voice
    return None


def _slot_events(notes: list[dict[str, Any]]) -> list[tuple[float, float, list[dict[str, Any]]]]:
    grouped: dict[tuple[float, float], list[dict[str, Any]]] = {}
    for note in notes:
        key = (round(float(note.get("onset_q", 0.0)), 5), round(float(note.get("dur_q", 0.0)), 5))
        grouped.setdefault(key, []).append(note)
    return [
        (key[0], key[1], items)
        for key, items in sorted(grouped.items(), key=lambda item: (item[0][0], -item[0][1]))
    ]


def _split_event_notes(
    notes: list[dict[str, Any]],
    start_q: float,
    length_q: float,
    allocator: IdAllocator,
    *,
    keep_ids: bool,
) -> list[dict[str, Any]]:
    """Split a pitched event into notatable, tied pieces covering ``length_q``."""
    pieces = split_duration(length_q)
    if not pieces:
        return []
    out: list[dict[str, Any]] = []
    cursor = float(start_q)
    if len(pieces) == 1:
        for note in notes:
            clone = dict(note)
            clone["onset_q"] = qround(start_q)
            clone["dur_q"] = qround(length_q)
            if not keep_ids:
                clone["id"] = allocator.new("n")
            out.append(clone)
        return out
    for p_idx, piece in enumerate(pieces):
        for note in notes:
            clone = dict(note)
            clone["id"] = note["id"] if (p_idx == 0 and keep_ids) else allocator.new("n")
            clone["onset_q"] = qround(cursor)
            clone["dur_q"] = qround(piece)
            orig_tie = note.get("tie")
            if p_idx == 0:
                clone["tie"] = "continue" if orig_tie in ("stop", "continue") else "start"
            elif p_idx == len(pieces) - 1:
                clone["tie"] = "continue" if orig_tie in ("start", "continue") else "stop"
            else:
                clone["tie"] = "continue"
            out.append(clone)
        cursor += piece
    return out


def _overwrite_voice(
    notes: list[dict[str, Any]],
    onset: float,
    dur: float,
    new_notes: list[dict[str, Any]],
    allocator: IdAllocator,
) -> list[dict[str, Any]]:
    """Overwrite ``[onset, onset + dur)`` in a voice, trimming/splitting the rest."""
    out: list[dict[str, Any]] = []
    end = onset + dur
    for ev_onset, ev_dur, ev_notes in _slot_events(notes):
        ev_end = ev_onset + ev_dur
        if ev_end <= onset + EPS or ev_onset >= end - EPS:
            out.extend(ev_notes)
            continue
        if ev_notes[0].get("rest"):
            # Rests simply disappear; normalization refills the gaps.
            continue
        before = onset - ev_onset
        if before > EPS:
            out.extend(_split_event_notes(ev_notes, ev_onset, before, allocator, keep_ids=True))
        after_start = end
        after = ev_end - after_start
        if after > EPS:
            out.extend(_split_event_notes(ev_notes, after_start, after, allocator, keep_ids=False))
    out.extend(new_notes)
    return out


# ---------------------------------------------------------------------------
# Note-level operations
# ---------------------------------------------------------------------------

def _op_add_note(doc: dict[str, Any], op: dict[str, Any]) -> None:
    part = _part_by_id(doc, op.get("part"))
    m_idx = _measure_index(part, op.get("measure", 1))
    measure = part["measures"][m_idx]
    staff = _as_int(op.get("staff", 0), "staff")
    if not 0 <= staff < len(part["staves"]):
        raise ScoreDocError(f"Staff index {staff} is out of range (0-{len(part['staves']) - 1})")
    voice_num = _as_int(op.get("voice", 1), "voice")
    if not 1 <= voice_num <= 16:
        raise ScoreDocError("Voice number must be between 1 and 16")
    length = float(measure["length_q"])
    onset = qround(_as_float(op.get("onset_q"), 0.0))
    dur = qround(_as_float(op.get("dur_q"), 1.0))
    if dur <= EPS:
        raise ScoreDocError("Note duration must be positive")
    if onset < -EPS:
        raise ScoreDocError("Note onset cannot be negative")
    if onset + dur > length + 1e-4:
        raise ScoreDocError(f"Note would extend past the end of measure {m_idx + 1}")
    try:
        infer_duration_notation(dur)
    except ScoreDocError as exc:
        raise ScoreDocError(f"Unsupported note duration {dur}: choose a standard, dotted or triplet value") from exc

    pitch = op.get("pitch")
    if not isinstance(pitch, int) or isinstance(pitch, bool) or not 0 <= pitch <= 127:
        raise ScoreDocError("pitch must be an integer between 0 and 127")
    key_name = str(measure.get("key") or doc.get("key") or "C major")
    spelled_raw = op.get("spelled")
    if spelled_raw:
        spelled = str(spelled_raw).strip()
        if spelled_to_parts(spelled)[3] != pitch:
            raise ScoreDocError(f"Spelled pitch '{spelled}' does not match MIDI pitch {pitch}")
    else:
        spelled = spell_midi(pitch, key_name)
    accidental = op.get("accidental")
    if accidental is not None and accidental not in ACCIDENTALS:
        raise ScoreDocError(f"Unsupported accidental '{accidental}'")
    tie = op.get("tie")
    if tie is not None and tie not in TIES:
        raise ScoreDocError(f"Unsupported tie '{tie}'")
    arts = _clean_arts(op.get("articulations"))
    lyric = str(op.get("lyric") or "")[:120]

    allocator = IdAllocator(collect_ids(doc))
    voice = _find_voice(measure, staff, voice_num)
    if voice is None:
        voice = {"staff": staff, "voice": voice_num, "notes": []}
        measure["voices"].append(voice)
        measure["voices"].sort(key=lambda v: (int(v["staff"]), int(v["voice"])))
    notes = list(voice["notes"])
    new_note = make_note(
        note_id=allocator.new("n"), onset_q=onset, dur_q=dur, pitch=pitch, spelled=spelled,
        accidental=accidental, tie=tie, articulations=arts, lyric=lyric,
        source="user", source_event_id=None, edited=True,
    )
    if op.get("chord"):
        slot = next(((o, d, ns) for o, d, ns in _slot_events(notes) if abs(o - onset) <= EPS), None)
        if slot is not None:
            ev_onset, ev_dur, ev_notes = slot
            if ev_notes[0].get("rest"):
                try:
                    infer_duration_notation(ev_dur)
                except ScoreDocError as exc:
                    raise ScoreDocError(f"Unsupported rest duration {ev_dur} in that slot; choose another beat") from exc
                drop = {id(n) for n in ev_notes}
                new_note["onset_q"] = qround(ev_onset)
                new_note["dur_q"] = qround(ev_dur)
                voice["notes"] = [n for n in notes if id(n) not in drop] + [new_note]
                return
            if any(int(n.get("pitch") or -1) == pitch for n in ev_notes):
                raise ScoreDocError("That pitch is already part of the chord")
            new_note["onset_q"] = qround(ev_onset)
            new_note["dur_q"] = qround(ev_dur)
            voice["notes"] = notes + [new_note]
            return
    voice["notes"] = _overwrite_voice(notes, onset, dur, [new_note], allocator)


def _lane_entries(part: dict[str, Any], staff: int, voice_num: int, pitch: int) -> list[tuple[float, float, dict[str, Any]]]:
    """All notes of one pitch in one voice lane with absolute score positions."""
    starts: list[float] = []
    cursor = 0.0
    for measure in part["measures"]:
        starts.append(cursor)
        cursor += float(measure["length_q"])
    entries: list[tuple[float, float, dict[str, Any]]] = []
    for m_idx, measure in enumerate(part["measures"]):
        base = starts[m_idx]
        for voice in measure["voices"]:
            if int(voice["staff"]) != staff or int(voice["voice"]) != voice_num:
                continue
            for note in voice["notes"]:
                if note.get("rest") or int(note.get("pitch", -1)) != pitch:
                    continue
                onset = base + float(note["onset_q"])
                entries.append((onset, onset + float(note["dur_q"]), note))
    entries.sort(key=lambda item: item[0])
    return entries


def _clear_tie_counterparts(part: dict[str, Any], voice: dict[str, Any], target: dict[str, Any], abs_onset: float) -> None:
    """Clear the other side of a tie when its partner note is deleted."""
    tie = target.get("tie")
    if tie not in ("start", "stop", "continue"):
        return
    abs_end = abs_onset + float(target["dur_q"])
    lane = _lane_entries(part, int(voice["staff"]), int(voice["voice"]), int(target["pitch"]))
    for onset, end, other in lane:
        if other is target:
            continue
        if tie in ("stop", "continue") and abs(end - abs_onset) <= 1e-4 and other.get("tie") in ("start", "continue"):
            other["tie"] = "start" if other.get("tie") == "continue" else None
        if tie in ("start", "continue") and abs(onset - abs_end) <= 1e-4 and other.get("tie") in ("stop", "continue"):
            other["tie"] = "stop" if other.get("tie") == "continue" else None


def _op_delete_note(doc: dict[str, Any], op: dict[str, Any]) -> None:
    part, m_idx, v_idx, _n_idx = _find_note(doc, op.get("note_id"))
    voice = part["measures"][m_idx]["voices"][v_idx]
    target = next(n for n in voice["notes"] if n["id"] == op.get("note_id"))
    if target.get("rest"):
        raise ScoreDocError("Rests are removed by writing notes over them, not deleted directly")
    measure_start = sum(float(m["length_q"]) for m in part["measures"][:m_idx])
    _clear_tie_counterparts(part, voice, target, measure_start + float(target["onset_q"]))
    peers = [
        n for n in voice["notes"]
        if not n.get("rest")
        and abs(float(n["onset_q"]) - float(target["onset_q"])) <= EPS
        and abs(float(n["dur_q"]) - float(target["dur_q"])) <= EPS
    ]
    if len(peers) > 1:
        voice["notes"] = [n for n in voice["notes"] if n is not target]
    else:
        drop = {
            id(n) for n in voice["notes"]
            if abs(float(n["onset_q"]) - float(target["onset_q"])) <= EPS
            and abs(float(n["dur_q"]) - float(target["dur_q"])) <= EPS
            and not n.get("rest")
        }
        voice["notes"] = [n for n in voice["notes"] if id(n) not in drop]


def _op_set_duration(doc: dict[str, Any], op: dict[str, Any]) -> None:
    part, m_idx, v_idx, _n_idx = _find_note(doc, op.get("note_id"))
    measure = part["measures"][m_idx]
    voice = measure["voices"][v_idx]
    note = next(n for n in voice["notes"] if n["id"] == op.get("note_id"))
    onset = float(note["onset_q"])
    old_dur = float(note["dur_q"])
    new_dur = qround(_as_float(op.get("dur_q"), old_dur))
    if new_dur <= EPS:
        raise ScoreDocError("Duration must be positive")
    if abs(new_dur - old_dur) <= EPS:
        return
    if onset + new_dur > float(measure["length_q"]) + 1e-4:
        raise ScoreDocError(f"Duration {new_dur:g} would extend past the end of measure {m_idx + 1}")
    try:
        infer_duration_notation(new_dur)
    except ScoreDocError as exc:
        raise ScoreDocError(f"Unsupported duration {new_dur:g}: choose a standard, dotted or triplet value") from exc
    event = [
        n for n in voice["notes"]
        if abs(float(n["onset_q"]) - onset) <= EPS and abs(float(n["dur_q"]) - old_dur) <= EPS
    ]
    event_ids = {id(n) for n in event}
    allocator = IdAllocator(collect_ids(doc))
    remaining = [n for n in voice["notes"] if id(n) not in event_ids]
    new_event: list[dict[str, Any]] = []
    for n in event:
        clone = dict(n)
        clone["dur_q"] = new_dur
        clone["edited"] = True
        new_event.append(clone)
    voice["notes"] = _overwrite_voice(remaining, onset, new_dur, new_event, allocator)


_ALTER_BY_ACCIDENTAL = {"sharp": 1, "flat": -1, "natural": 0, "double-sharp": 2, "double-flat": -2}


def _op_set_note(doc: dict[str, Any], op: dict[str, Any]) -> None:
    note_id = op.get("note_id")
    patch = op.get("patch")
    if not isinstance(patch, dict):
        raise ScoreDocError("'patch' must be an object")
    if "dur_q" in patch:
        _op_set_duration(doc, {"note_id": note_id, "dur_q": patch["dur_q"]})
        doc_local = doc
    else:
        doc_local = doc
    part, m_idx, _v_idx, _n_idx = _find_note(doc_local, note_id)
    measure = part["measures"][m_idx]
    voice = None
    target = None
    for v in measure["voices"]:
        for n in v["notes"]:
            if n["id"] == note_id:
                voice = v
                target = n
                break
        if target is not None:
            break
    if target is None or voice is None:
        raise ScoreDocError(f"Note '{note_id}' was not found")
    if target.get("rest"):
        raise ScoreDocError("Rests cannot be edited as notes; add a note instead")
    key_name = str(measure.get("key") or doc.get("key") or "C major")

    new_pitch = int(target["pitch"])
    new_spelled = str(target["spelled"])
    changed = False
    if patch.get("spelled"):
        candidate = str(patch["spelled"]).strip()
        candidate_midi = spelled_to_parts(candidate)[3]
        if patch.get("pitch") is not None and int(patch["pitch"]) != candidate_midi:
            raise ScoreDocError(f"Spelled pitch '{candidate}' does not match MIDI pitch {patch['pitch']}")
        new_spelled, new_pitch = candidate, candidate_midi
        changed = True
    elif patch.get("pitch") is not None:
        candidate_pitch = patch["pitch"]
        if not isinstance(candidate_pitch, int) or isinstance(candidate_pitch, bool) or not 0 <= candidate_pitch <= 127:
            raise ScoreDocError("pitch must be an integer between 0 and 127")
        if candidate_pitch != new_pitch:
            new_pitch = candidate_pitch
            new_spelled = spell_midi(candidate_pitch, key_name)
            target["accidental"] = None
            changed = True
    if "accidental" in patch:
        accidental = patch["accidental"]
        if accidental is not None and accidental not in ACCIDENTALS:
            raise ScoreDocError(f"Unsupported accidental '{accidental}'")
        if accidental is None:
            if target.get("accidental") is not None:
                target["accidental"] = None
                changed = True
        else:
            step, _alter, octave, _midi = spelled_to_parts(new_spelled)
            candidate_spelled = spelled_from_parts(step, _ALTER_BY_ACCIDENTAL[accidental], octave)
            candidate_midi = spelled_to_parts(candidate_spelled)[3]
            if not 0 <= candidate_midi <= 127:
                raise ScoreDocError("Accidental would move the note outside MIDI range 0-127")
            new_spelled, new_pitch = candidate_spelled, candidate_midi
            target["accidental"] = accidental
            changed = True
    if new_pitch != target["pitch"] or new_spelled != target["spelled"]:
        changed = True
    target["pitch"] = new_pitch
    target["spelled"] = new_spelled

    if "articulations" in patch:
        target["articulations"] = _clean_arts(patch["articulations"])
        changed = True
    if "tie" in patch:
        tie = patch["tie"]
        if tie is not None and tie not in TIES:
            raise ScoreDocError(f"Unsupported tie '{tie}'")
        target["tie"] = tie
        changed = True
    if "lyric" in patch:
        target["lyric"] = str(patch["lyric"] or "")[:120]
        changed = True
    if "velocity" in patch:
        velocity = patch["velocity"]
        if velocity is None:
            target["velocity"] = None
        elif isinstance(velocity, (int, float)) and not isinstance(velocity, bool) and 1 <= int(velocity) <= 127:
            target["velocity"] = int(velocity)
        else:
            raise ScoreDocError("velocity must be null or an integer between 1 and 127")
        changed = True
    if changed:
        target["edited"] = True


def _event_peers(voice: dict[str, Any], target: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        n for n in voice["notes"]
        if not n.get("rest")
        and abs(float(n["onset_q"]) - float(target["onset_q"])) <= EPS
        and abs(float(n["dur_q"]) - float(target["dur_q"])) <= EPS
    ]


def _op_toggle_articulation(doc: dict[str, Any], op: dict[str, Any]) -> None:
    art = op.get("articulation")
    if art not in ARTICULATIONS:
        raise ScoreDocError(f"Unknown articulation '{art}'")
    part, m_idx, v_idx, _n_idx = _find_note(doc, op.get("note_id"))
    voice = part["measures"][m_idx]["voices"][v_idx]
    target = next(n for n in voice["notes"] if n["id"] == op.get("note_id"))
    if target.get("rest"):
        raise ScoreDocError("Rests cannot have articulations")
    peers = _event_peers(voice, target)
    has = all(art in (n.get("articulations") or []) for n in peers)
    for peer in peers:
        arts = [a for a in (peer.get("articulations") or []) if a != art]
        if not has:
            arts.append(art)
        peer["articulations"] = arts
        peer["edited"] = True


def _op_set_chord(doc: dict[str, Any], op: dict[str, Any]) -> None:
    """Replace the chord at the selected note's slot with a new set of pitches."""
    part, m_idx, v_idx, _n_idx = _find_note(doc, op.get("note_id"))
    measure = part["measures"][m_idx]
    voice = measure["voices"][v_idx]
    target = next(n for n in voice["notes"] if n["id"] == op.get("note_id"))
    if target.get("rest"):
        raise ScoreDocError("Rests cannot be turned into chords directly")
    raw_pitches = op.get("pitches")
    if not isinstance(raw_pitches, list) or not raw_pitches:
        raise ScoreDocError("'pitches' must be a non-empty list of MIDI pitches")
    pitches: list[int] = []
    for p in raw_pitches:
        if not isinstance(p, int) or isinstance(p, bool) or not 0 <= p <= 127:
            raise ScoreDocError("Chord pitches must be integers between 0 and 127")
        if p in pitches:
            raise ScoreDocError("Chord pitches must be unique")
        pitches.append(p)
    pitches.sort()
    key_name = str(measure.get("key") or doc.get("key") or "C major")
    onset = float(target["onset_q"])
    dur = float(target["dur_q"])
    event = [
        n for n in voice["notes"]
        if abs(float(n["onset_q"]) - onset) <= EPS and abs(float(n["dur_q"]) - dur) <= EPS
    ]
    event_ids = {id(n) for n in event}
    allocator = IdAllocator(collect_ids(doc))
    kept_ids = [n["id"] for n in sorted(event, key=lambda n: int(n.get("pitch") or 0)) if n.get("id")]
    new_notes: list[dict[str, Any]] = []
    for p_idx, pitch in enumerate(pitches):
        note_id = kept_ids[p_idx] if p_idx < len(kept_ids) else allocator.new("n")
        existing = next((n for n in event if n.get("id") == note_id), None)
        accidental = existing.get("accidental") if existing and int(existing.get("pitch", -1)) == pitch else None
        spelled = str(existing["spelled"]) if existing and int(existing.get("pitch", -1)) == pitch else spell_midi(pitch, key_name)
        new_notes.append({
            "id": note_id, "rest": False, "onset_q": qround(onset), "dur_q": qround(dur),
            "pitch": pitch, "spelled": spelled, "accidental": accidental, "tie": None,
            "articulations": list(target.get("articulations") or []) if p_idx == 0 else [],
            "lyric": str(target.get("lyric") or "") if p_idx == 0 else "",
            "velocity": None, "source": "user", "source_event_id": None, "edited": True,
        })
    remaining = [n for n in voice["notes"] if id(n) not in event_ids]
    voice["notes"] = remaining + new_notes


# ---------------------------------------------------------------------------
# Marks: dynamics, directions, chord symbols, slurs
# ---------------------------------------------------------------------------

def _op_add_dynamic(doc: dict[str, Any], op: dict[str, Any]) -> None:
    part = _part_by_id(doc, op.get("part"))
    m_idx = _measure_index(part, op.get("measure", 1))
    measure = part["measures"][m_idx]
    mark = str(op.get("mark") or "")
    if mark not in DYNAMICS:
        raise ScoreDocError(f"Unknown dynamic '{mark}'. Use one of: {', '.join(DYNAMICS)}")
    staff = _as_int(op.get("staff", 0), "staff")
    if not 0 <= staff < len(part["staves"]):
        raise ScoreDocError("Dynamic staff is out of range")
    beat = qround(max(0.0, min(float(measure["length_q"]) - 0.001, _as_float(op.get("beat"), 0.0))))
    allocator = IdAllocator(collect_ids(doc))
    dyns = [
        d for d in measure.get("dynamics", [])
        if not (abs(float(d["beat"]) - beat) <= EPS and int(d.get("staff", 0)) == staff)
    ]
    dyns.append({"id": allocator.new("dy"), "beat": beat, "mark": mark, "staff": staff})
    dyns.sort(key=lambda d: (float(d["beat"]), int(d.get("staff", 0))))
    measure["dynamics"] = dyns


def _op_add_direction(doc: dict[str, Any], op: dict[str, Any]) -> None:
    part = _part_by_id(doc, op.get("part"))
    m_idx = _measure_index(part, op.get("measure", 1))
    measure = part["measures"][m_idx]
    text = str(op.get("text") or "").strip()
    if not text:
        raise ScoreDocError("Direction text cannot be empty")
    style = "rehearsal" if op.get("style") == "rehearsal" else "words"
    staff = _as_int(op.get("staff", 0), "staff")
    if not 0 <= staff < len(part["staves"]):
        raise ScoreDocError("Direction staff is out of range")
    beat = qround(max(0.0, min(float(measure["length_q"]) - 0.001, _as_float(op.get("beat"), 0.0))))
    allocator = IdAllocator(collect_ids(doc))
    directions = list(measure.get("directions", []))
    directions.append({"id": allocator.new("tx"), "beat": beat, "text": text[:120], "style": style, "staff": staff})
    directions.sort(key=lambda d: float(d["beat"]))
    measure["directions"] = directions


def _op_set_chord_symbol(doc: dict[str, Any], op: dict[str, Any]) -> None:
    part = _part_by_id(doc, op.get("part"))
    m_idx = _measure_index(part, op.get("measure", 1))
    measure = part["measures"][m_idx]
    beat = qround(max(0.0, min(float(measure["length_q"]) - 0.001, _as_float(op.get("beat"), 0.0))))
    symbol = str(op.get("symbol") or "").strip()
    existing = [c for c in measure.get("chords", []) if abs(float(c["beat"]) - beat) <= EPS]
    kept = [c for c in measure.get("chords", []) if abs(float(c["beat"]) - beat) > EPS]
    if not symbol:
        if not existing:
            raise ScoreDocError("There is no chord symbol at that beat to remove")
        measure["chords"] = kept
        return
    if parse_chord_symbol(symbol) is None:
        raise ScoreDocError(f"Unsupported chord symbol '{symbol}'. Examples: C, Am, F#m7b5, Bb, G7, Dsus4")
    allocator = IdAllocator(collect_ids(doc))
    chord_id = existing[0]["id"] if existing else allocator.new("ch")
    kept.append({"id": chord_id, "beat": beat, "symbol": symbol[:24]})
    kept.sort(key=lambda c: float(c["beat"]))
    measure["chords"] = kept


def _op_remove_mark(doc: dict[str, Any], op: dict[str, Any]) -> None:
    mark_id = str(op.get("id") or "")
    if not mark_id:
        raise ScoreDocError("id is required")
    for part in doc["parts"]:
        for measure in part["measures"]:
            for key in ("chords", "dynamics", "directions"):
                items = measure.get(key) or []
                kept = [item for item in items if item.get("id") != mark_id]
                if len(kept) != len(items):
                    measure[key] = kept
                    return
    raise ScoreDocError(f"Mark '{mark_id}' was not found")


def _op_add_slur(doc: dict[str, Any], op: dict[str, Any]) -> None:
    part = _part_by_id(doc, op.get("part"))
    start_id = str(op.get("from") or "")
    end_id = str(op.get("to") or "")
    if not start_id or not end_id:
        raise ScoreDocError("A slur needs 'from' and 'to' note ids")
    if start_id == end_id:
        raise ScoreDocError("A slur cannot connect a note to itself")
    pitched: set[str] = set()
    for measure in part["measures"]:
        for voice in measure["voices"]:
            for note in voice["notes"]:
                if not note.get("rest"):
                    pitched.add(str(note["id"]))
    if start_id not in pitched or end_id not in pitched:
        raise ScoreDocError("Slur endpoints must be pitched notes in the same part")
    if any(
        s.get("part") == part["id"] and {s.get("from"), s.get("to")} == {start_id, end_id}
        for s in doc.get("slurs", [])
    ):
        raise ScoreDocError("A slur already connects those notes")
    allocator = IdAllocator(collect_ids(doc))
    doc["slurs"].append({"id": allocator.new("sl"), "part": part["id"], "from": start_id, "to": end_id})


def _op_remove_slur(doc: dict[str, Any], op: dict[str, Any]) -> None:
    slur_id = str(op.get("id") or "")
    slurs = doc.get("slurs", [])
    kept = [s for s in slurs if s.get("id") != slur_id]
    if len(kept) == len(slurs):
        raise ScoreDocError(f"Slur '{slur_id}' was not found")
    doc["slurs"] = kept


# ---------------------------------------------------------------------------
# Score-level operations
# ---------------------------------------------------------------------------

def _op_set_repeat(doc: dict[str, Any], op: dict[str, Any]) -> None:
    idx = _measure_index(doc["parts"][0], op.get("measure", 1))
    first = doc["parts"][0]["measures"][idx]
    repeat_start = bool(op.get("repeat_start", first.get("repeat_start", False)))
    repeat_end_raw = op.get("repeat_end", first.get("repeat_end", 0))
    repeat_end = _as_int(repeat_end_raw, "repeat_end")
    if not 0 <= repeat_end <= 16:
        raise ScoreDocError("repeat_end must be between 0 and 16 (total plays; 0 or 1 means no repeat)")
    if repeat_end == 1:
        repeat_end = 0
    for part in doc["parts"]:
        measure = part["measures"][idx]
        measure["repeat_start"] = repeat_start
        measure["repeat_end"] = repeat_end


def _op_set_tempo(doc: dict[str, Any], op: dict[str, Any]) -> None:
    bpm = _as_float(op.get("bpm"), 0.0)
    if not 20.0 <= bpm <= 400.0:
        raise ScoreDocError("Tempo must be between 20 and 400 BPM")
    bpm = round(bpm, 2)
    measure_raw = op.get("measure")
    beat = qround(max(0.0, _as_float(op.get("beat"), 0.0)))
    if measure_raw is None or (_as_int(measure_raw, "measure") == 1 and beat <= EPS):
        doc["tempo"] = bpm
        for part in doc["parts"]:
            first = part["measures"][0]
            first["tempo_changes"] = [c for c in first.get("tempo_changes", []) if float(c.get("beat", 0.0)) > EPS]
        return
    idx = _measure_index(doc["parts"][0], measure_raw)
    for part in doc["parts"]:
        measure = part["measures"][idx]
        if beat >= float(measure["length_q"]) - EPS:
            raise ScoreDocError(f"Tempo change beat {beat:g} is outside measure {idx + 1}")
        changes = [c for c in measure.get("tempo_changes", []) if abs(float(c.get("beat", 0.0)) - beat) > EPS]
        changes.append({"beat": beat, "bpm": bpm})
        changes.sort(key=lambda c: float(c.get("beat", 0.0)))
        measure["tempo_changes"] = changes


def _op_remove_tempo(doc: dict[str, Any], op: dict[str, Any]) -> None:
    """Remove the tempo change at an exact beat of a measure."""
    idx = _measure_index(doc["parts"][0], op.get("measure", 1))
    beat = qround(max(0.0, _as_float(op.get("beat"), 0.0)))
    removed = False
    for part in doc["parts"]:
        measure = part["measures"][idx]
        changes = measure.get("tempo_changes", [])
        kept = [c for c in changes if abs(float(c.get("beat", 0.0)) - beat) > EPS]
        if len(kept) != len(changes):
            removed = True
        measure["tempo_changes"] = kept
    if not removed:
        raise ScoreDocError(f"No tempo change at beat {beat:g} in measure {idx + 1}")


def _op_set_key(doc: dict[str, Any], op: dict[str, Any]) -> None:
    key_raw = str(op.get("key") or "").strip()
    if not key_raw:
        raise ScoreDocError("key is required, for example 'G major' or 'D minor'")
    try:
        key_name = _theory.normalize_key_text(key_raw)
        key_fifths(key_name)
    except (ScoreDocError, _theory.TheoryError) as exc:
        raise ScoreDocError(f"Unsupported key '{key_raw}' (choose one of the 30 standard major/minor keys)") from exc
    idx = _measure_index(doc["parts"][0], op.get("measure", 1))
    # op key is the concert key; transposing parts get their written key signature
    # (e.g. concert C major -> written D major for a Bb clarinet).
    for part in doc["parts"]:
        t_part = part_transposition(part)
        written_key = _theory.written_key_for_concert(key_name, t_part)
        w_fifths = key_fifths(written_key)
        for measure in part["measures"][idx:]:
            measure["key"] = written_key
            measure["fifths"] = w_fifths
            for voice in measure["voices"]:
                for note in voice["notes"]:
                    if note.get("rest"):
                        continue
                    if note.get("accidental") is None:
                        note["spelled"] = spell_midi(int(note["pitch"]), written_key)
    if idx == 0:
        doc["key"] = key_name


def _op_set_time_signature(doc: dict[str, Any], op: dict[str, Any]) -> None:
    meter = normalize_meter(str(op.get("meter") or ""))
    idx = _measure_index(doc["parts"][0], op.get("measure", 1))
    new_length = qround(meter_quarters(meter))
    allocator = IdAllocator(collect_ids(doc))
    for part in doc["parts"]:
        for m_idx in range(idx, len(part["measures"])):
            measure = part["measures"][m_idx]
            length = new_length
            if m_idx == 0 and measure.get("pickup"):
                length = qround(min(float(measure["length_q"]), new_length))
            measure["meter"] = meter
            measure["length_q"] = length
            for voice in measure["voices"]:
                voice["notes"] = normalize_voice_notes(
                    voice["notes"], length, allocator=allocator,
                    staff=int(voice["staff"]), voice=int(voice["voice"]),
                    meter=meter, pickup=bool(measure.get("pickup")),
                )
    if idx == 0:
        doc["time_signature"] = meter


def _op_add_measures(doc: dict[str, Any], op: dict[str, Any]) -> None:
    count = _as_int(op.get("count", 1), "count")
    if not 1 <= count <= 64:
        raise ScoreDocError("count must be between 1 and 64")
    first_measures = doc["parts"][0]["measures"]
    total = len(first_measures)
    after_raw = op.get("after")
    after = total if after_raw is None else _as_int(after_raw, "after")
    if not 0 <= after <= total:
        raise ScoreDocError(f"after must be between 0 and {total}")
    template_idx = max(0, after - 1)
    for part in doc["parts"]:
        reference = part["measures"][template_idx] if part["measures"] else first_measures[template_idx]
        new_measures = []
        for _ in range(count):
            meter = str(reference.get("meter") or "4/4")
            new_measures.append({
                "number": 1, "length_q": qround(meter_quarters(meter)), "pickup": False,
                "meter": meter, "key": reference.get("key"), "fifths": reference.get("fifths"),
                "clef_changes": [], "tempo_changes": [], "repeat_start": False, "repeat_end": 0,
                "chords": [], "dynamics": [], "directions": [], "voices": [],
            })
        part["measures"][after:after] = new_measures


def _op_delete_measure(doc: dict[str, Any], op: dict[str, Any]) -> None:
    total = len(doc["parts"][0]["measures"])
    if total <= 1:
        raise ScoreDocError("A score needs at least one measure")
    idx = _measure_index(doc["parts"][0], op.get("measure", 1))
    for part in doc["parts"]:
        del part["measures"][idx]


def _op_set_metadata(doc: dict[str, Any], op: dict[str, Any]) -> None:
    for key in ("title", "subtitle", "composer", "lyricist"):
        if key in op:
            doc[key] = str(op[key] or "").strip()[:200]


def _op_set_engraving_style(doc: dict[str, Any], op: dict[str, Any]) -> None:
    """Change the page/engraving template without touching musical content."""
    patch = op.get("style")
    if patch is None:
        patch = {key: value for key, value in op.items() if key != "op"}
    if not isinstance(patch, dict) or not patch:
        raise ScoreDocError("'style' must be a non-empty object")
    preset = str(patch.get("preset") or "").strip().lower()
    if preset:
        # A preset replaces the layout values; any other supplied keys override it.
        current = normalize_engraving_style({"preset": preset})
        for key, value in patch.items():
            if key != "preset":
                current[key] = value
    else:
        current = normalize_engraving_style(doc.get("engraving_style"))
        current.update(patch)
    doc["engraving_style"] = normalize_engraving_style(current)


def _shift_part_written_pitches(part: dict[str, Any], shift: int) -> None:
    """Shift written pitches and written keys so sounding pitch stays unchanged."""
    if shift == 0:
        return
    for measure in part["measures"]:
        wk = str(measure.get("key") or "C major")
        try:
            new_wk = _theory.transpose_key_name(wk, shift)
        except _theory.TheoryError:
            new_wk = wk
        measure["key"] = new_wk
        measure["fifths"] = key_fifths(new_wk)
        for voice in measure["voices"]:
            for note in voice["notes"]:
                if note.get("rest"):
                    continue
                new_p = int(note["pitch"]) + shift
                if not 0 <= new_p <= 127:
                    raise ScoreDocError("Instrument transposition change would move a note outside MIDI range 0-127")
                old_sp = str(note.get("spelled") or "")
                tsp = _theory.transpose_spelled_interval(old_sp, shift) if old_sp else None
                note["pitch"] = new_p
                note["spelled"] = tsp or spell_midi(new_p, new_wk)
                note["accidental"] = None


def _op_set_part(doc: dict[str, Any], op: dict[str, Any]) -> None:
    part = _part_by_id(doc, op.get("part"))
    patch = op.get("patch")
    if not isinstance(patch, dict):
        raise ScoreDocError("'patch' must be an object")
    t_old = part_transposition(part)
    t_new = t_old
    if "instrument" in patch:
        instrument = str(patch["instrument"])
        if instrument not in INSTRUMENTS:
            raise ScoreDocError(f"Unknown instrument '{instrument}'")
        part["instrument"] = instrument
        if "program" not in patch:
            part["program"] = int(INSTRUMENTS[instrument]["program"])
        if "transpose" not in patch:
            t_new = int(INSTRUMENTS[instrument].get("transpose", 0))
    if "transpose" in patch:
        value = _as_int(patch["transpose"], "transpose")
        if not -TRANSPOSE_LIMIT <= value <= TRANSPOSE_LIMIT:
            raise ScoreDocError(f"transpose must be in [-{TRANSPOSE_LIMIT}, {TRANSPOSE_LIMIT}]")
        t_new = value
    part["transpose"] = t_new
    # Preserve sounding pitch when an instrument/transposition offset changes:
    # written pitch shifts by (t_old - t_new) so written + t_new == old_sounding.
    _shift_part_written_pitches(part, t_old - t_new)
    if "program" in patch:
        program = _as_int(patch["program"], "program")
        if not 0 <= program <= 127:
            raise ScoreDocError("program must be between 0 and 127")
        part["program"] = program
    if "name" in patch:
        name = str(patch["name"] or "").strip()
        if not name:
            raise ScoreDocError("Part name cannot be empty")
        part["name"] = name[:80]
    if "abbreviation" in patch:
        part["abbreviation"] = str(patch["abbreviation"] or "").strip()[:24]
    if "volume" in patch:
        volume = _as_float(patch["volume"], -1.0)
        if not 0.0 <= volume <= 2.0:
            raise ScoreDocError("volume must be between 0 and 2")
        part["volume"] = round(volume, 3)
    if "pan" in patch:
        pan = _as_float(patch["pan"], 9.0)
        if not -1.0 <= pan <= 1.0:
            raise ScoreDocError("pan must be between -1 and 1")
        part["pan"] = round(pan, 3)
    if "muted" in patch:
        part["muted"] = bool(patch["muted"])


def _op_set_staff_clef(doc: dict[str, Any], op: dict[str, Any]) -> None:
    part = _part_by_id(doc, op.get("part"))
    staff = _as_int(op.get("staff", 0), "staff")
    if not 0 <= staff < len(part["staves"]):
        raise ScoreDocError("Staff index is out of range")
    clef = str(op.get("clef") or "")
    if clef not in CLEFS:
        raise ScoreDocError(f"Unknown clef '{clef}'. Use one of: {', '.join(CLEFS)}")
    part["staves"][staff]["clef"] = clef


def _op_add_part(doc: dict[str, Any], op: dict[str, Any]) -> None:
    instrument = str(op.get("instrument") or "piano")
    if instrument not in INSTRUMENTS:
        raise ScoreDocError(f"Unknown instrument '{instrument}'")
    meta = INSTRUMENTS[instrument]
    used_ids = {p["id"] for p in doc["parts"]}
    n = len(doc["parts"]) + 1
    while f"P{n}" in used_ids:
        n += 1
    part_id = f"P{n}"
    staves_in = op.get("staves")
    staves: list[dict[str, Any]] = []
    if isinstance(staves_in, list) and staves_in:
        for s_idx, item in enumerate(staves_in[:4]):
            if isinstance(item, dict):
                clef = str(item.get("clef") or meta["default_clef"])
                staves.append({
                    "id": str(item.get("id") or f"S{s_idx + 1}"), "name": str(item.get("name") or "")[:60],
                    "clef": clef if clef in CLEFS else meta["default_clef"], "line": None,
                })
            elif isinstance(item, str) and item in CLEFS:
                staves.append({"id": f"S{s_idx + 1}", "name": "", "clef": item, "line": None})
    if not staves:
        if instrument == "piano":
            staves = [
                {"id": "RH", "name": "", "clef": "treble", "line": None},
                {"id": "LH", "name": "", "clef": "bass", "line": None},
            ]
        else:
            staves = [{"id": "S1", "name": "", "clef": meta["default_clef"], "line": None}]
    first_part = doc["parts"][0]
    t_new_part = int(meta.get("transpose", 0))
    if isinstance(op.get("transpose"), int) and not isinstance(op.get("transpose"), bool):
        t_new_part = max(-TRANSPOSE_LIMIT, min(TRANSPOSE_LIMIT, int(op["transpose"])))
    measures: list[dict[str, Any]] = []
    for m_idx, ref in enumerate(first_part["measures"]):
        ref_wk = str(ref.get("key") or "C major")
        concert_k = _theory.concert_key_for_written(ref_wk, part_transposition(first_part))
        written_k = _theory.written_key_for_concert(concert_k, t_new_part)
        measures.append({
            "number": m_idx + 1, "length_q": ref["length_q"], "pickup": bool(ref.get("pickup", False)),
            "meter": ref.get("meter"), "key": written_k, "fifths": key_fifths(written_k),
            "clef_changes": [], "tempo_changes": [], "repeat_start": False, "repeat_end": 0,
            "chords": [], "dynamics": [], "directions": [], "voices": [],
        })
    new_part = {
        "id": part_id,
        "name": str(op.get("name") or meta["name"])[:80],
        "abbreviation": str(op.get("abbreviation") or "")[:24],
        "instrument": instrument,
        "program": int(op["program"]) if isinstance(op.get("program"), int) and not isinstance(op.get("program"), bool) else int(meta["program"]),
        "volume": 0.85, "pan": 0.0, "muted": False,
        "staves": staves, "measures": measures,
    }
    if t_new_part or isinstance(op.get("transpose"), int):
        new_part["transpose"] = t_new_part
    doc["parts"].append(new_part)


def _op_remove_part(doc: dict[str, Any], op: dict[str, Any]) -> None:
    part = _part_by_id(doc, op.get("part"))
    if len(doc["parts"]) <= 1:
        raise ScoreDocError("A score needs at least one part")
    doc["parts"] = [p for p in doc["parts"] if p["id"] != part["id"]]
    doc["slurs"] = [s for s in doc.get("slurs", []) if s.get("part") != part["id"]]


def _op_transpose(doc: dict[str, Any], op: dict[str, Any]) -> None:
    semitones = _as_int(op.get("semitones", 0), "semitones")
    if semitones == 0:
        return
    if not -24 <= semitones <= 24:
        raise ScoreDocError("semitones must be between -24 and 24")
    parts = [_part_by_id(doc, op.get("part"))] if op.get("part") else doc["parts"]
    for part in parts:
        for measure in part["measures"]:
            old_key = str(measure.get("key") or doc.get("key") or "C major")
            try:
                new_key = _theory.transpose_key_name(old_key, semitones)
            except _theory.TheoryError:
                new_key = old_key
            measure["key"] = new_key
            measure["fifths"] = key_fifths(new_key)
            # Tied chains must keep identical written spelling: cache per (old_spelled, pitch)
            # transposed interval result so start/stop segments spell identically.
            for voice in measure["voices"]:
                for note in voice["notes"]:
                    if note.get("rest"):
                        continue
                    old_pitch = int(note["pitch"])
                    new_pitch = old_pitch + semitones
                    if not 0 <= new_pitch <= 127:
                        raise ScoreDocError("Transposition would move a note outside MIDI range 0-127")
                    old_sp = str(note.get("spelled") or "")
                    tsp = _theory.transpose_spelled_interval(old_sp, semitones) if old_sp else None
                    new_sp = tsp or spell_midi(new_pitch, new_key)
                    # Ensure exact MIDI after qround/spelling conversion:
                    try:
                        if spelled_to_parts(new_sp)[3] != new_pitch:
                            new_sp = spell_midi(new_pitch, new_key)
                    except ScoreDocError:
                        new_sp = spell_midi(new_pitch, new_key)
                    note["pitch"] = new_pitch
                    note["spelled"] = new_sp
                    note["accidental"] = None
                    note["edited"] = True
            for chord in measure.get("chords") or []:
                sym = str(chord.get("symbol") or "")
                chord["symbol"] = _theory.transpose_chord_symbol(sym, semitones)
    # Keep tied chains consistent across measure boundaries too: consecutive tied
    # pieces of the same pitch lane share identical written spelling.
    for part in parts:
        for m_idx in range(len(part["measures"]) - 1):
            m_a, m_b = part["measures"][m_idx], part["measures"][m_idx + 1]
            by_pitch_a: dict[tuple[int, int], list[dict[str, Any]]] = {}
            for v in m_a["voices"]:
                for n in v["notes"]:
                    if not n.get("rest") and n.get("tie") in ("start", "continue"):
                        by_pitch_a.setdefault((int(v["staff"]), int(n["pitch"])), []).append(n)
            for v in m_b["voices"]:
                for n in v["notes"]:
                    if n.get("rest") or n.get("tie") not in ("stop", "continue"):
                        continue
                    k = (int(v["staff"]), int(n["pitch"]))
                    if k in by_pitch_a and abs(float(n["onset_q"])) <= EPS:
                        # Only join when it is the continuation at bar start.
                        prev_candidates = [c for c in by_pitch_a[k] if abs((float(c["onset_q"]) + float(c["dur_q"])) - float(m_a["length_q"])) <= EPS]
                        if prev_candidates:
                            n["spelled"] = prev_candidates[-1]["spelled"]


# ---------------------------------------------------------------------------
# Operation dispatch
# ---------------------------------------------------------------------------

_OPS: dict[str, Any] = {
    "add_note": _op_add_note,
    "delete_note": _op_delete_note,
    "set_duration": _op_set_duration,
    "set_note": _op_set_note,
    "set_pitch": lambda doc, op: _op_set_note(doc, {"note_id": op.get("note_id"), "patch": {"pitch": op.get("pitch"), "spelled": op.get("spelled")}}),
    "set_accidental": lambda doc, op: _op_set_note(doc, {"note_id": op.get("note_id"), "patch": {"accidental": op.get("accidental")}}),
    "toggle_articulation": _op_toggle_articulation,
    "set_chord": _op_set_chord,
    "add_dynamic": _op_add_dynamic,
    "add_direction": _op_add_direction,
    "set_chord_symbol": _op_set_chord_symbol,
    "remove_mark": _op_remove_mark,
    "add_slur": _op_add_slur,
    "remove_slur": _op_remove_slur,
    "set_repeat": _op_set_repeat,
    "set_tempo": _op_set_tempo,
    "remove_tempo": _op_remove_tempo,
    "set_key": _op_set_key,
    "set_time_signature": _op_set_time_signature,
    "add_measures": _op_add_measures,
    "delete_measure": _op_delete_measure,
    "set_metadata": _op_set_metadata,
    "set_engraving_style": _op_set_engraving_style,
    "set_part": _op_set_part,
    "set_staff_clef": _op_set_staff_clef,
    "add_part": _op_add_part,
    "remove_part": _op_remove_part,
    "transpose": _op_transpose,
}


def apply_op(doc: dict[str, Any], op: dict[str, Any]) -> dict[str, Any]:
    """Apply one operation and return a new normalized, validated document."""
    if not isinstance(op, dict):
        raise ScoreDocError("Each operation must be an object")
    kind = str(op.get("op") or "").strip()
    handler = _OPS.get(kind)
    if handler is None:
        raise ScoreDocError(f"Unknown score operation '{kind}'")
    work = normalize_score_doc(copy.deepcopy(doc))
    handler(work, op)
    clean = normalize_score_doc(work)
    validate_score_doc(clean)
    return clean


def apply_ops(doc: dict[str, Any], ops: list[dict[str, Any]]) -> dict[str, Any]:
    """Apply a batch of operations atomically (all or nothing)."""
    if not isinstance(ops, list):
        raise ScoreDocError("'ops' must be a list of operations")
    if len(ops) > 200:
        raise ScoreDocError("Too many operations in one request (limit 200)")
    current = normalize_score_doc(copy.deepcopy(doc))
    for index, op in enumerate(ops):
        try:
            current = apply_op(current, op)
        except ScoreDocError as exc:
            raise ScoreDocError(f"Operation #{index + 1} ({op.get('op') if isinstance(op, dict) else '?'}): {exc}") from exc
    return current


# ---------------------------------------------------------------------------
# Conversion from the detection / import score map
# ---------------------------------------------------------------------------

def _recover_fine_ties(notes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rejoin sub-tick fragments from older maps before rounding to Studio ticks.

    Only contiguous tied segments of the same source event in a single bar
    qualify. Keep the attack ID and let normalization restore metric ties.
    """
    chains = {}
    for i, n in enumerate(notes):
        if isinstance(n, dict) and n.get('source_event_id') and n.get('tie') and 'offset_in_measure_q' in n:
            key = tuple(str(n.get(k)) for k in ('source_event_id','measure','staff','voice','pitch','spelled'))
            chains.setdefault(key, []).append(i)
    recovered = list(notes)
    for indices in chains.values():
        if len(indices) < 2:
            continue
        chain = [notes[i] for i in indices]
        starts = [_as_float(n['offset_in_measure_q']) for n in chain]
        lengths = [_as_float(n.get('q_len')) for n in chain]
        if all(abs(qround(d) - d) < 1e-4 for d in lengths):
            continue
        if any(a['tie'] not in ('start', 'continue') or b['tie'] not in ('stop', 'continue')
               or abs(starts[i] + lengths[i] - starts[i+1]) > .0002
               for i, (a, b) in enumerate(zip(chain, chain[1:]))):
            continue
        incoming, outgoing = chain[0]['tie'] == 'continue', chain[-1]['tie'] == 'continue'
        role = {(True, True): 'continue', (True, False): 'stop', (False, True): 'start'}.get((incoming, outgoing))
        recovered[indices[0]] = {**chain[0], 'tie': role, 'q_len': starts[-1] + lengths[-1] - starts[0]}
        for i in indices[1:]:
            recovered[i] = None
    return [n for n in recovered if n is not None]


def _apply_measure_tempo_maps(
    part_measures: list[dict[str, Any]],
    measures_meta: list[dict[str, Any]],
    default_bpm: float,
) -> None:
    """Derive sparse local tempo changes from measured pulse/bar audio times.

    ``score_map`` measures carry audio-clock ``start_sec``, ``end_sec`` and
    ``pulse_times`` from the beat map. Turning those into standard
    ``tempo_changes`` entries makes ``build_timeline`` and ``score.mid`` play at
    the recording's actual tempo (including rubato and slight bar-to-bar tempo
    variation) instead of a single constant ``bpm`` anchored at t=0. Marks are
    only emitted at measure 1 beat 0 and where local tempo differs from the
    currently active tempo by more than 0.8% (or 0.6 BPM), so steady passages
    keep clean, sparse tempo markings.
    """
    active = float(default_bpm)
    for m_idx, pm in enumerate(part_measures):
        if m_idx >= len(measures_meta):
            break
        meta = measures_meta[m_idx]
        try:
            s_sec = float(meta.get("start_sec"))
            e_sec = float(meta.get("end_sec"))
        except (TypeError, ValueError):
            continue
        length_q = float(pm["length_q"])
        if not (math.isfinite(s_sec) and math.isfinite(e_sec)) or e_sec - s_sec <= 0.05 or length_q <= 0:
            continue
        meter = str(pm.get("meter") or "4/4")
        local_pulses = _theory.measure_pulses(meter, length_q, bool(pm.get("pickup", False)))
        segments: list[tuple[float, float, float]] = []  # (local_beat, dur_q, dur_sec)
        pulse_times = meta.get("pulse_times")
        if isinstance(pulse_times, list) and len(pulse_times) == len(local_pulses) and local_pulses:
            times: list[float] = []
            ok = True
            for t in pulse_times:
                try:
                    ft = float(t)
                except (TypeError, ValueError):
                    ok = False
                    break
                if not math.isfinite(ft) or (times and ft <= times[-1] + 1e-4):
                    ok = False
                    break
                times.append(ft)
            if ok and times[0] >= s_sec - 0.05 and times[-1] < e_sec + 1e-4:
                for k, off in enumerate(local_pulses):
                    if k + 1 < len(local_pulses):
                        dq = local_pulses[k + 1] - off
                        ds = times[k + 1] - times[k]
                    else:
                        dq = length_q - off
                        ds = e_sec - times[k]
                    if dq > 1e-4 and ds > 1e-4:
                        segments.append((float(off), float(dq), float(ds)))
        if not segments:
            segments = [(0.0, float(length_q), e_sec - s_sec)]

        changes: list[dict[str, Any]] = []
        for beat, dq, ds in segments:
            bpm = round(max(20.0, min(400.0, dq * 60.0 / ds)), 2)
            keep = (m_idx == 0 and beat == 0.0) or abs(bpm - active) > max(0.6, 0.008 * active)
            if keep:
                changes.append({"beat": round(beat, 4), "bpm": bpm})
                active = bpm
        pm["tempo_changes"] = changes


def doc_from_score_map(
    score_map: dict[str, Any] | None,
    *,
    source_kind: str = "detected",
    job_id: str | None = None,
    title: str | None = None,
) -> dict[str, Any]:
    """Build an editable score document from an existing ``score_map``.

    Detected written notes keep their ids, spellings, ties and
    ``source_event_id`` links, so the user edits the notation they already see
    rather than re-entering it.
    """
    sm = score_map if isinstance(score_map, dict) else {}
    settings = sm.get("settings") if isinstance(sm.get("settings"), dict) else {}
    meter0 = str(sm.get("meter") or settings.get("time_signature") or "4/4")
    try:
        meter0 = normalize_meter(meter0)
    except ScoreDocError:
        meter0 = "4/4"
    key0 = str(sm.get("key") or settings.get("key") or "C major")
    try:
        key_fifths(key0)
    except ScoreDocError:
        key0 = "C major"
    try:
        tempo = max(20.0, min(400.0, float(sm.get("bpm") or settings.get("tempo_bpm") or 96.0)))
    except Exception:  # noqa: BLE001
        tempo = 96.0

    measures_meta = [m for m in (sm.get("measures") or []) if isinstance(m, dict)]
    if not measures_meta:
        measures_meta = [{"number": 1, "length_q": meter_quarters(meter0), "meter": meter0, "is_pickup": False}]
    by_number: dict[int, int] = {}
    for i, meta in enumerate(measures_meta):
        try:
            number = int(meta.get("number") or i + 1)
        except Exception:  # noqa: BLE001
            number = i + 1
        by_number[number] = i

    labels = ["RH", "LH"]
    for wn in sm.get("written_notes") or []:
        if not isinstance(wn, dict):
            continue
        label = str(wn.get("staff") or "RH")
        if label not in labels:
            labels.append(label)
    staff_index = {label: i for i, label in enumerate(labels)}
    staves: list[dict[str, Any]] = [
        {"id": "RH", "name": "", "clef": "treble", "line": None},
        {"id": "LH", "name": "", "clef": "bass", "line": None},
    ]
    for label in labels[2:]:
        staves.append({"id": label, "name": "", "clef": "treble", "line": None})

    part_measures: list[dict[str, Any]] = []
    for i, meta in enumerate(measures_meta):
        meter = str(meta.get("meter") or meter0)
        try:
            length = float(meta.get("length_q") or meter_quarters(meter))
        except Exception:  # noqa: BLE001
            length = meter_quarters(meter)
        if length <= 0:
            length = meter_quarters(meter)
        m_key = str(meta.get("key") or key0)
        try:
            m_fifths = key_fifths(m_key)
        except ScoreDocError:
            m_key, m_fifths = key0, key_fifths(key0)
        part_measures.append({
            "number": i + 1, "length_q": qround(length), "pickup": bool(meta.get("is_pickup", False)),
            "meter": meter, "key": m_key, "fifths": m_fifths,
            "voices": [], "chords": [], "dynamics": [], "directions": [],
            "tempo_changes": [],
        })
    _apply_measure_tempo_maps(part_measures, measures_meta, tempo)

    allocator = IdAllocator()
    used_ids: set[str] = set()
    buckets: dict[tuple[int, int, int], list[dict[str, Any]]] = {}
    for wn in _recover_fine_ties(sm.get("written_notes") or []):
        if not isinstance(wn, dict):
            continue
        try:
            number = int(wn.get("measure", 1))
        except Exception:  # noqa: BLE001
            number = 1
        m_idx = by_number.get(number, 0)
        measure = part_measures[m_idx]
        length = float(measure["length_q"])
        onset_raw = wn.get("offset_in_measure_q")
        if onset_raw is None:
            onset_raw = _as_float(wn.get("q_on"), 0.0) - _as_float(measures_meta[m_idx].get("start_q"), 0.0)
        onset = qround(_as_float(onset_raw, 0.0))
        dur = qround(_as_float(wn.get("q_len"), 1.0))
        if onset < 0:
            onset = 0.0
        if onset >= length - EPS:
            continue
        if onset + dur > length + 1e-4:
            dur = qround(length - onset)
        if dur <= EPS:
            continue
        pitch = wn.get("pitch")
        if not isinstance(pitch, int) or isinstance(pitch, bool) or not 0 <= pitch <= 127:
            continue
        spelled = str(wn.get("spelled") or spell_midi(pitch, key0))
        try:
            if spelled_to_parts(spelled)[3] != pitch:
                spelled = spell_midi(pitch, key0)
        except ScoreDocError:
            spelled = spell_midi(pitch, key0)
        staff_idx = staff_index.get(str(wn.get("staff") or "RH"), 0)
        try:
            voice_num = max(1, min(16, int(wn.get("voice") or 1)))
        except Exception:  # noqa: BLE001
            voice_num = 1
        note_id = str(wn.get("id") or "")
        if not note_id or note_id in used_ids:
            note_id = allocator.new("n")
        used_ids.add(note_id)
        allocator.used.add(note_id)
        tie = wn.get("tie") if wn.get("tie") in TIES else None
        if wn.get("source"):
            src = str(wn["source"])
        elif wn.get("source_event_id"):
            src = "detected"
        else:
            src = "user"
        buckets.setdefault((m_idx, staff_idx, voice_num), []).append({
            "id": note_id, "rest": False, "onset_q": onset, "dur_q": dur,
            "pitch": pitch, "spelled": spelled, "accidental": None, "tie": tie,
            "articulations": [a for a in (wn.get("articulations") or []) if a in ARTICULATIONS],
            "lyric": str(wn.get("lyric") or "")[:120], "velocity": None,
            "source": src, "source_event_id": wn.get("source_event_id"),
            "edited": bool(wn.get("edited", False)),
        })
    for (m_idx, staff_idx, voice_num), notes in sorted(buckets.items()):
        part_measures[m_idx]["voices"].append({"staff": staff_idx, "voice": voice_num, "notes": notes})

    for chord in sm.get("chord_symbols") or []:
        if not isinstance(chord, dict):
            continue
        symbol = str(chord.get("symbol") or "").strip()
        if not symbol or parse_chord_symbol(symbol) is None:
            continue
        try:
            number = int(chord.get("measure", 1))
        except Exception:  # noqa: BLE001
            number = 1
        m_idx = by_number.get(number)
        if m_idx is None:
            continue
        measure = part_measures[m_idx]
        beat = max(0.0, min(float(measure["length_q"]) - 0.001, _as_float(chord.get("offset_q"), 0.0)))
        beat = qround(beat)
        if any(abs(float(c["beat"]) - beat) <= EPS for c in measure["chords"]):
            continue
        measure["chords"].append({"beat": beat, "symbol": symbol[:24]})
    for measure in part_measures:
        measure["chords"].sort(key=lambda c: float(c["beat"]))

    source: dict[str, Any] = {"kind": source_kind}
    if job_id:
        source["job_id"] = job_id
    # Audio-clock anchor: bar 1's start position in the original recording
    # (lead-in before bar 1). Preserved by normalize_score_doc via `source`, so
    # timeline seconds, loop ranges and cursor positions stay in the same clock
    # domain as the recording. Default 0.0 keeps un-anchored scores unchanged.
    m0_meta = measures_meta[0] if measures_meta else {}
    m0_start_sec = m0_meta.get("start_sec")
    m0_end_sec = m0_meta.get("end_sec")
    if (
        isinstance(m0_start_sec, (int, float)) and not isinstance(m0_start_sec, bool)
        and isinstance(m0_end_sec, (int, float)) and float(m0_end_sec) > float(m0_start_sec)
        and math.isfinite(float(m0_start_sec))
    ):
        source["timing"] = {"start_offset_sec": round(max(0.0, float(m0_start_sec)), 6)}
    raw = {
        "schema_version": SCORE_DOC_SCHEMA_VERSION,
        "kind": "score_doc",
        "title": str(title or sm.get("title") or "Untitled score")[:200],
        "subtitle": "", "composer": "", "lyricist": "",
        "tempo": round(tempo, 2), "key": key0, "time_signature": meter0,
        "source": source,
        "parts": [{
            "id": "P1", "name": "Piano", "abbreviation": "Pno.", "instrument": "piano", "program": 0,
            "volume": 0.85, "pan": 0.0, "muted": False, "staves": staves, "measures": part_measures,
        }],
        "slurs": [],
    }
    clean = normalize_score_doc(raw)
    validate_score_doc(clean)
    return clean


# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------

def _s(measure: int, part: int, staff: int, onset: float, dur: float, pitches: list[int], voice: int = 1) -> dict[str, Any]:
    return {"measure": measure, "part": part, "staff": staff, "voice": voice, "onset": onset, "dur": dur, "pitches": pitches}


TEMPLATE_DEFS: list[dict[str, Any]] = [
    {
        "id": "blank_piano", "name": "Blank piano", "category": "Piano",
        "description": "Grand staff with empty bars for writing from scratch.",
        "challenge": "Write a four-bar question-and-answer phrase, loop bars 1–2 at 0.75×, then correct one wrong beat.",
        "meter": "4/4", "key": "C major", "tempo": 90.0, "measures": 8,
        "parts": [{
            "instrument": "piano", "name": "Piano", "abbreviation": "Pno.",
            "staves": [{"id": "RH", "clef": "treble"}, {"id": "LH", "clef": "bass"}],
        }],
    },
    {
        "id": "solo_melody", "name": "Solo melody", "category": "Melody",
        "description": "One treble staff for a lead melody with room for chord symbols.",
        "challenge": "Recreate the first four bars from the keyboard, then check pitch and rhythm against the sheet.",
        "meter": "4/4", "key": "C major", "tempo": 100.0, "measures": 8,
        "parts": [{
            "instrument": "piano", "name": "Melody", "abbreviation": "Mel.",
            "staves": [{"id": "M", "clef": "treble"}],
        }],
    },
    {
        "id": "piano_sketch", "name": "Piano sketch", "category": "Piano",
        "description": "Four bars of right-hand melody over left-hand whole notes to edit and extend.",
        "challenge": "Hide the left hand, then rewrite it from the chord roots without using the mouse.",
        "meter": "4/4", "key": "C major", "tempo": 96.0, "measures": 4,
        "parts": [{
            "instrument": "piano", "name": "Piano", "abbreviation": "Pno.",
            "staves": [{"id": "RH", "clef": "treble"}, {"id": "LH", "clef": "bass"}],
        }],
    },
    {
        "id": "satb_choir", "name": "SATB choir", "category": "Ensemble",
        "description": "Soprano, alto, tenor and bass parts with a four-chord progression.",
        "challenge": "Rebuild the alto line from the soprano in a new key using only the keyboard.",
        "meter": "4/4", "key": "C major", "tempo": 80.0, "measures": 4,
        "parts": [
            {"instrument": "choir", "name": "Soprano", "abbreviation": "S.", "staves": [{"id": "S", "clef": "treble"}]},
            {"instrument": "choir", "name": "Alto", "abbreviation": "A.", "staves": [{"id": "A", "clef": "treble"}]},
            {"instrument": "choir", "name": "Tenor", "abbreviation": "T.", "staves": [{"id": "T", "clef": "treble-8vb"}]},
            {"instrument": "choir", "name": "Bass", "abbreviation": "B.", "staves": [{"id": "B", "clef": "bass"}]},
        ],
    },
    {
        "id": "string_quartet", "name": "String quartet", "category": "Ensemble",
        "description": "Two violins, viola and cello with a sustained four-bar progression.",
        "meter": "4/4", "key": "C major", "tempo": 92.0, "measures": 4,
        "parts": [
            {"instrument": "violin", "name": "Violin I", "abbreviation": "Vln. I", "staves": [{"id": "S1", "clef": "treble"}]},
            {"instrument": "violin", "name": "Violin II", "abbreviation": "Vln. II", "staves": [{"id": "S1", "clef": "treble"}]},
            {"instrument": "viola", "name": "Viola", "abbreviation": "Vla.", "staves": [{"id": "S1", "clef": "alto"}]},
            {"instrument": "cello", "name": "Cello", "abbreviation": "Vc.", "staves": [{"id": "S1", "clef": "bass"}]},
        ],
    },
    {
        "id": "rock_band", "name": "Rock band", "category": "Band",
        "description": "Electric guitar riff, bass roots and drum backbeat in A minor.",
        "meter": "4/4", "key": "A minor", "tempo": 110.0, "measures": 4,
        "parts": [
            {"instrument": "electric_guitar", "name": "Electric guitar", "abbreviation": "E. Gtr.", "staves": [{"id": "S1", "clef": "treble-8vb"}]},
            {"instrument": "bass", "name": "Bass", "abbreviation": "Bass", "staves": [{"id": "S1", "clef": "bass"}]},
            {"instrument": "percussion", "name": "Drums", "abbreviation": "Dr.", "staves": [{"id": "S1", "clef": "percussion"}]},
        ],
    },
    {
        "id": "indian_melody", "name": "Indian melody", "category": "Melody",
        "description": "Single melody staff for Sargam work and Indian melody transcription.",
        "meter": "4/4", "key": "C major", "tempo": 90.0, "measures": 8,
        "parts": [{
            "instrument": "voice", "name": "Voice", "abbreviation": "Vo.",
            "staves": [{"id": "M", "clef": "treble"}],
        }],
    },
    {
        "id": "practice_scales", "name": "Scale practice", "category": "Practice",
        "description": "One octave up and down in major or natural minor. The exercise flows across bar lines.",
        "challenge": "Play the octave up and down at 0.75×, then name each interval before revealing the answer.",
        "meter": "4/4", "key": "C major", "tempo": 72.0, "measures": 4,
        "parts": [{
            "instrument": "piano", "name": "Piano", "abbreviation": "Pno.",
            "staves": [{"id": "RH", "clef": "treble"}],
        }],
    },
    {
        'id': 'meter_study', 'name': 'Meter study', 'category': 'Practice',
        'description': 'Follow the eighth-note groups in 7/8 (2+2+3), or try 5/8 (2+3) and 6/8 (3+3).',
        'challenge': 'Clap each group with the metronome, then play the smaller subdivisions.',
        'meter': '7/8', 'key': 'D minor', 'tempo': 84.0, 'measures': 4,
        'parts': [{'instrument': 'piano', 'name': 'Piano', 'abbreviation': 'Pno.',
                   'staves': [{'id': 'RH', 'clef': 'treble'}]}],
    },
    {
        'id': 'lead_sheet', 'name': 'Lead sheet', 'category': 'Melody',
        'description': 'A four-bar melody with tonic, subdominant, dominant seventh and tonic chord symbols.',
        'challenge': 'Play the melody, then add a bass line from the chord roots.',
        'meter': '4/4', 'key': 'C major', 'tempo': 96.0, 'measures': 4,
        'parts': [{'instrument': 'piano', 'name': 'Melody', 'abbreviation': 'Mel.',
                   'staves': [{'id': 'M', 'clef': 'treble'}]}],
    },
]

STARTERS: dict[str, list[dict[str, Any]]] = {
    "piano_sketch": [
        _s(1, 0, 0, 0.0, 1.0, [60]), _s(1, 0, 0, 1.0, 1.0, [64]), _s(1, 0, 0, 2.0, 1.0, [67]), _s(1, 0, 0, 3.0, 1.0, [64]),
        _s(1, 0, 1, 0.0, 4.0, [48]),
        _s(2, 0, 0, 0.0, 1.0, [65]), _s(2, 0, 0, 1.0, 1.0, [69]), _s(2, 0, 0, 2.0, 2.0, [67]),
        _s(2, 0, 1, 0.0, 4.0, [41]),
        _s(3, 0, 0, 0.0, 1.0, [60]), _s(3, 0, 0, 1.0, 1.0, [64]), _s(3, 0, 0, 2.0, 1.0, [67]), _s(3, 0, 0, 3.0, 1.0, [72]),
        _s(3, 0, 1, 0.0, 4.0, [48]),
        _s(4, 0, 0, 0.0, 1.0, [71]), _s(4, 0, 0, 1.0, 1.0, [67]), _s(4, 0, 0, 2.0, 2.0, [60]),
        _s(4, 0, 1, 0.0, 4.0, [48]),
    ],
    "satb_choir": [
        _s(1, 0, 0, 0.0, 4.0, [72]), _s(1, 1, 0, 0.0, 4.0, [67]), _s(1, 2, 0, 0.0, 4.0, [64]), _s(1, 3, 0, 0.0, 4.0, [48]),
        _s(2, 0, 0, 0.0, 4.0, [72]), _s(2, 1, 0, 0.0, 4.0, [69]), _s(2, 2, 0, 0.0, 4.0, [65]), _s(2, 3, 0, 0.0, 4.0, [41]),
        _s(3, 0, 0, 0.0, 4.0, [71]), _s(3, 1, 0, 0.0, 4.0, [67]), _s(3, 2, 0, 0.0, 4.0, [62]), _s(3, 3, 0, 0.0, 4.0, [43]),
        _s(4, 0, 0, 0.0, 4.0, [72]), _s(4, 1, 0, 0.0, 4.0, [67]), _s(4, 2, 0, 0.0, 4.0, [64]), _s(4, 3, 0, 0.0, 4.0, [48]),
    ],
    "string_quartet": [
        _s(1, 0, 0, 0.0, 4.0, [67]), _s(1, 1, 0, 0.0, 4.0, [64]), _s(1, 2, 0, 0.0, 4.0, [60]), _s(1, 3, 0, 0.0, 4.0, [48]),
        _s(2, 0, 0, 0.0, 4.0, [69]), _s(2, 1, 0, 0.0, 4.0, [65]), _s(2, 2, 0, 0.0, 4.0, [60]), _s(2, 3, 0, 0.0, 4.0, [41]),
        _s(3, 0, 0, 0.0, 4.0, [67]), _s(3, 1, 0, 0.0, 4.0, [62]), _s(3, 2, 0, 0.0, 4.0, [59]), _s(3, 3, 0, 0.0, 4.0, [43]),
        _s(4, 0, 0, 0.0, 4.0, [67]), _s(4, 1, 0, 0.0, 4.0, [64]), _s(4, 2, 0, 0.0, 4.0, [60]), _s(4, 3, 0, 0.0, 4.0, [48]),
    ],
    "rock_band": [
        *[_s(1, 0, 0, i * 0.5, 0.5, [p]) for i, p in enumerate([60, 64, 67, 64, 60, 64, 67, 64])],
        *[_s(2, 0, 0, i * 0.5, 0.5, [p]) for i, p in enumerate([60, 64, 67, 64, 60, 64, 67, 64])],
        *[_s(3, 0, 0, i * 0.5, 0.5, [p]) for i, p in enumerate([65, 69, 72, 69, 65, 69, 72, 69])],
        *[_s(4, 0, 0, i * 0.5, 0.5, [p]) for i, p in enumerate([67, 71, 74, 71, 67, 71, 74, 71])],
        _s(1, 1, 0, 0.0, 4.0, [48]), _s(2, 1, 0, 0.0, 4.0, [48]),
        _s(3, 1, 0, 0.0, 4.0, [53]), _s(4, 1, 0, 0.0, 4.0, [55]),
        *[_s(m, 2, 0, b * 1.0, 1.0, [p]) for m in (1, 2, 3, 4) for b, p in enumerate([36, 38, 36, 38])],
    ],
}


def _starter_music(template_id: str, meter: str) -> list[dict[str, Any]]:
    """Fit complete motifs into the chosen meter before applying a user bar limit."""
    length = meter_quarters(meter)
    unit = min(1.0, 4 / parse_meter(meter)[1])
    if template_id == 'practice_scales':
        up = [60, 62, 64, 65, 67, 69, 71, 72]
        slots = int(length / unit)
        return [_s(1 + i // slots, 0, 0, (i % slots) * unit, unit, [pitch])
                for i, pitch in enumerate(up + up[::-1])]
    if template_id == 'meter_study':
        step = min(.5, unit)
        figure = [60, 62, 64, 67, 65, 64, 62, 60]
        return [_s(bar, 0, 0, i * step, step, [figure[(i + bar - 1) % len(figure)]])
                for bar in range(1, 5) for i in range(int(length / step))]
    if template_id == 'lead_sheet':
        pulses = (*_theory.pulse_starts_q(meter), length)
        phrases = [(60, 64, 67, 64), (65, 69, 72, 69), (67, 62, 65, 62), (60,)]
        return [_s(bar, 0, 0, start, end - start, [phrase[i % len(phrase)]])
                for bar, phrase in enumerate(phrases, 1)
                for i, (start, end) in enumerate(zip(pulses, pulses[1:]))]
    # The original ensemble sketches are four-quarter motifs. In short
    # bars halve the unit until the motif fits, sustaining its bass to the barline.
    factor = 1.0
    while 4 * factor > length:
        factor /= 2
    return [{**s, 'onset': s['onset'] * factor, 'dur': length if s['dur'] == 4 else s['dur'] * factor}
            for s in STARTERS.get(template_id, [])]


def _template_def(template_id: str) -> dict[str, Any]:
    for item in TEMPLATE_DEFS:
        if item["id"] == template_id:
            return item
    raise ScoreDocError(f"Unknown template '{template_id}'")


def list_templates() -> list[dict[str, Any]]:
    """Metadata for the template gallery."""
    out: list[dict[str, Any]] = []
    for item in TEMPLATE_DEFS:
        out.append({
            "id": item["id"],
            "name": item["name"],
            "category": item["category"],
            "description": item["description"],
            "schema_version": SCORE_DOC_SCHEMA_VERSION,
            "meter": item["meter"],
            "key": item["key"],
            "tempo": item["tempo"],
            "measures": item["measures"],
            "instruments": [part["name"] for part in item["parts"]],
            "part_count": len(item["parts"]),
            "staves": sum(len(part["staves"]) for part in item["parts"]),
            "has_starter": bool(_starter_music(item['id'], item['meter'])),
            "challenge": str(item.get("challenge") or ""),
            "layout_presets": {
                "systems_per_view": 3,
                "page": "A4",
                "editable": True,
                "note": "Filled from the score's engraving_style; the practice window still shows three systems.",
            },
            "engraving_presets": list_engraving_presets(),
        })
    return out


_MAJOR_SCALE_INTERVALS = (0, 2, 4, 5, 7, 9, 11)
_MINOR_SCALE_INTERVALS = (0, 2, 3, 5, 7, 8, 10)


def _diatonic_starter_pitch(pitch: int, key_name: str) -> tuple[int, str]:
    """Map a C-major diatonic starter pitch to the target key's scale & spelling.

    Preserves scale-degree function (degree 2 in C major -> scale degree 2 of the
    target major/minor key, never a chromatic semitone shift that breaks minor
    thirds or scale leading tones).
    """
    base_nat = {0: "C", 2: "D", 4: "E", 5: "F", 7: "G", 9: "A", 11: "B"}
    pc = int(pitch) % 12
    src_letter = base_nat.get(pc)
    if src_letter is None:
        sp = spell_midi(int(pitch), "C major")
        st, _al, oc, _m = spelled_to_parts(sp)
        src_letter = st
        src_oct = oc
    else:
        src_oct = (int(pitch) // 12) - 1
    src_idx = _theory.LETTERS.index(src_letter)
    rel_deg = (src_oct - 4) * 7 + src_idx  # steps above C4 in diatonic C major
    t_letter, t_alter, _t_pc = _theory.key_tonic_parts(key_name)
    t_idx = _theory.LETTERS.index(t_letter)
    tonic_midi4 = 60 + _theory.LETTER_SEMITONES[t_letter] + t_alter
    scale = _MINOR_SCALE_INTERVALS if _theory.key_is_minor(key_name) else _MAJOR_SCALE_INTERVALS
    oct_shift, deg_mod = divmod(rel_deg, 7)
    target_midi = tonic_midi4 + oct_shift * 12 + scale[deg_mod]
    target_letter = _theory.LETTERS[(t_idx + deg_mod) % 7]
    return target_midi, _theory.spell_midi_on_letter(target_midi, target_letter)


def template_doc(
    template_id: str,
    *,
    title: str | None = None,
    key: str | None = None,
    meter: str | None = None,
    tempo: float | None = None,
    measures: int | None = None,
) -> dict[str, Any]:
    """Create a normalized, validated score document from a template."""
    definition = _template_def(template_id)
    meter_n = normalize_meter(str(meter or definition["meter"]))
    key_n = str(key or definition["key"]).strip() or definition["key"]
    key_fifths(key_n)  # validates
    fifths = max(-7, min(7, key_fifths(key_n)))
    try:
        tempo_n = float(tempo if tempo is not None else definition["tempo"])
    except Exception as exc:  # noqa: BLE001
        raise ScoreDocError("Tempo must be a number") from exc
    tempo_n = max(20.0, min(400.0, tempo_n))
    starter = _starter_music(template_id, meter_n)
    default_count = max([definition['measures'], *(s['measure'] for s in starter)])
    try:
        count = int(measures if measures is not None else default_count)
    except Exception as exc:  # noqa: BLE001
        raise ScoreDocError("measures must be an integer") from exc
    count = max(1, min(64, count))

    parts_out: list[dict[str, Any]] = []
    for p_idx, pdef in enumerate(definition["parts"]):
        staves = [
            {"id": s["id"], "name": s.get("name", ""), "clef": s["clef"], "line": None}
            for s in pdef["staves"]
        ]
        part = {
            "id": f"P{p_idx + 1}", "name": pdef["name"], "abbreviation": pdef.get("abbreviation", ""),
            "instrument": pdef["instrument"],
            "program": int(INSTRUMENTS[pdef["instrument"]]["program"]),
            "volume": 0.85, "pan": 0.0, "muted": False,
            "staves": staves, "measures": [],
        }
        for m_idx in range(count):
            part["measures"].append({
                "number": m_idx + 1, "length_q": meter_quarters(meter_n), "pickup": False,
                "meter": meter_n, "key": key_n, "fifths": fifths,
                "voices": [{"staff": s_idx, "voice": 1, "notes": []} for s_idx in range(len(staves))],
            })
        parts_out.append(part)

    if template_id == 'lead_sheet':
        minor = 'm' if _theory.key_is_minor(key_n) else ''
        for measure, root, suffix in zip(parts_out[0]['measures'], (60, 65, 67, 60), (minor, minor, '7', minor)):
            _, spelled = _diatonic_starter_pitch(root, key_n)
            measure['chords'] = [{'beat': 0.0, 'symbol': spelled[:-1] + suffix}]

    for spec in starter:
        m_idx = int(spec["measure"]) - 1
        if not 0 <= m_idx < count:
            continue
        part = parts_out[spec["part"]]
        if spec["staff"] >= len(part["staves"]):
            continue
        measure = part["measures"][m_idx]
        is_percussion = part["instrument"] == "percussion" or part["staves"][spec["staff"]]["clef"] == "percussion"
        voice = next(
            (v for v in measure["voices"] if v["staff"] == spec["staff"] and v["voice"] == spec.get("voice", 1)),
            None,
        )
        if voice is None:
            voice = {"staff": spec["staff"], "voice": spec.get("voice", 1), "notes": []}
            measure["voices"].append(voice)
        m_len = float(measure["length_q"])
        on_q = float(spec["onset"])
        dur_q = float(spec["dur"])
        if on_q >= m_len - EPS:
            continue
        if on_q + dur_q > m_len + EPS:
            dur_q = m_len - on_q
        for pitch in spec["pitches"]:
            if is_percussion:
                p = int(pitch)
                sp_p = spell_midi(p, "C major")
            else:
                p, sp_p = _diatonic_starter_pitch(int(pitch), key_n)
            if not 0 <= p <= 127 or dur_q <= EPS:
                continue
            voice["notes"].append({
                "rest": False, "onset_q": on_q, "dur_q": dur_q,
                "pitch": p, "spelled": sp_p,
                "accidental": None, "tie": None, "articulations": [], "lyric": "",
                "velocity": None, "source": "template", "source_event_id": None, "edited": False,
            })

    raw = {
        "schema_version": SCORE_DOC_SCHEMA_VERSION,
        "kind": "score_doc",
        "title": str(title or definition["name"])[:200],
        "subtitle": "", "composer": "", "lyricist": "",
        "tempo": round(tempo_n, 2), "key": key_n, "time_signature": meter_n,
        "engraving_style": {
            "preset": 'lead_sheet' if template_id == 'lead_sheet' else (
                "manuscript" if definition.get("category") in ("Ensemble", "Band") else "publication"),
        },
        "source": {
            "kind": "template",
            "template_id": template_id,
            "schema_version": SCORE_DOC_SCHEMA_VERSION,
            "challenge": str(definition.get("challenge") or ""),
        },
        "parts": parts_out, "slurs": [],
    }
    clean = normalize_score_doc(raw)
    validate_score_doc(clean)
    return clean
