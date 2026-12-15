"""End-to-end run against tests/sample_form.html in a real browser.

Runs on your computer after `python -m playwright install chromium`; skipped where no browser is installed.
"""
import asyncio
from pathlib import Path

import pytest

from jobhelper.filler import RunOptions, run_posting
from jobhelper.logbook import Logbook
from jobhelper.postings import Posting

FORM = Path(__file__).with_name("sample_form.html").resolve()


def _have_browser():
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            pw.chromium.launch().close()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _have_browser(), reason="no Playwright browser installed")


def _run(profile, tmp_path, dry_run):
    from playwright.async_api import async_playwright

    resume = tmp_path / "Jane_Doe_Resume_Example_Co.pdf"
    resume.write_bytes(b"%PDF-1.4\n%test\n")
    posting = Posting("Example Co", "Software Engineer I", FORM.as_uri(), resume=resume)
    opts = RunOptions(dry_run=dry_run, headless=True)
    book = Logbook(tmp_path / "logs", dry_run=dry_run)

    async def go():
        async with async_playwright() as pw:
            browser = await pw.chromium.launch()
            ctx = await browser.new_context()
            rec = book.start(posting)
            await run_posting(ctx, posting, profile, None, opts, rec)
            page = rec.page
            values = await page.evaluate("""() => ({
                first: document.querySelector('#fn').value,
                state: document.querySelector('#st').value,
                from1: document.querySelector('#w1s').value,
                current1: document.querySelector('[name=w1current]').checked,
                auth: [...document.querySelectorAll('[name=auth]')].some(r => r.checked),
                consent: document.querySelector('[name=consent]').checked,
                files: document.querySelector('#resume').files.length,
                page2: !document.querySelector('#page2').hidden,
                submitted: document.body.dataset.submitted || '',
            })""")
            await browser.close()
            return rec, values

    return asyncio.run(go())


def test_fills_and_stops(profile, tmp_path):
    rec, v = _run(profile, tmp_path, dry_run=False)
    assert v["first"] == "Jane" and v["state"] == "CA" and v["from1"] == "06/2024"
    assert v["current1"] is True and v["files"] == 1
    assert v["auth"] is False and v["consent"] is False      # yours to answer
    assert v["page2"] is False and v["submitted"] == ""       # stopped for your questions
    assert "questions for you" in rec.stop_reason


def test_dry_run_types_nothing(profile, tmp_path):
    rec, v = _run(profile, tmp_path, dry_run=True)
    assert v["first"] == "" and v["files"] == 0
    assert rec.filled_items  # but it logged what it would fill
