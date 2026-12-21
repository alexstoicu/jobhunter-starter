"""History for analytics: what was found, excluded, prepared and applied to, and what came of it.

The tracker (data/tracker.db) is the permanent record. This module
- summarizes it per week and per job type for the dashboard's History tab, and
- writes data/history.csv every night: one row per job ever seen, for a spreadsheet or a study.

Run: .venv\\Scripts\\python -m jobhunter.history
"""
import csv
import json
import os
from collections import Counter, defaultdict
from datetime import date, timedelta

from jobhunter import DATA, db

CSV_PATH = DATA / "history.csv"
COLUMNS = ["id", "employer", "title", "track", "source", "location", "city", "work_mode", "drive_min", "salary_min", "salary_max",
           "posted", "first_seen", "last_seen", "status", "status_reason", "fit_score", "rank_score", "picked_by"]
SCREEN = ["lane", "role_type", "seniority", "drop_reason", "gaps", "red_flags"]
# Milestone -> the event kinds that mean it. The first one counts, so a status that changes later loses nothing.
MILESTONES = {"screened": ("screened",), "prepared": ("prepared",), "approved": ("approved",), "rejected_by_me": ("rejected",),
              "applied": ("submitted",), "interview": ("phone_screen", "interview_scheduled", "interview", "interview_request"),
              "declined": ("employer_declined",), "closed": ("closed",), "expired": ("expired",)}
WEEKLY = ("found", "excluded", "kept", "prepared", "applied", "interview", "declined")


def milestones(conn):
    """{job id: {milestone: first date}}"""
    kind_of = {k: name for name, kinds in MILESTONES.items() for k in kinds}
    out = defaultdict(dict)
    for r in conn.execute(f"SELECT job_id, kind, MIN(at) AS at FROM events WHERE kind IN ({','.join('?' * len(kind_of))}) "
                          "GROUP BY job_id, kind ORDER BY at", tuple(kind_of)):
        out[r["job_id"]].setdefault(kind_of[r["kind"]], r["at"][:10])
    return out


def week_of(day):
    d = date.fromisoformat(day[:10])
    return (d - timedelta(days=d.weekday())).isoformat()


def summary(conn):
    """Counts per week (by the date each thing happened) and per job type."""
    weeks, types = defaultdict(Counter), defaultdict(Counter)
    dates = milestones(conn)
    for j in conn.execute("SELECT id, track, status, first_seen, submitted_at, json_extract(screen, '$.lane') AS lane, "
                          "json_extract(screen, '$.drop') AS dropped FROM jobs"):
        got = dates.get(j["id"], {})
        weeks[week_of(j["first_seen"])]["found"] += 1
        if j["status"] in ("filtered_out", "duplicate"):
            weeks[week_of(j["first_seen"])]["excluded"] += 1
        if not j["lane"]:
            continue
        kind = types[(j["track"], j["lane"])]
        kind["screened"] += 1
        if j["dropped"] and "screened" in got:
            weeks[week_of(got["screened"])]["excluded"] += 1
        elif "screened" in got:
            weeks[week_of(got["screened"])]["kept"] += 1
            kind["kept"] += 1
        for m in ("prepared", "applied", "interview", "declined"):
            if m in got:
                weeks[week_of(got[m])][m] += 1
                kind[m] += 1
    if weeks:  # a week without runs still shows, as zeros
        day, last = date.fromisoformat(min(weeks)), date.fromisoformat(max(weeks))
        while day <= last:
            weeks[day.isoformat()]
            day += timedelta(days=7)
    return {"weeks": [{"week": w, **{k: weeks[w][k] for k in WEEKLY}} for w in sorted(weeks)],
            "types": [{"track": t, "lane": lane, **{k: c[k] for k in ("screened", "kept", "prepared", "applied", "interview", "declined")}}
                      for (t, lane), c in sorted(types.items(), key=lambda x: (-x[1]["applied"], -x[1]["prepared"], -x[1]["kept"]))]}


def _cell(value):
    """Lists become text; text that a spreadsheet would run as a formula is neutralized."""
    if isinstance(value, list):
        value = "; ".join(map(str, value))
    return "'" + value if isinstance(value, str) and value[:1] in ("=", "+", "-", "@") else value


def export(conn, path=CSV_PATH):
    dates, n = milestones(conn), 0
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", newline="", encoding="utf-8-sig") as f:
        out = csv.writer(f)
        out.writerow(COLUMNS + SCREEN + ["mock_ai_score"] + [f"{m}_on" for m in MILESTONES])
        for j in conn.execute(f"SELECT {', '.join(COLUMNS)}, screen, json_extract(resume, '$.ai_screen.score') AS mock FROM jobs ORDER BY id"):
            screen = json.loads(j["screen"]) if j["screen"] else {}
            got = dates.get(j["id"], {})
            out.writerow([_cell(j[c]) for c in COLUMNS] + [_cell(screen.get(k)) for k in SCREEN] + [j["mock"]]
                         + [got.get(m) for m in MILESTONES])
            n += 1
    os.replace(tmp, path)
    return n


def main(argv=None):
    print(f"history: {export(db.connect())} jobs -> {CSV_PATH.name}")


if __name__ == "__main__":
    main()
