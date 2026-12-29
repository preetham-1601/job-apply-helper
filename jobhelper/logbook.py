"""What happened for each posting: a Markdown file per posting plus summary.md and summary.csv.

Logs hold what was typed into forms, which includes your personal details. They live in
logs/ on your computer, which .gitignore keeps out of git.
"""
from __future__ import annotations

import csv
import re
from datetime import datetime
from pathlib import Path


def _slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", s or "").strip("_")[:60] or "posting"


class PostingRecord:
    def __init__(self, posting, dry_run: bool):
        self.posting = posting
        self.dry_run = dry_run
        self.lines: list[str] = []
        self.filled_items: list[tuple[str, str]] = []
        self.left_items: list[tuple[str, str, bool, bool]] = []
        self.stop_reason = ""
        self.reached_review = False
        self.page = None
        self.gone = False  # the posting is closed or the site refused us; its window isn't needed
        self.closed = False  # taken down for good
        self.waiting = False  # paused for your sign-in

    def unavailable(self, reason: str, closed: bool = False) -> None:
        self.gone = True
        self.closed = closed
        self.stop(reason)

    def new_page(self, n: int, url: str, heading: str) -> None:
        self.lines.append(f"\n### Page {n}: {heading or ''}\n{url}\n")

    def filled(self, label: str, value, how: str = "") -> None:
        self.filled_items.append((label, str(value)))
        self.lines.append(f"- Filled **{label}**: {value}" + (f"  _({how})_" if how else ""))

    def would_fill(self, label: str, value, how: str = "") -> None:
        self.filled_items.append((label, str(value)))
        self.lines.append(f"- Would fill **{label}**: {value}" + (f"  _({how})_" if how else ""))

    def left(self, label: str, reason: str, yours: bool = False, required: bool = False) -> None:
        self.left_items.append((label, reason, yours, required))
        tag = " (yours to answer)" if yours else ""
        req = " [required]" if required else ""
        self.lines.append(f"- Left for you: **{label}**{req}: {reason}{tag}")

    def skipped(self, label: str, reason: str) -> None:
        self.lines.append(f"- Skipped {label}: {reason}")

    def note(self, text: str) -> None:
        self.lines.append(f"- {text}")

    def stop(self, reason: str, done: bool = False) -> None:
        self.stop_reason = reason
        self.reached_review = done
        self.lines.append(f"\n**Stopped:** {reason}")

    @property
    def status(self) -> str:
        if self.dry_run:
            return "Dry run checked"
        if self.closed:
            return "Closed - posting removed"  # the wording your tracker already uses; never picked up again
        if self.gone:
            return "Not filled, needs you"
        if "asks you to sign in" in self.stop_reason:
            return "Needs sign-in"
        if self.reached_review:
            return "Filled, waiting for your review"
        if self.filled_items:
            return "Partly filled, needs you"
        return "Not filled, needs you"

    def markdown(self) -> str:
        p = self.posting
        head = [f"# {p.company} - {p.role}", "", f"Posting: {p.link}",
                f"Resume: {p.resume.name if p.resume else 'none found'}"]
        for w in p.warnings:
            head.append(f"Warning: {w}")
        head.append(f"Status: {self.status}")
        return "\n".join(head + self.lines) + "\n"

    def short_note(self) -> str:
        yours = sum(1 for x in self.left_items if x[2])
        parts = [f"{len(self.filled_items)} fields {'checked' if self.dry_run else 'filled'}"]
        if yours:
            parts.append(f"{yours} questions for you")
        if self.stop_reason:
            parts.append(self.stop_reason.split(". ")[0])
        return "; ".join(parts)


class Logbook:
    def __init__(self, root: str | Path = "logs", dry_run: bool = False, on_finish=None):
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.dir = Path(root) / (stamp + ("-dry-run" if dry_run else ""))
        self.dir.mkdir(parents=True, exist_ok=True)
        self.dry_run = dry_run
        self.records: list[PostingRecord] = []
        self.on_finish = on_finish  # e.g. write status back to the Google Sheet

    def start(self, posting) -> PostingRecord:
        rec = PostingRecord(posting, self.dry_run)
        self.records.append(rec)
        return rec

    def finish_posting(self, rec: PostingRecord) -> None:
        name = f"{len(self.records):02d}_{_slug(rec.posting.company)}_{_slug(rec.posting.role)}.md"
        (self.dir / name).write_text(rec.markdown(), encoding="utf-8")
        if self.on_finish:
            try:
                self.on_finish(rec)
            except Exception as e:  # the sheet being unreachable shouldn't lose the run
                rec.note(f"Couldn't update the sheet: {type(e).__name__}: {e}")
                (self.dir / name).write_text(rec.markdown(), encoding="utf-8")

    def write_summary(self) -> None:
        with open(self.dir / "summary.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["company", "role", "link", "status", "fields filled", "left for you", "stopped because"])
            for r in self.records:
                w.writerow([r.posting.company, r.posting.role, r.posting.link, r.status,
                            len(r.filled_items), len(r.left_items), r.stop_reason])
        lines = ["# Run summary", ""]
        for r in self.records:
            lines.append(f"- **{r.posting.company} - {r.posting.role}**: {r.status}. {r.stop_reason}")
            yours = [x for x in r.left_items if x[2] or x[3]]
            for label, reason, _y, _req in yours[:15]:
                lines.append(f"  - {label}: {reason}")
        (self.dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def console_summary(self) -> str:
        out = [f"\nDone. Logs: {self.dir}"]
        for r in self.records:
            out.append(f"  {r.posting.company} - {r.posting.role}: {r.status}. {r.stop_reason}")
        return "\n".join(out)
