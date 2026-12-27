"""Job store and background runner for the ScoreScribe API.

Jobs are stored on local disk under data/jobs/<id>/ (job.json + artifacts).
One background worker executes jobs in order; cancellation is cooperative and
takes effect at the next stage boundary (model inference itself is not
interrupted mid-stage and the UI says so).
"""

from __future__ import annotations

import json
import re
import shutil
import threading
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sc_engine import __version__ as ENGINE_VERSION
from sc_engine.engraving import engraving_style_from_doc, preflight_score_doc
from sc_engine.export import musicxml_to_svg_pages
from sc_engine.importing import ScoreImportError, import_score_file
from sc_engine.pipeline import PipelineCancelled, reengrave_score, run_pipeline
from sc_engine.sargam import SargamError, build_sargam
from sc_engine.schema import (
    BeatGrid,
    NoteEvent,
    ScoreSettings,
    SchemaError,
    TranscriptionConfig,
    validate_events,
)
from sc_engine.score_doc import (
    MAX_DOC_BYTES,
    ScoreDocError,
    build_timeline,
    events_from_doc,
    export_score_doc,
    normalize_score_doc,
    score_map_from_doc,
    validate_score_doc,
    validate_score_doc_strict,
)
from sc_engine.score_ops import apply_ops, doc_from_score_map, template_doc
from sc_engine.score_xml import doc_to_musicxml
from sc_engine.theory_check import (
    TheoryCheckError,
    autofix_musicxml_theory,
    autofix_score_theory,
    check_musicxml_theory,
    check_score_theory,
)
from sc_engine.transcribe import BackendUnavailable

from .config import ARTIFACTS, JOBS_DIR, STAGE_LABELS, STAGE_ORDER, STAGE_WEIGHTS


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def safe_name(name: str) -> str:
    name = Path(name or "input").name
    cleaned = re.sub(r"[^A-Za-z0-9._ -]+", "_", name).strip(" .")
    return cleaned[:120] or "input"


def _count_written_notes(doc: dict[str, Any]) -> int:
    total = 0
    for part in doc.get("parts", []):
        for measure in part.get("measures", []):
            for voice in measure.get("voices", []):
                for note in voice.get("notes", []):
                    if not note.get("rest"):
                        total += 1
    return total


def _source_kind_for(job: dict[str, Any]) -> str:
    kind = job.get("source_kind")
    if kind in ("import", "template"):
        return str(kind)
    if (job.get("report") or {}).get("kind") == "import":
        return "import"
    return "detected"


class JobError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class JobManager:
    def __init__(self) -> None:
        JOBS_DIR.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sscribe-worker")
        self._jobs: dict[str, dict[str, Any]] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._load_existing()

    # ---- persistence -------------------------------------------------------
    def _job_dir(self, job_id: str) -> Path:
        return JOBS_DIR / job_id

    def _job_file(self, job_id: str) -> Path:
        return self._job_dir(job_id) / "job.json"

    def _save_job(self, job: dict[str, Any]) -> None:
        job["updated_utc"] = utc_now()
        path = self._job_file(job["id"])
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(job, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)

    def _load_existing(self) -> None:
        for job_dir in JOBS_DIR.iterdir():
            if not job_dir.is_dir():
                continue
            jf = job_dir / "job.json"
            if not jf.exists():
                continue
            try:
                job = json.loads(jf.read_text(encoding="utf-8"))
            except Exception:
                continue
            if job.get("status") in ("queued", "running", "cancelling"):
                job["status"] = "error"
                job["error"] = "Server restarted while this job was running. Use Retry to run it again."
                job["stage"] = None
                states = job.get("stage_states") or {}
                for stage_name, stage_status in list(states.items()):
                    if stage_status == "active":
                        states[stage_name] = "failed"
                job["stage_states"] = states
                job["message"] = "Interrupted by server restart"
                self._save_job(job)
            self._jobs[job["id"]] = job

    # ---- queries -----------------------------------------------------------
    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            jobs = [self.public_job(j) for j in self._jobs.values()]
        jobs.sort(key=lambda j: j.get("created_utc", ""), reverse=True)
        return jobs

    def get_job(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise JobError("Job not found.", 404)
            return self.public_job(job)

    def raw_job(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise JobError("Job not found.", 404)
            return dict(job)

    def public_job(self, job: dict[str, Any]) -> dict[str, Any]:
        out = {k: v for k, v in job.items() if not k.startswith("_")}
        out["stages"] = [
            {
                "id": s,
                "label": STAGE_LABELS.get(s, s),
                "status": job.get("stage_states", {}).get(s, "pending"),
            }
            for s in STAGE_ORDER
        ]
        return out

    # ---- create / run ------------------------------------------------------
    def create_job(
        self,
        *,
        filename: str,
        source_path: Path,
        config: TranscriptionConfig,
        settings: ScoreSettings,
        size_bytes: int,
        media_type: str | None,
    ) -> dict[str, Any]:
        job_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        job_dir = self._job_dir(job_id)
        job_dir.mkdir(parents=True, exist_ok=True)
        # Move source into job dir (source/ folder).
        src_dir = job_dir / "source"
        src_dir.mkdir(exist_ok=True)
        dest = src_dir / safe_name(filename)
        shutil.move(str(source_path), str(dest))
        title = Path(filename).stem
        now = utc_now()
        job = {
            "id": job_id,
            "title": title,
            "filename": Path(filename).name,
            "stored_source": dest.name,
            "media_type": media_type,
            "size_bytes": size_bytes,
            "created_utc": now,
            "updated_utc": now,
            "status": "queued",
            "stage": None,
            "stage_progress": 0.0,
            "progress": 0.0,
            "message": "Queued",
            "error": None,
            "config": config.to_dict(),
            "settings": settings.to_dict(),
            "stage_states": {s: "pending" for s in STAGE_ORDER},
            "artifacts": {},
            "report": None,
            "runtime_sec": None,
            "revision": 0,
        }
        with self._lock:
            self._jobs[job_id] = job
            self._cancel_events[job_id] = threading.Event()
            self._save_job(job)
        self._executor.submit(self._run_job, job_id)
        return self.public_job(job)

    def create_import_job(
        self,
        *,
        filename: str,
        source_path: Path,
        settings: ScoreSettings,
        size_bytes: int,
        media_type: str | None,
        title: str | None = None,
    ) -> dict[str, Any]:
        """Import a MIDI/MusicXML file as a finished job (no audio pipeline)."""
        job_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        job_dir = self._job_dir(job_id)
        job_dir.mkdir(parents=True, exist_ok=True)
        src_dir = job_dir / "source"
        src_dir.mkdir(exist_ok=True)
        dest = src_dir / safe_name(filename)
        shutil.move(str(source_path), str(dest))
        title = str(title or Path(filename).stem).strip()[:120] or Path(filename).stem[:120]
        try:
            res = import_score_file(dest, job_dir, settings=settings, title=title)
        except ScoreImportError as exc:
            shutil.rmtree(job_dir, ignore_errors=True)
            raise JobError(str(exc), 422) from exc
        except Exception as exc:  # noqa: BLE001
            shutil.rmtree(job_dir, ignore_errors=True)
            raise JobError(f"Score import failed: {type(exc).__name__}: {exc}", 422) from exc
        report = res.get("report", {})
        now = utc_now()
        job = {
            "id": job_id,
            "title": title,
            "filename": Path(filename).name,
            "stored_source": dest.name,
            "media_type": media_type,
            "size_bytes": size_bytes,
            "created_utc": now,
            "updated_utc": now,
            "status": "done",
            "stage": "done",
            "stage_progress": 1.0,
            "progress": 1.0,
            "message": "Imported score ready",
            "error": None,
            "config": TranscriptionConfig().to_dict(),
            "settings": report.get("settings") or settings.to_dict(),
            "stage_states": {s: "done" for s in STAGE_ORDER},
            "artifacts": res.get("artifacts", {}),
            "report": report,
            "runtime_sec": report.get("total_runtime_sec"),
            "revision": 0,
            "source_kind": "import",
        }
        with self._lock:
            self._jobs[job_id] = job
            self._cancel_events[job_id] = threading.Event()
            self._save_job(job)
        return self.public_job(job)

    def create_template_job(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Create a finished, editable job from a score template (no audio)."""
        if not isinstance(payload, dict):
            raise JobError("Template request must be an object.")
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
        except ScoreDocError as exc:
            raise JobError(str(exc), 422) from exc
        except (TypeError, ValueError) as exc:
            raise JobError(f"Invalid template options: {exc}") from exc

        job_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        job_dir = self._job_dir(job_id)
        job_dir.mkdir(parents=True, exist_ok=True)
        try:
            res = export_score_doc(doc, job_dir)
            clean = res["score_doc"]
            timeline = build_timeline(clean)
            events = events_from_doc(clean, source="template")
            events_doc = {
                "schema_version": "1.0.0",
                "validated_scope": "solo_piano",
                "kind": "note_events",
                "created_utc": utc_now(),
                "source_file": None,
                "duration_sec": timeline["duration_sec"],
                "config": None,
                "events": events,
            }
            (job_dir / "note_events.json").write_text(
                json.dumps(events_doc, indent=2, ensure_ascii=False), encoding="utf-8"
            )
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
            has_changes = any(
                m.get("tempo_changes") for m in clean["parts"][0]["measures"]
            )
            grid = BeatGrid(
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
            (job_dir / "beat_grid.json").write_text(
                json.dumps(grid.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8"
            )
        except Exception as exc:  # noqa: BLE001
            shutil.rmtree(job_dir, ignore_errors=True)
            raise JobError(f"Could not create the score: {type(exc).__name__}: {exc}", 422) from exc

        now = utc_now()
        settings_dict = ScoreSettings().to_dict()
        settings_dict.update({
            "title": clean["title"],
            "key": clean["key"],
            "time_signature": clean["time_signature"],
            "tempo_bpm": clean["tempo"],
        })
        exports = res["exports"]
        artifacts: dict[str, Any] = {
            "score_doc": "score_doc.json",
            "musicxml": "score.musicxml",
            "score_map": "score_map.json",
            "note_events": "note_events.json",
            "beat_grid": "beat_grid.json",
            "pdf": "score.pdf" if exports.get("pdf", {}).get("ok") else None,
            "score_midi": "score.mid" if exports.get("score_midi", {}).get("ok") else None,
            "timing_csv": None,
            "performance_midi": None,
        }
        written = _count_written_notes(clean)
        report: dict[str, Any] = {
            "kind": "template",
            "template_id": template_id,
            "engine_version": ENGINE_VERSION,
            "created_utc": now,
            "updated_utc": now,
            "title": clean["title"],
            "input_file": f"{template_id}.score",
            "config": None,
            "settings": settings_dict,
            "stages": {},
            "warnings": [],
            "notation": {
                "invariants": res["invariants"],
                "removed_events": 0,
                "written_notes": written,
                "measures": len(clean["parts"][0]["measures"]),
                "key_used": clean["key"],
                "meter_used": clean["time_signature"],
                "bpm_used": clean["tempo"],
                "parts": len(clean["parts"]),
            },
            "notation_warnings": [],
            "score_engine": {
                "schema_version": clean["schema_version"],
                "parts": len(clean["parts"]),
                "measures": len(clean["parts"][0]["measures"]),
                "written_notes": written,
                "duration_sec": timeline["duration_sec"],
                "edited_utc": now,
            },
            "exports": {
                "musicxml": {"ok": bool(exports.get("musicxml", {}).get("ok"))},
                "pdf": {"ok": bool(exports.get("pdf", {}).get("ok"))},
                "score_midi": {"ok": bool(exports.get("score_midi", {}).get("ok"))},
                "performance_midi": {"ok": False},
                "timing_csv": {"ok": False},
            },
            "artifacts": artifacts,
            "total_runtime_sec": 0.0,
        }
        (job_dir / "report.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        job = {
            "id": job_id,
            "title": clean["title"],
            "filename": f"{template_id}.score",
            "stored_source": None,
            "media_type": None,
            "size_bytes": 0,
            "created_utc": now,
            "updated_utc": now,
            "status": "done",
            "stage": "done",
            "stage_progress": 1.0,
            "progress": 1.0,
            "message": "Score ready",
            "error": None,
            "config": TranscriptionConfig().to_dict(),
            "settings": settings_dict,
            "stage_states": {s: "done" for s in STAGE_ORDER},
            "artifacts": artifacts,
            "report": report,
            "runtime_sec": 0.0,
            "revision": 0,
            "source_kind": "template",
        }
        with self._lock:
            self._jobs[job_id] = job
            self._cancel_events[job_id] = threading.Event()
            self._save_job(job)
        return self.public_job(job)

    def _set_progress(self, job_id: str, stage: str, stage_pct: float, message: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            if job["status"] == "cancelling":
                job["message"] = "Cancel requested; stopping after the current stage"
                return
            states = job.setdefault("stage_states", {})
            if job.get("stage") != stage:
                # Mark the previous active stage done when moving on.
                prev = job.get("stage")
                if prev and states.get(prev) == "active":
                    states[prev] = "done"
                states[stage] = "active"
                job["stage"] = stage
            if stage == "done":
                states = job["stage_states"]
                for s in STAGE_ORDER:
                    states[s] = "done"
                job["progress"] = 1.0
                job["stage_progress"] = 1.0
                job["message"] = message
                self._save_job(job)
                return
            done_weight = sum(STAGE_WEIGHTS[s] for s in STAGE_ORDER if states.get(s) == "done")
            job["progress"] = round(min(1.0, done_weight + STAGE_WEIGHTS.get(stage, 0) * max(0.0, min(1.0, stage_pct))), 4)
            job["stage_progress"] = round(max(0.0, min(1.0, stage_pct)), 4)
            job["message"] = message
            self._save_job(job)

    def _run_job(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job["status"] = "running"
            job["error"] = None
            job["stage"] = None
            job["stage_progress"] = 0.0
            job["progress"] = 0.0
            job["message"] = "Starting"
            job["stage_states"] = {s: "pending" for s in STAGE_ORDER}
            try:
                config = TranscriptionConfig.from_dict(job["config"])
                settings = ScoreSettings.from_dict(job["settings"])
            except SchemaError as exc:
                job["status"] = "error"
                job["error"] = f"Invalid stored settings: {exc}"
                job["message"] = "Failed"
                job["stage"] = None
                self._save_job(job)
                return
            source = self._job_dir(job_id) / "source" / job["stored_source"]
            cancel_event = self._cancel_events.setdefault(job_id, threading.Event())
            self._save_job(job)
        job_dir = self._job_dir(job_id)

        def cb(stage: str, pct: float, message: str) -> None:
            if stage == "done":
                self._set_progress(job_id, "done", 1.0, "Done")
            else:
                self._set_progress(job_id, stage, pct, message)

        try:
            res = run_pipeline(
                source, job_dir,
                config=config, settings=settings,
                progress_cb=cb, cancel_event=cancel_event,
                title=job.get("title") or source.stem,
            )
            with self._lock:
                job = self._jobs[job_id]
                job["status"] = "done"
                job["stage"] = "done"
                job["progress"] = 1.0
                job["message"] = "Done"
                job["stage_states"] = {s: "done" for s in STAGE_ORDER}
                job["artifacts"] = res.get("artifacts", {})
                job["report"] = res.get("report", {})
                job["runtime_sec"] = res.get("report", {}).get("total_runtime_sec")
                job["title"] = job.get("title") or source.stem
                self._save_job(job)
        except PipelineCancelled:
            with self._lock:
                job = self._jobs[job_id]
                if job["stage"] and job["stage_states"].get(job["stage"]) == "active":
                    job["stage_states"][job["stage"]] = "cancelled"
                job["status"] = "cancelled"
                job["error"] = None
                job["message"] = "Cancelled. You can retry to run the job again."
                self._save_job(job)
        except BackendUnavailable as exc:
            self._fail(job_id, str(exc))
        except Exception as exc:  # noqa: BLE001
            detail = f"{type(exc).__name__}: {exc}"
            tb = traceback.format_exc(limit=4)
            self._fail(job_id, detail, tb)

    def _fail(self, job_id: str, message: str, trace: str | None = None) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            stage = job.get("stage")
            if stage and stage in job.get("stage_states", {}) and job["stage_states"][stage] == "active":
                job["stage_states"][stage] = "failed"
            job["status"] = "error"
            job["error"] = message
            job["message"] = "Failed"
            if trace:
                job["_debug_trace"] = trace
            self._save_job(job)

    def retry_job(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise JobError("Job not found.", 404)
            if job["status"] in ("queued", "running", "cancelling"):
                raise JobError("Job is still active; wait for it to finish or cancel it first.", 409)
            if job.get("source_kind") == "import":
                raise JobError("Imported scores do not need a retry. Delete and import the file again if needed.", 409)
            if job.get("source_kind") == "template":
                raise JobError("Score templates do not need a retry. Delete and create a new score if needed.", 409)
            self._cancel_events[job_id] = threading.Event()
            self._executor.submit(self._run_job, job_id)
            job["status"] = "queued"
            job["error"] = None
            job["message"] = "Queued for retry"
            self._save_job(job)
            return self.public_job(job)

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise JobError("Job not found.", 404)
            if job["status"] not in ("queued", "running"):
                raise JobError(f"Job is not running (status: {job['status']}).", 409)
            ev = self._cancel_events.setdefault(job_id, threading.Event())
            ev.set()
            job["status"] = "cancelling"
            job["message"] = "Cancel requested; stopping after the current stage"
            self._save_job(job)
            return self.public_job(job)

    def delete_job(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise JobError("Job not found.", 404)
            if job["status"] in ("queued", "running", "cancelling"):
                raise JobError("Cancel the job and wait until it stops before deleting it.", 409)
            self._jobs.pop(job_id, None)
            self._cancel_events.pop(job_id, None)
        shutil.rmtree(self._job_dir(job_id), ignore_errors=True)
        return {"deleted": job_id}

    # ---- artifacts & edits -------------------------------------------------
    def artifact_path(self, job_id: str, kind: str) -> tuple[Path, str, str]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise JobError("Job not found.", 404)
            if kind not in ARTIFACTS:
                raise JobError(f"Unknown artifact '{kind}'.", 404)
            name, media_type, suffix = ARTIFACTS[kind]
            if kind in ("pdf", "score_midi") and job.get("status") != "done":
                raise JobError("Job is not finished yet.", 409)
            path = self._job_dir(job_id) / name
            if not path.exists():
                raise JobError(f"Artifact '{kind}' is not available for this job.", 404)
            return path, media_type, f"{job.get('title') or 'score'}{suffix}"

    def media_path(self, job_id: str) -> tuple[Path, str]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise JobError("Job not found.", 404)
            source = self._job_dir(job_id) / "source" / job["stored_source"]
            report = job.get("report") or {}
            art = (report.get("artifacts") or {})
            playback = art.get("playback_audio")
            if playback == "original" and source.exists():
                return source, (job.get("media_type") or "application/octet-stream")
            analysis = self._job_dir(job_id) / "analysis.wav"
            if analysis.exists():
                return analysis, "audio/wav"
            if source.exists():
                return source, (job.get("media_type") or "application/octet-stream")
            raise JobError("No media available for this job.", 404)

    def read_events(self, job_id: str) -> dict[str, Any]:
        path = self._job_dir(job_id) / "note_events.json"
        if not path.exists():
            raise JobError("Note events are not available yet.", 404)
        return json.loads(path.read_text(encoding="utf-8"))

    def sargam(self, job_id: str, *, sa: str = "auto", thaat: str = "auto") -> dict[str, Any]:
        """Build the Sa Re Ga Ma document from the latest saved score map."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise JobError("Job not found.", 404)
            if job.get("status") in ("queued", "running", "cancelling"):
                raise JobError("Sargam notation is available after the job finishes.", 409)
        path = self._job_dir(job_id) / "score_map.json"
        if not path.exists():
            raise JobError("Score map is not available for this job yet.", 404)
        try:
            score_map = json.loads(path.read_text(encoding="utf-8"))
            return build_sargam(score_map, sa=sa, thaat=thaat)
        except SargamError as exc:
            raise JobError(str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise JobError(f"Sargam notation failed: {type(exc).__name__}: {exc}", 422) from exc

    # ---- editable score document -------------------------------------------
    def _ensure_done(self, job_id: str, action: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise JobError("Job not found.", 404)
            if job["status"] in ("queued", "running", "cancelling"):
                raise JobError(f"Wait for the job to finish before you {action}.", 409)
            if job["status"] != "done":
                raise JobError(f"You can only {action} on a finished job. Retry the failed job first.", 409)
            return dict(job)

    def _read_score_map(self, job_id: str) -> dict[str, Any] | None:
        path = self._job_dir(job_id) / "score_map.json"
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return None

    def _load_or_create_doc(self, job_id: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """Load score_doc.json, deriving it from the existing score_map on first use."""
        job = self._ensure_done(job_id, "edit the score")
        job_dir = self._job_dir(job_id)
        doc_path = job_dir / "score_doc.json"
        previous_map = self._read_score_map(job_id)
        doc: dict[str, Any] | None = None
        if doc_path.exists():
            try:
                candidate = json.loads(doc_path.read_text(encoding="utf-8"))
                candidate = normalize_score_doc(candidate)
                validate_score_doc(candidate)
                doc = candidate
            except Exception:  # noqa: BLE001
                doc = None
        if doc is None:
            if previous_map is None:
                raise JobError("Score data is not available for this job yet.", 404)
            try:
                doc = doc_from_score_map(
                    previous_map,
                    source_kind=_source_kind_for(job),
                    job_id=job_id,
                    title=job.get("title"),
                )
            except ScoreDocError as exc:
                raise JobError(f"Could not prepare this score for editing: {exc}", 422) from exc
            doc_path.write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")
            with self._lock:
                live = self._jobs.get(job_id)
                if live is not None:
                    artifacts = dict(live.get("artifacts") or {})
                    artifacts["score_doc"] = "score_doc.json"
                    live["artifacts"] = artifacts
                    report = live.get("report")
                    if isinstance(report, dict):
                        report_artifacts = dict(report.get("artifacts") or {})
                        report_artifacts["score_doc"] = "score_doc.json"
                        report["artifacts"] = report_artifacts
                    self._save_job(live)
        return doc, previous_map

    def _score_warnings(self, job_id: str) -> list[dict[str, Any]]:
        """Structured, measure-indexed warnings for the editable score.

        Import-time warnings live in ``import_warnings`` so a later score edit
        (which rewrites ``notation_warnings`` with export warnings) cannot drop
        them.  Messages that mention a measure expose it as an integer.
        """
        path = self._job_dir(job_id) / "report.json"
        if not path.exists():
            return []
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if not isinstance(report, dict):
            return []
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

    def read_score(self, job_id: str) -> dict[str, Any]:
        """Return the editable score document, score map view and playback timeline."""
        doc, previous_map = self._load_or_create_doc(job_id)
        score_map = score_map_from_doc(doc, previous_map)
        timeline = build_timeline(doc)
        score_warnings = self._score_warnings(job_id)
        style = engraving_style_from_doc(doc)
        return {
            "score_doc": doc,
            "score_map": score_map,
            "timeline": timeline,
            "engraving_style": style,
            "preflight": preflight_score_doc(doc, style),
            "warnings": [w["message"] for w in score_warnings],
            "score_warnings": score_warnings,
            "theory": check_score_theory(doc),
        }

    def engraved_pages(self, job_id: str) -> dict[str, Any]:
        """Page-accurate SVG proof rendered by the same pipeline as the PDF."""
        doc, _ = self._load_or_create_doc(job_id)
        style = engraving_style_from_doc(doc)
        xml = doc_to_musicxml(doc)
        try:
            pages = musicxml_to_svg_pages(xml, style)
        except Exception as exc:  # noqa: BLE001 - report the renderer error to the UI
            raise JobError(f"Engraved proof could not be rendered: {exc}") from exc
        return {
            "job_id": job_id,
            "revision": int((self.get_job(job_id).get("revision") or 0)),
            "page_size": style["page_size"],
            "orientation": style["orientation"],
            "engraving_style": style,
            "preflight": preflight_score_doc(doc, style),
            "pages": pages,
            "page_count": len(pages),
        }

    def _persist_score_doc(
        self,
        job_id: str,
        doc: dict[str, Any],
        *,
        previous_map: dict[str, Any] | None,
        message: str,
    ) -> dict[str, Any]:
        job_dir = self._job_dir(job_id)
        try:
            res = export_score_doc(doc, job_dir, previous_score_map=previous_map)
        except ScoreDocError as exc:
            raise JobError(str(exc), 422) from exc
        except Exception as exc:  # noqa: BLE001
            raise JobError(f"Score update failed: {type(exc).__name__}: {exc}", 422) from exc
        clean = res["score_doc"]
        score_map = res["score_map"]
        timeline = build_timeline(clean)
        exports = res["exports"]
        warnings: list[str] = []
        if not exports.get("pdf", {}).get("ok"):
            warnings.append("PDF export failed: " + str(exports.get("pdf", {}).get("error")))
        if not exports.get("score_midi", {}).get("ok"):
            warnings.append("Score MIDI export failed: " + str(exports.get("score_midi", {}).get("error")))
        written = _count_written_notes(clean)
        with self._lock:
            live = self._jobs.get(job_id)
            if live is None:
                raise JobError("Job not found.", 404)
            report_path = job_dir / "report.json"
            report = live.get("report") or (
                json.loads(report_path.read_text(encoding="utf-8")) if report_path.exists() else {}
            )
            settings = dict(report.get("settings") or live.get("settings") or {})
            settings.update({
                "title": clean.get("title"),
                "key": clean.get("key"),
                "time_signature": clean.get("time_signature"),
                "tempo_bpm": clean.get("tempo"),
            })
            report["settings"] = settings
            previous_notation = report.get("notation") or {}
            report["notation"] = {
                "invariants": res["invariants"],
                "removed_events": int(previous_notation.get("removed_events") or len(score_map.get("removed_events") or [])),
                "written_notes": written,
                "measures": len(clean["parts"][0]["measures"]),
                "key_used": clean.get("key"),
                "meter_used": clean.get("time_signature"),
                "bpm_used": clean.get("tempo"),
                "parts": len(clean["parts"]),
            }
            report["score_engine"] = {
                "schema_version": clean.get("schema_version"),
                "parts": len(clean["parts"]),
                "measures": len(clean["parts"][0]["measures"]),
                "written_notes": written,
                "duration_sec": timeline["duration_sec"],
                "edited_utc": utc_now(),
            }
            existing_exports = dict(report.get("exports") or {})
            existing_exports["musicxml"] = {"ok": bool(exports.get("musicxml", {}).get("ok"))}
            for key in ("pdf", "score_midi"):
                info = exports.get(key) or {}
                existing_exports[key] = (
                    {"ok": True} if info.get("ok") else {"ok": False, **({"error": info.get("error")} if info.get("error") else {})}
                )
            report["exports"] = existing_exports
            artifacts = dict(report.get("artifacts") or live.get("artifacts") or {})
            artifacts.update({
                "score_doc": "score_doc.json",
                "musicxml": "score.musicxml",
                "score_map": "score_map.json",
                "pdf": "score.pdf" if exports.get("pdf", {}).get("ok") else None,
                "score_midi": "score.mid" if exports.get("score_midi", {}).get("ok") else None,
            })
            report["artifacts"] = artifacts
            report["notation_warnings"] = warnings
            report["warnings"] = list(report.get("transcription_warnings") or []) + warnings
            report["updated_utc"] = utc_now()
            report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
            live["settings"] = settings
            live["title"] = clean.get("title") or live.get("title")
            live["artifacts"] = artifacts
            live["report"] = report
            live["message"] = message
            live["revision"] = int(live.get("revision", 0)) + 1
            self._save_job(live)
            public = self.public_job(live)
        return {
            "job": public,
            "score_doc": clean,
            "score_map": score_map,
            "timeline": timeline,
            "engraving_style": engraving_style_from_doc(clean),
            "preflight": preflight_score_doc(clean),
            "musicxml": res["musicxml"],
            "exports": exports,
            "warnings": warnings,
            "score_warnings": self._score_warnings(job_id),
            "invariants": res["invariants"],
            "theory": check_score_theory(clean),
        }

    @staticmethod
    def _theory_filter_args(payload: dict[str, Any]) -> tuple[list[str] | None, list[str] | None, bool]:
        codes = payload.get("codes")
        categories = payload.get("categories")
        for label, val in (("codes", codes), ("categories", categories)):
            if val is not None and (not isinstance(val, list) or any(not isinstance(v, str) for v in val)):
                raise JobError(f"'{label}' must be a list of rule code/category strings.", 422)
        include_advisory = bool(payload.get("include_advisory", True))
        return (list(codes) if codes is not None else None, list(categories) if categories is not None else None, include_advisory)

    def theory_check(self, job_id: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """Re-check a job's score against music-theory rules; optionally auto-fix and persist.

        Returns a uniform result envelope with the theory report, any applied
        changes, and (when persisted) the refreshed score response payload.
        """
        payload = payload if isinstance(payload, dict) else {}
        self._ensure_done(job_id, "run a music theory check on this score")
        codes, categories, include_advisory = self._theory_filter_args(payload)
        autofix = bool(payload.get("autofix", False))

        raw_doc = payload.get("score_doc")
        if raw_doc is not None and not isinstance(raw_doc, dict):
            raise JobError("'score_doc' must be an object when provided.", 422)
        if raw_doc is not None:
            try:
                encoded = json.dumps(raw_doc, ensure_ascii=False)
            except (TypeError, ValueError) as exc:
                raise JobError(f"Score document is not valid JSON: {exc}", 422) from exc
            if len(encoded.encode("utf-8")) > MAX_DOC_BYTES:
                raise JobError("Score document is too large (limit 8 MB).", 413)
            try:
                if autofix:
                    res = autofix_score_theory(raw_doc, codes=codes, categories=categories)
                    return {
                        "job_id": job_id,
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
                    }
                report = check_score_theory(raw_doc, codes=codes, categories=categories, include_advisory=include_advisory)
                return {
                    "job_id": job_id, "report": report, "theory": report,
                    "before": None, "changes": [], "changed": False,
                    "contract_valid": True, "contract_error": None,
                    "persisted": False, "fixed_score_doc": None, "score": None,
                }
            except TheoryCheckError as exc:
                raise JobError(f"Theory check failed: {exc}", 422) from exc

        current, previous_map = self._load_or_create_doc(job_id)
        if not autofix:
            report = check_score_theory(current, codes=codes, categories=categories, include_advisory=include_advisory)
            return {
                "job_id": job_id, "report": report, "theory": report,
                "before": None, "changes": [], "changed": False,
                "contract_valid": True, "contract_error": None,
                "persisted": False, "fixed_score_doc": None, "score": None,
            }

        res = autofix_score_theory(current, codes=codes, categories=categories)
        if not res["contract_valid"]:
            raise JobError(f"Theory auto-fix could not produce a valid score: {res['contract_error']}", 422)
        score_resp: dict[str, Any] | None = None
        report = res["report"]
        if res["changed"]:
            score_resp = self._persist_score_doc(
                job_id, res["score_doc"], previous_map=previous_map, message="Music theory auto-fix",
            )
            report = score_resp["theory"]
        return {
            "job_id": job_id,
            "report": report,
            "theory": report,
            "before": res["before"],
            "changes": res["changes"],
            "changed": bool(res["changed"]),
            "contract_valid": True,
            "contract_error": None,
            "persisted": bool(res["changed"]),
            "fixed_score_doc": score_resp["score_doc"] if score_resp else current,
            "score": score_resp,
        }

    @staticmethod
    def theory_check_stateless(payload: dict[str, Any]) -> dict[str, Any]:
        """Stateless theory check / auto-fix on a supplied score_doc or MusicXML string."""
        if not isinstance(payload, dict):
            raise JobError("Payload must be an object.", 422)
        codes, categories, include_advisory = JobManager._theory_filter_args(payload)
        autofix = bool(payload.get("autofix", False))
        has_doc = isinstance(payload.get("score_doc"), dict)
        has_xml = isinstance(payload.get("musicxml"), str) and bool(payload.get("musicxml").strip())
        if not has_doc and not has_xml:
            raise JobError("Provide either 'score_doc' (object) or 'musicxml' (string).", 422)
        raw = payload["score_doc"] if has_doc else payload["musicxml"]
        try:
            size = len(json.dumps(raw, ensure_ascii=False).encode("utf-8"))
        except (TypeError, ValueError) as exc:
            raise JobError(f"Invalid JSON payload: {exc}", 422) from exc
        if size > MAX_DOC_BYTES:
            raise JobError("Input is too large (limit 8 MB).", 413)
        try:
            if has_doc:
                if autofix:
                    res = autofix_score_theory(payload["score_doc"], codes=codes, categories=categories)
                    return {
                        "report": res["report"], "before": res["before"],
                        "fixed_score_doc": res["score_doc"] if res["contract_valid"] else None,
                        "changes": res["changes"], "changed": bool(res["changed"]),
                        "contract_valid": bool(res["contract_valid"]), "contract_error": res["contract_error"],
                    }
                report = check_score_theory(payload["score_doc"], codes=codes, categories=categories, include_advisory=include_advisory)
                return {"report": report, "changes": [], "changed": False}
            if autofix:
                res = autofix_musicxml_theory(payload["musicxml"], codes=codes, categories=categories)
                return {
                    "report": res["report"], "before": res["before"],
                    "musicxml": res["musicxml"] if res.get("changed") or res["report"]["passed"] else payload["musicxml"],
                    "changes": res["changes"], "changed": bool(res["changed"]),
                }
            report = check_musicxml_theory(payload["musicxml"], codes=codes, categories=categories, include_advisory=include_advisory)
            return {"report": report, "changes": [], "changed": False}
        except TheoryCheckError as exc:
            raise JobError(f"Theory check failed: {exc}", 422) from exc

    def save_score(self, job_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Replace the whole score document (PUT) and regenerate every export."""
        self._ensure_done(job_id, "edit the score")
        if not isinstance(payload, dict):
            raise JobError("Score payload must be an object.")
        raw_doc = payload.get("score_doc") if isinstance(payload.get("score_doc"), dict) else None
        if raw_doc is None and isinstance(payload.get("parts"), list):
            raw_doc = payload
        if raw_doc is None:
            raise JobError("'score_doc' is required.")
        try:
            encoded = json.dumps(raw_doc, ensure_ascii=False)
        except (TypeError, ValueError) as exc:
            raise JobError(f"Score document is not valid JSON: {exc}") from exc
        if len(encoded.encode("utf-8")) > MAX_DOC_BYTES:
            raise JobError("Score document is too large (limit 8 MB).", 413)
        try:
            # Reject broken structure first; normalization may only fill defaults.
            validate_score_doc_strict(raw_doc)
            clean = normalize_score_doc(raw_doc)
            validate_score_doc(clean)
        except ScoreDocError as exc:
            raise JobError(f"Invalid score document: {exc}", 422) from exc
        previous_map = self._read_score_map(job_id)
        return self._persist_score_doc(job_id, clean, previous_map=previous_map, message="Score saved")

    def apply_score_ops(self, job_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Apply notation edit operations atomically to the score document."""
        self._ensure_done(job_id, "edit the score")
        if not isinstance(payload, dict) or not isinstance(payload.get("ops"), list):
            raise JobError("'ops' must be a list of score operations.")
        current, previous_map = self._load_or_create_doc(job_id)
        try:
            updated = apply_ops(current, payload["ops"])
        except ScoreDocError as exc:
            raise JobError(str(exc), 422) from exc
        return self._persist_score_doc(job_id, updated, previous_map=previous_map, message="Score updated")

    def _validate_event_list(self, raw_events: list[dict[str, Any]]) -> list[NoteEvent]:
        if not isinstance(raw_events, list):
            raise JobError("'events' must be a list.")
        if len(raw_events) > 50000:
            raise JobError("Too many events (limit 50,000).")
        events: list[NoteEvent] = []
        for i, item in enumerate(raw_events):
            if not isinstance(item, dict):
                raise JobError(f"Event #{i} must be an object.")
            data = dict(item)
            data.setdefault("edited", False)
            data.setdefault("source", "model")
            data.setdefault("source_event_ids", [])
            try:
                ev = NoteEvent.from_dict(data)
                validate_events([ev])
            except SchemaError as exc:
                raise JobError(f"Invalid event #{i}: {exc}")
            events.append(ev)
        try:
            validate_events(events)
        except SchemaError as exc:
            raise JobError(f"Invalid events: {exc}")
        return events

    def reengrave(self, job_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise JobError("Job not found.", 404)
            if job["status"] in ("queued", "running", "cancelling"):
                raise JobError("Wait for the job to finish before re-engraving.", 409)
            if job["status"] != "done":
                raise JobError("Re-engrave needs a finished job. Retry the failed job first.", 409)
            if job.get("source_kind") == "template":
                raise JobError(
                    "This score was created from a template, so the written score is the source of truth. "
                    "Change key, meter, tempo or notes in the score editor instead.",
                    409,
                )
            job_dir = self._job_dir(job_id)
            events_doc_path = job_dir / "note_events.json"
            if not events_doc_path.exists():
                raise JobError("Note events are missing for this job. Retry the job.", 409)
            events_doc = json.loads(events_doc_path.read_text(encoding="utf-8"))
            if "events" in payload and payload["events"] is not None:
                new_events = self._validate_event_list(payload["events"])
            else:
                new_events = self._validate_event_list(events_doc.get("events", []))
            try:
                current_settings = ScoreSettings.from_dict(job.get("settings"))
            except SchemaError as exc:
                raise JobError(f"Stored job settings are invalid: {exc}", 409)
            if "settings" in payload and payload["settings"] is not None:
                merged = {**current_settings.to_dict(), **payload["settings"]}
                try:
                    new_settings = ScoreSettings.from_dict(merged)
                except SchemaError as exc:
                    raise JobError(f"Invalid settings: {exc}")
            else:
                new_settings = current_settings
            beat_grid = BeatGrid.from_dict(json.loads((job_dir / "beat_grid.json").read_text(encoding="utf-8")))
            title = payload.get("title") or job.get("title") or "score"
            title = str(title)[:120]
            duration = (events_doc.get("duration_sec"))
            try:
                res = reengrave_score(new_events, beat_grid, new_settings, job_dir, duration_sec=duration, title=title)
            except SchemaError as exc:
                raise JobError(f"Invalid settings: {exc}")
            except Exception as exc:  # noqa: BLE001
                raise JobError(f"Re-engrave failed: {type(exc).__name__}: {exc}", 422)

            # Persist edited events (detection provenance stays in 'transcription').
            events_doc["events"] = [e.to_dict() for e in new_events]
            events_doc["edited_utc"] = utc_now()
            events_doc_path.write_text(json.dumps(events_doc, indent=2, ensure_ascii=False), encoding="utf-8")

            report_path = job_dir / "report.json"
            report = job.get("report") or (json.loads(report_path.read_text(encoding="utf-8")) if report_path.exists() else {})
            build_warnings = list(res.get("warnings", []))
            exports = res.get("exports", {})
            if not exports.get("pdf", {}).get("ok"):
                build_warnings_pdf = "PDF export failed: " + str(exports.get("pdf", {}).get("error"))
            else:
                build_warnings_pdf = None
            notation_warnings = build_warnings + ([build_warnings_pdf] if build_warnings_pdf else [])
            report["settings"] = new_settings.to_dict()
            report["notation"] = {
                "invariants": res["invariants"],
                "removed_events": len(res.get("removed_events", [])),
                "written_notes": len(res["score_map"]["written_notes"]),
                "measures": len(res["score_map"]["measures"]),
                "key_used": res["score_map"]["key"],
                "meter_used": res["score_map"]["meter"],
                "bpm_used": res["score_map"]["bpm"],
            }
            report["notation_warnings"] = notation_warnings
            report["warnings"] = list(report.get("transcription_warnings", [])) + notation_warnings
            report["exports"] = {
                k: {"ok": v.get("ok", False), **({"error": v["error"]} if not v.get("ok") else {})}
                for k, v in {
                    **exports,
                    "performance_midi": {"ok": (job_dir / "performance.mid").exists()},
                    "timing_csv": {"ok": (job_dir / "timing.csv").exists()},
                }.items()
            }
            artifacts = dict(report.get("artifacts") or job.get("artifacts") or {})
            artifacts["pdf"] = "score.pdf" if exports.get("pdf", {}).get("ok") else None
            artifacts["score_midi"] = "score.mid" if exports.get("score_midi", {}).get("ok") else None
            artifacts["timing_csv"] = "timing.csv" if (job_dir / "timing.csv").exists() else None
            # Re-engraving from detected events replaces the written-score layer,
            # so regenerate score_doc.json from the freshly built score_map.
            try:
                regenerated = doc_from_score_map(
                    res["score_map"],
                    source_kind=_source_kind_for(job),
                    job_id=job_id,
                    title=title,
                )
                (job_dir / "score_doc.json").write_text(
                    json.dumps(regenerated, indent=2, ensure_ascii=False), encoding="utf-8"
                )
                artifacts["score_doc"] = "score_doc.json"
                report["score_engine"] = {
                    "schema_version": regenerated.get("schema_version"),
                    "parts": len(regenerated["parts"]),
                    "measures": len(regenerated["parts"][0]["measures"]),
                    "written_notes": _count_written_notes(regenerated),
                    "edited_utc": utc_now(),
                }
            except Exception as exc:  # noqa: BLE001
                artifacts.pop("score_doc", None)
                report["score_engine"] = {"error": f"Could not prepare editable score: {type(exc).__name__}: {exc}"}
            report["artifacts"] = artifacts
            report["updated_utc"] = utc_now()
            report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

            job["settings"] = new_settings.to_dict()
            job["title"] = title
            job["artifacts"] = artifacts
            job["report"] = report
            job["revision"] = int(job.get("revision", 0)) + 1
            self._save_job(job)
            return {
                "job": self.public_job(job),
                "score_map": res["score_map"],
                "warnings": notation_warnings,
                "invariants": res["invariants"],
            }


manager = JobManager()
