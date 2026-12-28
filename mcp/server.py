#!/usr/bin/env python3
"""MCP (Model Context Protocol) server for music-notation-extractor.

Any MCP-capable IDE or assistant (WorkBuddy, Claude Desktop, Cursor, VS Code,
Windsurf, Qoder, ZCode…) can drive the notation engine over stdio without
opening the GUI or starting the local HTTP backend:

    "command": "D:/.../AiMusicNotationDetection/.venv/Scripts/python.exe",
    "args": ["D:/.../AiMusicNotationDetection/mcp/server.py"]

The transport is newline-delimited JSON-RPC 2.0 on stdin/stdout (MCP stdio
convention). Nothing except protocol messages is written to stdout; diagnostics
and engine progress output go to stderr. Everything runs locally and offline —
audio, scores and generated artifacts never leave the machine.

Usage:
    python mcp/server.py                # stdio MCP server (default)
    python mcp/server.py --tools        # print tool definitions as JSON
    python mcp/server.py --version      # print server version
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import tempfile
import traceback
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent
for candidate in (str(ROOT), str(ROOT / "engine")):
    if candidate not in sys.path:
        sys.path.insert(0, candidate)

# Import lazily-loaded engine modules with stdout redirected to stderr so third-party
# imports can never corrupt the JSON-RPC stream.
with contextlib.redirect_stdout(sys.stderr):
    from sc_engine import __version__ as ENGINE_VERSION
    from sc_engine.acoustics import analyze_acoustic_profile
    from sc_engine.engraving import engraving_style_from_doc, list_engraving_presets
    from sc_engine.export import write_pdf
    from sc_engine.harmony import analyze_harmony
    from sc_engine.importing import import_score_file
    from sc_engine.media import extract_audio
    from sc_engine.pipeline import run_pipeline
    from sc_engine.sargam import build_sargam, sargam_options, sargam_to_text
    from sc_engine.schema import SUPPORTED_KEYS, SUPPORTED_METERS, ScoreSettings, TranscriptionConfig
    from sc_engine.score_doc import normalize_score_doc, validate_score_doc, validate_score_doc_strict
    from sc_engine.score_ops import apply_ops, list_templates, template_doc
    from sc_engine.score_xml import doc_to_musicxml
    from sc_engine.theory_check import autofix_score_theory, check_score_theory
    from sc_engine.transcribe import backend_status

SERVER_NAME = "music-notation-extractor"
SERVER_VERSION = ENGINE_VERSION
PROTOCOL_VERSION = "2024-11-05"
SUPPORTED_PROTOCOL_VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18")

AUDIO_EXTENSIONS = {
    ".wav", ".mp3", ".flac", ".m4a", ".ogg", ".aac", ".opus", ".aiff", ".aif",
    ".mp4", ".mov", ".mkv", ".webm", ".avi",
}
SCORE_EXTENSIONS = {".mid", ".midi", ".musicxml", ".xml", ".mxl"}


class ToolError(RuntimeError):
    """User-facing tool failure, surfaced as an MCP isError text result."""


def _log(message: str) -> None:
    print(f"[{SERVER_NAME}-mcp] {message}", file=sys.stderr, flush=True)


def _default_output_dir() -> Path:
    raw = os.getenv("MNE_MCP_OUTPUT_DIR")
    path = Path(raw).expanduser().resolve() if raw else (ROOT / "data" / "mcp").resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _resolve_path(raw: Any, *, label: str = "path", must_exist: bool = True) -> Path:
    if not isinstance(raw, str) or not raw.strip():
        raise ToolError(f"'{label}' must be a non-empty file path string.")
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = (Path.cwd() / path).resolve()
    else:
        path = path.resolve()
    if must_exist:
        if not path.is_file():
            raise ToolError(f"{label} does not exist or is not a file: {path}")
        if path.stat().st_size == 0:
            raise ToolError(f"{label} is empty: {path}")
    return path


def _resolve_output_path(raw: Any, default_name: str, *, suffix: str | None = None) -> Path:
    if raw in (None, ""):
        target = _default_output_dir() / default_name
    else:
        target = _resolve_path(raw, label="output_path", must_exist=False)
        if target.is_dir():
            target = target / default_name
    if suffix and target.suffix.lower() != suffix:
        target = target.with_suffix(suffix)
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def _safe_stem(name: str) -> str:
    stem = Path(name).stem or "score"
    cleaned = "".join(ch if (ch.isalnum() or ch in " ._-") else "_" for ch in stem).strip(" .")
    return cleaned[:100] or "score"


def _load_json_source(args: dict[str, Any]) -> dict[str, Any]:
    """Accept an inline score_doc / score_map object, a JSON string, or a file path."""
    for key in ("score_doc", "score_map", "doc"):
        if key in args and args[key] is not None:
            value = args[key]
            break
    else:
        path = args.get("score_doc_path") or args.get("score_map_path") or args.get("doc_path")
        if not path:
            raise ToolError("Provide 'score_doc' (object, JSON string or file path) or 'score_doc_path'.")
        resolved = _resolve_path(path, label="score_doc_path")
        try:
            value = resolved.read_text(encoding="utf-8")
        except OSError as exc:
            raise ToolError(f"Could not read score document: {exc}") from exc

    if isinstance(value, str):
        stripped = value.strip()
        # A bare path passed as the inline argument is also accepted.
        if not stripped.startswith("{") and not stripped.startswith("["):
            resolved = _resolve_path(stripped, label="score document path")
            try:
                value = json.loads(resolved.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ToolError(f"Could not load score document at {resolved}: {exc}") from exc
        else:
            try:
                value = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise ToolError(f"Invalid score document JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ToolError("Score document must be a JSON object.")
    # Allow a saved full job/score bundle containing a nested score_doc.
    if "score_doc" in value and isinstance(value["score_doc"], dict) and "parts" not in value:
        value = value["score_doc"]
    return value


def _load_score_doc(args: dict[str, Any], *, strict: bool = True) -> dict[str, Any]:
    doc = _load_json_source(args)
    try:
        clean = normalize_score_doc(doc)
        if strict:
            validate_score_doc_strict(doc)
        validate_score_doc(clean)
        return clean
    except Exception as exc:
        raise ToolError(f"Invalid score document: {exc}") from exc


def _text_payload(data: Any) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=2, default=str)}]}


def _plain_text(text: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}]}


def _error_payload(message: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": message}], "isError": True}


def _artifact_summary(path: Path) -> dict[str, Any]:
    return {"path": str(path), "bytes": path.stat().st_size if path.is_file() else None}


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------


def tool_get_status(_args: dict[str, Any]) -> dict[str, Any]:
    return {
        "service": SERVER_NAME,
        "version": SERVER_VERSION,
        "protocol_version": PROTOCOL_VERSION,
        "engine_version": ENGINE_VERSION,
        "transport": "stdio",
        "privacy": "100% local and offline; no audio, scores or telemetry leave this machine",
        "output_dir": str(_default_output_dir()),
        "backends": backend_status(),
        "supported_modes": ["solo_piano", "indian_melody", "other_unvalidated"],
        "supported_keys": list(SUPPORTED_KEYS),
        "supported_meters": list(SUPPORTED_METERS),
        "audio_extensions": sorted(AUDIO_EXTENSIONS),
        "score_extensions": sorted(SCORE_EXTENSIONS),
        "sargam": sargam_options(),
    }


def tool_list_templates(_args: dict[str, Any]) -> dict[str, Any]:
    summary = [
        {
            key: t.get(key)
            for key in ("id", "name", "category", "description", "key", "time_signature", "tempo")
            if key in t
        }
        for t in list_templates()
    ]
    return {
        "templates": summary,
        "engraving_presets": list_engraving_presets(),
    }


def tool_create_template_score(args: dict[str, Any]) -> dict[str, Any]:
    template_id = str(args.get("template_id") or "blank_piano")
    try:
        doc = template_doc(
            template_id,
            title=str(args["title"]).strip() if args.get("title") else None,
            key=str(args["key"]) if args.get("key") else None,
            meter=str(args["meter"]) if args.get("meter") else None,
            tempo=float(args["tempo"]) if args.get("tempo") not in (None, "") else None,
            measures=int(args["measures"]) if args.get("measures") not in (None, "") else None,
        )
    except (KeyError, ValueError, TypeError) as exc:
        raise ToolError(str(exc)) from exc
    out: dict[str, Any] = {"score_doc": doc}
    if args.get("output_path"):
        path = _resolve_output_path(args["output_path"], f"{_safe_stem(doc.get('title') or template_id)}.json", suffix=".json")
        path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
        out["saved"] = _artifact_summary(path)
    return out


def _transcription_config(args: dict[str, Any]) -> TranscriptionConfig:
    try:
        return TranscriptionConfig(
            backend=str(args.get("backend") or "basic_pitch"),
            mode=str(args.get("mode") or "solo_piano"),
            onset_threshold=float(args.get("onset_threshold", 0.6)),
            frame_threshold=float(args.get("frame_threshold", 0.75)),
            minimum_note_ms=float(args.get("min_note_ms", 58.0)),
            refine_offsets=bool(args.get("refine_offsets", True)),
        )
    except Exception as exc:
        raise ToolError(f"Invalid transcription settings: {exc}") from exc


def _score_settings(args: dict[str, Any]) -> ScoreSettings:
    try:
        return ScoreSettings.from_dict({
            "time_signature": args.get("time_signature") or args.get("meter") or None,
            "key": args.get("key") or None,
            "tempo_bpm": float(args["tempo_bpm"]) if args.get("tempo_bpm") not in (None, "") else None,
            "grid": int(args.get("grid", 16)),
            "triplets": bool(args.get("triplets", False)),
            "min_confidence": float(args.get("min_confidence", 0.35)),
        })
    except Exception as exc:
        raise ToolError(f"Invalid score settings: {exc}") from exc


def _ensure_score_doc(out_dir: Path, *, source_kind: str, title: str | None) -> None:
    """Expose an editable score_doc.json for jobs whose score_map is the source of truth."""
    score_map_path = out_dir / "score_map.json"
    if not score_map_path.is_file() or (out_dir / "score_doc.json").is_file():
        return
    try:
        from web_backend.notation_web import doc_from_quantized_score_map

        score_map = json.loads(score_map_path.read_text(encoding="utf-8"))
        doc = doc_from_quantized_score_map(score_map, source_kind=source_kind, title=title)
        (out_dir / "score_doc.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:
        _log(f"could not derive score_doc.json: {exc}")


def tool_transcribe_audio(args: dict[str, Any]) -> dict[str, Any]:
    src = _resolve_path(args.get("input_path"), label="input_path")
    if src.suffix.lower() not in AUDIO_EXTENSIONS:
        raise ToolError(f"Unsupported audio/video extension '{src.suffix}'. Supported: {', '.join(sorted(AUDIO_EXTENSIONS))}")
    stem = _safe_stem(args.get("title") or src.name)
    out_dir = _resolve_output_path(args.get("output_dir"), stem)
    cfg = _transcription_config(args)
    settings = _score_settings(args)
    try:
        res = run_pipeline(
            src,
            out_dir,
            config=cfg,
            settings=settings,
            title=str(args["title"]).strip() if args.get("title") else None,
        )
    except Exception as exc:
        raise ToolError(f"Transcription failed: {type(exc).__name__}: {exc}") from exc

    _ensure_score_doc(out_dir, source_kind="detected", title=str(args["title"]).strip() if args.get("title") else None)

    artifacts: dict[str, Any] = {}
    for name in ("score_doc.json", "score.musicxml", "score.mid", "performance.mid",
                 "timing.csv", "note_events.json", "beat_grid.json", "score_map.json",
                 "report.json", "score.pdf", "acoustic_profile.json"):
        candidate = out_dir / name
        if candidate.is_file():
            artifacts[name] = _artifact_summary(candidate)

    events_doc = artifacts.get("note_events.json")
    note_count = None
    if events_doc:
        try:
            note_count = len(json.loads(Path(events_doc["path"]).read_text(encoding="utf-8")).get("events", []))
        except Exception:
            note_count = None
    report = res.get("report") if isinstance(res, dict) else None
    return {
        "input": str(src),
        "output_dir": str(out_dir),
        "note_count": note_count,
        "artifacts": artifacts,
        "warnings": (report or {}).get("warnings") or [],
        "timing": (report or {}).get("timing"),
        "total_runtime_sec": (report or {}).get("total_runtime_sec"),
    }


def tool_import_score(args: dict[str, Any]) -> dict[str, Any]:
    src = _resolve_path(args.get("input_path"), label="input_path")
    if src.suffix.lower() not in SCORE_EXTENSIONS:
        raise ToolError(f"Unsupported score extension '{src.suffix}'. Supported: {', '.join(sorted(SCORE_EXTENSIONS))}")
    stem = _safe_stem(args.get("title") or src.name)
    out_dir = _resolve_output_path(args.get("output_dir"), stem)
    settings = _score_settings(args)
    try:
        res = import_score_file(
            src,
            out_dir,
            settings=settings,
            title=str(args["title"]).strip() if args.get("title") else None,
        )
    except Exception as exc:
        raise ToolError(f"Score import failed: {type(exc).__name__}: {exc}") from exc
    _ensure_score_doc(out_dir, source_kind="import", title=str(args["title"]).strip() if args.get("title") else None)
    artifacts = {
        name: _artifact_summary(out_dir / name)
        for name in ("score_doc.json", "score.musicxml", "note_events.json", "report.json")
        if (out_dir / name).is_file()
    }
    return {
        "input": str(src),
        "output_dir": str(out_dir),
        "artifacts": artifacts,
        "warnings": (res.get("report") or {}).get("warnings") or [],
    }


def tool_check_theory(args: dict[str, Any]) -> dict[str, Any]:
    doc = _load_score_doc(args)
    codes = args.get("codes")
    categories = args.get("categories")
    for label, value in (("codes", codes), ("categories", categories)):
        if value is not None and (not isinstance(value, list) or any(not isinstance(v, str) for v in value)):
            raise ToolError(f"'{label}' must be a list of strings.")
    try:
        report = check_score_theory(
            doc,
            codes=codes,
            categories=categories,
            include_advisory=bool(args.get("include_advisory", True)),
        )
    except Exception as exc:
        raise ToolError(f"Theory check failed: {exc}") from exc
    max_findings = int(args.get("max_findings", 100))
    findings = report.get("findings") or []
    if max_findings >= 0 and len(findings) > max_findings:
        report = dict(report)
        report["findings"] = findings[:max_findings]
        report["findings_truncated"] = len(findings) - max_findings
    return report


def tool_autofix_theory(args: dict[str, Any]) -> dict[str, Any]:
    doc = _load_score_doc(args)
    try:
        res = autofix_score_theory(
            doc,
            codes=args.get("codes"),
            categories=args.get("categories"),
            max_passes=int(args.get("max_passes", 3)),
        )
    except Exception as exc:
        raise ToolError(f"Theory auto-fix failed: {exc}") from exc
    out: dict[str, Any] = {
        "changed": bool(res.get("changed")),
        "contract_valid": bool(res.get("contract_valid")),
        "contract_error": res.get("contract_error"),
        "changes": res.get("changes") or [],
        "report": res.get("report"),
    }
    fixed = res.get("score_doc") if res.get("contract_valid") else None
    if args.get("output_path") and fixed is not None:
        path = _resolve_output_path(args["output_path"], "score_theory_fixed.json", suffix=".json")
        path.write_text(json.dumps(fixed, ensure_ascii=False, indent=2), encoding="utf-8")
        out["saved"] = _artifact_summary(path)
    if args.get("return_doc", False):
        out["fixed_score_doc"] = fixed
    return out


def tool_apply_score_ops(args: dict[str, Any]) -> dict[str, Any]:
    doc = _load_score_doc(args)
    ops = args.get("ops")
    if not isinstance(ops, list):
        raise ToolError("'ops' must be a list of Score Studio operation objects.")
    try:
        updated = apply_ops(doc, ops)
    except Exception as exc:
        raise ToolError(f"Score operation failed: {exc}") from exc
    out: dict[str, Any] = {"score_doc": updated, "ops_applied": len(ops)}
    if args.get("output_path"):
        path = _resolve_output_path(args["output_path"], "score_edited.json", suffix=".json")
        path.write_text(json.dumps(updated, ensure_ascii=False, indent=2), encoding="utf-8")
        out["saved"] = _artifact_summary(path)
    return out


def tool_analyze_harmony(args: dict[str, Any]) -> dict[str, Any]:
    doc = _load_score_doc(args)
    try:
        return analyze_harmony(doc)
    except Exception as exc:
        raise ToolError(f"Harmony analysis failed: {exc}") from exc


def tool_build_sargam(args: dict[str, Any]) -> dict[str, Any]:
    source = _load_json_source(args)
    # build_sargam consumes a score_map; a score_doc is projected into that shape.
    score_map = _score_doc_to_sargam_map(source) if "parts" in source else source
    try:
        sargam_doc = build_sargam(score_map, sa=args.get("sa", "auto"), thaat=args.get("thaat", "auto"))
    except Exception as exc:
        raise ToolError(f"Sargam build failed: {exc}") from exc
    text = sargam_to_text(sargam_doc)
    if args.get("return_text_only", False):
        return {"text": text}
    return {"sargam": sargam_doc, "text": text}


def _score_doc_to_sargam_map(doc: dict[str, Any]) -> dict[str, Any]:
    """Project an editable score_doc into the written-note view used by build_sargam."""
    notes: list[dict[str, Any]] = []
    measures_out: list[dict[str, Any]] = []
    for part in doc.get("parts") or []:
        for measure in part.get("measures") or []:
            number = int(measure.get("number") or (len(measures_out) + 1))
            measures_out.append({"number": number, "meter": measure.get("meter") or doc.get("time_signature") or "4/4"})
            for voice in measure.get("voices") or []:
                if not isinstance(voice, dict):
                    continue
                staff = "RH" if int(voice.get("staff") or 0) == 0 else "LH"
                voice_no = int(voice.get("voice") or 1)
                for note in voice.get("notes") or []:
                    if note.get("rest") or note.get("pitch") is None:
                        continue
                    notes.append({
                        "pitch": int(note["pitch"]),
                        "spelled": note.get("spelled"),
                        "q_len": float(note.get("dur_q") or 0.25),
                        "offset_in_measure_q": float(note.get("onset_q") or 0.0),
                        "measure": number,
                        "staff": staff,
                        "voice": voice_no,
                        "tie": note.get("tie"),
                        "source_event_id": note.get("source_event_id"),
                        "edited": bool(note.get("edited")),
                    })
    return {
        "title": doc.get("title"),
        "key": doc.get("key"),
        "meter": doc.get("time_signature") or "4/4",
        "written_notes": notes,
        "measures": measures_out,
    }


def tool_export_score(args: dict[str, Any]) -> dict[str, Any]:
    fmt = str(args.get("format") or "musicxml").lower()
    if fmt not in {"musicxml", "pdf", "midi"}:
        raise ToolError("'format' must be one of: musicxml, pdf, midi.")
    doc = _load_score_doc(args)
    stem = _safe_stem(args.get("title") or doc.get("title") or "score")
    suffix = {"musicxml": ".musicxml", "pdf": ".pdf", "midi": ".mid"}[fmt]
    xml_text = doc_to_musicxml(doc)
    if fmt == "musicxml" and not args.get("output_path"):
        return {"format": "musicxml", "text": xml_text}
    path = _resolve_output_path(args.get("output_path"), stem + suffix, suffix=suffix)
    try:
        if fmt == "pdf":
            style = engraving_style_from_doc(doc)
            with tempfile.TemporaryDirectory(prefix="mne-mcp-", ignore_cleanup_errors=True) as td:
                xml_path = Path(td) / "score.musicxml"
                xml_path.write_text(xml_text, encoding="utf-8")
                write_pdf(xml_path, path, style=style, title=doc.get("title"))
        else:
            path.write_text(xml_text, encoding="utf-8")
    except Exception as exc:
        raise ToolError(f"Export failed: {type(exc).__name__}: {exc}") from exc
    return {"format": fmt, **_artifact_summary(path)}


def tool_analyze_acoustics(args: dict[str, Any]) -> dict[str, Any]:
    src = _resolve_path(args.get("input_path"), label="input_path")
    if src.suffix.lower() not in AUDIO_EXTENSIONS:
        raise ToolError(f"Unsupported audio/video extension '{src.suffix}'.")
    if src.suffix.lower() == ".wav":
        wav_path = src
        cleanup: tempfile.TemporaryDirectory[str] | None = None
    else:
        cleanup = tempfile.TemporaryDirectory(prefix="mne-mcp-acoustic-", ignore_cleanup_errors=True)
        wav_path = Path(cleanup.name) / "analysis.wav"
        try:
            extract_audio(src, wav_path)
        except Exception as exc:
            cleanup.cleanup()
            raise ToolError(f"Audio decode failed: {exc}") from exc
    try:
        profile = analyze_acoustic_profile(wav_path, tuning_cents=args.get("tuning_cents"))
    except Exception as exc:
        raise ToolError(f"Acoustic analysis failed: {type(exc).__name__}: {exc}") from exc
    finally:
        if cleanup is not None:
            cleanup.cleanup()
    return profile


TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_status",
        "description": "Report engine version, available transcription backends (high-resolution piano, Basic Pitch, SwiftF0), supported keys/meters/formats, Sargam options and the default output directory. Call this first to check capabilities.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "list_templates",
        "description": "List the 10 built-in score templates and engraving presets available for creating a new score.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "create_template_score",
        "description": "Create a valid score_doc JSON from a built-in template (e.g. blank_piano, solo_melody, indian_melody, lead_sheet). Optionally write it to output_path.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "template_id": {"type": "string", "description": "Template id from list_templates (default: blank_piano)"},
                "title": {"type": "string"},
                "key": {"type": "string", "description": 'Key hint, e.g. "G major"'},
                "meter": {"type": "string", "description": 'Meter hint, e.g. "3/4"'},
                "tempo": {"type": "number", "description": "Tempo in BPM"},
                "measures": {"type": "integer"},
                "output_path": {"type": "string", "description": "Optional JSON file to save the score_doc"},
            },
        },
    },
    {
        "name": "transcribe_audio",
        "description": "Transcribe a local audio or video recording (WAV, MP3, FLAC, M4A, OGG, MP4, MOV, MKV, WEBM…) into sheet music. Runs the full offline pipeline (note detection, timing/meter/key analysis, MusicXML, MIDI, PDF, score_doc) and returns artifact paths and a summary. Intended for solo piano or monophonic melody; real recordings need human review.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "input_path": {"type": "string", "description": "Absolute path to a local audio/video file"},
                "output_dir": {"type": "string", "description": "Directory for generated artifacts (default: MNE_MCP_OUTPUT_DIR or data/mcp/<name>)"},
                "mode": {"type": "string", "enum": ["solo_piano", "indian_melody", "other_unvalidated"], "default": "solo_piano"},
                "backend": {"type": "string", "enum": ["basic_pitch", "bytedance_piano", "swift_f0"], "default": "basic_pitch"},
                "title": {"type": "string"},
                "key": {"type": "string"},
                "time_signature": {"type": "string"},
                "tempo_bpm": {"type": "number"},
                "grid": {"type": "integer", "default": 16},
                "triplets": {"type": "boolean", "default": False},
                "refine_offsets": {"type": "boolean", "default": True},
                "min_confidence": {"type": "number", "default": 0.35},
                "onset_threshold": {"type": "number", "default": 0.6},
                "frame_threshold": {"type": "number", "default": 0.75},
                "min_note_ms": {"type": "number", "default": 58.0},
            },
            "required": ["input_path"],
        },
    },
    {
        "name": "import_score",
        "description": "Import a local MIDI, MusicXML or MXL file into the editable score_doc format and generate the standard artifacts in output_dir.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "input_path": {"type": "string", "description": "Absolute path to a .mid/.midi/.musicxml/.xml/.mxl file"},
                "output_dir": {"type": "string"},
                "title": {"type": "string"},
                "key": {"type": "string"},
                "time_signature": {"type": "string"},
                "tempo_bpm": {"type": "number"},
            },
            "required": ["input_path"],
        },
    },
    {
        "name": "check_theory",
        "description": "Run the 47-rule music-theory checker on a score_doc (inline object, JSON string, file path, or score_doc_path). Optionally filter by rule codes or categories and cap returned findings.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "score_doc": {"description": "score_doc object, JSON string, or path to a JSON file"},
                "score_doc_path": {"type": "string"},
                "codes": {"type": "array", "items": {"type": "string"}},
                "categories": {"type": "array", "items": {"type": "string"}},
                "include_advisory": {"type": "boolean", "default": True},
                "max_findings": {"type": "integer", "default": 100},
            },
        },
    },
    {
        "name": "autofix_theory",
        "description": "Apply safe, idempotent theory auto-fixes to a score_doc. Returns the change list and updated report; optionally saves the fixed document to output_path.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "score_doc": {"description": "score_doc object, JSON string, or path to a JSON file"},
                "score_doc_path": {"type": "string"},
                "output_path": {"type": "string"},
                "return_doc": {"type": "boolean", "default": False},
                "codes": {"type": "array", "items": {"type": "string"}},
                "categories": {"type": "array", "items": {"type": "string"}},
                "max_passes": {"type": "integer", "default": 3},
            },
        },
    },
    {
        "name": "apply_score_ops",
        "description": "Apply an ordered list of Score Studio operations (add_note, delete_note, set_duration, set_tempo, etc.) to a score_doc.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "score_doc": {"description": "score_doc object, JSON string, or path to a JSON file"},
                "score_doc_path": {"type": "string"},
                "ops": {"type": "array", "items": {"type": "object"}, "description": "Score Studio operations, each with an 'op' field such as set_tempo, add_note, delete_note"},
                "output_path": {"type": "string"},
            },
            "required": ["ops"],
        },
    },
    {
        "name": "analyze_harmony",
        "description": "Analyze extended chords, Roman numerals, cadences, modulation, non-chord tones and counterpoint advisories for a score_doc.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "score_doc": {"description": "score_doc object, JSON string, or path to a JSON file"},
                "score_doc_path": {"type": "string"},
            },
        },
    },
    {
        "name": "build_sargam",
        "description": "Build Sa Re Ga Ma (Sargam) notation for Indian melody from a score_map or score_doc, with movable Sa and thaat selection. Returns the Sargam document and plain-text sheet.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "score_map": {"description": "score_map or score_doc object, JSON string, or path to a JSON file"},
                "score_doc": {"description": "Alias for score_map"},
                "score_map_path": {"type": "string"},
                "score_doc_path": {"type": "string"},
                "sa": {"type": "string", "default": "auto", "description": 'Tonic, e.g. "C" or "auto"'},
                "thaat": {"type": "string", "default": "auto"},
                "return_text_only": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "export_score",
        "description": "Export a score_doc to MusicXML (inline text or file), PDF (via Verovio/ReportLab), or quantized score MIDI (.mid) at an optional output_path.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "score_doc": {"description": "score_doc object, JSON string, or path to a JSON file"},
                "score_doc_path": {"type": "string"},
                "format": {"type": "string", "enum": ["musicxml", "pdf", "midi"], "default": "musicxml"},
                "output_path": {"type": "string"},
                "title": {"type": "string"},
            },
        },
    },
    {
        "name": "analyze_acoustics",
        "description": "Compute recording diagnostics (SNR, noise floor, clipping, DC offset, rumble, reverberation proxy) for a local audio/video file. WAV files are analyzed directly; other formats are decoded locally with FFmpeg.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "input_path": {"type": "string", "description": "Absolute path to a local audio/video file"},
                "tuning_cents": {"type": "number"},
            },
            "required": ["input_path"],
        },
    },
]

TOOL_DISPATCH: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "get_status": tool_get_status,
    "list_templates": tool_list_templates,
    "create_template_score": tool_create_template_score,
    "transcribe_audio": tool_transcribe_audio,
    "import_score": tool_import_score,
    "check_theory": tool_check_theory,
    "autofix_theory": tool_autofix_theory,
    "apply_score_ops": tool_apply_score_ops,
    "analyze_harmony": tool_analyze_harmony,
    "build_sargam": tool_build_sargam,
    "export_score": tool_export_score,
    "analyze_acoustics": tool_analyze_acoustics,
}


# ---------------------------------------------------------------------------
# JSON-RPC 2.0 / MCP stdio transport
# ---------------------------------------------------------------------------


class MCPServer:
    def __init__(self, source: Any = None, sink: Any = None) -> None:
        self.source = source if source is not None else sys.stdin
        self.sink = sink if sink is not None else sys.stdout
        self.initialized = False
        self.negotiated_version = PROTOCOL_VERSION

    def _write(self, message: dict[str, Any]) -> None:
        try:
            self.sink.write(json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n")
            self.sink.flush()
        except (BrokenPipeError, OSError):
            raise SystemExit(0) from None

    def handle(self, message: dict[str, Any]) -> dict[str, Any] | None:
        """Handle one parsed JSON-RPC message. Returns None for notifications."""
        method = message.get("method")
        request_id = message.get("id")
        params = message.get("params") or {}
        if not isinstance(params, dict):
            params = {}

        if request_id is None:
            # Notification (e.g. notifications/initialized, notifications/cancelled).
            return None

        try:
            if method == "initialize":
                requested = params.get("protocolVersion")
                if isinstance(requested, str) and requested in SUPPORTED_PROTOCOL_VERSIONS:
                    self.negotiated_version = requested
                else:
                    self.negotiated_version = PROTOCOL_VERSION
                client_info = params.get("clientInfo") if isinstance(params.get("clientInfo"), dict) else {}
                _log(f"initialize from {client_info.get('name', 'unknown')} ({self.negotiated_version})")
                result = {
                    "protocolVersion": self.negotiated_version,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                    "instructions": (
                        "music-notation-extractor exposes local, offline audio-to-sheet-music and "
                        "score-editing tools. Start with get_status, then use transcribe_audio for "
                        "recordings or create_template_score / import_score to obtain a score_doc."
                    ),
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                name = params.get("name")
                arguments = params.get("arguments") or {}
                if not isinstance(arguments, dict):
                    raise ToolError("'arguments' must be a JSON object.")
                handler = TOOL_DISPATCH.get(name)
                if handler is None:
                    return {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "error": {"code": -32602, "message": f"Unknown tool: {name}"},
                    }
                try:
                    payload = handler(arguments)
                    result = _text_payload(payload)
                except ToolError as exc:
                    result = _error_payload(str(exc))
                except Exception as exc:
                    _log(f"tool {name} failed: {type(exc).__name__}: {exc}\n{traceback.format_exc(limit=4)}")
                    result = _error_payload(f"{type(exc).__name__}: {exc}")
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }
            return {"jsonrpc": "2.0", "id": request_id, "result": result}
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": -32603, "message": f"Internal error: {exc}"},
            }

    def serve(self) -> int:
        _log(f"ready on stdio ({SERVER_NAME} {SERVER_VERSION})")
        for raw_line in self.source:
            line = raw_line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                self._write({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
                continue
            if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
                self._write({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}})
                continue
            response = self.handle(message)
            if response is not None:
                self._write(response)
        return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--version" in args:
        print(f"{SERVER_NAME} {SERVER_VERSION}")
        return 0
    if "--tools" in args:
        print(json.dumps(TOOLS, ensure_ascii=False, indent=2))
        return 0
    if "--help" in args or "-h" in args:
        print(__doc__)
        return 0
    return MCPServer().serve()


if __name__ == "__main__":
    raise SystemExit(main())
