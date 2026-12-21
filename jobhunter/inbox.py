"""Inbox: read job-search email (over IMAP, read-only; Gmail by default, any IMAP mailbox in config.yaml inbox) and record what it says. Never sends, replies or deletes.

Each new message is sorted by plain rules into: verify (confirm-your-email links), code (security codes),
received (application confirmation), declined, interview, or other recruiter mail; matched to a job by
employer name; and stored in the tracker (table inbox). Then:
  received / declined / interview -> an event on the job (declined also marks it "Not selected by employer")
  verify  -> the link is opened by the Submitter's browser on its next run (known application sites only)
  code    -> wait_for_code() hands it to a filler that is waiting for it
Everything shows in the dashboard's Inbox section.

Setup (once): Google Account -> Security -> 2-Step Verification on -> App passwords -> create one named
JobHunter, then:  .venv\\Scripts\\python -m jobhunter.inbox setup   (stored in Windows Credential Manager,
never in a file). Run: .venv\\Scripts\\python -m jobhunter.inbox [--days N]
"""
import argparse
import email
import email.header
import email.utils
import getpass
import html
import imaplib
import re
import sys
import time
from datetime import datetime, timedelta, timezone

from jobhunter import db

SERVICE = "jobhunter-starter-imap"


def host():
    import yaml
    from jobhunter import ROOT
    with open(ROOT / "config.yaml", encoding="utf-8") as f:
        return ((yaml.safe_load(f) or {}).get("inbox") or {}).get("imap_host") or "imap.gmail.com"

SCHEMA = """
CREATE TABLE IF NOT EXISTS inbox (
    id       INTEGER PRIMARY KEY,
    msgid    TEXT UNIQUE,                  -- Message-ID header
    at       TEXT NOT NULL,                -- when the email was sent (UTC ISO)
    sender   TEXT,
    subject  TEXT,
    kind     TEXT NOT NULL,                -- verify / code / received / declined / interview / other
    job_id   INTEGER REFERENCES jobs (id),
    link     TEXT,                         -- verification link
    code     TEXT,                         -- security code
    snippet  TEXT,
    handled  TEXT                          -- when acted on (link opened, event recorded)
);
"""

# Sites whose verification links the Submitter may open by itself.
VERIFY_HOSTS = ("myworkdayjobs.com", "myworkday.com", "myworkdaysite.com", "greenhouse.io", "lever.co", "ashbyhq.com",
                "icims.com", "smartrecruiters.com", "successfactors.com", "successfactors.eu", "taleo.net",
                "ultipro.com", "ukg.com", "phenom.com", "jobvite.com", "oraclecloud.com")
ATS_SENDERS = VERIFY_HOSTS + ("greenhouse-mail.io",)

RULES = [  # first match wins; checked on subject + body, lowercased
    ("code", r"\b(security|verification|one[- ]time|confirmation) code\b|\bcode to (verify|confirm|continue)\b"),
    ("verify", r"verify your (email|account|address)|confirm your (email|account|address)|activate your account|"
               r"email verification|complete your (account|registration)"),
    ("declined", r"not (be )?(moving|move|going|proceed(ing)?) forward|not to (move|proceed) forward|decided (not )?to (move|proceed|pursue) (forward )?with other|"
                 r"other candidates (whose|who)|will not be (moving|proceeding)|position has been filled|"
                 r"no longer (being )?consider|regret to inform|unable to offer you|not selected|"
                 r"we have decided to pursue|unfortunately,? (we|after careful)"),
    ("interview", r"\binterview\b|phone screen|schedule (a|some) time|your availability|availab(le|ility) to (chat|speak|talk)|"
                  r"next steps? in (the|our) (process|hiring)|would like to (speak|talk|chat|meet) with you"),
    ("received", r"thank(s| you) for (applying|your application|your interest)|application (has been |was )?received|"
                 r"we('ve| have) received your application|application (has been )?submitted|successfully applied"),
]

CODE = re.compile(r"(?:code|passcode)\b[^0-9]{0,40}?\b((?=[A-Z0-9]*[0-9])[A-Z0-9]{4,10})\b|\b([0-9]{6})\b", re.I)  # a code has a digit
LINK = re.compile(r"https?://[^\s\"'<>)\]]+")


def ensure_table(conn):
    conn.executescript(SCHEMA)


def stored_secret():
    import keyring
    return keyring.get_password(SERVICE, "gmail")


def account():
    from jobhunter.answers import load_bank
    from jobhunter.workday import _get
    return _get(load_bank(), "contact.email")


def connect_imap():
    secret = stored_secret()
    if not secret:
        return None
    box = imaplib.IMAP4_SSL(host(), timeout=60)
    box.login(account(), secret)
    box.select("INBOX", readonly=True)  # never changes read/unread state
    return box


def _decode(value):
    parts = email.header.decode_header(value or "")
    return "".join(p.decode(enc or "utf-8", "replace") if isinstance(p, bytes) else p for p, enc in parts)


def body_text(msg):
    plain, markup = [], []
    for part in msg.walk() if msg.is_multipart() else [msg]:
        kind = part.get_content_type()
        if kind not in ("text/plain", "text/html") or part.get_filename():
            continue
        payload = part.get_payload(decode=True) or b""
        text = payload.decode(part.get_content_charset() or "utf-8", "replace")
        (plain if kind == "text/plain" else markup).append(text)
    if plain:
        return "\n".join(plain)
    raw = "\n".join(markup)
    links = " ".join(re.findall(r'href="([^"]+)"', raw))  # keep the links the text version would have shown
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
    return html.unescape(re.sub(r"<[^>]+>", " ", text)) + "\n" + html.unescape(links)


def classify(subject, body):
    text = f"{subject}\n{body}".lower()
    for kind, pattern in RULES:
        if re.search(pattern, text):
            return kind
    return "other"


def _host_in(host, hosts):
    return any(host == h or host.endswith("." + h) for h in hosts)


def find_link(body):
    for url in LINK.findall(body):
        host = re.sub(r"^https?://", "", url).split("/")[0].lower()
        if _host_in(host, VERIFY_HOSTS) and re.search(r"verif|confirm|activat|token|code", url, re.I):
            return url.rstrip(".,;")
    return None


def find_code(subject, body):
    m = CODE.search(f"{subject}\n{body}")
    return (m.group(1) or m.group(2)) if m else None


def match_job(conn, sender, subject, body):
    """The open job whose employer is named in the email; the most recently submitted when several."""
    text = f"{sender}\n{subject}\n{body[:4000]}".lower()
    rows = conn.execute("""SELECT id, employer FROM jobs WHERE status IN ('submitted', 'ready', 'needs_you', 'approved',
                           'submit_confirmed', 'prepared') ORDER BY submitted_at DESC NULLS LAST, prepared_at DESC""").fetchall()
    for r in rows:
        name = re.sub(r"\b(inc|llc|ltd|corp|corporation|company|co|plc|gmbh|group|holdings)\b\.?", "", r["employer"].lower())
        name = re.sub(r"[^a-z0-9& ]", " ", name).strip()
        if len(name) >= 3 and re.search(r"\b" + re.escape(name) + r"\b", text):
            return r["id"]
    return None


def is_job_mail(sender, job_id):
    """Only job-search email is kept: from an application site, or naming an employer you applied to."""
    host = (email.utils.parseaddr(sender)[1].split("@")[-1] or "").lower()
    return _host_in(host, ATS_SENDERS) or job_id is not None


def record(conn, msg):
    """Store one message and act on it. Returns its kind, or None (not job mail, or seen before)."""
    msgid = msg.get("Message-ID") or f"{msg.get('Date')}|{msg.get('From')}|{msg.get('Subject')}"
    if conn.execute("SELECT 1 FROM inbox WHERE msgid = ?", (msgid,)).fetchone():
        return None
    sender, subject = _decode(msg.get("From")), _decode(msg.get("Subject"))
    body = body_text(msg)
    kind = classify(subject, body)
    job_id = match_job(conn, sender, subject, body)
    if not is_job_mail(sender, job_id):
        return None
    sent = email.utils.parsedate_to_datetime(msg.get("Date")) if msg.get("Date") else datetime.now(timezone.utc)
    if sent.tzinfo is None:
        sent = sent.replace(tzinfo=timezone.utc)
    link = find_link(body) if kind == "verify" else None
    code = find_code(subject, body) if kind == "code" else None
    snippet = re.sub(r"\s+", " ", body).strip()[:300]
    conn.execute("""INSERT INTO inbox (msgid, at, sender, subject, kind, job_id, link, code, snippet)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                 (msgid, sent.astimezone(timezone.utc).isoformat(timespec="seconds"), sender, subject, kind, job_id, link, code, snippet))
    if job_id and kind in ("received", "declined", "interview"):
        event = {"received": "employer_received", "declined": "employer_declined", "interview": "interview_request"}[kind]
        db.log_event(conn, job_id, event, f"email: {subject[:120]}")
        reason = {"declined": "Not selected by employer", "interview": "Interview request? Check your email"}.get(kind)
        if reason:
            conn.execute("UPDATE jobs SET status_reason = ? WHERE id = ? AND status = 'submitted'", (reason, job_id))
        conn.execute("UPDATE inbox SET handled = ? WHERE msgid = ?", (db.now(), msgid))
    return kind


def fetch(box, since):
    """Messages since a date. A Gmail search narrows it to likely job mail before anything is downloaded."""
    words = "application OR applying OR interview OR verify OR confirm OR code OR candidate OR position OR recruiting OR talent OR careers OR hiring"
    status, data = box.search(None, "X-GM-RAW", f'"after:{since:%Y/%m/%d} ({words})"')
    if status != "OK":
        status, data = box.search(None, "SINCE", f"{since:%d-%b-%Y}")
    for num in data[0].split()[-300:]:
        status, parts = box.fetch(num, "(BODY.PEEK[])")  # PEEK: stays unread
        if status == "OK" and parts and isinstance(parts[0], tuple):
            yield email.message_from_bytes(parts[0][1])


def wait_for_code(senders, minutes=4):
    """Poll the inbox for a fresh security code from one of `senders` (parts of the From address)."""
    box = connect_imap()
    if not box:
        return None
    started = datetime.now(timezone.utc) - timedelta(minutes=2)
    deadline = time.time() + minutes * 60
    try:
        while time.time() < deadline:
            box.noop()
            for msg in fetch(box, started.date()):
                sent = email.utils.parsedate_to_datetime(msg.get("Date"))
                sender = _decode(msg.get("From")).lower()
                if sent >= started and any(s in sender for s in senders):
                    code = find_code(_decode(msg.get("Subject")), body_text(msg))
                    if code:
                        return code
            time.sleep(15)
    finally:
        box.logout()
    return None


def pending_links(conn, days=3):
    ensure_table(conn)
    return conn.execute("""SELECT id, link FROM inbox WHERE kind = 'verify' AND link IS NOT NULL AND handled IS NULL
                           AND at >= datetime('now', ?)""", (f"-{days} day",)).fetchall()


def open_links(conn, context):
    """Open waiting verification links in the Submitter's browser profile (called by submit.py)."""
    opened = 0
    for r in pending_links(conn):
        page = context.new_page()
        try:
            page.goto(r["link"], wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(5000)
            conn.execute("UPDATE inbox SET handled = ? WHERE id = ?", (db.now(), r["id"]))
            opened += 1
        except Exception as e:
            print(f"verification link {r['id']} failed: {str(e).splitlines()[0][:120]}", file=sys.stderr)
        finally:
            page.close()
    conn.commit()
    return opened


def setup():
    import keyring
    print("Paste the app password made for JobHunter (Gmail: Google Account > Security > App passwords). It stays hidden.")
    entered = getpass.getpass("Paste it here: ").replace(" ", "")
    if not entered:
        sys.exit("nothing entered")
    box = imaplib.IMAP4_SSL(host(), timeout=60)
    try:
        box.login(account(), entered)
    except imaplib.IMAP4.error as e:
        sys.exit(f"Gmail refused it: {e}. Check it, and that IMAP is on (Gmail settings > Forwarding and POP/IMAP).")
    box.logout()
    keyring.set_password(SERVICE, "gmail", entered)
    print("Saved in Windows Credential Manager. The nightly run now reads job email.")


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("action", nargs="?", default="read", choices=["read", "setup"])
    parser.add_argument("--days", type=int, default=3, help="look back this many days")
    args = parser.parse_args(argv)
    if args.action == "setup":
        return setup()
    conn = db.connect()
    ensure_table(conn)
    box = connect_imap()
    if not box:
        print("inbox not set up (run: python -m jobhunter.inbox setup)")
        return
    counts = {}
    try:
        for msg in fetch(box, (datetime.now(timezone.utc) - timedelta(days=args.days)).date()):
            kind = record(conn, msg)
            if kind:
                counts[kind] = counts.get(kind, 0) + 1
        conn.commit()
    finally:
        box.logout()
    print("inbox: " + (", ".join(f"{v} {k}" for k, v in sorted(counts.items())) or "nothing new"))


if __name__ == "__main__":
    main()
