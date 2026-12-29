# job-apply-helper

Fills in job applications on your own computer, then **stops so you can review and submit**.

It reads your job links from a Google Sheet or a CSV file, opens each one in a browser window,
fills the form from your profile, attaches the matching resume and leaves the window waiting for you.

It never presses Submit, never types a password, never gets past a "verify you are human" check, and
leaves demographic questions, signatures and consent boxes to you.

## How it works

```mermaid
flowchart TD
    subgraph you["Your files (stay on your computer)"]
        list["Job list<br/>Google Sheet or postings.csv"]
        prof["profile.yaml<br/>your details and saved answers"]
        res["resumes/<br/>or resume_facts.yaml"]
    end

    list --> pick["1. Pick the open jobs<br/>tracker.py"]
    pick --> resume["2. Find or build a resume<br/>postings.py, tailor.py"]
    res --> resume
    resume --> open["3. Open the job in a hidden window<br/>runner.py, filler.py"]
    open --> read["4. Read the form<br/>extract.js"]
    read --> plan["5. Decide each field<br/>planner.py"]
    prof --> plan
    plan --> fill["6. Fill and press Next<br/>filler.py"]
    fill -->|more pages| read
    fill -->|question for you, sign-in,<br/>or ready to submit| stop["7. Stop and notify you<br/>window stays open"]
    stop --> you2(["You review and submit"])
    stop --> log["8. Record the result<br/>logs/, sheet, desktop card"]
```

In step 5, each field is decided by the first of these that applies:

```mermaid
flowchart LR
    f[Form field] --> a{Saved answer?}
    a -->|yes| use[Fill it]
    a -->|no| b{Yours to answer?}
    b -->|yes| leave[Leave it for you]
    b -->|no| c{Rules or your<br/>custom answers?}
    c -->|yes| use
    c -->|no| d{Local AI model finds<br/>a matching profile entry?}
    d -->|yes| use
    d -->|no| leave
```

The local model only chooses *which* entry from your profile fits a field. It never writes an answer.

### What's in the folder

| File | What it does |
|---|---|
| `apply.sh`, `setup.sh` | the commands you run |
| `jobhelper/__main__.py` | command line |
| `jobhelper/tracker.py`, `sheets.py`, `postings.py` | read the job list, write results back |
| `jobhelper/runner.py`, `background.py`, `schedule.py` | run in the background and on a timetable |
| `jobhelper/filler.py`, `extract.js`, `mac.py` | drive the browser |
| `jobhelper/planner.py`, `matcher.py`, `saved.py`, `llm.py` | decide what goes in each field |
| `jobhelper/profile.py`, `tailor.py`, `logbook.py` | your details, resumes, logs |
| `jobhelper/summary.py`, `widget.py`, `widget/` | the desktop card (Mac) |
| `tests/` | tests against practice forms |

## Setup

You need a Mac, Google Chrome, Python 3.10 or newer and Git. For the desktop card you also need
Apple's command line tools (`xcode-select --install`). Install [Ollama](https://ollama.com/download)
too: it's a free AI model that runs on your Mac and helps with unusual form fields.

```bash
git clone https://github.com/preetham-1601/job-apply-helper.git
cd job-apply-helper
./setup.sh
```

Then:

1. **Your details:** edit `profile.yaml`. Every setting is explained inside it.
2. **Your jobs:** put them in `postings.csv`, one per line (`Company,Role,Posting link,Status`),
   as in `postings.example.csv`, or connect a Google Sheet (below).
3. **Your resumes:** put PDFs in `resumes/`, with the company and role in the file name, such as
   `Jane_Doe_Resume_Example_Co_Software_Engineer.pdf`.

## Run it

```bash
./apply.sh
```

It works in hidden windows and sends a notification when one needs you. Without Ollama, use
`./apply.sh --no-llm`.

| Command | What it does |
|---|---|
| `./apply.sh show` | bring the waiting windows forward, to review and submit |
| `./apply.sh status` | what has been done |
| `./apply.sh stop` | stop and close the windows (submit your drafts first) |
| `./apply.sh schedule` | check the job list at 8:40, 12:40, 16:40 and 20:40 (`unschedule` to undo) |
| `./apply.sh widget` | a desktop card with drafts to review and what's left |

After you submit, change that row's status to `Applied` so it isn't opened again.

Most sites need an account. Sign in yourself once per site; the session is kept on your computer:

```bash
.venv/bin/python -m jobhelper login "https://jobs.example.com/..." --channel chrome
```

To see what it would fill without typing anything:

```bash
.venv/bin/python -m jobhelper run --dry-run
```

The schedule needs the folder to be outside Downloads, Documents and Desktop, and the Mac to be on.

## Connect a Google Sheet (optional)

Your sheet needs a header row with `Company` and `Posting link`; `Role`, `Status`, `Last update` and
`Notes` are used if present. Tabs named like a date (`2026-12-14`) are read newest first.

1. At [console.cloud.google.com](https://console.cloud.google.com/), create a project.
2. Enable the **Google Sheets API** and the **Google Drive API**.
3. On the OAuth consent screen choose **External**, add your email, then press **Publish app**.
4. Create credentials → **OAuth client ID** → **Desktop app**, and download the JSON.
5. Put your sheet's link in `profile.yaml` under `settings.sheet`, then run:

```bash
./apply.sh connect
```

It picks the downloaded file up from Downloads and opens your browser to ask permission. The sign-in
is saved in `secrets/`. You're using your own Google project, so nothing goes through anyone else.

## Resumes built for you (optional)

Copy `resume_facts.example.yaml` to `resume_facts.yaml` and fill in your resume text. A job with no
matching resume then gets one in `resumes/tailored/`: your best-fitting summary, with the skills the
job asks for listed first. Check it before you submit.

If the `claude` command is installed and signed in, Claude also re-words that summary. This sends the
summary, job title and keywords to Anthropic. Set `resume_writer: off` under `settings` to stop it.

## Good to know

- Some sites' terms restrict automated tools (LinkedIn and Indeed among them). You're responsible
  for how you use this.
- Logs contain what was typed. They stay in `logs/` on your computer.
- `.gitignore` keeps your profile, job list, resumes, logs, browser sessions and Google files out of Git.
- Windows and Linux: the background commands above are Mac only. `python -m jobhelper run` is written
  to work elsewhere but hasn't been tested there.

## Tests

```bash
.venv/bin/pip install -r requirements-dev.txt
```

```bash
.venv/bin/pytest
```

## License

MIT
