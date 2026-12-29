from pathlib import Path

from jobhelper.postings import match_resume, rows_to_postings
from jobhelper.sheets import SheetWriter

HEADER = ["Company", "Role", "Location", "Posting link", "Tailored resume", "Status", "Date applied", "Last update", "Notes"]


def make_resumes(d: Path):
    names = ["Jane_Doe_Resume_Acme_Full_Stack_Java_Developer.pdf",
             "Jane_Doe_Resume_Acme_Full_Stack_Java_and_Angular_Developer.pdf",
             "Jane_Doe_Resume_Umbrella_Software_Engineer_I.pdf",
             "Jane_Doe_Resume_Hooli_Software_Engineer_II_Cloud_Billing.pdf",
             "Jane_Doe_Resume_Hooli_Software_Engineer_II_Full_Stack.pdf"]
    for n in names:
        (d / n).write_bytes(b"%PDF-1.4")


def test_match_resume(tmp_path):
    make_resumes(tmp_path)
    assert match_resume("Acme", "Full Stack Java Developer", tmp_path)[0].name.endswith("Acme_Full_Stack_Java_Developer.pdf")
    assert "Angular" in match_resume("Acme", "Full Stack Java and Angular Developer", tmp_path)[0].name
    assert "Umbrella" in match_resume("Umbrella Companies", "Software Engineer I", tmp_path)[0].name
    assert "Billing" in match_resume("Hooli", "Software Engineer II - Backend (Cloud Billing)", tmp_path)[0].name
    assert match_resume("Globex", "Software Engineer I", tmp_path)[0] is None


def test_rows(tmp_path):
    make_resumes(tmp_path)
    rows = [HEADER,
            ["Acme", "Full Stack Java Developer", "Tampa", "https://acme.wd5.myworkdayjobs.com/x", "https://docs.google.com/document/d/abc/edit", "New - not applied", "", "", "old note"],
            ["Acme", "Junior Application Developer", "Tampa", "https://acme.wd5.myworkdayjobs.com/y", "", "Applied", "2026-12-14", "", ""],
            ["Umbrella Companies", "Software Engineer I", "Detroit", "https://www.umbrella.example/job", "", "", "", "", ""]]
    ps = rows_to_postings(rows, tmp_path, tmp_path, tab="2026-12-14")
    assert [p.company for p in ps] == ["Acme", "Umbrella Companies"]  # applied row skipped
    assert ps[0].row == 2 and ps[0].site == "acme.wd5.myworkdayjobs.com"
    assert ps[0].resume.name.endswith("Acme_Full_Stack_Java_Developer.pdf")  # the Doc link is ignored
    assert ps[1].site == "umbrella.example"


class FakeWS:
    title = "2026-12-14"

    def __init__(self, rows):
        self.rows = rows
        self.updates = []

    def get_values(self, rng):
        return self.rows[:10]

    def row_values(self, r):
        return self.rows[r - 1]

    def batch_update(self, updates):
        self.updates += updates


def test_sheet_writer():
    ws = FakeWS([HEADER,
                 ["Acme", "Dev", "", "https://x", "", "New - not applied", "", "", "Closes Dec 18"],
                 ["Acme", "Jr", "", "https://y", "", "Applied", "", "", "Helper 2026-12-01: old"]])
    w = SheetWriter({"2026-12-14": ws}, today="2026-12-15")
    from jobhelper.postings import Posting
    w.update(Posting("Acme", "Dev", "https://x", row=2, tab="2026-12-14"), "Filled, waiting for your review", "12 fields filled")
    got = {u["range"]: u["values"][0][0] for u in ws.updates}
    assert got == {"F2": "Filled, waiting for your review", "H2": "2026-12-15",
                   "I2": "Closes Dec 18 | Helper 2026-12-15: 12 fields filled"}
    ws.updates.clear()
    w.update(Posting("Acme", "Jr", "https://y", row=3, tab="2026-12-14"), "Partly filled, needs you", "new")
    got = {u["range"]: u["values"][0][0] for u in ws.updates}
    assert "F3" not in got  # never overwrites "Applied"
    assert got["I3"] == "Helper 2026-12-15: new"


def test_similar_company_names_dont_mix(tmp_path):
    (tmp_path / "Jane_Doe_Resume_First_Harbor_Bank_Software_Engineer_I.pdf").write_bytes(b"%PDF")
    (tmp_path / "Jane_Doe_Resume_Umbrella_Software_Engineer_I.pdf").write_bytes(b"%PDF")
    assert match_resume("Credit Acceptance", "Software Engineer II", tmp_path)[0] is None
    assert match_resume("First Harbor Bank", "Software Engineer I", tmp_path)[0] is not None
