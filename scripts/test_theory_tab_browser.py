#!/usr/bin/env python3
"""End-to-end Playwright browser smoke test for the Studio Theory tab.

Runs the built React frontend served by a real FastAPI/uvicorn backend in an
isolated temporary ``SC_DATA_DIR``, seeds a score with deterministic theory
violations, and exercises the Theory tab end to end in headless Chromium:

* Re-check now (POST /api/jobs/{id}/theory-check)
* Severity summary cards and category dropdown filtering
* Finding expand + "Go to m.N" navigation and note selection
* Auto-fix safe issues (persisted to the score, unfixable warnings untouched)
* Studio Undo (restores the pre-fix score and findings)

Requirements:
  * Built frontend: ``frontend/dist/index.html`` (run ``npm run build`` first).
  * A Python interpreter with Playwright installed to run THIS script (system
    Python works: ``python scripts/test_theory_tab_browser.py``).
  * Project virtualenv Python for the backend (``.venv`` by default, or pass
    ``--venv-python``). Backend dependencies come from that virtualenv.

Usage:
    python scripts/test_theory_tab_browser.py
    python scripts/test_theory_tab_browser.py --headed --keep
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def http_json(method: str, url: str, body: dict | None = None, timeout: float = 60.0) -> dict:
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw else {}


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def default_venv_python() -> Path:
    candidate = REPO_ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return candidate if candidate.exists() else Path(sys.executable)


def launch_chromium(p, headless: bool):
    """Launch Playwright Chromium, falling back to another locally cached build.

    Avoids forcing a browser download when the installed Playwright package expects
    a slightly different cached revision than the one already on disk.
    """
    try:
        return p.chromium.launch(headless=headless)
    except Exception as exc:
        if "Executable doesn't exist" not in str(exc):
            raise
        if os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
            cache_dir = Path(os.environ["PLAYWRIGHT_BROWSERS_PATH"])
        elif os.name == "nt":
            cache_dir = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local"))) / "ms-playwright"
        else:
            cache_dir = Path.home() / ".cache/ms-playwright"
        patterns = [
            "chromium_headless_shell-*/chrome-headless-shell-win64/chrome-headless-shell.exe",
            "chromium-*/chrome-win/chrome.exe",
            "chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell",
            "chromium-*/chrome-linux/chrome",
        ]
        for pattern in patterns:
            hits = sorted(cache_dir.glob(pattern), reverse=True)
            if hits:
                return p.chromium.launch(headless=headless, executable_path=str(hits[0]))
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--venv-python", default=str(default_venv_python()), help="Project .venv Python used to run uvicorn.")
    parser.add_argument("--frontend-dist", default=str(REPO_ROOT / "frontend" / "dist"), help="Built frontend dist directory.")
    parser.add_argument("--base-url", default=None, help="Use an already running server instead of spawning uvicorn.")
    parser.add_argument("--headed", action="store_true", help="Run Chromium with a visible window.")
    parser.add_argument("--keep", action="store_true", help="Keep temporary job data and server logs afterwards.")
    args = parser.parse_args()

    from playwright.sync_api import sync_playwright, expect

    frontend_dist = Path(args.frontend_dist).resolve()
    if not (frontend_dist / "index.html").is_file():
        print(f"ERROR: {frontend_dist / 'index.html'} missing. Build the frontend with 'npm run build' first.", file=sys.stderr)
        return 2

    proc: subprocess.Popen | None = None
    log_file = None
    tmp_dir = Path(tempfile.mkdtemp(prefix="sscribe-theory-e2e-"))
    base_url = args.base_url
    job_id: str | None = None
    succeeded = False
    page_errors: list[str] = []
    console_errors: list[str] = []

    try:
        if base_url is None:
            port = find_free_port()
            base_url = f"http://127.0.0.1:{port}"
            env = os.environ.copy()
            env["SC_DATA_DIR"] = str(tmp_dir / "data")
            env["SC_FRONTEND_DIST"] = str(frontend_dist)
            env["PYTHONUNBUFFERED"] = "1"
            log_path = tmp_dir / "backend.log"
            log_file = open(log_path, "w", encoding="utf-8")
            proc = subprocess.Popen(
                [args.venv_python, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
                cwd=str(REPO_ROOT / "backend"),
                env=env,
                stdout=log_file,
                stderr=subprocess.STDOUT,
            )
            deadline = time.time() + 90
            while time.time() < deadline:
                if proc.poll() is not None:
                    raise RuntimeError(f"Backend exited early with code {proc.returncode}; see {log_path}")
                try:
                    http_json("GET", f"{base_url}/api/health", timeout=2.0)
                    break
                except Exception:
                    time.sleep(0.4)
            else:
                raise RuntimeError(f"Backend did not become healthy at {base_url}; see {log_path}")

        # 1. Seed a piano score with deterministic theory violations via the API.
        job = http_json("POST", f"{base_url}/api/jobs/from-template", {
            "template_id": "piano_sketch",
            "title": "Theory Tab Browser Smoke",
        })
        job_id = str(job["id"])
        score_payload = http_json("GET", f"{base_url}/api/jobs/{job_id}/score")
        doc = score_payload["score_doc"]
        measures = doc["parts"][0]["measures"]
        measures[1]["fifths"] = 5  # key.fifths_mismatch (error, fixable) at m.2
        target_note = next(n for n in measures[2]["voices"][0]["notes"] if not n["rest"])
        target_note["tie"] = "start"  # tie.dangling_start (warning, fixable) at m.3
        target_note_id = target_note["id"]
        target_note_spelled = target_note["spelled"]
        measures[3]["chords"] = [{"beat": 0.0, "symbol": "NotAChordXYZ"}]  # chord.invalid_symbol (warning, NOT fixable) at m.4

        saved = http_json("PUT", f"{base_url}/api/jobs/{job_id}/score", {"score_doc": doc})
        if "score_doc" not in saved:
            raise RuntimeError(f"Unexpected PUT /score response keys: {sorted(saved.keys())}")

        # Discover exact titles from the check endpoint so selectors follow the catalog.
        api_report = http_json("GET", f"{base_url}/api/jobs/{job_id}/theory-check")["report"]
        assert api_report["counts"]["error"] == 1, api_report["counts"]
        assert api_report["counts"]["warning"] == 2, api_report["counts"]
        assert api_report["counts"]["fixable"] == 2, api_report["counts"]
        titles = {f["code"]: f["title"] for f in api_report["findings"]}

        with sync_playwright() as p:
            browser = launch_chromium(p, headless=not args.headed)
            context = browser.new_context(viewport={"width": 1440, "height": 960})
            page = context.new_page()
            page.set_default_timeout(20000)
            page.on("pageerror", lambda err: page_errors.append(str(err)))
            page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

            try:
                page.goto(base_url, wait_until="domcontentloaded")
                job_btn = page.locator(".job-open", has_text="Theory Tab Browser Smoke").first
                expect(job_btn).to_be_visible()
                job_btn.click()

                studio_btn = page.get_by_role("button", name="Score studio — edit written notes")
                expect(studio_btn).to_be_visible()
                studio_btn.click()
                panel = page.locator("aside.studio-panel")
                expect(panel).to_be_visible()
                panel.get_by_role("tab", name="Theory", exact=True).click()
                expect(panel.get_by_role("heading", name="Music theory re-check")).to_be_visible()

                # 2. Re-check now.
                with page.expect_response(lambda r: "/theory-check" in r.url and r.request.method == "POST") as resp_info:
                    panel.get_by_role("button", name="Re-check now").click()
                assert resp_info.value.ok
                status_box = panel.locator(".theory-status")
                expect(status_box).to_contain_text("Needs attention — 1 rule error found")

                def card_num(css_class: str) -> str:
                    return panel.locator(f"{css_class} .theory-card-num").inner_text().strip()

                assert [card_num(".theory-card-error"), card_num(".theory-card-warning"), card_num(".theory-card-info"), card_num(".theory-card-fixable")] == ["1", "2", "0", "2"]
                findings = panel.locator(".theory-findings .theory-finding")
                expect(findings).to_have_count(3)

                # 3. Severity summary card filters.
                panel.locator(".theory-card-error").click()
                expect(findings).to_have_count(1)
                assert "is-on" in (panel.locator(".theory-card-error").get_attribute("class") or "")
                panel.locator(".theory-card-warning").click()
                expect(findings).to_have_count(2)
                panel.locator(".theory-card-warning").click()  # toggle off
                expect(findings).to_have_count(3)

                # Category filter dropdown.
                cat_select = panel.locator("#theory-category-filter")
                cat_select.select_option("ties")
                expect(findings).to_have_count(1)
                expect(findings.first).to_contain_text(titles["tie.dangling_start"])
                cat_select.select_option("harmony_chords")
                expect(findings).to_have_count(1)
                expect(findings.first).to_contain_text(titles["chord.invalid_symbol"])
                cat_select.select_option("all")
                expect(findings).to_have_count(3)
                print("PASS: Re-check, summary cards, and category filters")

                # 4. Go-to-measure navigation (m.2, measure-only finding).
                f_err = panel.locator(".theory-finding", has_text=titles["key.fifths_mismatch"]).first
                f_err.locator(".theory-finding-main").click()
                f_err.get_by_role("button", name="Go to m.2").click()
                panel.get_by_role("tab", name="Measure", exact=True).click()
                expect(panel.get_by_role("heading", name="Measure 2 of")).to_be_visible()
                panel.get_by_role("tab", name="Theory", exact=True).click()

                # Note-level jump (m.3 dangling tie note).
                f_tie = panel.locator(".theory-finding", has_text=titles["tie.dangling_start"]).first
                f_tie.locator(".theory-finding-main").click()
                f_tie.get_by_role("button", name="Go to m.3").click()
                studio_status = panel.locator(".studio-status")
                expect(studio_status).to_contain_text(f"{target_note_spelled} · m.3 ·")
                print("PASS: Go to m.N measure navigation and note selection")

                # 5. Auto-fix safe issues and persistence.
                with page.expect_response(lambda r: "/theory-check" in r.url and r.request.method == "POST") as fix_info:
                    panel.get_by_role("button", name="Auto-fix safe issues (2)").click()
                assert fix_info.value.ok
                expect(panel.locator(".studio-feedback")).to_contain_text("Auto-fix applied 2 repair group")
                expect(status_box).to_contain_text("Passed (no errors) — 1 warning")
                assert card_num(".theory-card-error") == "0" and card_num(".theory-card-fixable") == "0"
                expect(findings).to_have_count(1)
                expect(findings.first).to_contain_text(titles["chord.invalid_symbol"])

                persisted_doc = http_json("GET", f"{base_url}/api/jobs/{job_id}/score")["score_doc"]
                assert persisted_doc["parts"][0]["measures"][1]["fifths"] == 0
                persisted_notes = persisted_doc["parts"][0]["measures"][2]["voices"][0]["notes"]
                p_target = next(n for n in persisted_notes if n["id"] == target_note_id)
                assert p_target.get("tie") in (None, "", False), f"Tie not fixed: {p_target.get('tie')}"
                print("PASS: Auto-fix persisted safe repairs and left advisory warning intact")

                # 6. Studio Undo restores the pre-fix score and findings on re-check.
                undo_btn = panel.get_by_role("button", name="Undo score change")
                expect(undo_btn).to_be_enabled()
                with page.expect_response(lambda r: r.url.endswith(f"/api/jobs/{job_id}/score") and r.request.method == "PUT") as undo_info:
                    undo_btn.click()
                assert undo_info.value.ok
                expect(undo_btn).to_be_disabled()

                panel.get_by_role("tab", name="Theory", exact=True).click()
                with page.expect_response(lambda r: "/theory-check" in r.url and r.request.method == "POST") as recheck_info:
                    panel.get_by_role("button", name="Re-check now").click()
                assert recheck_info.value.ok
                expect(status_box).to_contain_text("Needs attention — 1 rule error found")
                expect(findings).to_have_count(3)
                assert card_num(".theory-card-error") == "1" and card_num(".theory-card-fixable") == "2"

                undone_doc = http_json("GET", f"{base_url}/api/jobs/{job_id}/score")["score_doc"]
                assert undone_doc["parts"][0]["measures"][1]["fifths"] == 5
                undone_note = next(n for n in undone_doc["parts"][0]["measures"][2]["voices"][0]["notes"] if n["id"] == target_note_id)
                assert undone_note.get("tie") == "start", f"Undo did not restore tie: {undone_note.get('tie')}"
                print("PASS: Studio Undo restored pre-fix score and findings")

                assert page_errors == [], f"Page errors: {page_errors}"
                assert console_errors == [], f"Console errors: {console_errors}"
                succeeded = True
                print("ALL THEORY TAB BROWSER CHECKS PASSED (0 page errors, 0 console errors)")
            except Exception:
                shot = tmp_dir / "failure.png"
                page.screenshot(path=str(shot), full_page=True)
                print(f"Failure screenshot saved to: {shot}", file=sys.stderr)
                raise
            finally:
                browser.close()
        return 0
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except Exception:
                proc.kill()
        if log_file is not None:
            log_file.close()
        if args.keep or not succeeded:
            print(f"Temporary directory retained: {tmp_dir}")
        else:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        if job_id and args.base_url:
            try:
                req = urllib.request.Request(f"{args.base_url}/api/jobs/{job_id}", method="DELETE")
                urllib.request.urlopen(req, timeout=10).read()
            except Exception as exc:
                print(f"Warning: failed to clean up job {job_id}: {exc}", file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
