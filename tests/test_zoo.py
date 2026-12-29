"""Generic-widget test: the real filler against tests/zoo_form.html (a page of tricky, framework-style widgets).

These are the control types that real application systems (Workday, Greenhouse, Lever, Ashby, SmartRecruiters,
iCIMS, Taleo, company-built forms) are made of. Passing here means the filler handles the *kind* of control, not a
single site. Skipped where no Playwright browser is installed.
"""
import asyncio
from pathlib import Path

import pytest

from jobhelper.filler import RunOptions, run_posting
from jobhelper.logbook import Logbook
from jobhelper.postings import Posting

ZOO = Path(__file__).with_name("zoo_form.html").resolve()


def _have_browser():
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            pw.chromium.launch().close()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _have_browser(), reason="no Playwright browser installed")


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    from jobhelper.profile import load_profile
    tmp = tmp_path_factory.mktemp("zoo")
    profile = load_profile(Path(__file__).resolve().parents[1] / "profile.example.yaml")
    resume = tmp / "Jane_Doe_Resume_Example_Co.pdf"
    resume.write_bytes(b"%PDF-1.4\n%test\n")
    posting = Posting("Example Co", "Software Engineer I", ZOO.as_uri(), resume=resume)
    opts = RunOptions(headless=True)
    book = Logbook(tmp / "logs")

    async def go():
        from playwright.async_api import async_playwright
        async with async_playwright() as pw:
            browser = await pw.chromium.launch()
            ctx = await browser.new_context()
            rec = book.start(posting)
            await run_posting(ctx, posting, profile, None, opts, rec)
            page = rec.page
            vals = await page.evaluate("""() => ({
                hear: [...document.querySelectorAll('#hear-pills .pill')].map(p => p.textContent),
                state: document.querySelector('#st-val').textContent,
                country: document.querySelector('#cty').selectedOptions[0].textContent,
                prev: [...document.querySelectorAll('#prev button.yn')].map(b => b.getAttribute('aria-pressed')),
                auth: [...document.querySelectorAll('#auth button.yn')].map(b => b.getAttribute('aria-pressed')),
                relatives: [...document.querySelectorAll('.rr')].map(r => r.getAttribute('aria-checked')),
                from: document.querySelector('#from').value,
                email: document.querySelector('sr-field').shadowRoot.querySelector('input').value,
                files: document.querySelector('#resume').files.length,
                city: document.querySelector('#loc').textContent,
            })""")
            await browser.close()
            return rec, vals

    return asyncio.run(go())


def test_hierarchical_multiselect_expands_category_and_confirms(result):
    rec, v = result
    assert v["hear"] == ["LinkedIn"]            # opened "Social Media", then picked the leaf


def test_searchable_combobox_in_portal(result):
    assert result[1]["state"] == "California"   # typed to filter, clicked the option, saw it in the box


def test_native_select(result):
    assert result[1]["country"] == "United States"


def test_yes_no_buttons_and_aria_radios(result):
    _, v = result
    assert v["prev"] == ["false", "true"]       # "No" from the profile's standard answer
    assert v["relatives"] == ["false", "true"]


def test_work_authorization_is_never_answered(result):
    rec, v = result
    assert v["auth"] == [None, None]            # Yes/No buttons never clicked (no aria-pressed ever set)
    assert any("authorized" in label.lower() and yours for label, _, yours, _ in rec.left_items)


def test_key_press_only_date_box(result):
    assert result[1]["from"] == "06/2024"       # plain fill is discarded by the page; typed keys work


def test_shadow_dom_input(result):
    assert result[1]["email"] == "jane.doe@example.com"


def test_hidden_file_input_gets_the_resume(result):
    assert result[1]["files"] == 1


def test_dropdown_that_ignores_clicks_is_reported_not_claimed(result):
    rec, v = result
    assert v["city"].strip() == "Select One"
    assert not any(label == "City" for label, _ in rec.filled_items)
    assert any(label == "City" for label, *_ in rec.left_items)


def test_never_presses_enter_outside_a_search_box_or_submits(result):
    rec, _ = result
    assert not any("submit" in line.lower() and "pressed" in line.lower() for line in rec.lines)


def _snap(html):
    from jobhelper.filler import snapshot

    async def go():
        from playwright.async_api import async_playwright
        async with async_playwright() as pw:
            b = await pw.chromium.launch()
            page = await b.new_page()
            await page.set_content(html)
            s = await snapshot(page)
            await b.close()
            return s
    return asyncio.run(go())


def test_sign_in_page_detected_with_and_without_password_box():
    email_only = _snap("<h1>Sign in</h1><label>Email<input type=email></label><button>Continue</button>")
    with_pw = _snap("<h1>Welcome</h1><input type=email><input type=password>")
    zoo_like = _snap("<h1>My Information</h1><label>First name<input></label><label>Last name<input></label>")
    assert email_only.signin and with_pw.password and not zoo_like.signin and not zoo_like.password


def test_skip_filter_leaves_out_citi_rows():
    from jobhelper.__main__ import _filter, build_parser
    args = build_parser().parse_args(["run", "--csv", "x.csv", "--skip", "Acme", "--skip", "Initech"])
    posts = [Posting("Acme", "Full Stack Java Developer", "http://a"), Posting("Globex", "Software Engineer I", "http://b"),
             Posting("Initech", "Software Engineer II", "http://c")]
    assert [p.company for p in _filter(posts, args)] == ["Globex"]
