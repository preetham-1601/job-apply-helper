from types import SimpleNamespace
from pathlib import Path

from jobhelper import matcher
from jobhelper.planner import plan_page


def f(label, kind="text", section="My Information", **kw):
    d = {"id": "x", "kind": kind, "label": label, "section": section, "name": "", "idAttr": "",
         "placeholder": "", "aria": "", "autocomplete": "", "value": "", "frame": 0}
    d.update(kw)
    return d


def test_basic_rules(profile):
    assert matcher.rule_key(f("First Name *"), profile) == "personal.first_name"
    assert matcher.rule_key(f("Last Name"), profile) == "personal.last_name"
    assert matcher.rule_key(f("Email Address"), profile) == "personal.email"
    assert matcher.rule_key(f("Phone Device Type"), profile) == "personal.phone_type"
    assert matcher.rule_key(f("Phone Number"), profile) == "personal.phone"
    assert matcher.rule_key(f("Postal Code"), profile) == "address.postal_code"
    assert matcher.rule_key(f("LinkedIn Profile"), profile) == "links.linkedin"
    assert matcher.rule_key(f("", autocomplete="given-name"), profile) == "personal.first_name"
    assert matcher.rule_key(f("Company Name"), profile) is None  # not the applicant's name


def test_sections(profile):
    assert matcher.rule_key(f("Job Title", section="Work Experience 2"), profile) == "work.title"
    assert matcher.rule_key(f("From", section="Work Experience 1"), profile) == "work.start"
    assert matcher.rule_key(f("From", section="Education 1"), profile) == "edu.start"
    assert matcher.rule_key(f("Location", section="Work Experience 1"), profile) == "work.location"
    assert matcher.section_index("Work Experience 2") == 1


def test_sensitive_always_left():
    for q in ["Are you legally authorized to work in the United States?",
              "Will you now or in the future require visa sponsorship?",
              "Gender", "Are you a protected veteran?", "Date of Birth", "Desired salary",
              "I certify that the information is true", "Password", "Have you ever been convicted of a felony?"]:
        assert matcher.sensitive_reason(q), q
    for q in ["First Name", "City", "Job Title", "How did you hear about us?"]:
        assert not matcher.sensitive_reason(q), q


def test_dates():
    assert matcher.format_date("2023-06", f("From", placeholder="MM/YYYY")) == "06/2023"
    assert matcher.format_date("2023-06", f("Start", type="month")) == "2023-06"
    assert matcher.format_date("2023-06", f("Month")) == "06"
    assert matcher.format_date("2023-06", f("Year")) == "2023"
    assert matcher.format_date("present", f("To")) is None


def test_choose_option():
    assert matcher.choose_option(["California", "CA"], ["Select", "Arizona", "California", "Colorado"]) == 2
    assert matcher.choose_option(["United States", "United States of America", "USA"],
                                 ["Canada", "United States of America", "United States Minor Outlying Islands"]) == 1
    assert matcher.choose_option(["+1", "United States", "United States of America"],
                                 ["Canada (+1)", "India (+91)", "United States of America (+1)"]) == 2
    assert matcher.choose_option(["No"], ["Yes", "No"]) == 1
    assert matcher.choose_option(["Master of Science", "Master's Degree"], ["Bachelor's Degree", "Master's Degree"]) == 1
    assert matcher.choose_option(["Mobile"], ["Landline", "Mobile"]) == 1
    assert matcher.choose_option(["Zebra"], ["Yes", "No"]) is None


def test_plan_leaves_yours(profile):
    posting = SimpleNamespace(resume=Path("r.pdf"), cover_letter=None, resume_warning="")
    fields = [
        f("First Name"),
        f("Are you legally authorized to work?", kind="radio",
          options=[{"id": "a", "text": "Yes", "value": "y"}, {"id": "b", "text": "No", "value": "n"}]),
        f("", kind="file", section="Resume/CV"),
        f("Why us?", kind="textarea", section="Questions"),
        f("I currently work here", kind="checkbox", section="Work Experience 1"),
        f("I currently work here", kind="checkbox", section="Work Experience 2"),
        f("To", section="Work Experience 1", placeholder="MM/YYYY"),
        f("To", section="Work Experience 2", placeholder="MM/YYYY"),
    ]
    plan = plan_page(fields, profile, posting)
    acts = [(d.action, d.value) for d in plan]
    assert acts[0] == ("fill", "Jane")
    assert plan[1].action == "leave" and plan[1].yours
    assert acts[2] == ("upload", "r.pdf")
    assert plan[3].action == "leave"
    assert plan[4].action == "check"          # job 1 is current
    assert plan[5].action == "skip"           # job 2 ended
    assert plan[6].action == "skip"           # no end date for a current job
    assert acts[7] == ("fill", "08/2023")


def test_secret_keys_refused(tmp_path):
    from jobhelper.profile import ProfileError, load_profile
    p = tmp_path / "p.yaml"
    p.write_text("personal:\n  first_name: A\n  password: hunter2\n")
    try:
        load_profile(p)
    except ProfileError:
        return
    raise AssertionError("a password key should be refused")


def test_never_a_different_school_or_major():
    from jobhelper.matcher import choose_option, plausible

    school = ["University of Wisconsin at Madison"]
    assert choose_option(school, ["American University", "University of Wisconsin"]) is None
    assert choose_option(school, ["American University", "University of Wisconsin - Madison"]) == 1
    assert not plausible(school, "American University")
    assert not plausible(school, "Wisconsin Lutheran College")
    assert not plausible(["Computer Science"], "Psychology")
    assert plausible(["Master of Science"], "Master's Degree")


def test_questions_about_a_degree(profile):
    from jobhelper.matcher import rule_key

    ask = lambda label: rule_key({"label": label, "kind": "combobox"}, profile)
    assert ask("What year did you graduate from your most recent degree program?") == "edu.end"
    assert ask("What is your major GPA for your most recent degree program?") == "edu.gpa"


def test_discipline_and_most_recent(profile):
    from jobhelper.matcher import rule_key
    from jobhelper.planner import _entry_index

    assert rule_key({"label": "Discipline", "kind": "combobox"}, profile) == "edu.field"
    seen = __import__("collections").defaultdict(int)
    _entry_index({"label": "End date year"}, "edu.end", seen)
    label = "What year did you graduate from your most recent degree program?"
    assert _entry_index({"label": label}, "edu.end", seen) == 0
