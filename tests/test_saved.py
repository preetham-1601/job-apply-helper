import pytest

from jobhelper import saved
from jobhelper.planner import plan_page
from jobhelper.postings import Posting

ANSWERS = {"authorized_us": "Yes", "sponsorship_future": "Yes", "visa_expires": "2030-01-31",
           "salary_floor": 90000, "relocate": "Yes", "onsite": "Yes", "start_within_weeks": 3}


def ask(profile, label, kind="text", notes="", **extra):
    profile.data["saved_answers"] = ANSWERS
    return saved.answer({"label": label, "kind": kind, **extra}, profile, Posting("Co", "Eng", "https://a", notes=notes))


@pytest.mark.parametrize("question, expected", [
    ("Are you legally authorized to work in the United States?", "Yes"),
    ("Will you now or in the future require Acme's sponsorship to continue or extend your current work authorization status", "Yes"),
    ("Are you available to work at least three days a week in our NYC office?", "Yes"),
    ("Can you start within 3 weeks of an offer accept?", "Yes"),
    ("Are you based in NYC or open to relocation?", "Yes"),
    ("If yes, please describe your current visa and expiration date, if applicable.",
     "My current work authorization expires on January 31, 2030."),
])
def test_clear_questions_get_the_saved_answer(profile, question, expected):
    assert ask(profile, question) == expected


@pytest.mark.parametrize("question", [
    "Are you authorized to work in the United States without sponsorship?",
    "Do you currently require visa sponsorship?",
    "Are you able to work without sponsorship now or in the future?",
    "Are you authorized to work in the US for any employer?",
    "Are you legally authorized to work in Canada?",
    "Are you a US citizen or green card holder?",
    "What is your current salary?",
    "Can you start within 2 weeks?",
    "Gender", "Are you a protected veteran?", "I certify that I am authorized to work in the United States",
])
def test_anything_that_could_flip_the_answer_stays_yours(profile, question):
    assert ask(profile, question) is None


def test_salary_is_the_midpoint_else_the_floor(profile):
    assert ask(profile, "Desired Salary?", notes="$151K-170K plus equity") == "160000"
    assert ask(profile, "Salary expectations", notes="$101.8K-$158.1K") == "130000"
    assert ask(profile, "Desired salary", notes="pay not listed") == "90000"
    assert ask(profile, "Desired salary", notes="$49-$78 per hour") is None
    assert saved.find_pay("Compensation $151K – $170K • Offers Equity") == "160000"


def test_nothing_is_answered_without_saved_answers(profile):
    field = {"id": "1", "frame": 0, "kind": "text", "label": "Are you legally authorized to work in the United States?"}
    assert plan_page([field], profile, Posting("Co", "Eng", "https://a"))[0].yours


def test_picks_the_matching_option(profile):
    profile.data["saved_answers"] = ANSWERS
    field = {"id": "1", "frame": 0, "kind": "radio", "groupLabel": "Will you require sponsorship?",
             "options": [{"text": "Yes"}, {"text": "No"}]}
    d = plan_page([field], profile, Posting("Co", "Eng", "https://a"))[0]
    assert (d.action, d.value) == ("select", "Yes")
