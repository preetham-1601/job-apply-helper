"""Turn the fields found on a page into a plan: what to fill, what to upload, what to leave for you."""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from . import matcher, saved
from .profile import Profile


@dataclass
class Decision:
    field: dict
    action: str  # fill | select | check | upload | choose (dynamic dropdown) | leave | skip
    key: str | None = None
    index: int = 0
    value: str | None = None
    alternates: list[str] = field(default_factory=list)
    option: int | None = None  # index into field["options"] for select / radio
    reason: str = ""
    yours: bool = False  # a question only you should answer

    @property
    def label(self) -> str:
        f = self.field
        return (f.get("label") or f.get("groupLabel") or f.get("aria") or f.get("placeholder")
                or f.get("name") or f.get("kind") or "field").strip()[:120]


@dataclass
class PlanOptions:
    overwrite: bool = False
    trust_resume_names: bool = False


def _question(f: dict) -> str:
    return " ".join(x for x in (f.get("label"), f.get("groupLabel"), f.get("aria")) if x)


OPEN_QUESTION = re.compile(r"^\s*(why|what|how|describe|tell|explain|share|please (describe|tell|explain|share))\b", re.I)


def _open_question(kind: str, question: str) -> bool:
    """A free-text question wants your words; a profile value must never land in it."""
    return kind in ("text", "textarea") and (kind == "textarea" or len(question) > 80 or bool(OPEN_QUESTION.match(question)))


def plan_page(fields: list[dict], profile: Profile, posting, mapper=None,
              opts: PlanOptions | None = None, state: dict | None = None) -> list[Decision]:
    """posting needs .resume (Path|None), .cover_letter, .resume_warning.
    state is shared across pages of one posting (remembers that the resume went up)."""
    opts = opts or PlanOptions()
    state = state if state is not None else {}
    seen: dict[tuple, int] = defaultdict(int)
    out: list[Decision] = []

    for f in fields:
        kind = f.get("kind")
        question = _question(f)
        section = f.get("section") or ""

        if kind == "password":
            out.append(Decision(f, "leave", reason="password box: sign in yourself", yours=True))
            continue

        # 0. Questions you have given a standing answer to.
        mine = saved.answer(f, profile, posting)
        if mine is not None:
            if f.get("value") and not opts.overwrite and kind != "radio":
                out.append(Decision(f, "skip", reason="already filled"))
            else:
                out.append(_decide_value(f, None, 0, str(mine), [str(mine)], saved.HOW))
            continue

        # 1. Questions that are yours alone. Checked on the question, its group and its heading.
        why = matcher.sensitive_reason(question, f.get("placeholder") or "", f.get("name") or "", section)
        if kind == "file":
            why = None  # a file box under a heading like "Resume" is fine; handled below
        if why:
            out.append(Decision(f, "leave", reason=why, yours=True))
            continue

        # 2. File uploads: only this posting's own resume / cover letter.
        if kind == "file":
            text = matcher.norm(" ".join([question, f.get("name") or "", f.get("idAttr") or "", section]))
            if matcher.FILE_COVER.search(text):
                if posting.cover_letter:
                    out.append(Decision(f, "upload", value=str(posting.cover_letter), reason="cover letter"))
                else:
                    out.append(Decision(f, "leave", reason="cover letter box; no cover letter for this posting"))
            elif matcher.FILE_RESUME.search(text) or (not text.strip()):
                if state.get("resume_uploaded"):
                    out.append(Decision(f, "skip", reason="resume already uploaded for this posting"))
                elif not posting.resume:
                    out.append(Decision(f, "leave", reason="no tailored resume found for this posting"))
                elif posting.resume_warning and not opts.trust_resume_names:
                    out.append(Decision(f, "leave", reason=posting.resume_warning))
                else:
                    out.append(Decision(f, "upload", value=str(posting.resume), reason="tailored resume"))
            else:
                out.append(Decision(f, "leave", reason="file box that isn't for a resume"))
            continue

        if kind == "checkbox-group":
            out.append(Decision(f, "leave", reason="multiple-choice checkboxes"))
            continue

        # Don't overwrite what's already there (sites often prefill from your resume).
        if f.get("value") and not opts.overwrite and kind not in ("radio", "checkbox"):
            out.append(Decision(f, "skip", reason="already filled"))
            continue

        # 3. Rules, then your custom answers, then the local model.
        key = matcher.rule_key(f, profile)
        how = "rule"
        if not key:
            custom = matcher.custom_answer(f, profile)
            if custom is not None:
                out.append(_decide_value(f, None, 0, custom, [custom], "your custom answer"))
                continue
        # An unlabelled dropdown could be asking anything, so the model isn't allowed to guess at it.
        unlabelled = kind in ("select", "combobox", "listbox") and not question.strip()
        if not key and not unlabelled and not _open_question(kind, question) and mapper is not None and kind in ("text", "select", "radio", "combobox", "listbox", "textarea"):
            key = mapper.map_field(f, profile.keys())
            how = "local model"
            # a list of choices never asks for your name or contact details
            if key and kind in ("select", "combobox", "listbox", "radio") and key.split(".")[0] in ("first_name", "last_name", "email", "phone", "full_name", "personal"):
                key = None
            # your saved yes/no and "where did you hear" answers go only where a rule or your own words match
            if key and key.split(".")[-1] in ("how_did_you_hear", "previously_employed_here", "relatives_at_company"):
                key = None
            if key and matcher.sensitive_reason(question):  # belt and braces
                key = None

        if kind == "checkbox":
            if key == "work.current":
                idx = _entry_index(f, key, seen)
                if profile.value("work.current", idx):
                    out.append(Decision(f, "check", key=key, index=idx, reason="you still work here"))
                else:
                    out.append(Decision(f, "skip", key=key, index=idx, reason="not your current job"))
            else:
                out.append(Decision(f, "leave", reason="checkbox"))
            continue

        if not key:
            if kind == "textarea" or len(question) > 80:
                out.append(Decision(f, "leave", reason="open question"))
            else:
                out.append(Decision(f, "leave", reason="didn't recognise this field"))
            continue

        idx = _entry_index(f, key, seen)
        group = key.split(".", 1)[0]
        if group in ("work", "edu") and idx >= profile.count(group):
            out.append(Decision(f, "skip", key=key, index=idx, reason=f"no entry #{idx + 1} in your {group} history"))
            continue

        raw = profile.value(key, idx)
        if raw is None:
            if key in ("work.end",):
                out.append(Decision(f, "skip", key=key, index=idx, reason="you still work here"))
            else:
                out.append(Decision(f, "leave", key=key, index=idx, reason=f"your profile has no {key}"))
            continue

        if key.endswith(".start") or key.endswith(".end"):
            value = matcher.format_date(raw, f) or raw
            alts = matcher.date_alternates(raw, f) or [value]
        else:
            value = raw
            alts = profile.alternates(key, idx) or [raw]
        out.append(_decide_value(f, key, idx, value, alts, how))
    return out


def _entry_index(f: dict, key: str, seen: dict) -> int:
    """Which work/education entry a field belongs to: from 'Work Experience 2', else by order."""
    group = key.split(".", 1)[0]
    if group not in ("work", "edu"):
        return 0
    if re.search(r"most recent|highest", f.get("label") or "", re.I):
        return 0  # your history lists the most recent first
    from_heading = matcher.section_index(f.get("section") or "")
    part = matcher.date_part(" ".join(x for x in (f.get("label"), f.get("aria"), f.get("name")) if x)) or ""
    counter = (key, part)
    seen[counter] += 1
    if from_heading is not None:
        return from_heading
    return seen[counter] - 1


def _decide_value(f: dict, key, idx: int, value: str, alts: list[str], how: str) -> Decision:
    kind = f.get("kind")
    if kind in ("select", "radio"):
        texts = [o.get("text", "") for o in f.get("options") or []]
        choice = matcher.choose_option(alts, texts)
        if choice is None:
            # also try the option values (e.g. 'CA')
            vals = [o.get("value", "") for o in f.get("options") or []]
            choice = matcher.choose_option(alts, vals)
        if choice is None:
            return Decision(f, "choose", key=key, index=idx, value=value, alternates=alts,
                            reason=f"{how}; option to be picked by the local model")
        return Decision(f, "select", key=key, index=idx, value=texts[choice], option=choice, reason=how)
    if kind in ("combobox", "listbox"):
        return Decision(f, "choose", key=key, index=idx, value=value, alternates=alts, reason=how)
    return Decision(f, "fill", key=key, index=idx, value=value, alternates=alts, reason=how)
