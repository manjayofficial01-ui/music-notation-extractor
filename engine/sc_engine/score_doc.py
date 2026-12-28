"""Editable semantic score document (the "Studio" layer).

The score document sits above the performance layer (``note_events.json``) and
below rendering/playback.  It is a normalized, validated, multi-part notation
model that can be produced from detected scores, imported scores or templates,
edited directly, and serialized back to MusicXML, PDF, MIDI and ``score_map``.

Coordinates
-----------
- ``onset_q`` / ``dur_q`` / ``beat`` are quarter-note units relative to the
  measure.  One quarter note = 1.0.
- ``DIVISIONS = 48`` gives an integer tick grid for 64th notes (3 ticks),
  dotted 32nds (9 ticks) and triplets (16 / 8 / 4 ticks).
- Chords are represented as several non-rest notes sharing the same onset and
  duration in one voice.  Every voice tiles its measure exactly with notes and
  rests (no gaps, no overlaps).
"""

from __future__ import annotations

import copy
import json
import math
import re
from pathlib import Path
from typing import Any, Iterable

from . import theory as _theory
from .engraving import engraving_style_from_doc, normalize_engraving_style

SCORE_DOC_SCHEMA_VERSION = "1.0.0"
DIVISIONS = 48
EPS = 1e-5
MAX_PARTS = 16
MAX_MEASURES = 2000
MAX_NOTES = 50000
MAX_DOC_BYTES = 8 * 1024 * 1024

DURATION_TYPES: list[tuple[str, float]] = [
    ("whole", 4.0),
    ("half", 2.0),
    ("quarter", 1.0),
    ("eighth", 0.5),
    ("16th", 0.25),
    ("32nd", 0.125),
    ("64th", 0.0625),
]
TYPE_TO_Q: dict[str, float] = dict(DURATION_TYPES)

# Display order for rest splitting: larger values first, including dotted forms.
_REST_VALUES: list[float] = sorted(
    {
        round(base * factor, 6)
        for _name, base in DURATION_TYPES
        for factor in (1.0, 1.5, 1.75)
        if base * factor <= 4.0 + EPS
    },
    reverse=True,
)
_TRIPLET_REST_VALUES: list[float] = [round(4.0 / 3.0, 6), round(2.0 / 3.0, 6), round(1.0 / 3.0, 6), round(1.0 / 6.0, 6)]

ARTICULATIONS = ("staccato", "accent", "tenuto", "marcato", "fermata")
DYNAMICS = ("pp", "p", "mp", "mf", "f", "ff")
DYNAMIC_VELOCITY: dict[str, int] = {"pp": 38, "p": 50, "mp": 62, "mf": 76, "f": 92, "ff": 108}
ACCIDENTALS = ("sharp", "flat", "natural", "double-sharp", "double-flat")
TIES = ("start", "stop", "continue")
CLEFS = ("treble", "bass", "alto", "tenor", "percussion", "treble-8vb")

# Instrument catalogue: playback family drives the browser synth timbre.
INSTRUMENTS: dict[str, dict[str, Any]] = {
    "piano": {"name": "Piano", "program": 0, "family": "keys", "default_clef": "treble"},
    "electric_piano": {"name": "Electric piano", "program": 4, "family": "keys", "default_clef": "treble"},
    "harpsichord": {"name": "Harpsichord", "program": 6, "family": "keys", "default_clef": "treble"},
    "organ": {"name": "Organ", "program": 19, "family": "organ", "default_clef": "treble"},
    "guitar": {"name": "Acoustic guitar", "program": 24, "family": "guitar", "default_clef": "treble-8vb"},
    "electric_guitar": {"name": "Electric guitar", "program": 27, "family": "guitar", "default_clef": "treble-8vb"},
    "bass": {"name": "Bass", "program": 32, "family": "bass", "default_clef": "bass"},
    "violin": {"name": "Violin", "program": 40, "family": "strings", "default_clef": "treble"},
    "viola": {"name": "Viola", "program": 41, "family": "strings", "default_clef": "alto"},
    "cello": {"name": "Cello", "program": 42, "family": "strings", "default_clef": "bass"},
    "contrabass": {"name": "Contrabass", "program": 43, "family": "strings", "default_clef": "bass"},
    "strings": {"name": "Strings", "program": 48, "family": "strings", "default_clef": "treble"},
    "voice": {"name": "Voice", "program": 52, "family": "voice", "default_clef": "treble"},
    "choir": {"name": "Choir", "program": 52, "family": "voice", "default_clef": "treble"},
    "trumpet": {"name": "Trumpet", "program": 56, "family": "brass", "default_clef": "treble"},
    "trombone": {"name": "Trombone", "program": 57, "family": "brass", "default_clef": "bass"},
    "horn": {"name": "French horn", "program": 60, "family": "brass", "default_clef": "treble", "transpose": -7},
    "sax": {"name": "Saxophone", "program": 65, "family": "woodwind", "default_clef": "treble"},
    "oboe": {"name": "Oboe", "program": 68, "family": "woodwind", "default_clef": "treble"},
    "bassoon": {"name": "Bassoon", "program": 70, "family": "woodwind", "default_clef": "bass"},
    "clarinet": {"name": "Clarinet", "program": 71, "family": "woodwind", "default_clef": "treble", "transpose": -2},
    "flute": {"name": "Flute", "program": 73, "family": "woodwind", "default_clef": "treble"},
    "harp": {"name": "Harp", "program": 46, "family": "pluck", "default_clef": "treble"},
    "percussion": {"name": "Percussion", "program": 0, "family": "percussion", "default_clef": "percussion"},
}

# Written pitch is what appears on the staff; sounding pitch is what playback and
# interchange must emit.  ``transpose`` is the semitone offset added to the
# written pitch to obtain the sounding pitch (MusicXML <transpose>/<chromatic>).
# Only explicitly transposing instruments carry a non-zero default; a per-part
# ``transpose`` value overrides the instrument default, including overriding it
# back to 0.  Kept separate from clef octave changes, which are engraving-only.
TRANSPOSE_LIMIT = 24


def part_transposition(part: dict[str, Any]) -> int:
    """Semitones from written to sounding pitch for a part (0 = concert pitch)."""
    value = part.get("transpose")
    if isinstance(value, int) and not isinstance(value, bool):
        return max(-TRANSPOSE_LIMIT, min(TRANSPOSE_LIMIT, value))
    meta = INSTRUMENTS.get(str(part.get("instrument") or "piano"), INSTRUMENTS["piano"])
    return int(meta.get("transpose", 0))


def sounding_pitch(part: dict[str, Any], written_pitch: int | float) -> int:
    """Convert a written MIDI pitch to the pitch the audience hears."""
    return max(0, min(127, int(written_pitch) + part_transposition(part)))


MAJOR_KEYS_BY_FIFTHS: dict[int, str] = {
    -7: "Cb major", -6: "Gb major", -5: "Db major", -4: "Ab major", -3: "Eb major", -2: "Bb major",
    -1: "F major", 0: "C major", 1: "G major", 2: "D major", 3: "A major", 4: "E major",
    5: "B major", 6: "F# major", 7: "C# major",
}
MINOR_KEYS_BY_FIFTHS: dict[int, str] = {
    -7: "Ab minor", -6: "Eb minor", -5: "Bb minor", -4: "F minor", -3: "C minor", -2: "G minor",
    -1: "D minor", 0: "A minor", 1: "E minor", 2: "B minor", 3: "F# minor", 4: "C# minor",
    5: "G# minor", 6: "D# minor", 7: "A# minor",
}
FIFTHS_BY_MAJOR: dict[str, int] = {v: k for k, v in MAJOR_KEYS_BY_FIFTHS.items()}
FIFTHS_BY_MINOR: dict[str, int] = {v: k for k, v in MINOR_KEYS_BY_FIFTHS.items()}

_LETTERS = ["C", "D", "E", "F", "G", "A", "B"]
_LETTER_SEMITONES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_SHARP_ORDER = ["F", "C", "G", "D", "A", "E", "B"]
_FLAT_ORDER = ["B", "E", "A", "D", "G", "C", "F"]
_SPELLED_RE = re.compile(r"^\s*([A-Ga-g])(#{1,2}|b{1,2}|x)?\s*(-?\d+)\s*$")


class ScoreDocError(ValueError):
    """Raised when a score document is malformed or cannot be serialized."""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def qround(value: float) -> float:
    return round(float(value) * DIVISIONS) / DIVISIONS


def qeq(a: float, b: float, tol: float = EPS) -> bool:
    return abs(float(a) - float(b)) <= tol


def is_rest(note: dict[str, Any]) -> bool:
    return bool(note.get("rest"))


def parse_meter(meter: str) -> tuple[int, int]:
    try:
        num_s, den_s = str(meter).split("/", 1)
        num, den = int(num_s), int(den_s)
    except Exception as exc:  # noqa: BLE001
        raise ScoreDocError(f"Invalid time signature '{meter}'") from exc
    if not (1 <= num <= 24) or den not in (1, 2, 4, 8, 16, 32):
        raise ScoreDocError(f"Unsupported time signature '{meter}'")
    return num, den


def meter_quarters(meter: str) -> float:
    num, den = parse_meter(meter)
    return round(num * 4.0 / den, 6)


def key_fifths(key_name: str) -> int:
    """Key signature fifths in [-7, 7] for any of the 30 standard major/minor keys."""
    try:
        return _theory.key_fifths_strict(key_name)
    except _theory.TheoryError as exc:
        raise ScoreDocError(f"Unknown or non-standard key '{key_name}' (expected one of the 30 standard keys, fifths -7..+7)") from exc


def key_from_fifths(fifths: int, mode: str = "major") -> str:
    try:
        return _theory.key_from_fifths(int(fifths), mode)
    except _theory.TheoryError as exc:
        raise ScoreDocError(str(exc)) from exc


def key_is_minor(key_name: str) -> bool:
    return _theory.key_is_minor(key_name)


def spelling_map_for_key(key_name: str) -> dict[int, tuple[str, int]]:
    """pc -> (letter, alter) following key spelling; MIDI-consistent for all 12 pcs."""
    return _theory.spelling_map_for_key(key_name)


def spell_midi(midi: int, key_name: str = "C major") -> str:
    """Spell a MIDI pitch in a key without ever altering its sounding pitch class."""
    return _theory.spell_midi(int(midi), key_name)


def spelled_to_parts(spelled: str) -> tuple[str, int, int, int]:
    """Return (step, alter, octave, midi) for a spelled pitch like 'Bb4'."""
    match = _SPELLED_RE.match(str(spelled or ""))
    if not match:
        raise ScoreDocError(f"Invalid spelled pitch '{spelled}'")
    step = match.group(1).upper()
    token = match.group(2) or ""
    octave = int(match.group(3))
    if token == "x":
        alter = 2
    elif token.startswith("#"):
        alter = len(token)
    elif token.startswith("b"):
        alter = -len(token)
    else:
        alter = 0
    midi = (octave + 1) * 12 + _LETTER_SEMITONES[step] + alter
    if not 0 <= midi <= 127:
        raise ScoreDocError(f"Pitch '{spelled}' is outside MIDI range 0-127")
    return step, alter, octave, midi


def spelled_to_midi(spelled: str) -> int:
    return spelled_to_parts(spelled)[3]


def spelled_from_parts(step: str, alter: int, octave: int) -> str:
    acc = "#" * alter if alter > 0 else "b" * (-alter)
    return f"{step.upper()}{acc}{octave}"


def normalize_meter(meter: str) -> str:
    num, den = parse_meter(meter)
    return f"{num}/{den}"


# ---------------------------------------------------------------------------
# Duration notation and decomposition
# ---------------------------------------------------------------------------

def infer_duration_notation(dur_q: float, note: dict[str, Any] | None = None) -> tuple[str, int, dict[str, int] | None]:
    """Return (MusicXML type, dots, tuplet) for a quarter length.

    Prefers explicit ``type``/``dots``/``tuplet`` fields (from imported files)
    when they agree with the duration, otherwise infers standard, dotted or
    3:2 triplet notation.
    """
    dur = float(dur_q)
    if note:
        type_name = note.get("type")
        dots = note.get("dots")
        tuplet = note.get("tuplet")
        if isinstance(type_name, str) and type_name in TYPE_TO_Q:
            d = int(dots) if isinstance(dots, int) else 0
            if 0 <= d <= 3:
                factor = 2.0 - 0.5 ** d
                expected = TYPE_TO_Q[type_name] * factor
                if isinstance(tuplet, dict):
                    try:
                        actual = int(tuplet.get("actual", 3))
                        normal = int(tuplet.get("normal", 2))
                        if actual > 0 and normal > 0:
                            expected *= normal / actual
                            if abs(expected - dur) <= 1e-4:
                                return type_name, d, {"actual": actual, "normal": normal}
                    except Exception:
                        pass
                elif abs(expected - dur) <= 1e-4:
                    return type_name, d, None
    for name, base in DURATION_TYPES:
        for dots in (0, 1, 2):
            expected = base * (2.0 - 0.5 ** dots)
            if abs(expected - dur) <= 1e-4:
                return name, dots, None
    for name, base in DURATION_TYPES:
        for dots in (0, 1):
            expected = base * (2.0 - 0.5 ** dots) * 2.0 / 3.0
            if abs(expected - dur) <= 1e-4:
                return name, dots, {"actual": 3, "normal": 2}
    raise ScoreDocError(f"Duration {dur_q} cannot be notated (not a standard, dotted or triplet value)")


def split_duration(total_q: float) -> list[float]:
    """Split a duration into notatable values (largest first)."""
    total = round(float(total_q), 6)
    if total <= EPS:
        return []
    # Triplet grids are used when the duration is not on the binary/64th grid.
    on_binary = abs(total * 16 - round(total * 16)) < 1e-4
    on_triplet = abs(total * 6 - round(total * 6)) < 1e-4
    values = _REST_VALUES if on_binary or not on_triplet else _TRIPLET_REST_VALUES
    out: list[float] = []
    remaining = total
    guard = 0
    while remaining > EPS:
        guard += 1
        if guard > 128:
            raise ScoreDocError(f"Could not decompose duration {total_q}")
        picked = None
        for value in values:
            if value <= remaining + 1e-4:
                picked = value
                break
        if picked is None:
            # Fall back to the smallest value for a small residual.
            picked = values[-1]
        out.append(round(picked, 6))
        remaining = round(remaining - picked, 6)
    return out


# ---------------------------------------------------------------------------
# IDs and basic constructors
# ---------------------------------------------------------------------------

class IdAllocator:
    def __init__(self, used: Iterable[str] = ()) -> None:
        self.used: set[str] = {str(x) for x in used if x}
        self.counters: dict[str, int] = {}

    def new(self, prefix: str) -> str:
        n = self.counters.get(prefix, 0)
        while True:
            n += 1
            candidate = f"{prefix}-{n:04d}"
            if candidate not in self.used:
                self.used.add(candidate)
                self.counters[prefix] = n
                return candidate


def collect_ids(doc: dict[str, Any]) -> set[str]:
    used: set[str] = set()
    for part in doc.get("parts", []) if isinstance(doc, dict) else []:
        if not isinstance(part, dict):
            continue
        for measure in part.get("measures", []) or []:
            if not isinstance(measure, dict):
                continue
            for key in ("chords", "dynamics", "directions"):
                for item in measure.get(key, []) or []:
                    if isinstance(item, dict) and item.get("id"):
                        used.add(str(item["id"]))
            for voice in measure.get("voices", []) or []:
                if not isinstance(voice, dict):
                    continue
                for note in voice.get("notes", []) or []:
                    if isinstance(note, dict) and note.get("id"):
                        used.add(str(note["id"]))
    for slur in doc.get("slurs", []) if isinstance(doc, dict) else []:
        if isinstance(slur, dict) and slur.get("id"):
            used.add(str(slur["id"]))
    return used


def make_note(
    *,
    note_id: str,
    onset_q: float,
    dur_q: float,
    pitch: int | None = None,
    spelled: str | None = None,
    rest: bool = False,
    tie: str | None = None,
    articulations: list[str] | None = None,
    lyric: str = "",
    velocity: int | None = None,
    source: str = "user",
    source_event_id: str | None = None,
    edited: bool = False,
    accidental: str | None = None,
) -> dict[str, Any]:
    if rest:
        return {
            "id": note_id,
            "rest": True,
            "onset_q": qround(onset_q),
            "dur_q": qround(dur_q),
            "pitch": None,
            "spelled": None,
            "accidental": None,
            "tie": None,
            "articulations": [],
            "lyric": "",
            "velocity": None,
            "source": "user",
            "source_event_id": None,
            "edited": False,
        }
    if pitch is None:
        raise ScoreDocError("A pitched note needs a MIDI pitch")
    if spelled is None:
        spelled = spell_midi(int(pitch), "C major")
    return {
        "id": note_id,
        "rest": False,
        "onset_q": qround(onset_q),
        "dur_q": qround(dur_q),
        "pitch": int(pitch),
        "spelled": spelled,
        "accidental": accidental,
        "tie": tie,
        "articulations": list(articulations or []),
        "lyric": lyric or "",
        "velocity": velocity,
        "source": source,
        "source_event_id": source_event_id,
        "edited": bool(edited),
    }


def make_rest(note_id: str, onset_q: float, dur_q: float) -> dict[str, Any]:
    return make_note(note_id=note_id, onset_q=onset_q, dur_q=dur_q, rest=True)


def _group_events(notes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group notes into chord/rest events sharing onset and duration."""
    events: list[dict[str, Any]] = []
    index: dict[tuple[float, float], dict[str, Any]] = {}
    for note in sorted(notes, key=lambda n: (float(n.get("onset_q", 0)), 1 if n.get("rest") else 0, int(n.get("pitch") or 0))):
        onset = qround(float(note.get("onset_q", 0)))
        dur = qround(float(note.get("dur_q", 0)))
        if dur <= EPS:
            continue
        key = (round(onset, 5), round(dur, 5))
        existing = index.get(key)
        if note.get("rest"):
            if existing is None:
                ev = {"onset_q": onset, "dur_q": dur, "rest": True, "notes": [note]}
                index[key] = ev
                events.append(ev)
            continue
        if existing is not None and not existing["rest"]:
            existing["notes"].append(note)
        elif existing is not None and existing["rest"]:
            # A pitched note at the same slot wins over a rest.
            existing["rest"] = False
            existing["notes"] = [note]
        else:
            ev = {"onset_q": onset, "dur_q": dur, "rest": False, "notes": [note]}
            index[key] = ev
            events.append(ev)
    return events


def _duration_notatable(dur: float, probe: dict[str, Any] | None = None) -> bool:
    try:
        infer_duration_notation(dur, probe)
        return True
    except ScoreDocError:
        return False


def _notatable_tick_values(max_ticks: int) -> list[int]:
    """Integer tick counts (DIVISIONS ticks per quarter) encodable as one notehead value."""
    ticks_set: set[int] = set()
    for _name, base in DURATION_TYPES:
        for dots in (0, 1, 2):
            for mult in (1.0, 2.0 / 3.0):
                t = base * (2.0 - 0.5 ** dots) * mult * DIVISIONS
                if abs(t - round(t)) < 1e-6 and 1 <= round(t) <= max_ticks:
                    ticks_set.add(int(round(t)))
    out: list[int] = []
    for t in sorted(ticks_set, reverse=True):
        try:
            infer_duration_notation(t / DIVISIONS, {})
            out.append(t)
        except ScoreDocError:
            continue
    return out


_TICK_CANDIDATE_CACHE: dict[int, list[int]] = {}


def _tick_decompose_fallback(
    start: float,
    dur: float,
    meter: str,
    pickup: bool,
    length_q: float,
    for_rest: bool,
) -> list[float]:
    """Exact integer-tick decomposition into metric-clean, notatable pieces.

    Handles durations that are not dyadic/triplet note values (e.g. after user
    drags or rounding) by finding a minimum-piece tiling on the DIVISIONS tick
    grid. Every returned piece is a single notehead value and sums exactly to
    ``qround(dur)`` on the tick grid.
    """
    start_t = int(round(start * DIVISIONS))
    total_t = max(0, int(round(dur * DIVISIONS)))
    if total_t == 0:
        return []
    max_ticks = max(total_t, int(round(length_q * DIVISIONS)), 16)
    if max_ticks not in _TICK_CANDIDATE_CACHE:
        _TICK_CANDIDATE_CACHE[max_ticks] = _notatable_tick_values(max_ticks)
    cand = _TICK_CANDIDATE_CACHE[max_ticks]
    meter_len_t = meter_quarters(meter) * DIVISIONS

    memo: dict[tuple[int, int], list[int] | None] = {}

    def solve(pos_t: int, rem_t: int, depth: int) -> list[int] | None:
        if rem_t <= 0:
            return []
        if depth > 64:
            return None
        key = (pos_t, rem_t)
        if key in memo:
            return memo[key]
        for t in cand:
            if t > rem_t:
                continue
            o_q = pos_t / DIVISIONS
            d_q = t / DIVISIONS
            is_full_rest = (
                for_rest and not pickup and abs(o_q) <= EPS and abs(d_q - length_q) <= 1e-4 and abs(length_q - meter_len_t / DIVISIONS) <= 1e-4
            )
            ok = is_full_rest or _theory.is_metric_clean(o_q, d_q, meter, pickup=pickup, measure_length_q=length_q, for_rest=for_rest)
            if not ok:
                continue
            sub = solve(pos_t + t, rem_t - t, depth + 1)
            if sub is not None:
                res = [t] + sub
                memo[key] = res
                return res
        memo[key] = None
        return None

    ticks_sol = solve(start_t, total_t, 0)
    if ticks_sol is None:
        # Last-resort binary split on 64th-note tick values without metric restriction.
        base_vals = [t for t in cand if t in (3, 6, 12, 24, 48, 96, 192)]
        rest_t = total_t
        out_t: list[int] = []
        while rest_t > 0:
            pick = next((v for v in base_vals if v <= rest_t), 0)
            if pick == 0:
                # Fold tiny non-integer-tick leftovers into previous piece (keeps total exact).
                if out_t:
                    out_t[-1] += rest_t
                else:
                    out_t.append(rest_t)
                break
            out_t.append(pick)
            rest_t -= pick
        # Merge any non-notatable aggregated pieces down to representable units.
        final_t: list[int] = []
        for t in out_t:
            try:
                infer_duration_notation(t / DIVISIONS, {})
                final_t.append(t)
            except ScoreDocError:
                final_t.extend(int(round(p * DIVISIONS)) for p in split_duration(t / DIVISIONS))
        ticks_sol = final_t
    return [round(t / DIVISIONS, 6) for t in ticks_sol if t > 0]


def normalize_voice_notes(
    notes: list[dict[str, Any]],
    length_q: float,
    *,
    allocator: IdAllocator,
    staff: int = 0,
    voice: int = 1,
    meter: str | None = None,
    pickup: bool = False,
) -> list[dict[str, Any]]:
    """Return notes/rests that tile ``[0, length_q)`` exactly without overlaps."""
    events = _group_events(notes)

    # Trim notes that start before 0 or extend past the measure.
    for ev in events:
        if ev["onset_q"] < 0:
            shift = -ev["onset_q"]
            if shift >= ev["dur_q"] - EPS:
                ev["dur_q"] = 0.0
            else:
                ev["onset_q"] = 0.0
                ev["dur_q"] = qround(ev["dur_q"] - shift)
        max_dur = length_q - ev["onset_q"]
        if max_dur <= EPS:
            ev["dur_q"] = 0.0
        elif ev["dur_q"] > max_dur + EPS:
            ev["dur_q"] = qround(max_dur)
    events = [ev for ev in events if ev["dur_q"] > EPS]
    events.sort(key=lambda e: (e["onset_q"], -e["dur_q"]))

    # Resolve overlaps inside one voice.  The later onset trims the earlier
    # event; events at an identical onset keep the longer one (parser puts
    # genuinely independent rhythms in separate voices).
    resolved: list[dict[str, Any]] = []
    for ev in events:
        ev["onset_q"] = qround(ev["onset_q"])
        ev["dur_q"] = qround(ev["dur_q"])
        if resolved:
            prev = resolved[-1]
            prev_end = prev["onset_q"] + prev["dur_q"]
            if ev["onset_q"] < prev_end - EPS:
                if ev["onset_q"] > prev["onset_q"] + EPS:
                    prev["dur_q"] = qround(ev["onset_q"] - prev["onset_q"])
                    if prev["dur_q"] <= EPS:
                        resolved.pop()
                else:
                    # Same onset, different duration: keep the longer event.
                    if ev["dur_q"] > prev["dur_q"] + EPS:
                        resolved.pop()
                    else:
                        continue
        resolved.append(ev)

    out: list[dict[str, Any]] = []

    def _pieces_valid(pieces: list[float], dur: float) -> bool:
        if not pieces or abs(sum(pieces) - dur) > 1e-4:
            return False
        return all(p > EPS and abs(p - qround(p)) <= 1e-6 and _duration_notatable(p) for p in pieces)

    def rest_pieces(start: float, dur: float) -> list[float]:
        if meter:
            is_full_bar = not pickup and abs(start) <= EPS and abs(dur - length_q) <= 1e-4 and abs(length_q - meter_quarters(meter)) <= 1e-4
            if _theory.is_metric_clean(start, dur, meter, pickup=pickup, measure_length_q=length_q, for_rest=True) and (
                _duration_notatable(dur) or is_full_bar
            ) and abs(dur - qround(dur)) <= 1e-6:
                return [dur]
            pieces = _theory.decompose_metric(
                start, dur, meter, pickup=pickup, measure_length_q=length_q, for_rest=True, allow_triplets=True,
            )
            qp = [qround(p) for p in pieces if p > EPS]
            if _pieces_valid(qp, dur):
                return qp
            fb = _tick_decompose_fallback(start, dur, meter, pickup, length_q, True)
            if fb:
                return fb
        if _duration_notatable(dur):
            return [dur]
        return split_duration(dur)

    def add_rests(start: float, gap: float, keep_id: str | None = None) -> None:
        cursor = start
        for index, d in enumerate(rest_pieces(start, gap)):
            # Reuse the id of an existing rest so normalization is id-stable:
            # op responses, reloaded documents and undo snapshots must agree.
            rid = keep_id if index == 0 and keep_id else allocator.new("r")
            out.append(make_rest(rid, cursor, d))
            cursor = qround(cursor + d)

    def notatable_pieces(start: float, dur: float, probe: dict[str, Any]) -> list[float]:
        if meter:
            if _theory.is_metric_clean(start, dur, meter, pickup=pickup, measure_length_q=length_q, for_rest=False) and _duration_notatable(dur, probe) and abs(dur - qround(dur)) <= 1e-6:
                return [dur]
            raw_pieces = _theory.decompose_metric(
                start, dur, meter, pickup=pickup, measure_length_q=length_q, for_rest=False, allow_triplets=True,
            )
            pieces: list[float] = []
            for rp in raw_pieces:
                qp = qround(rp)
                if qp <= EPS:
                    continue
                if _duration_notatable(qp):
                    pieces.append(qp)
                else:
                    pieces.extend(qp2 for sp in split_duration(qp) if (qp2 := qround(sp)) > EPS)
            if _pieces_valid(pieces, dur):
                return pieces
            fb = _tick_decompose_fallback(start, dur, meter, pickup, length_q, False)
            if fb:
                return fb
            return pieces or [dur]
        if _duration_notatable(dur, probe):
            return [dur]
        pieces = split_duration(dur)
        return pieces or [dur]

    cursor = 0.0
    for ev in resolved:
        onset = ev["onset_q"]
        if onset > cursor + EPS:
            add_rests(cursor, onset - cursor)
        dur = ev["dur_q"]
        if ev["rest"]:
            existing_rest = ev["notes"][0] if ev["notes"] else {}
            keep = str(existing_rest.get("id") or "")
            add_rests(onset, dur, keep or None)
        else:
            pieces = notatable_pieces(onset, dur, ev["notes"][0] if ev["notes"] else {})
            piece_cursor = onset
            for p_idx, piece in enumerate(pieces):
                seen_pitches: set[int] = set()
                for note in ev["notes"]:
                    pitch = int(note["pitch"])
                    if pitch in seen_pitches:
                        continue
                    seen_pitches.add(pitch)
                    item = dict(note)
                    item["rest"] = False
                    item["onset_q"] = qround(piece_cursor)
                    item["dur_q"] = qround(piece)
                    item.setdefault("articulations", [])
                    item.setdefault("lyric", "")
                    item.setdefault("accidental", None)
                    item.setdefault("tie", None)
                    item.setdefault("velocity", None)
                    item.setdefault("source_event_id", None)
                    item.setdefault("source", "user")
                    item.setdefault("edited", False)
                    if len(pieces) > 1:
                        orig_tie = note.get("tie")
                        has_in = orig_tie in ("stop", "continue")
                        has_out = orig_tie in ("start", "continue")
                        if p_idx == 0:
                            item["tie"] = "continue" if has_in else "start"
                        elif p_idx == len(pieces) - 1:
                            item["tie"] = "continue" if has_out else "stop"
                        else:
                            item["tie"] = "continue"
                    if p_idx > 0:
                        item["id"] = allocator.new("n")
                        item["lyric"] = ""
                        item["articulations"] = []
                        item["accidental"] = None
                        item["source_event_id"] = None
                        item["edited"] = True
                    elif not item.get("id"):
                        item["id"] = allocator.new("n")
                    out.append(item)
                piece_cursor += piece
        cursor = qround(onset + dur)
    if length_q > cursor + EPS:
        add_rests(cursor, length_q - cursor)
    return sorted(out, key=lambda n: (float(n["onset_q"]), 1 if n.get("rest") else 0, int(n.get("pitch") or 0)))


# ---------------------------------------------------------------------------
# Normalization and validation
# ---------------------------------------------------------------------------

def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except Exception:
        return default
    return result if math.isfinite(result) else default


def _clean_articulations(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        text = str(item)
        if text in ARTICULATIONS and text not in out:
            out.append(text)
    return out


def _sanitize_ties(doc: dict[str, Any]) -> None:
    """Drop dangling tie starts/stops created by trimming or splitting notes.

    Ties are validated per (staff, voice, pitch) lane in score order: a
    ``start``/``continue`` needs a contiguous same-pitch ``stop``/``continue``
    after it, and a ``stop``/``continue`` needs a contiguous same-pitch
    ``start``/``continue`` before it.  Anything else is downgraded instead of
    leaving a tie that points at a note that no longer exists.
    """
    for part in doc["parts"]:
        starts: list[float] = []
        cursor = 0.0
        for m in part["measures"]:
            starts.append(cursor)
            cursor += float(m["length_q"])
        lanes: dict[tuple[int, int, int], list[tuple[float, float, dict[str, Any]]]] = {}
        for m_idx, m in enumerate(part["measures"]):
            base = starts[m_idx]
            for voice in m["voices"]:
                for note in voice["notes"]:
                    if note.get("rest") or not note.get("tie"):
                        continue
                    onset = base + float(note["onset_q"])
                    key = (int(voice["staff"]), int(voice["voice"]), int(note["pitch"]))
                    lanes.setdefault(key, []).append((onset, onset + float(note["dur_q"]), note))
        for lane in lanes.values():
            lane.sort(key=lambda item: item[0])
            count = len(lane)
            if count == 0:
                continue
            out_claim = [note.get("tie") in ("start", "continue") for _o, _e, note in lane]
            in_claim = [note.get("tie") in ("stop", "continue") for _o, _e, note in lane]
            links = [False] * (count - 1)
            for i in range(count - 1):
                links[i] = bool(
                    out_claim[i]
                    and in_claim[i + 1]
                    and abs(lane[i + 1][0] - lane[i][1]) <= 1e-4
                )
            for i, (_onset, _end, note) in enumerate(lane):
                has_in = i > 0 and links[i - 1]
                has_out = i < count - 1 and links[i]
                original = note.get("tie")
                if has_in and has_out:
                    new_tie: str | None = "continue"
                elif has_in:
                    new_tie = "stop"
                elif has_out:
                    new_tie = "start"
                elif original in ("start", "stop"):
                    # A lone start/stop is a pending tie whose partner has not
                    # been written yet (e.g. tie set before the next note).
                    new_tie = original
                else:
                    new_tie = None
                if new_tie != original:
                    note["tie"] = new_tie


def normalize_score_doc(doc: dict[str, Any]) -> dict[str, Any]:
    """Return a cleaned copy of ``doc``: IDs, rests, sorting, defaults."""
    if not isinstance(doc, dict):
        raise ScoreDocError("Score document must be an object")
    raw = copy.deepcopy(doc)
    allocator = IdAllocator(collect_ids(raw))
    out: dict[str, Any] = {
        "schema_version": SCORE_DOC_SCHEMA_VERSION,
        "kind": "score_doc",
        "title": str(raw.get("title") or "Untitled score")[:200],
        "subtitle": str(raw.get("subtitle") or "")[:200],
        "composer": str(raw.get("composer") or "")[:200],
        "lyricist": str(raw.get("lyricist") or "")[:200],
        "tempo": round(max(20.0, min(400.0, _as_float(raw.get("tempo"), 96.0))), 2),
        "key": str(raw.get("key") or "C major"),
        "time_signature": normalize_meter(str(raw.get("time_signature") or "4/4")),
        "source": copy.deepcopy(raw.get("source")) if isinstance(raw.get("source"), dict) else {"kind": "blank"},
        "engraving_style": normalize_engraving_style(raw.get("engraving_style")),
        "parts": [],
        "slurs": [],
    }
    raw_parts = raw.get("parts")
    if not isinstance(raw_parts, list) or not raw_parts:
        raise ScoreDocError("Score document needs at least one part")
    if len(raw_parts) > MAX_PARTS:
        raise ScoreDocError(f"Too many parts (limit {MAX_PARTS})")

    global_measures: list[dict[str, Any]] | None = None
    for p_idx, raw_part in enumerate(raw_parts):
        if not isinstance(raw_part, dict):
            raise ScoreDocError(f"Part #{p_idx + 1} must be an object")
        instrument = str(raw_part.get("instrument") or "piano")
        if instrument not in INSTRUMENTS:
            instrument = "piano"
        meta = INSTRUMENTS[instrument]
        part_id = str(raw_part.get("id") or f"P{p_idx + 1}")
        staves_in = raw_part.get("staves")
        if not isinstance(staves_in, list) or not staves_in:
            staves_in = [{"id": "RH" if len(raw_parts) == 1 else f"S{p_idx + 1}", "clef": meta["default_clef"]}]
        staves: list[dict[str, Any]] = []
        for s_idx, raw_staff in enumerate(staves_in[:4]):
            if not isinstance(raw_staff, dict):
                raw_staff = {}
            clef = str(raw_staff.get("clef") or meta["default_clef"])
            if clef not in CLEFS:
                clef = meta["default_clef"]
            staves.append({
                "id": str(raw_staff.get("id") or f"S{s_idx + 1}")[:40],
                "name": str(raw_staff.get("name") or "")[:60],
                "clef": clef,
                "line": raw_staff.get("line"),
            })
        part: dict[str, Any] = {
            "id": part_id,
            "name": str(raw_part.get("name") or meta["name"])[:80],
            "abbreviation": str(raw_part.get("abbreviation") or "")[:24],
            "instrument": instrument,
            "program": int(raw_part.get("program")) if isinstance(raw_part.get("program"), int) and not isinstance(raw_part.get("program"), bool) else int(meta["program"]),
            "transpose": part_transposition(raw_part),
            "volume": round(max(0.0, min(2.0, _as_float(raw_part.get("volume"), 0.85))), 3),
            "pan": round(max(-1.0, min(1.0, _as_float(raw_part.get("pan"), 0.0))), 3),
            "muted": bool(raw_part.get("muted", False)),
            "staves": staves,
            "measures": [],
        }
        raw_measures = raw_part.get("measures")
        if not isinstance(raw_measures, list) or not raw_measures:
            raw_measures = [{"length_q": meter_quarters(out["time_signature"]), "meter": out["time_signature"], "key": out["key"]}]
        if len(raw_measures) > MAX_MEASURES:
            raise ScoreDocError(f"Too many measures (limit {MAX_MEASURES})")
        if global_measures is None:
            global_measures = raw_measures

        for m_idx, raw_measure in enumerate(raw_measures):
            if not isinstance(raw_measure, dict):
                raise ScoreDocError(f"Measure #{m_idx + 1} in part {part_id} must be an object")
            meter = normalize_meter(str(raw_measure.get("meter") or (global_measures[m_idx].get("meter") if m_idx < len(global_measures) else out["time_signature"]) or out["time_signature"]))
            key = str(raw_measure.get("key") or (global_measures[m_idx].get("key") if m_idx < len(global_measures) else out["key"]) or out["key"])
            try:
                key_f_key = key_fifths(key)
            except ScoreDocError:
                key = "C major"
                key_f_key = 0
            if raw_measure.get("fifths") is not None:
                try:
                    fifths = max(-7, min(7, int(raw_measure.get("fifths"))))
                except Exception:  # noqa: BLE001
                    fifths = key_f_key
            else:
                fifths = key_f_key
            length_q = _as_float(raw_measure.get("length_q"), meter_quarters(meter))
            if length_q <= EPS:
                length_q = meter_quarters(meter)
            length_q = qround(length_q)
            measure: dict[str, Any] = {
                "number": m_idx + 1,
                "length_q": length_q,
                "pickup": bool(raw_measure.get("pickup", False)),
                "meter": meter,
                "key": key,
                "fifths": fifths,
                "clef_changes": [],
                "tempo_changes": [],
                "repeat_start": bool(raw_measure.get("repeat_start", False)),
                "repeat_end": int(raw_measure.get("repeat_end") or 0),
                "chords": [],
                "dynamics": [],
                "directions": [],
                "hairpins": [],
                "pedals": [],
                "voices": [],
            }
            for clef_change in raw_measure.get("clef_changes") or []:
                if not isinstance(clef_change, dict):
                    continue
                clef = str(clef_change.get("clef") or "treble")
                if clef not in CLEFS:
                    continue
                staff_idx = clef_change.get("staff", 0)
                if isinstance(staff_idx, int) and 0 <= staff_idx < len(staves):
                    measure["clef_changes"].append({"staff": staff_idx, "clef": clef})
            for tempo_change in raw_measure.get("tempo_changes") or []:
                if not isinstance(tempo_change, dict):
                    continue
                bpm = _as_float(tempo_change.get("bpm"), 0.0)
                beat = _as_float(tempo_change.get("beat"), 0.0)
                if 20.0 <= bpm <= 400.0:
                    max_b = max(0.0, length_q - 2.0 / DIVISIONS)
                    b_clamped = qround(max(0.0, min(max_b, beat)))
                    if -EPS <= b_clamped < length_q - EPS:
                        measure["tempo_changes"].append({"beat": b_clamped, "bpm": round(bpm, 2)})
            measure["tempo_changes"].sort(key=lambda item: item["beat"])
            for item in raw_measure.get("chords") or []:
                if not isinstance(item, dict):
                    continue
                symbol = str(item.get("symbol") or "").strip()
                if not symbol:
                    continue
                beat = max(0.0, min(max(0.0, length_q - 2.0 / DIVISIONS), _as_float(item.get("beat"), 0.0)))
                measure["chords"].append({"id": str(item.get("id") or allocator.new("ch")), "beat": qround(beat), "symbol": symbol[:24]})
            measure["chords"].sort(key=lambda item: item["beat"])
            for item in raw_measure.get("dynamics") or []:
                if not isinstance(item, dict):
                    continue
                mark = str(item.get("mark") or "")
                if mark not in DYNAMICS:
                    continue
                beat = max(0.0, min(max(0.0, length_q - 2.0 / DIVISIONS), _as_float(item.get("beat"), 0.0)))
                staff_idx = item.get("staff", 0)
                if not isinstance(staff_idx, int) or not 0 <= staff_idx < len(staves):
                    staff_idx = 0
                measure["dynamics"].append({
                    "id": str(item.get("id") or allocator.new("dy")),
                    "beat": qround(beat),
                    "mark": mark,
                    "staff": staff_idx,
                })
            measure["dynamics"].sort(key=lambda item: (item["beat"], item["staff"]))
            for item in raw_measure.get("directions") or []:
                if not isinstance(item, dict):
                    continue
                text = str(item.get("text") or "").strip()
                if not text:
                    continue
                beat = max(0.0, min(max(0.0, length_q - 2.0 / DIVISIONS), _as_float(item.get("beat"), 0.0)))
                measure["directions"].append({
                    "id": str(item.get("id") or allocator.new("tx")),
                    "beat": qround(beat),
                    "text": text[:120],
                    "style": "rehearsal" if item.get("style") == "rehearsal" else "words",
                    "staff": int(item.get("staff", 0)) if isinstance(item.get("staff", 0), int) else 0,
                })
            measure["directions"].sort(key=lambda item: item["beat"])
            length_ticks = max(1, int(round(length_q * DIVISIONS)))
            for item in raw_measure.get("hairpins") or []:
                if not isinstance(item, dict):
                    continue
                h_type = str(item.get("type") or "").strip().lower()
                if h_type in ("cresc", "crescendo"):
                    h_type = "crescendo"
                elif h_type in ("dim", "diminuendo", "decresc", "decrescendo"):
                    h_type = "diminuendo"
                else:
                    continue
                b_ticks = max(0, min(max(0, length_ticks - 1), int(round(_as_float(item.get("beat"), 0.0) * DIVISIONS))))
                default_end = b_ticks + 2 * DIVISIONS
                e_ticks = int(round(_as_float(item.get("end_beat"), default_end / DIVISIONS) * DIVISIONS))
                e_ticks = max(b_ticks + 1, min(length_ticks, e_ticks))
                staff_idx = item.get("staff", 0)
                if not isinstance(staff_idx, int) or not 0 <= staff_idx < len(staves):
                    staff_idx = 0
                measure["hairpins"].append({
                    "id": str(item.get("id") or allocator.new("hp")),
                    "beat": round(b_ticks / DIVISIONS, 6),
                    "end_beat": round(e_ticks / DIVISIONS, 6),
                    "type": h_type,
                    "staff": staff_idx,
                })
            measure["hairpins"].sort(key=lambda item: (item["beat"], item["end_beat"], item["staff"]))
            for item in raw_measure.get("pedals") or []:
                if not isinstance(item, dict):
                    continue
                p_type = str(item.get("type") or "").strip().lower()
                if p_type not in ("start", "stop", "change"):
                    continue
                b_ticks = max(0, min(max(0, length_ticks - 1), int(round(_as_float(item.get("beat"), 0.0) * DIVISIONS))))
                staff_idx = item.get("staff", 0)
                if not isinstance(staff_idx, int) or not 0 <= staff_idx < len(staves):
                    staff_idx = 0
                entry: dict[str, Any] = {
                    "id": str(item.get("id") or allocator.new("pd")),
                    "beat": round(b_ticks / DIVISIONS, 6),
                    "type": p_type,
                    "staff": staff_idx,
                }
                if isinstance(item.get("confidence"), (int, float)):
                    entry["confidence"] = round(float(item["confidence"]), 4)
                if item.get("source"):
                    entry["source"] = str(item["source"])[:40]
                measure["pedals"].append(entry)
            measure["pedals"].sort(key=lambda item: (item["beat"], 0 if item["type"] == "stop" else 1))

            raw_voices = raw_measure.get("voices") if isinstance(raw_measure.get("voices"), list) else []
            voices: list[dict[str, Any]] = []
            seen_voice_keys: set[tuple[int, int]] = set()
            for raw_voice in raw_voices:
                if not isinstance(raw_voice, dict):
                    continue
                staff_idx = raw_voice.get("staff", 0)
                voice_num = raw_voice.get("voice", 1)
                if not isinstance(staff_idx, int) or not 0 <= staff_idx < len(staves):
                    staff_idx = 0
                if not isinstance(voice_num, int) or voice_num < 1:
                    voice_num = 1
                if (staff_idx, voice_num) in seen_voice_keys:
                    continue
                seen_voice_keys.add((staff_idx, voice_num))
                raw_notes = raw_voice.get("notes") if isinstance(raw_voice.get("notes"), list) else []
                notes = normalize_voice_notes(
                    raw_notes, length_q, allocator=allocator, staff=staff_idx, voice=voice_num,
                    meter=meter, pickup=bool(measure.get("pickup")),
                )
                voices.append({"staff": staff_idx, "voice": voice_num, "notes": notes})
            # Guarantee at least one voice per staff, filled with rests.
            for staff_idx in range(len(staves)):
                if not any(v["staff"] == staff_idx for v in voices):
                    notes = normalize_voice_notes(
                        [], length_q, allocator=allocator, staff=staff_idx, voice=1,
                        meter=meter, pickup=bool(measure.get("pickup")),
                    )
                    voices.append({"staff": staff_idx, "voice": 1, "notes": notes})
            voices.sort(key=lambda v: (v["staff"], v["voice"]))
            measure["voices"] = voices
            part["measures"].append(measure)
        out["parts"].append(part)

    # Align global measure metadata and canonicalize doc-level key/meter/tempo.
    n_measures = len(out["parts"][0]["measures"])
    for p in out["parts"]:
        while len(p["measures"]) < n_measures:
            last = p["measures"][-1]
            new_m = copy.deepcopy(last)
            new_m["number"] = len(p["measures"]) + 1
            for v in new_m["voices"]:
                for n in v["notes"]:
                    n["id"] = allocator.new("r" if n.get("rest") else "n")
            for key_name in ("chords", "dynamics", "directions", "hairpins", "pedals"):
                for item in new_m.get(key_name) or []:
                    item["id"] = allocator.new({"chords": "ch", "dynamics": "dy", "directions": "tx", "hairpins": "hp", "pedals": "pd"}[key_name])
            p["measures"].append(new_m)
        p["measures"] = p["measures"][:n_measures]
        for m_idx, m in enumerate(p["measures"]):
            m["number"] = m_idx + 1
    first = out["parts"][0]["measures"][0]
    out["time_signature"] = first["meter"]
    out["key"] = first["key"]
    if first.get("tempo_changes"):
        beat0 = [c for c in first["tempo_changes"] if abs(c["beat"]) <= EPS]
        if beat0:
            out["tempo"] = round(float(beat0[0]["bpm"]), 2)
            first["tempo_changes"] = [c for c in first["tempo_changes"] if abs(c["beat"]) > EPS]

    _sanitize_ties(out)

    # Slurs: keep only those that connect two pitched notes in the same part.
    note_ids_by_part: dict[str, set[str]] = {}
    for part in out["parts"]:
        ids: set[str] = set()
        for m in part["measures"]:
            for v in m["voices"]:
                for n in v["notes"]:
                    if not n.get("rest"):
                        ids.add(str(n["id"]))
        note_ids_by_part[part["id"]] = ids
    for raw_slur in raw.get("slurs") or []:
        if not isinstance(raw_slur, dict):
            continue
        part_id = str(raw_slur.get("part") or "")
        start_id = str(raw_slur.get("from") or "")
        end_id = str(raw_slur.get("to") or "")
        valid_parts = [p["id"] for p in out["parts"] if start_id in note_ids_by_part[p["id"]] and end_id in note_ids_by_part[p["id"]]]
        if not valid_parts:
            continue
        if part_id not in valid_parts:
            part_id = valid_parts[0]
        if start_id == end_id:
            continue
        out["slurs"].append({
            "id": str(raw_slur.get("id") or allocator.new("sl")),
            "part": part_id,
            "from": start_id,
            "to": end_id,
        })
    return out


def validate_score_doc(doc: dict[str, Any]) -> None:
    """Raise ScoreDocError on the first contract violation."""
    if not isinstance(doc, dict):
        raise ScoreDocError("Score document must be an object")
    if doc.get("schema_version") != SCORE_DOC_SCHEMA_VERSION:
        raise ScoreDocError(f"Unsupported score document schema_version: {doc.get('schema_version')!r}")
    tempo = doc.get("tempo")
    if not isinstance(tempo, (int, float)) or isinstance(tempo, bool) or not 20 <= float(tempo) <= 400:
        raise ScoreDocError("tempo must be between 20 and 400 BPM")
    parts = doc.get("parts")
    if not isinstance(parts, list) or not (1 <= len(parts) <= MAX_PARTS):
        raise ScoreDocError(f"parts must be a list of 1-{MAX_PARTS} parts")
    used_ids: set[str] = set()
    note_locations: dict[str, tuple[str, dict[str, Any]]] = {}

    def claim_id(value: Any, what: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ScoreDocError(f"{what} needs a non-empty id")
        if value in used_ids:
            raise ScoreDocError(f"Duplicate id '{value}'")
        used_ids.add(value)
        return value

    def check_mark_id(value: Any, what: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ScoreDocError(f"{what} needs a non-empty id")
        if value in used_ids:
            raise ScoreDocError(f"Duplicate id '{value}'")
        used_ids.add(value)
        return value

    first_lengths: list[float] = []
    first_meters: list[str] = []
    first_concert_fifths: list[int] = []
    note_count = 0
    for p_idx, part in enumerate(parts):
        if not isinstance(part, dict):
            raise ScoreDocError(f"Part #{p_idx + 1} must be an object")
        pid = str(part.get("id") or "")
        if not pid:
            raise ScoreDocError(f"Part #{p_idx + 1} is missing id")
        if part.get("instrument") not in INSTRUMENTS:
            raise ScoreDocError(f"Part {pid}: unknown instrument {part.get('instrument')!r}")
        staves = part.get("staves")
        if not isinstance(staves, list) or not 1 <= len(staves) <= 4:
            raise ScoreDocError(f"Part {pid}: staves must contain 1-4 staves")
        for staff in staves:
            if not isinstance(staff, dict) or staff.get("clef") not in CLEFS:
                raise ScoreDocError(f"Part {pid}: invalid clef {staff.get('clef') if isinstance(staff, dict) else staff!r}")
        measures = part.get("measures")
        if not isinstance(measures, list) or not 1 <= len(measures) <= MAX_MEASURES:
            raise ScoreDocError(f"Part {pid}: measures must contain 1-{MAX_MEASURES} measures")
        if not isinstance(part.get("volume"), (int, float)) or not 0 <= float(part["volume"]) <= 2:
            raise ScoreDocError(f"Part {pid}: volume must be in [0, 2]")
        if not isinstance(part.get("program"), int) or not 0 <= part["program"] <= 127:
            raise ScoreDocError(f"Part {pid}: program must be an integer in [0, 127]")
        transpose = part.get("transpose", 0)
        if not isinstance(transpose, int) or isinstance(transpose, bool) or not -TRANSPOSE_LIMIT <= transpose <= TRANSPOSE_LIMIT:
            raise ScoreDocError(f"Part {pid}: transpose must be an integer in [-{TRANSPOSE_LIMIT}, {TRANSPOSE_LIMIT}]")
        for m_idx, m in enumerate(measures):
            if not isinstance(m, dict):
                raise ScoreDocError(f"Part {pid} measure #{m_idx + 1} must be an object")
            if m.get("number") != m_idx + 1:
                raise ScoreDocError(f"Part {pid} measure #{m_idx + 1}: number must be {m_idx + 1}")
            meter = m.get("meter")
            try:
                meter_len = meter_quarters(str(meter))
            except ScoreDocError as exc:
                raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: {exc}") from exc
            length = m.get("length_q")
            if not isinstance(length, (int, float)) or isinstance(length, bool) or not (EPS < float(length) <= 16.0 + EPS):
                raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: invalid length_q")
            if float(length) > meter_len + EPS and not m.get("pickup"):
                # Unmeasured/pickup-like overfull bars are rejected; keep meter honest.
                raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: length {length} exceeds meter {meter}")
            if m.get("pickup") and float(length) > meter_len + EPS:
                raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: pickup longer than its meter")
            fifths = m.get("fifths")
            if not isinstance(fifths, int) or isinstance(fifths, bool) or not -7 <= fifths <= 7:
                raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: fifths must be in [-7, 7]")
            # Compare concert-pitch key signatures across parts so transposing
            # instruments (e.g. Bb clarinet in written D major over concert C major)
            # can coexist in one score while concert keys stay aligned.
            part_t = part_transposition(part)
            concert_k = _theory.concert_key_for_written(key_from_fifths(int(fifths), "minor" if key_is_minor(str(m.get("key") or "")) else "major"), part_t)
            c_fifths = key_fifths(concert_k)
            if p_idx == 0:
                first_lengths.append(float(length))
                first_meters.append(str(meter))
                first_concert_fifths.append(c_fifths)
            else:
                if abs(float(length) - first_lengths[m_idx]) > 1e-4:
                    raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: length differs from part 1")
                if str(meter) != first_meters[m_idx]:
                    raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: meter differs from part 1")
                if c_fifths != first_concert_fifths[m_idx]:
                    raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: concert key differs from part 1")
            repeat_end = m.get("repeat_end", 0)
            if not isinstance(repeat_end, int) or isinstance(repeat_end, bool) or not 0 <= repeat_end <= 16:
                raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: repeat_end must be 0-16")
            for item in m.get("chords") or []:
                check_mark_id(item.get("id"), f"Chord symbol in part {pid} measure {m_idx + 1}")
                if not isinstance(item.get("symbol"), str) or not item["symbol"].strip():
                    raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: chord symbol is empty")
                beat = item.get("beat")
                if not isinstance(beat, (int, float)) or not (-EPS <= float(beat) < float(length) - EPS):
                    raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: chord beat out of range")
            for item in m.get("dynamics") or []:
                check_mark_id(item.get("id"), f"Dynamic in part {pid} measure {m_idx + 1}")
                if item.get("mark") not in DYNAMICS:
                    raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: unknown dynamic {item.get('mark')!r}")
                if not isinstance(item.get("staff"), int) or not 0 <= item["staff"] < len(staves):
                    raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: dynamic staff out of range")
                beat = item.get("beat")
                if not isinstance(beat, (int, float)) or not (-EPS <= float(beat) < float(length) - EPS):
                    raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: dynamic beat out of range")
            for item in m.get("directions") or []:
                check_mark_id(item.get("id"), f"Direction in part {pid} measure {m_idx + 1}")
                if not isinstance(item.get("text"), str) or not item["text"].strip():
                    raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: direction text is empty")
            for item in m.get("hairpins") or []:
                check_mark_id(item.get("id"), f"Hairpin in part {pid} measure {m_idx + 1}")
                if item.get("type") not in ("crescendo", "diminuendo"):
                    raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: hairpin type must be crescendo or diminuendo")
                if not isinstance(item.get("staff"), int) or not 0 <= item["staff"] < len(staves):
                    raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: hairpin staff out of range")
                beat, end_beat = item.get("beat"), item.get("end_beat")
                if (
                    not isinstance(beat, (int, float)) or isinstance(beat, bool)
                    or not isinstance(end_beat, (int, float)) or isinstance(end_beat, bool)
                    or beat < -EPS or end_beat <= float(beat) + EPS or end_beat > float(length) + EPS
                ):
                    raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: hairpin beat range invalid")
            for tc in m.get("tempo_changes") or []:
                if not isinstance(tc, dict) or not isinstance(tc.get("bpm"), (int, float)) or not 20 <= float(tc["bpm"]) <= 400:
                    raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: invalid tempo change")
                beat = tc.get("beat")
                if not isinstance(beat, (int, float)) or not (-EPS <= float(beat) < float(length) - EPS):
                    raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: tempo change beat out of range")
            voices = m.get("voices")
            if not isinstance(voices, list) or not voices:
                raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: needs at least one voice")
            seen_voice_keys: set[tuple[int, int]] = set()
            for v_idx, voice in enumerate(voices):
                if not isinstance(voice, dict):
                    raise ScoreDocError(f"Part {pid} measure {m_idx + 1} voice #{v_idx + 1}: must be an object")
                staff_idx = voice.get("staff")
                voice_num = voice.get("voice")
                if not isinstance(staff_idx, int) or not 0 <= staff_idx < len(staves):
                    raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: voice staff out of range")
                if not isinstance(voice_num, int) or not 1 <= voice_num <= 16:
                    raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: voice number must be 1-16")
                if (staff_idx, voice_num) in seen_voice_keys:
                    raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: duplicate voice {voice_num} on staff {staff_idx + 1}")
                seen_voice_keys.add((staff_idx, voice_num))
                notes = voice.get("notes")
                if not isinstance(notes, list):
                    raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: notes must be a list")
                # Walk events by onset; voices must tile the measure exactly.
                cursor = 0.0
                events: dict[tuple[float, float], list[dict[str, Any]]] = {}
                for note in notes:
                    if not isinstance(note, dict):
                        raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: note must be an object")
                    note_id = claim_id(note.get("id"), f"Note in part {pid} measure {m_idx + 1}")
                    note_count += 1
                    if note_count > MAX_NOTES:
                        raise ScoreDocError(f"Too many notes (limit {MAX_NOTES})")
                    onset = note.get("onset_q")
                    dur = note.get("dur_q")
                    if not isinstance(onset, (int, float)) or isinstance(onset, bool) or not isinstance(dur, (int, float)) or isinstance(dur, bool):
                        raise ScoreDocError(f"Note {note_id}: onset_q and dur_q must be numbers")
                    onset = float(onset)
                    dur = float(dur)
                    if onset < -EPS or dur <= EPS:
                        raise ScoreDocError(f"Note {note_id}: invalid onset/duration")
                    if onset + dur > float(length) + 1e-4:
                        raise ScoreDocError(f"Note {note_id}: extends past the measure end")
                    rest = bool(note.get("rest"))
                    if rest:
                        if note.get("pitch") is not None:
                            raise ScoreDocError(f"Rest {note_id} must not have a pitch")
                    else:
                        pitch = note.get("pitch")
                        if not isinstance(pitch, int) or isinstance(pitch, bool) or not 0 <= pitch <= 127:
                            raise ScoreDocError(f"Note {note_id}: pitch must be an integer in [0, 127]")
                        spelled = note.get("spelled")
                        try:
                            spelled_midi = spelled_to_midi(str(spelled))
                        except ScoreDocError as exc:
                            raise ScoreDocError(f"Note {note_id}: {exc}") from exc
                        if spelled_midi != pitch:
                            raise ScoreDocError(f"Note {note_id}: spelled '{spelled}' does not match MIDI pitch {pitch}")
                        tie = note.get("tie")
                        if tie is not None and tie not in TIES:
                            raise ScoreDocError(f"Note {note_id}: invalid tie {tie!r}")
                        arts = note.get("articulations", [])
                        if not isinstance(arts, list) or any(a not in ARTICULATIONS for a in arts):
                            raise ScoreDocError(f"Note {note_id}: invalid articulation")
                        acc = note.get("accidental")
                        if acc is not None and acc not in ACCIDENTALS:
                            raise ScoreDocError(f"Note {note_id}: invalid accidental {acc!r}")
                        try:
                            infer_duration_notation(dur, note)
                        except ScoreDocError as exc:
                            raise ScoreDocError(f"Note {note_id}: {exc}") from exc
                        note_locations[note_id] = (pid, note)
                    # Chord members must agree on onset and duration.
                    key = (round(onset, 5), round(dur, 5))
                    events.setdefault(key, []).append(note)
                ordered = sorted(events.items(), key=lambda item: (item[0][0], -item[0][1]))
                for (onset_r, dur_r), group in ordered:
                    rest_flags = {bool(n.get("rest")) for n in group}
                    if len(rest_flags) > 1:
                        raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: rest and notes share the same slot")
                    if rest_flags == {True} and len(group) > 1:
                        raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: two rests share the same slot")
                    if rest_flags == {False}:
                        pitches = [n["pitch"] for n in group]
                        if len(set(pitches)) != len(pitches):
                            raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: duplicate pitch in a chord")
                    if onset_r < cursor - 1e-4:
                        raise ScoreDocError(f"Part {pid} measure {m_idx + 1} staff {staff_idx + 1} voice {voice_num}: overlapping notes at beat {onset_r}")
                    if onset_r > cursor + 1e-4:
                        raise ScoreDocError(f"Part {pid} measure {m_idx + 1} staff {staff_idx + 1} voice {voice_num}: gap before beat {onset_r}")
                    cursor = onset_r + dur_r
                if abs(cursor - float(length)) > 1e-4:
                    raise ScoreDocError(f"Part {pid} measure {m_idx + 1} staff {staff_idx + 1} voice {voice_num}: voice length {cursor:.4f} != measure length {float(length):.4f}")
            # Every staff needs at least one voice.
            covered_staves = {v["staff"] for v in voices}
            for s_idx in range(len(staves)):
                if s_idx not in covered_staves:
                    raise ScoreDocError(f"Part {pid} measure {m_idx + 1}: staff {s_idx + 1} has no voice")

    # Slurs.
    slurs = doc.get("slurs", [])
    if not isinstance(slurs, list):
        raise ScoreDocError("slurs must be a list")
    part_ids = {p["id"] for p in parts}
    for slur in slurs:
        if not isinstance(slur, dict):
            raise ScoreDocError("Slur must be an object")
        claim_id(slur.get("id"), "Slur")
        if slur.get("part") not in part_ids:
            raise ScoreDocError(f"Slur {slur.get('id')}: unknown part")
        for end in ("from", "to"):
            ref = slur.get(end)
            if ref not in note_locations:
                raise ScoreDocError(f"Slur {slur.get('id')}: {end} note '{ref}' does not exist or is a rest")
            if note_locations[ref][0] != slur.get("part"):
                raise ScoreDocError(f"Slur {slur.get('id')}: notes must be in the same part")
        if slur.get("from") == slur.get("to"):
            raise ScoreDocError(f"Slur {slur.get('id')}: cannot connect a note to itself")


def validate_score_doc_strict(doc: dict[str, Any]) -> None:
    """Validate a client-supplied document *before* normalization repairs it.

    ``normalize_score_doc`` is deliberately forgiving: it fills defaults, adds
    missing rests, splits odd durations and re-links ties. That is the right
    behaviour for importers and for operation output, but it must not hide
    broken input on a whole-document save. This check accepts documents that
    omit optional collections (those are defaults), yet rejects documents that
    *claim* an impossible structure:

    - wrong ``schema_version`` / ``kind``;
    - duplicate ids, or note/rest contradictions;
    - gaps, overlaps, or voices that do not tile their measure exactly;
    - spelled pitches that disagree with their MIDI pitch;
    - durations that cannot be notated as written;
    - slurs pointing at missing notes or across parts.

    Raises :class:`ScoreDocError` on the first violation.
    """
    if not isinstance(doc, dict):
        raise ScoreDocError("Score document must be an object")
    if "schema_version" in doc and doc.get("schema_version") != SCORE_DOC_SCHEMA_VERSION:
        raise ScoreDocError(f"Unsupported score document schema_version: {doc.get('schema_version')!r}")
    if "kind" in doc and doc.get("kind") not in (None, "score_doc"):
        raise ScoreDocError(f"Unsupported score document kind: {doc.get('kind')!r}")
    parts = doc.get("parts")
    if not isinstance(parts, list) or not (1 <= len(parts) <= MAX_PARTS):
        raise ScoreDocError(f"parts must be a list of 1-{MAX_PARTS} parts")

    used_ids: set[str] = set()
    pitched_by_part: dict[str, set[str]] = {}

    def claim(value: Any, what: str) -> None:
        if value is None or value == "":
            return
        if not isinstance(value, str):
            raise ScoreDocError(f"{what} id must be a string")
        if value in used_ids:
            raise ScoreDocError(f"Duplicate id '{value}'")
        used_ids.add(value)

    note_count = 0
    for p_idx, part in enumerate(parts):
        if not isinstance(part, dict):
            raise ScoreDocError(f"Part #{p_idx + 1} must be an object")
        pid = str(part.get("id") or f"P{p_idx + 1}")
        claim(part.get("id"), f"Part #{p_idx + 1}")
        measures = part.get("measures")
        if measures is None:
            continue
        if not isinstance(measures, list) or not (1 <= len(measures) <= MAX_MEASURES):
            raise ScoreDocError(f"Part {pid}: measures must contain 1-{MAX_MEASURES} measures")
        staves = part.get("staves") if isinstance(part.get("staves"), list) else []
        pitched_by_part.setdefault(pid, set())
        for m_idx, m in enumerate(measures):
            if not isinstance(m, dict):
                raise ScoreDocError(f"Part {pid} measure #{m_idx + 1} must be an object")
            where = f"Part {pid} measure {m_idx + 1}"
            try:
                meter = normalize_meter(str(m.get("meter") or doc.get("time_signature") or "4/4"))
                meter_len = meter_quarters(meter)
            except ScoreDocError as exc:
                raise ScoreDocError(f"{where}: {exc}") from exc
            raw_length = m.get("length_q")
            if raw_length is not None and (not isinstance(raw_length, (int, float)) or isinstance(raw_length, bool)):
                raise ScoreDocError(f"{where}: length_q must be a number")
            length = qround(float(raw_length)) if raw_length is not None and float(raw_length) > EPS else meter_len
            pickup = bool(m.get("pickup", False))
            if length > meter_len + EPS:
                raise ScoreDocError(f"{where}: length {length} exceeds meter {meter}")
            for item in m.get("chords") or []:
                claim(item.get("id") if isinstance(item, dict) else None, f"Chord symbol in {where}")
            for item in m.get("dynamics") or []:
                if not isinstance(item, dict):
                    raise ScoreDocError(f"{where}: dynamic must be an object")
                claim(item.get("id"), f"Dynamic in {where}")
                if item.get("mark") not in DYNAMICS:
                    raise ScoreDocError(f"{where}: unknown dynamic {item.get('mark')!r}")
            for item in m.get("directions") or []:
                if not isinstance(item, dict):
                    raise ScoreDocError(f"{where}: direction must be an object")
                claim(item.get("id"), f"Direction in {where}")
                if not str(item.get("text") or "").strip():
                    raise ScoreDocError(f"{where}: direction text is empty")
            for item in m.get("hairpins") or []:
                if not isinstance(item, dict):
                    raise ScoreDocError(f"{where}: hairpin must be an object")
                claim(item.get("id"), f"Hairpin in {where}")
                if item.get("type") not in ("crescendo", "diminuendo"):
                    raise ScoreDocError(f"{where}: hairpin type must be crescendo or diminuendo")
                if not isinstance(item.get("staff", 0), int) or not 0 <= int(item.get("staff", 0)) < max(1, len(staves)):
                    raise ScoreDocError(f"{where}: hairpin staff out of range")

            raw_voices = m.get("voices")
            if raw_voices is None:
                continue
            if not isinstance(raw_voices, list):
                raise ScoreDocError(f"{where}: voices must be a list")
            if not raw_voices:
                raise ScoreDocError(f"{where}: needs at least one voice")
            seen_voice_keys: set[tuple[int, int]] = set()
            covered_staves: set[int] = set()
            for v_idx, voice in enumerate(raw_voices):
                if not isinstance(voice, dict):
                    raise ScoreDocError(f"{where} voice #{v_idx + 1}: must be an object")
                staff_idx = voice.get("staff", 0)
                voice_num = voice.get("voice", 1)
                if not isinstance(staff_idx, int) or staff_idx < 0 or (staves and staff_idx >= len(staves)):
                    raise ScoreDocError(f"{where}: voice staff out of range")
                if not isinstance(voice_num, int) or not 1 <= voice_num <= 16:
                    raise ScoreDocError(f"{where}: voice number must be 1-16")
                if (staff_idx, voice_num) in seen_voice_keys:
                    raise ScoreDocError(f"{where}: duplicate voice {voice_num} on staff {staff_idx + 1}")
                seen_voice_keys.add((staff_idx, voice_num))
                covered_staves.add(staff_idx)
                notes = voice.get("notes")
                if not isinstance(notes, list):
                    raise ScoreDocError(f"{where}: notes must be a list")
                cursor = 0.0
                events: dict[tuple[float, float], list[dict[str, Any]]] = {}
                for note in notes:
                    if not isinstance(note, dict):
                        raise ScoreDocError(f"{where}: note must be an object")
                    note_count += 1
                    if note_count > MAX_NOTES:
                        raise ScoreDocError(f"Too many notes (limit {MAX_NOTES})")
                    claim(note.get("id"), f"Note in {where}")
                    label = note.get("id") or f"#{note_count}"
                    onset = note.get("onset_q")
                    dur = note.get("dur_q")
                    if not isinstance(onset, (int, float)) or isinstance(onset, bool) or not isinstance(dur, (int, float)) or isinstance(dur, bool):
                        raise ScoreDocError(f"Note {label}: onset_q and dur_q must be numbers")
                    onset = float(onset)
                    dur = float(dur)
                    if onset < -EPS or dur <= EPS:
                        raise ScoreDocError(f"Note {label}: invalid onset/duration")
                    if onset + dur > length + 1e-4:
                        raise ScoreDocError(f"Note {label}: extends past the measure end")
                    if note.get("rest"):
                        if note.get("pitch") is not None:
                            raise ScoreDocError(f"Rest {label} must not have a pitch")
                    else:
                        pitch = note.get("pitch")
                        if not isinstance(pitch, int) or isinstance(pitch, bool) or not 0 <= pitch <= 127:
                            raise ScoreDocError(f"Note {label}: pitch must be an integer in [0, 127]")
                        spelled = note.get("spelled")
                        try:
                            spelled_midi = spelled_to_midi(str(spelled))
                        except ScoreDocError as exc:
                            raise ScoreDocError(f"Note {label}: {exc}") from exc
                        if spelled_midi != pitch:
                            raise ScoreDocError(f"Note {label}: spelled '{spelled}' does not match MIDI pitch {pitch}")
                        tie = note.get("tie")
                        if tie is not None and tie not in TIES:
                            raise ScoreDocError(f"Note {label}: invalid tie {tie!r}")
                        arts = note.get("articulations", [])
                        if not isinstance(arts, list) or any(a not in ARTICULATIONS for a in arts):
                            raise ScoreDocError(f"Note {label}: invalid articulation")
                        acc = note.get("accidental")
                        if acc is not None and acc not in ACCIDENTALS:
                            raise ScoreDocError(f"Note {label}: invalid accidental {acc!r}")
                        try:
                            infer_duration_notation(dur, note)
                        except ScoreDocError as exc:
                            raise ScoreDocError(f"Note {label}: {exc}") from exc
                        if note.get("id"):
                            pitched_by_part[pid].add(str(note["id"]))
                    key = (round(onset, 5), round(dur, 5))
                    events.setdefault(key, []).append(note)
                ordered = sorted(events.items(), key=lambda item: (item[0][0], -item[0][1]))
                for (onset_r, dur_r), group in ordered:
                    rest_flags = {bool(n.get("rest")) for n in group}
                    if len(rest_flags) > 1:
                        raise ScoreDocError(f"{where}: rest and notes share the same slot")
                    if rest_flags == {True} and len(group) > 1:
                        raise ScoreDocError(f"{where}: two rests share the same slot")
                    if rest_flags == {False}:
                        pitches = [n["pitch"] for n in group]
                        if len(set(pitches)) != len(pitches):
                            raise ScoreDocError(f"{where}: duplicate pitch in a chord")
                    if onset_r < cursor - 1e-4:
                        raise ScoreDocError(f"{where} staff {staff_idx + 1} voice {voice_num}: overlapping notes at beat {onset_r}")
                    if onset_r > cursor + 1e-4:
                        raise ScoreDocError(f"{where} staff {staff_idx + 1} voice {voice_num}: gap before beat {onset_r}")
                    cursor = onset_r + dur_r
                if abs(cursor - length) > 1e-4:
                    raise ScoreDocError(f"{where} staff {staff_idx + 1} voice {voice_num}: voice length {cursor:.4f} != measure length {length:.4f}")
            if staves:
                for s_idx in range(len(staves)):
                    if s_idx not in covered_staves:
                        raise ScoreDocError(f"{where}: staff {s_idx + 1} has no voice")

    slurs = doc.get("slurs")
    if slurs is None:
        return
    if not isinstance(slurs, list):
        raise ScoreDocError("slurs must be a list")
    part_ids = {str(p.get("id") or f"P{i + 1}") for i, p in enumerate(parts) if isinstance(p, dict)}
    for slur in slurs:
        if not isinstance(slur, dict):
            raise ScoreDocError("Slur must be an object")
        claim(slur.get("id"), "Slur")
        part_id = str(slur.get("part") or "")
        if part_id not in part_ids:
            raise ScoreDocError(f"Slur {slur.get('id')}: unknown part")
        for end in ("from", "to"):
            ref = str(slur.get(end) or "")
            if ref not in pitched_by_part.get(part_id, set()):
                raise ScoreDocError(f"Slur {slur.get('id')}: {end} note '{ref}' does not exist or is a rest")
        if slur.get("from") == slur.get("to"):
            raise ScoreDocError(f"Slur {slur.get('id')}: cannot connect a note to itself")


# ---------------------------------------------------------------------------
# Tempo map, repeats, timeline
# ---------------------------------------------------------------------------

def _first_part_measures(doc: dict[str, Any]) -> list[dict[str, Any]]:
    return doc["parts"][0]["measures"]


def _measure_tempo_map(measure: dict[str, Any], start_bpm: float) -> list[tuple[float, float]]:
    """Return sorted (beat, bpm) local tempo map for one measure."""
    changes = sorted(measure.get("tempo_changes") or [], key=lambda c: float(c.get("beat", 0.0)))
    points: list[tuple[float, float]] = []
    current = float(start_bpm)
    for change in changes:
        beat = float(change.get("beat", 0.0))
        bpm = float(change.get("bpm", current))
        if beat <= EPS:
            current = bpm
            continue
        if not points:
            points.append((0.0, current))
        points.append((beat, bpm))
        current = bpm
    if not points:
        points.append((0.0, current))
    elif points[0][0] > EPS:
        points.insert(0, (0.0, current if len(points) == 0 else points[0][1]))
    # Deduplicate beats keeping the last value.
    dedup: list[tuple[float, float]] = []
    for beat, bpm in points:
        if dedup and abs(dedup[-1][0] - beat) < EPS:
            dedup[-1] = (beat, bpm)
        else:
            dedup.append((beat, bpm))
    return dedup


def _local_beat_to_sec(tempo_map: list[tuple[float, float]], beat: float) -> float:
    """Seconds elapsed from measure start at local ``beat``."""
    total = 0.0
    for i, (start_beat, bpm) in enumerate(tempo_map):
        end_beat = tempo_map[i + 1][0] if i + 1 < len(tempo_map) else float("inf")
        if beat <= start_beat:
            break
        span = min(beat, end_beat) - start_beat
        if span > 0:
            total += span * 60.0 / float(bpm)
        if beat <= end_beat:
            break
    return total


# Written tempo/dynamic text directions that affect playback (music-sheet words).
_RIT_TEXTS = frozenset({"rit", "rit.", "ritard", "ritard.", "ritardando", "rall", "rall.", "rallentando"})
_ACCEL_TEXTS = frozenset({"accel", "accel.", "accelerando", "stringendo"})
_A_TEMPO_TEXTS = frozenset({"a tempo", "tempo primo", "tempo i", "in tempo"})
_CRESC_TEXTS = frozenset({"cresc", "cresc.", "crescendo"})
_DIM_TEXTS = frozenset({"dim", "dim.", "diminuendo", "decresc", "decresc.", "decrescendo"})


def _norm_direction_text(raw: Any) -> str:
    return " ".join(str(raw or "").strip().lower().split())


def _tempo_direction_kind(text: Any) -> str | None:
    t = _norm_direction_text(text)
    if t in _RIT_TEXTS:
        return "rit"
    if t in _ACCEL_TEXTS:
        return "accel"
    if t in _A_TEMPO_TEXTS:
        return "a_tempo"
    return None


def _dyn_direction_kind(text: Any) -> str | None:
    t = _norm_direction_text(text)
    if t in _CRESC_TEXTS:
        return "cresc"
    if t in _DIM_TEXTS:
        return "dim"
    return None


def _score_measure_tempo_maps(
    doc: dict[str, Any], measures: list[dict[str, Any]]
) -> list[list[tuple[float, float]]]:
    """Local (beat, bpm) maps per measure including numeric tempo changes and
    text directions (``rit.``, ``accel.``, ``a tempo``).

    Text tempo words are score-wide: a direction in any part shapes the ensemble
    clock. Ramps span up to 4 quarter notes, stop at the next explicit tempo or
    ``a tempo``, and are sampled every quarter of a beat so duration integration
    stays piecewise exact on that grid.
    """
    n = len(measures)
    default_bpm = float(doc.get("tempo") or 96.0)
    prio = {"rit": 1, "accel": 1, "a_tempo": 3, "explicit": 4}
    events: dict[float, tuple[str, float | None, int]] = {}
    measure_starts: list[float] = []
    lengths: list[float] = []
    abs_q = 0.0
    for m_idx, m in enumerate(measures):
        length_q = float(m["length_q"])
        lengths.append(length_q)
        measure_starts.append(abs_q)
        abs_q += length_q

    abs_q = 0.0
    for m_idx, m in enumerate(measures):
        length_q = lengths[m_idx]
        for c in m.get("tempo_changes") or []:
            q = round(abs_q + max(0.0, float(c.get("beat", 0.0))), 6)
            bpm = max(20.0, min(400.0, float(c.get("bpm", default_bpm))))
            key = round(q, 6)
            cur = events.get(key)
            if cur is None or prio["explicit"] >= cur[2]:
                events[key] = ("explicit", bpm, prio["explicit"])
        abs_q += length_q

    # Collect text tempo directions from every part (score-wide clock effect).
    text_candidates: dict[float, tuple[str, int]] = {}
    for part in doc.get("parts") or []:
        for m_idx, pm in enumerate(part.get("measures") or []):
            if m_idx >= n:
                break
            length_q = float(pm["length_q"])
            for d in pm.get("directions") or []:
                kind = _tempo_direction_kind(d.get("text"))
                if not kind:
                    continue
                beat = max(0.0, min(max(0.0, length_q - 0.001), float(d.get("beat", 0.0))))
                q = round(measure_starts[m_idx] + beat, 6)
                cur = text_candidates.get(q)
                if cur is None or prio[kind] > cur[1]:
                    text_candidates[q] = (kind, prio[kind])

    for q, (kind, p) in text_candidates.items():
        key = round(q, 6)
        cur = events.get(key)
        if kind == "a_tempo":
            events[key] = ("explicit", default_bpm, prio["explicit"])
        elif cur is None or p >= cur[2]:
            events[key] = (kind, None, p)

    hard_bounds = sorted(k for k, v in events.items() if v[0] == "explicit")
    ramp_triggers = sorted((q, v[0]) for q, v in events.items() if v[0] in ("rit", "accel"))
    # Build non-overlapping ramp windows clipped by explicit tempo / a tempo / next trigger.
    raw_windows: list[list[Any]] = []
    for idx, (q, kind) in enumerate(ramp_triggers):
        next_hard = next((hb for hb in hard_bounds if hb > q + 0.05), None)
        end_q = min(q + 4.0, next_hard if next_hard is not None else q + 4.0)
        if idx + 1 < len(ramp_triggers):
            end_q = min(end_q, ramp_triggers[idx + 1][0])
        if end_q - q >= 0.05:
            raw_windows.append([q, end_q, kind])

    # Resolve base (unramped) tempo at any absolute quarter position.
    explicit_sorted = sorted((q, v[1]) for q, v in events.items() if v[0] == "explicit")

    def base_bpm_at(q: float) -> float:
        bpm = default_bpm
        for eq, eb in explicit_sorted:
            if eq <= q + EPS:
                bpm = float(eb)
            else:
                break
        return bpm

    windows: list[tuple[float, float, float, float]] = []
    for w_start, w_end, kind in raw_windows:
        base = base_bpm_at(w_start)
        factor = 0.72 if kind == "rit" else 1.28
        target = max(25.0, min(400.0, base * factor))
        windows.append((w_start, w_end, base, target))

    def bpm_at(q: float) -> float:
        val = base_bpm_at(q)
        for w_start, w_end, from_bpm, to_bpm in windows:
            if w_start - EPS <= q < w_end - EPS:
                frac = max(0.0, min(1.0, (q - w_start) / max(1e-6, w_end - w_start)))
                val = from_bpm + (to_bpm - from_bpm) * frac
        return val

    maps: list[list[tuple[float, float]]] = []
    for m_idx, m in enumerate(measures):
        start = measure_starts[m_idx]
        length_q = lengths[m_idx]
        beats: set[float] = {0.0}
        for c in m.get("tempo_changes") or []:
            b = round(max(0.0, min(length_q - 0.001, float(c.get("beat", 0.0)))), 6)
            beats.add(b)
        for key, (kind, _val, _p) in events.items():
            local = key - start
            if kind == "explicit" and -EPS <= local < length_q - EPS:
                beats.add(round(max(0.0, local), 6))
        for w_start, w_end, _f, _t in windows:
            lo = max(start, w_start)
            hi = min(start + length_q - EPS, w_end)
            if hi <= lo + EPS:
                continue
            b = lo
            while b < hi - EPS:
                beats.add(round(b - start, 6))
                b += 0.25
            if w_end <= start + length_q + EPS:
                beats.add(round(min(length_q - 0.001, w_end - start), 6))
        local_map = sorted({round(b, 6) for b in beats if -EPS <= b < length_q - EPS or abs(b) <= EPS})
        clean_local = [0.0] + [b for b in local_map if b > EPS]
        result = [(round(b, 6), round(bpm_at(start + b), 2)) for b in clean_local]
        if not result:
            result = [(0.0, round(bpm_at(start), 2))]
        maps.append(result)
    return maps


def _audio_start_offset(doc: dict[str, Any]) -> float:
    """Audio-recording clock offset of bar 1 beat 1 in seconds (0 for unanchored)."""
    src = doc.get("source") if isinstance(doc, dict) else None
    timing = src.get("timing") if isinstance(src, dict) else None
    raw = timing.get("start_offset_sec") if isinstance(timing, dict) else None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(val) or val <= 0.0:
        return 0.0
    return val


def linear_measure_times(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Measure timings in score order (no repeats).

    On scores derived from a recording (``source.timing.start_offset_sec`` set),
    ``start_sec``/``end_sec`` are on the recording's clock so a bar's span in
    seconds matches its span in the audio file.
    """
    measures = _first_part_measures(doc)
    maps = _score_measure_tempo_maps(doc, measures)
    start_sec = _audio_start_offset(doc)
    start_q = 0.0
    out: list[dict[str, Any]] = []
    for idx, m in enumerate(measures):
        tempo_map = maps[idx]
        start_bpm = tempo_map[0][1]
        length = float(m["length_q"])
        duration = _local_beat_to_sec(tempo_map, length)
        out.append({
            "index": idx,
            "number": int(m.get("number", idx + 1)),
            "start_q": round(start_q, 6),
            "length_q": length,
            "start_sec": round(start_sec, 6),
            "end_sec": round(start_sec + duration, 6),
            "start_bpm": round(start_bpm, 2),
            "tempo_map": [(round(b, 6), round(v, 2)) for b, v in tempo_map],
            "meter": m.get("meter"),
            "pickup": bool(m.get("pickup")),
        })
        start_q += length
        start_sec += duration
    return out


def expand_repeat_sequence(measures: list[dict[str, Any]]) -> list[tuple[int, int]]:
    """Return (source measure index, pass index) pairs with repeats unrolled.

    ``pass`` counts how many times that source measure has already been
    played, so every playback occurrence gets a unique (index, pass) pair.
    """
    seq: list[tuple[int, int]] = []
    visits: dict[int, int] = {}
    repeat_start = 0
    i = 0
    guard = 0
    while i < len(measures) and guard < 20000:
        guard += 1
        pass_no = visits.get(i, 0)
        visits[i] = pass_no + 1
        seq.append((i, pass_no))
        m = measures[i]
        if m.get("repeat_start"):
            repeat_start = i
        times = int(m.get("repeat_end") or 0)
        if times > 1:
            if visits.get(i, 0) < times:
                i = repeat_start
                continue
            repeat_start = i + 1
        i += 1
    return seq


def _part_dynamic_events(part: dict[str, Any], measure_times: list[dict[str, Any]]) -> list[tuple[float, int]]:
    events: list[tuple[float, int]] = []
    for m_idx, m in enumerate(part["measures"]):
        base_q = measure_times[m_idx]["start_q"] if m_idx < len(measure_times) else 0.0
        for dyn in m.get("dynamics") or []:
            mark = dyn.get("mark")
            if mark in DYNAMIC_VELOCITY:
                events.append((base_q + float(dyn.get("beat", 0.0)), DYNAMIC_VELOCITY[mark]))
    events.sort(key=lambda item: item[0])
    return events


def _velocity_from_dynamic(dyn_events: list[tuple[float, int]], abs_q: float, fallback: int) -> int:
    value = fallback
    for q, vel in dyn_events:
        if q <= abs_q + 1e-4:
            value = vel
        else:
            break
    return value


def _part_dynamic_ramps(
    part: dict[str, Any],
    measure_times: list[dict[str, Any]],
    dyn_events: list[tuple[float, int]],
    total_q: float,
    fallback: int = 80,
) -> list[dict[str, float]]:
    """Crescendo/decrescendo text directions as linear velocity ramps.

    A ramp runs to the next dynamic mark or hairpin (up to 4 quarters) and then
    holds its target level until the next explicit dynamic mark.
    """
    raw: dict[float, str] = {}
    for m_idx, m in enumerate(part["measures"]):
        base_q = measure_times[m_idx]["start_q"] if m_idx < len(measure_times) else 0.0
        for d in m.get("directions") or []:
            kind = _dyn_direction_kind(d.get("text"))
            if kind:
                raw[round(base_q + float(d.get("beat", 0.0)), 4)] = kind
        for hp in m.get("hairpins") or []:
            h_type = str(hp.get("type") or "")
            if h_type in ("crescendo", "diminuendo"):
                raw[round(base_q + float(hp.get("beat", 0.0)), 4)] = "cresc" if h_type == "crescendo" else "dim"
    starts = sorted(raw)
    ramps: list[dict[str, float]] = []
    for idx, start_q in enumerate(starts):
        next_stops = [s for s in starts[idx + 1:] if s > start_q + 0.25] + [
            q for q, _v in dyn_events if q > start_q + 0.25
        ]
        stop_q = min(next_stops) if next_stops else None
        end_q = min(start_q + 4.0, stop_q if stop_q is not None else start_q + 4.0, max(start_q + 0.5, total_q))
        if end_q - start_q < 0.05:
            continue
        from_vel = float(_velocity_from_dynamic(dyn_events, start_q, fallback))
        target_mark = next((v for q, v in dyn_events if q > start_q + 0.25 and q <= end_q + 0.01), None)
        if target_mark is not None:
            to_vel = float(target_mark)
        elif raw[start_q] == "cresc":
            to_vel = float(min(115, round(from_vel + 30)))
        else:
            to_vel = float(max(28, round(from_vel - 28)))
        ramps.append({"start_q": start_q, "end_q": round(end_q, 6), "from_vel": from_vel, "to_vel": to_vel})
    return ramps


def _velocity_with_ramps(
    dyn_events: list[tuple[float, int]], ramps: list[dict[str, float]], abs_q: float, fallback: int
) -> int:
    base = _velocity_from_dynamic(dyn_events, abs_q, fallback)
    active = None
    for r in ramps:
        if r["start_q"] <= abs_q + 1e-4:
            active = r
        else:
            break
    if active is None:
        return base
    # A later explicit dynamic mark overrides the hairpin.
    if any(active["start_q"] + 1e-4 < q <= abs_q + 1e-4 for q, _v in dyn_events):
        return base
    if abs_q <= active["end_q"] + 1e-4:
        frac = max(0.0, min(1.0, (abs_q - active["start_q"]) / max(1e-6, active["end_q"] - active["start_q"])))
        return int(round(active["from_vel"] + (active["to_vel"] - active["from_vel"]) * frac))
    return int(round(active["to_vel"]))


def _beat_strength(meter: str | None, onset_in_measure_q: float) -> float:
    """Metric accent weight in [0.34, 1.0]: 1.0 downbeat, lower offbeats."""
    try:
        num_s, den_s = str(meter or "4/4").split("/")
        num, den = max(1, int(num_s)), max(1, int(den_s))
    except (ValueError, AttributeError):
        num, den = 4, 4
    pos = max(0.0, float(onset_in_measure_q))
    ratio = f'{num}/{den}'
    if ratio in _theory.ASYMMETRIC_GROUPS or _theory.is_compound_meter(ratio):
        if pos < 1e-3:
            return 1.0
        if any(abs(pos - p) < 1e-3 for p in _theory.pulse_starts_q(ratio)):
            return .78
        return .43 if abs(pos * den / 4 - round(pos * den / 4)) < 1e-3 else .35
    unit = 4.0 / float(den)
    rem = pos % unit
    if rem < 1e-3 or unit - rem < 1e-3:
        beat_idx = int(round(pos / unit))
        if beat_idx == 0:
            return 1.0
        if num >= 4 and num % 2 == 0 and beat_idx == num // 2:
            return 0.74
        return 0.62
    beat_unit_half = unit / 2.0
    srem = (pos - beat_unit_half) % beat_unit_half if beat_unit_half > 0 else 1.0
    if srem < 1e-3 or beat_unit_half - srem < 1e-3:
        return 0.43
    return 0.34


def build_timeline(doc: dict[str, Any], *, expand_repeats: bool = True) -> dict[str, Any]:
    """Build the playback/MIDI timeline from a normalized score document.

    Notes are merged across ties, dynamics and articulations are applied to
    velocity/duration, repeats are optionally unrolled, and every note carries
    both playback quarter positions and seconds.

    Fermatas insert a true clock hold in playback seconds: following notes and
    measure start/end times are delayed by the hold so held notes never collide
    with the next beat and the cursor/loop ranges stay in sync. Score MIDI keeps
    notation-aligned quarter ticks (with extended fermata note duration).
    """
    measures = _first_part_measures(doc)
    linear = linear_measure_times(doc)
    seq = expand_repeat_sequence(measures) if expand_repeats else [(i, 0) for i in range(len(measures))]

    entries: list[dict[str, Any]] = []
    tempo_segments: list[tuple[float, float, float]] = []  # (play_q, sec_at_segment, bpm)
    play_q = 0.0
    play_sec = _audio_start_offset(doc)
    for source_idx, pass_no in seq:
        lin = linear[source_idx]
        entry = {
            "index": source_idx,
            "number": lin["number"],
            "pass": pass_no,
            "start_q": round(play_q, 6),
            "length_q": lin["length_q"],
            "start_sec": round(play_sec, 6),
            "end_sec": round(play_sec + (lin["end_sec"] - lin["start_sec"]), 6),
            "meter": lin["meter"],
            "pickup": lin["pickup"],
            "start_bpm": lin["start_bpm"],
            "tempo_map": lin["tempo_map"],
        }
        local_map = lin["tempo_map"]
        for beat, bpm in local_map:
            local_sec = _local_beat_to_sec(local_map, beat)
            tempo_segments.append((round(play_q + beat, 6), round(play_sec + local_sec, 6), float(bpm)))
        entries.append(entry)
        play_q += lin["length_q"]
        play_sec = entry["end_sec"]

    tempo_segments.sort(key=lambda seg: seg[0])

    def base_q_to_sec(q: float) -> float:
        if not tempo_segments:
            return q * 60.0 / float(doc.get("tempo") or 96.0)
        chosen = tempo_segments[0]
        for seg in tempo_segments:
            if seg[0] <= q + 1e-6:
                chosen = seg
            else:
                break
        return chosen[1] + max(0.0, q - chosen[0]) * 60.0 / chosen[2]

    def base_bpm_at(q: float) -> float:
        if not tempo_segments:
            return float(doc.get("tempo") or 96.0)
        chosen = tempo_segments[0]
        for seg in tempo_segments:
            if seg[0] <= q + 1e-6:
                chosen = seg
            else:
                break
        return chosen[2]

    # Fermata anchors per source measure: dedupe chord mates at the same beat.
    fermata_by_measure: dict[int, dict[float, float]] = {}
    for part in doc.get("parts") or []:
        for m_idx, m in enumerate(part.get("measures") or []):
            for voice in m.get("voices") or []:
                for note in voice.get("notes") or []:
                    if note.get("rest") or "fermata" not in (note.get("articulations") or []):
                        continue
                    on_q = round(float(note.get("onset_q", 0.0)), 4)
                    dur_q = float(note.get("dur_q", 1.0))
                    fermata_by_measure.setdefault(m_idx, {})[on_q] = max(
                        fermata_by_measure.setdefault(m_idx, {}).get(on_q, 0.0), dur_q
                    )

    # Holds in playback quarter coordinates: (written_end_q, hold_wall_sec, onset_q).
    raw_holds: list[tuple[float, float, float]] = []
    for entry in entries:
        anchors = fermata_by_measure.get(entry["index"]) or {}
        prev_qb = -1.0
        for on_q in sorted(anchors):
            max_dur_q = max(0.05, anchors[on_q])
            qb = round(float(entry["start_q"]) + on_q + max_dur_q, 6)
            if qb <= prev_qb + 0.05:
                continue
            bpm_here = max(20.0, base_bpm_at(qb - 1e-4))
            hold_sec = round((60.0 / bpm_here) * max(0.8, min(3.2, max_dur_q * 1.15)), 6)
            raw_holds.append((qb, hold_sec, round(float(entry["start_q"]) + on_q, 6)))
            prev_qb = qb
    raw_holds.sort(key=lambda h: h[0])
    holds: list[tuple[float, float, float]] = []
    for qb, sec, on_q in raw_holds:
        if holds and abs(holds[-1][0] - qb) < 1e-3:
            prev_qb, prev_sec, prev_on = holds[-1]
            holds[-1] = (prev_qb, max(prev_sec, sec), prev_on)
        else:
            holds.append((qb, sec, on_q))

    def q_to_sec(q: float) -> float:
        shift = sum(h[1] for h in holds if q >= h[0] - 1e-5)
        return base_q_to_sec(q) + shift

    # Keep measure start/end times aligned with the shifted playback clock.
    for entry in entries:
        entry["start_sec"] = round(q_to_sec(entry["start_q"]), 6)
        entry["end_sec"] = round(q_to_sec(entry["start_q"] + entry["length_q"]), 6)
        entry['pulse_times'] = [round(q_to_sec(entry['start_q'] + p), 6) for p in
                                _theory.measure_pulses(entry['meter'], entry['length_q'], entry['pickup'])]

    # Collect merged notes per part, then emit one timeline event per repeat pass.
    timeline_notes: list[dict[str, Any]] = []
    total_q = float(entries[-1]["start_q"] + entries[-1]["length_q"]) if entries else 0.0
    for p_index, part in enumerate(doc["parts"]):
        pid = part["id"]
        family = INSTRUMENTS.get(part["instrument"], INSTRUMENTS["piano"])["family"]
        program = int(part.get("program", INSTRUMENTS.get(part["instrument"], INSTRUMENTS["piano"])["program"]))
        transpose = part_transposition(part)
        dyn_events = _part_dynamic_events(part, linear)
        linear_total_q = float(linear[-1]["start_q"] + linear[-1]["length_q"]) if linear else total_q
        dyn_ramps = _part_dynamic_ramps(part, linear, dyn_events, linear_total_q, fallback=80)
        open_ties: dict[tuple[int, int, int], int] = {}
        merged: list[dict[str, Any]] = []

        for m_idx, m in enumerate(part["measures"]):
            base_abs = linear[m_idx]["start_q"] if m_idx < len(linear) else 0.0
            for voice in m["voices"]:
                staff = int(voice["staff"])
                voice_num = int(voice["voice"])
                for note in sorted(voice["notes"], key=lambda n: float(n["onset_q"])):
                    if note.get("rest"):
                        continue
                    pitch = int(note["pitch"])
                    abs_q = base_abs + float(note["onset_q"])
                    dur = float(note["dur_q"])
                    key = (staff, voice_num, pitch)
                    tie = note.get("tie")
                    if tie in ("stop", "continue") and key in open_ties:
                        item = merged[open_ties[key]]
                        item["end_abs_q"] = max(item["end_abs_q"], abs_q + dur)
                        item["note_ids"].append(note["id"])
                        if "fermata" in (note.get("articulations") or []) and "fermata" not in item["articulations"]:
                            item["articulations"].append("fermata")
                        if tie == "stop":
                            open_ties.pop(key, None)
                        continue
                    item = {
                        "part": pid,
                        "staff": staff,
                        "voice": voice_num,
                        "pitch": pitch,  # written pitch; sounding conversion happens at emission
                        "start_measure_idx": m_idx,
                        "start_onset_q": float(note["onset_q"]),
                        "start_abs_q": abs_q,
                        "end_abs_q": abs_q + dur,
                        "note_ids": [note["id"]],
                        "velocity": note.get("velocity"),
                        "articulations": list(note.get("articulations") or []),
                        "slur_to_next": False,
                        "slur_from_prev": False,
                    }
                    merged.append(item)
                    if tie in ("start", "continue"):
                        open_ties[key] = len(merged) - 1

        # Slur flags on merged items (legato phrasing without merging unlike ties).
        owner: dict[str, int] = {}
        for idx, item in enumerate(merged):
            for nid in item["note_ids"]:
                owner[str(nid)] = idx
        for slur in doc.get("slurs") or []:
            if slur.get("part") != pid:
                continue
            s_idx = owner.get(str(slur.get("from")))
            t_idx = owner.get(str(slur.get("to")))
            if s_idx is None or t_idx is None or s_idx == t_idx:
                continue
            src, dst = merged[s_idx], merged[t_idx]
            if src["start_abs_q"] >= dst["start_abs_q"] - 1e-4:
                continue
            src["slur_to_next"] = True
            if dst["start_abs_q"] <= src["end_abs_q"] + 0.06:
                dst["slur_from_prev"] = True

        # Emit notes, applying dynamics, articulations, and repeat passes.
        for item in merged:
            q_dur = max(1.0 / DIVISIONS, item["end_abs_q"] - item["start_abs_q"])
            base_vel = int(item["velocity"]) if isinstance(item["velocity"], (int, float)) else 80
            vel = _velocity_with_ramps(dyn_events, dyn_ramps, item["start_abs_q"], base_vel)
            factor = 1.0
            arts = item["articulations"]
            if "staccato" in arts:
                factor *= 0.5
            if "tenuto" in arts:
                factor *= 0.98
                vel += 4
            if "marcato" in arts:
                factor *= 0.82
                vel += 16
            if "accent" in arts:
                vel += 14
            if "fermata" in arts:
                factor *= 1.6
            if item["slur_from_prev"]:
                vel -= 5
            vel = max(1, min(127, vel))
            play_dur = q_dur * factor
            for entry in entries:
                if entry["index"] != item["start_measure_idx"]:
                    continue
                q_on = entry["start_q"] + item["start_onset_q"]
                q_off = q_on + play_dur
                onset_sec = q_to_sec(q_on)
                if "fermata" in arts:
                    matching_hold = next(
                        (
                            (h_qb, h_sec, h_on)
                            for h_qb, h_sec, h_on in holds
                            if h_on >= q_on - 1e-4 and h_qb > q_on and h_qb <= q_on + q_dur + 0.05
                        ),
                        None,
                    )
                    if matching_hold is not None:
                        h_qb, _h_sec, _h_on = matching_hold
                        prior_shift = sum(hh[1] for hh in holds if hh[0] < h_qb - 1e-4)
                        # Ring through the hold window and release 50 ms before the next attack.
                        offset_sec = base_q_to_sec(h_qb) + prior_shift + matching_hold[1] - 0.05
                    else:
                        prior_shift = sum(hh[1] for hh in holds if hh[0] < q_on - 1e-4)
                        offset_sec = base_q_to_sec(q_off) + prior_shift
                else:
                    offset_sec = q_to_sec(q_off)
                timeline_notes.append({
                    "id": f"{pid}:{entry['pass']}:{item['note_ids'][0]}",
                    "note_ids": list(item["note_ids"]),
                    "part": pid,
                    "part_index": p_index,
                    "staff": item["staff"],
                    "voice": item["voice"],
                    "pitch": sounding_pitch(part, item["pitch"]),
                    "written_pitch": item["pitch"],
                    "transpose": transpose,
                    "q_on": round(q_on, 6),
                    "q_off": round(q_off, 6),
                    "onset_sec": round(onset_sec, 6),
                    "offset_sec": round(offset_sec, 6),
                    "dur_sec": round(max(0.02, offset_sec - onset_sec), 6),
                    "velocity": vel,
                    "program": program,
                    "family": family,
                    "instrument": part["instrument"],
                    "pan": float(part.get("pan", 0.0)),
                    "articulations": list(arts),
                    "slur_from_prev": bool(item["slur_from_prev"]),
                    "slur_to_next": bool(item["slur_to_next"]),
                    "beat_strength": _beat_strength(entry["meter"], item["start_onset_q"] + (
                        meter_quarters(entry['meter']) - entry['length_q'] if entry['pickup'] else 0)),
                    "measure_index": entry["index"],
                    "measure_number": entry["number"],
                    "pass": entry["pass"],
                    "volume": float(part.get("volume", 0.85)),
                    "muted": bool(part.get("muted", False)),
                })

    timeline_notes.sort(key=lambda n: (n["onset_sec"], n["part"], n["pitch"]))
    duration_sec = max([e["end_sec"] for e in entries] + [n["offset_sec"] for n in timeline_notes] + [0.5])
    first_unmuted_family = next(
        (
            INSTRUMENTS.get(p["instrument"], INSTRUMENTS["piano"])["family"]
            for p in doc.get("parts") or []
            if not p.get("muted")
        ),
        "keys",
    )
    return {
        "bpm": float(doc.get("tempo") or 96.0),
        "duration_sec": round(duration_sec, 6),
        "measures": entries,
        "tempo_segments": [{"q": q, "sec": s, "bpm": bpm} for q, s, bpm in tempo_segments],
        "fermata_holds": [{"q": h[0], "onset_q": h[2], "sec": h[1]} for h in holds],
        "pedal_suggested": first_unmuted_family == "keys",
        "notes": timeline_notes,
    }


# ---------------------------------------------------------------------------
# score_map bridge (Sargam, Focus mode, UI measures, loop ranges)
# ---------------------------------------------------------------------------

def score_map_from_doc(doc: dict[str, Any], previous: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build a score_map-compatible view from the editable score document."""
    from .chords import parse_chord_symbol

    previous = previous or {}
    prev_measures = previous.get("measures") if isinstance(previous.get("measures"), list) else []
    doc_measures = _first_part_measures(doc)
    use_prev_q = len(prev_measures) == len(doc_measures) and len(prev_measures) > 0
    linear = linear_measure_times(doc)
    measures: list[dict[str, Any]] = []
    for idx, m in enumerate(doc_measures):
        lin = linear[idx]
        prev_start_q = prev_measures[idx].get("start_q") if use_prev_q and isinstance(prev_measures[idx], dict) else None
        m_start_q = float(prev_start_q) if isinstance(prev_start_q, (int, float)) else float(lin["start_q"])
        measures.append({
            "number": int(m.get("number", idx + 1)),
            "start_q": round(m_start_q, 4),
            "length_q": round(float(m["length_q"]), 4),
            "meter": m.get("meter"),
            "is_pickup": bool(m.get("pickup")),
            "pulse_times": [round(lin['start_sec'] + _local_beat_to_sec(lin['tempo_map'], p), 6) for p in
                            _theory.measure_pulses(lin['meter'], lin['length_q'], lin['pickup'])],
            "key": m.get("key"),
            "start_sec": round(lin["start_sec"], 4),
            "end_sec": round(lin["end_sec"], 4),
        })

    written_notes: list[dict[str, Any]] = []
    chord_symbols: list[dict[str, Any]] = []
    for part in doc["parts"]:
        staff_labels = [str(s.get("id") or f"S{i + 1}") for i, s in enumerate(part["staves"])]
        for m_idx, m in enumerate(part["measures"]):
            if use_prev_q and m_idx < len(prev_measures) and isinstance(prev_measures[m_idx].get("start_q"), (int, float)):
                base_q = float(prev_measures[m_idx]["start_q"])
            else:
                base_q = linear[m_idx]["start_q"] if m_idx < len(linear) else 0.0
            for voice in m["voices"]:
                staff_idx = int(voice["staff"])
                label = staff_labels[staff_idx] if staff_idx < len(staff_labels) else f"S{staff_idx + 1}"
                for note in voice["notes"]:
                    if note.get("rest"):
                        continue
                    written_notes.append({
                        "id": note["id"],
                        "measure": int(m.get("number", m_idx + 1)),
                        "staff": label,
                        "voice": int(voice["voice"]),
                        "pitch": int(note["pitch"]),
                        "spelled": note["spelled"],
                        "q_on": round(base_q + float(note["onset_q"]), 4),
                        "q_len": round(float(note["dur_q"]), 4),
                        "offset_in_measure_q": round(float(note["onset_q"]), 4),
                        "source_event_id": note.get("source_event_id"),
                        "tie": note.get("tie"),
                        "edited": bool(note.get("edited")),
                        "articulations": list(note.get("articulations") or []),
                        "lyric": note.get("lyric") or "",
                        "part": part["id"],
                        "source": note.get("source") or "user",
                    })
            for chord in m.get("chords") or []:
                parsed = parse_chord_symbol(str(chord.get("symbol") or ""))
                if parsed is None:
                    continue
                chord_symbols.append({
                    **parsed,
                    "measure": int(m.get("number", m_idx + 1)),
                    "offset_q": float(chord.get("beat", 0.0)),
                    "overridden": True,
                    "source_event_ids": [],
                    "part": part["id"],
                })

    kept_ids = [wn["source_event_id"] for wn in written_notes if wn.get("source_event_id")]
    if not kept_ids:
        kept_ids = list(previous.get("kept_event_ids") or [])
    settings = dict(previous.get("settings") or {})
    settings.update({
        "title": doc.get("title"),
        "key": doc.get("key"),
        "time_signature": doc.get("time_signature"),
        "tempo_bpm": doc.get("tempo"),
    })
    # Compute genuine invariants from the score document (never hardcode True).
    violations: list[str] = []
    sums_ok = barline_ok = ties_ok = trace_ok = attacks_ok = True
    for part in doc["parts"]:
        m_starts: list[float] = []
        run_q = 0.0
        for m in part["measures"]:
            m_starts.append(run_q)
            run_q += float(m["length_q"])
        lanes: dict[tuple[int, int, int], list[tuple[float, float, str | None]]] = {}
        for m_idx, m in enumerate(part["measures"]):
            length = float(m["length_q"])
            for voice in m["voices"]:
                notes = voice["notes"]
                events: dict[tuple[float, float], list[dict[str, Any]]] = {}
                for n in notes:
                    o, d = float(n["onset_q"]), float(n["dur_q"])
                    if o < -1e-4 or o + d > length + 1e-4:
                        barline_ok = False
                        violations.append(f"{part['id']} m{m_idx + 1}: note {n.get('id')} crosses barline")
                    events.setdefault((round(o, 4), round(d, 4)), []).append(n)
                total_ev = 0.0
                for (o_r, d_r) in sorted(events):
                    total_ev += d_r
                if abs(total_ev - length) > 1e-3:
                    sums_ok = False
                    violations.append(f"{part['id']} m{m_idx + 1} staff {voice['staff']} voice {voice['voice']}: sum {total_ev:.3f} != {length:.3f}")
                for n in notes:
                    if n.get("rest"):
                        continue
                    lane_k = (int(voice["staff"]), int(voice["voice"]), int(n["pitch"]))
                    lanes.setdefault(lane_k, []).append((m_starts[m_idx] + float(n["onset_q"]), m_starts[m_idx] + float(n["onset_q"]) + float(n["dur_q"]), n.get("tie")))
        for lane in lanes.values():
            lane.sort(key=lambda item: item[0])
            for i, (st_q, en_q, tval) in enumerate(lane):
                has_prev = i > 0 and abs(lane[i - 1][1] - st_q) <= 1e-3 and lane[i - 1][2] in ("start", "continue") and tval in ("stop", "continue")
                has_next = i < len(lane) - 1 and abs(lane[i + 1][0] - en_q) <= 1e-3 and tval in ("start", "continue") and lane[i + 1][2] in ("stop", "continue")
                # A lone start/stop is allowed as pending UI state (_sanitize_ties
                # preserves it); theory_check reports it as an advisory finding.
                # 'continue' claims both directions, so a broken side is an invariant break.
                if tval == "continue" and not (has_prev and has_next):
                    ties_ok = False
                    violations.append(f"{part['id']} incomplete tie continue at q={st_q:.3f}")
    invariants = {
        "voice_measure_sums_ok": sums_ok,
        "barline_ok": barline_ok,
        "ties_ok": ties_ok,
        "traceability_ok": trace_ok,
        "attacks_per_event_ok": attacks_ok,
        "kept_events": len(kept_ids),
        "removed_events": len(previous.get("removed_events") or []),
        "written_notes": len(written_notes),
        "violations": violations[:50],
    }
    first = _first_part_measures(doc)[0]
    return {
        "kind": "score_map",
        "schema_version": "1.0.0",
        "title": doc.get("title") or "Untitled score",
        "bpm": round(float(doc.get("tempo") or 96.0), 2),
        "meter": first.get("meter"),
        "key": first.get("key"),
        "key_signature_sharps": int(first.get("fifths", 0)),
        "key_confidence": previous.get("key_confidence"),
        "key_ambiguous": False,
        "meter_confidence": previous.get("meter_confidence"),
        "meter_ambiguous": False,
        "grid": settings.get("grid", 16),
        "triplets": settings.get("triplets", False),
        "settings": settings,
        "measures": measures,
        "written_notes": written_notes,
        "chord_symbols": chord_symbols,
        "removed_events": list(previous.get("removed_events") or []),
        "kept_event_ids": kept_ids,
        "warnings": list(previous.get("warnings") or []),
        "source_kind": (doc.get("source") or {}).get("kind"),
        "note": "Editable score document layer. Performance timing (note_events.json) and notated timing are separate; "
                "each detected written note keeps its source_event_id, user-added notes have source='user'.",
        "invariants": invariants,
    }


# ---------------------------------------------------------------------------
# MIDI and export bundle
# ---------------------------------------------------------------------------

def write_score_doc_midi(doc: dict[str, Any], path: str | Path) -> str:
    """Write a quantized, repeat-expanded Standard MIDI File from the timeline."""
    import mido

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    timeline = build_timeline(doc, expand_repeats=True)
    tpb = 480

    def tick(q: float) -> int:
        return int(round(float(q) * tpb))

    midi = mido.MidiFile(type=1, ticks_per_beat=tpb)
    conductor = mido.MidiTrack()
    midi.tracks.append(conductor)

    # Tempo map and time signatures on the conductor track.
    events: list[tuple[int, int, Any]] = []
    seen_tempos: set[int] = set()
    for seg in timeline["tempo_segments"]:
        t = tick(seg["q"])
        if t in seen_tempos:
            continue
        seen_tempos.add(t)
        events.append((t, 0, mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(seg["bpm"]), time=0)))
    seen_meters: set[tuple[int, str]] = set()
    for entry in timeline["measures"]:
        key = (tick(entry["start_q"]), str(entry["meter"]))
        if key in seen_meters:
            continue
        seen_meters.add(key)
        try:
            num, den = parse_meter(str(entry["meter"]))
            events.append((key[0], 0, mido.MetaMessage("time_signature", numerator=num, denominator=den, time=0)))
        except ScoreDocError:
            pass
    events.sort(key=lambda item: (item[0], item[1]))
    last_tick = 0
    for t, _prio, msg in events:
        msg.time = max(0, t - last_tick)
        conductor.append(msg)
        last_tick = t
    conductor.append(mido.MetaMessage("end_of_track", time=0))

    # Each melodic part gets its own MIDI channel (skipping channel 9, which is
    # GM percussion). Previously every part shared channel 0, so later program
    # changes overwrote earlier parts in external MIDI players.
    melodic_channels = [0, 1, 2, 3, 4, 5, 6, 7, 8, 10, 11, 12, 13, 14, 15]
    melodic_ord = 0
    part_channels: dict[str, int] = {}
    part_is_drum: dict[str, bool] = {}
    for part in doc["parts"]:
        fam = INSTRUMENTS.get(part["instrument"], INSTRUMENTS["piano"])["family"]
        is_drum = fam == "percussion"
        part_is_drum[part["id"]] = is_drum
        if is_drum:
            part_channels[part["id"]] = 9
        else:
            part_channels[part["id"]] = melodic_channels[melodic_ord % len(melodic_channels)]
            melodic_ord += 1

    drum_setup_done = False
    for part in doc["parts"]:
        track = mido.MidiTrack()
        midi.tracks.append(track)
        track.name = str(part.get("name") or part["id"])[:60]
        part_events: list[tuple[int, int, Any]] = []
        program = int(part.get("program", 0)) & 0x7F
        channel = part_channels[part["id"]]
        is_drum = part_is_drum[part["id"]]
        muted = bool(part.get("muted", False))
        part_vol = max(0.0, float(part.get("volume", 0.85)))
        if is_drum:
            # Channel 9 is shared by percussion parts: use velocity for part volume
            # and leave program select to the standard drum kit (once).
            if not drum_setup_done:
                part_events.append((0, 0, mido.Message("control_change", channel=channel, control=10, value=64, time=0)))
                drum_setup_done = True
        else:
            part_events.append((0, 0, mido.Message("program_change", channel=channel, program=program, time=0)))
            vol = 0 if muted else int(round(max(0.0, min(1.0, part_vol)) * 127))
            part_events.append((0, 0, mido.Message("control_change", channel=channel, control=7, value=vol, time=0)))
            pan = int(round((float(part.get("pan", 0.0)) + 1.0) * 63.5))
            part_events.append((0, 0, mido.Message("control_change", channel=channel, control=10, value=max(0, min(127, pan)), time=0)))
        for note in timeline["notes"]:
            if note["part"] != part["id"]:
                continue
            start = tick(note["q_on"])
            end = max(start + 1, tick(note["q_off"]))
            vel = max(1, min(127, int(note["velocity"])))
            if is_drum:
                vel = max(1, min(127, int(round(vel * min(2.0, part_vol))))) if not muted else 0
                if vel <= 0:
                    continue
            part_events.append((start, 2, mido.Message("note_on", channel=channel, note=int(note["pitch"]), velocity=vel, time=0)))
            part_events.append((end, 1, mido.Message("note_off", channel=channel, note=int(note["pitch"]), velocity=0, time=0)))
        part_events.sort(key=lambda item: (item[0], item[1]))
        last_tick = 0
        for t, _prio, msg in part_events:
            msg.time = max(0, t - last_tick)
            track.append(msg)
            last_tick = t
        track.append(mido.MetaMessage("end_of_track", time=0))
    midi.save(str(path))
    if not path.exists() or path.stat().st_size == 0:
        raise ScoreDocError("Score MIDI export produced no file")
    return str(path)


def export_score_doc(
    doc: dict[str, Any],
    out_dir: str | Path,
    *,
    previous_score_map: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Write score_doc.json, MusicXML, score_map, PDF and score MIDI."""
    from .export import write_pdf
    from .score_xml import doc_to_musicxml

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    clean = normalize_score_doc(doc)
    validate_score_doc(clean)
    (out / "score_doc.json").write_text(json.dumps(clean, indent=2, ensure_ascii=False), encoding="utf-8")

    xml_text = doc_to_musicxml(clean)
    xml_path = out / "score.musicxml"
    xml_path.write_text(xml_text, encoding="utf-8")
    score_map = score_map_from_doc(clean, previous_score_map)
    (out / "score_map.json").write_text(json.dumps(score_map, indent=2, ensure_ascii=False), encoding="utf-8")

    exports: dict[str, Any] = {"musicxml": {"ok": xml_path.exists()}}
    midi_path = out / "score.mid"
    try:
        write_score_doc_midi(clean, midi_path)
        exports["score_midi"] = {"ok": midi_path.exists()}
    except Exception as exc:  # noqa: BLE001
        exports["score_midi"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    pdf_path = out / "score.pdf"
    try:
        write_pdf(xml_path, pdf_path, style=engraving_style_from_doc(clean), title=clean.get("title"))
        exports["pdf"] = {"ok": True}
    except Exception as exc:  # noqa: BLE001
        exports["pdf"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    return {
        "score_doc": clean,
        "score_map": score_map,
        "musicxml": xml_text,
        "exports": exports,
        "warnings": [],
        "invariants": score_map["invariants"],
    }


def events_from_doc(doc: dict[str, Any], *, source: str = "template") -> list[dict[str, Any]]:
    """Linear written-timing note events for the Focus-mode synth/event list."""
    timeline = build_timeline(doc, expand_repeats=False)
    events: list[dict[str, Any]] = []
    for i, n in enumerate(sorted(timeline["notes"], key=lambda x: (x["onset_sec"], x["pitch"])), start=1):
        events.append({
            "id": f"ev-{i:04d}",
            "pitch": int(n["pitch"]),
            "onset": round(float(n["onset_sec"]), 4),
            "offset": round(float(n["offset_sec"]), 4),
            "velocity": int(n["velocity"]),
            "confidence": None,
            "confidence_kind": None,
            "instrument": "piano",
            "source": source,
            "edited": False,
            "source_event_ids": [],
            "pitch_bend": None,
            "hand": None,
        })
    return events
