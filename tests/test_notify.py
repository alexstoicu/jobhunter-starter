"""Notes in the mailbox's Job Hunter folder: one per run, only what's new, nothing when nothing is new.

No email is sent or written here. Run: .venv\\Scripts\\python -m unittest discover tests
"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jobhunter import db, inbox, notify


def fresh_db():
    conn = db.connect(Path(tempfile.mkdtemp()) / "t.db")
    inbox.ensure_table(conn)
    return conn


def add(conn, status, title, n):
    jid = conn.execute("""INSERT INTO jobs (source, employer, external_id, title, fingerprint, status, first_seen, last_seen,
                          url, rank_score) VALUES ('workday', 'Acme Pharma', ?, ?, 'f', ?, ?, ?, 'https://x', 1)""",
                       (str(n), title, status, db.now(), db.now())).lastrowid
    db.log_event(conn, jid, status, "test")
    return jid


class Notes(unittest.TestCase):
    def test_only_new_items_and_one_note(self):
        conn = fresh_db()
        add(conn, "needs_you", "Lab Analyst", 1)
        add(conn, "ready", "QC Chemist", 2)
        add(conn, "submitted", "Old Job", 3)  # nothing to do: not in the note
        items = notify.news(conn)
        subject, text = notify.compose(items)
        self.assertEqual(subject, "Job Hunter: 1 question, 1 ready to submit")
        self.assertIn("Lab Analyst at Acme Pharma", text)
        self.assertNotIn("Old Job", text)
        self.assertIn("isn't sent through any mail server", text)

        with mock.patch.object(notify, "deliver", return_value=True) as sent:
            with mock.patch.object(notify.db, "connect", return_value=conn):
                notify.main([])
                self.assertEqual(sent.call_count, 1)
                notify.main([])  # nothing new: no second note
                self.assertEqual(sent.call_count, 1)

    def test_a_new_question_on_the_same_job_is_news_again(self):
        conn = fresh_db()
        jid = add(conn, "needs_you", "Lab Analyst", 1)
        conn.executemany("INSERT INTO notices (key, at) VALUES (?, ?)", [(k, db.now()) for _, _, k in notify.news(conn)])
        self.assertEqual(notify.news(conn), [])
        db.log_event(conn, jid, "needs_you", "asked again")
        self.assertEqual(len(notify.news(conn)), 1)

    def test_failed_steps_reported(self):
        items = notify.news(fresh_db(), ["screen"])
        self.assertTrue(any("screen" in line for _, line, _ in items))

    def test_not_set_up_keeps_items_for_later(self):
        conn = fresh_db()
        add(conn, "ready", "QC Chemist", 1)
        with mock.patch.object(notify, "deliver", return_value=False), mock.patch.object(notify.db, "connect", return_value=conn):
            notify.main([])
        self.assertEqual(len(notify.news(conn)), 1)  # nothing marked as told


if __name__ == "__main__":
    unittest.main()
