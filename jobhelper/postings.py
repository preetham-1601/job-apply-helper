"""The list of postings to work on, from a CSV file or rows read from your Google Sheet."""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from .matcher import norm

COLUMN_ALIASES = {
    "company": ["company", "employer", "company name", "organization"],
    "role": ["role", "title", "job title", "position", "job"],
    "link": ["posting link", "link", "url", "job link", "apply link", "posting url", "application link", "job url"],
    "resume": ["resume path", "resume file", "resume pdf", "resume", "tailored resume", "resume_path"],
    "cover_letter": ["cover letter path", "cover letter", "cover_letter"],
    "status": ["status", "application status"],
    "site": ["site", "login site", "browser profile"],
    "notes": ["notes", "note", "comments"],
}

DONE_STATUS = re.compile(r"\b(applied|submitted|rejected|interview|offer|closed|skip|withdrawn|filled, waiting)")


@dataclass
class Posting:
    company: str
    role: str
    link: str
    resume: Path | None = None
    cover_letter: Path | None = None
    status: str = ""
    site: str = ""
    row: int = 0  # 1-based row in the sheet or CSV (header is row 1 or later)
    tab: str = ""
    warnings: list[str] = field(default_factory=list)
    resume_warning: str = ""
    resume_url: str = ""  # a Google Doc, fetched when the sheet is connected
    notes: str = ""  # what the tracker says about the posting; used to tailor a resume
    pay: str = ""  # the posting's midpoint, "hourly", or unknown
    keywords: str = ""  # what a resume made for it matched, and what it lacks

    @property
    def name(self) -> str:
        return f"{self.company} - {self.role}"


def safe_name(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_")[:60]


def site_of(link: str) -> str:
    host = (urlparse(link).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def _header_map(header: list[str]) -> dict[str, int]:
    cols = {norm(h).replace(" ", "_"): i for i, h in enumerate(header)}
    plain = {norm(h): i for i, h in enumerate(header)}
    out: dict[str, int] = {}
    for key, aliases in COLUMN_ALIASES.items():
        for a in aliases:
            a_n = norm(a)
            if a_n in plain:
                out[key] = plain[a_n]
                break
            if a_n.replace(" ", "_") in cols:
                out[key] = cols[a_n.replace(" ", "_")]
                break
    return out


def find_header(rows: list[list[str]]) -> tuple[int, dict[str, int]]:
    """Index of the header row (looks at the first 10 rows) and its column map."""
    for i, row in enumerate(rows[:10]):
        m = _header_map(row)
        if "link" in m and "company" in m:
            return i, m
    raise ValueError("Couldn't find a header row with at least 'Company' and a link column "
                     "(e.g. 'Posting link', 'Link' or 'URL').")


def _tokens(s: str) -> set[str]:
    return set(norm(s).split())


GENERIC_COMPANY_WORDS = {"inc", "llc", "ltd", "corp", "corporation", "co", "the", "companies", "company",
                         "group", "holdings", "technologies", "technology", "plc", "na", "and"}


def company_tokens(company: str) -> list[str]:
    """Words that must all appear in a resume file name for it to belong to this company."""
    toks = [t for t in norm(company).split() if t not in GENERIC_COMPANY_WORDS]
    return toks or norm(company).split()[:1]


def match_resume(company: str, role: str, resume_dir: Path) -> tuple[Path | None, str]:
    """Find the tailored resume in resume_dir whose file name names this company and role."""
    if not resume_dir or not resume_dir.is_dir():
        return None, ""
    files = [p for p in resume_dir.iterdir() if p.suffix.lower() in (".pdf", ".docx", ".doc")]
    if not files:
        return None, ""
    file_tokens = {p: _tokens(p.stem.replace("_", " ")) for p in files}
    common = set.intersection(*file_tokens.values()) if len(files) > 1 else set()
    co = company_tokens(company)
    if not co:
        return None, ""
    wanted = _tokens(role)
    scored = []
    for p, toks in file_tokens.items():
        if not all(t in toks for t in co):
            continue
        rest = toks - common - set(co)
        union = rest | wanted
        score = len(rest & wanted) / len(union) if union else 1.0
        scored.append((score, p))
    if not scored:
        return None, f"no file in {resume_dir} names {company}"
    scored.sort(key=lambda x: -x[0])
    if len(scored) > 1 and scored[0][0] == scored[1][0]:
        return None, f"two resumes fit {company} - {role} equally; add a 'Resume path' column"
    return scored[0][1], ""


def _local_path(value: str, base: Path) -> Path | None:
    v = (value or "").strip().strip('"')
    if not v or re.match(r"^[a-z]+://", v, re.I):
        return None  # a link (e.g. to a Google Doc), not a file on this computer
    p = Path(v).expanduser()
    if not p.is_absolute():
        p = (base / p).resolve()
    return p


def rows_to_postings(rows: list[list[str]], base_dir: Path, resume_dir: Path | None = None,
                     include_done: bool = False, tab: str = "") -> list[Posting]:
    h, cols = find_header(rows)
    out: list[Posting] = []

    def cell(row, key):
        i = cols.get(key)
        return (row[i] if i is not None and i < len(row) else "") or ""

    for offset, row in enumerate(rows[h + 1:], start=h + 2):
        link = cell(row, "link").strip()
        company = cell(row, "company").strip()
        if not link or not company or not re.match(r"^https?://", link, re.I):
            continue
        status = cell(row, "status").strip()
        s = status.lower()
        if not include_done and "not applied" not in s and DONE_STATUS.search(s):
            continue
        p = Posting(company=company, role=cell(row, "role").strip(), link=link, status=status,
                    site=(cell(row, "site").strip().lower() or site_of(link)), row=offset, tab=tab,
                    notes=cell(row, "notes"))

        if cell(row, "resume").strip().startswith("https://docs.google.com/document/"):
            p.resume_url = cell(row, "resume").strip()
        explicit = _local_path(cell(row, "resume"), base_dir)
        if explicit:
            if explicit.exists():
                p.resume = explicit
                name_toks = _tokens(explicit.stem.replace("_", " "))
                if not all(t in name_toks for t in company_tokens(company)):
                    p.resume_warning = (f"resume file name '{explicit.name}' doesn't mention {company}; "
                                        "not uploaded (use --trust-resume-names if it's right)")
                    p.warnings.append(p.resume_warning)
            else:
                p.warnings.append(f"resume file not found: {explicit}")
        if p.resume is None and resume_dir:
            found, why = match_resume(company, p.role, resume_dir)
            if found:
                p.resume = found
            elif why:
                p.warnings.append(why)
        if p.resume is None and not any("resume" in w for w in p.warnings):
            p.warnings.append("no tailored resume found; the resume box will be left for you")

        cl = _local_path(cell(row, "cover_letter"), base_dir)
        if cl and cl.exists():
            p.cover_letter = cl
        out.append(p)
    return out


def load_csv(path: str | Path, resume_dir: Path | None = None, include_done: bool = False) -> list[Posting]:
    p = Path(path).expanduser()
    with open(p, newline="", encoding="utf-8-sig") as fh:
        rows = [r for r in csv.reader(fh)]
    return rows_to_postings(rows, p.parent, resume_dir, include_done, tab=p.name)
