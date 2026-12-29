"""Drive the browser: open each posting, fill what it can, and stop before anything that's yours.

It never clicks Submit, never types a password, never ticks a consent box and never
creates an account. Windows stay open at the end so you can review and submit yourself.

Flow: one browser window per site opens first and waits on its sign-in page; you sign in to all of them
and press Enter once; then every posting is filled in those same windows. A site that asks for sign-in
later pauses just that posting and waits for you.

Every fill is read back, and "Filled" is only logged when the page kept the value. It never presses
Enter on a page: a search box that lists results only after Enter is left for you.
"""
from __future__ import annotations

import asyncio
import os
import plistlib
import re
from dataclasses import dataclass
from pathlib import Path

from . import mac, matcher, saved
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
    max_tabs: int = 6
    keep_open: bool = True
    prepare: bool = True  # open one window per site first so you can sign in to all of them at once
    unattended: bool = False  # background run: never asks the terminal anything
    max_open: int = 10  # draft windows kept waiting for you at once
    signin_wait: float = 2 * 60 * 60  # seconds a background run waits for you to sign in


# Time limits (seconds), so that nothing can hang or go round for ever.
READ_LIMIT = 15  # reading one frame
FIELD_LIMIT = 60  # filling one field, dropdown search included
POSTING_LIMIT = 8 * 60  # work on one posting; time spent waiting for your sign-in doesn't count
CLOSED_STATUS = (404, 410)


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
    signin: bool = False  # a sign-in / create-account page (even without a password box yet)
    closed: bool = False  # the posting has been taken down
    blocked: bool = False  # the site refused this browser


async def snapshot(page) -> Snapshot:
    fields, buttons, frames = [], [], []
    captcha = password = signin = closed = blocked = False
    heading = ""
    for frame in page.frames:
        try:
            data = await asyncio.wait_for(frame.evaluate(EXTRACT_JS, {}), READ_LIMIT)
        except Exception:
            continue  # detached, unresponsive or cross-process frame we can't read; skip it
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
        signin = signin or bool(data["flags"].get("signin"))
        if frame == page.main_frame:
            closed = bool(data["flags"].get("closed")) and not data["fields"][1:]
            blocked = bool(data["flags"].get("blocked")) and not data["fields"]
            heading = data.get("heading") or ""
    return Snapshot(fields, buttons, captcha, password, page.url, heading, frames, signin, closed, blocked)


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
# Every fill is read back. "Filled" in the log means the page really kept the value; anything else is
# reported as left for you, with the reason, so a site that silently ignores a click can't fool the log.
READ_JS = """el => {
  const t = el.tagName.toLowerCase();
  if (t === 'input' || t === 'textarea') return el.value || '';
  if (t === 'select') { const o = el.options[el.selectedIndex]; return o ? o.textContent.trim() : ''; }
  if (el.isContentEditable) return el.innerText || '';
  return el.textContent || '';
}"""

SELECTED_JS = """el => {
  if (el.tagName.toLowerCase() === 'input' && (el.type === 'radio' || el.type === 'checkbox')) return el.checked;
  for (const a of ['aria-checked', 'aria-pressed', 'aria-selected']) {
    const v = el.getAttribute(a); if (v === 'true') return true; if (v === 'false') return false;
  }
  if (/(^|[\\s_-])(selected|active|checked)([\\s_-]|$)/i.test(typeof el.className === 'string' ? el.className : '')) return true;
  return null;  // the page gives no sign either way
}"""

# What a custom dropdown shows once closed: its own text plus the small wrapper around it (pills, chips).
SHOWN_JS = """el => {
  const out = [el.value || '', el.textContent || ''];
  let p = el.parentElement;
  for (let h = 0; p && h < 4; h++, p = p.parentElement) {
    const c = p.cloneNode(true);
    c.querySelectorAll('label,legend,script,style,[role=listbox],[role=option],[class*=error i],[data-automation-id*=error]').forEach(n => n.remove());
    out.push(c.textContent || '');
    if (p.querySelectorAll('input:not([type=hidden]),select,textarea,[role=combobox],[aria-haspopup=listbox]').length > 1) break;
  }
  return out.join(' | ');
}"""

# Option-like elements (any popup, any framework). Elements already on screen before opening are marked
# data-jah-pre and ignored, so navigation menus and page lists never count as options.
OPTION_SEL = (
    "[role=option], [role=menuitem], [role=menuitemradio], [role=menuitemcheckbox], [role=treeitem], "
    "[data-automation-id=promptOption], [data-automation-id=promptLeafNode], [data-automation-id=menuItem], "
    "[id*='-option-'], [class*='select__option'], [class*='__option'], ul[role=listbox] > li, "
    "[class*='dropdown'] li, [class*='autocomplete'] li, [class*='suggest'] li, [class*='listbox'] li"
)
OPTIONS_JS = """({sel, mark}) => {
  const vis = e => { const r = e.getClientRects(); if (!r.length) return false; const s = getComputedStyle(e);
                     return s.visibility !== 'hidden' && s.display !== 'none'; };
  if (!mark) document.querySelectorAll('[data-jah-opt]').forEach(e => e.removeAttribute('data-jah-opt'));
  const els = [...document.querySelectorAll(sel)].filter(vis);
  if (mark) { els.forEach(e => e.setAttribute('data-jah-pre', '1')); return []; }
  const out = []; let n = 0;
  for (const e of els) {
    if (e.hasAttribute('data-jah-pre')) continue;
    if (e.querySelector(sel)) continue;            // a container, not a leaf option
    const text = (e.innerText || e.textContent || '').replace(/\\s+/g, ' ').trim();
    if (!text || text.length > 160) continue;
    e.setAttribute('data-jah-opt', String(n));
    const idAttr = (e.getAttribute('data-automation-id') || '') + ' ' + (typeof e.className === 'string' ? e.className : '');
    const collapsed = e.getAttribute('aria-expanded') === 'false' || /branch|parent|folder|expandable|has-?children/i.test(idAttr);
    out.push({n, text, collapsed});
    n++;
  }
  return out;
}"""


# Long lists (countries, degrees, schools) often draw only the rows in view. Scroll the list that holds them.
SCROLL_JS = """top => {
  let e = document.querySelector('[data-jah-opt]');
  for (; e && e !== document.body && e !== document.documentElement; e = e.parentElement) {
    if (e.scrollHeight > e.clientHeight + 4 && /(auto|scroll)/.test(getComputedStyle(e).overflowY)) {
      const before = e.scrollTop;
      e.scrollTop = top ? 0 : before + Math.max(40, e.clientHeight * 0.8);
      return top || e.scrollTop > before;
    }
  }
  return false;
}"""

# Workday's search-style dropdown keeps its choice in "pills"; the text in its box means nothing.
PILLS_JS = """el => {
  const box = el.closest('[data-automation-id=multiSelectContainer]') || el.parentElement;
  return [...box.querySelectorAll('[data-automation-id=selectedItem]')].map(n => n.textContent.trim()).join(' | ');
}"""


def _loose(s: str) -> str:
    return re.sub(r"[\s\-().,/_:]+", "", (s or "").lower())


def _same(got: str, want: str) -> bool:
    g, w = _loose(got), _loose(want)
    return bool(w) and (g == w or w in g or (g.isdigit() and w.isdigit() and g.lstrip("0") == w.lstrip("0")))


async def _read(loc) -> str:
    try:
        return await loc.evaluate(READ_JS, timeout=3000)
    except Exception:
        return ""


async def _fill_text(loc, value: str) -> bool:
    """Type a value and confirm the page kept it. Returns False if it can't be confirmed."""
    await loc.scroll_into_view_if_needed(timeout=5000)
    try:
        await loc.fill(value, timeout=8000)
    except Exception:
        pass
    ok = _same(await _read(loc), value)
    if not ok:
        # Masked inputs, date pickers and React-controlled boxes need real key presses.
        try:
            await loc.click(timeout=3000)
            await loc.press("ControlOrMeta+a", timeout=2000)
            await loc.press("Backspace", timeout=2000)
            await loc.press_sequentially(value, delay=25, timeout=15000)
        except Exception:
            pass
        ok = _same(await _read(loc), value)
    try:
        await loc.blur(timeout=2000)
    except Exception:
        pass
    return ok  # not re-read after blur: some boxes reformat what you typed (dates, phone numbers)


async def _mark_existing(scopes) -> None:
    for scope in scopes:
        try:
            await scope.evaluate(OPTIONS_JS, {"sel": OPTION_SEL, "mark": True})
        except Exception:
            pass


async def _visible_options(scopes) -> list[tuple[object, dict]]:
    out = []
    for scope in scopes:
        try:
            items = await scope.evaluate(OPTIONS_JS, {"sel": OPTION_SEL, "mark": False})
        except Exception:
            continue
        for it in items:
            out.append((scope, it))
    return out


async def _wait_options(scopes, timeout: float = 3.0) -> list[tuple[object, dict]]:
    end = asyncio.get_event_loop().time() + timeout
    while True:
        opts = await _visible_options(scopes)
        if opts or asyncio.get_event_loop().time() >= end:
            return opts
        await asyncio.sleep(0.25)


async def _click_option(scope, n: int) -> None:
    await scope.locator(f'[data-jah-opt="{n}"]').first.click(timeout=5000)


async def _shows(loc, picked: str, wanted: list[str], prompt: bool = False) -> bool:
    """After the list closes, does the field show what we picked?"""
    try:
        shown = await loc.evaluate(PILLS_JS if prompt else SHOWN_JS, timeout=3000)
    except Exception:
        return False
    sh = f" {matcher.norm(shown)} "
    code = re.search(r"\+\d{1,4}$", picked or "")  # phone country lists show only "+1" once chosen
    if code and code.group(0) in shown:
        return True
    for cand in [picked, *wanted]:
        c = matcher.norm(cand)
        if c and len(c) >= 2 and f" {c} " in sh:
            return True
    return False


async def _scroll(scopes, top: bool = False) -> bool:
    for scope in scopes:
        try:
            if await scope.evaluate(SCROLL_JS, top):
                await asyncio.sleep(0.2)
                return True
        except Exception:
            continue
    return False


async def _find_option(scopes, wanted: list[str], mapper, question: str, allow_model: bool = True):
    """Look for the wanted option, scrolling a long list to read all of it.
    Returns (scope, option, texts seen, picked by the model). The option is left on screen, ready to click."""
    exact = {matcher.norm(w) for w in wanted[:1]}
    seen: list[str] = []
    await _scroll(scopes, top=True)
    for _ in range(60):
        leaves = [(s, o) for s, o in await _visible_options(scopes) if not o["collapsed"]]
        for s, o in leaves:
            if matcher.norm(o["text"]) in exact:
                return s, o, seen or [o["text"]], False
        new = [o["text"] for _, o in leaves if o["text"] not in seen]
        seen += new
        if not new or not await _scroll(scopes):
            break
    by_model = False
    k = matcher.choose_option(wanted, seen) if seen else None
    if k is None and allow_model and mapper is not None and seen:
        k = await asyncio.to_thread(mapper.pick_option, question, wanted[0], seen)
        if k is not None and not matcher.plausible(wanted, seen[k]):
            k = None
        by_model = k is not None
    if k is None:
        return None, None, seen, False
    target = seen[k]
    await _scroll(scopes, top=True)
    for _ in range(60):
        for s, o in await _visible_options(scopes):
            if not o["collapsed"] and o["text"] == target:
                return s, o, seen, by_model
        if not await _scroll(scopes):
            break
    return None, None, seen, False


async def _focused_is_text(page) -> bool:
    for fr in page.frames:
        try:
            if await fr.evaluate("() => { const a = document.activeElement; return !!a && (a.tagName === 'INPUT' || a.tagName === 'TEXTAREA' || a.isContentEditable); }"):
                return True
        except Exception:
            continue
    return False


async def _choose_custom(page, frame, loc, f: dict, wanted: list[str], mapper, question: str, rec) -> tuple[str | None, str]:
    """Pick a value in any custom dropdown: Workday prompts, react-select, MUI, listboxes, search boxes.
    Tries clicking and typing to search, expands categories, and confirms the field shows the choice.
    Returns (picked text or None, why not)."""
    scopes = [frame] if frame == page.main_frame else [frame, page.main_frame]
    kind, tag = f.get("kind"), f.get("tag")
    prompt = bool(f.get("prompt"))
    searchable = kind == "combobox" and tag == "input"
    modes = [("type", wanted[0]), ("click", "")] if searchable else [("click", ""), ("type", wanted[0])]
    if matcher.SCHOOL_NAME.search(matcher.norm(wanted[0])):
        # school lists spell campuses their own way ("University - Campus"), so also search by the telling word
        words = [w for w in matcher.norm(wanted[0]).split() if w in matcher.core_words(wanted[0])]
        if words:
            modes.insert(1, ("type", words[-1]))
    seen_texts: list[str] = []
    why = "didn't find a matching option"
    await loc.scroll_into_view_if_needed(timeout=5000)

    async def close():
        try:
            await page.keyboard.press("Escape")
        except Exception:
            pass
        await asyncio.sleep(0.3)

    async def open_list() -> bool:
        await _mark_existing(scopes)
        try:
            await loc.click(timeout=5000)
        except Exception:
            try:
                await loc.click(force=True, timeout=3000)
            except Exception:
                return False
        await asyncio.sleep(0.4)
        return True

    for mode, query in modes:
        if not await open_list():
            continue
        if mode == "type":
            if not await _focused_is_text(page):
                try:
                    await loc.focus(timeout=2000)
                except Exception:
                    pass
            if not await _focused_is_text(page):
                continue
            try:
                await page.keyboard.press("ControlOrMeta+a")
                await page.keyboard.type(query, delay=40)
            except Exception:
                continue
        await _wait_options(scopes, 4.0)
        # A search box may still be showing its unfiltered list, so the model waits for the search result.
        allow_model = not (prompt and mode == "type")
        scope, o, seen, by_model = await _find_option(scopes, wanted, mapper, question, allow_model)
        seen_texts = seen or seen_texts

        # Categories (Workday-style "Social Media > LinkedIn"): open them one at a time. Some lists add the
        # children inline, others replace the list, so after each try we reopen the dropdown from the top.
        expanded: set[str] = set()
        while o is None and len(expanded) < 14:
            fold = next(((sc, x) for sc, x in await _visible_options(scopes)
                         if x["collapsed"] and x["text"] not in expanded), None)
            if fold is None:
                break
            expanded.add(fold[1]["text"])
            await _click_option(fold[0], fold[1]["n"])
            await asyncio.sleep(0.5)
            await _wait_options(scopes, 1.5)
            scope, o, seen, by_model = await _find_option(scopes, wanted, mapper, question, allow_model)
            seen_texts = seen or seen_texts
            if o is None:
                await close()
                if not await open_list():
                    break
                await _wait_options(scopes, 2.0)

        if o is not None:
            await _click_option(scope, o["n"])
            await asyncio.sleep(0.6)
            if await _visible_options(scopes):  # a multi-select leaves its list open
                await close()
            if await _shows(loc, o["text"], wanted, prompt=prompt):
                if by_model:
                    rec.note(f"The local model chose '{o['text']}' for '{question}' (wanted '{wanted[0]}'): check it")
                return o["text"], ""
            why = f"clicked '{o['text']}' but the field doesn't show it"
        if mode == "type" and searchable:  # don't leave unmatched text sitting in the box
            try:
                await loc.fill("", timeout=2000)
            except Exception:
                pass
        await close()
    if seen_texts:
        why = f"{why} (options seen: {', '.join(seen_texts[:8])})"
    return None, why


async def apply_decision(page, snap: Snapshot, d: Decision, mapper, rec) -> None:
    try:
        await asyncio.wait_for(_apply(page, snap, d, mapper, rec), FIELD_LIMIT)
    except asyncio.TimeoutError:
        rec.left(d.label, f"took longer than {FIELD_LIMIT} seconds; moved on", required=bool(d.field.get("required")))
        try:
            await asyncio.wait_for(page.keyboard.press("Escape"), 5)  # close a list it left open
        except Exception:
            pass


async def _apply(page, snap: Snapshot, d: Decision, mapper, rec) -> None:
    if d.reason.startswith(saved.HOW):
        mapper = None  # an option is matched by its words or left for you, never guessed
    f = d.field
    loc = _loc(snap, f["frame"], f["id"])
    frame = snap.frames[f["frame"]]
    req = bool(f.get("required"))
    try:
        if d.action == "fill":
            if await _fill_text(loc, d.value or ""):
                rec.filled(d.label, d.value, d.reason)
            else:
                rec.left(d.label, "typed it but the page didn't keep it", required=req)
        elif d.action == "select":
            opt = f["options"][d.option]
            await loc.select_option(value=opt["value"], timeout=8000)
            if _same(await _read(loc), opt["text"]):
                rec.filled(d.label, opt["text"], d.reason)
            else:
                rec.left(d.label, f"picked '{opt['text']}' but the page didn't keep it", required=req)
        elif d.action == "check":
            try:
                await loc.check(timeout=5000)
            except Exception:
                await loc.click(force=True, timeout=5000)
            state = await loc.evaluate(SELECTED_JS)
            if state is False:
                rec.left(d.label, "ticked it but it didn't stay ticked", required=req)
            else:
                rec.filled(d.label, "ticked", d.reason)
        elif d.action == "upload":
            await loc.set_input_files(d.value, timeout=15000)
            name = Path(d.value).name
            await asyncio.sleep(1.2)
            seen = False
            try:
                seen = bool(await loc.evaluate("el => !!(el.files && el.files.length)"))
            except Exception:
                pass
            if not seen:
                try:
                    seen = await page.get_by_text(name, exact=False).count() > 0
                except Exception:
                    pass
            rec.filled(d.label, name, d.reason + ("" if seen else "; sent it, check the page shows the file"))
        elif d.action == "choose":
            await _choose(page, frame, snap, d, mapper, rec)
        elif d.action == "leave":
            rec.left(d.label, d.reason, yours=d.yours, required=req)
        else:
            rec.skipped(d.label, d.reason)
    except Exception as e:  # one stubborn field shouldn't stop the rest
        rec.left(d.label, f"couldn't fill it ({type(e).__name__})", required=req)


async def _choose(page, frame, snap, d: Decision, mapper, rec) -> None:
    f = d.field
    loc = _loc(snap, f["frame"], f["id"])
    question = f.get("label") or f.get("groupLabel") or ""
    wanted = d.alternates or [d.value or ""]
    kind = f.get("kind")
    req = bool(f.get("required"))
    if kind in ("select", "radio"):
        texts = [o.get("text", "") for o in f.get("options") or []]
        idx = await asyncio.to_thread(mapper.pick_option, question, wanted[0], texts) if mapper else None
        if idx is not None and not matcher.plausible(wanted, texts[idx]):
            idx = None
        if idx is None:
            rec.left(d.label, f"couldn't match '{d.value}' to an option", required=req)
            return
        opt = f["options"][idx]
        if kind == "select":
            await loc.select_option(value=opt["value"], timeout=8000)
        else:
            await _click_radio(_loc(snap, f["frame"], opt["id"]))
        rec.filled(d.label, opt["text"], d.reason + " + local model")
        return
    picked, why = await _choose_custom(page, frame, loc, f, wanted, mapper, question, rec)
    if picked:
        rec.filled(d.label, picked, d.reason)
    else:
        rec.left(d.label, f"couldn't set '{d.value}': {why}", required=req)


async def _click_radio(r) -> bool:
    """Select a radio / custom radio / Yes-No button and check it took. False only if the page says it didn't."""
    try:
        await r.check(timeout=4000)
    except Exception:
        try:
            await r.click(timeout=4000)
        except Exception:
            await r.click(force=True, timeout=4000)
    for _ in range(10):  # React sites (Ashby) mark the choice a moment after the click
        try:
            if (await r.evaluate(SELECTED_JS)) is not False:
                return True
        except Exception:
            return True
        await asyncio.sleep(0.2)
    return False


async def _select_radio(snap, d: Decision) -> None:
    f = d.field
    opt = f["options"][d.option]
    if not await _click_radio(_loc(snap, f["frame"], opt["id"])):
        raise RuntimeError("didn't stay selected")


# ------------------------------------------------------------------ one window per posting
async def open_window(context):
    """A window for one posting. A saved profile starts with one blank window: use that before opening more."""
    lock = getattr(context, "_jah_lock", None)
    if lock is None:
        lock = context._jah_lock = asyncio.Lock()
        context._jah_used = set()
    async with lock:
        page = next((p for p in context.pages if p not in context._jah_used), None)
        if page is None and getattr(context, "_jah_hidden", False):
            page = await mac.new_window(context)  # never new_page(): that one would show on screen
        if page is None and context.pages:
            try:  # a real window, not a tab inside another posting's window
                cdp = await context.new_cdp_session(context.pages[0])
                async with context.expect_page(timeout=10000) as info:
                    await cdp.send("Target.createTarget", {"url": "about:blank", "newWindow": True, "background": True})
                page = await info.value
                await cdp.detach()
            except Exception:
                page = None
        if page is None:
            page = await context.new_page()
        context._jah_used.add(page)
        return page


def release_window(context, page) -> None:
    """This posting is done with its window (closed or blocked): the next one can have it."""
    getattr(context, "_jah_used", set()).discard(page)


async def click_through(page, locator, rec=None):
    """Press a button. If the site opens the next step in a new window, carry on there and close the old one."""
    before = set(page.context.pages)
    await locator.click(timeout=8000)
    await settle(page, 1.5)
    for other in page.context.pages:
        if other not in before and await other.opener() == page:
            getattr(page.context, "_jah_used", set()).add(other)
            await settle(other, 1.0)
            await page.close()
            if rec is not None:
                rec.page = other
            return other
    return page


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
        return await asyncio.wait_for(page.evaluate(
            "() => location.href + '|' + document.title + '|' + "
            "[...document.querySelectorAll('h1,h2,h3')].map(h => h.textContent.trim()).join('/') + '|' + "
            "document.querySelectorAll('input,select,textarea').length"
        ), READ_LIMIT)
    except Exception:
        return page.url


UPLOAD_WAIT = 30  # seconds a page with no Next button gets to move on after taking your resume


async def _moved_on(page, before: str, can_press: bool) -> bool:
    """True once the page has turned into something else and stopped changing. With a Next button already
    there it only looks once; without one it waits, for a limited time."""
    loop = asyncio.get_running_loop()
    end = loop.time() + (0 if can_press else UPLOAD_WAIT)
    now = await _page_signature(page)
    while now == before and loop.time() < end:
        await asyncio.sleep(1)
        now = await _page_signature(page)
    if now == before:
        return False
    for _ in range(10):  # let the new step finish drawing
        await settle(page, 1.5)
        later = await _page_signature(page)
        if later == now:
            break
        now = later
    return True


async def _add_entries(page, snap: Snapshot, profile, rec, dry_run: bool, pressed: dict | None = None) -> bool:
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
        if pressed is not None and pressed.get(kind) == have[kind]:
            continue  # the last press added nothing: don't keep pressing
        if profile.count(kind) > have[kind]:
            if dry_run:
                rec.note(f"Would press '{t}' to add a {'job' if kind == 'work' else 'school'} entry")
                continue
            if pressed is not None:
                pressed[kind] = have[kind]
            await _loc(snap, b["frame"], b["id"]).click(timeout=5000)
            rec.note(f"Pressed '{t}' to add a {'job' if kind == 'work' else 'school'} entry")
            await settle(page, 0.6)
            return True
    return False


async def run_posting(context, posting, profile, mapper, opts: RunOptions, rec, wait_for_signin=None, page=None) -> None:
    """`wait_for_signin(page, posting)` is called when the page asks you to sign in. It pauses until you've
    signed in yourself in this same window, and returns True if the page is past the sign-in."""
    if page is None:
        page = await open_window(context)
        rec.page = page
        try:
            response = await page.goto(posting.link, wait_until="domcontentloaded", timeout=60000)
        except Exception as e:
            rec.stop(f"Couldn't open the posting link ({type(e).__name__})")
            return
        if response is not None and response.status in CLOSED_STATUS:
            rec.unavailable(f"This posting is no longer open (the site answered {response.status}).", closed=True)
            return
        await settle(page, 1.5)
    else:  # the window prepared (and signed in) before filling started
        rec.page = page
        await settle(page, 1.0)

    state: dict = {}
    plan_opts = PlanOptions(overwrite=opts.overwrite, trust_resume_names=opts.trust_resume_names)
    visited: set[str] = set()
    for step in range(opts.max_pages):
        snap = await snapshot(page)
        rec.new_page(step + 1, page.url, snap.heading)
        if snap.closed:
            rec.unavailable("This posting is no longer open.", closed=True)
            return
        if snap.blocked:
            rec.unavailable("The site blocked this browser. Skipped; I don't try to get around that.")
            return
        if snap.captcha:
            rec.stop("A 'verify you are human' check is on the page. Please finish it yourself; I don't try those.")
            return
        if snap.password or snap.signin:
            signed_in = False
            if wait_for_signin is not None and not opts.dry_run:
                rec.note("Page asks you to sign in; paused for you to do it in this window")
                rec.waiting = True  # doesn't count against the posting's time limit
                try:
                    signed_in = await wait_for_signin(page, posting)
                finally:
                    rec.waiting = False
                if signed_in:
                    page = rec.page
                    await settle(page, 1.5)
                    snap = await snapshot(page)
                    rec.note("You signed in; carrying on")
                    if snap.captcha:
                        rec.stop("A 'verify you are human' check is on the page. Please finish it yourself; I don't try those.")
                        return
            if not signed_in or snap.password or snap.signin:
                rec.stop("This page asks you to sign in or create an account. That's yours: do it in this window, "
                         "then run again.")
                return

        if not posting.pay:  # the range is usually on the first page only
            try:
                posting.pay = saved.find_pay(posting.notes) or saved.find_pay(await page.inner_text("body", timeout=5000))
            except Exception:
                pass

        # Add job / school entries first (Workday-style 'Add' buttons), up to a few times.
        pressed: dict = {}
        for _ in range(8):
            if not await _add_entries(page, snap, profile, rec, opts.dry_run, pressed):
                break
            snap = await snapshot(page)

        # In a thread: a slow model answer mustn't freeze the other windows.
        decisions = await asyncio.to_thread(plan_page, snap.fields, profile, posting, mapper, plan_opts, state)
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

        uploading = any(d.action == "upload" and d.reason == "tailored resume" for d in decisions)
        first_look = await _page_signature(page) if uploading else None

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

        # Some sites (Talemetry) read the resume and then show the next step on their own. Give that time
        # before judging this page: its buttons and questions may be gone already.
        if uploading and await _moved_on(page, first_look, can_press=pick_next(snap.buttons, False) is not None):
            rec.note("The site moved to its next step after the upload")
            continue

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
        visited.add(before)
        try:
            page = await click_through(page, _loc(snap, nxt["frame"], nxt["id"]), rec)
        except Exception as e:
            rec.stop(f"Couldn't press '{nxt['text']}' ({type(e).__name__})")
            return
        rec.note(f"Pressed '{nxt['text']}'")
        after = await _page_signature(page)
        if after != before and after in visited:
            rec.stop(f"'{nxt['text']}' led back to a page it had already filled. Stopped so it doesn't go round.")
            return
        if after == before:
            rec.stop(f"After '{nxt['text']}' the page didn't move. A field probably needs you; the site marks it.")
            return
    rec.stop(f"Stopped after {opts.max_pages} pages, as set by --max-pages.")


async def run_limited(context, posting, profile, mapper, opts: RunOptions, rec, wait_for_signin=None, page=None,
                      limit: float | None = None) -> None:
    """run_posting, given up on once it has worked longer than the limit."""
    limit = POSTING_LIMIT if limit is None else limit
    task = asyncio.ensure_future(
        run_posting(context, posting, profile, mapper, opts, rec, wait_for_signin, page=page))
    worked = 0.0
    try:
        while True:
            done, _ = await asyncio.wait({task}, timeout=1)
            if done:
                return task.result()
            if not rec.waiting:
                worked += 1
            if worked >= limit:
                rec.stop(f"Gave up after {int(limit)} seconds on this posting. Please take it from here.")
                return
    finally:
        if not task.done():
            task.cancel()
            await asyncio.wait({task}, timeout=10)


# ------------------------------------------------------------------ the whole run
def site_dir_name(site: str) -> str:
    return re.sub(r"[^a-z0-9.-]+", "_", site.lower()) or "default"


def installed_chrome() -> str | None:
    """Major version of your installed Google Chrome on a Mac, or None."""
    try:
        with open("/Applications/Google Chrome.app/Contents/Info.plist", "rb") as fh:
            return plistlib.load(fh)["CFBundleShortVersionString"].split(".")[0]
    except (OSError, KeyError, ValueError):
        return None


def profile_dir(site: str, opts: RunOptions) -> Path:
    """The saved browser profile for a site. An older Chrome can't safely open a profile that a newer
    browser wrote, so in that case your Chrome gets its own profile next to it."""
    base = Path(opts.browser_dir) / site_dir_name(site)
    if opts.channel != "chrome":
        return base
    own = base.with_name(base.name + "-chrome")
    if own.exists():
        return own
    mine = installed_chrome()
    try:
        last = (base / "Last Version").read_text().split(".")[0]
    except OSError:
        return base
    return own if mine and int(last) > int(mine) else base


def profile_in_use(user_dir: Path) -> bool:
    """True if a browser already has this profile open. Launching into it again only makes a blank window."""
    try:
        pid = int(os.readlink(user_dir / "SingletonLock").rsplit("-", 1)[1])
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except (OSError, ValueError, IndexError):
        return False


async def launch_site(pw, site: str, opts: RunOptions):
    user_dir = profile_dir(site, opts)
    if profile_in_use(user_dir) and runs_hidden(opts):
        # left behind by a run that ended abruptly: carry on in it, and leave its windows as they are
        ctx = await mac.attach(pw, user_dir)
        if ctx:
            ctx._jah_lock, ctx._jah_used = asyncio.Lock(), set(ctx.pages)
            return ctx
    if profile_in_use(user_dir):
        raise RuntimeError(f"the saved browser profile for {site} is already open. Close that window "
                           "(or run ./apply.sh stop) and try again")
    user_dir.mkdir(parents=True, exist_ok=True)
    # windows hidden behind others must keep working
    args = ["--hide-crash-restore-bubble", "--disable-backgrounding-occluded-windows",
            "--disable-renderer-backgrounding", "--disable-background-timer-throttling"]
    if runs_hidden(opts):
        ctx = await mac.launch_hidden(pw, user_dir, args)
    else:
        kwargs = dict(headless=opts.headless, viewport=None, accept_downloads=False, args=args)
        if opts.channel and opts.channel != "chromium":
            kwargs["channel"] = opts.channel
        ctx = await pw.chromium.launch_persistent_context(str(user_dir), **kwargs)
    for extra in ctx.pages[1:]:  # windows the browser restored from last time
        await extra.close()
    return ctx


def runs_hidden(opts: RunOptions) -> bool:
    return opts.unattended and not opts.headless and opts.channel == "chrome" and mac.can_hide()


async def close_site(ctx, opts: RunOptions) -> None:
    try:
        await asyncio.wait_for(mac.quit_browser(ctx) if runs_hidden(opts) else ctx.close(), 30)
    except Exception:
        pass  # already gone (you quit it, or it crashed): nothing left to close


async def prepare_site(ctx, posting) -> tuple[object, str]:
    """Open a site's first posting and press only the entry buttons (Apply / Apply Manually) until the page
    asks you to sign in, so the window is waiting where you need it. Never fills or presses Next.
    Returns (page, state): signin | captcha | form | job-page | failed."""
    page = await open_window(ctx)
    try:
        await page.goto(posting.link, wait_until="domcontentloaded", timeout=60000)
    except Exception:
        return page, "failed"
    await settle(page, 1.5)
    state = "job-page"
    for _ in range(4):
        snap = await snapshot(page)
        if snap.captcha:
            return page, "captcha"
        if snap.password or snap.signin:
            return page, "signin"
        if any(f.get("kind") not in ("file",) for f in snap.fields if f.get("required")):
            return page, "form"
        entry = next((b for b in snap.buttons
                      if _usable((b.get("text") or "").strip()) and ENTRY_RE.match((b.get("text") or "").strip())), None)
        if entry is None:
            break
        before = await _page_signature(page)
        try:
            page = await click_through(page, _loc(snap, entry["frame"], entry["id"]))
        except Exception:
            break
        if await _page_signature(page) == before:
            break
        state = "form"
    return page, state


async def run_all(postings, profile, mapper, opts: RunOptions, logbook) -> None:
    from playwright.async_api import async_playwright

    sem = asyncio.Semaphore(max(1, opts.max_tabs))
    contexts: dict[str, object] = {}
    locks: dict[str, asyncio.Lock] = {}
    signin_locks: dict[str, asyncio.Lock] = {}
    interactive = not opts.headless

    async with async_playwright() as pw:
        async def get_context(site: str):
            lock = locks.setdefault(site, asyncio.Lock())
            async with lock:
                if site not in contexts:
                    contexts[site] = await launch_site(pw, site, opts)
                    contexts[site].on("close", lambda _=None, s=site: contexts.pop(s, None))
                return contexts[site]

        async def wait_for_signin(page, posting) -> bool:
            """Pause on a sign-in page. You sign in yourself in this window; I never type credentials.
            One site is asked at a time, so two postings on the same site don't prompt over each other."""
            if not interactive:
                return False
            async with signin_locks.setdefault(posting.site, asyncio.Lock()):
                # Another posting on this site may have just been signed in (same browser, same session).
                try:
                    await page.reload(wait_until="domcontentloaded", timeout=30000)
                    await settle(page, 1.0)
                    sn = await snapshot(page)
                    if not (sn.password or sn.signin):
                        return True
                except Exception:
                    pass
                try:
                    await page.bring_to_front()
                except Exception:
                    pass
                print(f"\n>>> {posting.company} - {posting.role}: this page needs you to sign in.\n"
                      f"    In the browser window for {posting.site}, sign in (or create your account) yourself.\n"
                      "    I never type passwords. Leave the window open.")
                try:
                    await asyncio.to_thread(input, "    Press Enter here once you're signed in and I'll carry on filling. ")
                except EOFError:
                    return False
                await settle(page, 1.0)
                return True

        # Step 1: one window per site, each waiting on its own sign-in page. You sign in to all of them,
        # press Enter once, and the filling below uses those same windows (same session).
        prepared: dict[str, object] = {}
        if opts.prepare and interactive and not opts.dry_run:
            first: dict[str, object] = {}
            for p in postings:
                first.setdefault(p.site, p)

            async def prep(site, p):
                ctx = await get_context(site)
                try:
                    return site, await prepare_site(ctx, p)
                except Exception as e:
                    return site, (None, f"failed ({type(e).__name__})")

            results = await asyncio.gather(*(prep(site, p) for site, p in first.items()))
            say = {"signin": "waiting on its sign-in page", "captcha": "has a 'verify you are human' check: do that yourself",
                   "form": "is on the application form", "job-page": "is on the job page (sign in if the site asks)",
                   "failed": "didn't load"}
            print("\nOne browser window is open for each site:")
            for site, (page, state) in results:
                if page is not None:
                    prepared[site] = page
                print(f"  {site}: {say.get(state, state)}")
            print("\nSign in (or create your account) yourself in each window. I never type passwords. Leave the windows open.")
            await asyncio.to_thread(input, "Press Enter here once, when you're signed in everywhere, and I'll fill them side by side. ")

        async def worker(p):
            rec = logbook.start(p)
            async with sem:
                try:
                    ctx = await get_context(p.site)
                    pg = prepared.pop(p.site, None)  # the first posting on a site reuses its prepared window
                    await run_limited(ctx, p, profile, mapper, opts, rec, wait_for_signin, page=pg)
                    if rec.gone and rec.page is not None:
                        release_window(ctx, rec.page)
                except Exception as e:
                    rec.stop(f"Something went wrong: {type(e).__name__}: {e}")
            logbook.finish_posting(rec)

        await asyncio.gather(*(worker(p) for p in postings))
        logbook.write_summary()
        print(logbook.console_summary())
        if opts.keep_open and not opts.headless:
            try:
                await asyncio.to_thread(
                    input,
                    "\nThe browser windows stay open so you can review and submit each application yourself.\n"
                    "Press Enter here when you're done to close them. ",
                )
            except EOFError:
                pass
        for ctx in list(contexts.values()):
            try:
                await ctx.close()
            except Exception:
                pass


async def login(site_url: str, opts: RunOptions, site: str) -> None:
    from playwright.async_api import async_playwright

    async with async_playwright() as pw:
        ctx = await launch_site(pw, site, opts)
        page = await open_window(ctx)
        await page.goto(site_url, wait_until="domcontentloaded", timeout=60000)
        print(f"\nA browser window opened for {site}. Sign in there yourself (or create your account there).")
        print("Note: some sites (Workday) drop the sign-in when this window closes. Prefer 'run': it now pauses "
              "at the sign-in page and carries on in the same window.")
        print("This tool never sees or saves your password; the site's own session is kept in "
              f"{profile_dir(site, opts)} on this computer.")
        await asyncio.to_thread(input, "Press Enter here once you're signed in to close the window. ")
        await ctx.close()
