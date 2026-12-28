"""Phase 2: notation engine. Note events -> readable, traceable grand-staff score.

Layers
------
- Performance layer: NoteEvent timing in seconds (never overwritten here).
- Notation layer: quantized quarter-note positions, measures, voices, ties.

Every written note maps to one source event ID (or is marked as a user edit).
A source event may become several tied written notes, but never extra attacks.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Any

from . import theory as _theory
from .chords import chord_from_weights, parse_chord_symbol
from .schema import BeatGrid, NoteEvent, ScoreSettings, SUPPORTED_KEYS, SUPPORTED_METERS

EPS = 1e-5

TIME_SIG_MAP: dict[str, tuple[int, int]] = {
    m: (int(m.split("/", 1)[0]), int(m.split("/", 1)[1])) for m in SUPPORTED_METERS
}

KEY_SIGNATURE_SHARPS: dict[str, int] = {k: _theory.key_fifths_strict(k) for k in SUPPORTED_KEYS}

_LETTERS = ["C", "D", "E", "F", "G", "A", "B"]
_LETTER_SEMITONES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_SHARP_ORDER = ["F", "C", "G", "D", "A", "E", "B"]
_FLAT_ORDER = ["B", "E", "A", "D", "G", "C", "F"]


class NotationError(ValueError):
    """Raised when events/settings cannot produce a valid score."""


# ---------------------------------------------------------------------------
# Pitch spelling
# ---------------------------------------------------------------------------

def key_spelling_map(key_name: str) -> dict[int, tuple[str, int]]:
    """Return pc -> (letter, alter) spelling for a key signature (MIDI-exact for all 12 pcs)."""
    try:
        return _theory.spelling_map_for_key(key_name)
    except _theory.TheoryError:
        return _theory.spelling_map_for_key("C major")


def spell_midi(midi: int, key_name: str = "C major") -> str:
    """Spell a MIDI pitch in a key, e.g. 66 in G major -> 'F#4' (never changes MIDI pitch)."""
    try:
        return _theory.spell_midi(midi, key_name)
    except _theory.TheoryError:
        return _theory.spell_midi(midi, "C major")


def key_signature_count(key_name: str) -> int:
    try:
        return _theory.key_fifths_strict(key_name)
    except _theory.TheoryError:
        return KEY_SIGNATURE_SHARPS.get(key_name, 0)


# ---------------------------------------------------------------------------
# Beat map
# ---------------------------------------------------------------------------

class BeatMap:
    """Maps seconds <-> quarter-note positions using a beat grid.

    ``beats`` holds tracked pulse times in seconds and ``beat_unit_q`` is the
    quarter-note duration of one tracked pulse (1.0 for quarter pulse, 1.5 for
    dotted-quarter pulse in 6/8, 0.5 for eighth-note pulse). ``bpm`` is always
    quarter-note BPM (quarters per minute), used in constant-tempo mode.
    """

    def __init__(
        self,
        beats: list[float] | None = None,
        bpm: float = 120.0,
        origin: float = 0.0,
        constant: bool = True,
        beat_unit_q: float = 1.0,
    ):
        self.bpm = float(bpm) if bpm and bpm > 0 else 120.0
        self.beats = sorted(float(b) for b in (beats or []))
        self.origin = float(origin)
        self.beat_unit_q = float(beat_unit_q) if beat_unit_q and beat_unit_q > 0 else 1.0
        self.constant = bool(constant or len(self.beats) < 2)

    @classmethod
    def from_grid(cls, grid: BeatGrid, settings: ScoreSettings) -> "BeatMap":
        beat_unit_q = getattr(grid, "beat_unit_q", 1.0) or 1.0
        bpm = float(settings.tempo_bpm or grid.bpm or 120.0)
        if settings.tempo_bpm is not None or settings.beat_origin is not None or grid.method in ("none", "failed", "constant_fallback"):
            origin = settings.beat_origin
            if origin is None:
                origin = grid.beats[0] if grid.beats else 0.0
            return cls([], bpm=bpm, origin=origin, constant=True, beat_unit_q=beat_unit_q)
        beats = list(grid.beats)
        return cls(beats, bpm=bpm, origin=beats[0] if beats else 0.0, constant=len(beats) < 2, beat_unit_q=beat_unit_q)

    def _beat_pos(self, t: float) -> float:
        """Fractional index of ``t`` within ``self.beats`` (0-based)."""
        beats = self.beats
        n = len(beats)
        if t <= beats[0]:
            ibi = beats[1] - beats[0]
            return (t - beats[0]) / ibi
        if t >= beats[-1]:
            ibi = beats[-1] - beats[-2]
            return (n - 1) + (t - beats[-1]) / ibi
        lo, hi = 0, n - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if beats[mid] <= t:
                lo = mid
            else:
                hi = mid
        return lo + (t - beats[lo]) / (beats[hi] - beats[lo])

    def sec_to_q(self, t: float) -> float:
        if self.constant:
            return (t - self.origin) * self.bpm / 60.0
        return self._beat_pos(t) * self.beat_unit_q

    def q_to_sec(self, q: float) -> float:
        if self.constant:
            return self.origin + q * 60.0 / self.bpm
        pos = q / self.beat_unit_q
        beats = self.beats
        n = len(beats)
        if pos <= 0:
            ibi = beats[1] - beats[0]
            return beats[0] + pos * ibi
        if pos >= n - 1:
            ibi = beats[-1] - beats[-2]
            return beats[-1] + (pos - (n - 1)) * ibi
        i = int(math.floor(pos + 1e-9))
        if i >= n - 1:
            return beats[-1]
        frac = pos - i
        return beats[i] + frac * (beats[i + 1] - beats[i])


# ---------------------------------------------------------------------------
# Cleaning
# ---------------------------------------------------------------------------

def _harmonic_interval(semitone_diff: int) -> bool:
    return semitone_diff in (12, 19, 24, 28, 31, 34, 36)


def clean_events(events: list[NoteEvent], settings: ScoreSettings) -> tuple[list[NoteEvent], list[dict]]:
    """Filter micro-notes, low-confidence notes and harmonic bleed.

    User-edited events are never dropped. Removed model events are recorded so
    the workflow can show what the cleaning step did.
    """
    removed: list[dict] = []
    kept: list[NoteEvent] = []
    ordered = sorted(events, key=lambda e: (e.onset, e.pitch))

    for ev in ordered:
        if not ev.edited:
            if ev.duration * 1000.0 < settings.min_note_ms - 1e-6:
                removed.append({"event_id": ev.id, "reason": "micro_note", "detail": f"{ev.duration * 1000.0:.0f} ms < {settings.min_note_ms:.0f} ms"})
                continue
            if ev.confidence is not None and ev.confidence < settings.min_confidence - 1e-9:
                removed.append({"event_id": ev.id, "reason": "below_confidence_threshold", "detail": f"score {ev.confidence:.3f} < {settings.min_confidence:.2f}"})
                continue
        kept.append(ev)

    # Deduplicate near-identical notes (same pitch, onset within 25 ms).
    deduped: list[NoteEvent] = []
    for ev in kept:
        dup = None
        for other in reversed(deduped):
            if other.pitch == ev.pitch and abs(other.onset - ev.onset) <= 0.025:
                dup = other
                break
            if ev.onset - other.onset > 0.2:
                break
        if dup is not None:
            if ev.edited and dup.edited:
                deduped.append(ev)
            elif not dup.edited and (ev.edited or (ev.confidence or 0) > (dup.confidence or 0)):
                deduped.remove(dup)
                deduped.append(ev)
                removed.append({"event_id": dup.id, "reason": "duplicate", "detail": f"replaced by {ev.id}"})
            else:
                removed.append({"event_id": ev.id, "reason": "duplicate", "detail": f"same pitch/onset as {dup.id}"})
            continue
        deduped.append(ev)
    kept = sorted(deduped, key=lambda e: (e.onset, e.pitch))

    # Harmonic bleed: a weaker simultaneous note exactly at a harmonic interval
    # above a stronger lower note (same attack) is treated as overtone bleed.
    if settings.reduce_harmonic_bleed:
        final: list[NoteEvent] = []
        for ev in kept:
            is_ghost = False
            if not ev.edited and ev.confidence is not None:
                for low in reversed(final):
                    if ev.onset - low.onset > 0.09:
                        break
                    if low.pitch >= ev.pitch:
                        continue
                    d_on = ev.onset - low.onset
                    if -0.02 <= d_on <= 0.09 and _harmonic_interval(ev.pitch - low.pitch):
                        low_conf = low.confidence if low.confidence is not None else 1.0
                        # Real octave doublings (+12) routinely have lower model confidence
                        # than the bass note; use a stricter threshold for +12 than for higher
                        # overtones (19, 24, 28, ...), and never drop confirmed octave events.
                        is_octave = (ev.pitch - low.pitch) == 12
                        conf_ratio = 0.50 if is_octave else 0.80
                        if ev.confidence_kind == "spectral_octave_doubling":
                            continue
                        if ev.confidence < conf_ratio * low_conf and ev.offset - ev.onset <= low.duration + 0.2:
                            removed.append({
                                "event_id": ev.id,
                                "reason": "harmonic_bleed",
                                "detail": f"pitch {ev.pitch} is +{ev.pitch - low.pitch} above stronger note {low.id} ({low.pitch}); score {ev.confidence:.3f} vs {low_conf:.3f}",
                            })
                            is_ghost = True
                            break
            if not is_ghost:
                final.append(ev)
        kept = final
    return kept, removed


# ---------------------------------------------------------------------------
# Quantization and bar structure
# ---------------------------------------------------------------------------

def _snap(q: float, candidates: list[float]) -> float:
    best_val, best_err = 0.0, math.inf
    for step in candidates:
        val = round(q / step) * step
        err = abs(q - val)
        if err < best_err - 1e-12:
            best_val, best_err = val, err
    # Normalize float noise.
    return round(best_val, 6)


def _is_multiple(x: float, step: float, tol: float = 1e-3) -> bool:
    return abs(x / step - round(x / step)) < tol


def _detect_triplets_for_audio(q_raw_onsets: list[float], q_step: float) -> bool:
    """Detect triplet subdivisions in unquantized audio-note positions.

    Straight 16th/eighth rhythms sit at multiples of ``q_step`` (0, 1/4, 1/2,
    3/4 ...), whereas triplet eighth/quarter attacks land at 1/6, 1/3, 2/3, 5/6
    of a quarter. Only enable triplet quantization when at least 25% of onset
    clusters (with >= 6 clusters) lie clearly closer to the triplet grid than to
    the binary grid — so straight passages are never bent into triplets.
    """
    if len(q_raw_onsets) < 6:
        return False
    vals = sorted(q_raw_onsets)
    clusters: list[list[float]] = []
    for q in vals:
        if clusters and q - clusters[-1][-1] <= 0.05:
            clusters[-1].append(q)
        else:
            clusters.append([q])
    centers = [sum(c) / len(c) for c in clusters]
    if len(centers) < 6:
        return False
    trip_points = (1.0 / 6.0, 1.0 / 3.0, 2.0 / 3.0, 5.0 / 6.0)
    hits = 0
    for c in centers:
        frac = c - math.floor(c)
        d_trip = min(abs(frac - p) for p in trip_points) * 1.0
        # Wrap distance around 1.0 (1/6 is far from 0, no wrap needed for these points).
        u = q_step if q_step > 1e-6 else 0.25
        d_bin = abs(c / u - round(c / u)) * u
        if d_trip <= 0.04 and d_trip < 0.55 * d_bin:
            hits += 1
    return hits / len(centers) >= 0.25


@dataclass
class _QEvent:
    event: NoteEvent
    q_on: float
    q_off: float
    hand: str = "RH"


@dataclass
class _Unit:
    q_on: float
    q_off: float
    events: list[NoteEvent]
    trimmed: bool = False


@dataclass
class MeasureSpan:
    index: int  # 1-based sequential index (internal identity; pickup is index 1)
    number: int
    start_q: float
    length_q: float
    meter: str
    is_pickup: bool = False
    key: str | None = None

    def to_dict(self, beat_map: BeatMap) -> dict:
        return {
            "number": self.number,
            "start_q": round(self.start_q, 4),
            "length_q": round(self.length_q, 4),
            "meter": self.meter,
            "is_pickup": self.is_pickup,
            "pulse_times": [round(beat_map.q_to_sec(self.start_q + p), 6) for p in
                            _theory.measure_pulses(self.meter, self.length_q, self.is_pickup)],
            "key": self.key,
            "start_sec": round(beat_map.q_to_sec(self.start_q), 4),
            "end_sec": round(beat_map.q_to_sec(self.start_q + self.length_q), 4),
        }


def meter_quarters(ts: str) -> float:
    return _theory.meter_quarters(ts)


def _generate_spans(start_q: float, q_last: float, base_meter: str, pickup_q: float, meter_changes: list[dict]) -> list[MeasureSpan]:
    changes = {int(c["measure"]): c["time_signature"] for c in meter_changes}
    spans: list[MeasureSpan] = []
    cur = start_q
    idx = 1
    cur_meter = base_meter
    while True:
        if idx in changes:
            cur_meter = changes[idx]
        if idx == 1 and pickup_q > 0:
            length = pickup_q
        else:
            length = meter_quarters(cur_meter)
        spans.append(
            MeasureSpan(
                index=idx, number=idx, start_q=round(cur, 6), length_q=round(length, 6),
                meter=cur_meter, is_pickup=(idx == 1 and pickup_q > 0),
            )
        )
        cur += length
        idx += 1
        if cur >= q_last - EPS and idx > 1:
            break
        if idx > 4000:
            raise NotationError("Too many measures (check tempo/grid settings)")
    return spans


# Duration vocabulary --------------------------------------------------------

_BASE_STANDARD_DURS = [4.0, 3.0, 2.0, 1.5, 1.0, 0.75, 0.5, 0.375, 0.25, 0.125]


def _decompose(length_q: float, grid: int, triplets: bool) -> list[float]:
    """Split a quantized duration (in quarters) into notatable note values."""
    if length_q <= EPS:
        return []
    q_step = 4.0 / grid
    t_base = q_step * 2.0 / 3.0
    if _is_multiple(length_q, q_step):
        allowed = [d for d in _BASE_STANDARD_DURS if d >= q_step - EPS]
    elif triplets and _is_multiple(length_q, t_base):
        # Only single notatable tuplet values: 4:1 half-note triplet, 2:1 quarter
        # triplet and 1:1 eighth/16th triplet of the current tuplet base.
        allowed = sorted({round(4 * t_base, 6), round(2 * t_base, 6), round(t_base, 6)}, reverse=True)
        allowed = [d for d in allowed if d <= 4.0 + EPS]
    else:
        allowed = [d for d in _BASE_STANDARD_DURS if d >= q_step - EPS]

    result: list[float] = []
    remaining = round(length_q, 6)
    guard = 0
    while remaining > EPS:
        guard += 1
        if guard > 64:
            raise NotationError(f"Could not decompose duration {length_q}")
        picked = None
        for d in allowed:
            if d <= remaining + 1e-4:
                picked = d
                break
        if picked is None:
            picked = allowed[-1]
        result.append(round(picked, 6))
        remaining = round(remaining - picked, 6)
    # Merge adjacent identical values only if merge yields an allowed value.
    if len(result) > 1:
        merged: list[float] = []
        for d in result:
            if merged and abs(merged[-1] - d) < 1e-5:
                cand = round(merged[-1] + d, 6)
                if cand in [round(a, 6) for a in allowed]:
                    merged[-1] = cand
                    continue
            merged.append(d)
        result = merged
    return result


# Hand and voice assignment --------------------------------------------------

def _assign_hands(qevents: list[_QEvent]) -> None:
    """Assign each note to RH/LH by pitch proximity and melodic continuity."""
    centers = {"RH": 67.0, "LH": 50.0}
    last: dict[str, float | None] = {"RH": None, "LH": None}
    for qe in sorted(qevents, key=lambda x: (x.q_on, -x.event.pitch)):
        pitch = qe.event.pitch
        if qe.event.hand in ("RH", "LH"):
            # Explicit user override always wins and informs the following notes.
            hand = qe.event.hand
            qe.hand = hand
            centers[hand] = 0.75 * centers[hand] + 0.25 * pitch
            last[hand] = pitch
            continue
        costs = {}
        for hand in ("RH", "LH"):
            c = 0.55 * abs(pitch - centers[hand])
            if last[hand] is not None:
                c += 0.35 * min(abs(pitch - last[hand]), 16.0)
            other = "LH" if hand == "RH" else "RH"
            if last[other] is not None:
                if hand == "RH" and pitch < last["LH"] - 2:
                    c += 4.0
                if hand == "LH" and pitch > last["RH"] + 2:
                    c += 4.0
            costs[hand] = c
        if abs(costs["RH"] - costs["LH"]) < 1e-9:
            hand = "RH" if pitch >= 60 else "LH"
        else:
            hand = "RH" if costs["RH"] < costs["LH"] else "LH"
        qe.hand = hand
        centers[hand] = 0.75 * centers[hand] + 0.25 * pitch
        last[hand] = pitch


def _group_units(qevents: list[_QEvent]) -> list[_Unit]:
    buckets: dict[tuple[float, float], list[_QEvent]] = {}
    for qe in qevents:
        buckets.setdefault((round(qe.q_on, 6), round(qe.q_off, 6)), []).append(qe)
    units = [
        _Unit(q_on=k[0], q_off=k[1], events=sorted((qe.event for qe in v), key=lambda e: e.pitch))
        for k, v in buckets.items()
    ]
    units.sort(key=lambda u: (u.q_on, -max(e.pitch for e in u.events)))
    return units


def _assign_voices(units: list[_Unit], max_voices: int = 2, warnings: list[str] | None = None) -> list[list[_Unit]]:
    """Distribute overlapping chord/attack groups into non-overlapping voices.

    Gould (Behind Bars): two-voice texture per staff is preferred, but inner
    sustained notes or three-part chords sometimes require a third voice.
    Truncating an earlier note to ``q_off = new.q_on`` can produce zero-length
    notes that vanish from the score, break traceability invariants and change
    the music. Instead, overflow into an additional voice (numbers 1..16 are
    supported by MusicXML and score_doc); every kept note keeps its full
    quantized onset and duration.
    """
    voices: list[list[_Unit]] = []
    overflow_warned = False
    for u in units:
        if u.q_off - u.q_on <= EPS:
            # Defensive floor: never emit a zero-duration unit.
            u.q_off = round(u.q_on + 0.0625, 6)
        placed = False
        for v in voices:
            if not v or v[-1].q_off <= u.q_on + EPS:
                v.append(u)
                placed = True
                break
        if not placed:
            if len(voices) >= 2 and not overflow_warned and len(voices) < max_voices * 4:
                overflow_warned = True
                if warnings is not None:
                    warnings.append(
                        f"Additional voice added for overlapping sustained notes (up to 2 voices preferred per staff; notes are not shortened)."
                    )
            voices.append([u])
    return voices


# ---------------------------------------------------------------------------
# Build result
# ---------------------------------------------------------------------------

@dataclass
class ScoreBuildResult:
    score: Any  # music21.stream.Score
    score_map: dict[str, Any]
    warnings: list[str] = field(default_factory=list)
    removed_events: list[dict] = field(default_factory=list)
    invariants: dict[str, Any] = field(default_factory=dict)

    @property
    def valid(self) -> bool:
        return not self.invariants.get("violations")


@dataclass
class _Piece:
    staff: str
    voice: int
    measure_index: int
    offset_q: float
    dur_q: float
    is_rest: bool
    pitches: list[tuple[int, str]]  # (midi, spelled)
    source_event_ids: list[str]
    tie_role: str | None
    edited: bool


def _estimate_chord_symbols(
    qevents: list[_QEvent],
    spans: list[MeasureSpan],
    settings: ScoreSettings,
    warnings: list[str],
) -> list[dict[str, Any]]:
    """One chord label per measure from the notes sounding in that measure."""
    if not settings.emit_chord_symbols:
        return []
    by_measure: dict[int, dict[str, Any]] = {}
    for span in spans:
        span_end = span.start_q + span.length_q
        weights = [0.0] * 12
        event_ids: list[str] = []
        for qe in qevents:
            overlap = min(qe.q_off, span_end) - max(qe.q_on, span.start_q)
            if overlap <= EPS:
                continue
            weights[qe.event.pitch % 12] += overlap
            if qe.event.id not in event_ids:
                event_ids.append(qe.event.id)
        chord = chord_from_weights(weights)
        if chord is not None:
            chord = dict(chord)
            if span.key:
                step, alter = key_spelling_map(span.key)[chord['root_pc']]
                if abs(alter) <= 1:
                    root = step + {0: '', 1: '#', -1: 'b'}[alter]
                    chord['symbol'] = root + chord['symbol'][len(chord['root']):]
                    chord['root'] = root
            chord["m21_root"] = str(chord["root"]).replace("b", "-")
            chord["measure"] = span.number
            chord["offset_q"] = 0.0
            chord["source_event_ids"] = event_ids
            by_measure[span.number] = chord

    for key, symbol in (settings.chord_overrides or {}).items():
        try:
            measure_num = int(str(key))
        except ValueError:
            continue
        parsed = parse_chord_symbol(symbol)
        if parsed is None:
            warnings.append(f"Chord override for measure {key} could not be parsed: {symbol!r}")
            continue
        if not any(span.number == measure_num for span in spans):
            warnings.append(f"Chord override for measure {measure_num} was ignored: that measure does not exist.")
            continue
        parsed = dict(parsed)
        parsed.update({
            "measure": measure_num,
            "offset_q": 0.0,
            "source_event_ids": [],
            "overridden": True,
        })
        by_measure[measure_num] = parsed

    return [by_measure[number] for number in sorted(by_measure)]


def _active_key_for_span(span_index: int, base_key: str, key_changes: dict[int, str]) -> str:
    active = base_key
    for m_idx in sorted(key_changes):
        if span_index >= m_idx:
            active = key_changes[m_idx]
    return active


def _spell_unit_events(
    unit: _Unit,
    span_key: str,
    prev_midi: int | None,
    next_midi: int | None,
    pitch_spellings: dict[str, str] | None,
) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    chord_midis = [ev.pitch for ev in unit.events]
    for ev in unit.events:
        orig = (pitch_spellings or {}).get(ev.id)
        if orig:
            try:
                st, al, _oc, mid = _theory.spelled_to_parts(orig)
                if mid == ev.pitch:
                    out.append((ev.pitch, _theory.spelled_from_parts(st, al, _oc)))
                    continue
            except _theory.TheoryError:
                pass
        sp = _theory.spell_midi_contextual(
            ev.pitch, span_key,
            prev_midi=prev_midi, next_midi=next_midi, chord_midis=chord_midis,
        )
        out.append((ev.pitch, sp))
    return out


# ---------------------------------------------------------------------------
# Pure score-map build (shared by the music21 score and the hosted serverless pipeline)
# ---------------------------------------------------------------------------


@dataclass
class ScoreMapBuild:
    """Everything ``build_score`` computes before any music21 object exists.

    ``score_map`` is the traceable notation layer (measures, written notes, ties,
    chord symbols, removed events, invariants). The hosted web pipeline uses this
    stage directly so quantization, rests, voices and spelling are the exact same
    code as the desktop/server pipeline.
    """

    score_map: dict[str, Any]
    content: dict[tuple[str, int, int], list[_Piece]]
    spans: list[MeasureSpan]
    hand_voice_counts: dict[str, int]
    written_notes: list[dict]
    kept: list[NoteEvent]
    removed: list[dict]
    chord_symbols: list[dict[str, Any]]
    beat_map: BeatMap
    key_name: str
    bpm: float
    title: str
    warnings: list[str] = field(default_factory=list)
    invariants: dict[str, Any] = field(default_factory=dict)


def build_score_map(
    events: list[NoteEvent],
    beat_grid: BeatGrid,
    settings: ScoreSettings | None = None,
    *,
    duration_sec: float | None = None,
    title: str | None = None,
    pitch_spellings: dict[str, str] | None = None,
    score_start_q: float | None = None,
) -> ScoreMapBuild:
    """Quantize note events into measures, voices, rests and spelled written notes.

    This is the model-free half of ``build_score``; the result is serialized to
    MusicXML/MIDI either by music21 (``build_score``) or by the score document
    model (``sc_engine.score_ops.doc_from_score_map``).
    """
    settings = settings or ScoreSettings()
    warnings: list[str] = []

    kept, removed = clean_events(events, settings)

    base_meter = settings.time_signature or beat_grid.meter or "4/4"
    if base_meter not in TIME_SIG_MAP:
        warnings.append(f"Time signature {base_meter} is not in the supported meter set; using 4/4.")
        base_meter = "4/4"
    if settings.time_signature is None and (beat_grid.meter_ambiguous or not beat_grid.meter):
        warnings.append(f"Meter is an estimate and may be ambiguous. Used {base_meter}; override it in score settings if needed.")
    raw_key = settings.key or beat_grid.key or "C major"
    key_name = raw_key if raw_key in KEY_SIGNATURE_SHARPS else "C major"
    if key_name != raw_key:
        try:
            norm_k = _theory.normalize_key_text(raw_key)
            if norm_k in KEY_SIGNATURE_SHARPS:
                key_name = norm_k
        except _theory.TheoryError:
            pass
    if key_name not in KEY_SIGNATURE_SHARPS:
        warnings.append(f"Key '{raw_key}' is not a standard key signature; using C major.")
        key_name = "C major"
    key_changes = {
        int(c["measure"]): c["key"]
        for c in (settings.key_changes or [])
        if isinstance(c, dict) and c.get("key") in KEY_SIGNATURE_SHARPS and isinstance(c.get("measure"), int)
    }
    if settings.key is None and (beat_grid.key_ambiguous or beat_grid.key is None):
        warnings.append(f"Key is an estimate and may be ambiguous. Used {key_name}; override it in score settings if needed.")
    bpm = float(settings.tempo_bpm or beat_grid.bpm or 120.0)
    if settings.tempo_bpm is None and beat_grid.tempo_stability == "variable":
        warnings.append("Tempo varies across this recording. The beat map is used for quantization; check the rhythm.")

    beat_map = BeatMap.from_grid(beat_grid, settings)
    q_step = 4.0 / settings.grid
    allow_trip = bool(settings.triplets)
    if not allow_trip and beat_grid.method == "librosa_dynamic_beat" and settings.tempo_bpm is None and kept:
        raw_onsets = [beat_map.sec_to_q(ev.onset) for ev in kept]
        allow_trip = _detect_triplets_for_audio(raw_onsets, q_step)
        if allow_trip:
            warnings.append("Triplet subdivisions detected in the audio timing and enabled for quantization.")
    eff_settings = replace(settings, triplets=allow_trip) if allow_trip != settings.triplets else settings
    t_base = q_step * 2.0 / 3.0 if allow_trip else None
    candidates = [q_step] + ([t_base] if t_base else [])

    # Quantize kept events.
    qevents: list[_QEvent] = []
    for ev in kept:
        q_on = _snap(beat_map.sec_to_q(ev.onset), candidates)
        q_off = _snap(beat_map.sec_to_q(ev.offset), candidates)
        if q_off - q_on < q_step - EPS:
            q_off = round(q_on + q_step, 6)
        qevents.append(_QEvent(event=ev, q_on=q_on, q_off=q_off))

    spans: list[MeasureSpan] = []
    content: dict[tuple[str, int, int], list[_Piece]] = {}
    chord_symbols: list[dict[str, Any]] = []
    if qevents:
        q_first = min(qe.q_on for qe in qevents)
        q_last = max(qe.q_off for qe in qevents)
        measure_len0 = meter_quarters(base_meter)

        if settings.pickup_beats is not None:
            if settings.pickup_beats > 0:
                _, den0 = TIME_SIG_MAP[base_meter]
                pickup_q = round(settings.pickup_beats * 4.0 / den0, 6)
                start_q = float(score_start_q) if score_start_q is not None else q_first
            else:
                pickup_q = 0.0
                start_q = math.floor((q_first + EPS) / measure_len0) * measure_len0
        else:
            # Anchor the barline lattice to the first detected downbeat when
            # available (``analyze_timing`` aligns ``downbeats[0]`` with the
            # bar-1 attack grid). Use the exact quarter phase rather than an
            # integer-rounded value so compound meters keep phase.
            phase = 0.0
            if (beat_grid.method == 'librosa_dynamic_beat' and beat_grid.downbeats
                    and settings.tempo_bpm is None and settings.beat_origin is None):
                phase = round(beat_map.sec_to_q(beat_grid.downbeats[0]), 6)
            bar_floor = round(phase + math.floor((q_first - phase + EPS) / measure_len0) * measure_len0, 6)
            pos = round(q_first - bar_floor, 6)
            # True anacrusis (Gould p. 45): only when the first notes fall in the
            # final half of a bar so the incomplete bar is shorter than a full bar.
            # Slight lateness after a downbeat (pos small) is a full bar with a
            # rest/offset, never a pickup, and never place notes on a grid
            # negative to bar 1 just because the beat tracker skipped beat 1.
            if pos > EPS and pos >= measure_len0 / 2.0 - EPS:
                pickup_q = round(measure_len0 - pos, 6)
                start_q = q_first
            else:
                pickup_q = 0.0
                start_q = bar_floor
            # Bar 1 must never start at negative audio time (e.g. when a downbeat
            # was interpolated before recording start): advance along the bar
            # lattice up to the first note so start_sec and start_offset_sec agree.
            guard = 0
            while (
                guard < 64
                and beat_map.q_to_sec(start_q) < 0.0
                and round(start_q + measure_len0, 6) <= q_first + EPS
            ):
                start_q = round(start_q + measure_len0, 6)
                guard += 1
            if beat_map.q_to_sec(start_q) < 0.0:
                start_q = q_first

        spans = _generate_spans(start_q, q_last, base_meter, pickup_q, settings.meter_changes)
        for s in spans:
            s.key = _active_key_for_span(s.index, key_name, key_changes)

        _assign_hands(qevents)
        chord_symbols = _estimate_chord_symbols(qevents, spans, settings, warnings)

        # Build per-measure, per-staff, per-voice pieces.
        for hand in ("RH", "LH"):
            hand_q = [qe for qe in qevents if qe.hand == hand]
            units = _group_units(hand_q)
            hand_units_sorted = sorted(units, key=lambda u: (u.q_on, -max(e.pitch for e in u.events)))
            neighbor_context: dict[int, tuple[int | None, int | None]] = {}
            for ui, u in enumerate(hand_units_sorted):
                prev_m = hand_units_sorted[ui - 1].events[0].pitch if ui > 0 and hand_units_sorted[ui - 1].q_off <= u.q_on + EPS else None
                next_m = hand_units_sorted[ui + 1].events[0].pitch if ui + 1 < len(hand_units_sorted) else None
                neighbor_context[id(u)] = (prev_m, next_m)
            voices = _assign_voices(units, max_voices=2, warnings=warnings) if units else [[]]
            for v_idx, v_units in enumerate(voices, start=1):
                for unit in v_units:
                    prev_m, next_m = neighbor_context.get(id(unit), (None, None))
                    # Split the unit at measure boundaries, then decompose each part metrically.
                    unit_pieces: list[tuple[MeasureSpan, float, float]] = []
                    for span in spans:
                        s = max(unit.q_on, span.start_q)
                        e = min(unit.q_off, span.start_q + span.length_q)
                        if e - s > EPS:
                            unit_pieces.append((span, s, e))
                    expanded: list[tuple[MeasureSpan, float, float]] = []
                    for span, s, e in unit_pieces:
                        local_off = round(s - span.start_q, 6)
                        durs = _theory.decompose_metric(
                            local_off, round(e - s, 6), span.meter,
                            pickup=span.is_pickup, measure_length_q=span.length_q,
                            for_rest=False, allow_triplets=allow_trip,
                        )
                        cur = local_off
                        for d in durs:
                            expanded.append((span, round(span.start_q + cur, 6), d))
                            cur = round(cur + d, 6)
                    total = len(expanded)
                    # Spelling is fixed at the attack and never changed on tied continuations
                    # (a tie joins identical written pitches, never enharmonic respellings).
                    first_key = expanded[0][0].key or key_name if expanded else key_name
                    spelled = _spell_unit_events(unit, first_key, prev_m, next_m, pitch_spellings)
                    ids = [ev.id for ev in unit.events]
                    for n_i, (span, seg_start, seg_dur) in enumerate(expanded):
                        if n_i == 0:
                            role = "start" if total > 1 else None
                        elif n_i == total - 1:
                            role = "stop"
                        else:
                            role = "continue"
                        piece = _Piece(
                            staff=hand, voice=v_idx, measure_index=span.index,
                            offset_q=round(seg_start - span.start_q, 6), dur_q=round(seg_dur, 6),
                            is_rest=False, pitches=spelled, source_event_ids=ids,
                            tie_role=role, edited=all(ev.edited for ev in unit.events),
                        )
                        content.setdefault((hand, span.index, v_idx), []).append(piece)

        # Insert rests so every voice fills its measure exactly.
        hand_voice_counts = {}
        for hand in ("RH", "LH"):
            n_v = max([v for (h, _m, v) in content.keys() if h == hand] + [1])
            hand_voice_counts[hand] = n_v
        for span in spans:
            for hand in ("RH", "LH"):
                for v_idx in range(1, hand_voice_counts[hand] + 1):
                    key = (hand, span.index, v_idx)
                    note_pieces = sorted(content.get(key, []), key=lambda p: p.offset_q)
                    full: list[_Piece] = []
                    cursor = 0.0
                    for p in note_pieces:
                        gap = round(p.offset_q - cursor, 6)
                        if gap > EPS and not _absorb_small_gap(full, gap, q_step, eff_settings, span):
                            full.extend(_rest_pieces(hand, v_idx, span, cursor, gap, eff_settings))
                        full.append(p)
                        cursor = round(p.offset_q + p.dur_q, 6)
                    gap = round(span.length_q - cursor, 6)
                    if gap > EPS and not _absorb_small_gap(full, gap, q_step, eff_settings, span):
                        full.extend(_rest_pieces(hand, v_idx, span, cursor, gap, eff_settings))
                    content[key] = full

    if not spans:
        # Empty result: one full-measure rest in both staves.
        meter0 = base_meter
        length0 = meter_quarters(meter0)
        spans = [MeasureSpan(index=1, number=1, start_q=0.0, length_q=length0, meter=meter0, is_pickup=False, key=key_name)]
        warnings.append("No notes kept after cleaning; the score contains rests only.")
        for hand in ("RH", "LH"):
            for v_idx in (1,):
                for span in spans:
                    content[(hand, span.index, v_idx)] = _rest_pieces(hand, v_idx, span, 0.0, span.length_q, eff_settings)
        hand_voice_counts = {"RH": 1, "LH": 1}
        beat_map = BeatMap([], bpm=bpm, origin=settings.beat_origin or 0.0, constant=True)

    # Written notes, in staff -> measure -> voice -> piece -> pitch order (stable ids).
    written_notes: list[dict] = []
    wn_counter = 0
    for hand, part in (("RH", None), ("LH", None)):
        for span in spans:
            for v_idx in range(1, hand_voice_counts[hand] + 1):
                voice_pieces = sorted(content.get((hand, span.index, v_idx), []), key=lambda p: p.offset_q)
                for p in voice_pieces:
                    if p.is_rest:
                        continue
                    for p_idx, (midi, sp) in enumerate(p.pitches):
                        wn_counter += 1
                        written_notes.append({
                            "id": f"wn-{wn_counter:04d}",
                            "measure": span.number,
                            "staff": hand,
                            "voice": v_idx,
                            "pitch": midi,
                            "spelled": sp,
                            "q_on": round(span.start_q + p.offset_q, 4),
                            "q_len": round(p.dur_q, 4),
                            "offset_in_measure_q": round(p.offset_q, 4),
                            "source_event_id": p.source_event_ids[p_idx] if p_idx < len(p.source_event_ids) else None,
                            "tie": p.tie_role,
                            "edited": bool(p.edited),
                        })

    # ---- Invariants ------------------------------------------------------------
    invariants = _check_invariants(content, spans, hand_voice_counts, written_notes, kept, removed)
    if invariants["violations"]:
        warnings.append(f"Notation invariant violation(s): {len(invariants['violations'])}")

    score_map = {
        "kind": "score_map",
        "schema_version": "1.0.0",
        "title": title or settings.title or "Transcription",
        "bpm": round(bpm, 2),
        "meter": base_meter,
        "key": key_name,
        "key_signature_sharps": key_signature_count(key_name),
        "key_confidence": beat_grid.key_confidence,
        "key_ambiguous": bool(beat_grid.key_ambiguous) if settings.key is None else False,
        "meter_confidence": beat_grid.meter_confidence,
        "meter_ambiguous": bool(beat_grid.meter_ambiguous) if settings.time_signature is None else False,
        "grid": settings.grid,
        "triplets": allow_trip,
        "settings": settings.to_dict(),
        "measures": [s.to_dict(beat_map) for s in spans],
        "written_notes": written_notes,
        "chord_symbols": chord_symbols,
        "removed_events": removed,
        "kept_event_ids": [e.id for e in kept],
        "warnings": warnings,
        "note": "Performance timing (note_events.json) and notated timing are separate layers. "
                "Each written note maps to a source_event_id, or is marked edited.",
        "invariants": invariants,
    }
    return ScoreMapBuild(
        score_map=score_map, content=content, spans=spans, hand_voice_counts=hand_voice_counts,
        written_notes=written_notes, kept=kept, removed=removed, chord_symbols=chord_symbols,
        beat_map=beat_map, key_name=key_name, bpm=bpm,
        title=title or settings.title or "Transcription",
        warnings=warnings, invariants=invariants,
    )


def build_score(
    events: list[NoteEvent],
    beat_grid: BeatGrid,
    settings: ScoreSettings | None = None,
    *,
    duration_sec: float | None = None,
    title: str | None = None,
    pitch_spellings: dict[str, str] | None = None,
    score_start_q: float | None = None,
) -> ScoreBuildResult:
    """Convert note events into a grand-staff score with traceable notes."""
    from music21 import (
        stream as m21stream, note as m21note, chord as m21chord, clef as m21clef,
        key as m21key, meter as m21meter, tie as m21tie, layout as m21layout,
        tempo as m21tempo, metadata as m21metadata, dynamics as m21dynamics,
        harmony as m21harmony,
    )
    from music21.stream.makeNotation import makeTupletBrackets as _make_tuplet_brackets

    built = build_score_map(
        events, beat_grid, settings,
        duration_sec=duration_sec, title=title,
        pitch_spellings=pitch_spellings, score_start_q=score_start_q,
    )
    settings = settings or ScoreSettings()
    content, spans = built.content, built.spans
    hand_voice_counts, kept, written_notes = built.hand_voice_counts, built.kept, built.written_notes
    warnings, bpm, key_name = built.warnings, built.bpm, built.key_name
    warnings = built.warnings  # shared list: chord-symbol failures appended below reach score_map

    # ---- Build music21 objects ------------------------------------------------
    score = m21stream.Score()
    md = m21metadata.Metadata()
    md.title = built.title
    md.composer = "Transcribed by ScoreScribe (audio analysis)"
    score.metadata = md

    rh = m21stream.PartStaff(id="RH")
    lh = m21stream.PartStaff(id="LH")
    sig = key_signature_count(key_name)

    chord_by_measure = {int(c["measure"]): c for c in built.chord_symbols}

    has_pickup = spans[0].is_pickup
    for hand, part in (("RH", rh), ("LH", lh)):
        cur_key = key_name
        for span in spans:
            # Notation convention (Gould): anacrusis is measure 0 (implicit),
            # first complete bar is measure 1. Keep internal span.number 1-based.
            m_num = 0 if span.is_pickup else (span.index - 1 if has_pickup else span.number)
            m = m21stream.Measure(number=m_num)
            if span.is_pickup:
                m.paddingLeft = round(meter_quarters(span.meter) - span.length_q, 6)
            if span.index == 1:
                m.insert(0, m21clef.TrebleClef() if hand == "RH" else m21clef.BassClef())
            span_key = span.key or cur_key
            if span.index == 1 or span_key != cur_key:
                tonic, mode = span_key.split()
                m.insert(0, m21key.Key(tonic.replace('b', '-'), mode))
                cur_key = span_key
            prev_span = spans[span.index - 2] if span.index > 1 else None
            if span.index == 1 or (prev_span and prev_span.meter != span.meter):
                m.insert(0, m21meter.TimeSignature(span.meter))
            if hand == "RH" and span.index == 1:
                num = int(round(bpm)) if abs(bpm - round(bpm)) < 0.05 else round(bpm, 1)
                m.insert(0, m21tempo.MetronomeMark(number=num))
            if hand == "RH" and span.number in chord_by_measure:
                chord = chord_by_measure[span.number]
                try:
                    m.insert(
                        float(chord.get("offset_q") or 0.0),
                        m21harmony.ChordSymbol(
                            root=str(chord.get("m21_root") or str(chord["root"]).replace("b", "-")),
                            kind=str(chord.get("m21_kind") or "major"),
                        ),
                    )
                except Exception as exc:  # noqa: BLE001 - chord label must not block notation
                    warnings.append(f"Chord symbol for measure {span.number} could not be written: {exc}")
            last_dyn = None
            for v_idx in range(1, hand_voice_counts[hand] + 1):
                vstream = m21stream.Voice(id=str(v_idx))
                voice_pieces = sorted(content.get((hand, span.index, v_idx), []), key=lambda p: p.offset_q)
                for p in voice_pieces:
                    exact_ql = float(_theory._to_frac(p.dur_q))
                    if p.is_rest:
                        vstream.append(m21note.Rest(quarterLength=exact_ql))
                        continue
                    names = [sp.replace('b', '-') for _midi, sp in p.pitches]
                    obj = m21chord.Chord(names, quarterLength=exact_ql) if len(names) > 1 else m21note.Note(names[0], quarterLength=exact_ql)
                    if p.tie_role:
                        obj.tie = m21tie.Tie(p.tie_role)
                    vstream.append(obj)
                    # Optional dynamics (default off: model velocity is uncalibrated).
                    if settings.emit_dynamics and v_idx == 1:
                        evs = [e for e in kept if e.id in p.source_event_ids]
                        vel = evs[0].velocity if evs and evs[0].velocity is not None else None
                        mark = _dynamic_mark(vel)
                        if mark and mark != last_dyn:
                            m.insert(float(p.offset_q), m21dynamics.Dynamic(mark))
                            last_dyn = mark
                m.insert(0, vstream)
            for vstream in list(m.getElementsByClass(m21stream.Voice)):
                try:
                    _make_tuplet_brackets(vstream, inPlace=True)
                except Exception:  # noqa: BLE001
                    pass
            try:
                m.makeBeams(inPlace=True)
            except Exception:  # noqa: BLE001
                pass
            try:
                m.makeAccidentals(inPlace=True)
            except Exception:  # noqa: BLE001
                pass
            part.append(m)

    staff_group = m21layout.StaffGroup([rh, lh], name="Piano", symbol="brace", barTogether=True)
    score.insert(0, staff_group)
    score.insert(0, rh)
    score.insert(0, lh)

    return ScoreBuildResult(score=score, score_map=built.score_map, warnings=warnings, removed_events=built.removed, invariants=built.invariants)


def _dynamic_mark(velocity: int | None) -> str | None:
    if velocity is None:
        return None
    if velocity < 40:
        return "pp"
    if velocity < 55:
        return "p"
    if velocity < 70:
        return "mp"
    if velocity < 85:
        return "mf"
    if velocity < 100:
        return "f"
    return "ff"


def _absorb_small_gap(full: list[_Piece], gap: float, q_step: float, settings: ScoreSettings, span: MeasureSpan) -> bool:
    """Absorb a gap up to one grid step into the previous note when that keeps a
    single metric-clean notatable duration. Avoids unreadable tiny rests."""
    if not full or gap > q_step + 1e-6:
        return False
    prev = full[-1]
    if prev.is_rest:
        return False
    new_dur = round(prev.dur_q + gap, 6)
    parts = _theory.decompose_metric(
        prev.offset_q, new_dur, span.meter,
        pickup=span.is_pickup, measure_length_q=span.length_q,
        for_rest=False, allow_triplets=settings.triplets,
    )
    if len(parts) == 1 and abs(parts[0] - new_dur) < 1e-4 and _theory.is_standard_note_value(new_dur, allow_triplets=settings.triplets):
        prev.dur_q = new_dur
        return True
    return False


def _rest_pieces(hand: str, v_idx: int, span: MeasureSpan, start_off: float, gap: float, settings: ScoreSettings) -> list[_Piece]:
    out: list[_Piece] = []
    cur = start_off
    durs = _theory.decompose_metric(
        start_off, gap, span.meter,
        pickup=span.is_pickup, measure_length_q=span.length_q,
        for_rest=True, allow_triplets=settings.triplets,
    )
    for d in durs:
        out.append(
            _Piece(
                staff=hand, voice=v_idx, measure_index=span.index,
                offset_q=round(cur, 6), dur_q=round(d, 6), is_rest=True,
                pitches=[], source_event_ids=[], tie_role=None, edited=False,
            )
        )
        cur = round(cur + d, 6)
    return out


def _check_invariants(
    content: dict[tuple[str, int, int], list[_Piece]],
    spans: list[MeasureSpan],
    hand_voice_counts: dict[str, int],
    written_notes: list[dict],
    kept: list[NoteEvent],
    removed: list[dict],
) -> dict[str, Any]:
    violations: list[str] = []
    span_by_index = {s.index: s for s in spans}

    # 1. Every voice in every measure sums exactly to the measure length.
    sums_ok = True
    for span in spans:
        for hand in ("RH", "LH"):
            for v_idx in range(1, hand_voice_counts.get(hand, 1) + 1):
                total = round(sum(p.dur_q for p in content.get((hand, span.index, v_idx), [])), 6)
                if abs(total - span.length_q) > 1e-4:
                    sums_ok = False
                    violations.append(
                        f"Measure {span.number} {hand} voice {v_idx}: duration {total} != measure length {span.length_q}"
                    )

    # 2. Pieces stay inside their measure and do not cross barlines.
    barline_ok = True
    for span in spans:
        for hand in ("RH", "LH"):
            for v_idx in range(1, hand_voice_counts.get(hand, 1) + 1):
                for p in content.get((hand, span.index, v_idx), []):
                    if p.offset_q < -1e-5 or p.offset_q + p.dur_q > span.length_q + 1e-4:
                        barline_ok = False
                        violations.append(f"Measure {span.number} {hand} voice {v_idx}: piece crosses barline at q={p.offset_q}")

    # 3. Tie chains: contiguous, start -> (continue)* -> stop; one attack per event.
    ties_ok = True
    attacks: dict[str, int] = {}
    chains: dict[tuple[str, int, str], list[_Piece]] = {}
    for p in [p for key in sorted(content) for p in content[key]]:
        if p.is_rest:
            continue
        for ev_id, (_midi, _sp) in zip(p.source_event_ids, p.pitches):
            chains.setdefault((ev_id, _midi, p.staff), []).append(p)
            if p.tie_role not in ("stop", "continue"):
                attacks[ev_id] = attacks.get(ev_id, 0) + 1
    for (ev_id, midi, staff), plist in chains.items():
        plist_sorted = sorted(plist, key=lambda p: (span_by_index[p.measure_index].start_q + p.offset_q))
        if len(plist_sorted) > 1:
            if plist_sorted[0].tie_role != "start":
                ties_ok = False
                violations.append(f"Event {ev_id} pitch {midi}: tie chain does not start with a tie")
            if plist_sorted[-1].tie_role not in ("stop",):
                ties_ok = False
                violations.append(f"Event {ev_id} pitch {midi}: tie chain does not end with a tie stop")
            for a, b in zip(plist_sorted, plist_sorted[1:]):
                a_end = span_by_index[a.measure_index].start_q + a.offset_q + a.dur_q
                b_start = span_by_index[b.measure_index].start_q + b.offset_q
                if abs(a_end - b_start) > 1e-4:
                    ties_ok = False
                    violations.append(f"Event {ev_id} pitch {midi}: tie segments are not contiguous")
                if b.tie_role not in ("continue", "stop"):
                    ties_ok = False
                    violations.append(f"Event {ev_id} pitch {midi}: middle tie segment has role {b.tie_role}")
        else:
            if plist_sorted[0].tie_role is not None:
                ties_ok = False
                violations.append(f"Event {ev_id} pitch {midi}: single piece must not carry a tie")
    for ev in kept:
        if attacks.get(ev.id, 0) != 1:
            ties_ok = False
            violations.append(f"Event {ev.id}: expected exactly 1 attack, found {attacks.get(ev.id, 0)}")

    # 4. Every kept event is traceable to at least one written note.
    trace_ok = True
    written_ids = {w["source_event_id"] for w in written_notes}
    for ev in kept:
        if ev.id not in written_ids:
            trace_ok = False
            violations.append(f"Event {ev.id} has no written note")

    return {
        "voice_measure_sums_ok": sums_ok,
        "barline_ok": barline_ok,
        "ties_ok": ties_ok,
        "traceability_ok": trace_ok,
        "attacks_per_event_ok": all(attacks.get(ev.id, 0) == 1 for ev in kept),
        "kept_events": len(kept),
        "removed_events": len(removed),
        "written_notes": len(written_notes),
        "violations": violations,
    }
