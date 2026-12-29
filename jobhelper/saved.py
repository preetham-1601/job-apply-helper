"""Your standing answers to questions that are otherwise left for you (profile.yaml: saved_answers).

Only clear wordings are answered. Anything negated or combined ("authorized without sponsorship",
"for any employer", "do you currently require") can flip the right answer, so it stays yours.
No model is ever asked about these.
"""
from __future__ import annotations

import re
from datetime import date

from . import matcher

HOW = "your saved answer"
NEVER = {"demographics / self-identification", "age / identity", "legal history", "signature / terms / consent"}
NEGATED = re.compile(r"\b(without|not|no longer|unable|don t|won t)\b")
ELSEWHERE = re.compile(r"\b(canada|united kingdom|uk|europe|eu|india|australia|germany|mexico|brazil|singapore)\b")
US = re.compile(r"\b(united states|u s a?|usa|us)\b")

_AMOUNT = r"\$\s?(\d{2,3},\d{3}|\d{2,3}(?:\.\d+)?\s?[kK])"
RANGE = re.compile(_AMOUNT + r"(?:\s*(?:USD|/\s?year))?\s*(?:-|–|—|to)\s*" + _AMOUNT.replace(r"\$", r"\$?"))
HOURLY = re.compile(r"\$\s?\d+(\.\d+)?[^$]{0,8}\$?\d+(\.\d+)?\s*(per hour|an hour|/\s?h)", re.I)


def _number(text: str) -> float:
    t = text.replace(",", "").strip().lower()
    return float(t[:-1]) * 1000 if t.endswith("k") else float(t)


def find_pay(text: str) -> str:
    """The posting's yearly range midpoint to the nearest 5,000, "hourly", or "" when it names none."""
    m = RANGE.search(text or "")
    if m:
        low, high = _number(m[1]), _number(m[2])
        if 20_000 <= low <= high:
            return str(int((low + high) / 2 / 5000 + 0.5) * 5000)
    return "hourly" if HOURLY.search(text or "") else ""


def answer(f: dict, profile, posting) -> str | None:
    """The saved answer for this field, or None to leave things as they were."""
    saved = profile.data.get("saved_answers") or {}
    if not saved or f.get("kind") in ("checkbox", "checkbox-group", "file", "password"):
        return None
    asked = " ".join(x for x in (f.get("label"), f.get("groupLabel"), f.get("aria")) if x)
    q = matcher.norm(asked or f.get("placeholder") or "")
    # every category, not just the first: "I certify that I am authorized..." is a declaration
    around = f"{q} {matcher.norm(f.get('section') or '')}"
    if not q or any(cat in NEVER and rx.search(around) for cat, rx in matcher._SENSITIVE):
        return None
    text_box = f.get("kind") in ("text", "textarea")

    if re.search(r"\bvisa\b|work authori[sz]ation", q) and re.search(r"expir", q):
        day = saved.get("visa_expires")
        if not (day and text_box):
            return None
        d = date.fromisoformat(str(day))
        if f.get("type") == "date":
            return d.isoformat()
        long = f"{d:%B} {d.day}, {d.year}"
        return f"My current work authorization expires on {long}." if re.search(r"describe", q) else long

    if "sponsor" in q:
        if NEGATED.search(q) or ELSEWHERE.search(q) or not re.search(r"\b(require|need)", q):
            return None
        return saved.get("sponsorship_future") if re.search(r"\b(future|will)\b", q) else None

    if re.search(r"\b(authori[sz]ed|eligible|permitted|able) to (legally )?work|right to work|legally (authori[sz]ed|eligible)", q):
        narrow = re.search(r"\b(any employer|permanent\w*|unrestricted|restriction\w*|citizen\w*|green card|indefinite\w*)\b", q)
        if narrow or NEGATED.search(q) or ELSEWHERE.search(q) or not US.search(q):
            return None
        return saved.get("authorized_us")

    if re.search(r"(desired|expected|expect|target|requested) (annual |base )?(salary|compensation|pay)"
                 r"|(salary|compensation|pay) (expectation|requirement)", q):
        if re.search(r"\b(current|previous|history|hourly)\b", q) or not text_box:
            return None
        pay = posting.pay or find_pay(posting.notes)
        if pay == "hourly":
            return None
        return pay or (str(saved["salary_floor"]) if saved.get("salary_floor") else None)

    if NEGATED.search(q):
        return None
    m = re.search(r"\bstart\b.*\bwithin (\d+) weeks?\b|\bstart\b.*\bin (\d+) weeks?\b", q)
    if m:
        weeks = saved.get("start_within_weeks")
        return "Yes" if weeks and int(m[1] or m[2]) >= int(weeks) else None
    if re.search(r"(open|willing|able) (to )?(relocat|to relocation)|open to relocation|willing to relocat", q):
        return saved.get("relocate")
    if re.search(r"\b(available|able|willing|comfortable|open)\b.*\b(work|commute|come|be)\b.*\b(office|onsite|on site|hybrid)\b", q):
        return saved.get("onsite")
    return None
