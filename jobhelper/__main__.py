"""Command line: python -m jobhelper {check,login,run} ..."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import sys
from datetime import date
from pathlib import Path

from . import __version__, background
from .llm import DEFAULT_MODEL, DEFAULT_URL, OllamaMapper
from .logbook import Logbook
from .postings import Posting, load_csv, site_of
from .profile import ProfileError, load_profile


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--profile", default="profile.yaml", help="your profile file (default: profile.yaml)")
    src = p.add_argument_group("where the postings come from (CSV or your Google Sheet)")
    src.add_argument("--csv", help="a CSV file of postings (e.g. downloaded from your sheet)")
    src.add_argument("--sheet", help="Google Sheet ID or URL (default: settings.sheet in profile.yaml)")
    src.add_argument("--tab", action="append", help="sheet tab to read; repeat for more (default: newest date tab)")
    p.add_argument("--resume-dir", help="folder of tailored resumes, matched to postings by company and role")
    p.add_argument("--secrets-dir", default="secrets", help="where your Google OAuth files live (default: secrets)")
    p.add_argument("--only", help="only postings whose company or role contains this text")
    p.add_argument("--rows", help="only these sheet/CSV row numbers, e.g. 3,5,9")
    p.add_argument("--limit", type=int, help="at most this many postings")
    p.add_argument("--include-done", action="store_true", help="also rows whose status says applied/filled")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="jobhelper", description="Fill job applications from your profile; you review and submit.")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("check", help="check your profile, postings, resumes and Ollama without opening a browser")
    _common(c)

    lg = sub.add_parser("login", help="open a site's saved browser profile so you can sign in yourself, once")
    lg.add_argument("url", help="any page on the site, e.g. the posting link")
    lg.add_argument("--site", help="name of the saved browser profile (default: the link's host)")
    lg.add_argument("--browser-dir", default="browser-profiles")
    lg.add_argument("--channel", help="use an installed browser: chrome or msedge")

    r = sub.add_parser("run", help="open postings, fill forms, stop before submit")
    _common(r)
    r.add_argument("--dry-run", action="store_true", help="only read each page and log what it would fill")
    r.add_argument("--no-advance", action="store_true", help="fill the first page only; don't press Next")
    r.add_argument("--max-pages", type=int, default=10)
    r.add_argument("--max-tabs", type=int, default=6, help="postings filled at the same time (default 6)")
    r.add_argument("--no-llm", action="store_true", help="don't use the local model")
    r.add_argument("--model", help=f"Ollama model (default: settings.ollama_model or {DEFAULT_MODEL})")
    r.add_argument("--ollama-url", help=f"default {DEFAULT_URL}")
    r.add_argument("--overwrite", action="store_true", help="replace values a site already filled in")
    r.add_argument("--trust-resume-names", action="store_true", help="upload a resume even if its name doesn't mention the company")
    r.add_argument("--skip", action="append", default=[], metavar="TEXT",
                   help="leave out postings whose company or role contains this text; repeat for more (e.g. --skip Citi)")
    r.add_argument("--no-prepare", action="store_true",
                   help="don't open one window per site and wait for your sign-ins before filling")
    r.add_argument("--no-sheet-update", action="store_true", help="don't write status back to the sheet")
    r.add_argument("--browser-dir", default="browser-profiles")
    r.add_argument("--channel", help="use an installed browser: chrome or msedge (default: Playwright's Chromium)")
    r.add_argument("--headless", action="store_true", help="no visible windows (not recommended: you need them to review)")
    r.add_argument("--log-dir", default="logs")
    r.add_argument("--background", action="store_true",
                   help="run detached with the local model; no terminal prompts (see ./apply.sh)")
    r.add_argument("--unattended", action="store_true", help=argparse.SUPPRESS)

    r.add_argument("--watch", action="store_true", help=argparse.SUPPRESS)

    g = sub.add_parser("connect", help="allow the helper to read your Google Sheet and resume Docs (once)")
    g.add_argument("--secrets-dir", default="secrets")
    w = sub.add_parser("summary", help="what's left to apply for, as JSON (the desktop widget uses it)")
    w.add_argument("--profile", default="profile.yaml")
    w.add_argument("--secrets-dir", default="secrets")
    w.add_argument("--sheet")
    sub.add_parser("widget", help="(Mac) put the what's-left card on your desktop")
    sub.add_parser("show", help="bring the background run's browser windows forward")
    sub.add_parser("schedule", help="(Mac) keep checking the tracker a few times a day, from login")
    sub.add_parser("unschedule", help="remove the schedule")
    sub.add_parser("status", help="is a background run going, and what has it done so far")
    sub.add_parser("stop", help="end the background run and close its windows")
    return ap


def _filter(postings: list[Posting], args) -> list[Posting]:
    out = postings
    if args.only:
        q = args.only.lower()
        out = [p for p in out if q in p.company.lower() or q in p.role.lower()]
    if getattr(args, "skip", None):
        skips = [q.lower() for q in args.skip]
        out = [p for p in out if not any(q in p.company.lower() or q in p.role.lower() for q in skips)]
    if args.rows:
        rows = {int(x) for x in args.rows.replace(" ", "").split(",") if x}
        out = [p for p in out if p.row in rows]
    if args.limit:
        out = out[: args.limit]
    return out


def _load(args, profile):
    settings = profile.settings
    resume_dir = args.resume_dir or settings.get("resume_dir")
    resume_dir = Path(resume_dir).expanduser() if resume_dir else None
    worksheets = None
    if args.csv:
        postings = load_csv(args.csv, resume_dir, args.include_done)
    else:
        sheet = args.sheet or settings.get("sheet")
        if not sheet:
            sys.exit("Give --csv FILE, or --sheet ID (or set settings.sheet in profile.yaml).")
        from . import sheets
        client = sheets.connect(Path(args.secrets_dir))
        ss = client.open_by_key(sheets.sheet_id(sheet))
        tabs = args.tab or settings.get("tabs")
        if isinstance(tabs, str):
            tabs = [tabs]
        postings, worksheets = sheets.load_postings(ss, tabs, resume_dir, args.include_done)
    return _filter(postings, args), worksheets


def cmd_check(args) -> int:
    ok = True
    try:
        profile = load_profile(args.profile)
        print(f"Profile OK: {args.profile} ({profile.count('work')} jobs, {profile.count('edu')} schools)")
    except ProfileError as e:
        print(f"Profile problem: {e}")
        return 1
    postings, _ = _load(args, profile)
    print(f"{len(postings)} postings to work on:")
    for p in postings:
        print(f"  row {p.row}: {p.name}  [{p.site}]")
        print(f"      resume: {p.resume.name if p.resume else '-'}")
        for w in p.warnings:
            print(f"      ! {w}")
            ok = ok and "not found" not in w
    model = profile.settings.get("ollama_model") or DEFAULT_MODEL
    url = profile.settings.get("ollama_url") or DEFAULT_URL
    mapper = OllamaMapper(url, model)
    models = mapper.installed_models()
    if models is None:
        print(f"Ollama: not reachable at {url}. Start Ollama, or use --no-llm.")
    elif not mapper.available():
        print(f"Ollama: running, but model '{model}' isn't pulled. Run: ollama pull {model}")
    else:
        print(f"Ollama: OK ({model})")
    try:
        import playwright  # noqa: F401
        print("Playwright: installed")
    except ImportError:
        print("Playwright: missing. Run: pip install -r requirements.txt && python -m playwright install chromium")
        ok = False
    return 0 if ok else 1


def _channel(wanted: str | None) -> str | None:
    """Your own Chrome when it's installed, rather than Playwright's "Chrome for Testing"."""
    from .filler import installed_chrome
    return wanted or ("chrome" if installed_chrome() else None)


def cmd_login(args) -> int:
    from .filler import RunOptions, login
    opts = RunOptions(browser_dir=Path(args.browser_dir), channel=_channel(args.channel))
    asyncio.run(login(args.url, opts, args.site or site_of(args.url)))
    return 0


def cmd_run(args) -> int:
    from .filler import RunOptions, run_all
    try:
        profile = load_profile(args.profile)
    except ProfileError as e:
        print(e)
        return 1
    background_run = args.background or args.unattended
    postings, worksheets = ([], None) if background_run else _load(args, profile)
    if not background_run and not postings:
        print("No postings to work on (rows already applied are skipped; see --include-done).")
        return 0

    model = args.model or profile.settings.get("ollama_model") or DEFAULT_MODEL
    url = args.ollama_url or profile.settings.get("ollama_url") or DEFAULT_URL
    if args.background and background.request("all"):
        print("The helper is already running, so it's filling the open postings now. See: ./apply.sh status")
        return 0
    if (args.background or args.unattended) and not args.no_llm:
        problem = background.ensure_ollama(OllamaMapper(url, model))
        if problem:
            print(problem)
            if args.background:
                return 1  # you're at the terminal: say so now
    if args.watch and background.running() not in (None, os.getpid()):
        print("Another run is going; the schedule will try again shortly.")
        return 1
    if args.background:
        return background.start(args.argv, args.log_dir)

    mapper = None
    if not args.no_llm:
        mapper = OllamaMapper(url, model)
        if not mapper.available():
            print(f"Note: Ollama model '{model}' isn't reachable at {url}; going on with rules only.")
            mapper = None

    opts = RunOptions(
        dry_run=args.dry_run, advance=not args.no_advance, max_pages=args.max_pages,
        overwrite=args.overwrite, trust_resume_names=args.trust_resume_names, headless=args.headless,
        unattended=args.unattended,
        channel=_channel(args.channel or profile.settings.get("browser_channel")), browser_dir=Path(args.browser_dir),
        max_tabs=args.max_tabs, keep_open=not args.dry_run, prepare=not args.no_prepare,
    )
    if args.unattended:
        return _serve(args, profile, mapper, opts)

    on_finish = None
    if worksheets and not args.dry_run and not args.no_sheet_update:
        from .sheets import SheetWriter
        writer = SheetWriter(worksheets)

        def on_finish(rec):
            cells = writer.update(rec.posting, rec.status, rec.short_note())
            if cells:
                rec.note(f"Sheet updated: {', '.join(cells)}")

    print(f"Working on {len(postings)} postings" + (" (dry run)" if args.dry_run else "") + ":")
    for p in postings:
        print(f"  {p.name}  [{p.site}]  resume: {p.resume.name if p.resume else '-'}")
    logbook = Logbook(args.log_dir, dry_run=args.dry_run, on_finish=on_finish)
    asyncio.run(run_all(postings, profile, mapper, opts, logbook))
    return 0


MAX_DRAFTS = 10  # application windows waiting for you at once (settings.max_drafts)


def _tracker_source(args, profile):
    """load(everything) for the background run: your sheet if connected, else postings.csv."""
    from . import tailor, tracker
    from .sheets import SheetWriter

    secrets = Path(args.secrets_dir)
    sheet = args.sheet or profile.settings.get("sheet")
    resume_dir = Path(args.resume_dir or profile.settings.get("resume_dir") or "resumes").expanduser()
    who = f"{profile.value('first_name') or ''} {profile.value('last_name') or ''}".strip() or "My"
    asked = []

    def load(everything: bool):
        client = writer = None
        if not args.csv and sheet and tracker.connected(secrets):
            try:
                postings, worksheets, client = tracker.from_sheet(sheet, secrets, args.tab or profile.settings.get("tabs"))
                writer = SheetWriter(worksheets)
            except tracker.NeedsGoogle as e:
                print(f"Can't read your sheet ({e})", flush=True)
                if asked[-1:] != [date.today()]:
                    asked.append(date.today())
                    background.notify("I can't read your tracker sheet. Run: python -m jobhelper connect")
                return [], None
        else:
            path = args.csv or "postings.csv"
            print(f"Reading {path}" + ("" if args.csv else " (your Google Sheet isn't connected yet)"), flush=True)
            postings = tracker.from_csv(path, resume_dir)
        postings = [p for p in _filter(postings, args) if not tracker.closed(p.link)]
        if not everything:
            postings = [p for p in postings if not tracker.tried(p.link)]
        ready = []
        # newest first, and only as many as you can review: the rest wait for a later check
        postings = postings[:int(profile.settings.get("max_drafts") or MAX_DRAFTS)]
        try:
            made = tailor.make(postings, resume_dir, writer=str(profile.settings.get("resume_writer", "claude")))
            if made:
                print(f"Made {made} resume(s) in {resume_dir / 'tailored'}", flush=True)
        except Exception as e:
            print(f"Couldn't make resumes ({type(e).__name__}: {e})", flush=True)
        if client:
            client.set_timeout(30)
        for p in postings:
            if client and p.resume_url:
                try:
                    tracker.download_resume(client, p, who, resume_dir / "tracker")
                except Exception as e:
                    print(f"{p.name}: couldn't download its resume ({type(e).__name__}); trying again next time",
                          flush=True)
                    continue
            if p.resume:
                ready.append(p)
        if ready and not args.no_llm:  # it's stopped between checks
            background.ensure_ollama(OllamaMapper(args.ollama_url or profile.settings.get("ollama_url") or DEFAULT_URL,
                                                  args.model or profile.settings.get("ollama_model") or DEFAULT_MODEL))

        def on_finish(rec):
            if writer and not args.dry_run and not args.no_sheet_update:
                note = rec.short_note()
                if rec.posting.resume and rec.posting.resume.parent.name == "tailored":
                    note += f"; resume made on your Mac: {rec.posting.resume.name}"
                    if rec.posting.keywords:
                        note += f"; {rec.posting.keywords}"
                cells = writer.update(rec.posting, rec.status, note)
                if cells:
                    rec.note(f"Sheet updated: {', '.join(cells)}")

        return ready, on_finish

    return load


def _serve(args, profile, mapper, opts) -> int:
    from . import runner

    def stop_ollama():
        background.stop_ollama()

    opts.keep_open = True
    opts.max_open = int(profile.settings.get("max_drafts") or MAX_DRAFTS)
    asyncio.run(runner.serve(_tracker_source(args, profile), profile, mapper, opts, args.log_dir,
                             watch=args.watch, stop_ollama=stop_ollama))
    return 0


def cmd_summary(args) -> int:
    from . import summary
    profile = load_profile(args.profile)
    print(json.dumps(summary.build(args.sheet or profile.settings.get("sheet"), Path(args.secrets_dir),
                                   Path(profile.settings.get("resume_dir") or "resumes").expanduser())))
    return 0


def take_downloaded_client(secrets: Path, downloads: Path) -> None:
    """Saves you renaming and moving the file Google just gave you."""
    target = secrets / "google-credentials.json"
    found = sorted(downloads.glob("client_secret*.json"), key=lambda p: p.stat().st_mtime)
    if not target.exists() and found:
        secrets.mkdir(mode=0o700, exist_ok=True)
        shutil.move(found[-1], target)
        target.chmod(0o600)
        print(f"Moved {found[-1].name} from Downloads to {target}")


def cmd_connect(args) -> int:
    take_downloaded_client(Path(args.secrets_dir), Path.home() / "Downloads")
    from . import sheets
    try:
        sheets.connect(Path(args.secrets_dir))
    except FileNotFoundError as e:
        print(e)
        return 1
    print("Connected. Background runs now read your sheet and download the resume Docs it links.")
    return 0


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    args = build_parser().parse_args(argv)
    args.argv = list(argv)
    if args.cmd in ("status", "stop"):
        return background.status() if args.cmd == "status" else background.stop()
    if args.cmd == "show":
        if not background.request("show"):
            print("Nothing is running.")
        return 0
    if args.cmd == "widget":
        from . import widget
        return widget.install()
    if args.cmd in ("schedule", "unschedule"):
        from . import schedule
        return schedule.install() if args.cmd == "schedule" else schedule.remove()
    return {"check": cmd_check, "login": cmd_login, "run": cmd_run, "connect": cmd_connect, "summary": cmd_summary}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
