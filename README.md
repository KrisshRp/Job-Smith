# Job-Smith

A local, single-user job-search dashboard. It collects open jobs from several sources, drops stale and off-target ones, scores the rest against your profile without using AI, and lets you swipe through them. For the jobs you like it can write a cover letter and email, build a tailored CV in your own Google Drive, and track replies from Gmail. **You always apply and send yourself.**

![Job-Smith demo: Home, Swipe, Jobs and Applications](docs/demo.gif)

*All screenshots use an invented demo profile and invented companies.*

```
sources -> dedupe -> gate (title / place / years / age) -> score (no AI) -> swipe -> letter, email, CV -> reply tracking
```

## Screens

| Home | Swipe |
|---|---|
| ![Home](docs/home.png) | ![Swipe](docs/swipe.png) |

| Jobs | Applications |
|---|---|
| ![Jobs](docs/jobs.png) | ![Applications](docs/apps.png) |

## What it does

- **Sources:** Indeed, Naukri, LinkedIn, Glassdoor (via `python-jobspy`), Remotive, RemoteOK, Greenhouse / Lever / Ashby company boards, and job-alert emails (Naukri, Indeed, Wellfound, Foundit). Boards are switched on and off on the **Search setup** page.
- **Freshness:** postings older than 30 days are dropped; 8 to 30 days are shown apart as "may be dead".
- **Gate:** title, location and years of experience. Jobs that ask for more years than you have go to a visible "danger zone" instead of disappearing.
- **Scoring:** deterministic, 0-100, with a plain-language reason. No AI calls and no network. It learns from your swipes.
- **Writing:** cover letters, emails and CV tailoring through an AI command-line tool you already have (`agy`, `codex` or `claude`). Only facts from your profile are allowed; check every claim before you send it.
- **CVs:** copies of your base CV Google Doc, per domain and per job. The base Doc is never edited.
- **Phone access (optional):** through Tailscale, protected by a PIN.

## Quick start (Windows)

You need Python 3.12 or newer.

```powershell
git clone https://github.com/KrisshRp/Job-Smith.git
```

```powershell
cd Job-Smith
```

```powershell
Copy-Item -Recurse profiles\_template profiles\me
```

```powershell
.\run.bat
```

The first run creates `.venv`, installs the packages and opens `http://127.0.0.1:8765`. Then:

1. **Profile:** choose your folder in the sidebar, then fill the fields, or upload your CV (PDF or Word; the upload needs one of the AI tools).
2. **Search setup:** set job titles, locations and boards.
3. **Home:** click **Fetch jobs**, then swipe.

On macOS or Linux, create a virtual environment, install `requirements.txt` and run `python scripts/server.py`. This path has not been tested.

## Configuration

`run.bat` creates `.env` from `.env.example` on first run. `.env` is git-ignored.

| Key | Meaning |
|---|---|
| `APP_NAME`, `APP_TAGLINE`, `APP_AUTHOR`, `APP_VERSION` | Names shown in the UI |
| `HOST`, `PORT` | Local server address. Keep `127.0.0.1` |
| `ALLOWED_HOSTS`, `KEEP_AWAKE` | Phone access through Tailscale |
| `PROFILES_DIR`, `DEFAULT_PROFILE` | Where profiles live and which one opens first |
| `AI_PROVIDERS`, `AGY_BIN`, `CODEX_BIN`, `CLAUDE_BIN`, `AI_TIMEOUT_SECONDS` | AI tools used for writing, in order |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | Your Google OAuth client |

## Google Docs and Gmail (optional)

1. In Google Cloud Console, create a project and enable the **Google Docs**, **Google Drive** and **Gmail** APIs.
2. Set up the OAuth consent screen and add yourself as a test user. In "Testing" status Google may expire the sign-in after about 7 days.
3. Create an **OAuth client ID** of type **Desktop app**. Put its ID and secret in `.env`, or save the downloaded file as `profiles/<you>/google_credentials.json`.
4. In the app open **Settings**, click **Connect with Google**, then paste your Drive folder link and base CV Doc link.

Scopes requested: Google Docs, Google Drive (full, because the base CV already exists) and Gmail **read-only**.

Domain CVs also need `profiles/<you>/cv_domains.json`: a `template` block with the exact current text of your base CV (headline, summary, skill lines, project headings) and a `domains` block with the replacement text for each domain.

## Your data

Everything about you stays in `profiles/<you>/`: profile, SQLite database, Google token. All folders there except `_template` are git-ignored. **Never commit them.**

When you use the writing features, your profile facts and the posting text are sent to the AI tool you configured. Posting text is untrusted; the app tells the model not to follow instructions in it and checks the output, which lowers the risk of prompt injection but does not remove it.

## Known issues

Tracked in [GitHub Issues](https://github.com/KrisshRp/Job-Smith/issues).

**Bugs**

- `scripts/jobs.py` has a syntax error (line 72), so **none of the command-line commands run**. The web UI is not affected.
- The Applications banner gets its grammar backwards: "2 reply needs" and "1 replys need".
- A company name can be read as a skill: a posting from a company called "Juniper" reports "Network Engineering" as a requirement.

**Limits**

- Made for job seekers in India: the Indeed and LinkedIn search country is fixed, and remote roles are filtered for India.
- LinkedIn limits requests, and only a limited number of its descriptions are read per run. Jobs without a description cannot be scored.
- Years of experience are read from the posting text; unusual wording can be misread.
- Reply tracking recognises English phrases and can pair a mail with the wrong job when two companies share a distinctive word.
- Command-line scripts and live Google calls are not covered by the tests.
- Scraping job sites may break their terms. Use it for personal, low-volume searching.

## Tests

```powershell
.venv\Scripts\python -m unittest discover -s tests -v
```

## Layout

```
core/         database, rules, sources, scoring, generation, mail (no web code)
scripts/      server.py (local web UI), jobs.py (command line), gdocs.py, gmail.py
ui/static/    plain HTML, CSS and JavaScript
prompts/      text the AI tools receive; edit tone.md to change the writing voice
profiles/     _template only; your own folder stays on your machine
tests/        unit tests
```

## License

[MIT](LICENSE)
