"""Keyword pre-pass: before the Screener spends a Claude call, score how many of a job's telling words
appear in your claim bank. Clear misses are set aside (Dropped list, with Bring back); the rest are
screened best first.

Score = weight of the job's words found in the claim bank / weight of all its words, where a word's weight
is rarer-is-heavier (log N/df over the jobs in the tracker), so "HPLC" counts and "team" hardly does.
Each track sets its own cutoff (prefilter_min in private/tracks.yaml; 0 = off). In the author's runs it was worth
it on one track only: title rules already remove most misses before this point.
"""
import math
import re
from collections import Counter

from jobhunter import db, filters

WORD = re.compile(r"[a-z][a-z0-9+#/-]{2,}")


def words(text):
    return set(WORD.findall((text or "").lower()))


def claim_words(index):
    return words(" ".join(index.values()))


def job_words(job):
    sections = filters.extract_sections(job.get("description") or "", limit=4000)
    body = f"{sections['requirements'] or ''} {sections['duties'] or ''}".strip() or (job.get("description") or "")
    return words(f"{job['title']} {body}")


def frequencies(conn):
    """(number of jobs, {word: jobs containing it}) over the jobs that reached the Screener."""
    df, n = Counter(), 0
    for r in conn.execute("SELECT description FROM jobs WHERE status NOT IN ('filtered_out', 'duplicate')"):
        df.update(words(r["description"]))
        n += 1
    return max(n, 1), df


def score(job, vocab, n, df):
    common = n * 0.5  # words in half the postings say nothing about fit
    found = total = 0.0
    for w in job_words(job):
        if df[w] >= common:
            continue
        weight = math.log(n / (1 + df[w])) if df[w] else math.log(n)
        total += weight
        if w in vocab:
            found += weight
    return round(found / total, 3) if total else 0.0


def run(conn, jobs, index, config):
    """Score the jobs; set aside clear misses. Returns the jobs still to screen, best first."""
    cfg = config.get("prefilter", {})
    if not cfg.get("enabled", True) or not jobs:
        return jobs
    vocab = claim_words(index)
    n, df = frequencies(conn)
    keep = []
    for job in jobs:
        s = score(job, vocab, n, df)
        job["prefilter"] = s
        cutoff = (config.get("tracks", {}).get(job.get("track")) or {}).get("prefilter_min", 0)
        conn.execute("UPDATE jobs SET prefilter = ? WHERE id = ?", (s, job["id"]))
        # Jobs you picked yourself, or already scored before, always go to the Screener.
        if s < cutoff and job["status"] == "candidate" and job.get("fit_score") is None:
            reason = f"few words in common with your claims ({s:.2f}, cutoff {cutoff})"
            conn.execute("UPDATE jobs SET status = 'screened_out', status_reason = ?, screened_at = ? WHERE id = ?",
                         (reason, db.now(), job["id"]))
            db.log_event(conn, job["id"], "prefiltered", reason)
        else:
            keep.append(job)
    conn.commit()
    return sorted(keep, key=lambda j: (j.get("fit_score") is None, -j["prefilter"]))
