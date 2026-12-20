"""Stale jobs: every night, take closed and old postings off the dashboard.

- closed:  the employer no longer lists the job. Applies to every job not yet submitted.
- expired: posted more than max_age_days ago (config.yaml). Applies to candidates and prepared jobs, but not to
           jobs you picked, approved or are working on.

Workday searches return only part of a big employer's list, so a job missing from the last scan is
checked on its own page before it is closed.

Run: .venv\\Scripts\\python -m jobhunter.stale [--dry-run]
"""
import argparse
import sys
import time
from datetime import datetime, timedelta, timezone

from jobhunter import db
from jobhunter.feeds import KINDS, _wd_base, is_gone
from jobhunter.http import request_json
from jobhunter.scout import load_settings

OPEN = ("candidate", "queued", "prepared", "needs_you", "approved", "ready", "submit_confirmed")
CAN_EXPIRE = ("candidate", "queued", "prepared")
COMPLETE_FEEDS = ("lever", "greenhouse", "ashby", "ukg")  # one call returns the whole list: missing means closed
MAX_FAILURES = 3


def still_open(kind, feed, job):
    """True / False, or None when it can't be told."""
    if kind not in ("workday", "smartrecruiters"):
        return None
    try:
        if kind == "workday":
            api, public = _wd_base(feed)
            path = job["url"].split("/job/", 1)
            if len(path) != 2:
                return None
            info = request_json(f"{api}/job/{path[1]}", retries=1)["jobPostingInfo"]
            return info.get("posted", True) is not False
        KINDS[kind][1](feed, job)
        return True
    except Exception as e:
        if is_gone(e):
            return False
        raise


def mark(conn, job, status, reason, dry_run):
    print(f"  {status}: {job['employer']} | {job['title']}")
    if not dry_run:
        conn.execute("UPDATE jobs SET status = ?, status_reason = ? WHERE id = ?", (status, reason, job["id"]))
        db.log_event(conn, job["id"], status, reason)
        conn.commit()


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="show what would change")
    args = parser.parse_args(argv)
    config, _, watchlist = load_settings()
    employers = {e["name"]: e for e in watchlist}
    max_age = config["scout"]["max_age_days"]
    cutoff = (datetime.now(timezone.utc) - timedelta(days=max_age)).date().isoformat()
    conn = db.connect()
    counts = {"checked": 0, "closed": 0, "expired": 0, "unknown": 0}

    jobs = [dict(r) for r in conn.execute(
        f"SELECT * FROM jobs WHERE status IN ({','.join('?' * len(OPEN))}) ORDER BY employer", OPEN)]
    # When each employer's feed was last read; a job seen then is still listed.
    last_read = dict(conn.execute("SELECT employer, MAX(last_seen) FROM jobs GROUP BY employer").fetchall())
    failures = {}
    for job in jobs:
        posted = job["posted"] or job["first_seen"][:10]
        if job["status"] in CAN_EXPIRE and job["picked_by"] != "me" and posted < cutoff:
            mark(conn, job, "expired", f"posted over {max_age} days ago", args.dry_run)
            counts["expired"] += 1
            continue
        fresh = (datetime.now(timezone.utc) - timedelta(hours=20)).isoformat()
        if job["last_seen"] >= last_read[job["employer"]] and job["last_seen"] >= fresh:
            continue
        employer = employers.get(job["employer"])
        kind = employer["kind"] if employer else None
        open_ = None
        if kind in COMPLETE_FEEDS:
            open_ = False if last_read[job["employer"]] >= fresh else None  # only if the feed was read today
        elif employer and failures.get(job["employer"], 0) < MAX_FAILURES:
            counts["checked"] += 1
            try:
                open_ = still_open(kind, employer["feed"], job)
            except Exception as e:
                failures[job["employer"]] = failures.get(job["employer"], 0) + 1
                print(f"  could not check {job['employer']} | {job['title']}: {e}", file=sys.stderr)
            time.sleep(0.5)
        if open_ is False:
            mark(conn, job, "closed", "no longer listed", args.dry_run)
            counts["closed"] += 1
        elif open_ is None:
            counts["unknown"] += 1
    print(f"stale jobs: {counts}" + (" (dry run)" if args.dry_run else ""))


if __name__ == "__main__":
    main()
