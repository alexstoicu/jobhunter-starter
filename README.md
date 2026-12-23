# jobhunter-starter

A job search assistant that runs on your own Windows PC. Every night it reads the job feeds of the employers you choose, drops what doesn't fit, scores the rest with the AI of your choice, and writes a tailored resume for the best ones. You review everything on a local dashboard. Nothing is sent without your approval.

It works with **Codex, Claude Code, or any other AI** (see [Choose your AI](#choose-your-ai)).

**New here?** Read [what this is, and what it isn't](docs/OVERVIEW.md). Or open this folder in your AI assistant and ask: *"What does this do?"*

Two rules are built in:

- **Resumes contain only your facts.** Every line cites an entry in your claim bank. A second AI pass checks each line and removes what overstates.
- **Forms get only your answers.** A required question your answer bank doesn't cover stops the form and waits for you.

## What you need

- Windows 10 or 11, Python 3.11 or newer, Git
- An AI: [Codex](https://developers.openai.com/codex), [Claude Code](https://claude.com/claude-code), an API key, or a local model. The nightly run uses part of your plan or credit.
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

**The easy way to fill them:** open your AI assistant in this folder (`codex`, `claude` or another) and say *"Set me up"*. It asks you questions, reads your resume if you give it one, and writes the files with you. Check every line it writes: your applications are built from them.

Then run `.venv\Scripts\python -m jobhunter.setup` again. It lists anything still missing, and nothing else runs until the example person is gone.

## Choose your AI

Everything that needs an AI goes through one setting, `provider`, in the `ai` section of `config.yaml`:

| `provider` | Use it for | What to set |
| --- | --- | --- |
| `auto` (default) | Claude Code or Codex, whichever is installed | Nothing. If you have both, it picks Claude Code |
| `codex` | Codex CLI with your ChatGPT plan or API key | Run `codex` once and sign in |
| `claude` | Claude Code with your Claude plan | Run `claude` once and sign in |
| `api` | Any service with an OpenAI-style API: OpenAI, OpenRouter, Ollama, LM Studio and others | `api.base_url`, two model names under `models.api`, and a key if the service needs one |
| `command` | Any other AI program that reads a prompt and prints an answer | `command.run` |

Then test it:

```
.venv\Scripts\python -m jobhunter.ai
```

**API keys never go in a file.** Put yours in the environment variable named by `key_variable`, or store it in Windows Credential Manager:

```
.venv\Scripts\python -m keyring set jobhunter-starter-ai api
```

**Local models** keep everything on your PC, but need to be good at following instructions and at JSON. For example, with Ollama: `provider: api`, `base_url: http://localhost:11434/v1`, and the name of a model you downloaded.

Something else? Add one function to `jobhunter/ai.py`.

This project was built and used with Claude Code. Every other choice uses the same prompts and checks, but has had far less use, so look closely at the first results.

## First run

```
.venv\Scripts\python -m jobhunter.scout     # read the job feeds (the first time is the slowest)
.venv\Scripts\python -m jobhunter.screen    # score the matches with your AI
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

Forms on Workday, Lever, Greenhouse and Ashby are filled for you. For other sites, open the job page, apply with the prepared PDF, and tap **I applied myself**. It never tries to get past a CAPTCHA.

More on the dashboard:

- **Follow-up tab:** applications due a nudge (7 and 14 days after you apply, if the employer hasn't answered), each with a draft you can copy, and the job email the inbox reader found. Tap **I sent it** after you follow up.
- **Insights tab:** results by fit score, application site and track; why jobs were dropped; the skills most often missing in jobs you otherwise fit.
- **On each prepared job:** **Cover letter** (from your claims only, saved as Word and PDF, attached on Greenhouse and Ashby forms) and **Contacts** (LinkedIn and Google searches for the recruiter or hiring manager, plus a short connection note).
- **On each submitted job:** **Interview kit** (company research, likely questions with answer outlines, stories from your claims, questions to ask), **Debrief** (paste your notes after the interview: gaps to close and a thank-you draft) and **Offer helper** (the offer against local wage data and your floor, a counter figure, a negotiation script and contract questions; not legal advice).

The AI writes these only when you tap the button; they are made on the next run.

## How Job Hunter reaches you

**The dashboard is where Job Hunter talks to you.** Applications to approve, questions it can't answer from your answer bank, and forms ready to submit all wait there. Nothing moves until you answer, so look at it often.

**Email notes (optional, recommended):** after each nightly run, if something new needs you, Job Hunter leaves one short note in a folder called **Job Hunter** in your own mailbox. It never sends a note when nothing is new. The note is placed straight into that folder over the inbox connection: it isn't sent through a mail server, nobody else gets it, and it doesn't land in your main inbox. Plain code writes it, with no AI call.

1. Make an app password (step 1 under Inbox below).
2. `.venv\Scripts\python -m jobhunter.notify setup`. It creates the folder and leaves a welcome note there.
3. Optional: turn on notifications for that folder in your mail app (Gmail app: Settings > your account > Manage labels > Job Hunter > Label notifications).

Preview the next note without delivering it: `.venv\Scripts\python -m jobhunter.notify --test`.

## Inbox (optional)

The inbox reader looks at job email once a night: confirmations, rejections and interview requests go on the job's record, "confirm your email" links from application sites are opened in the Submitter's browser, and security codes are read while a form waits for one. It only reads. It never sends, replies, deletes or marks anything as read.

1. Gmail: Google Account > Security > 2-Step Verification > **App passwords**. Make one called JobHunter. (Other mail services: set `inbox.imap_host` in `config.yaml` and make an app password there.)
2. `.venv\Scripts\python -m jobhunter.inbox setup` and paste it. It's kept in Windows Credential Manager, never in a file.

## Find more employers

```
.venv\Scripts\python -m jobhunter.discover "Company A" "Company B"
.venv\Scripts\python -m jobhunter.discover "Company C" --url https://companyc.com/careers
```

It checks the public job boards (Greenhouse, Lever, Ashby, SmartRecruiters) and the careers page for links to them and to Workday, and shows what it found. Add `--write` to put them on your watchlist.

## The dashboard stays on your PC

The dashboard is a page on your own computer (`http://127.0.0.1:8792`). Nobody else can open it, and nothing about your search is put online.

Putting it online, so you can check it from your phone, is possible, and it's **your choice**. It isn't built in, on purpose: the dashboard holds your resumes, your answers and where you applied, and how to publish that safely (a password, encryption, a private network or tunnel, a hosting service) is a decision about your own data that a starter project shouldn't make for you. If you want it, ask your AI assistant to walk you through the options and their risks, and pick the one you're comfortable with.

## Accounts

Workday employers each need their own account. The Submitter creates one with your email and a random password, saved in Windows Credential Manager under `jobhunter-starter-site`. If you already had an account with an employer, reset its password on their site, then save the new one here:

```
.venv\Scripts\python -m keyring set jobhunter-starter-site HOST
```

`HOST` is the site's address, for example `company.wd1.myworkdayjobs.com`.

## Your data

- `private/` (your details, resumes, browser profile) and `data/` (job database, logs, dashboard) are git-ignored. Never commit them, especially in a public fork.
- The dashboard listens on this PC only (`127.0.0.1`). See [The dashboard stays on your PC](#the-dashboard-stays-on-your-pc).
- If you set up the inbox reader, it reads your job email over IMAP with an app password kept in Windows Credential Manager. Email text is not sent to the AI.
- The interview kit lets the AI search the web for the employer (with Claude Code; other AIs use the posting only).
- Your work history and the job postings go to the AI you chose for scoring and resumes, and your form answers go to it when a form is filled. Check that provider's data policy. Your address goes to OpenStreetMap's geocoder for commute times, and its coordinates to the OSRM route service.

## Use it fairly

Some job sites restrict automated use in their terms: check them, and keep the volume low. The limits in `config.yaml` are there for that reason. You are responsible for every application sent in your name.

## Make it your own

Change anything you like, or build something new from it. You don't need to ask. [The overview](docs/OVERVIEW.md#make-it-your-own) lists good places to start, and your AI assistant can do much of the work.

## Layout

| Path | What |
| --- | --- |
| `jobhunter/` | The pipeline: one module per step, run in order by `nightly.py` |
| `jobhunter/ai.py` | The one place that talks to an AI |
| `jobhunter/forms.py` | Greenhouse and Ashby form filling (`lever.py`, `workday.py` for those sites) |
| `jobhunter/inbox.py` | Reads job email (optional) |
| `jobhunter/notify.py` | Leaves a note in your mailbox's Job Hunter folder when something needs you (optional) |
| `jobhunter/outreach.py` | Follow-ups and contact search links |
| `jobhunter/extras.py` | Cover letters, interview kit, debrief, offer helper |
| `jobhunter/insights.py` | The Insights tab |
| `jobhunter/discover.py` | Finds an employer's job feed |
| `jobhunter/prefilter.py` | Optional keyword check before the AI screener |
| `CHANGELOG.md` | What changed in each version |
| `AGENTS.md` | Instructions for AI assistants (`CLAUDE.md` points to it) |
| `docs/OVERVIEW.md` | What this is, what it isn't, limits and lessons |
| `docs/index.html` | The dashboard page |
| `config.yaml` | Your AI, caps and the submit setting |
| `templates/` | The example files `setup` copies |
| `scripts/install.ps1` | Scheduled tasks and desktop icon |
| `tests/` | `.venv\Scripts\python -W ignore -m unittest discover tests` |

Logs are in `data/logs/`. `data/history.csv` has one row for every job ever seen.

## License

MIT. No warranty.
