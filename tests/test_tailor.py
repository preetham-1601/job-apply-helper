from pathlib import Path

import yaml

from jobhelper import tailor
from jobhelper.postings import Posting

FACTS = {"name": "Pat Example", "contact": "pat@example.com", "sections": [
    {"title": "PROFESSIONAL EXPERIENCE", "entries": [{"head": "Engineer | Acme", "lines": [], "bullets": ["Built it"]}]}],
    "variants": [
        {"from": "A_Backend_Engineer", "summary": "Backend engineer building Java services.",
         "skills": [{"name": "Languages", "items": ["Java", "Python"]}]},
        {"from": "B_Frontend_Developer", "summary": "Frontend developer building Angular apps.",
         "skills": [{"name": "Languages", "items": ["TypeScript", "Python"]}]}]}


def test_picks_the_closest_summary_and_only_reorders_skills():
    chosen = tailor.plan(FACTS, "Frontend Developer", "Angular and Python")
    assert chosen["summary"] == FACTS["variants"][1]["summary"]
    assert chosen["skills"][0]["items"] == ["Python", "TypeScript"]
    assert "Rust" not in tailor.to_html(FACTS, tailor.plan(FACTS, "Rust Engineer", "Rust"))


def test_makes_a_pdf_once_and_never_writes_over_it(tmp_path):
    facts = tmp_path / "facts.yaml"
    facts.write_text(yaml.safe_dump(FACTS))
    p = Posting("Example Co", "Backend Engineer", "https://a")
    assert tailor.make([p], tmp_path, facts) == 1 and p.resume.read_bytes().startswith(b"%PDF")
    p.resume.write_bytes(b"%PDF edited by hand")
    again = Posting("Example Co", "Backend Engineer", "https://a")
    assert tailor.make([again], tmp_path, facts) == 0 and again.resume.read_bytes() == b"%PDF edited by hand"


def test_keywords_are_split_into_yours_and_not():
    matched, lacking = tailor.keywords(FACTS, "Java, Kafka and Go or Rust; go the extra mile")
    assert matched == ["Java"] and set(lacking) == {"Kafka", "Go", "Rust"}


def test_a_rewording_may_not_add_anything():
    old = FACTS["variants"][0]["summary"]
    assert tailor.truthful("Java engineer building backend services.", FACTS, old)
    assert not tailor.truthful("Backend engineer building Kafka services.", FACTS, old)
    assert not tailor.truthful("Backend engineer with 9 years of Java.", FACTS, old)


def test_a_rewording_may_not_drop_a_number():
    old = "Backend engineer with 3+ years building Java services."
    assert not tailor.truthful("Java engineer building backend services with years.", FACTS, old)


def test_the_model_cannot_put_a_saved_answer_in_another_question(profile):
    from jobhelper.planner import PlanOptions, plan_page

    class Guesses:
        def map_field(self, f, keys):
            return next(k for k in keys if k.endswith("how_did_you_hear"))

    field = {"id": "1", "frame": 0, "kind": "text", "type": "text", "tag": "input", "value": "",
             "label": "Are you based in NYC or nearby?"}
    decisions = plan_page([field], profile, Posting("Co", "Engineer", "https://a"), Guesses(), PlanOptions(), {})
    assert [d.value for d in decisions if d.action == "fill"] == [], [(d.key, d.reason) for d in decisions]
