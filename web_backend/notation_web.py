"""Music21-free score_map construction reusing `sc_engine.notation`'s exact quantizer.

`notation.build_score` computes note cleaning, beat mapping, quantization, span/pickup
detection, hand assignment, chord symbols, voice assignment, metric decomposition,
pitch spelling, rests and invariants in pure Python, then builds a music21 `Score`
only for MusicXML/MIDI string serialization.

On Vercel we avoid the music21/matplotlib dependency chain (~180 MB) by running the
exact same pure stages via `sc_engine.notation` helpers and producing:
  - the identical `score_map` dictionary, and
  - a native `score_doc` (via `sc_engine.score_ops.doc_from_score_map`), from which
    MusicXML (`doc_to_musicxml`), score MIDI (`write_score_doc_midi`), timeline and
    score_map views are produced without music21.
"""

from __future__ import annotations

import math
from typing import Any

from sc_engine import notation as _n
from sc_engine import theory as _theory
from sc_engine.score_doc import ScoreDocError, normalize_score_doc, validate_score_doc
from sc_engine.schema import BeatGrid, NoteEvent, ScoreSettings
from sc_engine.score_ops import doc_from_score_map


def build_score_map_pure(
    events: list[NoteEvent],
    beat_grid: BeatGrid,
    settings: ScoreSettings | None = None,
    *,
    duration_sec: float | None = None,
    title: str | None = None,
    pitch_spellings: dict[str, str] | None = None,
    score_start_q: float | None = None,
) -> dict[str, Any]:
    settings = settings or ScoreSettings()
    warnings: list[str] = []
    EPS = _n.EPS

    kept, removed = _n.clean_events(events, settings)

    base_meter = settings.time_signature or beat_grid.meter or "4/4"
    if base_meter not in _n.TIME_SIG_MAP:
        warnings.append(f"Time signature {base_meter} is not in the supported meter set; using 4/4.")
        base_meter = "4/4"
    if settings.time_signature is None and (beat_grid.meter_ambiguous or not beat_grid.meter):
        warnings.append(f"Meter is an estimate and may be ambiguous. Used {base_meter}; override it in score settings if needed.")
    raw_key = settings.key or beat_grid.key or "C major"
    key_name = raw_key if raw_key in _n.KEY_SIGNATURE_SHARPS else "C major"
    if key_name != raw_key:
        try:
            norm_k = _theory.normalize_key_text(raw_key)
            if norm_k in _n.KEY_SIGNATURE_SHARPS:
                key_name = norm_k
        except Exception:
            pass
    if key_name not in _n.KEY_SIGNATURE_SHARPS:
        warnings.append(f"Key '{raw_key}' is not a standard key signature; using C major.")
        key_name = "C major"
    key_changes = {
        int(c["measure"]): c["key"]
        for c in (settings.key_changes or [])
        if isinstance(c, dict) and c.get("key") in _n.KEY_SIGNATURE_SHARPS and isinstance(c.get("measure"), int)
    }
    if settings.key is None and (beat_grid.key_ambiguous or beat_grid.key is None):
        warnings.append(f"Key is an estimate and may be ambiguous. Used {key_name}; override it in score settings if needed.")
    bpm = float(settings.tempo_bpm or beat_grid.bpm or 120.0)
    if settings.tempo_bpm is None and beat_grid.tempo_stability == "variable":
        warnings.append("Tempo varies across this recording. The beat map is used for quantization; check the rhythm.")

    beat_map = _n.BeatMap.from_grid(beat_grid, settings)
    q_step = 4.0 / settings.grid
    t_base = q_step * 2.0 / 3.0 if settings.triplets else None
    candidates = [q_step] + ([t_base] if t_base else [])

    qevents: list[_n._QEvent] = []
    for ev in kept:
        q_on = _n._snap(beat_map.sec_to_q(ev.onset), candidates)
        q_off = _n._snap(beat_map.sec_to_q(ev.offset), candidates)
        if q_off - q_on < q_step - EPS:
            q_off = round(q_on + q_step, 6)
        qevents.append(_n._QEvent(event=ev, q_on=q_on, q_off=q_off))

    spans: list[_n.MeasureSpan] = []
    content: dict[tuple[str, int, int], list[_n._Piece]] = {}
    chord_symbols: list[dict[str, Any]] = []

    if qevents:
        q_first = min(qe.q_on for qe in qevents)
        q_last = max(qe.q_off for qe in qevents)
        measure_len0 = _n.meter_quarters(base_meter)

        if settings.pickup_beats is not None:
            if settings.pickup_beats > 0:
                _, den0 = _n.TIME_SIG_MAP[base_meter]
                pickup_q = round(settings.pickup_beats * 4.0 / den0, 6)
                start_q = float(score_start_q) if score_start_q is not None else q_first
            else:
                pickup_q = 0.0
                start_q = float(math.floor((q_first + EPS) / measure_len0) * measure_len0)
        else:
            phase = 0.0
            if (
                beat_grid.method == "librosa_dynamic_beat"
                and beat_grid.downbeats
                and not beat_grid.meter_ambiguous
                and beat_grid.meter == base_meter
                and settings.tempo_bpm is None
                and settings.beat_origin is None
            ):
                phase = round(beat_map.sec_to_q(beat_grid.downbeats[0]))
            bar_floor = phase + math.floor((q_first - phase + EPS) / measure_len0) * measure_len0
            pos = q_first - bar_floor
            if pos > EPS and pos >= measure_len0 / 2.0 - EPS:
                pickup_q = round(measure_len0 - pos, 6)
                start_q = q_first
            else:
                pickup_q = 0.0
                start_q = round(q_first - pos, 6)

        spans = _n._generate_spans(start_q, q_last, base_meter, pickup_q, settings.meter_changes)
        for s in spans:
            s.key = _n._active_key_for_span(s.index, key_name, key_changes)

        _n._assign_hands(qevents)
        chord_symbols = _n._estimate_chord_symbols(qevents, spans, settings, warnings)

        for hand in ("RH", "LH"):
            hand_q = [qe for qe in qevents if qe.hand == hand]
            units = _n._group_units(hand_q)
            hand_units_sorted = sorted(units, key=lambda u: (u.q_on, -max(e.pitch for e in u.events)))
            neighbor_context: dict[int, tuple[int | None, int | None]] = {}
            for ui, u in enumerate(hand_units_sorted):
                prev_m = hand_units_sorted[ui - 1].events[0].pitch if ui > 0 and hand_units_sorted[ui - 1].q_off <= u.q_on + EPS else None
                next_m = hand_units_sorted[ui + 1].events[0].pitch if ui + 1 < len(hand_units_sorted) else None
                neighbor_context[id(u)] = (prev_m, next_m)
            voices = _n._assign_voices(units, max_voices=2, warnings=warnings) if units else [[]]
            for v_idx, v_units in enumerate(voices, start=1):
                for unit in v_units:
                    prev_m, next_m = neighbor_context.get(id(unit), (None, None))
                    unit_pieces: list[tuple[_n.MeasureSpan, float, float]] = []
                    for span in spans:
                        s = max(unit.q_on, span.start_q)
                        e = min(unit.q_off, span.start_q + span.length_q)
                        if e - s > EPS:
                            unit_pieces.append((span, s, e))
                    expanded: list[tuple[_n.MeasureSpan, float, float]] = []
                    for span, s, e in unit_pieces:
                        local_off = round(s - span.start_q, 6)
                        durs = _theory.decompose_metric(
                            local_off,
                            round(e - s, 6),
                            span.meter,
                            pickup=span.is_pickup,
                            measure_length_q=span.length_q,
                            for_rest=False,
                            allow_triplets=settings.triplets,
                        )
                        cur = local_off
                        for d in durs:
                            expanded.append((span, round(span.start_q + cur, 6), d))
                            cur = round(cur + d, 6)
                    total = len(expanded)
                    first_key = expanded[0][0].key or key_name if expanded else key_name
                    spelled = _n._spell_unit_events(unit, first_key, prev_m, next_m, pitch_spellings)
                    ids = [ev.id for ev in unit.events]
                    for n_i, (span, seg_start, seg_dur) in enumerate(expanded):
                        if n_i == 0:
                            role = "start" if total > 1 else None
                        elif n_i == total - 1:
                            role = "stop"
                        else:
                            role = "continue"
                        piece = _n._Piece(
                            staff=hand,
                            voice=v_idx,
                            measure_index=span.index,
                            offset_q=round(seg_start - span.start_q, 6),
                            dur_q=round(seg_dur, 6),
                            is_rest=False,
                            pitches=spelled,
                            source_event_ids=ids,
                            tie_role=role,
                            edited=all(ev.edited for ev in unit.events),
                        )
                        content.setdefault((hand, span.index, v_idx), []).append(piece)

        hand_voice_counts = {}
        for hand in ("RH", "LH"):
            n_v = max([v for (h, _m, v) in content.keys() if h == hand] + [1])
            hand_voice_counts[hand] = n_v
        for span in spans:
            for hand in ("RH", "LH"):
                for v_idx in range(1, hand_voice_counts[hand] + 1):
                    key = (hand, span.index, v_idx)
                    note_pieces = sorted(content.get(key, []), key=lambda p: p.offset_q)
                    full: list[_n._Piece] = []
                    cursor = 0.0
                    for p in note_pieces:
                        gap = round(p.offset_q - cursor, 6)
                        if gap > EPS and not _n._absorb_small_gap(full, gap, q_step, settings, span):
                            full.extend(_n._rest_pieces(hand, v_idx, span, cursor, gap, settings))
                        full.append(p)
                        cursor = round(p.offset_q + p.dur_q, 6)
                    gap = round(span.length_q - cursor, 6)
                    if gap > EPS and not _n._absorb_small_gap(full, gap, q_step, settings, span):
                        full.extend(_n._rest_pieces(hand, v_idx, span, cursor, gap, settings))
                    content[key] = full
    else:
        hand_voice_counts = {"RH": 1, "LH": 1}

    written_notes: list[dict[str, Any]] = []
    wn_counter = 0
    for hand in ("RH", "LH"):
        for span in spans:
            for v_idx in range(1, hand_voice_counts.get(hand, 1) + 1):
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

    # Handle empty-spans fallback identically to build_score.
    if not spans:
        meter0 = base_meter
        length0 = _n.meter_quarters(meter0)
        spans = [_n.MeasureSpan(index=1, number=1, start_q=0.0, length_q=length0, meter=meter0, is_pickup=False, key=key_name)]
        warnings.append("No notes kept after cleaning; the score contains rests only.")
        for hand in ("RH", "LH"):
            content[(hand, 1, 1)] = _n._rest_pieces(hand, 1, spans[0], 0.0, spans[0].length_q, settings)

    invariants = _n._check_invariants(content, spans, hand_voice_counts, written_notes, kept, removed)
    if invariants["violations"]:
        warnings.append(f"Notation invariant violation(s): {len(invariants['violations'])}")

    score_map = {
        "kind": "score_map",
        "schema_version": "1.0.0",
        "title": title or settings.title or "Transcription",
        "bpm": round(bpm, 2),
        "meter": base_meter,
        "key": key_name,
        "key_signature_sharps": _n.key_signature_count(key_name),
        "key_confidence": beat_grid.key_confidence,
        "key_ambiguous": bool(beat_grid.key_ambiguous) if settings.key is None else False,
        "meter_confidence": beat_grid.meter_confidence,
        "meter_ambiguous": bool(beat_grid.meter_ambiguous) if settings.time_signature is None else False,
        "grid": settings.grid,
        "triplets": settings.triplets,
        "settings": settings.to_dict(),
        "measures": [s.to_dict(beat_map) for s in spans],
        "written_notes": written_notes,
        "chord_symbols": chord_symbols,
        "removed_events": removed,
        "kept_event_ids": [e.id for e in kept],
        "warnings": warnings,
        "note": (
            "Performance timing (note_events.json) and notated timing are separate layers. "
            "Each written note maps to a source_event_id, or is marked edited."
        ),
        "invariants": invariants,
    }
    return {
        "score_map": score_map,
        "warnings": warnings,
        "removed_events": removed,
        "invariants": invariants,
    }


def doc_from_quantized_score_map(
    score_map: dict[str, Any],
    *,
    source_kind: str = "detected",
    job_id: str | None = None,
    title: str | None = None,
) -> dict[str, Any]:
    doc = doc_from_score_map(score_map, source_kind=source_kind, job_id=job_id, title=title)
    clean = normalize_score_doc(doc)
    validate_score_doc(clean)
    return clean
