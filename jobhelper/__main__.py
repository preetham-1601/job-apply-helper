"""Command line: python -m jobhelper {check,login,run} ..."""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from . import __version__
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
    r.add_argument("--max-tabs", type=int, default=3, help="postings filled at the same time (default 3)")
    r.add_argument("--no-llm", action="store_true", help="don't use the local model")
    r.add_argument("--model", help=f"Ollama model (default: settings.ollama_model or {DEFAULT_MODEL})")
    r.add_argument("--ollama-url", help=f"default {DEFAULT_URL}")
    r.add_argument("--overwrite", action="store_true", help="replace values a site already filled in")
    r.add_argument("--trust-resume-names", action="store_true", help="upload a resume even if its name doesn't mention the company")
    r.add_argument("--no-sheet-update", action="store_true", help="don't write status back to the sheet")
    r.add_argument("--browser-dir", default="browser-profiles")
    r.add_argument("--channel", help="use an installed browser: chrome or msedge (default: Playwright's Chromium)")
    r.add_argument("--headless", action="store_true", help="no visible windows (not recommended: you need them to review)")
    r.add_argument("--log-dir", default="logs")
    return ap


def _filter(postings: list[Posting], args) -> list[Posting]:
    out = postings
    if args.only:
        q = args.only.lower()
        out = [p for p in out if q in p.company.lower() or q in p.role.lower()]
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


def cmd_login(args) -> int:
    from .filler import RunOptions, login
    opts = RunOptions(browser_dir=Path(args.browser_dir), channel=args.channel)
    asyncio.run(login(args.url, opts, args.site or site_of(args.url)))
    return 0


def cmd_run(args) -> int:
    from .filler import RunOptions, run_all
    try:
        profile = load_profile(args.profile)
    except ProfileError as e:
        print(e)
        return 1
    postings, worksheets = _load(args, profile)
    if not postings:
        print("No postings to work on (rows already applied are skipped; see --include-done).")
        return 0

    mapper = None
    if not args.no_llm:
        model = args.model or profile.settings.get("ollama_model") or DEFAULT_MODEL
        url = args.ollama_url or profile.settings.get("ollama_url") or DEFAULT_URL
        mapper = OllamaMapper(url, model)
        if not mapper.available():
            print(f"Note: Ollama model '{model}' isn't reachable at {url}; going on with rules only.")
            mapper = None

    on_finish = None
    if worksheets and not args.dry_run and not args.no_sheet_update:
        from .sheets import SheetWriter
        writer = SheetWriter(worksheets)

        def on_finish(rec):
            cells = writer.update(rec.posting, rec.status, rec.short_note())
            if cells:
                rec.note(f"Sheet updated: {', '.join(cells)}")

    opts = RunOptions(
        dry_run=args.dry_run, advance=not args.no_advance, max_pages=args.max_pages,
        overwrite=args.overwrite, trust_resume_names=args.trust_resume_names, headless=args.headless,
        channel=args.channel or profile.settings.get("browser_channel"), browser_dir=Path(args.browser_dir),
        max_tabs=args.max_tabs, keep_open=not args.dry_run,
    )
    print(f"Working on {len(postings)} postings" + (" (dry run)" if args.dry_run else "") + ":")
    for p in postings:
        print(f"  {p.name}  [{p.site}]  resume: {p.resume.name if p.resume else '-'}")
    logbook = Logbook(args.log_dir, dry_run=args.dry_run, on_finish=on_finish)
    asyncio.run(run_all(postings, profile, mapper, opts, logbook))
    return 0


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return {"check": cmd_check, "login": cmd_login, "run": cmd_run}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
