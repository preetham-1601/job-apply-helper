# job-apply-helper

Fills in job applications for you on your own computer, then stops so you can review and submit.

It reads your postings from your Google Sheet job tracker (or a CSV), opens each posting in a
browser window, fills the standard fields from a profile file on your computer, uploads the
tailored resume that belongs to that posting, and presses Next through the form. A free local
model (through [Ollama](https://ollama.com)) helps with fields it doesn't recognise. When it's
done it writes the result back to the posting's row in your sheet.

**It never:**

- presses Submit (or Send, Finish, Agree, Accept, Sign, Create account, Sign in, Confirm, Pay)
- types a password, or stores one (you sign in yourself, once per site; see `login`)
- answers questions that are yours: work authorization, sponsorship, visa, gender, race,
  veteran and disability status, age or date of birth, salary, criminal history, non-compete,
  signatures, terms, privacy and consent boxes
- tries to get past a "verify you are human" check
- writes "Applied" in your sheet (you do that after you submit)

When a page has a question that's yours, it stops on that page and leaves the window open.
You answer, press Next yourself and carry on in that window.

## How it decides what to type

1. Questions that are yours (the list above) are always left alone.
2. The field's `autocomplete` attribute, then simple rules on its label, name and placeholder.
   The nearest heading tells a work-history "From" date from an education one, and
   "Work Experience 2" from "Work Experience 1".
3. Your `standard_answers` and `custom_answers` in `profile.yaml`.
4. Only then the local model, which can only pick one of your profile's keys (or "none").
   It never writes an answer of its own.

Fields a site already filled (for example from your resume) are left as they are, unless you pass `--overwrite`.

---

## Setup (once)

You need Python 3.10 or newer and Git.

### Windows

```powershell
git clone https://github.com/preetham-1601/job-apply-helper.git
cd job-apply-helper
py -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python -m playwright install chromium
copy profile.example.yaml profile.yaml
notepad profile.yaml
```

Python from [python.org](https://www.python.org/downloads/): tick "Add python.exe to PATH" in the installer.

### Mac

```bash
git clone https://github.com/preetham-1601/job-apply-helper.git
cd job-apply-helper
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium
cp profile.example.yaml profile.yaml
open -e profile.yaml
```

Each time you open a new terminal, go to the folder and activate again
(`.venv\Scripts\activate` on Windows, `source .venv/bin/activate` on Mac).

### Ollama (the free local model)

1. Install it from [ollama.com/download](https://ollama.com/download) (Windows or Mac app;
   on Mac `brew install ollama` also works). It runs in the background after install.
2. Download a small model:

   ```bash
   ollama pull llama3.2:3b
   ```

   `llama3.2:3b` is about 2 GB and runs on most laptops. With 16 GB of RAM or more,
   `qwen2.5:7b` is more accurate: pull it and set `ollama_model: qwen2.5:7b` in `profile.yaml`.

Ollama is optional: without it the tool goes on with rules only (or pass `--no-llm`).

### Your profile

Fill in `profile.yaml`: name, contact details, address, links, work history (most recent
first, dates as `YYYY-MM`, `present` for a current job) and education. It stays on your
computer; `.gitignore` keeps it, your resumes, logs, browser sessions and Google files out of git.

### Your resumes

Put your tailored resumes in one folder and set `resume_dir` in `profile.yaml` (or pass
`--resume-dir`). Each posting gets the file whose name contains every word of the company's
name and best matches the role, for example `Jane_Doe_Resume_Citi_Full_Stack_Java_Developer.pdf`.
If no file matches, or two match equally, the resume box is left for you. A sheet column named
`Resume path` with a file path on your computer overrides the matching.

### Google Sheet setup

The tool reads and updates your tracker through Google's own API with an OAuth client that
you create in your own Google account. Nothing goes through anyone else's server.

1. Open [console.cloud.google.com](https://console.cloud.google.com/) and create a project
   (any name, e.g. "job helper").
2. **APIs & Services > Library**: search "Google Sheets API" and press **Enable**.
3. **APIs & Services > OAuth consent screen** (called "Google Auth Platform" in newer consoles):
   choose **External**, fill in the app name and your email, and under **Test users** (or
   **Audience**) add your own Google address.
4. **APIs & Services > Credentials > Create credentials > OAuth client ID**: application type
   **Desktop app**. Download the JSON.
5. In this folder, make a folder named `secrets` and save the file there as
   `secrets/google-credentials.json`.
6. Put your sheet's ID or URL in `profile.yaml` under `settings.sheet`.

The first run opens a browser tab asking you to allow access to your spreadsheets. Google
warns that the app isn't verified; that's expected for your own test app (Advanced > Go to ...).
The token is saved in `secrets/google-token.json`. Delete that file to sign out.

The sheet needs a header row with at least `Company` and a link column (`Posting link`, `Link`
or `URL`). It also uses `Role`, `Status`, `Last update` and `Notes` when they're there. By
default it reads the newest tab named like a date (`2026-12-14`); pick others with `--tab`.
Rows whose status says applied, submitted, rejected, interview, offer, closed or
"Filled, waiting" are skipped (`--include-done` to include them).

What it writes back after each posting (real runs only, never on `--dry-run`):

| Column | What |
|---|---|
| Status | `Filled, waiting for your review`, `Partly filled, needs you` or `Not filled, needs you`. Only replaces an empty status, one saying "not applied", or its own earlier status. |
| Last update | Today's date |
| Notes | Adds `Helper <date>: <what happened>` at the end, replacing its own earlier note |

Prefer a file? In Google Sheets use **File > Download > Comma-separated values** and pass
`--csv that-file.csv`. Nothing is written back then.

---

## Using it

### 1. Check everything

```bash
python -m jobhelper check
```

Lists the postings it would work on, the resume it matched to each, and whether Ollama is ready.

### 2. Sign in to each site yourself, once

Most job sites need an account. Each company's Workday site is separate. Open the site's
saved browser window and sign in (or create the account) there yourself:

```bash
python -m jobhelper login "https://citi.wd5.myworkdayjobs.com/..."
```

Press Enter in the terminal when you're signed in. The session is kept in
`browser-profiles/<site>` on your computer and reused on later runs. The tool never sees your password.

Tip: "Sign in with Google" often refuses automated browsers. Use email and password on the
site, or pass `--channel chrome` to use your installed Chrome.

### 3. Try one posting without typing anything

```bash
python -m jobhelper run --only "Rocket" --dry-run
```

It opens the posting, reads the page and logs what it would fill, then stops. Nothing is typed,
uploaded or pressed, and the sheet isn't touched. The log is in `logs/<time>-dry-run/`.

### 4. Run for real

```bash
python -m jobhelper run
```

Useful options:

| Option | What it does |
|---|---|
| `--only TEXT` | only postings whose company or role contains TEXT |
| `--rows 3,5` | only those sheet rows |
| `--limit N` | at most N postings |
| `--max-tabs N` | how many postings it fills at the same time (default 3) |
| `--no-advance` | fill the first page only, don't press Next |
| `--no-llm` | rules only, no local model |
| `--overwrite` | replace values a site already filled in |
| `--no-sheet-update` | don't write back to the sheet |
| `--csv FILE` | read postings from a CSV instead of the sheet |
| `--channel chrome` | use your installed Chrome (or `msedge`) |

At the end the windows stay open. Review each application, answer what's left, submit it
yourself, then press Enter in the terminal to close the windows. Each run writes
`logs/<time>/summary.md` with what was filled and what's left for you per posting.

---

## Good to know

- **Site rules.** Some job sites' terms of service restrict automated tools (LinkedIn and
  Indeed among them). Read the terms of the sites you use; you're responsible for how you use this.
  "Apply with Indeed" or LinkedIn Easy Apply links will usually stop at their sign-in.
- **CAPTCHAs** stop it on that posting. Finish the check yourself in the open window.
- **Workday "My Experience"** pages: it presses the section's Add button when your profile has
  more jobs or schools than the form shows. Workday's own "Autofill with Resume" is never pressed.
- **Custom dropdowns** (like Workday's) are opened and the matching option is clicked. If it
  can't find a match it leaves the dropdown for you; it never presses Enter in a field.
- **Logs contain your details** (what was typed). They stay in `logs/` on your computer.
- Everything it does is in plain Python in `jobhelper/`: `matcher.py` holds the rules and the
  list of questions it always leaves for you, `filler.py` the buttons it will and won't press.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

`tests/test_browser.py` fills `tests/sample_form.html` in a real browser and checks that it
stops before the work-authorization question and never reaches Submit. It runs once
`python -m playwright install chromium` is done.

## License

MIT
