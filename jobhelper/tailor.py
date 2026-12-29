"""A resume for a posting that has none, put together only from what your own resumes already say.

resume_facts.yaml holds the text of your existing tailored resumes. For a new posting this takes the
summary that fits it best, moves the skills it asks for to the front of each line, and keeps everything
else as it is. It also lists which of the posting's keywords you have and which you don't.

With the Claude command signed in on this computer, Claude may then re-word that one summary around the
matched keywords (settings.resume_writer: off to stop it). Its text is used only if every word and number
already appears in your resumes; otherwise your own summary stays. Everything else is never touched.
"""
from __future__ import annotations

import html
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import yaml

from .postings import safe_name

FACTS = Path("resume_facts.yaml")
STOP = set("a an and the of for to in on at with or is are asks years yrs plus not no time full posted listed".split())


# The words a posting is screened on. A keyword counts as yours only if your resumes use it.
KEYWORDS = """Java|Python|JavaScript|TypeScript|C++|C#|.NET|Go|Ruby|Rails|Scala|Kotlin|Swift|Rust|PHP|SQL|Bash
Spring Boot|Django|FastAPI|Flask|Node.js|Angular|React|React Native|Next.js|Vue|HTML|CSS|GraphQL|REST|SOAP|gRPC
Microservices|Distributed systems|Kafka|Pub/Sub|SQS|Lambda|EventBridge|AWS|Azure|GCP|Docker|Kubernetes|OpenShift
Terraform|Jenkins|GitHub Actions|CI/CD|Git|Linux|PostgreSQL|MySQL|Oracle|SQL Server|Cassandra|MongoDB|DynamoDB
Redis|Snowflake|Redshift|Databricks|BigQuery|Spark|Airflow|Dagster|dbt|ETL|Data pipelines|Data modeling
Data warehouse|LLM|RAG|LangChain|AI agents|MCP|Machine learning|LIMS|Jira|Agile|Unit testing|Accessibility""".replace("\n", "|").split("|")

# Ways a resume says the same thing
SAME = {"REST": ["REST APIs", "RESTful"], "HTML": ["HTML5"], "CSS": ["CSS3"], "Git": ["GitHub"],
        "LLM": ["LLMs", "language models"], "Data pipelines": ["data ingestion pipelines"]}


def _has(term: str, text: str) -> bool:
    forms = [term, *SAME.get(term, [])]
    if term == "Go":  # too common a word otherwise
        return bool(re.search(r"(?<![\w-])Go(?=[,;/]| or | and )|Golang", text))
    return any(re.search(rf"(?<![A-Za-z0-9]){re.escape(f)}(?![A-Za-z0-9+#])", text, re.I) for f in forms)


def keywords(facts: dict, posting_text: str) -> tuple[list[str], list[str]]:
    """(the posting's keywords you have, the ones your resumes don't mention)."""
    mine = yaml.safe_dump(facts, width=10_000, allow_unicode=True)
    asked = [k for k in KEYWORDS if _has(k, posting_text)]
    return [k for k in asked if _has(k, mine)], [k for k in asked if not _has(k, mine)]


PLAIN = set("a an and or the of for to in on at with by from as is are be this that i my me who".split())


def _vocabulary(text: str) -> set[str]:
    return {w.strip(".") for w in re.findall(r"[a-z0-9][a-z0-9+#./']*", text.lower().replace("-", " "))}


def truthful(new: str, facts: dict, old: str) -> bool:
    """Only words and numbers your resumes already use, and about as long as the summary it replaces."""
    known = _vocabulary(yaml.safe_dump(facts, width=10_000, allow_unicode=True))
    kept = set(re.findall(r"\d+\+?", old)) <= set(re.findall(r"\d+\+?", new))  # "3+ years" must survive
    return kept and 0.5 * len(old) <= len(new) <= 1.2 * len(old) and not (_vocabulary(new) - known - PLAIN)


def claude_command() -> str | None:
    local = Path.home() / ".local/bin/claude"  # launchd's PATH doesn't include it
    return shutil.which("claude") or (str(local) if local.exists() else None)


def reword(facts: dict, summary: str, role: str, matched: list[str]) -> str | None:
    """Claude's re-wording of your summary, or None to keep yours."""
    exe = claude_command()
    if not exe or not matched:
        return None
    prompt = ("Rewrite this resume summary so that it leads with the listed keywords. Use only facts and words "
              "from the summary and the keywords. Add no skill, number, duty or claim. Same length or shorter. "
              "Reply with the summary only.\n\n"
              f"Job title: {role}\nKeywords: {', '.join(matched)}\nSummary: {summary}")
    try:  # no tools, no connectors, no project settings: it can only answer with text
        r = subprocess.run([exe, "-p", "--model", "haiku", "--tools", "", "--strict-mcp-config",
                            "--setting-sources", "", "--no-session-persistence"],
                           input=prompt, capture_output=True, text=True, timeout=90, cwd=tempfile.gettempdir())
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode:
        print(f"Claude couldn't re-word a summary, so yours was kept: {(r.stdout or r.stderr).strip()[:160]}", flush=True)
        return None
    new = " ".join(r.stdout.split())
    return new if truthful(new, facts, summary) else None


def words(text: str) -> set[str]:
    return set(re.findall(r"[a-z][a-z0-9+#.]*[a-z0-9+#]|[a-z]", text.lower())) - STOP


def plan(facts: dict, role: str, about: str) -> dict:
    """Which summary and which skill order suit this posting. The role counts three times."""
    wanted, title = words(about), words(role)

    def fit(v):
        s, origin = words(v["summary"]), words(v["from"].replace("_", " "))
        return (len(s & wanted) + 3 * len((s | origin) & title)) / (len(s) ** 0.5)

    best = max(facts["variants"], key=fit)
    matched = keywords(facts, f"{role}. {about}")[0]
    hit = lambda item: any(_has(k, item) for k in matched)
    skills = [{"name": g["name"], "items": sorted(g["items"], key=lambda i: not hit(i))} for g in best["skills"]]
    skills.sort(key=lambda g: g["name"] != "Languages" and not any(map(hit, g["items"])))
    return {"from": best["from"], "summary": best["summary"], "skills": skills}


def to_html(facts: dict, chosen: dict) -> str:
    e = html.escape
    out = ["<!doctype html><meta charset='utf-8'><style>"
           "body{font:10.5pt/1.32 Arial,Helvetica,sans-serif;margin:0;color:#111}"
           "h1{text-align:center;font-size:22pt;margin:0}.c{text-align:center;border-bottom:1px solid #222;padding:2px 0 6px}"
           "h2{font-size:11.5pt;border-bottom:1px solid #222;margin:12px 0 6px;padding-bottom:2px}"
           "p{margin:0 0 4px}.h{font-weight:bold;margin-top:7px;break-after:avoid}ul{margin:2px 0;padding-left:20px}</style>",
           f"<h1>{e(facts['name'])}</h1><p class='c'>{e(facts['contact'])}</p>",
           f"<h2>SUMMARY</h2><p>{e(chosen['summary'])}</p><h2>TECHNICAL SKILLS</h2>"]
    out += [f"<p><b>{e(g['name'])}:</b> {e(', '.join(g['items']))}</p>" for g in chosen["skills"]]
    for section in facts["sections"]:
        out.append(f"<h2>{e(section['title'])}</h2>")
        for entry in section["entries"]:
            out.append(f"<p class='h'>{e(entry['head'])}</p>")
            out += [f"<p>{e(line)}</p>" for line in entry["lines"]]
            if entry["bullets"]:
                out.append("<ul>" + "".join(f"<li>{e(b)}</li>" for b in entry["bullets"]) + "</ul>")
    return "".join(out)


def make(postings, resume_dir: Path, facts_path: Path = FACTS, writer: str = "off") -> int:
    """Give every posting without a resume one in resume_dir/tailored. Returns how many it wrote."""
    missing = [p for p in postings if p.resume is None and not p.resume_url]
    if not missing or not facts_path.exists():
        return 0
    facts = yaml.safe_load(facts_path.read_text(encoding="utf-8"))
    dest = resume_dir / "tailored"
    dest.mkdir(parents=True, exist_ok=True)
    who = safe_name(facts["name"])
    todo = []
    for p in missing:
        matched, lacking = keywords(facts, f"{p.role}. {p.notes}")
        p.keywords = (f"keywords matched: {', '.join(matched) or 'none'}"
                      + (f"; not on your resume: {', '.join(lacking)}" if lacking else ""))
        path = (dest / f"{who}_Resume_{safe_name(p.company)}_{safe_name(p.role)}.pdf").resolve()
        if path.exists():  # yours to edit: never written over
            p.resume, p.resume_warning = path, ""
        else:
            todo.append((p, path))
    if todo:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page()
            for p, path in todo:
                chosen = plan(facts, p.role, p.notes)
                matched = keywords(facts, f"{p.role}. {p.notes}")[0]
                new = reword(facts, chosen["summary"], p.role, matched) if writer == "claude" else None
                if new:
                    chosen["summary"] = new
                if new:
                    p.keywords += "; summary re-worded by Claude, check it"
                page.set_content(to_html(facts, chosen))
                page.pdf(path=str(path), format="Letter",
                         margin={"top": "0.7in", "bottom": "0.7in", "left": "0.8in", "right": "0.8in"})
                p.resume, p.resume_warning = path, ""
            browser.close()
    for p in missing:
        p.warnings = [w for w in p.warnings if "resume" not in w]
    return len(todo)
