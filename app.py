"""Vercel serverless entrypoint: music-notation-extractor web API (FastAPI).

Vercel's Python framework preset loads top-level `app` from `app.py`.
The app is STATELESS: browser clients hold their own score jobs in IndexedDB and
send the relevant `score_doc` / `score_map` / `events` in each POST body. Audio
transcription runs synchronously inside `/api/compute/transcribe` and returns all
score artifacts in a single JSON response (no cross-instance server job store).
"""

from __future__ import annotations

import base64
import ipaddress
import json
import mimetypes
import platform
import socket
import sys
import tempfile
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import soundfile as sf

ROOT = Path(__file__).resolve().parent
for candidate in (str(ROOT), str(ROOT / "engine")):
    if candidate not in sys.path:
        sys.path.insert(0, candidate)

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response

from sc_engine import __version__ as ENGINE_VERSION
from sc_engine.acoustics import analyze_acoustic_profile
from sc_engine.engraving import engraving_style_from_doc, list_engraving_presets, preflight_score_doc
from sc_engine.export import ExportError, musicxml_to_svg_pages, write_pdf
from sc_engine.importing import ScoreImportError, import_score_file
from sc_engine.media import MediaError, probe_media
from sc_engine.pipeline import run_pipeline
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
    MAX_REMOTE_SOURCE_BYTES,
    MAX_WEB_UPLOAD_BYTES,
    AudioWebError,
    check_web_duration,
    decode_to_analysis_wav,
    ffmpeg_available,
    safe_name,
    supported_audio_extensions,
)
from web_backend.bundle import assemble_bundle, structured_warnings
from web_backend.notation_web import build_score_map_pure, doc_from_quantized_score_map
from web_backend.timing_web import analyze_timing_web
from web_backend.transcribe_web import transcribe_audio_web

app = FastAPI(title="music-notation-extractor API", version=ENGINE_VERSION)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
# Score bundles grow with the recording length (MusicXML + report + score_doc);
# gzip keeps multi-MB JSON responses comfortably small on the wire.
app.add_middleware(GZipMiddleware, minimum_size=32768)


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
        "supported_extensions": sorted(e.lstrip(".") for e in supported_audio_extensions()),
        "decoding": "ffmpeg" if ffmpeg_available() else "soundfile+soxr",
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


def _parse_transcribe_settings(payload: dict[str, Any]) -> tuple[TranscriptionConfig, ScoreSettings]:
    """Shared settings parsing for the multipart and remote-source transcription endpoints."""
    try:
        config = TranscriptionConfig(
            backend=str(payload.get("backend") or "basic_pitch"),
            mode=str(payload.get("mode") or "solo_piano"),
            onset_threshold=float(payload.get("onset_threshold", 0.6)),
            frame_threshold=float(payload.get("frame_threshold", 0.75)),
            minimum_note_ms=float(payload.get("min_note_ms", 58.0)),
            refine_offsets=bool(payload.get("refine_offsets", True)),
        )
    except SchemaError as exc:
        raise WebHttpError(f"Invalid transcription settings: {exc}", 422) from exc
    try:
        tempo_raw = str(payload.get("tempo_bpm", "") or "")
        pickup_raw = str(payload.get("pickup_beats", "") or "")
        settings = ScoreSettings.from_dict({
            "time_signature": payload.get("time_signature") or None,
            "key": payload.get("key") or None,
            "tempo_bpm": float(tempo_raw) if tempo_raw.strip() else None,
            "pickup_beats": int(pickup_raw) if pickup_raw.strip() else None,
            "grid": int(payload.get("grid", 16)),
            "triplets": bool(payload.get("triplets", False)),
            "min_confidence": float(payload.get("min_confidence", 0.35)),
            "reduce_harmonic_bleed": bool(payload.get("reduce_harmonic_bleed", True)),
        })
    except (SchemaError, ValueError) as exc:
        raise WebHttpError(f"Invalid score settings: {exc}", 422) from exc
    return config, settings


def _transcribe_file(src: Path, filename: str, config: TranscriptionConfig, settings: ScoreSettings) -> dict[str, Any]:
    """Run the hosted pipeline on a prepared source file and return the full bundle.

    Shared by ``/api/compute/transcribe`` (direct upload) and
    ``/api/compute/transcribe-remote`` (storage URL): same probe, same duration
    window check, same pipeline, same bundle shape."""
    with tempfile.TemporaryDirectory(prefix="mne-transcribe-out-", ignore_cleanup_errors=True) as td:
        # The hosted clip-length limit, checked before any analysis work.
        try:
            check_web_duration(probe_media(src).duration_sec, filename)
        except MediaError as exc:
            raise WebHttpError(str(exc), 422) from exc
        # Like JobManager.create_job: the title is the uploaded file's stem.
        job_title = Path(filename).stem or src.stem
        out = Path(td) / "job"
        try:
            res = run_pipeline(
                src,
                out,
                config=config,
                settings=settings,
                title=job_title,
                transcribe_fn=transcribe_audio_web,
                timing_fn=analyze_timing_web,
            )
        except AudioWebError as exc:
            raise WebHttpError(exc.message, exc.status_code) from exc
        except (BackendUnavailable, MediaError, ExportError) as exc:
            raise WebHttpError(f"{type(exc).__name__}: {exc}", 422) from exc
        bundle = _bundle_from_job_dir(
            out, source_kind="detected", filename=filename, title=job_title,
            settings=settings.to_dict(), report=dict(res["report"]),
        )
        bundle["acoustic_profile"] = _read_json_if(out / "acoustic_profile.json")
        bundle["f0_contour"] = _read_json_if(out / "f0_contour.json")
    bundle["config"] = config.to_dict()
    return bundle


@app.post("/api/compute/transcribe")
async def compute_transcribe(
    file: UploadFile = File(...),
    mode: str = Form("solo_piano"),
    backend: str = Form("basic_pitch"),
    onset_threshold: float = Form(0.6),
    frame_threshold: float = Form(0.75),
    refine_offsets: bool = Form(True),
    min_note_ms: float = Form(58.0),
    min_confidence: float = Form(0.35),
    grid: int = Form(16),
    triplets: bool = Form(False),
    reduce_harmonic_bleed: bool = Form(True),
    time_signature: str = Form(""),
    key: str = Form(""),
    tempo_bpm: str = Form(""),
    pickup_beats: str = Form(""),
    title: str = Form(""),
):
    """Hosted twin of ``POST /api/jobs`` + ``sc_engine.pipeline.run_pipeline``.

    Same form fields and defaults as the local job endpoint. The desktop pipeline
    itself runs here with the hosted note detector (ONNX Basic Pitch / SwiftF0)
    and timing analysis (the librosa port) injected, so the score document, the
    MusicXML the sheet is drawn from, both MIDI files and the report are the
    desktop's own. Only if the bundled FFmpeg cannot run does it fall back to a
    soundfile decode, which is accurate but no longer bit-identical."""
    filename = file.filename or "recording.wav"
    ext = Path(filename).suffix.lower()
    if ext not in supported_audio_extensions():
        raise WebHttpError(
            f"Unsupported audio type '{ext or '(none)'}'. Supported: "
            + ", ".join(sorted(e.lstrip(".") for e in supported_audio_extensions())),
            400,
        )
    data = await file.read(MAX_WEB_UPLOAD_BYTES + 1)
    if len(data) > MAX_WEB_UPLOAD_BYTES:
        raise WebHttpError(
            "File is larger than the 4 MB hosted web upload limit. Trim the clip or use the desktop app.",
            413,
        )

    config, settings = _parse_transcribe_settings({
        "mode": mode, "backend": backend, "onset_threshold": onset_threshold,
        "frame_threshold": frame_threshold, "min_note_ms": min_note_ms,
        "refine_offsets": refine_offsets, "min_confidence": min_confidence,
        "grid": grid, "triplets": triplets, "reduce_harmonic_bleed": reduce_harmonic_bleed,
        "time_signature": time_signature, "key": key, "tempo_bpm": tempo_bpm,
        "pickup_beats": pickup_beats,
    })

    if not ffmpeg_available():
        return _transcribe_without_ffmpeg(data, filename, config, settings)

    with tempfile.TemporaryDirectory(prefix="mne-transcribe-", ignore_cleanup_errors=True) as td:
        src = Path(td) / "source" / safe_name(filename)
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_bytes(data)
        return _transcribe_file(src, filename, config, settings)


_PRIVATE_HOSTNAMES = {"localhost", "metadata", "instance-data", "metadata.google.internal"}


def _validate_remote_source_url(url: str) -> None:
    """Only public https URLs: this endpoint fetches caller-supplied links, so
    private networks, loopback and cloud metadata endpoints are blocked (SSRF guard)."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https":
        raise WebHttpError("Source URL must use https.", 400)
    host = (parsed.hostname or "").lower()
    if not host or host in _PRIVATE_HOSTNAMES or host.endswith(".local") or host.endswith(".internal"):
        raise WebHttpError("Source URL host is not allowed.", 400)
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except OSError as exc:
        raise WebHttpError(f"Source URL host could not be resolved: {host}", 400) from exc
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        if (
            ip.is_private or ip.is_loopback or ip.is_link_local
            or ip.is_reserved or ip.is_multicast or ip.is_unspecified
        ):
            raise WebHttpError("Source URL resolves to a non-public address.", 400)


def _download_remote_source(url: str, dest: Path) -> None:
    """Stream the remote source to disk, enforcing MAX_REMOTE_SOURCE_BYTES."""
    request = urllib.request.Request(url, headers={"User-Agent": "music-notation-extractor/1.1"})
    try:
        with urllib.request.urlopen(request, timeout=120) as resp:  # noqa: S310 - https + SSRF-validated host
            length = resp.headers.get("Content-Length")
            if length and int(length) > MAX_REMOTE_SOURCE_BYTES:
                raise WebHttpError("Source file exceeds the 600 MB remote-transcription download limit.", 413)
            with open(dest, "wb") as fh:
                remaining = MAX_REMOTE_SOURCE_BYTES
                while True:
                    chunk = resp.read(1024 * 1024)
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    if remaining < 0:
                        raise WebHttpError("Source file exceeds the 600 MB remote-transcription download limit.", 413)
                    fh.write(chunk)
    except WebHttpError:
        raise
    except urllib.error.HTTPError as exc:
        raise WebHttpError(
            f"Source download failed with HTTP {exc.code}. The storage link may have expired — upload the recording again.",
            400,
        ) from exc
    except urllib.error.URLError as exc:
        raise WebHttpError(f"Source download failed: {exc.reason}", 400) from exc


@app.post("/api/compute/transcribe-remote")
async def compute_transcribe_remote(request: Request):
    """Transcribe a recording already uploaded to object storage (Anna app path).

    The Anna bundle sends audio/video of any size straight to the host's object
    storage (presigned PUT — no request-body limit, no in-browser re-encoding)
    and passes the presigned read URL here. Pipeline, settings, response shape
    and the analysis-window check are identical to ``/api/compute/transcribe``;
    the media never touches Vercel's 4.5 MB request-body cap."""
    body = await _json_body(request)
    url = body.get("url")
    if not isinstance(url, str) or not url:
        raise WebHttpError("'url' must be an https link to the uploaded recording.", 400)
    filename = safe_name(str(body.get("filename") or "recording"))
    ext = Path(filename).suffix.lower()
    if ext not in supported_audio_extensions():
        raise WebHttpError(
            f"Unsupported audio type '{ext or '(none)'}'. Supported: "
            + ", ".join(sorted(e.lstrip(".") for e in supported_audio_extensions())),
            400,
        )
    _validate_remote_source_url(url)
    config, settings = _parse_transcribe_settings(body)
    with tempfile.TemporaryDirectory(prefix="mne-transcribe-remote-", ignore_cleanup_errors=True) as td:
        src = Path(td) / "source" / filename
        src.parent.mkdir(parents=True, exist_ok=True)
        _download_remote_source(url, src)
        return _transcribe_file(src, filename, config, settings)


def _read_json_if(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _read_text_if(path: Path) -> str | None:
    return path.read_text(encoding="utf-8") if path.exists() else None


def _b64_if(path: Path) -> str | None:
    return base64.b64encode(path.read_bytes()).decode("ascii") if path.exists() else None


def _bundle_from_job_dir(
    out: Path,
    *,
    source_kind: str,
    filename: str,
    title: str,
    settings: dict[str, Any],
    report: dict[str, Any],
) -> dict[str, Any]:
    """Bundle the files the desktop pipeline or importer just wrote in ``out``.

    Mirrors ``JobManager.read_score``: the document is ``score_doc.json`` when
    one was written (a native MusicXML import), otherwise the one derived from
    the score map. The MusicXML and both MIDI files are the desktop's own, and
    ``report`` and ``settings`` are those the desktop job stores."""
    previous_map = _read_json_if(out / "score_map.json")
    events_doc = _read_json_if(out / "note_events.json")
    doc_path = out / "score_doc.json"
    if (report.get("artifacts") or {}).get("score_doc") and doc_path.exists():
        doc = normalize_score_doc(_read_json_if(doc_path))
    else:
        doc = doc_from_quantized_score_map(previous_map, source_kind=source_kind, title=title)
    grid = BeatGrid.from_dict(_read_json_if(out / "beat_grid.json"))
    events = [NoteEvent.from_dict(item) for item in events_doc["events"]]
    bundle = assemble_bundle(
        doc,
        source_kind=source_kind,
        previous_map=previous_map,
        settings_dict=dict(settings),
        events_doc=events_doc,
        events=events,
        beat_grid=grid,
        title=title,
        filename=filename,
        files={
            "musicxml": _read_text_if(out / "score.musicxml"),
            "score_midi_b64": _b64_if(out / "score.mid"),
            "performance_midi_b64": _b64_if(out / "performance.mid"),
            "timing_csv": _read_text_if(out / "timing.csv"),
        },
    )
    score_warnings = structured_warnings(report)
    bundle["report"] = report
    bundle["settings"] = dict(settings)
    bundle["warnings"] = [w["message"] for w in score_warnings]
    bundle["score_warnings"] = score_warnings
    return bundle


def _transcribe_without_ffmpeg(
    data: bytes,
    filename: str,
    config: TranscriptionConfig,
    settings: ScoreSettings,
) -> dict[str, Any]:
    """Degraded path for a deployment where the bundled FFmpeg cannot execute.

    soundfile + soxr decode (WAV, MP3, FLAC, OGG), then the same hosted note
    detection, timing and the shared notation stage. Accurate, but the soxr
    resampler changes the signal slightly, so results are not bit-identical to
    the desktop's."""
    stage_times: dict[str, float] = {}
    with tempfile.TemporaryDirectory(prefix="mne-transcribe-", ignore_cleanup_errors=True) as td:
        t0 = time.perf_counter()
        analysis_wav, media_info = decode_to_analysis_wav(data, filename, td)
        stage_times["extracting"] = round(time.perf_counter() - t0, 3)
        duration_sec = media_info.duration_sec if media_info is not None else None
        if duration_sec is None:
            duration_sec = round(sf.info(str(analysis_wav)).duration, 4)
        score_title = (Path(filename).stem or "Transcription")[:200]

        try:
            acoustic_profile = analyze_acoustic_profile(analysis_wav)
        except Exception:
            acoustic_profile = None

        t0 = time.perf_counter()
        transcription = transcribe_audio_web(analysis_wav, config)
        stage_times["transcribing"] = round(time.perf_counter() - t0, 3)
        events = transcription.events

        t0 = time.perf_counter()
        grid = analyze_timing_web(
            analysis_wav,
            duration_sec,
            meter_hint=settings.time_signature,
            key_hint=settings.key,
            events=events,
        )
        stage_times["timing"] = round(time.perf_counter() - t0, 3)

        t0 = time.perf_counter()
        map_res = build_score_map_pure(
            events, grid, settings, duration_sec=duration_sec, title=score_title,
        )
        stage_times["engraving"] = round(time.perf_counter() - t0, 3)

    ev_doc = event_document(events, duration_sec=duration_sec, config=config, source_file=filename)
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

    clean_doc = doc_from_quantized_score_map(
        map_res["score_map"], source_kind="detected", title=score_title,
    )
    bundle = assemble_bundle(
        clean_doc,
        source_kind="detected",
        previous_map=map_res["score_map"],
        settings_dict=settings.to_dict(),
        events_doc=ev_doc,
        events=events,
        beat_grid=grid,
        pedal_events=transcription.pedal_events,
        title=score_title,
        filename=filename,
        extra_warnings=list(map_res["warnings"]),
        performance_midi_bpm=120.0,
    )

    # Report shaped like sc_engine.pipeline.run_pipeline's report.json.
    acoustic_warnings = list((acoustic_profile or {}).get("warnings") or [])
    notation_warnings = list(map_res["warnings"])
    report = bundle["report"]
    report["input_file"] = filename
    report["config"] = config.to_dict()
    report["python"] = platform.python_version()
    report["stages"] = dict(stage_times)
    report["timings_sec"] = dict(stage_times)
    report["total_runtime_sec"] = round(sum(stage_times.values()), 3)
    report["acoustic"] = acoustic_profile
    report["transcription"] = dict(ev_doc["transcription"])
    report["transcription_warnings"] = list(transcription.warnings)
    report["notation"] = {
        **report["notation"],
        "invariants": dict(map_res["invariants"]),
        "removed_events": len(map_res["removed_events"]),
        "written_notes": len(map_res["score_map"]["written_notes"]),
        "measures": len(map_res["score_map"]["measures"]),
        "key_used": map_res["score_map"]["key"],
        "meter_used": map_res["score_map"]["meter"],
        "bpm_used": map_res["score_map"]["bpm"],
    }
    # The pipeline report (like run_pipeline) has no "parts"; that appears on first save.
    report["notation"].pop("parts", None)
    report["notation_warnings"] = notation_warnings
    report["warnings"] = acoustic_warnings + list(transcription.warnings) + notation_warnings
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
    score_warnings = structured_warnings(report)
    bundle["report"] = report
    bundle["settings"] = settings.to_dict()
    bundle["config"] = config.to_dict()
    bundle["warnings"] = [w["message"] for w in score_warnings]
    bundle["score_warnings"] = score_warnings
    bundle["acoustic_profile"] = acoustic_profile
    bundle["f0_contour"] = transcription.f0_contour
    return bundle


@app.post("/api/compute/import")
async def compute_import(
    file: UploadFile = File(...),
    time_signature: str = Form(""),
    key: str = Form(""),
    tempo_bpm: str = Form(""),
    title: str = Form(""),
):
    """Hosted twin of ``POST /api/jobs/import`` (MIDI / MusicXML / MXL as a finished sheet).

    Runs the desktop's own importer (``sc_engine.importing.import_score_file``,
    music21) and composes the view the way ``JobManager.read_score`` does, so an
    imported file yields the same document here as in the desktop app."""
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

    # Same title rule as JobManager.create_import_job.
    import_title = str(title or Path(filename).stem).strip()[:120] or Path(filename).stem[:120]
    try:
        settings = ScoreSettings.from_dict({
            "time_signature": time_signature or None,
            "key": key or None,
            "tempo_bpm": float(tempo_bpm) if tempo_bpm.strip() else None,
            "title": title or None,
        })
    except (SchemaError, ValueError) as exc:
        raise WebHttpError(f"Invalid import settings: {exc}", 422) from exc

    with tempfile.TemporaryDirectory(prefix="mne-import-", ignore_cleanup_errors=True) as td:
        # The importer records the stored file's name in its report and events,
        # so it is written under the same safe name the local job store uses.
        out_dir = Path(td) / "job"
        src = Path(td) / "source" / safe_name(filename)
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_bytes(data)
        try:
            res = import_score_file(src, out_dir, settings=settings, title=import_title)
        except ScoreImportError as exc:
            raise WebHttpError(str(exc), 422) from exc
        except Exception as exc:
            raise WebHttpError(f"Score import failed: {type(exc).__name__}: {exc}", 422) from exc
        report = dict(res["report"])
        # The local import job keeps the importer's report and effective settings.
        bundle = _bundle_from_job_dir(
            out_dir, source_kind="import", filename=filename, title=import_title,
            settings=dict(report["settings"]), report=report,
        )
    # Any import job carries the default transcription config, as JobManager does.
    bundle["config"] = TranscriptionConfig().to_dict()
    if (report.get("artifacts") or {}).get("score_doc"):
        # A native MusicXML import is printed and drawn from its document on the
        # desktop (export_score_doc), like an edited score; only the event path
        # (MIDI) prints from the pipeline's own MusicXML with the default style.
        bundle["musicxml_source"] = "doc"
    return bundle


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
    musicxml = payload.get("musicxml")
    with tempfile.TemporaryDirectory(prefix="mne-pdf-", ignore_cleanup_errors=True) as td:
        xml_path = Path(td) / "score.musicxml"
        pdf_path = Path(td) / "score.pdf"
        if isinstance(musicxml, str) and musicxml.lstrip().startswith("<"):
            # The pipeline's own MusicXML for a score the user has not edited yet.
            # The desktop prints a fresh job from exactly this file with the
            # default style; once edited, the document is the source again.
            xml_path.write_text(musicxml, encoding="utf-8")
            write_pdf(xml_path, pdf_path)
        else:
            style = engraving_style_from_doc(doc)
            xml_path.write_text(doc_to_musicxml(doc), encoding="utf-8")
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
