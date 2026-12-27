"""Vercel serverless entrypoint: music-notation-extractor web API (FastAPI).

Vercel's Python framework preset loads top-level `app` from `app.py`.
The app is STATELESS: browser clients hold their own score jobs in IndexedDB and
send the relevant `score_doc` / `score_map` / `events` in each POST body. Audio
transcription runs synchronously inside `/api/compute/transcribe` and returns all
score artifacts in a single JSON response (no cross-instance server job store).
"""

from __future__ import annotations

import json
import mimetypes
import sys
import tempfile
import traceback
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
for candidate in (str(ROOT), str(ROOT / "engine")):
    if candidate not in sys.path:
        sys.path.insert(0, candidate)

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response

from sc_engine import __version__ as ENGINE_VERSION
from sc_engine.engraving import engraving_style_from_doc, list_engraving_presets, preflight_score_doc
from sc_engine.export import musicxml_to_svg_pages, write_pdf
from sc_engine.musicxml_doc import musicxml_file_to_text, musicxml_to_score_doc
from sc_engine.sargam import SargamError, build_sargam, sargam_options, sargam_to_text
from sc_engine.schema import (
    SUPPORTED_KEYS,
    SUPPORTED_METERS,
    BeatGrid,
    NoteEvent,
    ScoreSettings,
    SchemaError,
    TranscriptionConfig,
    event_document,
    utc_now,
    validate_events,
)
from sc_engine.score_doc import (
    ARTICULATIONS,
    CLEFS,
    DYNAMICS,
    INSTRUMENTS,
    MAX_DOC_BYTES,
    SCORE_DOC_SCHEMA_VERSION,
    TIES,
    ScoreDocError,
    normalize_score_doc,
    validate_score_doc,
    validate_score_doc_strict,
)
from sc_engine.score_ops import ScoreDocError as OpsScoreDocError
from sc_engine.score_ops import apply_ops, list_templates, template_doc
from sc_engine.score_xml import doc_to_musicxml
from sc_engine.theory_check import TheoryCheckError, autofix_score_theory, check_score_theory
from sc_engine.transcribe import BackendUnavailable

from web_backend.audio_web import (
    MAX_WEB_UPLOAD_BYTES,
    SUPPORTED_AUDIO_EXTS,
    AudioWebError,
    decode_mono,
    resample_mono,
    write_wav_16,
)
from web_backend.bundle import assemble_bundle
from web_backend.midi_import import midi_bytes_to_score_doc
from web_backend.notation_web import build_score_map_pure, doc_from_quantized_score_map
from web_backend.timing_web import analyze_timing_web
from web_backend.transcribe_web import transcribe_analysis_wav

app = FastAPI(title="music-notation-extractor API", version=ENGINE_VERSION)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


class WebHttpError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


@app.middleware("http")
async def security_headers_middleware(request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    return response


@app.exception_handler(WebHttpError)
async def web_http_error_handler(_request: Request, exc: WebHttpError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})


@app.exception_handler(AudioWebError)
async def audio_error_handler(_request: Request, exc: AudioWebError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})


@app.exception_handler(ScoreDocError)
async def score_doc_error_handler(_request: Request, exc: Exception):
    return JSONResponse(status_code=422, content={"detail": f"Invalid score document: {exc}"})


@app.exception_handler(TheoryCheckError)
async def theory_error_handler(_request: Request, exc: Exception):
    return JSONResponse(status_code=422, content={"detail": f"Theory check failed: {exc}"})


@app.exception_handler(SargamError)
async def sargam_error_handler(_request: Request, exc: Exception):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(SchemaError)
async def schema_error_handler(_request: Request, exc: Exception):
    return JSONResponse(status_code=422, content={"detail": str(exc)})


@app.exception_handler(BackendUnavailable)
async def backend_unavailable_handler(_request: Request, exc: BackendUnavailable):
    return JSONResponse(status_code=422, content={"detail": str(exc)})


@app.exception_handler(Exception)
async def unexpected_error_handler(_request: Request, exc: Exception):
    traceback.print_exc(limit=8)
    detail = f"{type(exc).__name__}: {str(exc)[:400]}"
    return JSONResponse(status_code=500, content={"detail": detail})


async def _json_body(request: Request) -> dict[str, Any]:
    raw = await request.body()
    if len(raw) > 4_400_000:
        raise WebHttpError("Request body exceeds the 4.4 MB serverless limit.", 413)
    try:
        data = json.loads(raw.decode("utf-8")) if raw else {}
    except Exception as exc:
        raise WebHttpError(f"Invalid JSON body: {exc}", 400) from exc
    if not isinstance(data, dict):
        raise WebHttpError("Request body must be a JSON object.", 400)
    return data


def _check_doc_payload(raw_doc: Any) -> dict[str, Any]:
    if not isinstance(raw_doc, dict):
        raise WebHttpError("'score_doc' must be an object.", 422)
    encoded = json.dumps(raw_doc, ensure_ascii=False)
    if len(encoded.encode("utf-8")) > min(MAX_DOC_BYTES, 4_200_000):
        raise WebHttpError("Score document is too large for a single web request.", 413)
    return raw_doc


def _parse_beat_grid(raw: Any) -> BeatGrid | None:
    if not isinstance(raw, dict):
        return None
    try:
        return BeatGrid.from_dict(raw)
    except Exception:
        return None


def _theory_filter_args(payload: dict[str, Any]) -> tuple[list[str] | None, list[str] | None, bool]:
    codes = payload.get("codes")
    categories = payload.get("categories")
    for label, val in (("codes", codes), ("categories", categories)):
        if val is not None and (not isinstance(val, list) or any(not isinstance(v, str) for v in val)):
            raise WebHttpError(f"'{label}' must be a list of rule code/category strings.", 422)
    include_advisory = bool(payload.get("include_advisory", True))
    return (list(codes) if codes is not None else None, list(categories) if categories is not None else None, include_advisory)


def _safe_stem(filename: str, default: str = "score") -> str:
    name = Path(filename or default).stem or default
    cleaned = "".join(ch if (ch.isalnum() or ch in " ._-") else "_" for ch in name).strip(" .")
    return cleaned[:120] or default


# ---------------------------------------------------------------------------
# Health and templates (static / fast endpoints)
# ---------------------------------------------------------------------------


@app.get("/api/health")
def health():
    from web_backend.basic_pitch_web import MODEL_PATH

    try:
        import swift_f0

        swift_ok = (Path(swift_f0.__file__).parent / "model.onnx").exists()
    except Exception:
        swift_ok = False

    return {
        "status": "ok",
        "engine_version": ENGINE_VERSION,
        "validated_scope": "solo_piano",
        "deployment": "vercel-serverless",
        "supported_modes": ["solo_piano", "indian_melody", "other_unvalidated"],
        "backends": {
            "basic_pitch": {
                "available": MODEL_PATH.exists(),
                "detail": "ready (ONNX Runtime, serverless)" if MODEL_PATH.exists() else "model file missing",
                "model": "spotify/basic-pitch ICASSP 2022 NMP (ONNX Runtime, CPU)",
            },
            "swift_f0": {
                "available": swift_ok,
                "detail": "ready (monophonic melody tracker)" if swift_ok else "not installed (install swift-f0)",
                "model": "SwiftF0 0.3.0 monophonic F0 + notes (ONNX Runtime, CPU)",
            },
            "bytedance_piano": {
                "available": False,
                "detail": "desktop only (PyTorch checkpoint, not hosted on serverless)",
                "model": "Kong et al. high-resolution piano transcription",
            },
        },
        "sargam": sargam_options(),
        "max_upload_mb": 4,
        "supported_meters": list(SUPPORTED_METERS),
        "supported_keys": list(SUPPORTED_KEYS),
        "supported_extensions": sorted(e.lstrip(".") for e in SUPPORTED_AUDIO_EXTS),
        "import_extensions": ["mid", "midi", "musicxml", "mxl", "xml"],
        "score_engine": {
            "schema_version": SCORE_DOC_SCHEMA_VERSION,
            "divisions": 48,
            "articulations": list(ARTICULATIONS),
            "dynamics": list(DYNAMICS),
            "clefs": list(CLEFS),
            "ties": list(TIES),
            "templates": len(list_templates()),
            "engraving_presets": [p["id"] for p in list_engraving_presets()],
        },
    }


@app.get("/api/templates")
def templates():
    instruments = [
        {
            "id": inst_id,
            "name": meta["name"],
            "family": meta["family"],
            "program": meta["program"],
            "default_clef": meta["default_clef"],
            "transpose": int(meta.get("transpose", 0)),
            "transposing": int(meta.get("transpose", 0)) != 0,
        }
        for inst_id, meta in INSTRUMENTS.items()
    ]
    return {
        "templates": list_templates(),
        "instruments": instruments,
        "engraving_presets": list_engraving_presets(),
    }


# ---------------------------------------------------------------------------
# Stateless compute endpoints
# ---------------------------------------------------------------------------


@app.post("/api/compute/from-template")
async def compute_from_template(request: Request):
    payload = await _json_body(request)
    template_id = str(payload.get("template_id") or "blank_piano")
    title = payload.get("title")
    key = payload.get("key") or None
    meter = payload.get("meter") or None
    tempo_raw = payload.get("tempo")
    measures_raw = payload.get("measures")
    try:
        doc = template_doc(
            template_id,
            title=str(title).strip() if title else None,
            key=str(key) if key else None,
            meter=str(meter) if meter else None,
            tempo=float(tempo_raw) if tempo_raw not in (None, "") else None,
            measures=int(measures_raw) if measures_raw not in (None, "") else None,
        )
    except (ScoreDocError, OpsScoreDocError) as exc:
        raise WebHttpError(str(exc), 422) from exc
    except (TypeError, ValueError) as exc:
        raise WebHttpError(f"Invalid template options: {exc}", 400) from exc

    settings = ScoreSettings().to_dict()
    settings.update({
        "title": doc["title"],
        "key": doc["key"],
        "time_signature": doc["time_signature"],
        "tempo_bpm": doc["tempo"],
    })
    bundle = assemble_bundle(
        doc,
        source_kind="template",
        settings_dict=settings,
        title=doc["title"],
        filename=f"{template_id}.score",
        template_id=template_id,
    )
    # Match desktop template jobs: performance MIDI is a recorded-performance concept.
    bundle["performance_midi_b64"] = None
    bundle["exports"]["performance_midi"] = {"ok": False}
    bundle["report"]["exports"]["performance_midi"] = {"ok": False}
    bundle["report"]["artifacts"]["performance_midi"] = None
    return bundle


@app.post("/api/compute/transcribe")
async def compute_transcribe(
    file: UploadFile = File(...),
    mode: str = Form("solo_piano"),
    backend: str = Form("basic_pitch"),
    refine_offsets: bool = Form(True),
    min_confidence: float = Form(0.35),
    grid: int = Form(16),
    triplets: bool = Form(False),
    title: str = Form(""),
    key: str = Form(""),
    time_signature: str = Form(""),
):
    filename = file.filename or "recording.wav"
    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED_AUDIO_EXTS:
        raise WebHttpError(
            f"Unsupported audio type '{ext or '(none)'}' on the hosted web version. Supported: WAV, MP3, FLAC, OGG.",
            400,
        )
    data = await file.read(MAX_WEB_UPLOAD_BYTES + 1)
    if len(data) > MAX_WEB_UPLOAD_BYTES:
        raise WebHttpError(
            "File is larger than the 4 MB hosted web upload limit. Trim the clip or use the desktop app.",
            413,
        )

    try:
        config = TranscriptionConfig.from_dict({
            "backend": backend,
            "mode": mode,
            "refine_offsets": bool(refine_offsets),
            "onset_threshold": 0.6,
            "frame_threshold": 0.75,
            "minimum_note_ms": 58.0,
            "denoise": "off",
        })
    except SchemaError as exc:
        raise WebHttpError(f"Invalid transcription settings: {exc}", 422) from exc

    try:
        settings = ScoreSettings.from_dict({
            "time_signature": time_signature or None,
            "key": key or None,
            "grid": int(grid),
            "triplets": bool(triplets),
            "min_confidence": float(min_confidence),
            "reduce_harmonic_bleed": True,
            "title": title or None,
        })
    except (SchemaError, ValueError) as exc:
        raise WebHttpError(f"Invalid score settings: {exc}", 422) from exc

    mono, orig_sr = decode_mono(data, filename)
    y_22050 = resample_mono(mono, orig_sr, 22050)
    duration_sec = round(len(y_22050) / 22050.0, 4)
    score_title = (title or Path(filename).stem or "Transcription")[:200]

    with tempfile.TemporaryDirectory(prefix="mne-transcribe-") as td:
        analysis_wav = write_wav_16(Path(td) / "analysis.wav", y_22050, 22050)
        transcription = transcribe_analysis_wav(analysis_wav, y_22050, config)

    ev_doc = event_document(
        transcription.events,
        duration_sec=duration_sec,
        config=config,
        source_file=filename,
    )
    ev_doc["transcription"] = {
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
    ev_doc["original_offsets"] = transcription.original_offsets
    ev_doc["pedal_events"] = transcription.pedal_events

    grid = analyze_timing_web(
        y_22050,
        duration_sec,
        meter_hint=settings.time_signature,
        key_hint=settings.key,
        tempo_bpm_hint=settings.tempo_bpm,
        events=transcription.events,
    )
    map_res = build_score_map_pure(
        transcription.events,
        grid,
        settings,
        duration_sec=duration_sec,
        title=score_title,
    )
    clean_doc = doc_from_quantized_score_map(
        map_res["score_map"],
        source_kind="detected",
        title=score_title,
    )
    clean_doc["composer"] = "Transcribed by music-notation-extractor"

    bundle = assemble_bundle(
        clean_doc,
        source_kind="detected",
        previous_map=map_res["score_map"],
        settings_dict=settings.to_dict(),
        events_doc=ev_doc,
        events=transcription.events,
        beat_grid=grid,
        pedal_events=transcription.pedal_events,
        title=score_title,
        filename=filename,
        extra_warnings=list(map_res["warnings"]),
    )
    bundle["report"]["transcription"] = ev_doc["transcription"]
    bundle["report"]["transcription_warnings"] = list(transcription.warnings)
    bundle["report"]["warnings"] = list(transcription.warnings) + list(bundle["warnings"])
    bundle["acoustic_profile"] = getattr(transcription, "_acoustic_profile", None)
    bundle["f0_contour"] = transcription.f0_contour
    return bundle


@app.post("/api/compute/import")
async def compute_import(
    file: UploadFile = File(...),
    title: str = Form(""),
):
    filename = file.filename or "score"
    ext = Path(filename).suffix.lower()
    allowed = {".mid", ".midi", ".musicxml", ".xml", ".mxl"}
    if ext not in allowed:
        raise WebHttpError(f"Unsupported score file type '{ext or '(none)'}'. Supported: MIDI, MusicXML, MXL.", 400)
    data = await file.read(MAX_WEB_UPLOAD_BYTES + 1)
    if len(data) > MAX_WEB_UPLOAD_BYTES:
        raise WebHttpError("Score file is larger than the 4 MB hosted web limit.", 413)
    if not data:
        raise WebHttpError("The uploaded score file is empty (0 bytes).", 400)

    import_title = (title or Path(filename).stem or "Imported score")[:200]
    settings = ScoreSettings()
    try:
        if ext in (".mid", ".midi"):
            doc, import_warnings = midi_bytes_to_score_doc(data, title=import_title, settings=settings)
            bundle = assemble_bundle(
                doc,
                source_kind="import",
                settings_dict=settings.to_dict(),
                title=doc["title"],
                filename=filename,
                import_warnings=import_warnings,
            )
            import base64

            # Original performance-timing MIDI is downloadable as Performance MIDI.
            bundle["performance_midi_b64"] = base64.b64encode(data).decode("ascii")
            return bundle

        with tempfile.TemporaryDirectory(prefix="mne-import-") as td:
            tmp_path = Path(td) / f"import{ext}"
            tmp_path.write_bytes(data)
            xml_text = musicxml_file_to_text(tmp_path)
        doc, import_warnings = musicxml_to_score_doc(xml_text, title=import_title)
        bundle = assemble_bundle(
            doc,
            source_kind="import",
            settings_dict=settings.to_dict(),
            title=doc.get("title") or import_title,
            filename=filename,
            import_warnings=import_warnings,
        )
        return bundle
    except WebHttpError:
        raise
    except Exception as exc:
        raise WebHttpError(f"Score import failed: {type(exc).__name__}: {exc}", 422) from exc


@app.post("/api/compute/save-score")
async def compute_save_score(request: Request):
    payload = await _json_body(request)
    raw_doc = _check_doc_payload(payload.get("score_doc"))
    try:
        validate_score_doc_strict(raw_doc)
        clean = normalize_score_doc(raw_doc)
        validate_score_doc(clean)
    except ScoreDocError as exc:
        raise WebHttpError(f"Invalid score document: {exc}", 422) from exc

    source_kind = str(payload.get("source_kind") or "detected")
    previous_report = payload.get("previous_report") if isinstance(payload.get("previous_report"), dict) else {}
    events_doc = payload.get("events_doc") if isinstance(payload.get("events_doc"), dict) else None
    bundle = assemble_bundle(
        clean,
        source_kind=source_kind,
        previous_map=payload.get("previous_score_map") if isinstance(payload.get("previous_score_map"), dict) else None,
        previous_report=previous_report,
        settings_dict=payload.get("settings") if isinstance(payload.get("settings"), dict) else previous_report.get("settings"),
        events_doc=events_doc,
        beat_grid=_parse_beat_grid(payload.get("beat_grid")),
        title=clean.get("title"),
        filename=previous_report.get("input_file"),
        template_id=previous_report.get("template_id"),
    )
    return bundle


@app.post("/api/compute/ops")
async def compute_ops(request: Request):
    payload = await _json_body(request)
    raw_doc = _check_doc_payload(payload.get("score_doc"))
    ops = payload.get("ops")
    if not isinstance(ops, list):
        raise WebHttpError("'ops' must be a list of score operations.", 422)
    try:
        current = normalize_score_doc(raw_doc)
        updated = apply_ops(current, ops)
    except (ScoreDocError, OpsScoreDocError) as exc:
        raise WebHttpError(str(exc), 422) from exc

    source_kind = str(payload.get("source_kind") or "detected")
    previous_report = payload.get("previous_report") if isinstance(payload.get("previous_report"), dict) else {}
    events_doc = payload.get("events_doc") if isinstance(payload.get("events_doc"), dict) else None
    bundle = assemble_bundle(
        updated,
        source_kind=source_kind,
        previous_map=payload.get("previous_score_map") if isinstance(payload.get("previous_score_map"), dict) else None,
        previous_report=previous_report,
        settings_dict=payload.get("settings") if isinstance(payload.get("settings"), dict) else previous_report.get("settings"),
        events_doc=events_doc,
        beat_grid=_parse_beat_grid(payload.get("beat_grid")),
        title=updated.get("title"),
        filename=previous_report.get("input_file"),
        template_id=previous_report.get("template_id"),
    )
    return bundle


@app.post("/api/compute/reengrave")
async def compute_reengrave(request: Request):
    payload = await _json_body(request)
    events_doc_prev = payload.get("events_doc") if isinstance(payload.get("events_doc"), dict) else {}
    raw_events = payload.get("events") if payload.get("events") is not None else events_doc_prev.get("events", [])
    if not isinstance(raw_events, list) or len(raw_events) > 50000:
        raise WebHttpError("'events' must be a list of at most 50,000 note events.", 422)
    parsed_events: list[NoteEvent] = []
    for i, item in enumerate(raw_events):
        if not isinstance(item, dict):
            raise WebHttpError(f"Event #{i} must be an object.", 422)
        data = dict(item)
        data.setdefault("edited", False)
        data.setdefault("source", "model")
        data.setdefault("source_event_ids", [])
        try:
            ev = NoteEvent.from_dict(data)
            validate_events([ev])
        except SchemaError as exc:
            raise WebHttpError(f"Invalid event #{i}: {exc}", 422) from exc
        parsed_events.append(ev)
    try:
        validate_events(parsed_events)
    except SchemaError as exc:
        raise WebHttpError(f"Invalid events: {exc}", 422) from exc

    base_settings = payload.get("settings") if isinstance(payload.get("settings"), dict) else {}
    try:
        new_settings = ScoreSettings.from_dict(base_settings)
    except SchemaError as exc:
        raise WebHttpError(f"Invalid settings: {exc}", 422) from exc

    beat_grid = _parse_beat_grid(payload.get("beat_grid")) or BeatGrid(method="none", bpm=float(base_settings.get("tempo_bpm") or 120.0), beats=[], meter=str(base_settings.get("time_signature") or "4/4"))
    duration = payload.get("duration_sec") if isinstance(payload.get("duration_sec"), (int, float)) else events_doc_prev.get("duration_sec")
    title = str(payload.get("title") or base_settings.get("title") or "score")[:120]
    source_kind = str(payload.get("source_kind") or "detected")
    if source_kind == "template":
        raise WebHttpError(
            "This score was created from a template, so the written score is the source of truth. "
            "Change key, meter, tempo or notes in the score editor instead.",
            409,
        )

    map_res = build_score_map_pure(
        parsed_events,
        beat_grid,
        new_settings,
        duration_sec=float(duration) if isinstance(duration, (int, float)) else None,
        title=title,
    )
    clean_doc = doc_from_quantized_score_map(map_res["score_map"], source_kind=source_kind, title=title)
    events_doc = dict(events_doc_prev)
    events_doc.update({
        "schema_version": events_doc.get("schema_version") or "1.0.0",
        "validated_scope": events_doc.get("validated_scope") or "solo_piano",
        "kind": "note_events",
        "events": [e.to_dict() for e in parsed_events],
        "duration_sec": duration,
        "edited_utc": utc_now(),
    })
    bundle = assemble_bundle(
        clean_doc,
        source_kind=source_kind,
        previous_map=map_res["score_map"],
        previous_report=payload.get("previous_report") if isinstance(payload.get("previous_report"), dict) else {},
        settings_dict=new_settings.to_dict(),
        events_doc=events_doc,
        events=parsed_events,
        beat_grid=beat_grid,
        title=title,
        extra_warnings=list(map_res["warnings"]),
    )
    bundle["removed_events_count"] = len(map_res.get("removed_events") or [])
    return bundle


@app.post("/api/compute/theory")
async def compute_theory(request: Request):
    payload = await _json_body(request)
    raw_doc = _check_doc_payload(payload.get("score_doc"))
    codes, categories, include_advisory = _theory_filter_args(payload)
    autofix = bool(payload.get("autofix", False))

    if not autofix:
        report = check_score_theory(raw_doc, codes=codes, categories=categories, include_advisory=include_advisory)
        return {
            "job_id": payload.get("job_id"),
            "report": report,
            "theory": report,
            "before": None,
            "changes": [],
            "changed": False,
            "contract_valid": True,
            "contract_error": None,
            "persisted": False,
            "fixed_score_doc": None,
            "score": None,
            "save_bundle": None,
        }

    res = autofix_score_theory(raw_doc, codes=codes, categories=categories)
    out: dict[str, Any] = {
        "job_id": payload.get("job_id"),
        "report": res["report"],
        "theory": res["report"],
        "before": res["before"],
        "changes": res["changes"],
        "changed": bool(res["changed"]),
        "contract_valid": bool(res["contract_valid"]),
        "contract_error": res["contract_error"],
        "persisted": False,
        "fixed_score_doc": res["score_doc"] if res["contract_valid"] else None,
        "score": None,
        "save_bundle": None,
    }
    if res["changed"] and res["contract_valid"]:
        source_kind = str(payload.get("source_kind") or "detected")
        previous_report = payload.get("previous_report") if isinstance(payload.get("previous_report"), dict) else {}
        events_doc = payload.get("events_doc") if isinstance(payload.get("events_doc"), dict) else None
        save_bundle = assemble_bundle(
            res["score_doc"],
            source_kind=source_kind,
            previous_map=payload.get("previous_score_map") if isinstance(payload.get("previous_score_map"), dict) else None,
            previous_report=previous_report,
            settings_dict=payload.get("settings") if isinstance(payload.get("settings"), dict) else previous_report.get("settings"),
            events_doc=events_doc,
            beat_grid=_parse_beat_grid(payload.get("beat_grid")),
            title=res["score_doc"].get("title"),
            filename=previous_report.get("input_file"),
            template_id=previous_report.get("template_id"),
        )
        out["save_bundle"] = save_bundle
        # Browser persists this bundle before returning; report reflects post-fix state.
        out["report"] = save_bundle["theory"]
        out["theory"] = save_bundle["theory"]
    return out


@app.post("/api/compute/engraved")
async def compute_engraved(request: Request):
    payload = await _json_body(request)
    raw_doc = _check_doc_payload(payload.get("score_doc"))
    doc = normalize_score_doc(raw_doc)
    validate_score_doc(doc)
    style = engraving_style_from_doc(doc)
    xml_text = doc_to_musicxml(doc)
    try:
        pages = musicxml_to_svg_pages(xml_text, style)
    except Exception as exc:
        raise WebHttpError(f"Engraved proof could not be rendered: {exc}", 422) from exc
    if sum(len(p) for p in pages) > 4_200_000:
        pages = pages[:8]
        truncated = True
    else:
        truncated = False
    return {
        "job_id": str(payload.get("job_id") or "score"),
        "revision": int(payload.get("revision") or 0),
        "page_size": style["page_size"],
        "orientation": style["orientation"],
        "engraving_style": style,
        "preflight": preflight_score_doc(doc, style),
        "pages": pages,
        "page_count": len(pages),
        "truncated": truncated,
    }


@app.post("/api/compute/sargam")
async def compute_sargam(request: Request):
    payload = await _json_body(request)
    score_map = payload.get("score_map")
    if not isinstance(score_map, dict):
        raise WebHttpError("'score_map' must be an object.", 422)
    sa = str(payload.get("sa") or "auto")
    thaat = str(payload.get("thaat") or "auto")
    try:
        doc = build_sargam(score_map, sa=sa, thaat=thaat)
    except SargamError as exc:
        raise WebHttpError(str(exc), 400) from exc
    return {"sargam": doc, "text": sargam_to_text(doc)}


@app.post("/api/compute/pdf")
async def compute_pdf(request: Request):
    payload = await _json_body(request)
    raw_doc = _check_doc_payload(payload.get("score_doc"))
    doc = normalize_score_doc(raw_doc)
    validate_score_doc(doc)
    style = engraving_style_from_doc(doc)
    xml_text = doc_to_musicxml(doc)
    with tempfile.TemporaryDirectory(prefix="mne-pdf-") as td:
        xml_path = Path(td) / "score.musicxml"
        pdf_path = Path(td) / "score.pdf"
        xml_path.write_text(xml_text, encoding="utf-8")
        write_pdf(xml_path, pdf_path, style=style, title=doc.get("title"))
        pdf_bytes = pdf_path.read_bytes()
    if len(pdf_bytes) > 4_500_000:
        raise WebHttpError("Generated PDF exceeds the 4.5 MB serverless response limit.", 413)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="score.pdf"'},
    )


# ---------------------------------------------------------------------------
# Static SPA fallback (served from CDN via public/ on Vercel; direct on fallback)
# ---------------------------------------------------------------------------

_STATIC_MEDIA_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".wasm": "application/wasm",
    ".sf2": "application/octet-stream",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".ico": "image/x-icon",
    ".txt": "text/plain; charset=utf-8",
    ".woff2": "font/woff2",
    ".webmanifest": "application/manifest+json",
}


def _static_root() -> Path | None:
    for cand in (ROOT / "dist", ROOT / "public", ROOT / "frontend" / "dist"):
        if (cand / "index.html").is_file():
            return cand.resolve()
    return None


def _static_cache_control(rel_path: str) -> str:
    if rel_path.startswith("assets/"):
        return "public, max-age=31536000, immutable"
    if rel_path.startswith("soundfonts/") or rel_path.startswith("worklets/"):
        return "public, max-age=86400"
    return "no-cache"


@app.api_route("/{full_path:path}", methods=["GET", "HEAD"])
def spa_fallback(full_path: str):
    if full_path == "api" or full_path.startswith("api/"):
        return JSONResponse(status_code=404, content={"detail": "Not found"})
    root = _static_root()
    if root is None:
        return JSONResponse(status_code=200, content={"service": "music-notation-extractor API", "status": "ok"})
    candidate = (root / full_path).resolve()
    if (
        full_path
        and candidate.is_relative_to(root)
        and candidate.is_file()
        and not any(part.startswith(".") for part in candidate.relative_to(root).parts)
    ):
        media_type = (
            _STATIC_MEDIA_TYPES.get(candidate.suffix.lower())
            or mimetypes.guess_type(str(candidate))[0]
            or "application/octet-stream"
        )
        return FileResponse(
            candidate,
            media_type=media_type,
            headers={"Cache-Control": _static_cache_control(full_path)},
        )
    return FileResponse(
        root / "index.html",
        media_type="text/html; charset=utf-8",
        headers={"Cache-Control": "no-cache"},
    )
