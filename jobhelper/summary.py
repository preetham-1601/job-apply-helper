"""What's left to apply for, for the desktop widget: `python -m jobhelper summary` prints it as JSON."""
from __future__ import annotations

from datetime import date
from pathlib import Path

from . import sheets, tracker
from .postings import load_csv, rows_to_postings

SHOW = 40  # rows listed per section; the counts are always complete


def group(postings, today: str, state: dict) -> dict:
    """Split rows into drafts to review, today's openings and earlier ones. One per link; any row that
    marks a link as decided (applied, skipped, closed) removes it."""
    decided, out = set(), {}
    for p in postings:
        status = " ".join(p.status.lower().split())
        draft = status.startswith("filled, waiting")
        if not draft and not tracker.is_open(p.status):
            decided.add(p.link)
        elif p.link not in out or p.tab > out[p.link].tab:
            out[p.link] = p
    groups = {"drafts": [], "today": [], "earlier": []}
    for p in sorted(out.values(), key=lambda p: (p.tab, bool(p.resume or p.resume_url)), reverse=True):
        if p.link in decided:
            continue
        # what the helper itself saw counts when the sheet hasn't got it yet
        status = state.get(p.link, {}).get("status") or p.status
        if status.startswith("Closed"):
            continue
        key = "drafts" if status.lower().startswith("filled, waiting") else "today" if p.tab == today else "earlier"
        groups[key].append({"company": p.company, "role": p.role, "link": p.link, "status": status,
                            "date": p.tab, "resume": bool(p.resume or p.resume_url)})
    return {name: {"count": len(rows), "with_resume": sum(r["resume"] for r in rows), "rows": rows[:SHOW]}
            for name, rows in groups.items()}


def build(sheet: str, secrets: Path, resume_dir: Path, csv_path: str = "postings.csv") -> dict:
    today, note, found = date.today().isoformat(), "", []
    if sheet and tracker.connected(secrets):
        try:
            ss = sheets.connect(secrets, interactive=False).open_by_key(sheets.sheet_id(sheet))
            for ws in ss.worksheets():
                if not sheets.DATE_TAB.match(ws.title.strip()):
                    continue
                try:
                    found += rows_to_postings(ws.get_all_values(), Path.cwd(), None, include_done=True,
                                              tab=ws.title.strip())
                except ValueError:
                    continue  # a tab without a header row
        except Exception as e:
            return {"error": f"Can't read your sheet ({type(e).__name__}). Run: ./apply.sh connect"}
    else:
        note = "Sheet not connected: showing postings.csv. Run: ./apply.sh connect"
        found = load_csv(csv_path, resume_dir, include_done=True)
        for p in found:
            p.tab = ""  # the file doesn't say which day a row is from
    return {"note": note, **group(found, today, tracker._state())}
