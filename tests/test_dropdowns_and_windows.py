"""Workday-style dropdowns, "Select one" menus, and one window per posting."""
import asyncio
import os
from pathlib import Path

import pytest

from jobhelper.filler import RunOptions, click_through, launch_site, open_window, profile_in_use, run_posting
from jobhelper.logbook import Logbook
from jobhelper.postings import Posting

from test_zoo import _have_browser

FORM = Path(__file__).with_name("dropdown_form.html").resolve()
pytestmark = pytest.mark.skipif(not _have_browser(), reason="no Playwright browser installed")


def _run(profile, tmp_path, url):
    from playwright.async_api import async_playwright

    async def go():
        async with async_playwright() as pw:
            opts = RunOptions(headless=True, browser_dir=tmp_path / "profiles")
            ctx = await launch_site(pw, "example.test", opts)
            rec = Logbook(tmp_path / "logs").start(Posting("Example Co", "Engineer", url))
            await run_posting(ctx, rec.posting, profile, None, opts, rec)
            values = await rec.page.evaluate("""() => ['#pills', '#st', '#cn', '#sp'].map(
                s => (document.querySelector(s) || {textContent: ''}).textContent.trim())""")
            count = len(ctx.pages)
            await ctx.close()
            return rec, values, count

    return asyncio.run(go())


def test_dropdowns(profile, tmp_path):
    rec, (heard, state, country, sponsor), windows = _run(profile, tmp_path, FORM.as_uri())
    assert heard == "", rec.lines                    # lists results only after Enter, which it never presses
    assert any("hear about us" in label.lower() for label, *_ in rec.left_items), rec.lines
    assert state == "California", rec.lines          # found by scrolling a list that draws six rows
    assert country == "United States", rec.lines
    assert sponsor == "Select One"                   # yours, although only the legend says what it asks
    assert any("sponsorship" in label.lower() and yours for label, _, yours, _ in rec.left_items)
    assert windows == 1                              # no blank window beside the posting's own


def test_closed_posting_is_reported(profile, tmp_path):
    page = tmp_path / "gone.html"
    page.write_text("<h1>The page you are looking for doesn't exist.</h1><a href='#'>Job Search</a>")
    rec, _, _ = _run(profile, tmp_path, page.as_uri())
    assert rec.gone and "no longer open" in rec.stop_reason


def test_one_window_each_and_new_tab_replaces_the_old(tmp_path):
    from playwright.async_api import async_playwright

    nxt = tmp_path / "b.html"
    nxt.write_text("<h1>b</h1>")
    start = tmp_path / "a.html"
    start.write_text("<a href='b.html' target='_blank'>Apply</a>")

    async def go():
        async with async_playwright() as pw:
            opts = RunOptions(headless=True, browser_dir=tmp_path / "profiles")
            ctx = await launch_site(pw, "example.test", opts)
            first = ctx.pages[0]
            a, b = await open_window(ctx), await open_window(ctx)
            assert a is first and b is not a and len(ctx.pages) == 2
            await a.goto(start.as_uri())
            moved = await click_through(a, a.locator("a"))
            assert moved.url.endswith("b.html") and a.is_closed() and len(ctx.pages) == 2
            await ctx.close()

    asyncio.run(go())


def test_open_profile_is_noticed(tmp_path):
    assert not profile_in_use(tmp_path)
    (tmp_path / "SingletonLock").symlink_to(f"host-{os.getpid()}")
    assert profile_in_use(tmp_path)


def test_invisible_recaptcha_does_not_stop_the_form(profile, tmp_path):
    page = tmp_path / "form.html"
    page.write_text("<h1>Apply</h1><label for='f'>First Name</label><input id='f'>"
                    "<div class='grecaptcha-badge' style='width:256px;height:60px'>"
                    "<iframe src='about:blank#recaptcha/anchor?size=invisible' style='width:256px;height:60px'></iframe></div>")
    rec, _, _ = _run(profile, tmp_path, page.as_uri())
    assert any(label == "First Name" for label, _ in rec.filled_items), rec.lines


def test_a_visible_check_on_its_own_stops(profile, tmp_path):
    page = tmp_path / "check.html"
    page.write_text("<h1>One more step</h1><div class='g-recaptcha' style='width:300px;height:80px'></div>")
    rec, _, _ = _run(profile, tmp_path, page.as_uri())
    assert "human" in rec.stop_reason


def test_sign_in_page_without_a_telling_heading(profile, tmp_path):
    page = tmp_path / "step.html"
    page.write_text("<h1>Ready to take the next step?</h1><p>Create an account or sign in.</p>"
                    "<label for='e'>Email address</label><input id='e' type='email'><button>Continue</button>")
    rec, _, _ = _run(profile, tmp_path, page.as_uri())
    assert "sign in" in rec.stop_reason and not rec.filled_items, rec.lines


def test_waits_for_the_step_after_a_resume_upload(profile, tmp_path):
    from jobhelper.postings import Posting

    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4")
    page = tmp_path / "upload.html"
    page.write_text("""<h1>Apply</h1><div id='s'><label for='r'>Upload a Resume/CV</label><input id='r' type='file'></div>
<script>document.querySelector('#r').onchange = () => setTimeout(() => {
  document.querySelector('#s').innerHTML = "<h2>Contact Details</h2><label for='f'>First Name</label><input id='f'>";
}, 6000);</script>""")

    async def go():
        from playwright.async_api import async_playwright
        async with async_playwright() as pw:
            opts = RunOptions(headless=True, browser_dir=tmp_path / "profiles")
            ctx = await launch_site(pw, "example.test", opts)
            rec = Logbook(tmp_path / "logs").start(Posting("Example Co", "Engineer", page.as_uri(), resume=resume))
            await run_posting(ctx, rec.posting, profile, None, opts, rec)
            await ctx.close()
            return rec

    rec = asyncio.run(go())
    assert any(label == "First Name" for label, _ in rec.filled_items), rec.lines
