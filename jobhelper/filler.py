"""Drive the browser: open each posting, fill what it can, and stop before anything that's yours.

It never clicks Submit, never types a password, never ticks a consent box and never
creates an account. Windows stay open at the end so you can review and submit yourself.
"""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from pathlib import Path

from . import matcher
from .planner import Decision, PlanOptions, plan_page

EXTRACT_JS = Path(__file__).with_name("extract.js").read_text(encoding="utf-8")

# Buttons it may press to move forward, and words that make a button off-limits.
NEXT_RE = re.compile(r"^(next|continue|save (and|&) continue|save (and|&) next|next step|review|review application|proceed|continue to next step)$", re.I)
ENTRY_RE = re.compile(r"^(apply|apply now|apply for (this )?(job|position|role)|apply manually|start (my |your )?application|i'?m interested)$", re.I)
NEVER_RE = re.compile(
    r"submit|send|finish|complete|agree|accept|sign|log ?in|create|register|confirm|pay|purchase|authori[sz]e|certify|attest|"
    r"delete|remove|withdraw|cancel|linkedin|indeed|google|facebook|apple|microsoft|use my last|autofill|upload|join",
    re.I,
)
ADD_RE = re.compile(r"^\+?\s*add( another)?( work experience| experience| employment| education| school)?$", re.I)
SUBMIT_RE = re.compile(r"submit", re.I)


@dataclass
class RunOptions:
    dry_run: bool = False
    advance: bool = True
    max_pages: int = 10
    overwrite: bool = False
    trust_resume_names: bool = False
    headless: bool = False
    channel: str | None = None
    browser_dir: Path = Path("browser-profiles")
    max_tabs: int = 3
    keep_open: bool = True


# ------------------------------------------------------------------ reading the page
@dataclass
class Snapshot:
    fields: list[dict]
    buttons: list[dict]
    captcha: bool
    password: bool
    url: str
    heading: str
    frames: list  # Playwright Frame objects, indexed by field["frame"]


async def snapshot(page) -> Snapshot:
    fields, buttons, frames = [], [], []
    captcha = password = False
    heading = ""
    for frame in page.frames:
        try:
            data = await frame.evaluate(EXTRACT_JS, {})
        except Exception:
            continue  # detached or cross-process frame we can't read; skip it
        idx = len(frames)
        frames.append(frame)
        for f in data["fields"]:
            f["frame"] = idx
            fields.append(f)
        for b in data["buttons"]:
            b["frame"] = idx
            buttons.append(b)
        captcha = captcha or data["flags"]["captcha"]
        password = password or data["flags"]["password"]
        if frame == page.main_frame:
            heading = data.get("heading") or ""
    return Snapshot(fields, buttons, captcha, password, page.url, heading, frames)


async def settle(page, extra: float = 0.8) -> None:
    try:
        await page.wait_for_load_state("domcontentloaded", timeout=15000)
    except Exception:
        pass
    try:
        await page.wait_for_load_state("networkidle", timeout=6000)
    except Exception:
        pass
    await asyncio.sleep(extra)


def _loc(snap: Snapshot, frame_idx: int, jah_id: str):
    return snap.frames[frame_idx].locator(f'[data-jah-id="{jah_id}"]')


# ------------------------------------------------------------------ filling
async def _fill_text(loc, value: str) -> None:
    await loc.scroll_into_view_if_needed(timeout=5000)
    await loc.fill(value, timeout=8000)
    try:
        await loc.blur(timeout=2000)
    except Exception:
        pass


async def _pick_from_open_list(frame, page, wanted: list[str], mapper, question: str) -> str | None:
    """After a dropdown opens, click the option matching wanted. Returns the option text or None."""
    await asyncio.sleep(0.6)
    for scope in (frame, page.main_frame):
        opts = scope.locator('[role=option]:visible, [role=menuitem]:visible, li[data-automation-id*=promptOption]:visible')
        try:
            n = min(await opts.count(), 300)
        except Exception:
            continue
        if not n:
            continue
        texts = [(await opts.nth(i).inner_text()).strip() for i in range(n)]
        idx = matcher.choose_option(wanted, texts)
        if idx is None and mapper is not None:
            idx = mapper.pick_option(question, wanted[0], texts)
        if idx is None:
            return None
        await opts.nth(idx).click(timeout=5000)
        return texts[idx]
    return None


async def apply_decision(page, snap: Snapshot, d: Decision, mapper, rec) -> None:
    f = d.field
    loc = _loc(snap, f["frame"], f["id"])
    frame = snap.frames[f["frame"]]
    try:
        if d.action == "fill":
            await _fill_text(loc, d.value or "")
            rec.filled(d.label, d.value, d.reason)
        elif d.action == "select":
            opt = f["options"][d.option]
            await loc.select_option(value=opt["value"], timeout=8000)
            rec.filled(d.label, opt["text"], d.reason)
        elif d.action == "check":
            try:
                await loc.check(timeout=5000)
            except Exception:
                await loc.click(force=True, timeout=5000)
            rec.filled(d.label, "ticked", d.reason)
        elif d.action == "upload":
            await loc.set_input_files(d.value, timeout=15000)
            rec.filled(d.label, Path(d.value).name, d.reason)
        elif d.action == "choose":
            await _choose(page, frame, snap, d, mapper, rec)
        elif d.action == "leave":
            rec.left(d.label, d.reason, yours=d.yours, required=bool(f.get("required")))
        else:
            rec.skipped(d.label, d.reason)
    except Exception as e:  # one stubborn field shouldn't stop the rest
        rec.left(d.label, f"couldn't fill it ({type(e).__name__})", required=bool(f.get("required")))


async def _choose(page, frame, snap, d: Decision, mapper, rec) -> None:
    f = d.field
    loc = _loc(snap, f["frame"], f["id"])
    question = f.get("label") or f.get("groupLabel") or ""
    wanted = d.alternates or [d.value or ""]
    kind = f.get("kind")
    if kind in ("select", "radio"):
        texts = [o.get("text", "") for o in f.get("options") or []]
        idx = mapper.pick_option(question, wanted[0], texts) if mapper else None
        if idx is None:
            rec.left(d.label, f"couldn't match '{d.value}' to an option", required=bool(f.get("required")))
            return
        opt = f["options"][idx]
        if kind == "select":
            await loc.select_option(value=opt["value"], timeout=8000)
        else:
            r = _loc(snap, f["frame"], opt["id"])
            try:
                await r.check(timeout=5000)
            except Exception:
                await r.click(force=True, timeout=5000)
        rec.filled(d.label, opt["text"], d.reason + " + local model")
        return
    # Custom dropdowns (Workday and others): open, then click the matching option. Never press Enter.
    await loc.scroll_into_view_if_needed(timeout=5000)
    if kind == "combobox" and f.get("tag") == "input":
        await loc.fill(d.value or "", timeout=8000)
    else:
        await loc.click(timeout=5000)
    picked = await _pick_from_open_list(frame, page, wanted, mapper, question)
    if picked:
        rec.filled(d.label, picked, d.reason)
    else:
        try:
            await page.keyboard.press("Escape")
        except Exception:
            pass
        rec.left(d.label, f"couldn't match '{d.value}' in the list", required=bool(f.get("required")))


async def _select_radio(snap, d: Decision) -> None:
    f = d.field
    opt = f["options"][d.option]
    r = _loc(snap, f["frame"], opt["id"])
    try:
        await r.check(timeout=5000)
    except Exception:
        await r.click(force=True, timeout=5000)


# ------------------------------------------------------------------ one posting
def _usable(btn_text: str) -> bool:
    return bool(btn_text) and not NEVER_RE.search(btn_text)


def pick_next(buttons: list[dict], allow_entry: bool) -> dict | None:
    for b in buttons:
        t = (b.get("text") or "").strip()
        if _usable(t) and NEXT_RE.match(t):
            return b
    if allow_entry:
        for b in buttons:
            t = (b.get("text") or "").strip()
            if _usable(t) and ENTRY_RE.match(t):
                return b
    return None


async def _page_signature(page) -> str:
    try:
        return await page.evaluate(
            "() => location.href + '|' + document.title + '|' + "
            "[...document.querySelectorAll('h1,h2,h3')].map(h => h.textContent.trim()).join('/') + '|' + "
            "document.querySelectorAll('input,select,textarea').length"
        )
    except Exception:
        return page.url


async def _add_entries(page, snap: Snapshot, profile, rec, dry_run: bool) -> bool:
    """Press a section's 'Add' button when your profile has more jobs or schools than the form shows.
    Returns True if it pressed one (the caller reads the page again)."""
    have = {"work": 0, "edu": 0}
    for f in snap.fields:
        k = matcher.rule_key(f, profile)
        if k == "work.company":
            have["work"] += 1
        elif k == "edu.school":
            have["edu"] += 1
    for b in snap.buttons:
        t = (b.get("text") or "").strip()
        if not ADD_RE.match(t):
            continue
        kind = matcher.section_kind(b.get("section") or "") or matcher.section_kind(t)
        if kind not in ("work", "edu"):
            continue
        if profile.count(kind) > have[kind]:
            if dry_run:
                rec.note(f"Would press '{t}' to add a {'job' if kind == 'work' else 'school'} entry")
                continue
            await _loc(snap, b["frame"], b["id"]).click(timeout=5000)
            rec.note(f"Pressed '{t}' to add a {'job' if kind == 'work' else 'school'} entry")
            await settle(page, 0.6)
            return True
    return False


async def run_posting(context, posting, profile, mapper, opts: RunOptions, rec) -> None:
    page = await context.new_page()
    rec.page = page
    try:
        await page.goto(posting.link, wait_until="domcontentloaded", timeout=60000)
    except Exception as e:
        rec.stop(f"Couldn't open the posting link ({type(e).__name__})")
        return
    await settle(page, 1.5)

    state: dict = {}
    plan_opts = PlanOptions(overwrite=opts.overwrite, trust_resume_names=opts.trust_resume_names)
    for step in range(opts.max_pages):
        snap = await snapshot(page)
        rec.new_page(step + 1, page.url, snap.heading)
        if snap.captcha:
            rec.stop("A 'verify you are human' check is on the page. Please finish it yourself; I don't try those.")
            return
        if snap.password:
            rec.stop("This page asks you to sign in or create an account. That's yours: do it in this window, "
                     "or run 'login' for this site first, then run again.")
            return

        # Add job / school entries first (Workday-style 'Add' buttons), up to a few times.
        for _ in range(8):
            if not await _add_entries(page, snap, profile, rec, opts.dry_run):
                break
            snap = await snapshot(page)

        decisions = plan_page(snap.fields, profile, posting, mapper, plan_opts, state)
        fills = [d for d in decisions if d.action in ("fill", "select", "check", "upload", "choose")]

        if opts.dry_run:
            for d in decisions:
                if d.action in ("fill", "select", "check", "upload", "choose"):
                    rec.would_fill(d.label, d.value if d.action != "check" else "tick", d.reason)
                elif d.action == "leave":
                    rec.left(d.label, d.reason, yours=d.yours, required=bool(d.field.get("required")))
                else:
                    rec.skipped(d.label, d.reason)
            entry = pick_next(snap.buttons, allow_entry=not fills)
            if entry is not None:
                rec.note(f"Next it would press '{entry['text']}'")
            rec.stop("Dry run: read this page only. Nothing was typed, uploaded or pressed.")
            return

        for d in decisions:
            if d.action == "select" and d.field.get("kind") == "radio":
                try:
                    await _select_radio(snap, d)
                    rec.filled(d.label, d.value, d.reason)
                except Exception as e:
                    rec.left(d.label, f"couldn't pick it ({type(e).__name__})", required=bool(d.field.get("required")))
                continue
            await apply_decision(page, snap, d, mapper, rec)
            if d.action == "upload" and d.reason == "tailored resume":
                state["resume_uploaded"] = True
                await asyncio.sleep(1.5)  # let the site take the file

        if not opts.advance:
            rec.stop("Filled this page. Moving on is off (--no-advance).")
            return

        yours = [d for d in decisions if d.action == "leave" and d.yours]
        missing = [d for d in decisions if d.action == "leave" and d.field.get("required")]
        if yours or missing:
            rec.stop("This page has questions for you. Answer them, then press Next yourself.")
            return

        nxt = pick_next(snap.buttons, allow_entry=not fills)
        if nxt is None:
            if any(SUBMIT_RE.search(b.get("text") or "") for b in snap.buttons):
                rec.stop("Reached the page with Submit. Please review everything and submit it yourself.", done=True)
            else:
                rec.stop("No Next button I can safely press here. Please take it from here.")
            return
        before = await _page_signature(page)
        try:
            await _loc(snap, nxt["frame"], nxt["id"]).click(timeout=8000)
        except Exception as e:
            rec.stop(f"Couldn't press '{nxt['text']}' ({type(e).__name__})")
            return
        rec.note(f"Pressed '{nxt['text']}'")
        await settle(page, 1.5)
        if await _page_signature(page) == before:
            rec.stop(f"After '{nxt['text']}' the page didn't move. A field probably needs you; the site marks it.")
            return
    rec.stop(f"Stopped after {opts.max_pages} pages, as set by --max-pages.")


# ------------------------------------------------------------------ the whole run
def site_dir_name(site: str) -> str:
    return re.sub(r"[^a-z0-9.-]+", "_", site.lower()) or "default"


async def launch_site(pw, site: str, opts: RunOptions):
    user_dir = Path(opts.browser_dir) / site_dir_name(site)
    user_dir.mkdir(parents=True, exist_ok=True)
    kwargs = dict(headless=opts.headless, viewport=None, accept_downloads=False)
    if opts.channel:
        kwargs["channel"] = opts.channel
    return await pw.chromium.launch_persistent_context(str(user_dir), **kwargs)


async def run_all(postings, profile, mapper, opts: RunOptions, logbook) -> None:
    from playwright.async_api import async_playwright

    sem = asyncio.Semaphore(max(1, opts.max_tabs))
    contexts: dict[str, object] = {}
    locks: dict[str, asyncio.Lock] = {}

    async with async_playwright() as pw:
        async def get_context(site: str):
            lock = locks.setdefault(site, asyncio.Lock())
            async with lock:
                if site not in contexts:
                    contexts[site] = await launch_site(pw, site, opts)
                return contexts[site]

        async def worker(p):
            rec = logbook.start(p)
            async with sem:
                try:
                    ctx = await get_context(p.site)
                    await run_posting(ctx, p, profile, mapper, opts, rec)
                except Exception as e:
                    rec.stop(f"Something went wrong: {type(e).__name__}: {e}")
            logbook.finish_posting(rec)

        await asyncio.gather(*(worker(p) for p in postings))
        logbook.write_summary()
        print(logbook.console_summary())
        if opts.keep_open and not opts.headless:
            await asyncio.to_thread(
                input,
                "\nThe browser windows stay open so you can review and submit each application yourself.\n"
                "Press Enter here when you're done to close them. ",
            )
        for ctx in contexts.values():
            try:
                await ctx.close()
            except Exception:
                pass


async def login(site_url: str, opts: RunOptions, site: str) -> None:
    from playwright.async_api import async_playwright

    async with async_playwright() as pw:
        ctx = await launch_site(pw, site, opts)
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        await page.goto(site_url, wait_until="domcontentloaded", timeout=60000)
        print(f"\nA browser window opened for {site}. Sign in there yourself (or create your account there).")
        print("This tool never sees or saves your password; the site's own session is kept in "
              f"{Path(opts.browser_dir) / site_dir_name(site)} on this computer.")
        await asyncio.to_thread(input, "Press Enter here once you're signed in to close the window. ")
        await ctx.close()
