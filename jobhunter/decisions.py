"""Apply your approve/reject decisions from the dashboard to the tracker.

The local dashboard (local.py) saves them in data/decisions.json:
{"<job id>": {"decision": ..., "reason": ..., "answers": {...}, "at": ...}}.

  restore           on a near miss     -> read in full, screened and prepared, whatever rule had dropped it
  restore           on a dropped job   -> screened again and prepared (your own pick)
  prepare           on a candidate     -> queued (your own pick; doesn't use a daily slot)
  approve / reject  on a prepared job  -> approved / rejected
  reject            on any open job    -> rejected for good (reposts are treated as duplicates)
  submit            on a ready job     -> submit_confirmed (the Submitter clicks Submit next run)
  answers           on a needs_you job -> answers are added to the answer bank; job back to approved
  retry             on a needs_you job -> back to approved, for the Submitter to try again
  applied           on an open job     -> you applied by hand on the employer's site: marked submitted
  interview / declined  on a submitted job -> the employer's answer is recorded; the job stays submitted
  followed_up       on a submitted job -> follow-up sent by you (counts toward the 7- and 14-day nudges)
  cover / kit / debrief / offer  on any job -> an extras request (extras.py) with your notes; status unchanged
Each entry is applied once: only when its "at" is newer than the job's decided_at.

Run: .venv\\Scripts\\python -m jobhunter.decisions
"""
import json
import sys
from datetime import date

from jobhunter import DATA, answers, db

FILE = DATA / "decisions.json"


def restore(conn, job_id):
    """Load a dropped job's details so it can be screened and prepared. False when they can't be loaded."""
    from jobhunter import filters, geo
    from jobhunter.feeds import KINDS
    from jobhunter.scout import load_settings
    _, profile, watchlist = load_settings()
    job = dict(conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone())
    employer = next((e for e in watchlist if e["name"] == job["employer"] and e["kind"] in KINDS), None)
    if not job["description"]:
        try:
            posting = {**job, "_path": "/job/" + job["url"].split("/job/", 1)[-1]}
            job.update(KINDS[employer["kind"]][1](employer["feed"], posting))
        except Exception as e:
            print(f"could not load job {job_id}: {e}", file=sys.stderr)
            return False
    mode, city = filters.resolve_location(job["location"], profile["location"], job["title"], job["description"])
    commute = geo.drive(conn, profile["home_address"], city) if city and mode != "remote" else None
    low, high = filters.parse_salary(job["description"])
    conn.execute("""UPDATE jobs SET description = ?, location = ?, work_mode = ?, city = ?, drive_min = ?, drive_miles = ?, salary_min = ?,
                    salary_max = ?, queued_on = ?, picked_by = 'me', screened_at = NULL WHERE id = ?""",
                 (job["description"], job["location"], mode, city, *(commute or (None, None)), low, high, date.today().isoformat(), job_id))
    return True


def main(argv=None):
    if not FILE.exists():
        print("no decisions yet")
        return
    decisions = json.loads(FILE.read_text(encoding="utf-8"))

    conn = db.connect()
    applied = 0
    for job_id, d in decisions.items():
        row = conn.execute("SELECT status, decided_at FROM jobs WHERE id = ?", (int(job_id),)).fetchone()
        at = d.get("at") or db.now()
        if not row or (row["decided_at"] and row["decided_at"] >= at):
            continue  # unknown job or already applied
        status, kind = row["status"], d["decision"]
        if status == "candidate" and kind == "prepare":
            conn.execute("UPDATE jobs SET queued_on = ?, picked_by = 'me' WHERE id = ?",
                         (date.today().isoformat(), int(job_id)))
            new = "queued"
        elif status == "filtered_out" and kind == "restore":
            if not restore(conn, int(job_id)):
                continue  # tried again next run
            new = "queued"
        elif status == "screened_out" and kind == "restore":
            conn.execute("UPDATE jobs SET queued_on = ?, picked_by = 'me', screened_at = NULL WHERE id = ?",
                         (date.today().isoformat(), int(job_id)))
            new = "queued"
        elif status == "prepared" and kind in ("approve", "reject"):
            new = "approved" if kind == "approve" else "rejected"
        elif status == "ready" and kind == "submit":
            new = "submit_confirmed"
        elif status == "needs_you" and kind == "answers":
            for question, reply in (d.get("answers") or {}).items():
                if reply:
                    answers.learn(question, reply)
            new = "approved"
        elif status == "needs_you" and kind == "retry":
            new = "approved"
        elif status == "submitted" and kind in ("interview", "declined"):
            label = "Interview stage" if kind == "interview" else "Not selected by employer"
            conn.execute("UPDATE jobs SET status_reason = ?, decided_at = ? WHERE id = ?", (label, at, int(job_id)))
            db.log_event(conn, int(job_id), "employer_declined" if kind == "declined" else "interview", "marked on the dashboard")
            applied += 1
            continue
        elif kind in ("cover", "kit", "debrief", "offer", "followed_up"):
            from jobhunter import extras
            if kind == "followed_up":
                db.log_event(conn, int(job_id), "followup_sent", "marked on the dashboard")
            else:
                extras.request(conn, int(job_id), kind, d.get("reason"))
                db.log_event(conn, int(job_id), "extra_requested", kind)
            conn.execute("UPDATE jobs SET decided_at = ? WHERE id = ?", (at, int(job_id)))
            applied += 1
            continue
        elif kind == "applied" and status in ("prepared", "approved", "ready", "needs_you", "submit_confirmed"):
            new = "submitted"
            conn.execute("UPDATE jobs SET submitted_at = ? WHERE id = ?", (at, int(job_id)))
        elif kind == "reject" and status in ("candidate", "queued", "approved", "ready", "needs_you"):
            new = "rejected"  # permanent: reposts of a rejected job are caught as duplicates by the Scout
        else:
            continue
        conn.execute("UPDATE jobs SET status = ?, status_reason = ?, decided_at = ? WHERE id = ?",
                     (new, d.get("reason"), at, int(job_id)))
        db.log_event(conn, int(job_id), new, d.get("reason") or kind)
        applied += 1
    conn.commit()
    print(f"applied {applied} decisions")


if __name__ == "__main__":
    main()
