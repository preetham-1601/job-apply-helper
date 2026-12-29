"""Read postings from your Google Sheet job tracker and write the result back to each row.

Uses your own Google OAuth client (see README: "Google Sheet setup"). The client file and
the saved token live in secrets/, which .gitignore keeps out of git. The token can read and edit
your spreadsheets and read (not change) your Drive files, which is how resume Docs are downloaded.

What it writes back, on real runs only (never on --dry-run):
- Status: "Filled, waiting for your review", "Partly filled, needs you", "Not filled, needs you",
  "Needs sign-in" or "Closed - posting removed".
  It only changes a status that is empty, says "not applied", or was written by this tool.
  It never writes "Applied": you set that after you submit.
- Last update: today's date.
- Notes: adds "Helper <date>: <what happened>" at the end, replacing its own earlier note.
"""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from .postings import Posting, find_header, rows_to_postings

SCOPES = ["https://www.googleapis.com/auth/spreadsheets",
          "https://www.googleapis.com/auth/drive.readonly"]  # to download the resume Docs your rows link
HELPER_STATUSES = ("filled, waiting for your review", "partly filled, needs you", "not filled, needs you",
                   "needs sign-in", "closed - posting removed")
NOTE_RE = re.compile(r"\s*\|?\s*Helper \d{4}-\d{2}-\d{2}: [^|]*$")
DATE_TAB = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def sheet_id(value: str) -> str:
    m = re.search(r"/spreadsheets/d/([A-Za-z0-9_-]+)", value or "")
    return m.group(1) if m else (value or "").strip()


def connect(secrets_dir: Path, interactive: bool = True):
    """Open an authorised gspread client. The first time, a browser window asks you to allow access."""
    import gspread

    creds = secrets_dir / "google-credentials.json"
    token = secrets_dir / "google-token.json"
    if not interactive:  # a background run never opens a consent page
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials

        saved = Credentials.from_authorized_user_file(str(token), SCOPES)
        if not saved.valid:
            saved.refresh(Request())
            token.write_text(saved.to_json())
        return gspread.authorize(saved)
    if not creds.exists():
        raise FileNotFoundError(
            f"{creds} not found. Follow 'Google Sheet setup' in the README to create your own OAuth client "
            "and save its JSON there.")
    return gspread.oauth(scopes=SCOPES, credentials_filename=str(creds), authorized_user_filename=str(token))


def pick_tabs(spreadsheet, wanted: list[str] | None) -> list:
    sheets = spreadsheet.worksheets()
    if wanted:
        by_name = {ws.title: ws for ws in sheets}
        missing = [w for w in wanted if w not in by_name]
        if missing:
            raise ValueError(f"No tab named {', '.join(missing)}. Tabs: {', '.join(by_name)}")
        return [by_name[w] for w in wanted]
    dated = sorted((ws for ws in sheets if DATE_TAB.match(ws.title.strip())), key=lambda ws: ws.title)
    if not dated:
        raise ValueError("No tab named like a date (YYYY-MM-DD). Pass --tab with the tab's name.")
    return [dated[-1]]


def load_postings(spreadsheet, tabs: list[str] | None, resume_dir: Path | None,
                  include_done: bool = False) -> tuple[list[Posting], dict]:
    postings: list[Posting] = []
    worksheets = {}
    for ws in pick_tabs(spreadsheet, tabs):
        rows = ws.get_all_values()
        postings += rows_to_postings(rows, Path.cwd(), resume_dir, include_done, tab=ws.title)
        worksheets[ws.title] = ws
    return postings, worksheets


class SheetWriter:
    """Writes one posting's result back to its row."""

    def __init__(self, worksheets: dict, today: str | None = None):
        self.worksheets = worksheets
        self.today = today or date.today().isoformat()
        self._headers: dict[str, tuple[int, dict]] = {}

    def _cols(self, ws) -> dict[str, int]:
        if ws.title not in self._headers:
            rows = ws.get_values("A1:Z10") if hasattr(ws, "get_values") else ws.get_all_values()[:10]
            h, _ = find_header(rows)
            header = [c.strip().lower() for c in rows[h]]
            want = {}
            for key, names in {"status": ["status", "application status"],
                               "last_update": ["last update", "last updated", "updated"],
                               "notes": ["notes", "note", "comments"]}.items():
                for n in names:
                    if n in header:
                        want[key] = header.index(n)
                        break
            self._headers[ws.title] = (h, want)
        return self._headers[ws.title][1]

    def update(self, posting: Posting, status: str, note: str) -> list[str]:
        """Returns the cells it changed, as A1 strings."""
        from gspread.utils import rowcol_to_a1

        ws = self.worksheets.get(posting.tab)
        if ws is None or not posting.row:
            return []
        cols = self._cols(ws)
        current = ws.row_values(posting.row)

        def cur(key):
            i = cols.get(key)
            return current[i] if i is not None and i < len(current) else ""

        updates = []
        if "status" in cols:
            s = cur("status").strip().lower()
            if not s or "not applied" in s or s in HELPER_STATUSES:
                updates.append({"range": rowcol_to_a1(posting.row, cols["status"] + 1), "values": [[status]]})
        if "last_update" in cols:
            updates.append({"range": rowcol_to_a1(posting.row, cols["last_update"] + 1), "values": [[self.today]]})
        if "notes" in cols:
            old = NOTE_RE.sub("", cur("notes")).rstrip()
            new = (old + " | " if old else "") + f"Helper {self.today}: {note.replace('|', '/')}"
            updates.append({"range": rowcol_to_a1(posting.row, cols["notes"] + 1), "values": [[new]]})
        if updates:
            ws.batch_update(updates)
        return [u["range"] for u in updates]
