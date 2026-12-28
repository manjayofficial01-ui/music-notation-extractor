"""Hosted (Vercel) app: the root ``app.py`` driven the way ``frontend/src/webApi.ts`` drives it.

The name ``app`` already belongs to the backend package, so the root file is loaded
under its own module name. End-to-end parity with the desktop is measured by
``scripts/test_web_parity.py``; these tests pin the guarantees that make it hold:
the desktop pipeline and importer run on the hosted side, their own MusicXML and
MIDI files are what the client receives, and the hosted-only limits are enforced.
"""

from __future__ import annotations

import base64
import builtins
import importlib.util
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from music21 import chord, key, meter, note, stream, tempo

import app.main  # noqa: F401  (the backend package owns the module name "app")

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from web_backend.audio_web import MAX_WEB_UPLOAD_BYTES, ffmpeg_available  # noqa: E402
from web_backend.basic_pitch_web import MODEL_PATH  # noqa: E402

AUDIO = ROOT / "engine" / "fixtures" / "eval" / "eval_01_minuet_c.wav"
# The multipart the upload panel sends (App.tsx handleUpload, webApi.ts postTranscribe).
UPLOAD_FORM = {"mode": "solo_piano", "backend": "basic_pitch", "refine_offsets": "true", "min_confidence": "0.35", "grid": "16", "triplets": "false"}
DESKTOP_AUDIO_EXTENSIONS = {"wav", "mp3", "flac", "m4a", "ogg", "mp4", "mov", "mkv", "webm"}


def _load_hosted_module():
    spec = importlib.util.spec_from_file_location("mne_vercel_app", ROOT / "app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def hosted():
    with TestClient(_load_hosted_module().app, base_url="http://127.0.0.1:8000") as client:
        yield client


@pytest.fixture(scope="module")
def transcribed(hosted):
    if not MODEL_PATH.exists():
        pytest.skip("hosted ONNX model is not installed")
    if not AUDIO.exists():
        pytest.skip("engine fixtures are not checked out")
    with AUDIO.open("rb") as fh:
        res = hosted.post("/api/compute/transcribe", files={"file": (AUDIO.name, fh, "audio/wav")}, data=UPLOAD_FORM)
    assert res.status_code == 200, res.text[:400]
    return res.json()


def _score() -> stream.Score:
    score = stream.Score()
    part = stream.Part()
    measure = stream.Measure(number=1)
    measure.insert(0, meter.TimeSignature("3/4"))
    measure.insert(0, tempo.MetronomeMark(number=90))
    measure.insert(0, key.Key("G"))
    measure.append(note.Note("G4", quarterLength=1))
    measure.append(chord.Chord(["B4", "D5"], quarterLength=2))
    part.append(measure)
    score.append(part)
    return score


def _import(hosted, tmp_path: Path, fmt: str, **form: str):
    path = tmp_path / f"import.{fmt}"
    _score().write(fmt, fp=str(path))
    return hosted.post("/api/compute/import", files={"file": (path.name, path.read_bytes(), "application/octet-stream")}, data=form)


# ---- health and templates --------------------------------------------------------------


def test_health_describes_the_desktop_stack(hosted):
    data = hosted.get("/api/health").json()
    assert data["status"] == "ok"
    assert data["deployment"] == "vercel-serverless"
    # The bundled FFmpeg is what makes hosted decoding bit-identical.
    assert data["decoding"] == ("ffmpeg" if ffmpeg_available() else "soundfile+soxr")
    if ffmpeg_available():
        assert DESKTOP_AUDIO_EXTENSIONS <= set(data["supported_extensions"])
    assert data["import_extensions"] == ["mid", "midi", "musicxml", "mxl", "xml"]


def test_templates_and_from_template(hosted):
    templates = hosted.get("/api/templates").json()["templates"]
    assert templates
    res = hosted.post("/api/compute/from-template", json={"template_id": templates[0]["id"], "title": "Web template"})
    assert res.status_code == 200, res.text
    bundle = res.json()
    assert bundle["score_doc"]["title"] == "Web template"
    assert bundle["report"]["kind"] == "template"
    # Like a desktop template job: no recorded performance to export.
    assert bundle["performance_midi_b64"] is None


# ---- transcription ----------------------------------------------------------------------


def _engine_version(client):
    return client.get("/api/health").json()["engine_version"]


def test_transcribe_runs_the_desktop_pipeline(hosted, transcribed):
    bundle = transcribed
    # The desktop pipeline report, verbatim (it carries no "kind"; imports and templates do).
    assert "kind" not in bundle["report"]
    assert bundle["report"]["engine_version"] == _engine_version(hosted)
    assert set(bundle["report"]["stages"]) == {"extracting", "transcribing", "timing", "engraving", "exporting"}
    # The notation file is the desktop's own (music21 export), not a re-serialization
    # of the document, so the hosted sheet and print match the desktop's.
    assert bundle["musicxml_source"] == "pipeline"
    assert "<software>music21" in bundle["musicxml"]
    for name in ("score_midi_b64", "performance_midi_b64"):
        assert base64.b64decode(bundle[name]).startswith(b"MThd")
    assert bundle["beat_grid"]["method"] == "librosa_dynamic_beat"
    assert bundle["report"]["transcription"]["backend"] == "basic_pitch"
    # Job-level fields, as the local job store records them.
    assert bundle["config"]["backend"] == "basic_pitch" and bundle["config"]["mode"] == "solo_piano"
    assert bundle["settings"] == bundle["report"]["settings"]
    assert bundle["events_doc"]["events"]
    assert bundle["score_map"]["written_notes"] and bundle["score_doc"]["parts"][0]["measures"]


def test_transcribe_rejects_bad_uploads(hosted):
    res = hosted.post("/api/compute/transcribe", files={"file": ("clip.xyz", b"\0", "application/octet-stream")})
    assert res.status_code == 400
    res = hosted.post("/api/compute/transcribe", files={"file": ("empty.wav", b"", "audio/wav")})
    assert res.status_code == 422
    res = hosted.post(
        "/api/compute/transcribe",
        files={"file": ("big.wav", b"\0" * (MAX_WEB_UPLOAD_BYTES + 1), "audio/wav")},
    )
    assert res.status_code == 413


# ---- score import ------------------------------------------------------------------------


def test_midi_import_runs_the_desktop_importer(hosted, tmp_path):
    res = _import(hosted, tmp_path, "midi")
    assert res.status_code == 200, res.text
    bundle = res.json()
    assert bundle["report"]["kind"] == "import"
    assert bundle["report"]["transcription"]["model"] == "music21 score import (MIDI)"
    # MIDI takes the event path: music21's own notation file and Performance MIDI
    # from the file's timing at its tempo.
    assert bundle["musicxml_source"] == "pipeline"
    assert "<software>music21" in bundle["musicxml"]
    assert base64.b64decode(bundle["performance_midi_b64"]).startswith(b"MThd")
    assert bundle["settings"] == bundle["report"]["settings"]
    assert bundle["settings"]["key"] == "G major" and bundle["settings"]["time_signature"] == "3/4"
    # Any import job carries the default transcription config, as JobManager does.
    assert bundle["config"]["mode"] == "solo_piano"
    assert bundle["events_doc"]["events"]


def test_musicxml_import_keeps_the_native_document(hosted, tmp_path):
    res = _import(hosted, tmp_path, "musicxml")
    assert res.status_code == 200, res.text
    bundle = res.json()
    assert bundle["report"]["artifacts"]["score_doc"] == "score_doc.json"
    # A native MusicXML import is printed and drawn from its document on the desktop too.
    assert bundle["musicxml_source"] == "doc"
    assert bundle["score_doc"]["key"] == "G major"


def test_import_honours_hints_and_rejects_bad_files(hosted, tmp_path):
    res = _import(hosted, tmp_path, "midi", key="F major", time_signature="4/4", title="Hinted")
    assert res.status_code == 200, res.text
    bundle = res.json()
    assert bundle["settings"]["key"] == "F major" and bundle["settings"]["time_signature"] == "4/4"
    assert bundle["score_doc"]["title"] == "Hinted"

    res = hosted.post("/api/compute/import", files={"file": ("score.mid", b"not a midi file", "audio/midi")})
    assert res.status_code == 422
    res = hosted.post("/api/compute/import", files={"file": ("score.txt", b"x", "text/plain")})
    assert res.status_code == 400


# ---- what the Studio does with a finished score --------------------------------------------


def test_pdf_and_engraved_pages(hosted, transcribed):
    doc = transcribed["score_doc"]
    res = hosted.post("/api/compute/engraved", json={"score_doc": doc})
    assert res.status_code == 200, res.text
    assert res.json()["pages"] and res.json()["page_count"] == len(res.json()["pages"])
    # A fresh job prints from the pipeline's own MusicXML; an edited one from the document.
    res = hosted.post("/api/compute/pdf", json={"score_doc": doc, "musicxml": transcribed["musicxml"]})
    assert res.status_code == 200 and res.content[:5] == b"%PDF-"
    res = hosted.post("/api/compute/pdf", json={"score_doc": doc})
    assert res.status_code == 200 and res.content[:5] == b"%PDF-"


def test_ops_and_theory_check(hosted, transcribed):
    doc = transcribed["score_doc"]
    pitched = next(
        n for m in doc["parts"][0]["measures"] for v in m["voices"] for n in v["notes"] if not n.get("rest")
    )
    res = hosted.post("/api/compute/ops", json={
        "score_doc": doc,
        "ops": [{"op": "set_pitch", "note_id": pitched["id"], "pitch": 60}, {"op": "set_metadata", "title": "Edited on the web"}],
        "source_kind": "detected",
        "previous_score_map": transcribed["score_map"],
        "previous_report": transcribed["report"],
        "events_doc": transcribed["events_doc"],
        "beat_grid": transcribed["beat_grid"],
    })
    assert res.status_code == 200, res.text
    edited = res.json()
    assert edited["score_doc"]["title"] == "Edited on the web"
    # After an edit the document is the source of the notation file again.
    assert edited["musicxml_source"] == "doc"
    assert "music21" not in edited["musicxml"]

    res = hosted.post("/api/compute/theory", json={"score_doc": edited["score_doc"]})
    assert res.status_code == 200, res.text
    assert res.json()["report"]
    # An invalid operation is rejected without changing the score.
    res = hosted.post("/api/compute/ops", json={"score_doc": doc, "ops": [{"op": "add_note", "measure": 1, "onset_q": 0, "dur_q": 0.3125, "pitch": 60}]})
    assert res.status_code == 422


def test_sargam_and_bundled_sargam_text(hosted, transcribed):
    res = hosted.post("/api/compute/sargam", json={"score_map": transcribed["score_map"]})
    assert res.status_code == 200, res.text
    assert res.json()["sargam"] and res.json()["text"]


# Packages that ship with the desktop but not with the hosted function (requirements.txt).
DESKTOP_ONLY = ("librosa", "basic_pitch", "tensorflow", "torch", "numba", "resampy", "sklearn", "piano_transcription_inference")


def _pruned_packages() -> tuple[str, ...]:
    """What scripts/prune_hosted_site.py deletes from the Vercel bundle, as import names.

    Vercel bundles every installed file under 500 MB, so the build removes music21's plotting
    stack and helpers that no hosted code path imports. Reading the list from the script keeps
    this test honest about whatever it deletes."""
    spec = importlib.util.spec_from_file_location("prune_hosted_site", ROOT / "scripts" / "prune_hosted_site.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return tuple(name.replace("/", ".") for name in module.PACKAGES)


# Neither installed (desktop-only) nor present in the bundle (pruned): unimportable on Vercel.
UNAVAILABLE_ON_HOSTED = DESKTOP_ONLY + _pruned_packages()


@contextmanager
def desktop_packages_unavailable():
    """Make everything unavailable on Vercel unimportable, as it is there."""
    saved = {name: mod for name, mod in sys.modules.items() if name.split(".")[0] in DESKTOP_ONLY or name in UNAVAILABLE_ON_HOSTED}
    for name in saved:
        del sys.modules[name]
    real_import = builtins.__import__

    def guarded(name, *args, **kwargs):
        if name in UNAVAILABLE_ON_HOSTED or name.split(".")[0] in DESKTOP_ONLY:
            raise ImportError(f"{name} is not installed on the hosted function")
        return real_import(name, *args, **kwargs)

    builtins.__import__ = guarded
    try:
        yield
    finally:
        builtins.__import__ = real_import
        sys.modules.update(saved)


def _prune_module():
    spec = importlib.util.spec_from_file_location("prune_hosted_site", ROOT / "scripts" / "prune_hosted_site.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_prune_patches_music21_init_for_removed_omr(tmp_path):
    """Pruning music21/omr must also patch the eager ``from music21 import omr`` line.

    music21's __init__ imports omr at start-up; once the package is deleted, that line
    breaks every music21 import on the hosted function with a partially-initialized
    module ImportError (observed as a 500 on /api/compute/transcribe)."""
    module = _prune_module()
    site = tmp_path / "site-packages"
    pkg = site / "music21"
    pkg.mkdir(parents=True)
    omr = pkg / "omr"
    omr.mkdir()
    (omr / "__init__.py").write_text("# optical recognition data\n", encoding="utf-8")
    (pkg / "__init__.py").write_text(
        "from music import base  # noqa: E402\nfrom music21 import omr  # noqa: E402\nfrom music21 import stream  # noqa: E402\n",
        encoding="utf-8",
    )
    removed = module.prune(site)
    assert removed > 0
    assert not omr.exists()
    text = (pkg / "__init__.py").read_text(encoding="utf-8")
    assert "from music21 import omr" not in text
    assert "from music21 import stream" in text
    assert "from music import base" in text

    # An init without the omr line stays byte-identical through the prune.
    (pkg / "__init__.py").write_text("from music21 import stream  # noqa: E402\n", encoding="utf-8")
    module.prune(site)
    assert (pkg / "__init__.py").read_text(encoding="utf-8") == "from music21 import stream  # noqa: E402\n"


def test_needs_only_the_hosted_dependencies(hosted, tmp_path):
    """A full transcription and import with everything unavailable on Vercel unimportable.

    librosa, TensorFlow and basic_pitch are installed in this environment, which would
    hide a lazy import of them inside the shared engine; so are matplotlib and the other
    packages the Vercel build prunes (scripts/prune_hosted_site.py). Neither can be
    imported on Vercel, so the stages that used them are injected or ported, the rest
    never needed them, and this keeps both true."""
    if not MODEL_PATH.exists() or not AUDIO.exists():
        pytest.skip("hosted ONNX model or engine fixtures are not installed")
    with desktop_packages_unavailable():
        with AUDIO.open("rb") as fh:
            res = hosted.post("/api/compute/transcribe", files={"file": (AUDIO.name, fh, "audio/wav")}, data=UPLOAD_FORM)
        assert res.status_code == 200, res.text[:400]
        bundle = res.json()
        # The stages the pipeline wraps in try/except must not have degraded silently.
        assert bundle["report"]["acoustic"]
        for export in ("score_midi", "pdf", "performance_midi", "musicxml"):
            assert bundle["report"]["exports"][export]["ok"], export
        assert base64.b64decode(bundle["performance_midi_b64"]).startswith(b"MThd")
        assert base64.b64decode(bundle["score_midi_b64"]).startswith(b"MThd")
        assert bundle["musicxml_source"] == "pipeline"
        for fmt in ("mid", "musicxml"):
            assert _import(hosted, tmp_path, fmt).status_code == 200, fmt
        assert not [name for name in sys.modules if name.split(".")[0] in DESKTOP_ONLY or name in UNAVAILABLE_ON_HOSTED]


# ---- Remote-source transcription (Anna path) ---------------------------------


def test_remote_url_validation(hosted):
    m = _load_hosted_module()
    # http is refused; private/loopback/metadata hosts are refused even over https.
    with pytest.raises(m.WebHttpError) as http_err:
        m._validate_remote_source_url("http://r2.cloudflarestorage.com/x")
    assert "https" in http_err.value.message
    for bad in (
        "https://localhost/x",
        "https://127.0.0.1/x",
        "https://10.1.2.3/x",
        "https://192.168.1.4/x",
        "https://169.254.169.254/latest/meta-data",
        "https://metadata.google.internal/computeMetadata/v1",
        "https://internal.host.example:443/x",
    ):
        with pytest.raises(m.WebHttpError):
            m._validate_remote_source_url(bad)


def test_remote_endpoint_rejects_bad_payloads(hosted):
    res = hosted.post("/api/compute/transcribe-remote", json={"filename": "clip.wav"})
    assert res.status_code == 400
    assert "url" in res.json()["detail"]
    res = hosted.post("/api/compute/transcribe-remote", json={"url": "http://r2.example.com/x", "filename": "clip.wav"})
    assert res.status_code == 400
    res = hosted.post(
        "/api/compute/transcribe-remote",
        json={"url": "https://r2.example.com/x", "filename": "clip.exe"},
    )
    assert res.status_code == 400
    assert "Unsupported audio type" in res.json()["detail"]


def test_remote_endpoint_transcribes_public_https_source(hosted):
    """The full Anna path: a presigned-style public https URL is downloaded and analyzed."""
    if not MODEL_PATH.exists():
        pytest.skip("hosted ONNX model is not installed")
    if not AUDIO.exists():
        pytest.skip("engine fixtures are not checked out")
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    payload = AUDIO.read_bytes()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    # The SSRF guard blocks loopback, so serve the fixture over a real local
    # server and bypass only the host guard for this trusted test URL.
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    try:
        module = _load_hosted_module()
        real_validate = module._validate_remote_source_url
        module._validate_remote_source_url = lambda url: real_validate("https://r2.cloudflarestorage.com/ok")
        try:
            with TestClient(module.app, base_url="http://127.0.0.1:8000") as client:
                res = client.post(
                    "/api/compute/transcribe-remote",
                    json={"url": f"http://127.0.0.1:{port}/{AUDIO.name}", "filename": AUDIO.name, **UPLOAD_FORM},
                )
        finally:
            module._validate_remote_source_url = real_validate
        assert res.status_code == 200, res.text[:400]
        bundle = res.json()
        assert bundle["score_doc"]["title"]
    finally:
        server.shutdown()
