"""Self-check: looks for good jobs the filters may have dropped, and for employer feeds that went quiet.

- near_misses: nearby or US-remote jobs with a fitting title that a rule excluded, at most MAX_SHOWN per track, to bring back.
- feed_warnings: connected employers whose feed stopped delivering (an empty feed looks like "no jobs" otherwise).

Run: .venv\\Scripts\\python -m jobhunter.audit
"""
from datetime import datetime, timedelta, timezone

from jobhunter import db, filters

MAX_SHOWN = 10
DAYS = 14
SKIP_REASONS = ("posted over", "shift", "remote outside", "location outside the US", "details missing", "excluded employer")


def _near_miss_track(title, config):
    """The track whose words the title has, unless that track rules the title out."""
    for key, t in config["tracks"].items():
        words = t["title_include"] + (t.get("near_miss_words") or [])
        if filters._any(title, words) and not filters._any(title, t.get("title_exclude") or []):
            return key
    return None


def near_misses(conn, config, profile):
    since = (datetime.now(timezone.utc) - timedelta(days=DAYS)).isoformat()
    found = []
    for j in conn.execute("SELECT id, employer, title, url, location, city, work_mode, drive_min, salary_max, posted, status_reason, last_seen "
                          "FROM jobs WHERE status = 'filtered_out' AND first_seen >= ? AND last_seen >= ?",
                          (since, (datetime.now(timezone.utc) - timedelta(days=3)).isoformat())):
        why, title, place = j["status_reason"] or "", j["title"], j["location"] or ""
        if why.startswith(SKIP_REASONS) or filters.is_shift_role(title):
            continue
        track = _near_miss_track(title, config)
        if not track:
            continue
        near = j["city"] or filters.resolve_location(place, profile["location"])[1]
        remote = "remote" in place.lower() and "hybrid" not in place.lower() and filters.is_us_remote(place)
        if not near and not remote:
            continue
        if why.startswith("commute") and (j["drive_min"] or 99) > profile["max_commute_minutes"] + 10:
            continue
        if why.startswith("pay") and (j["salary_max"] or 0) < 0.85 * profile["salary_floor_usd"]:
            continue
        found.append({"id": j["id"], "employer": j["employer"], "title": title, "url": j["url"], "where": near or "Remote", "reason": why,
                      "track": track})
    found.sort(key=lambda x: (x["where"] == "Remote", -x["id"]))
    return [j for key in config["tracks"] for j in [x for x in found if x["track"] == key][:MAX_SHOWN]]


def feed_warnings(conn, watchlist):
    """Connected employers with no posting seen for 4 days although the Scout ran, or never any at all."""
    ran = conn.execute("SELECT COUNT(DISTINCT substr(started, 1, 10)) FROM runs WHERE step = 'scout' AND started >= date('now', '-4 day')").fetchone()[0]
    if ran < 2:
        return []
    last = dict(conn.execute("SELECT employer, MAX(last_seen) FROM jobs GROUP BY employer").fetchall())
    cutoff = (datetime.now(timezone.utc) - timedelta(days=4)).isoformat()
    return [{"employer": e["name"], "last": (last.get(e["name"]) or "")[:10]} for e in watchlist
            if e["kind"] != "pending" and (last.get(e["name"]) or "") < cutoff]


def main(argv=None):
    from jobhunter.scout import load_settings
    config, profile, watchlist = load_settings()
    conn = db.connect()
    for j in near_misses(conn, config, profile):
        print(f"  near miss: {j['employer']} | {j['title']} | {j['where']} | {j['reason']}")
    for w in feed_warnings(conn, watchlist):
        print(f"  quiet feed: {w['employer']}, last posting seen {w['last'] or 'never'}")


if __name__ == "__main__":
    main()
