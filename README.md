# jobhunter-starter

A job search assistant that runs on your own Windows PC. Every night it reads the job feeds of the employers you choose, drops what doesn't fit, scores the rest with Claude, and writes a tailored resume for the best ones. You review everything on a local dashboard. Nothing is sent without your approval.

Two rules are built in:

- **Resumes contain only your facts.** Every line cites an entry in your claim bank. A second AI pass checks each line and removes what overstates.
- **Forms get only your answers.** A required question your answer bank doesn't cover stops the form and waits for you.

## What you need

- Windows 10 or 11, Python 3.11 or newer, Git
- [Claude Code](https://claude.com/claude-code), signed in with a paid Claude plan. The nightly run uses part of that plan's limits.
- Microsoft Word, for the PDF resumes
- A US job search: locations, commute and wage data are US-only

## Setup

```
git clone https://github.com/alexstoicu/jobhunter-starter.git
cd jobhunter-starter
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m playwright install chromium
.venv\Scripts\python -m jobhunter.setup
```

The last command creates five files in `private/`, filled with a made-up person:

| File | What goes in it |
| --- | --- |
| `claims.yaml` | Your full work history as numbered facts |
| `answer_bank.yaml` | Your answers to application-form questions |
| `profile.yaml` | Home address, commute limit, salary floor, your area |
| `tracks.yaml` | The kinds of jobs you want, and what to skip |
| `watchlist.yaml` | The employers to follow |

**The easy way to fill them:** run `claude` in this folder and say *"Set me up"*. It asks you questions, reads your resume if you give it one, and writes the files with you. Check every line it writes: your applications are built from them.

Then run `.venv\Scripts\python -m jobhunter.setup` again. It lists anything still missing, and nothing else runs until the example person is gone.

## First run

```
.venv\Scripts\python -m jobhunter.scout     # read the job feeds (the first time is the slowest)
.venv\Scripts\python -m jobhunter.screen    # score the matches with Claude
.venv\Scripts\python -m jobhunter.tailor    # write the first resumes
.venv\Scripts\python -m jobhunter.publish   # build the dashboard data
.venv\Scripts\python -m jobhunter.local     # open the dashboard
```

When you like the results, schedule it and get a desktop icon:

```
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
```

It then runs at 1:00 AM, with a second pass at 3:30 AM for your latest decisions. You need to stay signed in to Windows (locked or asleep is fine). Add `-Remove` to undo it.

## Daily use

1. **Prepare application** on a job you like, or wait for the nightly picks.
2. **Approve** or **Reject** each prepared resume.
3. Overnight, the form is filled up to its last page. Check the screenshot, then tap **Submit application**.
4. The next run sends it.

Forms on Workday and Lever are filled for you. For other sites, open the job page, apply with the prepared PDF, and tap **I applied myself**. It never tries to get past a CAPTCHA.

## Accounts

Workday employers each need their own account. The Submitter creates one with your email and a random password, saved in Windows Credential Manager under `jobhunter-starter-site`. If you already had an account with an employer, reset its password on their site, then save the new one here:

```
.venv\Scripts\python -m keyring set jobhunter-starter-site HOST
```

`HOST` is the site's address, for example `company.wd1.myworkdayjobs.com`.

## Your data

- `private/` (your details, resumes, browser profile) and `data/` (job database, logs, dashboard) are git-ignored. Never commit them, especially in a public fork.
- The dashboard listens on this PC only (`127.0.0.1`).
- Your work history and the job postings go to Claude for scoring and resumes, and your form answers go to Claude when a form is filled. Your address goes to OpenStreetMap's geocoder for commute times, and its coordinates to the OSRM route service.

## Use it fairly

Some job sites restrict automated use in their terms: check them, and keep the volume low. The limits in `config.yaml` are there for that reason. You are responsible for every application sent in your name.

## Layout

| Path | What |
| --- | --- |
| `jobhunter/` | The pipeline: one module per step, run in order by `nightly.py` |
| `docs/index.html` | The dashboard page |
| `config.yaml` | Models, caps and the submit setting |
| `templates/` | The example files `setup` copies |
| `scripts/install.ps1` | Scheduled tasks and desktop icon |
| `tests/` | `.venv\Scripts\python -W ignore -m unittest discover tests` |

Logs are in `data/logs/`. `data/history.csv` has one row for every job ever seen.

## License

MIT. No warranty.
