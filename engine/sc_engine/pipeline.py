"""End-to-end pipeline: media -> note events -> timing -> score -> exports."""

from __future__ import annotations

import json
import platform
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import __version__
from .export import (
    ExportError,
    write_musicxml,
    write_pdf,
    write_performance_midi,
    write_score_midi,
    write_timing_csv,
)
from .media import browser_playable, extract_audio, probe_media
from .notation import ScoreBuildResult, build_score
from .schema import BeatGrid, NoteEvent, ScoreSettings, TranscriptionConfig, event_document, utc_now
from .timing import analyze_timing
from .transcribe import BackendUnavailable, TranscriptionCancelled, transcribe_audio

ProgressCallback = Callable[[str, float, str], None]


class PipelineCancelled(Exception):
    pass


def _check_cancel(cancel_event) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise PipelineCancelled("Job cancelled by user")


def _emit(progress_cb: ProgressCallback | None, stage: str, pct: float, message: str) -> None:
    if progress_cb is not None:
        progress_cb(stage, pct, message)


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def _export_score_bundle(build: ScoreBuildResult, out: Path) -> dict:
    """Write score_map, MusicXML, PDF and score MIDI from a built score."""
    _write_json(out / "score_map.json", build.score_map)
    exports: dict[str, Any] = {}
    musicxml_path = out / "score.musicxml"
    write_musicxml(build, musicxml_path)
    exports["musicxml"] = {"ok": musicxml_path.exists(), "path": str(musicxml_path)}
    try:
        score_mid = out / "score.mid"
        write_score_midi(build, score_mid)
        exports["score_midi"] = {"ok": score_mid.exists(), "path": str(score_mid)}
    except Exception as exc:
        exports["score_midi"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    try:
        pdf_path = out / "score.pdf"
        write_pdf(musicxml_path, pdf_path)
        exports["pdf"] = {"ok": True, "path": str(pdf_path)}
    except Exception as exc:
        exports["pdf"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    return exports


def run_pipeline(
    input_path: str | Path,
    out_dir: str | Path,
    *,
    config: TranscriptionConfig | None = None,
    settings: ScoreSettings | None = None,
    progress_cb: ProgressCallback | None = None,
    cancel_event=None,
    title: str | None = None,
    transcribe_fn: Callable[[Path, TranscriptionConfig], Any] | None = None,
    timing_fn: Callable[..., BeatGrid] | None = None,
) -> dict[str, Any]:
    """Run the full pipeline on one media file and write versioned artifacts.

    ``transcribe_fn`` and ``timing_fn`` default to the desktop backends
    (TensorFlow Basic Pitch / SwiftF0 and librosa timing). The hosted web app
    passes its ONNX and NumPy ports so the same stages, notation and exports
    run there; every other step is shared."""
    config = config or TranscriptionConfig()
    settings = settings or ScoreSettings()
    transcribe = transcribe_fn or transcribe_audio
    analyze = timing_fn or analyze_timing
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    input_path = Path(input_path)
    stage_times: dict[str, float] = {}
    report: dict[str, Any] = {
        "engine_version": __version__,
        "created_utc": utc_now(),
        "python": platform.python_version(),
        "input_file": input_path.name,
        "config": config.to_dict(),
        "settings": settings.to_dict(),
        "stages": {},
        "warnings": [],
        "errors": [],
    }

    def stage(name: str, fn, initial_message: str | None = None):
        _check_cancel(cancel_event)
        t0 = time.perf_counter()
        _emit(progress_cb, name, 0.0, initial_message or f"Stage: {name}")
        result = fn()
        stage_times[name] = round(time.perf_counter() - t0, 3)
        return result

    try:
        _emit(progress_cb, "extracting", 0.02, "Validating media and extracting audio")
        media_info = stage("extracting", lambda: probe_media(input_path))
        analysis_wav = out / "analysis.wav"
        if not analysis_wav.exists():
            stage("extracting", lambda: extract_audio(input_path, analysis_wav, sample_rate=22050, channels=1))
        _write_json(out / "media_info.json", media_info.to_dict())
        report["stages"]["extracting"] = stage_times.get("extracting", 0.0)
        _emit(progress_cb, "extracting", 0.99, "Audio extracted")
        _check_cancel(cancel_event)

        _emit(progress_cb, "transcribing", 0.02, "Running note detection")
        try:
            from .acoustics import analyze_acoustic_profile

            acoustic_profile = analyze_acoustic_profile(analysis_wav)
        except Exception:
            acoustic_profile = None
        if acoustic_profile:
            _write_json(out / "acoustic_profile.json", acoustic_profile)
            report["acoustic"] = acoustic_profile
            report["warnings"].extend(acoustic_profile.get("warnings") or [])

        if transcribe_fn is None:
            def _on_transcribe_progress(frac: float, msg: str) -> None:
                _emit(progress_cb, "transcribing", max(0.03, min(0.99, float(frac))), msg)

            def _run_transcribe():
                try:
                    return transcribe_audio(
                        analysis_wav,
                        config,
                        progress_cb=_on_transcribe_progress,
                        cancel_event=cancel_event,
                    )
                except TranscriptionCancelled as exc:
                    raise PipelineCancelled(str(exc)) from exc

            transcription = stage("transcribing", _run_transcribe, initial_message="Loading note detection model…")
        else:
            transcription = stage("transcribing", lambda: transcribe(analysis_wav, config), initial_message="Running note detection…")
        events = transcription.events
        doc = event_document(events, duration_sec=media_info.duration_sec, config=config, source_file=input_path.name)
        doc["transcription"] = {
            "backend": transcription.backend,
            "model": transcription.model,
            "model_version": transcription.model_version,
            "runtime_sec": transcription.runtime_sec,
            "device": transcription.device,
            "tuning_cents": transcription.tuning_cents,
            "refined_offset_count": len(transcription.original_offsets),
            "recovered_octaves": transcription.recovered_octaves,
            "pedal_event_count": len(transcription.pedal_events),
        }
        doc["original_offsets"] = transcription.original_offsets
        doc["pedal_events"] = transcription.pedal_events
        _write_json(out / "note_events.json", doc)
        if transcription.pedal_events:
            _write_json(out / "pedal_events.json", {"pedal_events": transcription.pedal_events})
        if transcription.f0_contour:
            _write_json(out / "f0_contour.json", transcription.f0_contour)
        perf_mid = out / "performance.mid"
        write_performance_midi(events, perf_mid, bpm=120.0, pedal_events=transcription.pedal_events or None)
        report["stages"]["transcribing"] = stage_times.get("transcribing", 0.0)
        report["transcription"] = doc["transcription"]
        report["transcription_warnings"] = list(transcription.warnings)
        report["warnings"].extend(transcription.warnings)
        _emit(progress_cb, "transcribing", 0.99, f"Detected {len(events)} note events")
        _check_cancel(cancel_event)

        _emit(progress_cb, "timing", 0.05, "Estimating tempo, beats, meter and key")
        grid = stage(
            "timing",
            lambda: analyze(
                analysis_wav,
                duration_sec=media_info.duration_sec,
                meter_hint=settings.time_signature,
                key_hint=settings.key,
                events=events,
            ),
        )
        _write_json(out / "beat_grid.json", grid.to_dict())
        write_timing_csv(grid, out / "timing.csv")
        report["stages"]["timing"] = stage_times.get("timing", 0.0)
        report["timing"] = {
            "bpm": grid.bpm,
            "meter": grid.meter,
            "meter_confidence": grid.meter_confidence,
            "meter_ambiguous": grid.meter_ambiguous,
            "meter_grouping": grid.meter_grouping,
            "meter_candidates": grid.meter_candidates,
            "key": grid.key,
            "key_confidence": grid.key_confidence,
            "key_ambiguous": grid.key_ambiguous,
            "key_candidates": grid.key_candidates,
            "tempo_stability": grid.tempo_stability,
            "method": grid.method,
            "hints_used": [
                name for name, value in (("meter", settings.time_signature), ("key", settings.key)) if value
            ],
        }
        _emit(progress_cb, "timing", 0.99, "Timing analysis complete")
        _check_cancel(cancel_event)

        _emit(progress_cb, "engraving", 0.05, "Quantizing and engraving the score")
        build = stage(
            "engraving",
            lambda: build_score(events, grid, settings, duration_sec=media_info.duration_sec, title=title or input_path.stem),
        )
        report["stages"]["engraving"] = stage_times.get("engraving", 0.0)
        report["notation"] = {
            "invariants": build.invariants,
            "removed_events": len(build.removed_events),
            "written_notes": len(build.score_map["written_notes"]),
            "measures": len(build.score_map["measures"]),
            "key_used": build.score_map["key"],
            "meter_used": build.score_map["meter"],
            "bpm_used": build.score_map["bpm"],
        }
        report["notation_warnings"] = list(build.warnings)
        report["warnings"].extend(build.warnings)
        _emit(progress_cb, "engraving", 0.99, "Score engraved")
        _check_cancel(cancel_event)

        _emit(progress_cb, "exporting", 0.1, "Writing MusicXML, PDF and MIDI")
        exports = stage("exporting", lambda: _export_score_bundle(build, out))
        report["stages"]["exporting"] = stage_times.get("exporting", 0.0)
        if not exports.get("pdf", {}).get("ok"):
            report["warnings"].append("PDF export failed: " + str(exports.get("pdf", {}).get("error")))
        report["exports"] = {
            k: {"ok": v.get("ok", False), **({"error": v["error"]} if not v.get("ok") else {})}
            for k, v in {
                **exports,
                "performance_midi": {"ok": perf_mid.exists()},
                "timing_csv": {"ok": (out / "timing.csv").exists()},
            }.items()
        }
        report["artifacts"] = {
            "note_events": "note_events.json",
            "beat_grid": "beat_grid.json",
            "timing_csv": "timing.csv",
            "score_map": "score_map.json",
            "musicxml": "score.musicxml",
            "pdf": "score.pdf" if exports.get("pdf", {}).get("ok") else None,
            "score_midi": "score.mid" if exports.get("score_midi", {}).get("ok") else None,
            "performance_midi": "performance.mid",
            "analysis_wav": "analysis.wav",
            "playback_audio": "analysis.wav" if not browser_playable(input_path) else "original",
            **({"acoustic_profile": "acoustic_profile.json"} if acoustic_profile else {}),
            **({"pedal_events": "pedal_events.json"} if transcription.pedal_events else {}),
            **({"f0_contour": "f0_contour.json"} if transcription.f0_contour else {}),
        }
        report["timings_sec"] = stage_times
        report["total_runtime_sec"] = round(sum(stage_times.values()), 3)
        _write_json(out / "report.json", report)
        _emit(progress_cb, "done", 1.0, "Done")
        return {"out_dir": str(out), "report": report, "artifacts": report["artifacts"]}
    except PipelineCancelled:
        report["errors"].append("cancelled")
        _write_json(out / "report.json", report)
        raise
    except (BackendUnavailable, ExportError) as exc:
        report["errors"].append(f"{type(exc).__name__}: {exc}")
        _write_json(out / "report.json", report)
        raise
    except Exception as exc:
        report["errors"].append(f"{type(exc).__name__}: {exc}")
        report["traceback"] = traceback.format_exc(limit=6)
        _write_json(out / "report.json", report)
        raise


def reengrave_score(
    events: list[NoteEvent],
    grid: BeatGrid,
    settings: ScoreSettings,
    out_dir: str | Path,
    *,
    duration_sec: float | None = None,
    title: str | None = None,
) -> dict[str, Any]:
    """Rebuild notation only (no note detection, no timing analysis)."""
    out = Path(out_dir)
    build = build_score(events, grid, settings, duration_sec=duration_sec, title=title)
    exports = _export_score_bundle(build, out)
    return {
        "score_map": build.score_map,
        "exports": exports,
        "warnings": build.warnings,
        "invariants": build.invariants,
        "removed_events": build.removed_events,
    }
