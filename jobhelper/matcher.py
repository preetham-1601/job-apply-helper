"""Decide what a form field is, without a model where possible.

Order of checks for every field:
1. Questions that are yours alone (work authorization, sponsorship, demographics, age,
   signatures, terms, consent, salary, legal history, passwords) -> left for you. Always.
2. The field's autocomplete attribute.
3. Plain rules on the field's label, name, id and placeholder, using the nearest heading
   to tell a work-history "Start date" from an education one.
4. Your standard and custom answers.
The local model (see llm.py) is only asked about fields that get past step 1 and match nothing.
"""
from __future__ import annotations

import re

from .profile import Profile, parse_year_month


def norm(s: str | None) -> str:
    s = (s or "").lower()
    s = s.replace("&", " and ")
    s = re.sub(r"[^a-z0-9+]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


# ---------------------------------------------------------------- yours alone
SENSITIVE_RULES: list[tuple[str, str]] = [
    ("work authorization / sponsorship",
     r"authori[sz]ed to work|authori[sz]ation to work|work authori[sz]ation|eligible to work|legally (able|authori[sz]ed|eligible|permitted)"
     r"|right to work|work permit|sponsor|visa\b|h ?1 ?b|citizenship|citizen|immigration|green card|\bopt\b|\bcpt\b|\bead\b|permanent resident"),
    ("demographics / self-identification",
     r"gender|\bsex\b|race\b|racial|ethnic|hispanic|latin[oax]|veteran|disab|sexual orientation|transgender|pronoun"
     r"|self ?identif|voluntary (self|disclosure)|\beeo\b|equal (employment )?opportunity|military|armed forces|protected"),
    ("age / identity",
     r"date of birth|birth ?date|\bdob\b|\bage\b|18 years|over 18|at least 18|social security|\bssn\b|national (id|insurance)"
     r"|passport|driver s licen|drivers licen|tax id|identity"),
    ("legal history",
     r"convict|criminal|felony|misdemeanor|background check|arrest|non ?compete|non ?solicit|restrictive covenant|government official|public official"),
    ("signature / terms / consent",
     r"\bi (certify|attest|acknowledge|agree|consent|confirm|understand|declare|affirm)\b|\bterms\b|privacy (policy|notice|statement)"
     r"|consent|signature|sign here|\be ?sign|electronic(ally)? sign|acknowledg|attest|certif|declar|agree"),
    ("account / security",
     r"password|passcode|create (an |your )?account|security question|verification code|one time (code|password)|\botp\b|username|user name"),
    ("pay expectations",
     r"salary|compensation|pay (expectation|requirement|range)|desired (pay|rate|wage)|expected (pay|salary|rate)|hourly rate|current pay"),
]
_SENSITIVE = [(cat, re.compile(rx)) for cat, rx in SENSITIVE_RULES]


def sensitive_reason(*texts: str) -> str | None:
    t = " ".join(norm(x) for x in texts if x)
    for cat, rx in _SENSITIVE:
        if rx.search(t):
            return cat
    return None


# ---------------------------------------------------------------- plain rules
AUTOCOMPLETE_MAP = {
    "given-name": "personal.first_name",
    "family-name": "personal.last_name",
    "name": "personal.full_name",
    "nickname": "personal.preferred_name",
    "email": "personal.email",
    "tel": "personal.phone",
    "tel-national": "personal.phone",
    "tel-country-code": "personal.phone_country_code",
    "address-line1": "address.line1",
    "street-address": "address.line1",
    "address-line2": "address.line2",
    "address-level2": "address.city",
    "address-level1": "address.state",
    "postal-code": "address.postal_code",
    "country": "address.country",
    "country-name": "address.country",
}

GENERAL_RULES: list[tuple[str, str]] = [
    ("personal.preferred_name", r"preferred (first )?name|nick ?name"),
    ("personal.first_name", r"\b(first|given|fore) ?name\b|\bfname\b|firstname|first_name"),
    ("personal.last_name", r"\b(last|family|sur) ?name\b|\blname\b|lastname|surname"),
    ("personal.full_name", r"^(your |full |legal |candidate )?(full )?name( required)?$|\bfull (legal )?name\b"),
    ("personal.email", r"e ?mail"),
    ("personal.phone_country_code", r"country (phone )?code|phone country|phone code|dial(ing)? code|country calling"),
    ("personal.phone_extension", r"extension|\bext\b"),
    ("personal.phone_type", r"phone (device )?type|type of phone|device type"),
    ("personal.phone", r"phone|mobile|cell\b|telephone|contact number"),
    ("address.line2", r"address (line )?2|\bapt\b|apartment|suite|unit\b"),
    ("address.line1", r"address (line )?1|street|^address( required)?$|mailing address|home address|residential address|addressline1"),
    ("address.city", r"\bcity\b|\btown\b|locality"),
    ("address.state", r"\bstate\b|province|\bregion\b|county"),
    ("address.postal_code", r"\bzip\b|zip ?code|postal|post ?code"),
    ("address.country", r"\bcountry\b"),
    ("links.linkedin", r"linked ?in"),
    ("links.github", r"git ?hub"),
    ("links.portfolio", r"portfolio|personal (web ?)?site|\bwebsite\b|\burl\b"),
]

WORK_SECTION = re.compile(r"work experience|employment|work history|professional experience|previous (job|employ)|experience \d|job \d|^experience$|employer")
EDU_SECTION = re.compile(r"education|school|academic|degree|universit|college")

WORK_RULES: list[tuple[str, str]] = [
    ("work.current", r"currently work|i currently|current(ly)? (employed|job|role|position|employer)|still work|present employer"),
    ("work.title", r"job title|\btitle\b|position|\brole\b|designation"),
    ("work.company", r"company|employer|organi[sz]ation|business name"),
    ("work.location", r"location|\bcity\b"),
    ("work.description", r"description|responsibilit|duties|summary|role description"),
    ("work.start", r"\bfrom\b|start|began|begin"),
    ("work.end", r"\bto\b|\bend\b|until|left"),
]

EDU_RULES: list[tuple[str, str]] = [
    ("edu.school", r"school|universit|college|institution"),
    ("edu.field", r"field of study|major|discipline|area of study|specialization|concentration"),
    ("edu.degree", r"degree|qualification"),
    ("edu.gpa", r"\bgpa\b|grade|overall result|cgpa"),
    ("edu.start", r"\bfrom\b|start|began|begin"),
    ("edu.end", r"\bto\b|\bend\b|graduat|completion|finish"),
]

# Strongly named fields that identify a work or education entry even without a heading.
STRONG_RULES: list[tuple[str, str]] = [
    ("edu.school", r"\b(school|university|college)( name)?\b"),
    ("edu.field", r"field of study|\bmajor\b|\bdiscipline\b"),
    ("edu.degree", r"^degree|degree (type|earned|level)"),
    ("edu.gpa", r"\bgpa\b"),
    ("work.company", r"(current|most recent|previous) (company|employer)|employer name"),
    ("work.title", r"(current|most recent) (job )?title|job title"),
]

ANSWER_RULES: list[tuple[str, str]] = [
    ("answers.how_did_you_hear", r"how did you (hear|find|learn|come across)|where did you (hear|find|see)|\bsource\b|how were you referred"),
    ("answers.previously_employed_here", r"(previously|ever|formerly|before) (been )?(employ|work)|worked (for|at|here) (before|previously)|former employee|prior employ"),
    ("answers.relatives_at_company", r"relative|family member|related to (any|an) (employee|one)"),
]

_GENERAL = [(k, re.compile(rx)) for k, rx in GENERAL_RULES]
_WORK = [(k, re.compile(rx)) for k, rx in WORK_RULES]
_EDU = [(k, re.compile(rx)) for k, rx in EDU_RULES]
_STRONG = [(k, re.compile(rx)) for k, rx in STRONG_RULES]
_ANSWERS = [(k, re.compile(rx)) for k, rx in ANSWER_RULES]

FILE_RESUME = re.compile(r"resume|r sum|\bcv\b|curriculum")
FILE_COVER = re.compile(r"cover ?letter")


def section_kind(section: str) -> str | None:
    s = norm(section)
    if not s:
        return None
    if EDU_SECTION.search(s):
        return "edu"
    if WORK_SECTION.search(s):
        return "work"
    return None


def section_index(section: str) -> int | None:
    """'Work Experience 2' -> 1 (zero-based)."""
    m = re.search(r"(\d+)\s*$", (section or "").strip())
    if m and section_kind(section):
        n = int(m.group(1))
        if 1 <= n <= 20:
            return n - 1
    return None


def field_text(f: dict) -> str:
    """The words that describe a field: label, aria label, name, id, placeholder."""
    parts = [f.get("label"), f.get("aria"), f.get("placeholder"), f.get("name"), f.get("idAttr")]
    return " ".join(p for p in parts if p)


def rule_key(f: dict, profile: Profile) -> str | None:
    """Return a profile key for a field from rules alone, or None."""
    ac = (f.get("autocomplete") or "").lower().split()
    for token in reversed(ac):
        if token in AUTOCOMPLETE_MAP:
            return AUTOCOMPLETE_MAP[token]

    text = norm(field_text(f))
    label = norm(f.get("label") or f.get("aria") or "")
    kind = section_kind(f.get("section") or "")

    # A question that mentions your degree may be asking for its GPA or year, not its name.
    if re.search(r"\bgpa\b", label):
        return "edu.gpa"
    if re.search(r"\byear\b.*\bgraduat|graduation year|end date year", label):
        return "edu.end"

    if kind == "work":
        for key, rx in _WORK:
            if rx.search(label) or rx.search(text):
                return key
    if kind == "edu":
        for key, rx in _EDU:
            if rx.search(label) or rx.search(text):
                return key
    if kind is None:
        for key, rx in _STRONG:
            if rx.search(label) or rx.search(text):
                return key

    answers = profile.data.get("standard_answers") or {}
    for key, rx in _ANSWERS:
        if key.split(".", 1)[1] in answers and (rx.search(label) or rx.search(text)):
            return key

    if kind in ("work", "edu"):
        # Inside a work or education block only links can still apply.
        for key, rx in _GENERAL:
            if key.startswith("links.") and (rx.search(label) or rx.search(text)):
                return key
        return None

    # Try the visible label first, then the technical name/id/placeholder.
    for source in (label, text):
        if not source:
            continue
        for key, rx in _GENERAL:
            if rx.search(source):
                return key
    return None


def custom_answer(f: dict, profile: Profile) -> str | None:
    """Your own extra answers: custom_answers: [{match: 'words or regex', answer: '...'}]."""
    question = norm(" ".join(x for x in (f.get("label"), f.get("groupLabel"), f.get("aria")) if x))
    for item in profile.custom_answers:
        if not isinstance(item, dict):
            continue
        pattern, answer = item.get("match"), item.get("answer")
        if not pattern or answer is None:
            continue
        try:
            if re.search(str(pattern), question, re.I):
                return str(answer)
        except re.error:
            if norm(str(pattern)) in question:
                return str(answer)
    return None


# ---------------------------------------------------------------- values
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December"]


def date_part(text: str) -> str | None:
    t = norm(text)
    has_m, has_y = bool(re.search(r"\bmonth\b|\bmm\b", t)), bool(re.search(r"\byear\b|\byyyy\b", t))
    if has_m and not has_y:
        return "month"
    if has_y and not has_m:
        return "year"
    return None


def format_date(raw: str, f: dict) -> str | None:
    """Turn '2023-06' into whatever the field looks like it wants."""
    ym = parse_year_month(raw)
    if not ym:
        return None
    y, m = ym
    text = " ".join(x for x in (f.get("label"), f.get("aria"), f.get("placeholder"), f.get("name")) if x)
    part = date_part(text)
    if part == "month":
        return f"{m:02d}"
    if part == "year":
        return str(y)
    itype = (f.get("type") or "").lower()
    if itype == "month":
        return f"{y}-{m:02d}"
    if itype == "date":
        return f"{y}-{m:02d}-01"
    ph = (f.get("placeholder") or "").lower().replace(" ", "")
    if "mm/dd/yyyy" in ph:
        return f"{m:02d}/01/{y}"
    if "dd/mm/yyyy" in ph:
        return f"01/{m:02d}/{y}"
    if "yyyy-mm" in ph:
        return f"{y}-{m:02d}"
    if ph in ("yyyy",):
        return str(y)
    return f"{m:02d}/{y}"


def date_alternates(raw: str, f: dict) -> list[str]:
    """Spellings of a date part for dropdowns (month names, numbers, year)."""
    ym = parse_year_month(raw)
    if not ym:
        return []
    y, m = ym
    part = date_part(" ".join(x for x in (f.get("label"), f.get("aria"), f.get("name")) if x))
    if part == "year":
        return [str(y)]
    if part == "month":
        return [MONTHS[m - 1], MONTHS[m - 1][:3], f"{m:02d}", str(m)]
    return [format_date(raw, f) or ""]


# ---------------------------------------------------------------- dropdown options
PLACEHOLDER_OPTION = re.compile(r"^(select|select one|select an option|choose|choose one|please select|none selected|\-+)?$")


SCHOOL_NAME = re.compile(r"\b(university|college|institute of)\b")
_FILLER_WORDS = {"university", "college", "institute", "school", "of", "the", "at", "in", "and", "degree", "a", "s"}


def core_words(text: str) -> set[str]:
    """The words that tell one answer from another."""
    return set(norm(text).split()) - _FILLER_WORDS


def plausible(wanted: list[str], option: str) -> bool:
    """A check on the local model's pick: it must share the substance of your answer, or it's a guess."""
    o = core_words(option)
    for w in wanted:
        words = core_words(w)
        if not o or not words:
            continue
        if SCHOOL_NAME.search(norm(w)):
            if words == o:
                return True
        elif words <= o or o <= words:
            return True
    return False


def choose_option(wanted: list[str], options: list[str]) -> int | None:
    """Pick the option that means the same as one of the wanted values. None if unsure."""
    if not wanted or not options:
        return None
    wn = [norm(w) for w in wanted if norm(w)]
    if not wn:
        return None
    if SCHOOL_NAME.search(wn[0]):  # a university name without the campus is a different school
        same = [i for i, o in enumerate(options) if core_words(o) == core_words(wn[0])]
        return same[0] if len(same) == 1 else None
    scores: list[float] = []
    for opt in options:
        o = norm(opt)
        if PLACEHOLDER_OPTION.match(o):
            scores.append(0)
            continue
        best, extra = 0.0, 0.0
        for i, w in enumerate(wn):
            q = 0.0
            if o == w:
                q = 3.0
            elif len(w) >= 2 and (o.startswith(w + " ") or w.startswith(o + " ")):
                q = 2.0
            else:
                ot, wt = set(o.split()), set(w.split())
                if wt and wt <= ot and (len(w) >= 3 or len(wt) > 1 or w.isdigit()):
                    q = 1.0
                elif ot and ot <= wt and len(o) >= 3:
                    q = 0.8
            if q and i == 0:
                best = max(best, q + 0.1)  # the main value beats aliases
            elif q:
                if q > best:
                    extra += best and 0.5
                    best = max(best, q)
                else:
                    extra += 0.5
        scores.append(best + extra if best else 0)
    top = max(scores)
    if top <= 0:
        return None
    if scores.count(top) > 1:
        return None
    return scores.index(top)
