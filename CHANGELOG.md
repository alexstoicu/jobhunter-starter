# What's new

## Version 2.1 (December 2026): no more silent mistakes, and Job Hunter can reach you

Version 2.1 fixes the ways a form could end up with a wrong or missing answer without anything telling you.
Each fix came from a real application. A field that can't be filled correctly now stops the run and shows up
on the dashboard as a question for you. Nothing is guessed, and nothing is sent without your OK, as before.

**New: how Job Hunter reaches you**
- **The dashboard is where Job Hunter talks to you,** and setup now says so: applications, questions and forms
  wait there for you.
- **Email notes (optional):** after a nightly run, if something new needs you (a question, a form ready to
  submit, applications to approve, an employer's email, a step that failed), one short note goes into a
  **Job Hunter** folder in your own mailbox. At most one a night, and none when nothing is new. It's placed straight
  into that folder: it isn't sent through a mail server and it doesn't land in your main inbox. Set it up with
  `python -m jobhunter.notify setup` (it uses the inbox reader's app password). Your mail app can notify you for
  that folder if you want.
- **Answers you haven't given are always asked:** if a Workday form already shows an answer (saved in your
  employer account or a draft) to a question your answer bank doesn't cover, Job Hunter asks you instead of
  keeping it. The dashboard shows the answer the form had, so keeping it is one click, and your reply goes into
  your answer bank.

**Fixed: wrong answers that went through unnoticed**
- **Degrees (Workday):** the first option containing "Master" or "Bachelor" was picked, so a B.S. or M.Sc. could
  become "Bachelor of Arts" or "Master of Arts". The option now has to match your degree's level and field
  (Science, Arts, or a named one such as an MBA). If none does, you're asked. Degrees already on a saved draft
  are checked and corrected.
- **Answers already on the form (Workday):** answers saved in your employer account or on a draft from an earlier
  run were trusted as they were. They're now checked against your answer bank and corrected; if the bank
  doesn't cover them, you're asked (see above).
- **Interrupted applications (Workday):** a run that stopped partway left a half-entered work history, and later
  runs kept it. Every job and school is now rewritten from your claim bank, and missing ones are added.
- **Search lists:** Workday's "How did you hear about us?" kind of question was never answered, because its
  choices are hidden until you type. On Ashby, the first suggestion was clicked whatever it said (for example
  the wrong city). Now the filler searches, tries the fallback wordings from your answer bank, and picks only
  a suggestion that matches. State codes work too: "Columbus, OH" finds "Columbus, Ohio, United States".
- **Tick boxes:** a list of tick boxes could untick a box that was already ticked, and a box hidden under
  Workday's floating Save bar could fail to tick. A date the filler couldn't read became today's date; it now
  stops instead.

**Fixed: problems that were never reported**
- **Every field is read back** after filling. If the form doesn't show what was entered, you're asked.
- **Review page check (Workday):** before an application is marked ready, the Review page is compared with your
  records: name, email, phone, resume, every job title, schools and degrees. Any mismatch goes to you.
- **No resume:** if a Greenhouse, Ashby, Lever or Workday form had no upload box where expected, or the upload
  didn't show, the application continued without a resume. It now stops.
- **Pages that keep coming back:** if Save and Continue returns the same page three times without an error, the
  run stops instead of using up its attempts.
- **Sign-in:** a page still loading after a good sign-in could be taken for the sign-in form, and the filler
  tried to create a second account. It now waits for the page to settle.
- **False "submitted":** a message like "resume successfully uploaded" could count as a submission
  confirmation. Only a real confirmation counts now, with no errors on the page.
- **Nightly run:** a step that failed because a library was missing was logged as "not built yet" and
  counted as fine. It now counts as a failure.

**Also fixed:** the README gave the dashboard address as `127.0.0.1:8791`; it's `127.0.0.1:8792`.

**Tests:** `tests/test_checks.py` covers each of these cases and `tests/test_notify.py` the email notes. The checks
live in `jobhunter/checks.py`, which needs no browser, so the tests run in a second.

**Upgrading from version 2:** pull the changes and run the tests. Nothing changes in `private/`. For email notes,
run `python -m jobhunter.notify setup`. If you use
search-list questions such as "How did you hear about us?", you can give fallbacks in your answer bank,
separated by `|`, for example `LinkedIn | Online Job Posting | Job Board`. Applications already marked
ready were filled by the old code: run them again with `python -m jobhunter.submit --job ID --review-only` so they
get the new checks (`--review-only` never clicks Submit, even with `auto_submit` on).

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
