"""The background run: hidden windows, one per posting, and (with --watch) your tracker checked on a schedule.

A notification is sent only when a posting needs you: a sign-in, a human check, a question that's yours,
or ready to submit.
"""
from __future__ import annotations

import asyncio
import os
import signal
from datetime import datetime, timedelta

from . import background, filler, mac, tracker
from .logbook import Logbook

CHECK_TIMES = ("08:40", "12:40", "16:40", "20:40")


def next_check(now: datetime, times=CHECK_TIMES) -> datetime:
    for day in (now, now + timedelta(days=1)):
        for t in times:
            hour, minute = map(int, t.split(":"))
            at = day.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if at > now:
                return at
    raise ValueError("no check times")


def why_it_needs_you(rec) -> str | None:
    """The notification for a finished posting, or None when there's nothing for you to do."""
    if rec.gone:
        return None
    name, reason = rec.posting.name, rec.stop_reason.lower()
    if rec.reached_review:
        return f"Ready to submit: {name}"
    if "verify you are human" in reason:
        return f"Human check: {name}"
    if "sign in" in reason:
        return None  # already told you when the wait began
    if "questions for you" in reason:
        return f"A question for you: {name}"
    return f"Needs you: {name}" if rec.page is not None else None


async def serve(load, profile, mapper, opts, log_dir: str, watch: bool, stop_ollama=None) -> None:
    """load(everything) -> (postings, on_finish). `everything` also retries postings tried before."""
    from playwright.async_api import async_playwright

    loop = asyncio.get_running_loop()
    stopping = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stopping.set)
    background.claim()

    contexts: dict[str, object] = {}
    locks: dict[str, asyncio.Lock] = {}
    open_pages: dict[str, object] = {}  # posting link -> its window, while it stays open
    tasks: dict[str, asyncio.Task] = {}  # posting link -> being worked on
    sem = asyncio.Semaphore(max(1, opts.max_tabs))
    awake = mac.KeepAwake()
    gave_up: set[str] = set()  # sites whose sign-in wait ran out: don't wait on them again

    async with async_playwright() as pw:
        async def wait_for_signin(page, posting) -> bool:
            """Watch the sign-in page until you've signed in there yourself. Touches nothing."""
            if posting.site in gave_up:
                return False
            background.notify(f"Sign in needed: {posting.name}. Run ./apply.sh show")
            print(f">>> Waiting for you to sign in: {posting.name} ({posting.site})", flush=True)
            end, clear = loop.time() + opts.signin_wait, 0
            while loop.time() < end:
                await asyncio.sleep(3)
                if page.is_closed():
                    return False
                snap = await filler.snapshot(page)
                # Two quiet looks in a row, so a page that's still loading doesn't count.
                clear = clear + 1 if (snap.fields or snap.buttons) and not (snap.password or snap.signin) else 0
                if clear >= 2:
                    return True
            gave_up.add(posting.site)
            return False

        async def get_context(site: str):
            if site not in contexts:
                contexts[site] = await filler.launch_site(pw, site, opts)
                contexts[site].on("close", lambda _=None, s=site: contexts.pop(s, None))
            return contexts[site]

        async def work(posting, logbook):
            async with locks.setdefault(posting.site, asyncio.Lock()), sem:
                rec = logbook.start(posting)
                ran = False
                if not opts.dry_run:
                    tracker.attempt(posting.link)
                try:
                    ctx = await get_context(posting.site)
                    await filler.run_limited(ctx, posting, profile, mapper, opts, rec, wait_for_signin)
                    ran = True
                    if rec.page is not None and not rec.page.is_closed():
                        if rec.gone:  # nothing to review: don't leave its window around
                            filler.release_window(ctx, rec.page)
                            await rec.page.close()
                        else:
                            open_pages[posting.link] = rec.page
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    rec.stop(f"Something went wrong: {type(e).__name__}: {e}")
                logbook.finish_posting(rec)
                logbook.write_summary()
                print(f"{posting.name}: {rec.status}. {rec.stop_reason}", flush=True)
                if opts.dry_run:
                    return
                if ran and not rec.stop_reason.startswith("Couldn't open"):
                    tracker.remember(posting.link, rec.status)
                    message = why_it_needs_you(rec)
                    if message:
                        background.notify(message)
                elif tracker.tried(posting.link):  # failed every time: say so once, then leave it
                    background.notify(f"Needs you (kept failing): {posting.name}")

        async def check(everything: bool):
            if everything:
                gave_up.clear()  # you asked: wait for sign-ins again
            try:
                postings, on_finish = await asyncio.wait_for(asyncio.to_thread(load, everything), 5 * 60)
            except Exception as e:
                print(f"Couldn't read the tracker: {type(e).__name__}: {e}", flush=True)
                return
            postings = [p for p in postings
                        if p.link not in tasks and (p.link not in open_pages or open_pages[p.link].is_closed())]
            waiting = sum(not page.is_closed() for page in open_pages.values())
            postings = postings[:max(0, opts.max_open - waiting - len(tasks))]
            print(f"{datetime.now():%Y-%m-%d %H:%M} {len(postings)} opening(s) to fill", flush=True)
            if not postings:
                return
            logbook = Logbook(log_dir, dry_run=opts.dry_run, on_finish=on_finish)
            awake.set(True)
            for p in postings:
                tasks[p.link] = asyncio.create_task(work(p, logbook))

        await check(everything=not watch)
        due = next_check(datetime.now())
        while not stopping.is_set():
            try:
                await asyncio.wait_for(stopping.wait(), 2)
            except asyncio.TimeoutError:
                pass
            for request in background.take_requests():
                if request == "all":
                    await check(everything=True)
                elif request == "show":
                    for site, ctx in list(contexts.items()):
                        for page in ctx.pages:
                            await mac.set_window(page, "normal")
                        pid = mac.browser_pid(filler.profile_dir(site, opts))
                        if pid:
                            mac.show(pid)
            if watch and datetime.now() >= due:  # wall clock: a check missed while asleep runs on wake
                await check(everything=False)
                due = next_check(datetime.now())
            for link in [k for k, t in tasks.items() if t.done()]:
                del tasks[link]
            for link in [k for k, p in open_pages.items() if p.is_closed()]:
                del open_pages[link]
            # a browser with no windows left still sits in the Dock: quit it
            for site, ctx in list(contexts.items()):
                if not ctx.pages and not (locks.get(site) and locks[site].locked()):
                    await filler.close_site(ctx, opts)
                    contexts.pop(site, None)
            awake.set(bool(tasks))
            if not tasks and stop_ollama:
                stop_ollama()
            if not watch and not tasks and not contexts:
                break

        for t in tasks.values():
            t.cancel()
        await asyncio.gather(*tasks.values(), return_exceptions=True)
        for ctx in list(contexts.values()):
            try:
                await filler.close_site(ctx, opts)
            except Exception:
                pass
    awake.set(False)
    if stop_ollama:
        stop_ollama()
    background.release()
