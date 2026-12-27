#!/usr/bin/env python3
"""End-to-end Playwright test for the hosted web (Vercel serverless) mode.

Exercises the real browser UI built with ``vite build --mode web``:
  * Web-mode home labels and health wiring
  * Template creation, Sargam sheet, Engraved proof pages
  * Studio Theory tab Re-check + Auto-fix round trips
  * Downloads: MusicXML, PDF (on-demand), Score MIDI, Sargam TXT
  * Real audio transcription (Basic Pitch) + original-recording <audio> Blob URL
  * MIDI score import
  * IndexedDB persistence across page reload

Usage (system Python with Playwright installed):
    python scripts/test_web_mode_browser.py --base-url http://127.0.0.1:8765
    python scripts/test_web_mode_browser.py --base-url https://your-app.vercel.app
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def launch_chromium(p, headless: bool):
    try:
        return p.chromium.launch(headless=headless)
    except Exception as exc:
        if "Executable doesn't exist" not in str(exc):
            raise
        cache_dir = (
            Path(os.environ["PLAYWRIGHT_BROWSERS_PATH"])
            if os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
            else Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local"))) / "ms-playwright"
        )
        shells = sorted(cache_dir.glob("chromium_headless_shell-*/chrome-headless-shell-win64/chrome-headless-shell.exe"))
        if not shells:
            shells = sorted(cache_dir.glob("chromium_headless_shell-*/chrome-headless-shell-linux/chrome-headless-shell"))
        full = sorted(cache_dir.glob("chromium-*/chrome-win/chrome.exe")) or sorted(
            cache_dir.glob("chromium-*/chrome-linux/chrome")
        )
        candidates = shells + full
        if not candidates:
            raise exc
        return p.chromium.launch(executable_path=str(candidates[-1]), headless=headless)


def run(base_url: str, audio_path: Path, headed: bool, timeout_ms: int) -> dict:
    from playwright.sync_api import sync_playwright

    base_url = base_url.rstrip("/")
    results: dict[str, object] = {"base_url": base_url, "steps": []}
    page_errors: list[str] = []
    console_errors: list[str] = []

    with sync_playwright() as p:
        browser = launch_chromium(p, headless=not headed)
        context = browser.new_context(accept_downloads=True, viewport={"width": 1440, "height": 960})
        page = context.new_page()
        page.set_default_timeout(timeout_ms)
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

        # 1. Home & web-mode banner
        page.goto(base_url + "/", wait_until="domcontentloaded")
        page.wait_for_selector(".brand-word", state="visible")
        brand = page.locator(".brand-word").first.inner_text()
        assert brand == "music-notation-extractor", f"Unexpected brand: {brand!r}"
        page.wait_for_function(
            "() => document.body.innerText.includes('hosted upload limit') || document.body.innerText.includes('Nothing leaves this computer')",
            timeout=timeout_ms,
        )
        hint_text = page.locator(".upload-paper").inner_text()
        assert "hosted upload limit" in hint_text, f"Web-mode upload hint missing: {hint_text[-300:]}"
        results["steps"].append({"step": "home_web_mode", "ok": True})
        print("[1/9] Web-mode home loaded OK")

        # 2. Create from template (Piano sketch has starter notes)
        card = page.locator("button.template-card").filter(has_text="Piano sketch").first
        if card.count() == 0:
            card = page.locator("button.template-card").nth(2)
        card.click()
        page.locator("button.template-submit").click()
        page.wait_for_selector(".sheet-title", state="visible")
        page.wait_for_function(
            "() => document.querySelectorAll('.score-paper svg').length > 0 || document.querySelectorAll('.score-paper canvas').length > 0",
            timeout=timeout_ms,
        )
        tpl_title = page.locator(".sheet-title").inner_text()
        print(f"[2/9] Template created: {tpl_title}")
        results["steps"].append({"step": "template_create", "ok": True, "title": tpl_title})

        # 3. Sargam view
        page.get_by_role("button", name="Sargam notation, Sa Re Ga Ma").click()
        page.wait_for_selector(".sargam-panel", state="visible")
        page.wait_for_function(
            "() => document.querySelector('.sargam-panel')?.getAttribute('aria-busy') !== 'true'",
            timeout=timeout_ms,
        )
        swara_count = page.locator(".sargam-swara").count()
        print(f"[3/9] Sargam sheet rendered ({swara_count} swaras)")
        results["steps"].append({"step": "sargam", "ok": True, "swaras": swara_count})
        page.get_by_role("button", name="Staff notation").click()

        # 4. Engraved proof view (Verovio server SVG)
        page.get_by_role("button", name="Engraved page proof, matches the printed score").click()
        page.wait_for_selector(".engraved-sheet, .engraved-status.is-error", state="visible")
        assert page.locator(".engraved-status.is-error").count() == 0, page.locator(".engraved-status.is-error").inner_text()
        page.wait_for_selector(".engraved-page-svg svg", state="visible")
        pages_count = page.locator(".engraved-page").count()
        print(f"[4/9] Engraved proof rendered ({pages_count} page(s))")
        results["steps"].append({"step": "engraved", "ok": True, "pages": pages_count})
        page.get_by_role("button", name="Staff notation").click()

        # 5. Studio Theory tab Re-check + Auto-fix
        page.locator("button[title^='Studio']").first.click()
        page.locator('button[role="tab"]').filter(has_text="Theory").first.click()
        recheck = page.get_by_role("button", name="Re-check now")
        recheck.wait_for(state="visible")
        recheck.click()
        page.wait_for_function(
            "() => Array.from(document.querySelectorAll('button')).some(b => b.textContent.trim() === 'Re-check now' && !b.disabled)",
            timeout=timeout_ms,
        )
        page.wait_for_selector(".theory-card-num", state="visible")
        autofix_btn = page.get_by_role("button", name=re.compile(r"^Auto-fix safe issues"))
        autofix_btn.click()
        page.wait_for_function(
            """() => document.body.innerText.includes('Auto-fix applied')
                  || document.body.innerText.includes('Auto-fix ran: no further safe changes were needed.')
                  || document.body.innerText.includes('could not be applied')""",
            timeout=timeout_ms,
        )
        print("[5/9] Theory Re-check and Auto-fix round-trips completed")
        results["steps"].append({"step": "theory_tab", "ok": True})

        # Close Studio so Export drawer is unobstructed
        page.locator("button[title^='Studio']").first.click()

        # 6. Downloads: MusicXML, PDF, Score MIDI, Sargam TXT
        page.get_by_role("button", name="Export sheet").click()
        page.wait_for_selector(".export-list", state="visible")
        downloads: dict[str, dict] = {}
        tmpdir = Path(tempfile.mkdtemp(prefix="mne-web-dl-"))
        for label, kind in (
            ("MusicXML", "musicxml"),
            ("PDF", "pdf"),
            ("Score MIDI", "score_midi"),
            ("Sargam notes (TXT)", "sargam"),
        ):
            link = page.locator("a.export-row").filter(has=page.locator("strong", has_text=label)).first
            with page.expect_download(timeout=timeout_ms) as dl_info:
                link.click()
            dl = dl_info.value
            dest = tmpdir / (dl.suggested_filename or f"{kind}.bin")
            dl.save_as(dest)
            data = dest.read_bytes()
            downloads[kind] = {"filename": dl.suggested_filename, "bytes": len(data)}
            if kind == "pdf":
                assert data.startswith(b"%PDF-"), f"PDF does not start with %PDF-: {data[:20]!r}"
                assert dl.suggested_filename.endswith(".pdf"), dl.suggested_filename
            elif kind == "musicxml":
                assert b"score-partwise" in data, "MusicXML missing score-partwise"
            elif kind == "score_midi":
                assert data.startswith(b"MThd"), f"MIDI missing MThd header: {data[:8]!r}"
            elif kind == "sargam":
                assert len(data.decode("utf-8", errors="replace").strip()) > 10, "Sargam text too short"
            print(f"    Downloaded {kind}: {dl.suggested_filename} ({len(data):,} bytes)")
        results["steps"].append({"step": "downloads", "ok": True, "files": downloads})

        # Save MIDI path for import test before closing context
        score_mid_path = tmpdir / (downloads["score_midi"]["filename"] or "score.mid")

        page.get_by_role("button", name="Close panel").click()
        page.locator("button[aria-label='Back to all sheets']").first.click()
        page.wait_for_selector(".home-view", state="visible")
        tpl_rows = page.locator("li.job-row").count()
        assert tpl_rows >= 1, "Template job not listed after going home"

        # 7. Real audio transcription (Basic Pitch)
        page.locator(".dropzone input[type='file']").set_input_files(str(audio_path))
        page.get_by_role("button", name="Analyze recording").click()
        page.wait_for_selector(".sheet-title", state="visible")
        audio_title = page.locator(".sheet-title").inner_text()
        # Audio element exists for original recording jobs and uses a blob: URL
        audio_src = page.locator("audio").first.get_attribute("src")
        assert audio_src and audio_src.startswith("blob:"), f"Expected blob: audio URL, got {audio_src!r}"
        page.wait_for_function(
            "() => document.querySelectorAll('.score-paper svg').length > 0 || document.querySelectorAll('.score-paper canvas').length > 0",
            timeout=timeout_ms,
        )
        print(f"[7/9] Audio transcribed: {audio_title}; <audio src={audio_src[:30]}...>")
        results["steps"].append({"step": "transcribe_audio", "ok": True, "title": audio_title, "audio_src": audio_src[:30]})

        # Verify MusicXML from transcription has notes
        page.get_by_role("button", name="Export sheet").click()
        with page.expect_download(timeout=timeout_ms) as tr_dl_info:
            page.locator("a.export-row").filter(has=page.locator("strong", has_text="MusicXML")).first.click()
        tr_dl = tr_dl_info.value
        tr_xml_path = tmpdir / "transcribed.musicxml"
        tr_dl.save_as(tr_xml_path)
        tr_xml = tr_xml_path.read_text(encoding="utf-8")
        note_count = tr_xml.count("<note>")
        print(f"    Transcribed MusicXML <note> count: {note_count}")
        assert note_count > 0, "Transcribed score contains no <note> elements"
        results["steps"].append({"step": "transcribe_audio", "ok": True, "title": audio_title, "musicxml_notes": note_count})
        page.get_by_role("button", name="Close panel").click()
        page.locator("button[aria-label='Back to all sheets']").first.click()
        page.wait_for_selector(".home-view", state="visible")

        # 8. Import MIDI score
        page.locator("input[aria-label='Import a MIDI or MusicXML score file']").set_input_files(str(score_mid_path))
        page.wait_for_selector(".sheet-title", state="visible")
        page.wait_for_function(
            "() => document.querySelectorAll('.score-paper svg').length > 0 || document.querySelectorAll('.score-paper canvas').length > 0",
            timeout=timeout_ms,
        )
        import_title = page.locator(".sheet-title").inner_text()
        print(f"[8/9] MIDI import opened sheet: {import_title}")
        results["steps"].append({"step": "midi_import", "ok": True, "title": import_title})
        page.locator("button[aria-label='Back to all sheets']").first.click()
        page.wait_for_selector(".home-view", state="visible")

        # 9. IndexedDB persistence across full page reload
        page.reload(wait_until="networkidle")
        page.wait_for_selector("li.job-row", state="visible")
        persisted_rows = page.locator("li.job-row").count()
        assert persisted_rows >= 3, f"Expected >=3 persisted jobs after reload, got {persisted_rows}"
        # Reopen the audio job and verify <audio> blob URL is restored from IndexedDB Blob
        audio_row = page.locator("li.job-row .job-open").filter(has_text=audio_path.stem).first
        audio_row.click()
        page.wait_for_selector(".sheet-title", state="visible")
        restored_src = page.locator("audio").first.get_attribute("src")
        assert restored_src and restored_src.startswith("blob:"), f"Restored audio URL invalid: {restored_src!r}"
        print(f"[9/9] Reload persistence verified ({persisted_rows} jobs persisted in IndexedDB)")
        results["steps"].append({"step": "indexeddb_reload", "ok": True, "jobs": persisted_rows})

        results["page_errors"] = page_errors
        results["console_errors"] = console_errors
        browser.close()

    if page_errors:
        raise AssertionError(f"Page errors occurred: {page_errors}")
    # Filter favicon/network resource noise only if non-critical; print all for visibility
    results["ok"] = True
    return results


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8765")
    parser.add_argument(
        "--audio",
        default=str(REPO_ROOT / "engine" / "fixtures" / "eval" / "eval_06_octaves.wav"),
    )
    parser.add_argument("--headed", action="store_true")
    parser.add_argument("--timeout-ms", type=int, default=120_000)
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    t0 = time.time()
    summary = run(args.base_url, Path(args.audio), args.headed, args.timeout_ms)
    summary["elapsed_sec"] = round(time.time() - t0, 2)
    print(json.dumps(summary, indent=2))
    if args.out:
        Path(args.out).write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
