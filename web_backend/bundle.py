"""Shared score bundle assembly for the stateless Vercel compute endpoints."""

from __future__ import annotations

import base64
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sc_engine import __version__ as ENGINE_VERSION
from sc_engine.engraving import engraving_style_from_doc, preflight_score_doc
from sc_engine.export import write_performance_midi, write_timing_csv
from sc_engine.schema import BeatGrid, NoteEvent, ScoreSettings, utc_now
from sc_engine.score_doc import (
    build_timeline,
    events_from_doc,
    normalize_score_doc,
    score_map_from_doc,
    validate_score_doc,
    write_score_doc_midi,
)
from sc_engine.score_xml import doc_to_musicxml
from sc_engine.theory_check import check_score_theory


def _count_written_notes(doc: dict[str, Any]) -> int:
    total = 0
    for part in doc.get("parts", []):
        for measure in part.get("measures", []):
            for voice in measure.get("voices", []):
                for note in voice.get("notes", []):
                    if not note.get("rest"):
                        total += 1
    return total


def structured_warnings(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Structured, measure-indexed warnings for the editable score (same as the local JobManager)."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    measure_re = re.compile(r"measure\s*#?\s*(\d+)", re.IGNORECASE)
    for key, kind in (("import_warnings", "import"), ("notation_warnings", "notation"), ("warnings", "report")):
        for item in report.get(key) or []:
            message = str(item.get("message")) if isinstance(item, dict) else str(item)
            if not message or message in seen:
                continue
            seen.add(message)
            match = measure_re.search(message)
            out.append({
                "message": message,
                "measure": int(match.group(1)) if match else None,
                "kind": kind,
            })
    return out


# Backwards-compatible private alias.
_structured_warnings = structured_warnings


def _beat_grid_from_timeline(clean: dict[str, Any], timeline: dict[str, Any]) -> BeatGrid:
    beats: list[float] = []
    downbeats: list[float] = []
    for entry in timeline["measures"]:
        bpm = float(entry.get("start_bpm") or clean["tempo"])
        step = 60.0 / bpm
        beat_q = 0.0
        while beat_q < float(entry["length_q"]) - 1e-6:
            moment = round(entry["start_sec"] + beat_q * step, 5)
            beats.append(moment)
            if abs(beat_q) <= 1e-6:
                downbeats.append(moment)
            beat_q += 1.0
    has_changes = any(m.get("tempo_changes") for m in clean["parts"][0]["measures"])
    return BeatGrid(
        method="score_doc",
        bpm=float(clean["tempo"]),
        beats=beats,
        downbeats=downbeats,
        meter=str(clean["time_signature"]),
        meter_confidence=1.0,
        meter_ambiguous=False,
        key=str(clean["key"]),
        key_confidence=1.0,
        key_ambiguous=False,
        tempo_stability="variable" if has_changes else "steady",
    )


def _b64_midi_score(doc: dict[str, Any]) -> tuple[str | None, str | None]:
    try:
        with tempfile.TemporaryDirectory(prefix="mne-score-mid-", ignore_cleanup_errors=True) as td:
            p = Path(td) / "score.mid"
            write_score_doc_midi(doc, p)
            return base64.b64encode(p.read_bytes()).decode("ascii"), None
    except Exception as exc:  # noqa: BLE001
        return None, f"{type(exc).__name__}: {exc}"


def _b64_performance_midi(events: list[NoteEvent], bpm: float, pedal_events: list[dict[str, Any]] | None) -> tuple[str | None, str | None]:
    try:
        with tempfile.TemporaryDirectory(prefix="mne-perf-mid-", ignore_cleanup_errors=True) as td:
            p = Path(td) / "performance.mid"
            write_performance_midi(events, p, bpm=bpm or 120.0, pedal_events=pedal_events or None)
            return base64.b64encode(p.read_bytes()).decode("ascii"), None
    except Exception as exc:  # noqa: BLE001
        return None, f"{type(exc).__name__}: {exc}"


def _b64_timing_csv(grid: BeatGrid) -> str | None:
    try:
        with tempfile.TemporaryDirectory(prefix="mne-timing-csv-", ignore_cleanup_errors=True) as td:
            p = Path(td) / "timing.csv"
            write_timing_csv(grid, p)
            return p.read_text(encoding="utf-8")
    except Exception:
        return None


def assemble_bundle(
    doc: dict[str, Any],
    *,
    source_kind: str = "detected",
    previous_map: dict[str, Any] | None = None,
    previous_report: dict[str, Any] | None = None,
    settings_dict: dict[str, Any] | None = None,
    events_doc: dict[str, Any] | None = None,
    events: list[NoteEvent] | None = None,
    beat_grid: BeatGrid | None = None,
    pedal_events: list[dict[str, Any]] | None = None,
    title: str | None = None,
    filename: str | None = None,
    template_id: str | None = None,
    import_warnings: list[str] | None = None,
    extra_warnings: list[str] | None = None,
    performance_midi_bpm: float | None = None,
    files: dict[str, str | None] | None = None,
) -> dict[str, Any]:
    """Assemble the score bundle for a document.

    ``performance_midi_bpm`` sets the tempo of a transcription's Performance MIDI;
    the local pipeline writes it at a fixed 120 BPM (the default keeps the score
    tempo, which is what an edited import uses).

    ``files`` holds the artifacts the desktop pipeline or importer just wrote
    (``musicxml`` text, ``score_midi_b64``, ``performance_midi_b64``,
    ``timing_csv``). When given they are returned untouched, so the hosted sheet
    and downloads are the desktop's own files rather than a re-serialization
    from the document; the bundle then reports ``musicxml_source: "pipeline"``."""
    files = files or {}
    clean = normalize_score_doc(doc)
    validate_score_doc(clean)

    xml_text = files.get("musicxml") or doc_to_musicxml(clean)
    score_map = score_map_from_doc(clean, previous_map)
    timeline = build_timeline(clean)
    style = engraving_style_from_doc(clean)
    preflight = preflight_score_doc(clean, style)
    theory = check_score_theory(clean)

    grid = beat_grid or _beat_grid_from_timeline(clean, timeline)
    timing_csv = files["timing_csv"] if files.get("timing_csv") is not None else _b64_timing_csv(grid)
    if files.get("score_midi_b64") is not None:
        score_mid_b64, score_mid_err = files["score_midi_b64"], None
    else:
        score_mid_b64, score_mid_err = _b64_midi_score(clean)

    if events is None and events_doc and isinstance(events_doc.get("events"), list):
        parsed_events: list[NoteEvent] = []
        for item in events_doc["events"]:
            try:
                parsed_events.append(NoteEvent.from_dict(item))
            except Exception:
                continue
        events = parsed_events

    source_tag = "template" if source_kind == "template" else ("import" if source_kind == "import" else "detected")
    if events_doc is None:
        ev_list = events_from_doc(clean, source=source_tag) if source_kind != "detected" else (
            [e.to_dict() for e in (events or [])] or events_from_doc(clean, source="template")
        )
        events_doc = {
            "schema_version": "1.0.0",
            "validated_scope": "solo_piano",
            "kind": "note_events",
            "created_utc": utc_now(),
            "source_file": filename,
            "duration_sec": timeline["duration_sec"],
            "config": None,
            "events": ev_list,
        }

    perf_mid_b64: str | None = None
    perf_err: str | None = None
    has_perf_source = source_kind == "detected" or bool(events)
    if files.get("performance_midi_b64") is not None:
        perf_mid_b64, perf_err = files["performance_midi_b64"], None
    elif source_kind == "import" and events_doc.get("events"):
        # Imports synthesize performance MIDI from written notes unless uploaded MIDI.
        perf_events = events_from_doc(clean, source="import")
        ev_objs = [NoteEvent.from_dict(d) for d in perf_events]
        perf_mid_b64, perf_err = _b64_performance_midi(ev_objs, float(clean["tempo"]), None)
    elif has_perf_source and events:
        perf_bpm = float(performance_midi_bpm) if performance_midi_bpm is not None else float(clean["tempo"])
        perf_mid_b64, perf_err = _b64_performance_midi(events, perf_bpm, pedal_events)
    elif previous_report and (previous_report.get("exports") or {}).get("performance_midi", {}).get("ok"):
        # Caller may preserve an existing performance MIDI blob; signal ok.
        perf_mid_b64 = "__KEEP_PREVIOUS__"

    exports_map: dict[str, dict[str, Any]] = {
        "musicxml": {"ok": True},
        # PDF is rendered on demand by /api/compute/pdf when the user downloads it.
        "pdf": {"ok": True},
        "score_midi": {"ok": bool(score_mid_b64), **({"error": score_mid_err} if score_mid_err else {})},
        "performance_midi": {
            "ok": perf_mid_b64 == "__KEEP_PREVIOUS__" or bool(perf_mid_b64),
            **({"error": perf_err} if (perf_err and perf_mid_b64 != "__KEEP_PREVIOUS__") else {}),
        },
        "timing_csv": {"ok": timing_csv is not None},
    }

    artifacts_map: dict[str, Any] = {
        "score_doc": "score_doc.json",
        "musicxml": "score.musicxml",
        "score_map": "score_map.json",
        "note_events": "note_events.json",
        "beat_grid": "beat_grid.json",
        "pdf": "score.pdf" if exports_map["pdf"]["ok"] else None,
        "score_midi": "score.mid" if exports_map["score_midi"]["ok"] else None,
        "performance_midi": "performance.mid" if exports_map["performance_midi"]["ok"] else None,
        "timing_csv": "timing.csv" if timing_csv is not None else None,
    }

    settings_out = dict(settings_dict or {})
    settings_out.update({
        "title": clean.get("title"),
        "key": clean.get("key"),
        "time_signature": clean.get("time_signature"),
        "tempo_bpm": clean.get("tempo"),
    })

    written = _count_written_notes(clean)
    notation_warnings: list[str] = list(extra_warnings or [])
    if not exports_map["score_midi"]["ok"]:
        notation_warnings.append("Score MIDI export failed: " + str(score_mid_err))

    prev_report = previous_report or {}
    report: dict[str, Any] = {
        "kind": source_kind if source_kind in ("import", "template") else prev_report.get("kind", "pipeline"),
        "engine_version": ENGINE_VERSION,
        "created_utc": prev_report.get("created_utc") or utc_now(),
        "updated_utc": utc_now(),
        "title": clean.get("title"),
        "input_file": filename or prev_report.get("input_file") or f"{clean.get('title')}.score",
        "config": prev_report.get("config"),
        "settings": settings_out,
        "stages": prev_report.get("stages") or {},
        "warnings": list(prev_report.get("transcription_warnings") or []) + notation_warnings,
        "transcription": prev_report.get("transcription"),
        "transcription_warnings": list(prev_report.get("transcription_warnings") or []),
        "notation": {
            "invariants": score_map["invariants"],
            "removed_events": len(score_map.get("removed_events") or []),
            "written_notes": written,
            "measures": len(clean["parts"][0]["measures"]),
            "key_used": clean.get("key"),
            "meter_used": clean.get("time_signature"),
            "bpm_used": clean.get("tempo"),
            "parts": len(clean["parts"]),
        },
        "notation_warnings": notation_warnings,
        "score_engine": {
            "schema_version": clean.get("schema_version"),
            "parts": len(clean["parts"]),
            "measures": len(clean["parts"][0]["measures"]),
            "written_notes": written,
            "duration_sec": timeline["duration_sec"],
            "edited_utc": utc_now(),
        },
        "exports": exports_map,
        "artifacts": artifacts_map,
        "total_runtime_sec": prev_report.get("total_runtime_sec", 0.0),
    }
    if template_id:
        report["template_id"] = template_id
    if import_warnings:
        report["import_warnings"] = list(import_warnings)
        report["warnings"] = list(report["warnings"]) + list(import_warnings)
    if timing_csv is not None:
        # Reuse pre-existing timing CSV for score_doc edits only when beat grid unchanged.
        pass

    # Merge timing analysis summary into report for SettingsPanel/Details view.
    if grid is not None:
        report["timing"] = {
            "bpm": grid.bpm,
            "meter": grid.meter,
            "meter_confidence": grid.meter_confidence,
            "meter_ambiguous": grid.meter_ambiguous,
            "key": grid.key,
            "key_confidence": grid.key_confidence,
            "key_ambiguous": grid.key_ambiguous,
            "tempo_stability": grid.tempo_stability,
            "method": grid.method,
        }

    score_warnings = _structured_warnings(report)
    return {
        "score_doc": clean,
        "score_map": score_map,
        "timeline": timeline,
        "engraving_style": style,
        "preflight": preflight,
        "warnings": [w["message"] for w in score_warnings],
        "score_warnings": score_warnings,
        "theory": theory,
        "invariants": score_map["invariants"],
        "musicxml": xml_text,
        "exports": exports_map,
        "settings": settings_out,
        "report": report,
        "events_doc": events_doc,
        "beat_grid": grid.to_dict(),
        "timing_csv": timing_csv,
        "score_midi_b64": score_mid_b64,
        "performance_midi_b64": perf_mid_b64,
        # "pipeline" when the MusicXML is the desktop's own file (see ``files``).
        "musicxml_source": "pipeline" if files.get("musicxml") else "doc",
    }
