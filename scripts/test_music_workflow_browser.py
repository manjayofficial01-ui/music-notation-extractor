"""Playwright smoke for a test server with isolated SC_DATA_DIR. Pass the server URL."""
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from test_theory_tab_browser import launch_chromium


def main(base):
    errors = []
    jobs = []
    with sync_playwright() as p:
        browser = launch_chromium(p, headless=True)
        page = browser.new_page()
        page.on('pageerror', lambda error: errors.append(str(error)))
        try:
            for name, meter in [('Meter study', '7/8'), ('Lead sheet', '4/4')]:
                page.goto(base, wait_until='networkidle')
                expect(page.get_by_role('radio')).to_have_count(10)
                page.get_by_role('radio', name=name).click()
                with page.expect_response('**/api/jobs/from-template') as response:
                    page.get_by_role('button', name=f'Create “{name}”').click()
                job = response.value.json()
                jobs.append(job['id'])
                expect(page.locator('svg .vf-stavenote').first).to_be_visible(timeout=20000)
                data = page.request.get(f"{base}/api/jobs/{job['id']}/score").json()
                assert data['score_doc']['time_signature'] == meter and data['theory']['passed']
                print(name, meter, len(data['timeline']['notes']), 'attacks')
            page.goto(base, wait_until='networkidle')
            toggle = page.get_by_role('checkbox', name='Refine note endings')
            expect(toggle).to_be_checked()
            toggle.uncheck()
            fixture = Path(__file__).resolve().parents[1] / 'engine/fixtures/dev/dev_03_repeated_notes.wav'
            page.locator('.dropzone input').set_input_files(fixture)
            with page.expect_response('**/api/jobs') as response:
                page.get_by_role('button', name='Analyze recording').click()
            job = response.value.json()
            jobs.append(job['id'])
            expect(page.locator('svg .vf-stavenote').first).to_be_visible(timeout=90000)
            events = page.request.get(f"{base}/api/jobs/{job['id']}/events").json()
            assert events['config']['refine_offsets'] is False and events['original_offsets'] == {}
            assert not errors, errors
            print('Upload opt-out and rendered transcription passed.')
        finally:
            for job_id in jobs:
                page.request.delete(f'{base}/api/jobs/{job_id}')
            browser.close()


if __name__ == '__main__':
    main(sys.argv[1].rstrip('/'))
