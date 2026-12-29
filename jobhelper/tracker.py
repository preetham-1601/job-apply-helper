"""The openings a background run works on: rows of your tracker that are still open and have a tailored resume.

Reads your Google Sheet when you've connected it (python -m jobhelper connect), otherwise postings.csv.
Connecting never happens by itself: a background run won't open a consent page on your screen.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from . import sheets, tailor
from .postings import Posting, load_csv, rows_to_postings, safe_name

STATE_FILE = Path("logs/tracker-state.json")
RETRY_STATUSES = sheets.HELPER_STATUSES[1:-1]  # partly / not filled / needs sign-in


class NeedsGoogle(Exception):
    pass


def is_open(status: str) -> bool:
    """Only rows nobody has decided about. 'Not applied - <reason>' means it was decided."""
    s = " ".join((status or "").lower().split())
    if s in ("", "new - not applied", "not applied yet", "not applied", "new") or s in RETRY_STATUSES:
        return True
    return s.startswith("ready") and "apply yourself" not in s


def connected(secrets_dir: Path) -> bool:
    return (secrets_dir / "google-token.json").exists()


def doc_id(url: str) -> str | None:
    m = re.match(r"https://docs\.google\.com/document/d/([A-Za-z0-9_-]+)", url or "")
    return m.group(1) if m else None


def download_resume(client, posting: Posting, who: str, dest: Path) -> None:
    """Save the row's Google Doc resume as a PDF, named for the company and role."""
    r = client.http_client.request(
        "get", f"https://www.googleapis.com/drive/v3/files/{doc_id(posting.resume_url)}/export",
        params={"mimeType": "application/pdf"})
    if not r.content.startswith(b"%PDF"):
        raise ValueError("Google didn't return a PDF")
    dest.mkdir(parents=True, exist_ok=True)
    path = dest / f"{safe_name(who)}_Resume_{safe_name(posting.company)}_{safe_name(posting.role)}.pdf"
    path.write_bytes(r.content)
    posting.resume, posting.resume_warning = path.resolve(), ""
    posting.warnings = [w for w in posting.warnings if "resume" not in w]


def from_sheet(sheet: str, secrets_dir: Path, tabs: list[str] | None):
    """(open rows from every date tab, newest first; worksheets by title; client)."""
    try:
        client = sheets.connect(secrets_dir, interactive=False)
        ss = client.open_by_key(sheets.sheet_id(sheet))
        all_tabs = ss.worksheets()
    except Exception as e:
        raise NeedsGoogle(f"{type(e).__name__}: {e}") from e
    chosen = [w for w in all_tabs if (w.title in tabs if tabs else sheets.DATE_TAB.match(w.title.strip()))]
    chosen.sort(key=lambda w: w.title, reverse=True)
    found, worksheets = [], {}
    for ws in chosen:
        worksheets[ws.title] = ws
        try:
            found += rows_to_postings(ws.get_all_values(), Path.cwd(), None, include_done=True, tab=ws.title)
        except ValueError:
            continue  # a tab without a header row
    return open_rows(found, tailor.FACTS.exists()), worksheets, client


def from_csv(path: str | Path, resume_dir: Path | None) -> list[Posting]:
    return open_rows(load_csv(path, resume_dir, include_done=True), tailor.FACTS.exists())


def open_rows(postings: list[Posting], can_tailor: bool = False) -> list[Posting]:
    """One per link. A link that any row marks as decided (applied, closed, skipped) is left alone."""
    decided = {p.link for p in postings if not is_open(p.status)}
    out: dict[str, Posting] = {}
    for p in postings:
        if p.link not in decided and (p.resume or p.resume_url or can_tailor):
            out.setdefault(p.link, p)
    return list(out.values())


# ---------------------------------------------------------------- what has been tried already
def _state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except (OSError, ValueError):
        return {}


MAX_ATTEMPTS = 3  # a posting that keeps failing is left for you after this many tries


def tried(link: str) -> bool:
    """True once the schedule should leave a link alone: it was worked through, or keeps failing."""
    entry = _state().get(link)
    return bool(entry) and (bool(entry.get("status")) or entry.get("attempts", 0) >= MAX_ATTEMPTS)


def closed(link: str) -> bool:
    return str(_state().get(link, {}).get("status", "")).startswith("Closed")


def _save(link: str, **changes) -> dict:
    state = _state()
    entry = state.setdefault(link, {})
    entry.update(changes, when=datetime.now().isoformat(timespec="minutes"))
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1))
    tmp.replace(STATE_FILE)  # never a half-written file
    return entry


def attempt(link: str) -> int:
    """Count a try before it starts, so that even a crash can't make it retry without end."""
    return _save(link, attempts=_state().get(link, {}).get("attempts", 0) + 1)["attempts"]


def remember(link: str, status: str) -> None:
    _save(link, status=status)
