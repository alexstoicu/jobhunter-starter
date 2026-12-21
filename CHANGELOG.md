# What's new

## Version 2 (December 2026)

Version 2 adds what was missing after comparing this project with other open-source job-search tools
(career-ops, AIHawk, ApplyPilot and others). The rules stay the same: your facts only, nothing sent without you,
plain code wherever no judgment is needed.

**Applying**
- Forms on **Greenhouse** and **Ashby** are now filled too, like Workday and Lever: everything from your answer bank,
  stopping before Submit for your OK. Greenhouse questions and answer choices are read from its public job-board
  data, not guessed from the page.
- **Cover letters** on request: written from your claim bank only, each paragraph citing its claims, numbers
  checked by code, saved as Word and PDF, and attached on Greenhouse and Ashby forms.

**After you apply**
- **Inbox reader** (optional): records confirmations, rejections and interview requests on each job, opens
  "confirm your email" links from application sites, and reads security codes while a form waits for one.
  Read-only: it never sends, replies or deletes.
- **Follow-up tab:** applications due a nudge at 7 and 14 days, with a draft to copy.
- **Contacts:** LinkedIn and Google search links for the recruiter or hiring manager, and a short connection note.
  Nothing is sent; LinkedIn is never automated.
- **Interview kit, debrief and offer helper** on request: company research, likely questions with answer outlines,
  stories from your claims, questions to ask; a debrief from your notes with a thank-you draft; an offer compared
  with local wage data, with a counter figure and contract questions (not legal advice).

**Finding and sorting jobs**
- **Find more employers:** `python -m jobhunter.discover "Company"` finds an employer's job feed from its name or
  careers page.
- **Sales roles are skipped by a free title rule** before the AI sees them (`scout.title_exclude_always`), because
  they were most of what the AI dropped. Edit the list if you want such roles.
- **Optional keyword check** before the AI screener, set per track (`prefilter_min`, off by default).
- **Bring back** now works on jobs the AI dropped, too.

**Checking and learning**
- **Number check:** a resume line can't show a number its claims don't contain.
- **Insights tab:** results by fit score, site and track; why jobs were dropped; the skills most often missing.

**Other**
- The interview kit can search the web when your AI is Claude Code (`ai.run(..., research=True)`); other AIs use the
  posting only.
- The dashboard still runs only on your PC. Putting it online is left to you, on purpose: see the README.

**Upgrading from version 1:** pull the changes and run the tests. Your tracker gets its new column and tables by
itself on the next run. Copy the new `prefilter_min` line into your `private/tracks.yaml` if you want the keyword
check, and run `python -m jobhunter.inbox setup` if you want the inbox reader. Nothing else changes in `private/`.

## Version 1 (December 2026)

First public version: nightly scouting from employer job feeds, AI screening, tailored resumes from your own facts,
a local review dashboard, Workday and Lever form filling, and support for any AI (Claude Code, Codex, OpenAI-style
APIs, other programs).
