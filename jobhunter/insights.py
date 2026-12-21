"""Learning from results: plain counts from the tracker, no AI. Shown on the dashboard's Insights tab.

- Outcomes by fit score band and by application site: applied -> answered -> interview.
- Whether the fit score predicts interviews (only said once there are enough applications to tell).
- Why you rejected prepared jobs, and why the Screener dropped jobs: patterns to tune the filters.
- The skills the Screener most often lists as gaps in jobs he was otherwise a fit for: what to learn next.
"""
import json
import re
from collections import Counter

from jobhunter.history import milestones
from jobhunter.submit import ats_of

ENOUGH = 10  # applications in a group before a rate is shown as meaningful
BANDS = [(75, "75+"), (60, "60-74"), (0, "under 60")]


def band(score):
    return next(label for floor, label in BANDS if (score or 0) >= floor)


def _rate(part, whole):
    return round(100 * part / whole) if whole else None


def outcomes(conn):
    got = milestones(conn)
    groups = {"fit": {}, "site": {}, "track": {}}
    for j in conn.execute("SELECT id, url, source, fit_score, track FROM jobs"):
        m = got.get(j["id"], {})
        if "applied" not in m:
            continue
        answered = "interview" in m or "declined" in m
        for key, value in (("fit", band(j["fit_score"])), ("site", ats_of(j["url"], j["source"])), ("track", j["track"])):
            g = groups[key].setdefault(value, Counter())
            g["applied"] += 1
            g["answered"] += answered
            g["interview"] += "interview" in m
    out = {}
    for key, rows in groups.items():
        out[key] = [{"group": k, **c, "answer_rate": _rate(c["answered"], c["applied"]),
                     "interview_rate": _rate(c["interview"], c["applied"]), "enough": c["applied"] >= ENOUGH}
                    for k, c in sorted(rows.items(), key=lambda x: -x[1]["applied"])]
    return out


def fit_predicts(conn, by_fit):
    total = sum(r["applied"] for r in by_fit)
    if total < 2 * ENOUGH:
        return f"Too early to tell: {total} applications so far; this needs about {2 * ENOUGH}."
    hi = next((r for r in by_fit if r["group"] == "75+"), None)
    lo = [r for r in by_fit if r["group"] != "75+"]
    lo_apps, lo_int = sum(r["applied"] for r in lo), sum(r["interview"] for r in lo)
    if not hi or not lo_apps:
        return "Not enough spread in fit scores to compare."
    a, b = _rate(hi["interview"], hi["applied"]), _rate(lo_int, lo_apps)
    verdict = "the fit score is a useful guide" if a > b else "the fit score is not predicting interviews; worth recalibrating"
    return f"Interview rate {a}% at fit 75+ vs {b}% below: {verdict}."


DROP_BUCKETS = [  # first match wins
    ("keyword pre-pass", r"words in common"),
    ("sales or customer success", r"sales|customer success|account manag|renewal|revenue|commercial|go-to-market|gtm"),
    ("software or IT engineering", r"software|engineer|developer|coding|front-end|backend|it audit|network|cloud|sql|devops"),
    ("finance, legal or other field", r"financ|legal|lawyer|law license|\bjd\b|accounting|marketing|design portfolio|biostatist|clinical"),
    ("pay below the floor", r"pay|salary|wage|floor|\$\d"),
    ("too senior", r"senior|principal|\d+\+? ?(years|yrs)|leadership|director|management role|people manag"),
    ("too junior", r"entry[- ]level|technician|junior|intern|coordinator"),
    ("location, travel or clearance", r"relocat|travel|commute|onsite|on-site|residency|clearance|based in|hq\b"),
]


def reasons(conn):
    mine = Counter(r["status_reason"] or "no reason given" for r in conn.execute(
        "SELECT status_reason FROM jobs WHERE status = 'rejected' AND resume IS NOT NULL"))
    dropped = Counter()
    for r in conn.execute("SELECT status_reason FROM jobs WHERE status = 'screened_out' AND status_reason IS NOT NULL"):
        text = r["status_reason"].lower()
        dropped[next((label for label, pattern in DROP_BUCKETS if re.search(pattern, text)), "other")] += 1
    return {"rejected_by_you": mine.most_common(8), "dropped_by_screener": dropped.most_common(8)}


def skill_gaps(conn, min_fit=55):
    gaps = Counter()
    for r in conn.execute("SELECT screen FROM jobs WHERE fit_score >= ? AND screen IS NOT NULL", (min_fit,)):
        for g in json.loads(r["screen"]).get("gaps", []):
            key = re.sub(r"\s+", " ", re.sub(r"\(.*?\)", "", g)).strip().rstrip(".").lower()
            key = re.sub(r"^(no|limited|lacks?|missing|not much)( direct| formal| hands-on)? ", "", key)[:70]
            if key:
                gaps[key] += 1
    return [{"gap": g, "jobs": n} for g, n in gaps.most_common(12) if n >= 2]


def build(conn):
    out = outcomes(conn)
    return {"outcomes": out, "fit_predicts": fit_predicts(conn, out["fit"]), "reasons": reasons(conn), "skill_gaps": skill_gaps(conn)}


def main(argv=None):
    from jobhunter import db
    print(json.dumps(build(db.connect()), indent=1)[:4000])


if __name__ == "__main__":
    main()
