"""Import an existing MIDI or MusicXML score into the ScoreScribe job format.

This is an ingest path, not audio transcription: notes come from the file,
then the same notation/exports layer rebuilds a traceable sheet. Clear errors
are raised for unsupported extensions, empty scores and unreadable files.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from . import __version__
from .export import (
    write_musicxml,
    write_pdf,
    write_performance_midi,
    write_score_midi,
    write_timing_csv,
)
from . import theory as _theory
from .notation import build_score, meter_quarters
from .schema import SUPPORTED_KEYS, SUPPORTED_METERS, BeatGrid, NoteEvent, ScoreSettings, utc_now

IMPORT_EXTENSIONS = {".mid", ".midi", ".musicxml", ".xml", ".mxl"}


class ScoreImportError(RuntimeError):
    """Raised when an imported score file is unsupported or unreadable."""


def _key_from_sharps(sharps: int, mode: str = "major") -> str:
    """Exact key name for a MusicXML ``<fifths>`` signature.

    All standard signatures from -7 flats to +7 sharps are preserved verbatim
    (Gb major stays Gb major, D# minor stays D# minor). Extreme theoretical
    signatures beyond +/-7 sharps are folded by enharmonic octave equivalents.
    """
    f = int(sharps)
    while f > 7:
        f -= 12
    while f < -7:
        f += 12
    m = "minor" if str(mode).lower().startswith("min") else "major"
    return _theory.key_from_fifths(f, m)


def _key_name_from_m21(key_obj: Any) -> str | None:
    try:
        raw_mode = str(getattr(key_obj, "mode", None) or "").lower()
        mode = "minor" if raw_mode.startswith("min") else "major"
        sharps = getattr(key_obj, "sharps", None)
        if sharps is not None:
            return _key_from_sharps(int(sharps), mode)
        tonic = str(key_obj.tonic.name).replace("-", "b")
        name = f"{tonic} {mode}"
        return name if name in SUPPORTED_KEYS else None
    except Exception:
        return None


def _read_score_metadata(parsed: Any) -> tuple[float, str, str]:
    from music21 import key as m21key, meter as m21meter, tempo as m21tempo

    flat = parsed.flatten()
    bpm = 120.0
    for mark in flat.getElementsByClass(m21tempo.MetronomeMark):
        try:
            value = float(mark.getQuarterBPM())
        except Exception:
            value = None
        if value is None:
            try:
                value = float(mark.number)
            except Exception:
                value = None
        if value and 20 <= value <= 400:
            bpm = value
            break
    meter_text = "4/4"
    for ts in flat.getElementsByClass(m21meter.TimeSignature):
        ratio = str(getattr(ts, "ratioString", "") or "")
        if ratio in SUPPORTED_METERS:
            meter_text = ratio
            break
    key_name = "C major"
    for k in flat.getElementsByClass(m21key.Key):
        found = _key_name_from_m21(k)
        if found:
            key_name = found
            break
    else:
        for ks in flat.getElementsByClass(m21key.KeySignature):
            found = _key_name_from_m21(ks)
            if found:
                key_name = found
                break
    return bpm, meter_text, key_name


def _part_measure_lists(parsed: Any) -> list[list[Any]]:
    from music21 import stream as m21stream

    parts = list(getattr(parsed, "parts", []) or [])
    if not parts:
        measures = list(parsed.getElementsByClass(m21stream.Measure)) if hasattr(parsed, "getElementsByClass") else []
        return [measures] if measures else []
    result: list[list[Any]] = []
    for p in parts:
        measures = list(p.getElementsByClass(m21stream.Measure))
        if measures:
            result.append(measures)
    return result


def _visible_measure_length_q(m: Any) -> float:
    """Actual written duration of a measure, ignoring music21's hidden pickup rests.

    When MusicXML omits ``implicit="yes"`` or ``paddingLeft`` on an anacrusis,
    music21 pads the measure with a hidden ``print-object="no"`` rest so
    ``m.duration.quarterLength`` becomes the full bar. Excluding hidden rests
    recovers the real notated span of the bar.
    """
    try:
        full = float(m.duration.quarterLength)
    except Exception:
        full = 4.0
    try:
        elems = list(m.notesAndRests)
    except Exception:
        return full
    has_hidden_rest = any(
        getattr(el, "isRest", False) and bool(getattr(el.style, "hideObjectOnPrint", False))
        for el in elems
    )
    if not has_hidden_rest:
        return full
    visible_end = 0.0
    for el in elems:
        if bool(getattr(el.style, "hideObjectOnPrint", False)):
            continue
        visible_end = max(visible_end, float(el.offset) + float(el.quarterLength))
    return round(visible_end, 6) if visible_end > 1e-5 else full


def _part_quarter_positions(measures: list[Any]) -> tuple[dict[int, float], list[float], list[float]]:
    """Map each measure's ``id()`` to its true written quarter start; also lists starts/lengths."""
    starts_by_id: dict[int, float] = {}
    starts: list[float] = []
    lengths: list[float] = []
    cursor = 0.0
    for m in measures:
        length_q = _visible_measure_length_q(m)
        starts_by_id[id(m)] = round(cursor, 6)
        starts.append(round(cursor, 6))
        lengths.append(round(length_q, 6))
        cursor += length_q
    return starts_by_id, starts, lengths


def _read_meter_changes(parsed: Any, base_meter: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Collect supported meter changes that occur after the first measure (by bar ordinal)."""
    from music21 import meter as m21meter

    by_measure: dict[int, str] = {}
    for measures in _part_measure_lists(parsed):
        for ordinal, m in enumerate(measures, start=1):
            if ordinal < 2 or ordinal in by_measure:
                continue
            ts_list = list(m.getElementsByClass(m21meter.TimeSignature))
            if not ts_list:
                continue
            ratio = str(getattr(ts_list[0], "ratioString", "") or "")
            by_measure[ordinal] = ratio
    changes: list[dict[str, Any]] = []
    warnings: list[str] = []
    current = base_meter
    for measure_no in sorted(by_measure):
        ratio = by_measure[measure_no]
        if ratio == current:
            continue
        if ratio not in SUPPORTED_METERS:
            warnings.append(
                f"Meter change at measure {measure_no} ({ratio or 'unknown'}) is not supported; kept {current}."
            )
            continue
        changes.append({"measure": measure_no, "time_signature": ratio})
        current = ratio
    return changes, warnings


def _read_key_changes(parsed: Any, base_key: str) -> list[dict[str, Any]]:
    """Collect key signature changes after the first measure (1-based bar ordinal)."""
    from music21 import key as m21key

    by_measure: dict[int, str] = {}
    for measures in _part_measure_lists(parsed):
        for ordinal, m in enumerate(measures, start=1):
            if ordinal < 2 or ordinal in by_measure:
                continue
            ks_list = list(m.getElementsByClass(m21key.KeySignature))
            if not ks_list:
                continue
            k_name = _key_name_from_m21(ks_list[0])
            if k_name:
                by_measure[ordinal] = k_name
    changes: list[dict[str, Any]] = []
    current = base_key
    for measure_no in sorted(by_measure):
        k_name = by_measure[measure_no]
        if k_name != current:
            changes.append({"measure": measure_no, "key": k_name})
            current = k_name
    return changes


def _tempo_map(parsed: Any, fallback_bpm: float) -> list[tuple[float, float, float]]:
    """Return contiguous (start_q, end_q, bpm) segments from the score tempo map."""
    try:
        boundaries = parsed.metronomeMarkBoundaries()
    except Exception:
        boundaries = []
    segments: list[tuple[float, float, float]] = []
    for item in boundaries or []:
        try:
            start_q = float(item[0])
            end_q = float(item[1])
            mark = item[2]
            bpm = mark.getQuarterBPM()
            if bpm is None:
                bpm = mark.number
            bpm = float(bpm)
        except Exception:
            continue
        if bpm and 20.0 <= bpm <= 400.0 and end_q > start_q:
            segments.append((start_q, end_q, bpm))
    if not segments:
        return []
    segments.sort(key=lambda seg: seg[0])
    filled: list[tuple[float, float, float]] = []
    cursor = 0.0
    current = fallback_bpm
    for start_q, end_q, bpm in segments:
        if start_q > cursor + 1e-9:
            filled.append((cursor, start_q, current))
        filled.append((start_q, end_q, bpm))
        cursor = end_q
        current = bpm
    return filled


def _q_to_sec(q: float, segments: list[tuple[float, float, float]], fallback_bpm: float) -> float:
    if not segments:
        return q * 60.0 / fallback_bpm
    t = 0.0
    for start_q, end_q, bpm in segments:
        if q <= start_q:
            break
        span_end = min(q, end_q)
        if span_end > start_q:
            t += (span_end - start_q) * 60.0 / bpm
        if q <= end_q:
            return t
    last_end = segments[-1][1]
    return t + max(0.0, q - last_end) * 60.0 / segments[-1][2]


def _measure_start_quarters(parsed: Any) -> list[float]:
    """Measure start offsets (in quarter notes) from the parsed score, if present."""
    from music21 import stream as m21stream

    best: list[float] = []
    try:
        parts = list(parsed.parts) or [parsed]
        for part in parts:
            measures = list(part.getElementsByClass(m21stream.Measure))
            offsets = sorted({round(float(m.offset), 6) for m in measures})
            if len(offsets) > len(best):
                best = offsets
    except Exception:
        return []
    return best


def _offset_in_measure_q(element: Any, m_el: Any, fallback_off: float) -> float:
    """Offset of ``element`` inside measure ``m_el`` even when nested in a Voice."""
    try:
        return float(m_el.elementOffset(element))
    except Exception:
        pass
    try:
        for site in list(element.sites):
            try:
                off_site = float(m_el.elementOffset(site))
                off_el = float(site.elementOffset(element))
                return off_site + off_el
            except Exception:
                continue
    except Exception:
        pass
    return fallback_off


def _meter_measure_starts(base_meter: str, meter_changes: list[dict[str, Any]], total_q: float) -> list[float]:
    """Measure start offsets generated from a meter sequence (no score measures)."""
    changes = {int(c["measure"]): c["time_signature"] for c in meter_changes}
    starts = [0.0]
    q = 0.0
    index = 1
    current = base_meter
    while index <= 4000:
        if index in changes:
            current = changes[index]
        q += meter_quarters(current)
        if q >= total_q - 1e-6:
            break
        starts.append(round(q, 6))
        index += 1
    return starts


def import_score_file(
    input_path: str | Path,
    out_dir: str | Path,
    *,
    settings: ScoreSettings | None = None,
    title: str | None = None,
) -> dict[str, Any]:
    """Import a MIDI/MusicXML file and write note_events, score and exports."""
    from music21 import chord as m21chord, converter, note as m21note, stream as m21stream

    input_path = Path(input_path)
    ext = input_path.suffix.lower()
    if ext not in IMPORT_EXTENSIONS:
        raise ScoreImportError(
            f"Unsupported score file type '{ext or '(none)'}'. Supported: "
            + ", ".join(sorted(e.lstrip('.') for e in IMPORT_EXTENSIONS))
        )
    if not input_path.exists() or input_path.stat().st_size == 0:
        raise ScoreImportError("The score file is missing or empty.")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    try:
        parsed = converter.parse(str(input_path))
    except Exception as exc:  # noqa: BLE001
        raise ScoreImportError(f"Could not read {ext.lstrip('.').upper()} score: {exc}") from exc
    if parsed is None:
        raise ScoreImportError("The score file could not be parsed.")

    from fractions import Fraction
    import math

    bpm, meter_text, key_name = _read_score_metadata(parsed)
    part_lists = _part_measure_lists(parsed)
    primary_measures = max(part_lists, key=len) if part_lists else []
    measure_q_base: dict[int, float] = {}
    primary_starts_q: list[float] = []
    primary_lengths_q: list[float] = []
    file_total_q = 0.0
    for measures in part_lists:
        starts_by_id, starts, lengths = _part_quarter_positions(measures)
        measure_q_base.update(starts_by_id)
        if measures is primary_measures:
            primary_starts_q, primary_lengths_q = starts, lengths
        if starts and lengths:
            file_total_q = max(file_total_q, starts[-1] + lengths[-1])

    # Extract notes in exact written quarter-note coordinates (immune to hidden
    # pickup padding rests), preserving original enharmonic spelling and ties.
    raw: list[tuple[float, float, int, str | None, str, str]] = []
    file_has_triplets = False
    file_min_grid = 16
    try:
        for item in parsed.flatten().secondsMap:
            element = item.get("element")
            if isinstance(element, m21note.Note):
                entries = [
                    (element.pitch.midi, element.tie.type if element.tie is not None else None, element.pitch)
                ]
            elif isinstance(element, m21chord.Chord):
                entries = [
                    (n.pitch.midi, n.tie.type if n.tie is not None else None, n.pitch)
                    for n in element.notes
                ]
            else:
                continue
            dur_q = float(element.quarterLength)
            if dur_q <= 0:
                continue
            m_el = element.getContextByClass(m21stream.Measure)
            if m_el is not None and id(m_el) in measure_q_base:
                base_q = measure_q_base[id(m_el)]
                fallback_off = float(item.get("offsetSeconds") or 0.0) * bpm / 60.0 - base_q
                off_in_m = _offset_in_measure_q(element, m_el, fallback_off)
                q_on = base_q + off_in_m
            else:
                q_on = float(item.get("offsetSeconds") or 0.0) * bpm / 60.0
            q_off = q_on + dur_q
            q_on_r, q_off_r = round(q_on, 6), round(q_off, 6)

            fd = Fraction(str(round(dur_q, 5))).limit_denominator(96)
            fp = Fraction(str(round(q_on % 1.0, 5))).limit_denominator(96)
            if fd.denominator % 3 == 0 or fp.denominator % 3 == 0:
                file_has_triplets = True
            else:
                for g in (16, 32, 64):
                    if (
                        abs(dur_q * g / 4.0 - round(dur_q * g / 4.0)) < 1e-3
                        and abs(q_on * g / 4.0 - round(q_on * g / 4.0)) < 1e-3
                    ):
                        file_min_grid = max(file_min_grid, g)
                        break
                else:
                    file_min_grid = max(file_min_grid, 64)

            part = element.getContextByClass(m21stream.Part)
            voice = element.getContextByClass(m21stream.Voice)
            # Ties only connect within one part/voice; the same pitch tied in
            # another voice (or staff) is a separate sounding note.
            group = f"{getattr(part, 'id', '')}|{getattr(voice, 'id', '')}"
            for pitch, tie_type, pitch_obj in entries:
                if 0 <= int(pitch) <= 127:
                    spelled = str(getattr(pitch_obj, "nameWithOctave", "")).replace("-", "b")
                    try:
                        _st, _al, _oc, sp_midi = _theory.spelled_to_parts(spelled)
                        if sp_midi != int(pitch):
                            spelled = ""
                    except Exception:
                        spelled = ""
                    raw.append((q_on_r, q_off_r, int(pitch), tie_type, group, spelled))
    except Exception as exc:  # noqa: BLE001
        raise ScoreImportError(f"Could not extract notes from the score: {exc}") from exc
    if not raw:
        raise ScoreImportError("No notes were found in the score file.")

    # music21 lists each tied continuation as its own element; merge contiguous
    # segments so one sounding note stays one event (notation rebuilds the ties).
    tie_rank = {"stop": 0, "continue": 0, "start": 1, None: 2}
    raw.sort(key=lambda r: (r[0], r[2], tie_rank.get(r[3], 2), r[4]))
    merged_notes: list[list[Any]] = []
    open_ties: dict[tuple[str, int], int] = {}
    for q_on, q_off, pitch, tie_type, group, spelled in raw:
        tie_key = (group, pitch)
        if tie_type in ("stop", "continue") and tie_key in open_ties:
            index = open_ties[tie_key]
            if q_on <= float(merged_notes[index][1]) + 1e-3:
                if q_off > float(merged_notes[index][1]):
                    merged_notes[index][1] = q_off
                if tie_type == "stop":
                    open_ties.pop(tie_key, None)
                continue
        merged_notes.append([q_on, q_off, pitch, spelled])
        if tie_type in ("start", "continue"):
            open_ties[tie_key] = len(merged_notes) - 1

    base_settings = settings or ScoreSettings()
    meter_overridden = base_settings.time_signature is not None or bool(base_settings.meter_changes)
    tempo_overridden = base_settings.tempo_bpm is not None
    file_meter_changes: list[dict[str, Any]] = []
    import_warnings: list[str] = []
    if not meter_overridden:
        file_meter_changes, import_warnings = _read_meter_changes(parsed, meter_text)
    file_key_changes = _read_key_changes(parsed, key_name) if base_settings.key is None else []

    # Anacrusis (pickup) detection from the file's first partial bar, expressed
    # in denominator beats (e.g. 1 quarter beat in 4/4, 3 eighth beats in 6/8).
    eff_meter_tmp = base_settings.time_signature or meter_text
    try:
        _num0, den0 = (int(x) for x in eff_meter_tmp.split("/", 1))
    except Exception:
        den0 = 4
    unit_q0 = 4.0 / den0
    bar_len0 = meter_quarters(eff_meter_tmp)
    file_pickup_beats: float = 0.0
    if not meter_overridden and primary_lengths_q:
        first_len = primary_lengths_q[0]
        if 0.0 < first_len < bar_len0 - 1e-4:
            ratio_b = first_len / unit_q0
            if abs(ratio_b * 4 - round(ratio_b * 4)) < 1e-3 and ratio_b > 0:
                file_pickup_beats = round(ratio_b, 4)

    merged = {
        **base_settings.to_dict(),
        "time_signature": base_settings.time_signature or meter_text,
        "key": base_settings.key or key_name,
        # Leave tempo_bpm as the user override only: when None, notation uses
        # the imported beat grid (which may carry mid-score tempo changes).
        "tempo_bpm": base_settings.tempo_bpm,
        "meter_changes": base_settings.meter_changes or file_meter_changes,
        "key_changes": base_settings.key_changes or file_key_changes,
        "pickup_beats": file_pickup_beats if base_settings.pickup_beats is None else base_settings.pickup_beats,
        "triplets": True if base_settings.triplets else file_has_triplets,
        "grid": max(int(base_settings.grid), int(file_min_grid)),
        "min_confidence": 0.0 if base_settings.min_confidence == 0.35 else base_settings.min_confidence,
        "min_note_ms": 0.0 if base_settings.min_note_ms == 50.0 else base_settings.min_note_ms,
    }
    import_settings = ScoreSettings.from_dict(merged)
    title_text = title or (getattr(parsed.metadata, "title", None) if parsed.metadata else None) or input_path.stem

    # Beat grid from the effective tempo/meter; imported timing is already notated.
    # Beats are quarter-note beats (one per quarter), so a 6/8 measure spans
    # three beats and downbeats fall on each measure start. Tempo and meter
    # changes inside the file are followed unless the user overrode them.
    eff_bpm = float(import_settings.tempo_bpm or bpm)
    eff_meter = import_settings.time_signature or meter_text
    eff_key = import_settings.key or key_name
    eff_meter_changes = list(import_settings.meter_changes or [])

    if tempo_overridden:
        tempo_segments: list[tuple[float, float, float]] = []
        grid_bpm = eff_bpm
    else:
        tempo_segments = _tempo_map(parsed, eff_bpm)
        grid_bpm = tempo_segments[0][2] if tempo_segments else eff_bpm

    def q_to_sec(q: float) -> float:
        return _q_to_sec(q, tempo_segments, grid_bpm)

    events: list[NoteEvent] = []
    pitch_spellings: dict[str, str] = {}
    for i, (q_on, q_off, pitch, spelled) in enumerate(merged_notes, start=1):
        ev_id = f"ev-{i:04d}"
        onset_sec = round(q_to_sec(float(q_on)), 5)
        offset_sec = round(q_to_sec(float(q_off)), 5)
        if offset_sec <= onset_sec:
            offset_sec = round(onset_sec + 60.0 / eff_bpm * 0.05, 5)
        events.append(
            NoteEvent(
                id=ev_id,
                pitch=int(pitch),
                onset=onset_sec,
                offset=offset_sec,
                velocity=None,
                confidence=None,
                confidence_kind=None,
                instrument="piano",
                source="import",
                edited=False,
                source_event_ids=[],
                pitch_bend=None,
            )
        )
        if spelled:
            pitch_spellings[ev_id] = str(spelled)
    duration_sec = max((e.offset for e in events), default=1.0)

    max_event_q = max((float(mn[1]) for mn in merged_notes), default=0.0)
    try:
        parsed_total_q = float(parsed.highestTime)
    except Exception:
        parsed_total_q = file_total_q
    total_q = max(file_total_q if not meter_overridden else parsed_total_q, max_event_q, 1e-6)

    beat_count = max(1, int(math.ceil(total_q - 1e-6)))
    beats = [round(q_to_sec(i), 5) for i in range(beat_count)]

    if meter_overridden:
        measure_starts = _meter_measure_starts(eff_meter, eff_meter_changes, total_q)
    else:
        measure_starts = [q for q in primary_starts_q if q < total_q - 1e-6]
        if not measure_starts:
            measure_starts = _meter_measure_starts(eff_meter, eff_meter_changes, total_q)
    downbeats = sorted({round(q_to_sec(q), 5) for q in measure_starts})

    distinct_tempos = {round(seg[2], 2) for seg in tempo_segments}
    if len(distinct_tempos) > 1:
        tempo_stability = "variable"
        ibi = [b - a for a, b in zip(beats, beats[1:])]
        if len(ibi) >= 2:
            mean_ibi = sum(ibi) / len(ibi)
            variance = sum((x - mean_ibi) ** 2 for x in ibi) / len(ibi)
            tempo_cv = round(math.sqrt(variance) / (mean_ibi + 1e-9), 4)
        else:
            tempo_cv = None
    else:
        tempo_stability = "steady"
        tempo_cv = 0.0

    grid = BeatGrid(
        method="imported",
        bpm=round(grid_bpm, 2),
        beats=beats,
        downbeats=downbeats,
        meter=eff_meter,
        meter_confidence=1.0,
        meter_ambiguous=False,
        key=eff_key,
        key_confidence=1.0,
        key_ambiguous=False,
        tempo_stability=tempo_stability,
        tempo_cv=tempo_cv,
        note="Beat grid imported from the score file; tempo and meter changes follow the file unless overridden.",
    )

    build = build_score(
        events,
        grid,
        import_settings,
        duration_sec=duration_sec,
        title=title_text,
        pitch_spellings=pitch_spellings if base_settings.key is None else None,
        score_start_q=(primary_starts_q[0] if primary_starts_q else 0.0) if import_settings.pickup_beats else None,
    )
    (out / "note_events.json").write_text(
        json.dumps({
            "schema_version": "1.0.0",
            "validated_scope": "imported_score",
            "kind": "note_events",
            "created_utc": utc_now(),
            "source_file": input_path.name,
            "duration_sec": round(duration_sec, 4),
            "config": None,
            "events": [e.to_dict() for e in events],
            "transcription": {
                "backend": "import",
                "model": f"music21 score import ({ext.lstrip('.').upper()})",
                "model_version": None,
                "runtime_sec": round(time.perf_counter() - t0, 3),
                "device": "cpu",
                "warnings": [],
            },
        }, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    (out / "beat_grid.json").write_text(json.dumps(grid.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
    write_timing_csv(grid, out / "timing.csv")

    native_score_map: dict[str, Any] | None = None
    native_doc: dict[str, Any] | None = None
    native_warnings: list[str] = []
    native_exports: dict[str, Any] | None = None
    can_use_native_doc = (
        ext in {".musicxml", ".xml", ".mxl"}
        and not meter_overridden
        and not tempo_overridden
        and base_settings.key is None
        and not base_settings.key_changes
        and base_settings.pickup_beats is None
    )
    if can_use_native_doc:
        try:
            from .musicxml_doc import musicxml_file_to_text, musicxml_to_score_doc
            from .score_doc import (
                export_score_doc,
                normalize_score_doc,
                validate_score_doc,
            )

            xml_text = musicxml_file_to_text(input_path)
            raw_doc, native_warnings = musicxml_to_score_doc(xml_text, title=title_text)
            # Carry chord symbols inferred by the pipeline into measures that had no
            # explicit <harmony> in the source (respecting overrides and on/off toggle).
            inferred_by_measure: dict[int, list[dict[str, Any]]] = {}
            for cs in build.score_map.get("chord_symbols") or []:
                try:
                    inferred_by_measure.setdefault(int(cs.get("measure")), []).append(cs)
                except Exception:  # noqa: BLE001
                    continue
            overrides = dict(getattr(base_settings, "chord_overrides", None) or {})
            first_part_measures = raw_doc["parts"][0]["measures"]
            for m_idx, m in enumerate(first_part_measures):
                m_num = m_idx + 1
                m_len = float(m.get("length_q") or 4.0)
                if str(m_num) in overrides:
                    sym = str(overrides[str(m_num)]).strip()
                    if sym:
                        m["chords"] = [{"beat": 0.0, "symbol": sym}]
                if not m.get("chords") and import_settings.emit_chord_symbols:
                    for cs in inferred_by_measure.get(m_num, []):
                        beat = max(0.0, min(max(0.0, m_len - 0.05), float(cs.get("offset_q") or 0.0)))
                        sym = str(cs.get("symbol") or "").strip()
                        if sym:
                            m["chords"].append({"beat": beat, "symbol": sym})
            clean_doc = normalize_score_doc(raw_doc)
            validate_score_doc(clean_doc)
            exported = export_score_doc(clean_doc, out)
            native_doc = exported["score_doc"]
            native_score_map = exported["score_map"]
            native_exports = exported["exports"]
        except Exception as exc:  # noqa: BLE001
            # Never fail an import because the richer native mapper could not
            # represent an exotic construct: fall back to the proven event path.
            native_warnings = list(native_warnings) + [
                f"Fell back to standard event import for notation layout ({type(exc).__name__}: {exc})."
            ]
            native_doc = None
            native_score_map = None
            native_exports = None

    if native_doc is not None and native_score_map is not None and native_exports is not None:
        exports = dict(native_exports)
        exports["timing_csv"] = {"ok": (out / "timing.csv").exists()}
    else:
        native_warnings = []
        (out / "score_map.json").write_text(
            json.dumps(build.score_map, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        musicxml_path = out / "score.musicxml"
        write_musicxml(build, musicxml_path)
        exports = {"musicxml": {"ok": True}}
        try:
            write_score_midi(build, out / "score.mid")
            exports["score_midi"] = {"ok": (out / "score.mid").exists()}
        except Exception as exc:  # noqa: BLE001
            exports["score_midi"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        try:
            write_pdf(musicxml_path, out / "score.pdf")
            exports["pdf"] = {"ok": True}
        except Exception as exc:  # noqa: BLE001
            exports["pdf"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    try:
        write_performance_midi(events, out / "performance.mid", bpm=bpm)
        exports["performance_midi"] = {"ok": True}
    except Exception as exc:  # noqa: BLE001
        exports["performance_midi"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    exports["timing_csv"] = {"ok": (out / "timing.csv").exists()}
    runtime = round(time.perf_counter() - t0, 3)
    all_warnings = list(import_warnings) + list(build.warnings)
    if native_warnings:
        # Avoid duplicating fallback note when legacy path is used intentionally
        all_warnings.extend(w for w in native_warnings if w not in all_warnings)
    active_score_map = native_score_map if native_score_map is not None else build.score_map
    artifacts_map: dict[str, Any] = {
        "note_events": "note_events.json",
        "beat_grid": "beat_grid.json",
        "timing_csv": "timing.csv",
        "score_map": "score_map.json",
        "musicxml": "score.musicxml",
        "pdf": "score.pdf" if exports.get("pdf", {}).get("ok") else None,
        "score_midi": "score.mid" if exports.get("score_midi", {}).get("ok") else None,
        "performance_midi": "performance.mid" if exports.get("performance_midi", {}).get("ok") else None,
        "playback_audio": "synth",
    }
    if native_doc is not None:
        artifacts_map["score_doc"] = "score_doc.json"
    report: dict[str, Any] = {
        "kind": "import",
        "engine_version": __version__,
        "created_utc": utc_now(),
        "input_file": input_path.name,
        "import_format": ext.lstrip("."),
        "settings": import_settings.to_dict(),
        "stages": {"importing": runtime},
        "warnings": all_warnings,
        # Kept separately from notation_warnings because later score edits
        # overwrite that field with export warnings; import-time warnings must
        # never disappear silently (graceful degradation / no silent data loss).
        "import_warnings": all_warnings,
        "errors": [],
        "transcription": {
            "backend": "import",
            "model": f"music21 score import ({ext.lstrip('.').upper()})",
            "runtime_sec": runtime,
            "device": "cpu",
        },
        "timing": {
            "bpm": grid.bpm,
            "meter": grid.meter,
            "meter_confidence": grid.meter_confidence,
            "meter_ambiguous": grid.meter_ambiguous,
            "key": grid.key,
            "key_confidence": grid.key_confidence,
            "key_ambiguous": grid.key_ambiguous,
            "tempo_stability": grid.tempo_stability,
            "method": grid.method,
            "hints_used": [],
        },
        "notation": {
            "invariants": active_score_map.get("invariants", build.invariants),
            "removed_events": len(build.removed_events),
            "written_notes": len(active_score_map["written_notes"]),
            "measures": len(active_score_map["measures"]),
            "key_used": import_settings.key or key_name if native_doc is not None else build.score_map["key"],
            "meter_used": active_score_map.get("meter") or build.score_map["meter"],
            "bpm_used": active_score_map.get("bpm") or build.score_map["bpm"],
            "native_musicxml_doc": native_doc is not None,
            "parts": len(native_doc["parts"]) if native_doc is not None else 1,
        },
        "notation_warnings": list(build.warnings) + list(native_warnings),
        "score_engine": (
            {
                "mode": "native_musicxml",
                "parts": len(native_doc["parts"]),
                "measures": len(native_doc["parts"][0]["measures"]),
                "written_notes": len(active_score_map["written_notes"]),
                "slurs": len(native_doc.get("slurs") or []),
                "hairpins": sum(len(m.get("hairpins") or []) for p in native_doc["parts"] for m in p["measures"]),
            }
            if native_doc is not None else {"mode": "event_rebuild"}
        ),
        "exports": {
            k: {"ok": v.get("ok", False), **({"error": v["error"]} if not v.get("ok") else {})}
            for k, v in exports.items()
        },
        "artifacts": artifacts_map,
        "total_runtime_sec": runtime,
        "source_kind": "import",
    }
    (out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"out_dir": str(out), "report": report, "artifacts": report["artifacts"]}
