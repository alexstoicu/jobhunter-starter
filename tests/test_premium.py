"""Checks on the premium features' own logic; no network, no Claude calls, no email.

Run: .venv\\Scripts\\python -m unittest discover tests
"""
import email
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from jobhunter import db, decisions, discover, inbox, insights, outreach, prefilter, submit, tailor

NOW = datetime.now(timezone.utc)
iso = lambda days=0: (NOW - timedelta(days=days)).isoformat(timespec="seconds")


def fresh_db():
    conn = db.connect(Path(tempfile.mkdtemp()) / "t.db")
    inbox.ensure_table(conn)
    return conn


def add(conn, **kw):
    row = {"source": "workday", "employer": "Acme Pharma", "external_id": str(conn.total_changes), "title": "Data Analyst",
           "fingerprint": "f", "status": "submitted", "first_seen": iso(20), "last_seen": iso(), "posted": iso(20)[:10],
           "url": "https://acme.wd1.myworkdayjobs.com/x/job/y", **kw}
    return conn.execute(f"INSERT INTO jobs ({','.join(row)}) VALUES ({','.join('?' * len(row))})", tuple(row.values())).lastrowid


def mail(sender, subject, body, date=None):
    msg = email.message.EmailMessage()
    msg["From"], msg["Subject"], msg["Message-ID"] = sender, subject, f"<{hash((sender, subject))}@t>"
    msg["Date"] = email.utils.format_datetime(date or NOW)
    msg.set_content(body)
    return msg


class NumberCheck(unittest.TestCase):
    def test_new_numbers_found(self):
        self.assertEqual(tailor.new_numbers("Over 10 years running 1,200 samples", ["15 years of experience", "1200 samples"]), ["10"])
        self.assertEqual(tailor.new_numbers("15 years; ICH Q2", ["15 years", "ICH Q2(R1)"]), [])

    def test_bullet_with_new_number_falls_back_to_claim(self):
        index = {"r.1": "Ran HPLC assays for 3 product lines."}
        problems = []
        bullet = tailor.restore({"text": "Ran HPLC assays for 12 product lines", "cites": ["r.1"]}, index, problems)
        self.assertEqual(bullet["text"], "Ran HPLC assays for 3 product lines.")
        self.assertTrue(problems)


class PreFilter(unittest.TestCase):
    def test_clear_miss_set_aside_fit_goes_on(self):
        conn = fresh_db()
        hit = add(conn, status="candidate", track="main", title="Data Analyst",
                  description="Requirements: Tableau dashboards, SQL reporting, Power BI documentation.")
        miss = add(conn, status="candidate", track="main", title="Account Executive",
                   description="Requirements: quota, pipeline, territory, prospecting, negotiation.")
        for i in range(30):  # a corpus, so common words weigh little
            add(conn, status="screened_out", description=f"Requirements: team player number {i}, communication.")
        jobs = [dict(r) for r in conn.execute("SELECT * FROM jobs WHERE status = 'candidate'")]
        index = {"a": "Tableau dashboards and SQL reporting in Power BI"}
        kept = prefilter.run(conn, jobs, index, {"prefilter": {"enabled": True}, "tracks": {"main": {"prefilter_min": 0.15}}})
        self.assertEqual([j["id"] for j in kept], [hit])
        self.assertEqual(conn.execute("SELECT status FROM jobs WHERE id = ?", (miss,)).fetchone()[0], "screened_out")


class Sites(unittest.TestCase):
    def test_ats_detection(self):
        self.assertEqual(submit.ats_of("https://wd1.myworkdaysite.com/recruiting/fmr/x"), "workday")
        self.assertEqual(submit.ats_of("https://jobs.dropbox.com/listing/1?gh_jid=1", "greenhouse"), "greenhouse")
        self.assertEqual(submit.ats_of("https://jobs.ashbyhq.com/ramp/abc"), "ashbyhq")
        self.assertIn("ashbyhq", submit.SUPPORTED)
        self.assertIn("greenhouse", submit.SUPPORTED)


class Inbox(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(inbox.classify("Acme - Thank you", "we decided that we will not move forward with your application"), "declined")
        self.assertEqual(inbox.classify("Thank you for applying to Acme", "We received it."), "received")
        self.assertEqual(inbox.classify("Video Interview: Data Analyst", "Please pick a time"), "interview")
        self.assertEqual(inbox.classify("Verify your email", "Click to verify your email address"), "verify")
        self.assertEqual(inbox.classify("Your security code", "Your security code is 482913"), "code")

    def test_record_matches_job_and_marks_decline(self):
        conn = fresh_db()
        job = add(conn, submitted_at=iso(10))
        kind = inbox.record(conn, mail("Acme Talent <acme@myworkday.com>", "Your application at Acme Pharma",
                                       "Unfortunately, we will not be moving forward."))
        self.assertEqual(kind, "declined")
        self.assertEqual(conn.execute("SELECT status_reason FROM jobs WHERE id = ?", (job,)).fetchone()[0], "Not selected by employer")
        self.assertTrue(conn.execute("SELECT 1 FROM events WHERE job_id = ? AND kind = 'employer_declined'", (job,)).fetchone())
        self.assertIsNone(inbox.record(conn, mail("Acme Talent <acme@myworkday.com>", "Your application at Acme Pharma",
                                                  "Unfortunately, we will not be moving forward.")))  # seen before

    def test_unrelated_mail_ignored(self):
        conn = fresh_db()
        add(conn)
        self.assertIsNone(inbox.record(conn, mail("Bank <offers@bank.com>", "Thanks for applying", "Your card application.")))

    def test_verify_link_only_for_known_sites(self):
        self.assertTrue(inbox.find_link("Go to https://acme.wd1.myworkdayjobs.com/x/verify?token=1 now"))
        self.assertIsNone(inbox.find_link("Go to https://evil.example.com/verify?token=1"))
        self.assertEqual(inbox.find_code("Your code", "Your security code is: 482913."), "482913")


class FollowUps(unittest.TestCase):
    def test_due_after_7_days_until_answered(self):
        conn = fresh_db()
        old = add(conn, submitted_at=iso(8))
        add(conn, submitted_at=iso(3))
        answered = add(conn, submitted_at=iso(9))
        db.log_event(conn, answered, "employer_declined")
        due = outreach.due(conn)
        self.assertEqual([d["id"] for d in due], [old])
        self.assertEqual(due[0]["nudge"], 1)
        db.log_event(conn, old, "followup_sent")
        self.assertEqual(outreach.due(conn), [])

    def test_contacts_note_fits_linkedin(self):
        c = outreach.contacts({"employer": "A Very Long Employer Name Incorporated", "title": "Senior Associate " * 6, "screen": None})
        self.assertLessEqual(len(c["note"]), 300)
        self.assertTrue(all(u.startswith("https://") for _, u in c["links"]))


class Decisions(unittest.TestCase):
    def test_extras_and_followups_recorded_status_unchanged(self):
        conn = fresh_db()
        job = add(conn, submitted_at=iso(9))
        path = Path(tempfile.mkdtemp()) / "decisions.json"
        path.write_text(json.dumps({str(job): {"decision": "debrief", "reason": "They asked about SQL.", "at": iso()}}))
        from unittest import mock
        with mock.patch.object(decisions, "FILE", path), mock.patch.object(decisions.db, "connect", return_value=conn):
            decisions.main()
        row = conn.execute("SELECT kind, notes FROM extras WHERE job_id = ?", (job,)).fetchone()
        self.assertEqual((row["kind"], row["notes"]), ("debrief", "They asked about SQL."))
        self.assertEqual(conn.execute("SELECT status FROM jobs WHERE id = ?", (job,)).fetchone()[0], "submitted")


class Discover(unittest.TestCase):
    def test_slugs_and_links(self):
        self.assertIn("veevasystems", discover.slugs("Veeva Systems, Inc."))
        html = 'x <a href="https://acme.wd1.myworkdayjobs.com/en-US/External/job/1">'
        found = [make(m) for pattern, make in discover.LINKS for m in pattern.finditer(html)]
        self.assertIn(("workday", "acme.wd1.myworkdayjobs.com|acme|External"), found)


class SalesRule(unittest.TestCase):
    def test_excluded_in_every_track(self):
        from jobhunter import filters
        config = {"scout": {"title_exclude_always": ["customer success", "solutions engineer*"]},
                  "tracks": {"main": {"title_include": ["manager", "engineer"], "title_exclude": []}}}
        self.assertIsNone(filters.track_verdict("Customer Success Manager", config)[0])
        self.assertIsNone(filters.track_verdict("Senior Solutions Engineer", config)[0])


class Insights(unittest.TestCase):
    def test_too_early_and_bands(self):
        conn = fresh_db()
        job = add(conn, fit_score=80)
        db.log_event(conn, job, "submitted")
        built = insights.build(conn)
        self.assertEqual(built["outcomes"]["fit"][0]["group"], "75+")
        self.assertIn("Too early", built["fit_predicts"])


if __name__ == "__main__":
    unittest.main()
