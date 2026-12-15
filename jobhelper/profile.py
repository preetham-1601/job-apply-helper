"""Load the applicant profile (profile.yaml) and look up values by key.

The profile never holds passwords, ID numbers or card numbers. Loading fails if a key
looks like one, so nothing secret ends up typed into a form or written to a log.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

FORBIDDEN_KEY_RE = re.compile(
    r"pass(word|code|phrase)|secret|token|api.?key|ssn|social.?security|card.?number|cvv|"
    r"passport.?(no|number)|driver.?licen[cs]e.?(no|number)",
    re.I,
)

PRESENT_WORDS = {"present", "current", "now", "ongoing", ""}

# Every key the matcher or the local model may choose, with a short description for the model.
BASE_KEYS: dict[str, str] = {
    "personal.first_name": "first / given name",
    "personal.last_name": "last / family name",
    "personal.full_name": "full name in one box",
    "personal.preferred_name": "preferred first name or nickname",
    "personal.email": "email address",
    "personal.phone": "phone number",
    "personal.phone_country_code": "phone country code, like +1",
    "personal.phone_type": "phone type, like Mobile",
    "address.line1": "street address",
    "address.line2": "apartment, suite or unit",
    "address.city": "city of residence",
    "address.state": "state or province of residence",
    "address.postal_code": "ZIP or postal code",
    "address.country": "country of residence",
    "links.linkedin": "LinkedIn profile URL",
    "links.github": "GitHub profile URL",
    "links.portfolio": "personal website or portfolio URL",
    "work.company": "employer name in a work-history entry",
    "work.title": "job title in a work-history entry",
    "work.location": "location of a work-history entry",
    "work.start": "start date of a work-history entry",
    "work.end": "end date of a work-history entry",
    "work.current": "checkbox: I currently work here",
    "work.description": "description of a work-history entry",
    "edu.school": "school or university name",
    "edu.degree": "degree earned",
    "edu.field": "field of study or major",
    "edu.gpa": "GPA or overall grade",
    "edu.start": "start date of an education entry",
    "edu.end": "end or graduation date of an education entry",
}

STANDARD_ANSWER_KEYS: dict[str, str] = {
    "how_did_you_hear": "how did you hear about this job",
    "previously_employed_here": "have you worked for this company before",
    "relatives_at_company": "do you have relatives working at this company",
}

COUNTRY_ALIASES = {
    "united states": ["United States", "United States of America", "USA", "US", "U.S."],
    "united states of america": ["United States of America", "United States", "USA", "US"],
    "usa": ["USA", "United States", "United States of America", "US"],
    "india": ["India", "IN"],
    "canada": ["Canada", "CA"],
    "united kingdom": ["United Kingdom", "UK", "Great Britain"],
}


class ProfileError(Exception):
    pass


def _check_forbidden(obj, trail: str = "") -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if FORBIDDEN_KEY_RE.search(str(k)):
                raise ProfileError(
                    f"Profile key '{trail}{k}' looks like a secret or ID number. Remove it: "
                    "this tool never stores or types passwords, ID numbers or card numbers."
                )
            _check_forbidden(v, f"{trail}{k}.")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _check_forbidden(v, f"{trail}{i}.")


def _s(v) -> str:
    if v is None:
        return ""
    return str(v).strip()


def is_present(v) -> bool:
    return _s(v).lower() in PRESENT_WORDS


def parse_year_month(v) -> tuple[int, int] | None:
    """'2023-06', '2023-06-15', '06/2023', '2023' -> (year, month). 'present' -> None."""
    s = _s(v)
    if is_present(s):
        return None
    m = re.match(r"^(\d{4})[-/.](\d{1,2})", s)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.match(r"^(\d{1,2})[-/.](\d{4})$", s)
    if m:
        return int(m.group(2)), int(m.group(1))
    m = re.match(r"^(\d{4})$", s)
    if m:
        return int(m.group(1)), 1
    return None


@dataclass
class Profile:
    data: dict
    path: Path | None = None
    custom_answers: list[dict] = field(default_factory=list)

    @property
    def settings(self) -> dict:
        return self.data.get("settings") or {}

    def keys(self) -> dict[str, str]:
        """All keys a field can map to, with descriptions."""
        keys = dict(BASE_KEYS)
        answers = self.data.get("standard_answers") or {}
        for k in answers:
            desc = STANDARD_ANSWER_KEYS.get(k, str(k).replace("_", " "))
            keys[f"answers.{k}"] = desc
        return keys

    def _items(self, group: str) -> list[dict]:
        name = {"work": "work_history", "edu": "education"}[group]
        return [i or {} for i in (self.data.get(name) or [])]

    def count(self, group: str) -> int:
        return len(self._items(group))

    def value(self, key: str, index: int = 0) -> str | None:
        """Raw value for a key, or None when the profile has nothing for it."""
        group, _, name = key.partition(".")
        if group in ("work", "edu"):
            items = self._items(group)
            if index >= len(items):
                return None
            item = items[index]
            if name == "current":
                return "yes" if group == "work" and is_present(item.get("end")) else None
            if name == "end" and is_present(item.get("end")):
                return None
            v = _s(item.get(name))
            return v or None
        if group == "answers":
            v = _s((self.data.get("standard_answers") or {}).get(name))
            return v or None
        section = self.data.get(group) or {}
        if key == "personal.full_name":
            full = _s(section.get("full_name"))
            if not full:
                full = " ".join(x for x in (_s(section.get("first_name")), _s(section.get("last_name"))) if x)
            return full or None
        v = _s(section.get(name))
        return v or None

    def alternates(self, key: str, index: int = 0) -> list[str]:
        """The value plus other spellings that a dropdown might use."""
        v = self.value(key, index)
        if v is None:
            return []
        out = [v]
        if key == "address.state":
            code = _s((self.data.get("address") or {}).get("state_code"))
            if code:
                out.append(code)
        elif key == "address.country":
            out += COUNTRY_ALIASES.get(v.lower(), [])
        elif key == "personal.phone_country_code":
            country = _s((self.data.get("address") or {}).get("country"))
            if country:
                out += COUNTRY_ALIASES.get(country.lower(), [country])
        elif key == "edu.degree":
            low = v.lower()
            if "master" in low or re.match(r"^m\.?s\.?$", low):
                out += ["Master's Degree", "Masters", "Master", "MS", "M.S."]
            elif "bachelor" in low or re.match(r"^b\.?(s|e|tech|eng)\.?", low):
                out += ["Bachelor's Degree", "Bachelors", "Bachelor", "BS", "B.S."]
            elif "doctor" in low or "phd" in low.replace(".", ""):
                out += ["Doctorate", "PhD", "Ph.D."]
            elif "associate" in low:
                out += ["Associate's Degree", "Associate"]
        elif key in ("work.current",):
            out = ["Yes"]
        # keep order, drop duplicates
        seen, uniq = set(), []
        for x in out:
            if x.lower() not in seen:
                seen.add(x.lower())
                uniq.append(x)
        return uniq


def load_profile(path: str | Path) -> Profile:
    p = Path(path).expanduser()
    if not p.exists():
        raise ProfileError(f"Profile file not found: {p}. Copy profile.example.yaml to profile.yaml and fill it in.")
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ProfileError("profile.yaml should be a mapping of sections (personal, address, ...).")
    _check_forbidden(data)
    custom = data.get("custom_answers") or []
    if not isinstance(custom, list):
        raise ProfileError("custom_answers should be a list of {match: ..., answer: ...} items.")
    return Profile(data=data, path=p, custom_answers=custom)
