"""BLS OEWS wage percentiles for your metro areas, used to estimate pay when a posting names none.

Areas come from private/profile.yaml (bls_areas), occupations from private/tracks.yaml. Free BLS public
API (v1, no key: 25 series per request, 25 requests per day). Cached in data/wages.json for 90 days;
the data is published once a year.
"""
import json
import sys
from datetime import date, timedelta

from jobhunter import DATA
from jobhunter.http import request_json

CACHE = DATA / "wages.json"
PERCENTILES = {"11": "p10", "12": "p25", "13": "median", "14": "p75", "15": "p90"}


def wanted(config, profile):
    """({area code: name}, {occupation code: name}) from the settings."""
    areas = {str(k): v for k, v in (profile.get("bls_areas") or {}).items()}
    occupations = {str(k): v for t in config["tracks"].values() for k, v in (t.get("bls_occupations") or {}).items()}
    return areas, occupations


def fetch(areas, occupations):
    ids = [f"OEUM{area}000000{occ}{code}" for area in areas for occ in occupations for code in PERCENTILES]
    table = {}
    for i in range(0, len(ids), 25):
        data = request_json("https://api.bls.gov/publicAPI/v1/timeseries/data/", {"seriesid": ids[i:i + 25]})
        for s in data["Results"]["series"]:
            if not s["data"]:
                continue
            sid, latest = s["seriesID"], s["data"][0]
            area, occ, code = sid[4:11], sid[17:23], sid[23:25]
            row = table.setdefault(f"{occupations[occ]} | {areas[area]}", {"year": latest["year"]})
            try:
                row[PERCENTILES[code]] = int(float(latest["value"]))
            except ValueError:
                pass  # "-" = suppressed
    return table


def load(config, profile):
    """Return {"Data scientists | Columbus, OH": {"year": ..., "p10": ..., ...}, ...}; {} when it can't be had."""
    areas, occupations = wanted(config, profile)
    if not areas or not occupations:
        return {}
    asked = [areas, occupations]
    if CACHE.exists():
        cached = json.loads(CACHE.read_text(encoding="utf-8"))
        if cached.get("asked") == asked and date.fromisoformat(cached["fetched"]) > date.today() - timedelta(days=90):
            return cached["table"]
    try:
        table = fetch(areas, occupations)
    except Exception as e:  # screening works without it
        print(f"no BLS wage table: {e}", file=sys.stderr)
        return {}
    CACHE.parent.mkdir(exist_ok=True)
    CACHE.write_text(json.dumps({"fetched": date.today().isoformat(), "asked": asked, "table": table}, indent=1), encoding="utf-8")
    return table


def as_text(table):
    if not table:
        return "(not available: use the comparable ranges given with each job)"
    lines = ["Occupation | Metro area | year: 10th / 25th / median / 75th / 90th percentile annual wage (USD)"]
    for key, r in sorted(table.items()):
        vals = " / ".join(f"{r[p]:,}" if p in r else "n/a" for p in PERCENTILES.values())
        lines.append(f"{key} | {r['year']}: {vals}")
    return "\n".join(lines)


if __name__ == "__main__":
    from jobhunter.scout import load_settings
    settings, person, _ = load_settings()
    print(as_text(load(settings, person)))
