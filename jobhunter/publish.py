"""Build the dashboard data: data/dashboard.json, shown by the local dashboard (local.py). It never leaves this PC.

  .venv\\Scripts\\python -m jobhunter.publish
"""
import base64
import json
from pathlib import Path

from jobhunter import DATA, audit, db, extras, filters, history, insights, outreach

DATA_FILE = DATA / "dashboard.json"


def write_json(path, value):
    """Replace the file in one step, so a reader never sees half of it."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value), encoding="utf-8")
    tmp.replace(path)


def build_payload(conn):
    rows = lambda sql, *a: [dict(r) for r in conn.execute(sql, a)]
    card_sql = """SELECT id, employer, title, url, location, city, work_mode, drive_min, drive_miles, salary_min,
                         salary_max, lanes, posted, first_seen, description, status, status_reason, fit_score,
                         rank_score, screen, queued_on, resume, resume_dir, decided_at, submission, submitted_at,
                         track, picked_by
                  FROM jobs WHERE {} ORDER BY rank_score DESC NULLS LAST, posted DESC"""
    candidates = rows(card_sql.format(
        "status IN ('candidate', 'queued', 'prepared', 'approved', 'ready', 'submit_confirmed', 'needs_you') "
        "OR (status = 'submitted' AND submitted_at >= date('now', '-30 day'))"))
    screened_out = rows(card_sql.format("status = 'screened_out' AND screened_at >= date('now', '-14 day')"))
    rejected = rows(card_sql.format("status = 'rejected' AND decided_at >= date('now', '-14 day')"))
    extras.ensure_table(conn)
    requested = {}
    for r in conn.execute("SELECT job_id, kind, notes, requested, done, output, file, error FROM extras ORDER BY id"):
        requested.setdefault(r["job_id"], {})[r["kind"]] = {  # the latest of each kind
            "requested": r["requested"], "done": r["done"], "error": r["error"],
            "output": json.loads(r["output"]) if r["output"] else None, "file": Path(r["file"]).name if r["file"] else None}
    for job in candidates + screened_out + rejected:
        job["extras"] = requested.get(job["id"], {})
        if job["status"] in ("prepared", "approved", "ready", "needs_you", "submit_confirmed", "submitted"):
            job["contacts"] = outreach.contacts({**job, "screen": job["screen"]})
        job.update(filters.extract_sections(job.pop("description")))
        job["age_days"] = filters.age_days(job["posted"])
        job["screen"] = json.loads(job["screen"]) if job["screen"] else None
        resume, folder = job.pop("resume"), job.pop("resume_dir")
        if resume:
            plan = json.loads(resume)
            pdf = Path(folder) / f"{plan['file']}.pdf"
            job["resume"] = {"text": plan["text"], "verification": plan["verification"],
                             "keywords": plan.get("keyword_report"), "ai_screen": plan.get("ai_screen"),
                             "pdf": base64.b64encode(pdf.read_bytes()).decode() if pdf.exists() else None,
                             "file": plan["file"]}
        record = job.pop("submission")
        if record:
            rec = json.loads(record)
            shots = [Path(s) for s in rec.get("screens", []) if Path(s).exists()]
            job["submission"] = {"answers": rec.get("answers", []), "needs_you": rec.get("needs_you", []),
                                 "account": rec.get("account"),
                                 "shot": base64.b64encode(shots[-1].read_bytes()).decode() if shots else None}
    # Prepared applications the stale-job step took off the list: names only, so you can see where they went.
    stale = rows("""SELECT j.id, j.employer, j.title, j.url, j.status, j.track
                    FROM jobs j WHERE j.status IN ('closed', 'expired') AND j.resume IS NOT NULL AND EXISTS (
                      SELECT 1 FROM events e WHERE e.job_id = j.id AND e.kind = j.status AND e.at >= date('now', '-14 day'))
                    ORDER BY j.employer, j.title""")
    usage_daily = rows("""SELECT substr(at, 1, 10) AS day, step, COUNT(*) AS calls, SUM(jobs) AS jobs,
                                 SUM(input_tokens + cache_write + cache_read + output_tokens) AS tokens,
                                 SUM(output_tokens) AS output_tokens, SUM(cost_usd) AS cost_usd, SUM(ok = 0) AS failed
                          FROM usage WHERE at >= date('now', '-30 day') GROUP BY day, step ORDER BY day""")
    by_status = rows("SELECT status, COUNT(*) AS n FROM jobs GROUP BY status")
    by_reason = rows("""SELECT status_reason AS reason, COUNT(*) AS n FROM jobs
                        WHERE status = 'filtered_out' GROUP BY status_reason ORDER BY n DESC""")
    by_employer = rows("""SELECT employer, COUNT(*) AS seen, SUM(status IN ('candidate', 'queued')) AS candidates
                          FROM jobs GROUP BY employer ORDER BY candidates DESC, seen DESC""")
    last_run = rows("SELECT started, finished, summary FROM runs WHERE step = 'scout' ORDER BY id DESC LIMIT 1")

    from jobhunter.scout import load_settings
    config, profile, employers = load_settings()
    return {
        "near_misses": audit.near_misses(conn, config, profile),
        "feed_warnings": audit.feed_warnings(conn, employers),
        "generated": db.now(),
        "candidates": candidates,
        "screened_out": screened_out,
        "rejected": rejected,
        "stale": stale,
        "history": history.summary(conn),
        "inbox": outreach.inbox_items(conn),
        "followups": outreach.due(conn),
        "insights": insights.build(conn),
        "tracks": [{"key": key, "name": t["name"], "about": t.get("about", ""), "bar": t.get("list_min_fit", 0),
                    "min_fit": t["min_fit"], "per_day": t["prepare_per_day"]} for key, t in config["tracks"].items()],
        "lanes": {k: lane["name"] for t in config["tracks"].values() for k, lane in t["lanes"].items()},
        "settings": {"area": profile["location"]["name"], "commute": profile["max_commute_minutes"],
                     "borderline": profile["max_commute_minutes"] - config["scout"]["borderline_minutes"],
                     "floor": profile["salary_floor_usd"], "max_age": config["scout"]["max_age_days"]},
        "usage": usage_daily,
        "stats": {"by_status": by_status, "by_reason": by_reason, "by_employer": by_employer,
                  "last_run": last_run[0] if last_run else None},
        "watchlist": [{"name": e["name"], "kind": e["kind"], "note": e.get("note", "")} for e in employers],
    }


def main(argv=None):
    payload = build_payload(db.connect())
    write_json(DATA_FILE, payload)
    print(f"{len(payload['candidates'])} candidates -> {DATA_FILE.name}")


if __name__ == "__main__":
    main()
