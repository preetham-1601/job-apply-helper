from jobhelper.postings import Posting
from jobhelper.summary import group


def _p(link, status, tab, company="Co"):
    return Posting(company, "Engineer", link, status=status, tab=tab)


def test_groups_today_earlier_and_drafts():
    out = group([_p("https://a", "New - not applied", "2026-12-29"),
                 _p("https://b", "New - not applied", "2026-12-22"),
                 _p("https://c", "Filled, waiting for your review", "2026-12-22"),
                 _p("https://d", "New - not applied", "2026-12-22"),
                 _p("https://d", "Applied", "2026-12-29"),
                 _p("https://e", "Needs sign-in", "2026-12-29")], "2026-12-29", {})
    assert {r["link"] for r in out["today"]["rows"]} == {"https://a", "https://e"}
    assert [r["link"] for r in out["earlier"]["rows"]] == ["https://b"]
    assert [r["link"] for r in out["drafts"]["rows"]] == ["https://c"]


def test_what_the_helper_saw_counts_before_the_sheet_knows():
    out = group([_p("https://a", "New - not applied", ""), _p("https://b", "New - not applied", "")], "2026-12-29",
                {"https://a": {"status": "Closed - posting removed"}, "https://b": {"status": "Needs sign-in"}})
    assert [r["status"] for r in out["earlier"]["rows"]] == ["Needs sign-in"]
