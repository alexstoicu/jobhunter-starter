"""On-demand helpers, run only when you ask (dashboard button or command line). Each uses the AI once.

  cover     Cover letter for a prepared job, from the claim bank only (cited, number-checked), as .docx + .pdf
            in the job's folder. The Greenhouse/Ashby fillers attach it when the form has a cover-letter field.
  kit       Interview kit: company brief (web research with Claude Code; from the posting otherwise), likely questions with answer outlines, STAR stories
            built from claims, questions to ask, warning signs to check.
  debrief   After an interview: your notes -> what went well, gaps to close, a thank-you note draft.
  offer     Offer helper: the offer vs the wage table and your floor, a counter figure, a negotiation script,
            and questions for the contract (not legal advice).

Outputs are saved in the tracker (table extras) and shown on the dashboard; files go to the job's folder.
Run: .venv\\Scripts\\python -m jobhunter.extras KIND --job ID [--notes TEXT]   or without arguments to
process the requests saved from the dashboard.
"""
import argparse
import json
import sys
from datetime import date
from pathlib import Path

import yaml

from jobhunter import PRIVATE, ai, db, filters, tailor, wages
from jobhunter.scout import load_settings

SCHEMA_TABLE = """
CREATE TABLE IF NOT EXISTS extras (
    id        INTEGER PRIMARY KEY,
    job_id    INTEGER REFERENCES jobs (id),
    kind      TEXT NOT NULL,        -- cover / kit / debrief / offer
    notes     TEXT,                 -- your input (interview notes, offer details)
    requested TEXT NOT NULL,
    done      TEXT,
    output    TEXT,                 -- JSON
    file      TEXT,
    error     TEXT
);
"""

CITED = {"type": "object", "required": ["text", "cites"], "additionalProperties": False,
         "properties": {"text": {"type": "string"}, "cites": {"type": "array", "items": {"type": "string"}}}}

COVER_SCHEMA = {"type": "object", "required": ["greeting", "paragraphs", "closing"], "additionalProperties": False,
                "properties": {"greeting": {"type": "string"}, "paragraphs": {"type": "array", "items": CITED},
                               "closing": {"type": "string"}}}
COVER_SYSTEM = """You write a one-page cover letter for one job, using ONLY the candidate's claim bank. Return JSON only.
- 3 or 4 paragraphs, 250-350 words in all. Plain, specific, confident; no clichés ("I am writing to express"),
  no flattery, no exclamation marks.
- Paragraph 1: the role and the single strongest reason he fits. Middle: 2-3 concrete matches between the job's
  needs and claims. Last: what he would bring in the first months, and a short close.
- Every factual statement about the candidate must come from the claims you cite in that paragraph's "cites"
  (claim IDs). Never add numbers, tools, titles, employers or results the cited claims don't contain.
  Facts about the employer may only come from the job text given.
- greeting: "Dear Hiring Team," unless the job text names the hiring manager. closing: "Sincerely,"."""

KIT_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["company", "questions", "stories", "ask_them", "check"],
    "properties": {
        "company": {"type": "object", "additionalProperties": False, "required": ["summary", "recent", "angle", "sources"],
                    "properties": {"summary": {"type": "string"}, "recent": {"type": "array", "items": {"type": "string"}},
                                   "angle": {"type": "string"}, "sources": {"type": "array", "items": {"type": "string"}}}},
        "questions": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                      "required": ["question", "why", "outline", "cites"],
                      "properties": {"question": {"type": "string"}, "why": {"type": "string"},
                                     "outline": {"type": "string"}, "cites": {"type": "array", "items": {"type": "string"}}}}},
        "stories": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                    "required": ["title", "situation", "action", "result", "fits", "cites"],
                    "properties": {k: {"type": "string"} for k in ("title", "situation", "action", "result", "fits")}
                    | {"cites": {"type": "array", "items": {"type": "string"}}}}},
        "ask_them": {"type": "array", "items": {"type": "string"}},
        "check": {"type": "array", "items": {"type": "string"}},
    }}
KIT_SYSTEM = """You prepare a candidate for an interview. Return JSON only.
- company: research the employer on the web if you can search (a few searches; otherwise use the job text only and say so): what it does, recent news (last 12 months), and
  the angle this candidate should take. List the URLs you used in sources. Say plainly when you found little.
- questions: 10-12 likely questions for THIS role (technical, behavioral, motivation), why each is likely, and
  an answer outline built only from the cited claims.
- stories: 5-6 STAR stories from the claims (situation, action, result), each with the questions it fits.
  Results and numbers only as the cited claims state them; never invent outcomes.
- ask_them: 5 sharp questions for the interviewer. check: warning signs to look into (turnover, reviews,
  layoffs, funding), each phrased as something to verify, not as fact."""

DEBRIEF_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["went_well", "gaps", "next_round", "thank_you"],
                  "properties": {"went_well": {"type": "array", "items": {"type": "string"}},
                                 "gaps": {"type": "array", "items": {"type": "string"}},
                                 "next_round": {"type": "array", "items": {"type": "string"}},
                                 "thank_you": {"type": "string"}}}
DEBRIEF_SYSTEM = """You help a candidate debrief right after an interview. From his notes: what went well, gaps to
close before the next round (with a claim from his bank to use for each, where one fits), what the next round
will probably cover, and a short thank-you email (under 150 words) that mentions one specific moment from the
conversation. Return JSON only. Use only facts from his notes and his claim bank."""

OFFER_SCHEMA = {"type": "object", "additionalProperties": False,
                "required": ["assessment", "counter", "script", "contract_questions", "watch"],
                "properties": {"assessment": {"type": "string"}, "counter": {"type": "number"},
                               "script": {"type": "string"},
                               "contract_questions": {"type": "array", "items": {"type": "string"}},
                               "watch": {"type": "array", "items": {"type": "string"}}}}
OFFER_SYSTEM = """You help a candidate respond to a job offer. Return JSON only. Not legal advice; say so once in
assessment. Compare the offer with the market wages given and his salary floor; propose a counter figure (annual
USD) that is defensible from the market data and his experience; write a short, polite negotiation script he can
say or email; list questions to ask about the contract (non-compete, probation, bonus terms, relocation payback,
benefits start, PTO); and items to watch. Never advise accepting or declining: he decides."""


def ensure_table(conn):
    conn.executescript(SCHEMA_TABLE)


def _bank():
    with open(PRIVATE / "claims.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _job_text(job):
    s = filters.extract_sections(job.get("description") or "", limit=4000)
    return (f"JOB: {' '.join(job['title'].split())} at {job['employer']} ({job.get('location') or ''})\n"
            f"Duties:\n{s['duties'] or ''}\nRequirements:\n{s['requirements'] or ''}")


def _check_cited(items, index):
    """Drop cites that don't exist; for cited text, flag numbers the claims don't contain. Returns problems."""
    problems = []
    for item in items:
        item["cites"] = [c for c in item["cites"] if c in index]
        text = item.get("text") or item.get("outline") or " ".join(item.get(k, "") for k in ("situation", "action", "result"))
        extra = tailor.new_numbers(text, [index[c] for c in item["cites"]])
        if extra:
            problems.append(f"numbers not in the claims: {', '.join(extra)} in \"{text[:60]}\"")
    return problems


def cover(conn, job, notes=None):
    bank = _bank()
    index, _ = tailor.claims_index(bank)
    prompt = f"CLAIM BANK\n{tailor.bank_text(bank)}\n\n{_job_text(job)}"
    out = ai.run(conn, "cover", COVER_SYSTEM, prompt, COVER_SCHEMA, model="everyday")
    problems = _check_cited(out["paragraphs"], index)
    if problems:  # one retry with the problems named, then paragraphs that still add numbers are dropped
        out = ai.run(conn, "cover", COVER_SYSTEM, prompt + "\n\nFIX THESE (use only the claims' own numbers):\n"
                     + "\n".join(problems), COVER_SCHEMA, model="everyday")
        out["paragraphs"] = [p for p in out["paragraphs"] if not _check_cited([p], index)]
    folder = Path(job["resume_dir"]) if job.get("resume_dir") else tailor.APPLICATIONS / f"{date.today()}_{job['id']}_{tailor.slug(job['employer'])}"
    folder.mkdir(parents=True, exist_ok=True)
    docx_path = folder / "cover_letter.docx"
    render_letter(out, bank["header"], job, docx_path)
    from docx2pdf import convert
    convert(str(docx_path), str(folder / "cover_letter.pdf"))
    out["text"] = "\n\n".join([out["greeting"]] + [p["text"] for p in out["paragraphs"]] + [out["closing"], bank["header"]["name"]])
    return out, str(folder / "cover_letter.pdf")


def render_letter(letter, header, job, path):
    from docx import Document
    from docx.shared import Pt
    doc = Document()
    style = doc.styles["Normal"]
    style.font.name, style.font.size = "Calibri", Pt(11)
    for line in (header["name"], " | ".join(str(header[k]) for k in ("location", "phone", "email") if header.get(k))):
        doc.add_paragraph(line)
    doc.add_paragraph(date.today().strftime("%B %d, %Y").replace(" 0", " "))
    doc.add_paragraph(f"{job['employer']}\nRe: {' '.join(job['title'].split())}")
    doc.add_paragraph(letter["greeting"])
    for p in letter["paragraphs"]:
        doc.add_paragraph(p["text"])
    doc.add_paragraph(f"{letter['closing']}\n{header['name']}")
    doc.save(str(path))


def kit(conn, job, notes=None):
    bank = _bank()
    index, _ = tailor.claims_index(bank)
    prompt = f"CLAIM BANK\n{tailor.bank_text(bank)}\n\n{_job_text(job)}\n\nEMPLOYER: {job['employer']}"
    out = ai.run(conn, "kit", KIT_SYSTEM, prompt, KIT_SCHEMA, model="everyday", timeout=900, research=True)
    out["claim_problems"] = _check_cited(out["questions"], index) + _check_cited(out["stories"], index)
    return out, None


def debrief(conn, job, notes):
    if not notes:
        raise ValueError("a debrief needs your interview notes")
    bank = _bank()
    prompt = f"CLAIM BANK\n{tailor.bank_text(bank)}\n\n{_job_text(job)}\n\nMY NOTES FROM THE INTERVIEW\n{notes}"
    return ai.run(conn, "debrief", DEBRIEF_SYSTEM, prompt, DEBRIEF_SCHEMA, model="everyday"), None


def offer(conn, job, notes):
    if not notes:
        raise ValueError("the offer helper needs the offer details (pay, bonus, benefits, start date)")
    _, profile, _ = load_settings()
    market = wages.as_text(wages.load())
    prompt = (f"{_job_text(job)}\n\nOFFER DETAILS (from the candidate)\n{notes}\n\nSALARY FLOOR: {profile['salary_floor_usd']} USD\n"
              f"\nMARKET WAGES\n{market}\n\nCANDIDATE SUMMARY\n" + "\n".join(s["text"] for s in _bank()["summary"]))
    return ai.run(conn, "offer", OFFER_SYSTEM, prompt, OFFER_SCHEMA, model="everyday"), None


KINDS = {"cover": cover, "kit": kit, "debrief": debrief, "offer": offer}


def request(conn, job_id, kind, notes=None):
    ensure_table(conn)
    conn.execute("INSERT INTO extras (job_id, kind, notes, requested) VALUES (?, ?, ?, ?)", (job_id, kind, notes, db.now()))


def run_one(conn, row):
    job = dict(conn.execute("SELECT * FROM jobs WHERE id = ?", (row["job_id"],)).fetchone())
    try:
        out, file = KINDS[row["kind"]](conn, job, row["notes"])
        conn.execute("UPDATE extras SET done = ?, output = ?, file = ?, error = NULL WHERE id = ?",
                     (db.now(), json.dumps(out), file, row["id"]))
        db.log_event(conn, job["id"], f"extra_{row['kind']}", file or "saved")
        print(f"{row['kind']} for {job['id']} {job['employer']}: done")
    except Exception as e:
        conn.execute("UPDATE extras SET done = ?, error = ? WHERE id = ?", (db.now(), str(e)[:500], row["id"]))
        print(f"{row['kind']} for {job['id']} failed: {e}", file=sys.stderr)
    conn.commit()


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("kind", nargs="?", choices=sorted(KINDS))
    parser.add_argument("--job", type=int)
    parser.add_argument("--notes", help="interview notes (debrief) or offer details (offer)")
    args = parser.parse_args(argv)
    conn = db.connect()
    ensure_table(conn)
    if args.kind:
        if not args.job:
            parser.error("--job is needed")
        request(conn, args.job, args.kind, args.notes)
        conn.commit()
    pending = conn.execute("SELECT * FROM extras WHERE done IS NULL ORDER BY id").fetchall()
    for row in pending:
        run_one(conn, row)
    if not pending:
        print("no requests")


if __name__ == "__main__":
    main()
