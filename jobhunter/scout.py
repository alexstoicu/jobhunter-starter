"""Scout + Filter: read every watchlist feed, store new postings, apply the hard filters.

Run: .venv\\Scripts\\python -m jobhunter.scout [--only "Employer name"]
"""
import argparse
import sys
import time
import traceback
from datetime import datetime, timedelta, timezone

import yaml

from jobhunter import PRIVATE, ROOT, db, filters, geo, setup
from jobhunter.feeds import KINDS, is_gone


def _read(path):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_settings():
    """(config, profile, watchlist). Stops while the private files still hold the made-up example person."""
    problems = setup.unfinished()
    if problems:
        raise SystemExit("Setup is not finished:\n- " + "\n- ".join(problems))
    config = _read(ROOT / "config.yaml")
    config["tracks"] = _read(PRIVATE / "tracks.yaml")["tracks"]
    return config, _read(PRIVATE / "profile.yaml"), _read(PRIVATE / "watchlist.yaml")["employers"]


RETRY = "details missing"       # status_reason of a job whose details should be read again
DETAIL_PAUSE = 1                # seconds between detail requests to one employer
MAX_DETAIL_FAILURES = 2         # then the employer's other new jobs wait for the next run


def evaluate(conn, job, config, profile):
    """Apply the hard filters to a stored job. Returns (status, reason) and fills derived columns."""
    scout, track = config["scout"], config["tracks"][job["track"]]
    excluded = (profile.get("excluded_employers") or []) + (profile.get("crossed_out_employers") or [])
    if filters.is_excluded_employer(job["employer"], excluded):
        return "filtered_out", "excluded employer"

    mode, city = filters.resolve_location(job["location"], profile["location"], job["title"], job["description"])
    # Workday's remoteType, e.g. "Fully Remote", "Hybrid (Remote & On-site)", "On-site". Check hybrid first.
    hint = (job.get("work_mode_hint") or "").lower()
    if "hybrid" in hint:
        mode = "hybrid"
    elif "remote" in hint:
        mode = "remote"
    elif "on-site" in hint or "onsite" in hint:
        mode = "onsite"
    job["work_mode"], job["city"] = mode, city

    if mode == "remote":
        if not filters.is_us_remote(f"{job['location'] or ''} {job['title']}"):
            return "filtered_out", "remote outside the US"
    else:
        if not city:
            return "filtered_out", "location outside your area"
        commute = geo.drive(conn, profile["home_address"], city)
        if not commute:
            return "filtered_out", f"could not route to {city}"
        job["drive_min"], job["drive_miles"] = commute
        if commute[0] > profile["max_commute_minutes"]:
            return "filtered_out", f"commute {commute[0]:.0f} min"

    job["salary_min"], job["salary_max"] = filters.parse_salary(job["description"])
    if job["salary_max"] and job["salary_max"] < profile["salary_floor_usd"]:
        return "filtered_out", f"pay up to ${job['salary_max']:,.0f}"

    lanes = filters.match_lanes(f"{job['title']}\n{job['description']}", track["lanes"])
    job["lanes"] = ",".join(lanes)
    # With keep_nearby, a nearby job with a fitting title goes to the AI Screener even when no keyword matches.
    if not lanes and not (track.get("keep_nearby") and mode != "remote"):
        return "filtered_out", "no lane keywords"

    cutoff = (datetime.now(timezone.utc) - timedelta(days=scout["repost_window_days"])).isoformat()
    # Jobs you rejected stay out for good; other reposts only within the repost window.
    repost = conn.execute(
        "SELECT id, status FROM jobs WHERE fingerprint = ? AND external_id != ? "
        "AND (status = 'rejected' OR (first_seen >= ? AND status NOT IN ('filtered_out', 'closed', 'expired'))) "
        "ORDER BY status = 'rejected' DESC", (job["fingerprint"], job["external_id"], cutoff)).fetchone()
    if repost:
        if repost["status"] == "rejected":
            return "duplicate", f"repost of job {repost['id']}, which you rejected"
        return "duplicate", f"repost of job {repost['id']}"

    return "candidate", None


def fingerprint(employer, title, location):
    norm = lambda s: " ".join(filters._squash(w) for w in (s or "").split())
    return f"{norm(employer)}|{norm(title)}|{norm(location)[:40]}"


def scout_employer(conn, employer, config, profile):
    search, detail = KINDS[employer["kind"]]
    scout = config["scout"]
    terms = list(dict.fromkeys(t for track in config["tracks"].values() for t in track["search_terms"]))
    postings = search(employer["feed"], terms)
    counts = {"seen": len(postings), "new": 0, "candidate": 0, "postponed": 0}
    failures = 0
    stamp = db.now()

    for p in postings:
        key = (employer["kind"], employer["name"], p["external_id"])
        existing = conn.execute("SELECT id, status, status_reason FROM jobs WHERE source = ? AND employer = ? AND external_id = ?",
                                key).fetchone()
        if existing:
            # A title dropped under older rules gets a second look when the rules now accept it.
            # So does one whose details never loaded.
            why = existing["status_reason"] or ""
            retry = existing["status"] == "filtered_out" and (
                why.startswith(RETRY) or (why.startswith("title") and filters.track_verdict(p["title"], config)[0]))
            if not retry:
                conn.execute("UPDATE jobs SET last_seen = ? WHERE id = ?", (stamp, existing["id"]))
                continue

        job = {"employer": employer["name"], "description": p.get("description") or "", **p}
        job["posted"] = filters.posted_date(p.get("posted"))
        age = filters.age_days(job["posted"])
        track, title_reason = filters.track_verdict(p["title"], config)
        title_ok, job["track"] = track is not None, track or next(iter(config["tracks"]))
        if age is not None and age > scout["max_age_days"]:
            status, reason = "filtered_out", f"posted over {scout['max_age_days']} days ago"
        elif not title_ok:
            status, reason = "filtered_out", title_reason
        elif filters.is_shift_role(p["title"]):
            status, reason = "filtered_out", "shift or weekend work"
        elif (not filters.is_us_remote(job.get("location")) and "locations" not in (job.get("location") or "").lower()
              and not filters.resolve_location(job.get("location"), profile["location"])[1]):
            status, reason = "filtered_out", "location outside the US"  # no need to load the details
        else:
            # Without its details a job can't be judged. Don't store it: it counts as new again next run.
            if failures >= MAX_DETAIL_FAILURES:
                counts["postponed"] += 1
                continue
            try:
                job.update(detail(employer["feed"], p))
            except Exception as e:
                if not is_gone(e):
                    failures += 1
                    counts["postponed"] += 1
                    print(f"  details not loaded, will retry: {p['title']}: {e}", file=sys.stderr)
                continue
            if employer["kind"] in ("workday", "smartrecruiters", "ukg"):  # one request per job
                time.sleep(DETAIL_PAUSE)
            job["fingerprint"] = fingerprint(employer["name"], p["title"], job.get("location"))
            status, reason = evaluate(conn, job, config, profile)

        if existing:
            conn.execute("DELETE FROM events WHERE job_id = ?", (existing["id"],))
            conn.execute("DELETE FROM jobs WHERE id = ?", (existing["id"],))
        counts["new"] += 1
        cur = conn.execute(
            """INSERT INTO jobs (source, employer, external_id, title, location, url, posted, description,
                   salary_min, salary_max, work_mode, city, drive_min, drive_miles, lanes, fingerprint,
                   status, status_reason, first_seen, last_seen, track)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (*key, p["title"], job.get("location"), job.get("url"), job["posted"], job.get("description"),
             job.get("salary_min"), job.get("salary_max"), job.get("work_mode"), job.get("city"),
             job.get("drive_min"), job.get("drive_miles"), job.get("lanes"),
             job.get("fingerprint") or fingerprint(employer["name"], p["title"], p.get("location")),
             status, reason, stamp, stamp, job["track"]))
        db.log_event(conn, cur.lastrowid, "found", f"{status}: {reason or ''}")
        if status == "candidate":
            counts["candidate"] += 1

    conn.commit()
    return counts


def recheck_candidates(conn, config, profile):
    """Hold jobs already on the list to the current rules: titles that now fail, pay below the floor.

    Jobs you picked yourself or that are further along are left alone.
    """
    dropped = 0
    rows = conn.execute("SELECT id, title, location, work_mode, salary_max FROM jobs WHERE status = 'candidate' "
                        "AND COALESCE(picked_by, '') != 'me'").fetchall()
    for r in rows:
        track, reason = filters.track_verdict(r["title"], config)
        if track is None:
            why = reason
        elif r["work_mode"] == "remote" and not filters.is_us_remote(f"{r['location'] or ''} {r['title']}"):
            why = "remote outside the US"
        elif r["salary_max"] and r["salary_max"] < profile["salary_floor_usd"]:
            why = f"pay up to ${r['salary_max']:,.0f}"
        else:
            continue
        conn.execute("UPDATE jobs SET status = 'filtered_out', status_reason = ? WHERE id = ?", (why, r["id"]))
        db.log_event(conn, r["id"], "filtered_out", f"rechecked: {why}")
        dropped += 1
    conn.commit()
    return dropped


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", help="scout a single employer by name")
    args = parser.parse_args(argv)

    config, profile, watchlist = load_settings()
    crossed = {n.lower() for n in (profile.get("crossed_out_employers") or [])}
    conn = db.connect()
    print(f"rechecked existing candidates against the current rules: {recheck_candidates(conn, config, profile)} dropped")
    run = conn.execute("INSERT INTO runs (started, step) VALUES (?, 'scout')", (db.now(),)).lastrowid
    totals = {"employers": 0, "seen": 0, "new": 0, "candidate": 0, "postponed": 0, "errors": 0}

    for employer in watchlist:
        if employer["kind"] not in KINDS or employer["name"].lower() in crossed:
            continue
        if args.only and employer["name"].lower() != args.only.lower():
            continue
        try:
            counts = scout_employer(conn, employer, config, profile)
            print(f"{employer['name']:32} seen {counts['seen']:4}  new {counts['new']:4}  candidates {counts['candidate']:3}")
            totals["employers"] += 1
            for k in ("seen", "new", "candidate", "postponed"):
                totals[k] += counts[k]
        except Exception:
            totals["errors"] += 1
            print(f"{employer['name']:32} ERROR", file=sys.stderr)
            traceback.print_exc()

    conn.execute("UPDATE runs SET finished = ?, summary = ? WHERE id = ?", (db.now(), yaml.safe_dump(totals), run))
    conn.commit()
    print(totals)


if __name__ == "__main__":
    main()
