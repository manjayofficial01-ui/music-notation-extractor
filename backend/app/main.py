"""music-notation-extractor FastAPI backend.

Run (development):  .venv/Scripts/python -m uvicorn app.main:app --app-dir backend --port 8000
Run (production):   build frontend (npm run build), then the same command serves frontend/dist.
"""

from __future__ import annotations

import json
import mimetypes
import shutil
import sys
import tempfile
from pathlib import Path

from fastapi import FastAPI, File, Form, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from sc_engine import __version__ as ENGINE_VERSION
from sc_engine.engraving import list_engraving_presets
from sc_engine.media import MediaError, probe_media
from sc_engine.schema import (
    SUPPORTED_KEYS,
    SUPPORTED_METERS,
    ScoreSettings,
    SchemaError,
    TranscriptionConfig,
)
from sc_engine.sargam import sargam_options, sargam_to_text
from sc_engine.score_doc import (
    ARTICULATIONS,
    CLEFS,
    DYNAMICS,
    INSTRUMENTS,
    SCORE_DOC_SCHEMA_VERSION,
    TIES,
)
from sc_engine.score_ops import list_templates
from fastapi import HTTPException

from sc_engine.transcribe import backend_status

from .config import ALLOWED_EXTENSIONS, ALLOWED_IMPORT_EXTENSIONS, FRONTEND_DIST, MAX_UPLOAD_BYTES
from .jobs import JobError, manager

app = FastAPI(title="music-notation-extractor API", version=ENGINE_VERSION)

# Local-only service: reject unexpected Host headers so a malicious web page
# cannot use DNS rebinding (evil.example -> 127.0.0.1) to reach local score APIs.
# `testserver` is only accepted when running under pytest (never in the packaged runtime).
_allowed_hosts = ["127.0.0.1", "localhost", "[::1]"]
if "pytest" in sys.modules or "PYTEST_CURRENT_TEST" in __import__("os").environ:
    _allowed_hosts.append("testserver")
app.add_middleware(TrustedHostMiddleware, allowed_hosts=_allowed_hosts)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173", "http://127.0.0.1:4173"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def security_headers_middleware(request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("X-Permitted-Cross-Domain-Policies", "none")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    response.headers.setdefault(
        "Content-Security-Policy",
        "; ".join([
            "default-src 'self'",
            # AudioWorklet addModule is governed by script-src / worker-src; WASM is
            # allowed for optional decoders, inline scripts are never permitted.
            "script-src 'self' 'wasm-unsafe-eval'",
            "worker-src 'self' blob:",
            "style-src 'self' 'unsafe-inline'",
            "img-src 'self' data: blob:",
            "media-src 'self' blob: data:",
            "font-src 'self' data:",
            "connect-src 'self'",
            "frame-src 'self' blob:",
            "frame-ancestors 'self'",
            "object-src 'none'",
            "base-uri 'self'",
            "form-action 'self'",
        ]),
    )
    return response


@app.exception_handler(JobError)
async def job_error_handler(_request, exc: JobError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})


@app.post("/api/backends/{name}/download")
def download_backend(name: str):
    """Fetch an optional model. Only the high-resolution piano checkpoint is offered."""
    if name != "bytedance_piano":
        raise HTTPException(status_code=404, detail="Unknown or non-downloadable backend")
    from sc_engine.transcribe import BackendUnavailable, ByteDancePianoBackend

    backend = ByteDancePianoBackend()
    try:
        path = backend.download() if hasattr(backend, "download") else backend.default_checkpoint()
    except BackendUnavailable as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:  # network or disk failure
        raise HTTPException(status_code=502, detail=f"Could not download the piano model: {exc}") from exc
    return {"backend": "bytedance_piano", "available": backend.available(), "path": str(path)}


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "engine_version": ENGINE_VERSION,
        "validated_scope": "solo_piano",
        "supported_modes": ["solo_piano", "indian_melody", "multi_instrument", "other_unvalidated"],
        "backends": backend_status(),
        "sargam": sargam_options(),
        "max_upload_mb": MAX_UPLOAD_BYTES // (1024 * 1024),
        "supported_meters": list(SUPPORTED_METERS),
        "supported_keys": list(SUPPORTED_KEYS),
        "supported_extensions": sorted(e.lstrip(".") for e in ALLOWED_EXTENSIONS),
        "import_extensions": sorted(e.lstrip(".") for e in ALLOWED_IMPORT_EXTENSIONS),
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
    """Template gallery plus instrument catalogue for the score editor."""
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


@app.post("/api/jobs/from-template", status_code=201)
async def create_from_template(payload: dict):
    """Create a finished, editable score job from a template (no audio needed)."""
    return manager.create_template_job(payload)


@app.get("/api/jobs")
def list_jobs():
    return {"jobs": manager.list_jobs()}


@app.post("/api/jobs", status_code=201)
async def create_job(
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
    filename = file.filename or "upload"
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise JobError(
            f"Unsupported file type '{ext or '(none)'}'. Supported: "
            + ", ".join(sorted(e.lstrip(".") for e in ALLOWED_EXTENSIONS))
        )
    try:
        config = TranscriptionConfig(
            backend=backend, mode=mode, onset_threshold=onset_threshold,
            frame_threshold=frame_threshold, minimum_note_ms=min_note_ms, refine_offsets=refine_offsets,
        )
    except SchemaError as exc:
        raise JobError(f"Invalid transcription settings: {exc}")
    try:
        settings = ScoreSettings.from_dict({
            "time_signature": time_signature or None,
            "key": key or None,
            "tempo_bpm": float(tempo_bpm) if tempo_bpm.strip() else None,
            "pickup_beats": int(pickup_beats) if pickup_beats.strip() else None,
            "grid": int(grid),
            "triplets": bool(triplets),
            "min_confidence": float(min_confidence),
            "reduce_harmonic_bleed": bool(reduce_harmonic_bleed),
        })
    except (SchemaError, ValueError) as exc:
        raise JobError(f"Invalid score settings: {exc}")

    tmp_dir = Path(tempfile.mkdtemp(prefix="sscribe-upload-"))
    tmp_path = tmp_dir / Path(filename).name
    size = 0
    try:
        with open(tmp_path, "wb") as fh:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise JobError(f"File is larger than the {MAX_UPLOAD_BYTES // (1024 * 1024)} MB upload limit.", 413)
                fh.write(chunk)
        if size == 0:
            raise JobError("The uploaded file is empty (0 bytes).")
        try:
            probe_media(tmp_path)
        except MediaError as exc:
            raise JobError(str(exc), 422)
        job = manager.create_job(
            filename=filename, source_path=tmp_path, config=config, settings=settings,
            size_bytes=size, media_type=file.content_type,
        )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    return job


@app.post("/api/jobs/import", status_code=201)
async def import_score(
    file: UploadFile = File(...),
    time_signature: str = Form(""),
    key: str = Form(""),
    tempo_bpm: str = Form(""),
    title: str = Form(""),
):
    """Import an existing MIDI or MusicXML score as a finished sheet job."""
    filename = file.filename or "score"
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_IMPORT_EXTENSIONS:
        raise JobError(
            f"Unsupported score file type '{ext or '(none)'}'. Supported: "
            + ", ".join(sorted(e.lstrip(".") for e in ALLOWED_IMPORT_EXTENSIONS))
        )
    try:
        settings = ScoreSettings.from_dict({
            "time_signature": time_signature or None,
            "key": key or None,
            "tempo_bpm": float(tempo_bpm) if tempo_bpm.strip() else None,
            "title": title or None,
        })
    except (SchemaError, ValueError) as exc:
        raise JobError(f"Invalid import settings: {exc}")
    tmp_dir = Path(tempfile.mkdtemp(prefix="sscribe-import-"))
    tmp_path = tmp_dir / Path(filename).name
    size = 0
    try:
        with open(tmp_path, "wb") as fh:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise JobError(f"File is larger than the {MAX_UPLOAD_BYTES // (1024 * 1024)} MB upload limit.", 413)
                fh.write(chunk)
        if size == 0:
            raise JobError("The uploaded score file is empty (0 bytes).")
        job = manager.create_import_job(
            filename=filename,
            source_path=tmp_path,
            settings=settings,
            size_bytes=size,
            media_type=file.content_type,
            title=title or None,
        )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    return job


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    return manager.get_job(job_id)


@app.get("/api/jobs/{job_id}/events")
def get_events(job_id: str):
    return manager.read_events(job_id)


@app.get("/api/jobs/{job_id}/sargam")
def get_sargam(job_id: str, sa: str = "auto", thaat: str = "auto", format: str = "json"):
    """Sa Re Ga Ma view of the current score. Sa and scale are query overrides."""
    doc = manager.sargam(job_id, sa=sa, thaat=thaat)
    if format == "text":
        return PlainTextResponse(
            sargam_to_text(doc),
            media_type="text/plain; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="music-notation-extractor-sargam.txt"'},
        )
    if format != "json":
        raise JobError("Unsupported Sargam format. Use 'json' or 'text'.")
    return doc


@app.post("/api/jobs/{job_id}/reengrave")
async def reengrave(job_id: str, payload: dict):
    result = manager.reengrave(job_id, payload)
    return result


@app.get("/api/jobs/{job_id}/score")
def get_score(job_id: str):
    """Editable score document, score map view and playback timeline."""
    return manager.read_score(job_id)


@app.put("/api/jobs/{job_id}/score")
async def put_score(job_id: str, payload: dict):
    """Replace the score document and regenerate MusicXML, PDF, MIDI and score map."""
    return manager.save_score(job_id, payload)


@app.get("/api/jobs/{job_id}/engraved")
def engraved_pages(job_id: str):
    """Page-accurate SVG proof of the printable score (same source as PDF)."""
    return manager.engraved_pages(job_id)


@app.post("/api/jobs/{job_id}/score/ops")
async def score_ops(job_id: str, payload: dict):
    """Apply atomic notation edit operations (add/delete/edit written notes, marks, measures...)."""
    return manager.apply_score_ops(job_id, payload)


@app.get("/api/jobs/{job_id}/theory-check")
def get_theory_check(job_id: str):
    """Re-check a job's current score against music theory and notation rules."""
    return manager.theory_check(job_id, {})


@app.post("/api/jobs/{job_id}/theory-check")
async def post_theory_check(job_id: str, payload: dict | None = None):
    """Re-check (and optionally auto-fix/persist) a score's music-theory compliance."""
    return manager.theory_check(job_id, payload or {})


@app.post("/api/theory-check")
async def post_stateless_theory_check(payload: dict):
    """Stateless theory check / safe auto-fix on a supplied score_doc or MusicXML string."""
    return manager.theory_check_stateless(payload)


@app.get("/api/jobs/{job_id}/harmony")
def get_harmony(job_id: str):
    """Extended harmonic, Roman-numeral, cadence, modulation, NCT & counterpoint analysis."""
    from sc_engine.harmony import analyze_harmony

    score_payload = manager.read_score(job_id)
    return analyze_harmony(score_payload["score_doc"])


@app.get("/api/jobs/{job_id}/indian")
def get_indian(job_id: str, sa: str = "auto"):
    """Shruti, ornament (meend/gamaka/andolan/kan), tala and raga candidate analysis."""
    from sc_engine.indian_classical import analyze_indian_classical

    job_dir = manager._job_dir(job_id)
    if not job_dir.exists():
        raise JobError("Job not found", status_code=404)
    score_map_path = job_dir / "score_map.json"
    if not score_map_path.exists():
        raise JobError("Score map not available", status_code=404)
    smap = json.loads(score_map_path.read_text(encoding="utf-8"))
    f0 = json.loads((job_dir / "f0_contour.json").read_text(encoding="utf-8")) if (job_dir / "f0_contour.json").exists() else None
    wav_p = str(job_dir / "analysis.wav") if (job_dir / "analysis.wav").exists() else None
    return analyze_indian_classical(smap, f0_contour=f0, wav_path=wav_p, sa=sa)


@app.get("/api/jobs/{job_id}/acoustic")
def get_acoustic(job_id: str):
    """Acoustic recording diagnostics (SNR, clipping, rumble, RT proxy, warnings)."""
    job_dir = manager._job_dir(job_id)
    prof_path = job_dir / "acoustic_profile.json"
    if prof_path.exists():
        return json.loads(prof_path.read_text(encoding="utf-8"))
    wav_path = job_dir / "analysis.wav"
    if not wav_path.exists():
        raise JobError("No audio available for this job", status_code=404)
    from sc_engine.acoustics import analyze_acoustic_profile

    return analyze_acoustic_profile(wav_path)


@app.get("/api/jobs/{job_id}/interop")
def get_interop(job_id: str):
    """Run MusicXML/MXL/music21/verovio interoperability checks on the current score."""
    from sc_engine.interop import probe_external_editors, verify_score_interop

    score_payload = manager.read_score(job_id)
    rep = verify_score_interop(score_payload["score_doc"], name=job_id)
    rep["external_editors"] = probe_external_editors()
    return rep


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    return manager.cancel_job(job_id)


@app.post("/api/jobs/{job_id}/retry")
def retry_job(job_id: str):
    return manager.retry_job(job_id)


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: str):
    return manager.delete_job(job_id)


@app.get("/api/jobs/{job_id}/files/{kind}")
def download_artifact(job_id: str, kind: str):
    path, media_type, download_name = manager.artifact_path(job_id, kind)
    return FileResponse(path, media_type=media_type, filename=download_name)


@app.get("/api/jobs/{job_id}/media")
def stream_media(job_id: str):
    path, media_type = manager.media_path(job_id)
    return FileResponse(path, media_type=media_type)


# ---- Optional: serve the built frontend (production preview) ----------------
# Explicit MIME overrides avoid Windows registry mimetypes quirks (and ensure
# .sf2 / worklet .js files always carry types Chromium's AudioWorklet accepts).
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/javascript", ".mjs")
mimetypes.add_type("application/wasm", ".wasm")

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
}


def _static_media_type(path: Path) -> str:
    return _STATIC_MEDIA_TYPES.get(path.suffix.lower()) or mimetypes.guess_type(str(path))[0] or "application/octet-stream"


if (FRONTEND_DIST / "index.html").exists():
    for mount_name in ("soundfonts", "worklets", "assets"):
        mount_dir = FRONTEND_DIST / mount_name
        if mount_dir.is_dir():
            app.mount(f"/{mount_name}", StaticFiles(directory=str(mount_dir)), name=mount_name)

    spa_root = FRONTEND_DIST.resolve()
    spa_index = (spa_root / "index.html").resolve()

    @app.get("/{full_path:path}")
    def spa(full_path: str):
        if full_path.startswith("api/"):
            return JSONResponse(status_code=404, content={"detail": "Not found"})
        if full_path:
            candidate = (spa_root / full_path).resolve()
            # Containment check after resolving symlinks and '..' segments blocks
            # path traversal outside the built frontend directory.
            if (
                candidate.is_relative_to(spa_root)
                and candidate.is_file()
                and not any(part.startswith(".") for part in candidate.relative_to(spa_root).parts)
            ):
                return FileResponse(candidate, media_type=_static_media_type(candidate))
        return FileResponse(spa_index, media_type="text/html; charset=utf-8")
