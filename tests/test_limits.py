"""Nothing may hang or go round: time limits, dead links, repeated pages, buttons that do nothing."""
import asyncio

import pytest

from jobhelper import filler
from jobhelper.logbook import Logbook
from jobhelper.postings import Posting

from test_zoo import _have_browser


def test_a_posting_that_hangs_is_given_up_on(tmp_path, monkeypatch):
    async def hang(*a, **k):
        await asyncio.sleep(3600)

    monkeypatch.setattr(filler, "run_posting", hang)
    rec = Logbook(tmp_path).start(Posting("Example Co", "Engineer", "https://a.test"))
    asyncio.run(filler.run_limited(None, rec.posting, None, None, None, rec, limit=2))
    assert "Gave up" in rec.stop_reason


@pytest.mark.skipif(not _have_browser(), reason="no Playwright browser installed")
@pytest.mark.parametrize("html, expect", [
    # two pages whose Next buttons lead to each other
    ("<h1 id=h>One</h1><label for=f>First Name</label><input id=f>"
     "<button onclick=\"h.textContent = h.textContent == 'One' ? 'Two' : 'One'\">Next</button>", "go round"),
    # an Add button that adds nothing is pressed once, and the run still finishes
    ("<h1>Experience</h1><h2>Work Experience</h2><button>Add</button>", "Next button"),
    ("<p>Sorry, this job has expired.</p>", "no longer open"),
])
def test_no_loops(profile, tmp_path, html, expect):
    from playwright.async_api import async_playwright

    page = tmp_path / "p.html"
    page.write_text(html)

    async def go():
        async with async_playwright() as pw:
            browser = await pw.chromium.launch()
            ctx = await browser.new_context()
            rec = Logbook(tmp_path / "logs").start(Posting("Example Co", "Engineer", page.as_uri()))
            await filler.run_limited(ctx, rec.posting, profile, None, filler.RunOptions(headless=True), rec, limit=60)
            await browser.close()
            return rec

    rec = asyncio.run(go())
    assert expect in rec.stop_reason, rec.lines
    assert sum("Pressed 'Add'" in line for line in rec.lines) <= 1
