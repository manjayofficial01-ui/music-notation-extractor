"""Lane A gate A4: job lifecycle reliability tests.

These use a private JobManager with a temporary job directory and a fake
pipeline so they exercise queueing, cancellation, retry and restart recovery
without running a transcription model.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

from app import jobs as jobs_module
from app.jobs import JobManager
from sc_engine.pipeline import PipelineCancelled
from sc_engine.schema import ScoreSettings, TranscriptionConfig


def _wait(mgr: JobManager, job_id: str, statuses: set[str], timeout: float = 5.0) -> dict:
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = mgr.get_job(job_id)
        if last["status"] in statuses:
            return last
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} did not reach {statuses}: {last}")


@pytest.fixture
def isolated_manager(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs_module, "JOBS_DIR", tmp_path / "jobs")
    mgr = JobManager()
    yield mgr, tmp_path
    mgr._executor.shutdown(wait=True)


def _new_job(mgr: JobManager, tmp_path: Path, name: str) -> dict:
    src = tmp_path / name
    src.write_bytes(b"fake audio")
    return mgr.create_job(
        filename=name,
        source_path=src,
        config=TranscriptionConfig(),
        settings=ScoreSettings(),
        size_bytes=len(b"fake audio"),
        media_type="audio/wav",
    )


def test_cancel_queued_job_leaves_no_orphan_state(isolated_manager, monkeypatch):
    mgr, tmp_path = isolated_manager
    started = threading.Event()
    release = threading.Event()

    def fake_pipeline(source, out_dir, *, cancel_event=None, progress_cb=None, **kwargs):
        if cancel_event is not None and cancel_event.is_set():
            raise PipelineCancelled("cancelled before start")
        if Path(source).name == "first.wav":
            started.set()
            release.wait(5)
        if cancel_event is not None and cancel_event.is_set():
            raise PipelineCancelled("cancelled at boundary")
        return {"out_dir": str(out_dir), "report": {"total_runtime_sec": 0.01}, "artifacts": {}}

    monkeypatch.setattr(jobs_module, "run_pipeline", fake_pipeline)

    first = _new_job(mgr, tmp_path, "first.wav")
    assert started.wait(2), "first job did not start"
    second = _new_job(mgr, tmp_path, "second.wav")
    assert second["status"] == "queued"
    cancelled = mgr.cancel_job(second["id"])
    assert cancelled["status"] == "cancelling"
    release.set()

    assert _wait(mgr, first["id"], {"done"})["status"] == "done"
    second_after = _wait(mgr, second["id"], {"cancelled", "done", "error"})
    assert second_after["status"] == "cancelled"
    assert second_after["error"] is None
    assert all(j["status"] not in ("queued", "running", "cancelling") for j in mgr.list_jobs())


def test_retry_after_failure_runs_to_completion(isolated_manager, monkeypatch):
    mgr, tmp_path = isolated_manager
    attempts = {"count": 0}

    def fake_pipeline(source, out_dir, **kwargs):
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise RuntimeError("transient failure")
        return {"out_dir": str(out_dir), "report": {"total_runtime_sec": 0.02}, "artifacts": {}}

    monkeypatch.setattr(jobs_module, "run_pipeline", fake_pipeline)

    job = _new_job(mgr, tmp_path, "retry.wav")
    failed = _wait(mgr, job["id"], {"error"})
    assert "transient failure" in (failed["error"] or "")

    retried = mgr.retry_job(job["id"])
    assert retried["status"] in ("queued", "running")
    done = _wait(mgr, job["id"], {"done"})
    assert done["error"] is None
    assert done["report"]["total_runtime_sec"] == 0.02
    assert attempts["count"] == 2


def test_restart_marks_active_job_as_retryable_error(isolated_manager, monkeypatch):
    mgr, tmp_path = isolated_manager
    jobs_dir = tmp_path / "jobs"
    job_dir = jobs_dir / "restart-job"
    job_dir.mkdir(parents=True)
    (job_dir / "source").mkdir()
    (job_dir / "source" / "restart.wav").write_bytes(b"fake audio")
    now = "2026-12-18T00:00:00Z"
    (job_dir / "job.json").write_text(
        json.dumps({
            "id": "restart-job",
            "title": "restart",
            "filename": "restart.wav",
            "stored_source": "restart.wav",
            "status": "running",
            "stage": "transcribing",
            "progress": 0.4,
            "message": "Detecting notes",
            "error": None,
            "config": {},
            "settings": {},
            "stage_states": {"extracting": "done", "transcribing": "active"},
            "artifacts": {},
            "report": None,
            "revision": 0,
            "created_utc": now,
            "updated_utc": now,
        }),
        encoding="utf-8",
    )

    # Simulate a fresh process loading the job directory.
    monkeypatch.setattr(jobs_module, "JOBS_DIR", jobs_dir)
    restarted = JobManager()
    try:
        loaded = restarted.get_job("restart-job")
        assert loaded["status"] == "error"
        assert "restarted" in loaded["error"].lower()
        assert loaded["stage"] is None
        assert all(s["status"] not in ("active",) for s in loaded["stages"])

        def fake_pipeline(source, out_dir, **kwargs):
            return {"out_dir": str(out_dir), "report": {"total_runtime_sec": 0.03}, "artifacts": {}}

        monkeypatch.setattr(jobs_module, "run_pipeline", fake_pipeline)
        restarted.retry_job("restart-job")
        done = _wait(restarted, "restart-job", {"done"})
        assert done["status"] == "done"
        assert done["error"] is None
    finally:
        restarted._executor.shutdown(wait=True)
