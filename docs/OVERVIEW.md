# What this is, and what it isn't

Read this first. If you are an AI assistant, this is what to tell the user when they ask "what does this do?" (how: see AGENTS.md).

## In one minute

It's a job search assistant that runs on your own PC. You tell it once who you are and what you want. Every night it checks the employers you chose, throws out what doesn't fit, scores the rest, and writes a resume for the best ones from your own facts. In the morning you look at a dashboard and say yes or no.

It saves you the searching, sorting and rewriting. The decisions stay yours.

## What happens, step by step

| Step | What it does | Uses AI |
| --- | --- | --- |
| Scout | Reads the employers' public job feeds. Drops jobs by title, age, distance, pay and shift, with plain rules | No |
| Screen | Reads each remaining job, scores the fit from 0 to 100, lists matches and gaps, estimates pay | Yes |
| Tailor | Writes a resume from your facts only, checks every line against its source, makes a Word file and a PDF | Yes |
| Dashboard | Shows it all to you: approve, reject, or bring back a job the rules dropped | No |
| Submit | Fills in the employer's form for jobs you approved (Workday, Lever, Greenhouse, Ashby), then waits for your last OK | Yes, to match questions to your answers |
| Inbox (optional) | Reads job email: replies, rejections, interview requests, confirm-your-email links, security codes | No |
| Follow-up | Lists applications due a nudge, with drafts and contact search links. Never sends anything | No |
| Extras (on request) | Cover letter, interview kit, debrief, offer helper | Yes |
| Insights | What's working: results by fit, site and track; drop reasons; missing skills | No |

## What it is

- **A starting point.** Working code that one person built for their own search, then cleaned up so others can start fresh.
- **Private.** Your files stay on your PC. What leaves it: text sent to the AI you choose, your address to a map service for commute times, and the applications you approve.
- **Strict about the truth.** The AI can't add a skill, a number or a job you didn't write down. Lines that overstate are fixed or removed.
- **Yours to change.** Any AI, any field of work, any rules.

## What it isn't

- **Not a way to mass-apply.** It prepares a few good applications a day, on purpose.
- **Not a job board.** It only knows the employers on your list. It does not search LinkedIn or Indeed.
- **Not a promise.** The fit score and the mock screening score are one AI's opinion. They don't predict an interview.
- **Not hands-off.** Expect to spend time on setup, to check every resume, and to finish many applications yourself.
- **Not an app with support.** There's no installer and no help desk. You, and your AI assistant, look after it.
- **Not an online service.** The dashboard runs on your own PC. Putting it online is possible but left to you: see the README.
- **Not a messenger.** It drafts follow-ups and LinkedIn notes; you decide whether to send them, yourself.

## Limits to know before you start

- **Windows and US only.** It uses Windows tasks, Microsoft Word and Windows' password store. Locations, commute and pay data are for the US.
- **Form filling is the weakest part.** It covers Workday, Lever, Greenhouse and Ashby. For every other site (iCIMS, SmartRecruiters, Taleo and more), you apply yourself with the prepared resume.
- **It will stop and ask for you** when a site wants an email verified, when you already have an account there, when a CAPTCHA appears, and when a question isn't in your answers.
- **It costs AI usage.** Screening and resumes run every night. How much that takes depends on your AI, your plan and the limits in `config.yaml`. Start small and watch the Usage tab.
- **The PC must be on or asleep**, with you signed in, when the nightly run starts.
- **Feeds change.** Employers switch systems, and then their jobs quietly stop arriving. The dashboard warns you when an employer goes silent.
- **Quality depends on your AI.** It was built and used with Claude Code. Other AIs plug in the same way, but their scores and writing will differ, and small local models may be too weak for the resumes. Compare before you trust.

## What we learned building it

- **Plain rules first, AI second.** Most postings can be dropped by title, place and age. That is free, fast, and always gives the same result.
- **An AI score isn't stable.** The same resume got 68 one time and 78 the next. The score now comes from a fixed checklist: the AI only answers yes, partly or no, and code does the math.
- **The writer shouldn't check its own work.** A separate pass catches lines that sound better than the truth.
- **Silence is a bug.** A blocked site looks just like "no new jobs". Jobs whose details didn't load are tried again, never counted as rejected.
- **Strict filters hide good jobs.** One missing state name or an unusual title is enough. That's why there is a "Near misses" list. Check it.
- **Old postings waste your time.** Closed and month-old jobs are taken off the list every night.
- **Let it stop.** A form that stops and asks is better than one sent with a guess.
- **Look at what the AI throws away.** Sales and customer-success roles were most of what the AI screener dropped in the author's runs, at a cost each time. A title rule now drops them for free (`scout.title_exclude_always` in `config.yaml`). The Insights tab shows your own drop reasons, so you can do the same.
- **A clever filter can be worth little.** The keyword check before the AI saved only a few calls, because title rules had already done the work. It's off unless you turn it on per track.
- **Test rules on real mail.** The first rejection-email rule missed "we will not move forward". Real examples found it in minutes.
- **Check numbers with code.** A plain check that every number in a resume line appears in its source claim caught old resumes still saying "over 10 years" after the claim had changed.

## Make it your own

You're welcome to take this apart, improve it and turn it into something else. The license (MIT) allows it, and you don't need to ask. You don't have to be a programmer either: describe what you want to your AI assistant, and have it run the tests after each change.

Good places to start:

- Form filling for Greenhouse or Ashby (`jobhunter/lever.py` is the shortest example)
- Another job feed (`jobhunter/feeds.py`: one search function and one detail function)
- Mac or Linux support (tasks, alerts and PDF export are the Windows-only parts)
- Places outside the US (`jobhunter/filters.py`, `jobhunter/geo.py`, `jobhunter/wages.py`)
- Email handling for verification links and employers' replies
- Another AI (`jobhunter/ai.py`: one function)

Two things worth keeping whatever you change: nothing is sent without a person's OK, and nothing untrue goes into a resume.
