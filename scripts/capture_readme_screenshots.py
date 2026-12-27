#!/usr/bin/env python3
"""Capture five app-only README screenshots of music-notation-extractor.

Spawns the real FastAPI backend serving the built ``frontend/dist`` in an isolated
temporary ``SC_DATA_DIR`` (never touching local user jobs), seeds deterministic
demo jobs from synthetic bundled fixtures and templates, and captures viewport
screenshots of the application UI only (no OS chrome, tabs, terminals or personal
paths) into ``docs/screenshots/01-*.png`` .. ``05-*.png``.

Usage (requires Playwright in the Python running this script and built frontend):
    python scripts/capture_readme_screenshots.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_theory_tab_browser import (  # noqa: E402
    default_venv_python,
    find_free_port,
    http_json,
    launch_chromium,
)

SHOT_DIR = REPO_ROOT / "docs" / "screenshots"


def post_multipart(url: str, fields: dict, file_path: Path) -> dict:
    boundary = "----mne" + uuid.uuid4().hex
    chunks: list[bytes] = []
    for key, value in fields.items():
        chunks.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode("utf-8")
        )
    chunks.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{file_path.name}"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n".encode("utf-8")
        + file_path.read_bytes()
        + b"\r\n"
    )
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    req = urllib.request.Request(
        url,
        data=b"".join(chunks),
        method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def wait_done(base_url: str, job_id: str, timeout: float = 180.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = http_json("GET", f"{base_url}/api/jobs/{job_id}", timeout=10.0)
        if job.get("status") == "done":
            return job
        if job.get("status") in ("error", "cancelled"):
            raise RuntimeError(f"Seed job {job_id} failed: {job}")
        time.sleep(1.5)
    raise TimeoutError(f"Seed job {job_id} did not finish within {timeout:.0f}s")


def check_topbar_no_overlap(page) -> None:
    overlap = page.evaluate(
        """() => {
            const brand = document.querySelector('.topbar .brand');
            const actions = document.querySelector('.topbar .topbar-actions');
            if (!brand) return 'missing .topbar .brand';
            if (!actions) return null;
            const b = brand.getBoundingClientRect();
            const a = actions.getBoundingClientRect();
            return b.right > a.left + 1 ? `brand right ${b.right} overlaps actions left ${a.left}` : null;
        }"""
    )
    assert overlap is None, f"Topbar layout issue: {overlap}"


def main() -> int:
    from playwright.sync_api import expect, sync_playwright

    if not (REPO_ROOT / "frontend" / "dist" / "index.html").is_file():
        print("ERROR: build frontend/dist first (cd frontend && npm run build)", file=sys.stderr)
        return 2

    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    for old in SHOT_DIR.iterdir():
        if old.is_file() and old.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
            old.unlink()

    tmp_dir = Path(tempfile.mkdtemp(prefix="mne-shots-"))
    proc: subprocess.Popen | None = None
    log_file = None
    port = find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    page_errors: list[str] = []

    try:
        env = os.environ.copy()
        env["SC_DATA_DIR"] = str(tmp_dir / "data")
        env["SC_FRONTEND_DIST"] = str(REPO_ROOT / "frontend" / "dist")
        env["PYTHONUNBUFFERED"] = "1"
        log_path = tmp_dir / "backend.log"
        log_file = open(log_path, "w", encoding="utf-8")
        proc = subprocess.Popen(
            [
                str(default_venv_python()),
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--log-level",
                "warning",
            ],
            cwd=str(REPO_ROOT / "backend"),
            env=env,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
        deadline = time.time() + 90
        while time.time() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"Backend exited early (code {proc.returncode}); see {log_path}")
            try:
                http_json("GET", f"{base_url}/api/health", timeout=2.0)
                break
            except Exception:
                time.sleep(0.4)
        else:
            raise RuntimeError(f"Backend did not become healthy at {base_url}")

        # Seed 1: synthetic piano Minuet transcribed by Basic Pitch.
        # Friendly upload filenames become the job titles shown in Recent sheets.
        minuet_wav = tmp_dir / "Minuet in C.wav"
        shutil.copyfile(REPO_ROOT / "engine" / "fixtures" / "eval" / "eval_01_minuet_c.wav", minuet_wav)
        minuet_fields = {
            "mode": "solo_piano",
            "key": "C major",
            "time_signature": "4/4",
        }
        j_minuet = post_multipart(f"{base_url}/api/jobs", minuet_fields, minuet_wav)
        wait_done(base_url, j_minuet["id"])
        print("Seeded piano transcription job")

        # Seed 2: synthetic Indian melody tracked by SwiftF0 for Sargam view.
        bilawal_wav = tmp_dir / "Bilawal Sargam melody.wav"
        shutil.copyfile(
            REPO_ROOT / "engine" / "fixtures" / "indian" / "indian_01_sargam_bilawal_c.wav",
            bilawal_wav,
        )
        j_sargam = post_multipart(
            f"{base_url}/api/jobs",
            {"mode": "indian_melody", "backend": "swift_f0"},
            bilawal_wav,
        )
        wait_done(base_url, j_sargam["id"])
        print("Seeded SwiftF0 Indian melody job")

        # Seed 3: editable template score with seeded theory issues for the Theory tab.
        j_theory = http_json(
            "POST",
            f"{base_url}/api/jobs/from-template",
            {"template_id": "piano_sketch", "title": "Piano harmony & theory study"},
        )
        theory_id = str(j_theory["id"])
        payload = http_json("GET", f"{base_url}/api/jobs/{theory_id}/score")
        doc = payload["score_doc"]
        ms = doc["parts"][0]["measures"]
        ms[1]["fifths"] = 5
        for n in ms[2]["voices"][0]["notes"]:
            if not n["rest"]:
                n["tie"] = "start"
                break
        ms[3]["chords"] = [{"beat": 0.0, "symbol": "NotAChordXYZ"}]
        http_json("PUT", f"{base_url}/api/jobs/{theory_id}/score", {"score_doc": doc})
        print("Seeded theory-study template job")

        with sync_playwright() as p:
            browser = launch_chromium(p, headless=True)
            context = browser.new_context(viewport={"width": 1440, "height": 1000}, device_scale_factor=1)
            page = context.new_page()
            page.on("pageerror", lambda err: page_errors.append(str(err)))
            try:
                # 01 — Home with brand, upload, recent sheets and template gallery.
                page.goto(base_url, wait_until="networkidle")
                expect(page.locator(".brand-word").first).to_have_text("music-notation-extractor")
                assert page.title().startswith("music-notation-extractor"), page.title()
                check_topbar_no_overlap(page)
                page.screenshot(path=str(SHOT_DIR / "01-home.png"), full_page=False)
                print("Captured 01-home.png")

                # 02 — Transcribed score review workspace with playback transport.
                page.locator(".job-open", has_text="Minuet in C").first.click()
                expect(page.get_by_role("button", name="Staff notation")).to_be_visible(timeout=30000)
                expect(page.locator("svg .vf-stavenote").first).to_be_visible(timeout=30000)
                page.wait_for_timeout(1500)
                check_topbar_no_overlap(page)
                page.screenshot(path=str(SHOT_DIR / "02-score-review.png"), full_page=False)
                print("Captured 02-score-review.png")

                # 03 — Score Studio editing panel with score behind it.
                page.get_by_role("button", name="Score studio — edit written notes").click()
                panel = page.locator("aside.studio-panel")
                expect(panel).to_be_visible()
                page.wait_for_timeout(900)
                check_topbar_no_overlap(page)
                page.screenshot(path=str(SHOT_DIR / "03-studio-editor.png"), full_page=False)
                print("Captured 03-studio-editor.png")

                # 04 — Theory re-check tab with finding cards and Go-to controls.
                page.locator(".topbar .icon-btn").first.click()  # Back to all sheets
                expect(page.locator(".job-open").first).to_be_visible(timeout=15000)
                page.locator(".job-open", has_text="Piano harmony & theory study").first.click()
                expect(page.get_by_role("button", name="Score studio — edit written notes")).to_be_visible(timeout=30000)
                page.get_by_role("button", name="Score studio — edit written notes").click()
                panel = page.locator("aside.studio-panel")
                expect(panel).to_be_visible()
                panel.get_by_role("tab", name="Theory", exact=True).click()
                expect(panel.get_by_role("heading", name="Music theory re-check")).to_be_visible()
                with page.expect_response(lambda r: "/theory-check" in r.url and r.request.method == "POST") as resp:
                    panel.get_by_role("button", name="Re-check now").click()
                assert resp.value.ok
                expect(panel.locator(".theory-findings .theory-finding").first).to_be_visible(timeout=15000)
                panel.locator(".theory-finding-main").first.click()
                panel.evaluate(
                    """el => {
                        el.querySelectorAll('*').forEach(node => {
                            const style = window.getComputedStyle(node);
                            if (style.overflowX === 'auto' && node.scrollWidth > node.clientWidth) {
                                node.scrollLeft = 0;
                            }
                        });
                        const scroller = [el, ...el.querySelectorAll('*')].find(node => {
                            const style = window.getComputedStyle(node);
                            return (style.overflowY === 'auto' || style.overflowY === 'scroll') && node.scrollHeight > node.clientHeight + 50;
                        });
                        if (scroller) scroller.scrollTop = 120;
                    }"""
                )
                page.wait_for_timeout(600)
                check_topbar_no_overlap(page)
                page.screenshot(path=str(SHOT_DIR / "04-theory-check.png"), full_page=False)
                print("Captured 04-theory-check.png")

                # 05 — Sargam (Sa Re Ga Ma) sheet on SwiftF0 melody transcription.
                page.locator(".topbar .icon-btn").first.click()  # Back to all sheets
                expect(page.locator(".job-open").first).to_be_visible(timeout=15000)
                page.locator(".job-open", has_text="Bilawal Sargam melody").first.click()
                sargam_btn = page.get_by_role("button", name="Sargam notation, Sa Re Ga Ma")
                expect(sargam_btn).to_be_visible(timeout=30000)
                sargam_btn.click()
                expect(page.locator(".sargam-cell").first).to_be_visible(timeout=20000)
                page.wait_for_timeout(900)
                check_topbar_no_overlap(page)
                page.screenshot(path=str(SHOT_DIR / "05-sargam-sheet.png"), full_page=False)
                print("Captured 05-sargam-sheet.png")

                assert not page_errors, f"Page errors during screenshot capture: {page_errors}"
            finally:
                browser.close()

        shots = sorted(p for p in SHOT_DIR.iterdir() if p.suffix == ".png")
        assert len(shots) == 5, f"Expected exactly 5 screenshots, found {len(shots)}"
        print(f"SUCCESS: wrote {len(shots)} screenshots to {SHOT_DIR} (0 page errors)")
        return 0
    except Exception as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
        if log_file is not None:
            log_file.close()
        if tmp_dir is not None:
            shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
