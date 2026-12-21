"""Wider search: find an employer's job feed from its name (or careers page), so the Scout can read it daily.

For each name it tries the public job-board APIs that need no key: Greenhouse, Lever, Ashby, SmartRecruiters.
With --url (a careers page) it also looks for links to Workday, iCIMS and the others on that page.
It prints the watchlist lines it found with how many open postings each feed has. Nothing is added
unless --write is given (your yes).

Run: .venv\\Scripts\\python -m jobhunter.discover "Company A" "Company B" [--url https://example.com/careers] [--write]
"""
import argparse
import json
import re
import sys
import urllib.error
import urllib.request

from jobhunter import PRIVATE

PROBES = [  # kind, API url, how to count postings
    ("greenhouse", "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs", lambda d: len(d.get("jobs", []))),
    ("lever", "https://api.lever.co/v0/postings/{slug}?mode=json", lambda d: len(d) if isinstance(d, list) else 0),
    ("ashby", "https://api.ashbyhq.com/posting-api/job-board/{slug}", lambda d: len(d.get("jobs", []))),
    ("smartrecruiters", "https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=1", lambda d: d.get("totalFound", 0)),
]

LINKS = [  # careers-page link patterns -> (kind, feed)
    (re.compile(r"https?://([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([A-Za-z0-9_-]+)"),
     lambda m: ("workday", f"{m.group(1)}.{m.group(2)}.myworkdayjobs.com|{m.group(1)}|{m.group(3)}")),
    (re.compile(r"https?://(?:job-)?boards\.greenhouse\.io/(?:embed/job_board\?for=)?([A-Za-z0-9_-]+)"), lambda m: ("greenhouse", m.group(1))),
    (re.compile(r"https?://jobs\.lever\.co/([A-Za-z0-9_-]+)"), lambda m: ("lever", m.group(1))),
    (re.compile(r"https?://jobs\.ashbyhq\.com/([A-Za-z0-9_.-]+)"), lambda m: ("ashby", m.group(1))),
    (re.compile(r"https?://(?:jobs|careers)\.smartrecruiters\.com/([A-Za-z0-9_-]+)"), lambda m: ("smartrecruiters", m.group(1))),
    (re.compile(r"https?://([a-z0-9-]+\.icims\.com)"), lambda m: ("pending", f"icims {m.group(1)}")),
    (re.compile(r"https?://([a-z0-9-]+\.successfactors\.(?:com|eu))"), lambda m: ("pending", f"successfactors {m.group(1)}")),
]


def slugs(name):
    base = re.sub(r"\b(inc|llc|ltd|corp|corporation|company|co|plc|gmbh|group|holdings|the)\b\.?", "", name.lower())
    words = re.findall(r"[a-z0-9]+", base)
    out = ["".join(words), "-".join(words)]
    if words:
        out.append(words[0])
    return list(dict.fromkeys(s for s in out if s))


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (JobHunter feed finder)"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read()


def probe(name):
    found = []
    for kind, url, count in PROBES:
        for slug in slugs(name):
            try:
                n = count(json.loads(get(url.format(slug=slug))))
            except (urllib.error.URLError, ValueError, TimeoutError, OSError):
                continue
            if n:
                found.append({"name": name, "kind": kind, "feed": slug, "open": n})
                break
    return found


def from_page(name, url):
    try:
        html = get(url).decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        print(f"could not read {url}: {e}", file=sys.stderr)
        return []
    found = {}
    for pattern, make in LINKS:
        for m in pattern.finditer(html):
            kind, feed = make(m)
            found[(kind, feed)] = {"name": name, "kind": kind, "feed": feed, "open": None}
    return list(found.values())


def known(path):
    return path.read_text(encoding="utf-8").lower() if path.exists() else ""


def line(e):
    note = f"found {e['open']} open postings" if e["open"] else "found on the careers page"
    return f'  - {{name: {e["name"]}, kind: {e["kind"]}, feed: "{e["feed"]}", note: "{note} (discover.py)"}}'


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("names", nargs="+")
    parser.add_argument("--url", help="careers page to scan for job-board links (one name only)")
    parser.add_argument("--write", action="store_true", help="add what was found to the watchlist")
    args = parser.parse_args(argv)
    path = PRIVATE / "watchlist.yaml"
    have = known(path)
    results = []
    for name in args.names:
        found = probe(name) + (from_page(name, args.url) if args.url else [])
        if not found:
            print(f"{name}: no public feed found (try --url with its careers page)")
        for e in found:
            dup = f'feed: "{e["feed"]}"'.lower() in have or f"name: {name}".lower() in have
            print(f"{name}: {e['kind']} {e['feed']}" + (f" ({e['open']} open)" if e["open"] else "") + (" - already on a watchlist" if dup else ""))
            if not dup and e["kind"] != "pending":
                results.append(e)
    if args.write and results:
        with open(path, "a", encoding="utf-8") as f:
            f.write("\n" + "\n".join(line(e) for e in results) + "\n")
        print(f"added {len(results)} to {path.name}")
    elif results:
        print("Nothing added. Run again with --write to add these.")


if __name__ == "__main__":
    main()
