"""Which rows a background run picks up, when it checks, and when it notifies you."""
from datetime import datetime

from jobhelper import runner, tracker
from jobhelper.planner import _open_question
from jobhelper.postings import rows_to_postings

DOC = "https://docs.google.com/document/d/abc123/edit"


def _rows(*rows):
    header = ["Company", "Role", "Posting link", "Tailored resume", "Status"]
    return rows_to_postings([header, *rows], base_dir=__import__("pathlib").Path("."), include_done=True)


def test_only_undecided_rows_with_a_resume():
    got = tracker.open_rows(_rows(
        ["A", "r", "https://a.test/1", DOC, "New - not applied"],
        ["B", "r", "https://b.test/1", "", "New - not applied"],                        # no tailored resume
        ["C", "r", "https://c.test/1", DOC, "Applied"],
        ["D", "r", "https://d.test/1", DOC, "Not applied - asks 5+ years"],             # decided
        ["E", "r", "https://e.test/1", DOC, "Ready - apply yourself (bot check)"],
        ["F", "r", "https://f.test/1", DOC, "Ready - site needs an account from you"],
        ["G", "r", "https://g.test/1", DOC, "New - not applied"],
        ["G", "r", "https://g.test/1", DOC, "Applied"],                                 # applied in another row
    ))
    assert [p.company for p in got] == ["A", "F"]
    assert got[0].resume_url == DOC and tracker.doc_id(DOC) == "abc123"


def test_next_check_wraps_to_tomorrow():
    assert runner.next_check(datetime(2026, 12, 29, 9, 0)) == datetime(2026, 12, 29, 12, 40)
    assert runner.next_check(datetime(2026, 12, 31, 23, 0)) == datetime(2027, 1, 1, 8, 40)


def test_model_is_not_asked_open_questions():
    assert _open_question("textarea", "Cover note")
    assert _open_question("text", "Why do you want to work here?")
    assert not _open_question("text", "Preferred name")


def test_notifies_only_when_needed():
    from jobhelper.logbook import PostingRecord

    rec = PostingRecord(_rows(["A", "r", "https://a.test/1", DOC, ""])[0], dry_run=False)
    rec.unavailable("This posting is no longer open.")
    assert runner.why_it_needs_you(rec) is None
    rec.gone = False
    rec.stop("Reached the page with Submit.", done=True)
    assert runner.why_it_needs_you(rec).startswith("Ready to submit")


def test_a_failing_posting_stops_being_retried(tmp_path, monkeypatch):
    monkeypatch.setattr(tracker, "STATE_FILE", tmp_path / "state.json")
    for n in range(1, tracker.MAX_ATTEMPTS + 1):
        assert not tracker.tried("u")
        assert tracker.attempt("u") == n
    assert tracker.tried("u") and not tracker.closed("u")
    tracker.remember("v", "Closed - posting removed")
    assert tracker.tried("v") and tracker.closed("v")
    assert not tracker.is_open("Closed - posting removed")
