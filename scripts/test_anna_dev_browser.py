#!/usr/bin/env python3
"""E2E gate for the Anna OS bundle against the local `anna-app dev` harness.

Drives the real bundle (curated build) inside the harness iframe with real APS
storage: template create, sheet render, Studio theory round-trip, artifact
export, real cloud transcription, reload persistence, console/error hygiene.

Usage:
    python scripts/test_anna_dev_browser.py [--base-url http://localhost:5180] [--headed]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
AUDIO = REPO_ROOT / "engine" / "fixtures" / "eval" / "eval_06_octaves.wav"
# Exceeds both the 4.2 MB hosted body cap and the old 3-minute duration cap, so it
# forces the Anna-storage (negotiate -> presigned PUT -> confirm -> URL fetch) path.
LONG_AUDIO = REPO_ROOT / "engine" / "fixtures" / "eval" / "eval_long_205s.wav"


def find_app_frame(page):
    """The harness renders the bundle in an iframe; find the frame with our app."""
    for frame in page.frames:
        try:
            if frame.locator(".home-view").count() > 0 or frame.locator(".upload-paper").count() > 0:
                return frame
        except Exception:
            continue
    return None


def wait_for_app_frame(page, timeout_ms: int):
    deadline = time.time() + timeout_ms / 1000
    while time.time() < deadline:
        frame = find_app_frame(page)
        if frame is not None:
            return frame
        page.wait_for_timeout(300)
    raise TimeoutError("app frame with .home-view never appeared")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://localhost:5180")
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--timeout-ms", type=int, default=240_000)
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    from playwright.sync_api import sync_playwright

    results: dict[str, object] = {"steps": [], "console_errors": [], "page_errors": []}
    t0 = time.time()

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not args.headed, channel="msedge")
        context = browser.new_context(viewport={"width": 1400, "height": 940})
        page = context.new_page()
        page.set_default_timeout(args.timeout_ms)
        page.on("pageerror", lambda err: results["page_errors"].append(str(err)))
        page.on(
            "console",
            lambda msg: results["console_errors"].append(f"[{msg.type}] {msg.text}") if msg.type == "error" else None,
        )

        # 1. Open the dashboard and the app window
        page.goto(args.base_url, wait_until="domcontentloaded")
        frame = wait_for_app_frame(page, args.timeout_ms)
        frame.wait_for_selector(".brand-word", state="visible")
        brand = frame.locator(".brand-word").first.inner_text()
        assert brand == "music-notation-extractor", f"unexpected brand: {brand!r}"
        upload_text = frame.locator(".upload-paper").inner_text()
        assert upload_text.find("no upload size limit") >= 0, "Anna no-limit hint missing"
        assert upload_text.find("hosted upload limit") < 0, "old 3-minute web hint still showing in Anna build"
        results["steps"].append({"step": "app_frame_home", "ok": True})
        print("[1/7] App frame loaded (brand + Anna no-limit hint OK)")

        # 2. Template -> sheet
        card = frame.locator("button.template-card").filter(has_text="Piano sketch").first
        if card.count() == 0:
            card = frame.locator("button.template-card").nth(2)
        card.click()
        frame.locator("button.template-submit").click()
        frame.wait_for_selector(".sheet-title", state="visible")
        frame.wait_for_function(
            "() => document.querySelectorAll('.score-paper svg').length > 0 || document.querySelectorAll('.score-paper canvas').length > 0",
        )
        tpl_title = frame.locator(".sheet-title").inner_text()
        results["steps"].append({"step": "template_create", "ok": True, "title": tpl_title})
        print(f"[2/7] Template sheet rendered: {tpl_title}")

        # 2b. Natural score playback (bundled chunked SoundFont + AudioWorklet)
        nat = frame.get_by_role("button", name="Natural score playback")
        assert nat.count() == 1, "Natural score button missing in the Anna bundle"
        play = frame.get_by_role("button", name="Play", exact=True)
        assert play.is_enabled(), "Play disabled on template sheet (Natural score must work without original audio)"
        nat.click()
        frame.wait_for_function(
            "() => { const t = document.querySelector('.transport')?.innerText || '';"
            " return t.includes('Natural sound ·') || t.includes('Harmonic preview'); }",
            timeout=90000,
        )
        engine_text = frame.locator(".transport").inner_text()
        assert "Natural sound · GeneralUser GS" in engine_text, f"SoundFont did not load: {engine_text}"
        sound_btn = frame.get_by_role("button", name="Sound", exact=True)
        assert sound_btn.count() == 1, "Sound settings button missing in the Anna bundle"
        sound_btn.click()
        assert frame.locator(".transport-sound-panel").count() == 1, "Sound panel did not open"
        sound_btn.click()
        results["steps"].append({"step": "natural_score", "ok": True})
        print("[2b/7] Natural score loaded bundled GeneralUser GS (SoundFont + AudioWorklet OK)")

        # 3. Studio theory round-trip
        frame.locator("button[title^='Studio']").first.click()
        frame.locator('button[role="tab"]').filter(has_text="Theory").first.click()
        recheck = frame.get_by_role("button", name="Re-check now")
        recheck.wait_for(state="visible")
        recheck.click()
        frame.wait_for_function(
            "() => Array.from(document.querySelectorAll('button')).some(b => b.textContent.trim() === 'Re-check now' && !b.disabled)",
        )
        frame.wait_for_selector(".theory-card-num", state="visible")
        autofix = frame.get_by_role("button", name="Auto-fix safe issues")
        autofix.click()
        frame.wait_for_function(
            """() => document.body.innerText.includes('Auto-fix applied')
                  || document.body.innerText.includes('Auto-fix ran: no further safe changes were needed.')
                  || document.body.innerText.includes('could not be applied')""",
        )
        print("[3/7] Theory re-check + auto-fix round-trip OK")
        results["steps"].append({"step": "theory_tab", "ok": True})
        frame.locator("button[title^='Studio']").first.click()

        # 4. Export -> Anna artifact path (no silent anchor downloads)
        frame.get_by_role("button", name="Export sheet").click()
        frame.wait_for_selector(".export-list", state="visible")
        assert frame.locator(".export-wav-card").count() == 0, "WAV SoundFont card should be absent in the Anna bundle"
        link = frame.locator("a.export-row").filter(has=frame.locator("strong", has_text="MusicXML")).first
        link.click()
        frame.wait_for_function(
            "() => document.body.innerText.includes('file cards in your Anna conversation')",
            timeout=30000,
        )
        # In the Anna bundle a successful artifact export shows no per-export status:
        # the row leaves "preparing" state. Failures render as .export-wav-status.is-error.
        frame.wait_for_function(
            "() => { const busy = Array.from(document.querySelectorAll('a.export-row strong'))"
            ".some((s) => s.textContent.includes('preparing'));"
            " return !busy || document.querySelector('.export-wav-status.is-error') !== null; }",
            timeout=90000,
        )
        errs = frame.locator(".export-wav-status.is-error").all_inner_texts()
        assert not errs, f"artifact export failed: {errs}"
        status_text = ""
        try:
            status_text = frame.locator(".export-wav-status").last.inner_text()
        except Exception:
            pass
        assert "Failed" not in status_text, f"artifact export failed: {status_text}"
        print(f"[4/7] MusicXML exported via Anna artifact path ({status_text[:80]})")
        results["steps"].append({"step": "artifact_export", "ok": True, "status": status_text[:120]})
        frame.get_by_role("button", name="Close panel").click()
        frame.locator("button[aria-label='Back to all sheets']").first.click()
        frame.wait_for_selector(".home-view", state="visible")

        # 5. Real transcription through the cloud engine
        frame.locator(".dropzone input[type='file']").set_input_files(str(AUDIO))
        frame.get_by_role("button", name="Analyze recording").click()
        frame.wait_for_selector(".sheet-title", state="visible")
        audio_title = frame.locator(".sheet-title").inner_text()
        frame.wait_for_function(
            "() => document.querySelectorAll('.score-paper svg').length > 0 || document.querySelectorAll('.score-paper canvas').length > 0",
        )
        results["steps"].append({"step": "transcribe", "ok": True, "title": audio_title})
        print(f"[5/7] Real transcription rendered sheet: {audio_title}")
        assert frame.get_by_role("button", name="Original recording").count() == 1, "Original button missing"
        assert frame.get_by_role("button", name="Natural score playback").count() == 1, "Natural score button missing next to Original"

        # 5b. Long recording (6.3 MB / 206 s): full-quality upload via Anna object
        # storage, engine fetches by URL and runs the same pipeline.
        frame.locator("button[aria-label='Back to all sheets']").first.click()
        frame.wait_for_selector(".home-view", state="visible")
        frame.locator(".dropzone input[type='file']").set_input_files(str(LONG_AUDIO))
        frame.get_by_role("button", name="Analyze recording").click()
        frame.wait_for_selector(".sheet-title", state="visible", timeout=300000)
        long_title = frame.locator(".sheet-title").inner_text()
        frame.wait_for_function(
            "() => document.querySelectorAll('.score-paper svg').length > 0 || document.querySelectorAll('.score-paper canvas').length > 0",
            timeout=120000,
        )
        results["steps"].append({"step": "transcribe_long", "ok": True, "title": long_title})
        print(f"[5b/7] Long recording (6.3 MB / 206 s) via Anna storage rendered sheet: {long_title}")

        # 6. Reload -> persistence (IndexedDB mirror + APS hydration)
        page.reload(wait_until="domcontentloaded")
        frame = wait_for_app_frame(page, args.timeout_ms)
        frame.wait_for_selector("li.job-row", state="visible")
        rows = frame.locator("li.job-row").count()
        assert rows >= 2, f"expected >=2 persisted jobs after reload, got {rows}"
        print(f"[6/7] Reload persistence OK ({rows} jobs restored)")
        results["steps"].append({"step": "reload_persistence", "ok": True, "jobs": rows})

        # 7. Console/error hygiene
        real_console = [e for e in results["console_errors"] if "favicon" not in e.lower()]
        print(f"[7/7] console errors: {len(real_console)}; page errors: {len(results['page_errors'])}")
        for e in real_console[:10]:
            print("   console:", e)

        browser.close()

    results["ok"] = len(results["page_errors"]) == 0 and rows >= 2
    results["elapsed_sec"] = round(time.time() - t0, 1)
    print(json.dumps({"ok": results["ok"], "steps": results["steps"], "elapsed_sec": results["elapsed_sec"]}, indent=2))
    if args.out:
        Path(args.out).write_text(json.dumps(results, indent=2), encoding="utf-8")
    return 0 if results["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
