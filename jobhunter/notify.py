"""Notes from Job Hunter: the dashboard is where Job Hunter talks to you; this is the quiet nudge to look at it.

After each nightly run, if something new needs you (a question on an application, a form ready to submit,
applications to approve, an employer email, a step that failed), one short note goes into a folder called
"Job Hunter" in your own mailbox. At most one note per run, and none when nothing is new.

The note is written over the same IMAP connection the inbox reader uses (python -m jobhunter.inbox setup): it is
placed straight into that folder. Nothing goes through a mail server, nobody else gets it, and it never lands in
your main inbox. Plain code writes it: no AI call.

Setup (once):  .venv\\Scripts\\python -m jobhunter.notify setup   (creates the folder and leaves a welcome note)
Run:           .venv\\Scripts\\python -m jobhunter.notify [--failed step1,step2] [--test]
"""
import argparse
import imaplib
import sys
import time
from datetime import date
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from jobhunter import db, inbox
from jobhunter.local import PORT

FOLDER = "Job Hunter"
DASHBOARD = f"run python -m jobhunter.local in the Job Hunter folder (it opens http://127.0.0.1:{PORT})"
FOOTER = (f"Open the dashboard: {DASHBOARD}.\n\n"
          "Job Hunter wrote this note on your own computer, straight into this folder. It isn't sent through any "
          "mail server and nobody else gets it.")
SCHEMA = "CREATE TABLE IF NOT EXISTS notices (key TEXT PRIMARY KEY, at TEXT NOT NULL);"
SHOW = 5  # items listed per section
SHORT = {"Questions": ("question", "questions"), "Ready": ("ready to submit", "ready to submit"),
         "New": ("to approve", "to approve"), "Emails": ("employer email", "employer emails"),
         "Nightly": ("run problem", "run problem")}


def _latest_event(conn, job_id, kind):
    row = conn.execute("SELECT MAX(id) FROM events WHERE job_id = ? AND kind = ?", (job_id, kind)).fetchone()
    return row[0] or 0


def news(conn, failed=()):
    """What needs you and hasn't been in a note yet: [(section, line, key)]."""
    conn.executescript(SCHEMA)
    told = {r[0] for r in conn.execute("SELECT key FROM notices")}
    items = []
    for status, section in (("needs_you", "Questions for you (the application waits until you answer)"),
                            ("ready", "Ready to submit (filled up to the Review page)"),
                            ("prepared", "New applications to approve")):
        for j in conn.execute("SELECT id, employer, title, status_reason FROM jobs WHERE status = ? ORDER BY rank_score DESC",
                              (status,)):
            key = f"event:{_latest_event(conn, j['id'], status)}:{status}:{j['id']}"
            line = f"{' '.join(j['title'].split())} at {j['employer']}"
            if status == "needs_you" and j["status_reason"]:
                line += f" ({j['status_reason']})"
            items.append((section, line, key))
    try:
        for m in conn.execute("SELECT id, kind, subject, sender FROM inbox WHERE kind IN ('interview', 'declined') "
                              "AND datetime(at) >= datetime('now', '-3 days') ORDER BY id"):
            label = "Interview request?" if m["kind"] == "interview" else "Not selected:"
            items.append(("Emails from employers", f"{label} {m['subject'] or m['sender']}", f"inbox:{m['id']}"))
    except Exception:
        pass  # the inbox reader was never set up
    if failed:
        items.append(("Nightly run problems", f"steps that failed: {', '.join(failed)} "
                      f"(details in data/logs/nightly-{date.today().isoformat()}.log)", f"failed:{date.today()}"))
    return [i for i in items if i[2] not in told]


def compose(items):
    sections = {}
    for section, line, _ in items:
        sections.setdefault(section, []).append(line)
    parts = []
    for s, lines in sections.items():
        one, many = SHORT[s.split()[0]]
        parts.append(one if s.startswith("Nightly") else f"{len(lines)} {one if len(lines) == 1 else many}")
    subject = "Job Hunter: " + ", ".join(parts)
    body = ["Job Hunter needs you on the dashboard.", ""]
    for section, lines in sections.items():
        body.append(section + ":")
        body += [f"- {line}" for line in lines[:SHOW]]
        if len(lines) > SHOW:
            body.append(f"- and {len(lines) - SHOW} more")
        body.append("")
    return subject, "\n".join(body) + "\n" + FOOTER


def _connect():
    secret = inbox.stored_secret()
    if not secret:
        return None
    box = imaplib.IMAP4_SSL(inbox.host(), timeout=60)
    box.login(inbox.account(), secret)
    return box


def _folder(box):
    """Create the folder (a label in Gmail) if it isn't there yet."""
    typ, listing = box.list()
    names = b"\n".join(x for x in listing if x).decode("utf-8", "replace")
    if f'"{FOLDER}"' not in names and f" {FOLDER}" not in names:
        box.create(f'"{FOLDER}"')


def deliver(subject, text):
    """Put one unread note into the Job Hunter folder. Returns False when email isn't set up."""
    box = _connect()
    if not box:
        return False
    try:
        _folder(box)
        me = inbox.account()
        msg = EmailMessage()
        msg["From"], msg["To"] = f"Job Hunter <{me}>", me
        msg["Subject"], msg["Date"], msg["Message-ID"] = subject, formatdate(localtime=True), make_msgid("jobhunter")
        msg.set_content(text)
        typ, data = box.append(f'"{FOLDER}"', "", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
        if typ != "OK":
            raise RuntimeError(f"the mail server refused the note: {data}")
        return True
    finally:
        box.logout()


WELCOME = """Hello from Job Hunter.

This folder is where Job Hunter leaves you a short note when something needs you: a question on an
application, a form ready to submit, applications to approve, an email from an employer, or a nightly run
that had a problem. At most one note per night, and none when nothing is new.

The dashboard is where you answer: {dashboard}. Job Hunter never submits an application, replies to anyone
or sends email on your behalf. It waits for you there.

Want a phone notification for these notes? In the Gmail app: Settings > your account > Manage labels >
Job Hunter > Label notifications (other mail apps have a similar per-folder setting). Leave it off if
you'd rather check the folder yourself.

This note was written by Job Hunter on your own computer, straight into this folder. It isn't sent through
any mail server and nobody else gets it."""


def setup():
    if not inbox.stored_secret():
        print("Job Hunter writes its notes with the same email app password the inbox reader uses. Setting that up first.")
        inbox.setup()
    if deliver("Job Hunter: notes will arrive in this folder", WELCOME.format(dashboard=DASHBOARD)):
        print(f'Done: a "{FOLDER}" folder is in your mailbox, with a welcome note. The nightly run adds a note there '
              "when something needs you.")


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("action", nargs="?", default="send", choices=["send", "setup"])
    parser.add_argument("--failed", default="", help="nightly steps that failed, comma separated")
    parser.add_argument("--test", action="store_true", help="show the note without delivering or remembering it")
    args = parser.parse_args(argv)
    if args.action == "setup":
        return setup()
    conn = db.connect()
    items = news(conn, [s for s in args.failed.split(",") if s])
    if not items:
        print("notify: nothing new")
        return
    subject, text = compose(items)
    if args.test:
        print(subject, "\n\n" + text)
        return
    if not deliver(subject, text):
        print("notify: email notes not set up (python -m jobhunter.notify setup); the dashboard has everything")
        return
    conn.executemany("INSERT OR IGNORE INTO notices (key, at) VALUES (?, ?)", [(k, db.now()) for _, _, k in items])
    conn.commit()
    print(f"notify: note with {len(items)} item(s) delivered")


if __name__ == "__main__":
    sys.exit(main())
