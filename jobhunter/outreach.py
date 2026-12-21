"""Follow-ups and contacts: plain code, no AI. Nothing is ever sent; you copy a draft if you want to.

Follow-ups: a submitted application with no answer from the employer is due a nudge 7 days after submitting,
and a last one at 14 days. An email that says received doesn't count as an answer; a decline or an interview
request does, and so does marking it on the dashboard. Tap "I sent it" after following up.

Contacts: search links (LinkedIn and Google) for the recruiter and the likely hiring manager, and a short
connection note under LinkedIn's 300-character limit. LinkedIn is never automated.
"""
from datetime import datetime, timezone
from urllib.parse import quote_plus

from jobhunter import db

NUDGE_DAYS = (7, 14)
ANSWERED = ("employer_declined", "interview", "interview_request", "phone_screen", "interview_scheduled")



def my_name():
    """(full name, first name) from the claim bank header."""
    import yaml
    from jobhunter import PRIVATE
    try:
        with open(PRIVATE / "claims.yaml", encoding="utf-8") as f:
            name = yaml.safe_load(f)["header"]["name"]
    except (OSError, KeyError, TypeError):
        name = "[Your name]"
    return name, name.split()[0]


def _days_since(iso):
    then = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    if then.tzinfo is None:
        then = then.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - then).days


def lane_of(job):
    import json
    screen = json.loads(job.get("screen") or "{}") if isinstance(job.get("screen"), str) else (job.get("screen") or {})
    return screen.get("lane") or (job.get("lanes") or "").split(",")[0]


def contacts(job):
    employer, title = job["employer"], " ".join(job["title"].split())
    lane = lane_of(job)
    manager = f"{lane} manager" if lane and lane != "other" else "hiring manager"
    li = "https://www.linkedin.com/search/results/people/?keywords="
    google = "https://www.google.com/search?q="
    return {
        "links": [
            ("Recruiters on LinkedIn", li + quote_plus(f"{employer} recruiter talent acquisition")),
            ("Hiring manager on LinkedIn", li + quote_plus(f"{employer} {manager}")),
            ("Recruiter by web search", google + quote_plus(f'site:linkedin.com/in "{employer}" recruiter')),
            ("Team lead by web search", google + quote_plus(f'site:linkedin.com/in "{employer}" "{manager}"')),
        ],
        "note": connection_note(employer, title),
    }


def connection_note(employer, title):
    first = my_name()[1]
    note = (f"Hello, I applied for the {title} role at {employer} and would welcome the chance to connect. "
            f"My background fits the role well and I'd be glad to answer any questions. Thank you, {first}")
    return note if len(note) <= 300 else note.replace(" My background fits the role well and I'd be glad to answer any questions.", "")


def followup_draft(job, nudge):
    name = my_name()[0]
    title = " ".join(job["title"].split())
    if nudge == 1:
        return (f"Subject: Following up on my application: {title}\n\n"
                f"Hello,\n\nI applied for the {title} position at {job['employer']} on {job['submitted_at'][:10]} and wanted to "
                f"confirm my continued interest. I believe my experience is a strong match for the role, and I would welcome "
                f"the opportunity to discuss it. Please let me know if any further information would help.\n\n"
                f"Thank you for your time,\n{name}")
    return (f"Subject: {title}: checking in\n\n"
            f"Hello,\n\nI'm checking in once more on my application for the {title} position. I remain very interested "
            f"and available to talk at your convenience. If the role has been filled, I'd appreciate knowing, and I'd be glad "
            f"to be considered for similar openings.\n\nBest regards,\n{name}")


def due(conn):
    """Submitted applications due a follow-up, oldest first."""
    out = []
    for job in conn.execute("""SELECT * FROM jobs WHERE status = 'submitted' AND submitted_at IS NOT NULL
                               AND submitted_at >= date('now', '-45 day') ORDER BY submitted_at"""):
        job = dict(job)
        kinds = {r["kind"] for r in conn.execute("SELECT kind FROM events WHERE job_id = ?", (job["id"],))}
        if kinds & set(ANSWERED):
            continue
        sent = conn.execute("SELECT COUNT(*) FROM events WHERE job_id = ? AND kind = 'followup_sent'", (job["id"],)).fetchone()[0]
        days = _days_since(job["submitted_at"])
        if sent >= len(NUDGE_DAYS) or days < NUDGE_DAYS[sent]:
            continue
        out.append({"id": job["id"], "employer": job["employer"], "title": job["title"], "url": job["url"],
                    "track": job.get("track"), "days": days, "nudge": sent + 1,
                    "draft": followup_draft(job, sent + 1), **contacts(job)})
    return out


def inbox_items(conn, days=21):
    from jobhunter import inbox
    inbox.ensure_table(conn)
    return [dict(r) for r in conn.execute(
        """SELECT i.id, i.at, i.sender, i.subject, i.kind, i.job_id, i.link IS NOT NULL AS has_link, i.handled,
                  j.employer, j.title FROM inbox i LEFT JOIN jobs j ON j.id = i.job_id
           WHERE i.at >= datetime('now', ?) ORDER BY i.at DESC""", (f"-{days} day",))]


def main(argv=None):
    conn = db.connect()
    items = due(conn)
    for f in items:
        print(f"{f['id']} {f['employer']} | {f['title']}: {f['days']} days, follow-up {f['nudge']}")
    print(f"{len(items)} follow-ups due")


if __name__ == "__main__":
    main()
