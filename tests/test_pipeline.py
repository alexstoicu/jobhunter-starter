"""Checks on the pipeline's own logic, using the templates' made-up person; no network and no AI calls.

Run: .venv\\Scripts\\python -m unittest discover tests
"""
import io
import json
import shutil
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import yaml

from jobhunter import ROOT, ai, audit, claims, db, filters, publish, scout, screen, setup, stale, tailor

NOW = datetime.now(timezone.utc)
iso = lambda days=0: (NOW - timedelta(days=days)).isoformat(timespec="seconds")
template = lambda name: yaml.safe_load((ROOT / "templates" / name).read_text(encoding="utf-8"))
PROFILE, BANK = template("profile.yaml"), template("claims.yaml")
CONFIG = {**yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8")), "tracks": template("tracks.yaml")["tracks"]}


def fresh_db():
    return db.connect(Path(tempfile.mkdtemp()) / "t.db")


def add(conn, **kw):
    row = {"source": "workday", "employer": "Acme", "external_id": str(conn.total_changes), "title": "Data Analyst", "fingerprint": "f",
           "status": "prepared", "first_seen": iso(5), "last_seen": iso(), "posted": iso(5)[:10], "url": "https://h/s/job/x/y",
           "track": "main", **kw}
    return conn.execute(f"INSERT INTO jobs ({','.join(row)}) VALUES ({','.join('?' * len(row))})", tuple(row.values())).lastrowid


def http_error(code, body=b""):
    return urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(body))


class Stale(unittest.TestCase):
    def run_stale(self, conn, check):
        settings = (CONFIG, PROFILE, [{"name": "Acme", "kind": "workday", "feed": "h|t|s"}])
        with mock.patch.object(stale.db, "connect", return_value=conn), mock.patch.object(stale, "load_settings", return_value=settings), \
                mock.patch.object(stale, "request_json", side_effect=check), mock.patch.object(stale.time, "sleep"), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            stale.main([])
        return {r["id"]: r["status"] for r in conn.execute("SELECT id, status FROM jobs")}

    def test_closing_and_expiry(self):
        c = fresh_db()
        listed, gone = add(c), add(c, last_seen=iso(3))
        old, old_picked = add(c, posted=iso(40)[:10]), add(c, posted=iso(40)[:10], picked_by="me")
        old_approved = add(c, posted=iso(40)[:10], status="approved")
        sent = add(c, posted=iso(40)[:10], status="submitted", last_seen=iso(30))
        got = self.run_stale(c, [http_error(404)])
        self.assertEqual([got[i] for i in (listed, gone, old, old_picked, old_approved, sent)],
                         ["prepared", "closed", "expired", "prepared", "approved", "submitted"])

    def test_not_closed_when_unsure(self):
        c = fresh_db()
        add(c)
        ids = [add(c, last_seen=iso(3)) for _ in range(3)]
        got = self.run_stale(c, [{"jobPostingInfo": {"posted": True}}, http_error(429), http_error(403, b"<html>blocked")])
        self.assertEqual([got[i] for i in ids], ["prepared"] * 3)

    def test_workday_taken_down(self):
        c = fresh_db()
        add(c)
        gone = add(c, last_seen=iso(3))
        self.assertEqual(self.run_stale(c, [http_error(403, b'{"errorCode": "S22"}')])[gone], "closed")


class Scouting(unittest.TestCase):
    def scan(self, conn, detail, **posting):
        posting = {"external_id": "1", "title": "Data Analyst", "location": "Columbus, OH", "url": "u", "posted": iso(), **posting}
        with mock.patch.dict(scout.KINDS, {"workday": (lambda f, t: [dict(posting)], detail)}), mock.patch.object(scout.time, "sleep"), \
                mock.patch.object(scout.geo, "drive", return_value=(10, 5)), redirect_stderr(io.StringIO()):
            scout.scout_employer(conn, {"name": "Acme", "kind": "workday", "feed": "f"}, CONFIG, PROFILE)
        return [(r["status"], r["status_reason"], r["track"]) for r in conn.execute("SELECT * FROM jobs")]

    def test_rate_limited_job_comes_back(self):
        c = fresh_db()
        self.assertEqual(self.scan(c, mock.Mock(side_effect=http_error(429))), [])
        self.assertEqual(self.scan(c, lambda f, p: {"description": "SQL work"}), [("candidate", None, "main")])

    def test_filters(self):
        detail = lambda f, p: {"description": "SQL and Tableau, stakeholder work. Pay: $40,000 - $50,000" if "low" in p["url"] else "SQL, stakeholder work"}
        for posting, want in (({"title": "Project Coordinator"}, ("candidate", None, "projects")),
                              ({"title": "Director, Analytics"}, ("filtered_out", "title: excluded role type or level", "main")),
                              ({"title": "Welder"}, ("filtered_out", "title: none of your title words", "main")),
                              ({"location": "Austin, TX"}, ("filtered_out", "location outside your area", "main")),
                              ({"location": "Remote - Germany"}, ("filtered_out", "location outside the US", "main")),
                              ({"location": "Remote, US"}, ("candidate", None, "main")),
                              ({"url": "low"}, ("filtered_out", "pay up to $50,000", "main"))):
            self.assertEqual(self.scan(fresh_db(), detail, **posting), [want], posting)


class Location(unittest.TestCase):
    def test_cities(self):
        city = lambda l: filters.resolve_location(l, PROFILE["location"])[1]
        for place, want in (("Columbus, OH", "Columbus, OH"), ("US-OH-Columbus /job/x", "Columbus, OH"), ("New-Albany, Ohio", "New Albany, OH"),
                            ("Westerville /job/Westerville/x", "Westerville, OH"), ("Boston, MA ; Dublin, OH", "Dublin, OH")):
            self.assertEqual(city(place), want, place)
        for other in ("Columbus, GA", "Columbus", "Dublin, Ireland", "Westerville, NE", "Cleveland, OH", "Columbus, GA ; Cleveland, OH"):
            self.assertIsNone(city(other), other)

    def test_code_that_is_a_word(self):
        area = {"name": "Indy", "state": "Indiana", "state_code": "IN", "cities": ["Lebanon"], "unique_cities": []}
        self.assertEqual(filters.resolve_location("Lebanon, IN", area)[1], "Lebanon, IN")
        self.assertIsNone(filters.resolve_location("offices in Lebanon", area)[1])


class Screening(unittest.TestCase):
    def test_prompt_and_schema(self):
        for track in CONFIG["tracks"].values():
            text = screen.system_prompt(BANK, PROFILE, {}, track)
            self.assertIn(track["name"], text)
            self.assertIn("$60,000", text)
            self.assertNotIn(BANK["header"]["email"], text)
            lanes = screen.schema_for(track)["properties"]["jobs"]["items"]["properties"]["lane"]["enum"]
            self.assertEqual(lanes, [*track["lanes"], "other"])

    def test_queue_respects_track_limits(self):
        c = fresh_db()
        for fit in (90, 80, 70, 40):
            add(c, status="candidate", fit_score=fit, rank_score=fit)
            add(c, status="candidate", fit_score=fit, rank_score=fit, track="projects")
        self.assertEqual(screen.queue_today(c, CONFIG), 3)  # 2 + 1 a day
        self.assertEqual(screen.queue_today(c, CONFIG), 0)

    def test_near_misses(self):
        c = fresh_db()
        hit = add(c, status="filtered_out", status_reason="commute 35 min", drive_min=35, city="Dublin, OH", title="Insights Lead")
        add(c, status="filtered_out", status_reason="commute 80 min", drive_min=80, city="Dublin, OH")
        add(c, status="filtered_out", status_reason="no lane keywords", location="Remote - US", title="Director, Analytics")
        self.assertEqual([m["id"] for m in audit.near_misses(c, CONFIG, PROFILE)], [hit])


class Resume(unittest.TestCase):
    SMALL = {"summary": [{"id": "sum.1", "text": "Builds SQL reports"}], "skills": {}, "roles": [], "education": []}

    def check(self, *answers):
        plan = {"summary": [{"text": "Expert in SQL", "cites": ["sum.1"]}, {"text": "Builds reports", "cites": ["sum.1"]}], "skills": [], "roles": [], "projects": []}
        with mock.patch.object(tailor.ai, "run", side_effect=[{"lines": a} for a in answers]):
            dropped, repaired = tailor.ai_check(None, plan, self.SMALL, "m")
        return [l["text"] for l in plan["summary"]], len(dropped), repaired

    def test_repair_then_drop(self):
        v = lambda k, ok: {"key": k, "ok": ok, "problem": "" if ok else "bad"}
        first, fix = [v("summary.0", False), v("summary.1", True)], [{"key": "summary.0", "text": "Builds SQL reports"}]
        self.assertEqual(self.check(first, fix, [v("summary.0", True)]), (["Builds SQL reports", "Builds reports"], 0, 1))
        self.assertEqual(self.check(first, fix, [v("summary.0", False)]), (["Builds reports"], 1, 0))
        self.assertEqual(self.check([v("summary.1", True)], [], ), (["Builds reports"], 1, 0))  # unchecked lines never pass

    def test_keywords(self):
        plan = {"keywords": [{"term": "SQL", "cites": ["sum.1"]}, {"term": "Reporting", "cites": ["sum.1"]}, {"term": "SAP", "cites": []}]}
        self.assertEqual(tailor.keyword_report(plan, self.SMALL, "Builds SQL reports"),
                         {"shown": ["SQL"], "supported_not_shown": ["Reporting"], "not_claimed": ["SAP"]})

    def test_invented_lines_go_and_every_role_stays(self):
        line = lambda text, *cites: {"text": text, "cites": list(cites)}
        plan = {"summary": [line("Data analyst.", "sum.1")], "skills": [{"label": "Tools", "items": [line("SQL", "sk.sql"), line("SAP", "sk.sap")]}],
                "roles": [{"id": "analytics", "mode": "full", "note": False, "bullets": [line(BANK["roles"][0]["bullets"][0]["text"], "analytics.1"),
                                                                                           line("Led a team of 50.", "retail.1")]}],
                "projects": [], "recognition": []}
        plan, problems = tailor.code_check(plan, BANK)
        self.assertEqual([r["id"] for r in plan["roles"]], ["analytics", "break", "retail"])
        self.assertEqual(len(plan["roles"][0]["bullets"]), 1)
        self.assertEqual(len(plan["skills"][0]["items"]), 1)
        path = Path(tempfile.mkdtemp()) / "r.docx"
        tailor.render_docx(plan, BANK, path, "Data Analyst")
        from docx import Document
        text = "\n".join(p.text for p in Document(str(path)).paragraphs)
        for wanted in ("Jordan Sample", "Career break", "Example State University", "Spanish"):
            self.assertIn(wanted, text)
        self.assertNotIn("Led a team", text)


class AI(unittest.TestCase):
    SCHEMA = {"type": "object", "required": ["lane", "score"], "properties": {
        "lane": {"enum": ["bi", "other"]}, "score": {"type": "integer", "minimum": 0, "maximum": 100},
        "tags": {"type": "array", "maxItems": 2, "items": {"type": "string"}}}}

    def ask(self, *replies, **cfg):
        """run() with a fake provider that gives these replies in turn. Returns (answer, usage rows as ok flags, prompts)."""
        c, prompts = fresh_db(), []

        def fake(cfg, system, prompt, schema, model, effort, timeout, usage):
            prompts.append(prompt)
            return ai.parse_json(replies[len(prompts) - 1])
        with mock.patch.dict(ai.PROVIDERS, {"fake": fake}), mock.patch.object(ai, "settings", return_value={"provider": "fake", **cfg}):
            answer = ai.run(c, "t", "s", "question", self.SCHEMA)
        return answer, [r[0] for r in c.execute("SELECT ok FROM usage")], prompts

    def test_reply_is_cleaned(self):
        reply = '<think>{"lane": 1}</think>Sure:\n```json\n{"lane": "bi", "score": 130.0, "tags": ["a", "b", "c"], "extra": 1}\n```'
        self.assertEqual(self.ask(reply)[0], {"lane": "bi", "score": 100, "tags": ["a", "b"]})

    def test_wrong_shape_is_asked_again_once(self):
        answer, log, prompts = self.ask('{"lane": "sales", "score": 5}', '{"lane": "bi", "score": 5}')
        self.assertEqual((answer["lane"], log), ("bi", [0, 1]))
        self.assertIn("rejected", prompts[1])
        for bad in ("no idea", '{"lane": "bi"}'):
            with self.assertRaises(ai.AIError):
                self.ask(bad, bad)

    def test_strict_schema(self):
        for schema in (screen.schema_for(CONFIG["tracks"]["main"]), tailor.PLAN_SCHEMA, tailor.VERIFY_SCHEMA, self.SCHEMA):
            def walk(s):
                if isinstance(s, dict):
                    if "properties" in s:
                        self.assertEqual((s["required"], s["additionalProperties"]), (list(s["properties"]), False))
                    if "enum" in s:
                        self.assertIn("type", s)
                    for v in s.values():
                        walk(v)
            walk(ai.strict(schema))

    def test_provider_choice(self):
        with mock.patch.object(ai, "find", side_effect=lambda n: n if n == "codex" else None):
            self.assertEqual(ai.provider({"provider": "auto"}), "codex")
        with mock.patch.object(ai, "find", return_value=None), self.assertRaises(ai.AIError):
            ai.provider({"provider": "auto"})
        with self.assertRaises(ai.AIError):
            ai.provider({"provider": "nonsense"})

    def test_key_is_not_sent_in_the_open(self):
        cfg = {"api": {"base_url": "http://example.com/v1", "key_variable": "JH_TEST_KEY"}}
        with mock.patch.dict("os.environ", {"JH_TEST_KEY": "k"}), mock.patch.object(ai, "_post") as post, self.assertRaises(ai.AIError):
            ai._api(cfg, "s", "p", self.SCHEMA, "m", None, 5, {})
        post.assert_not_called()


class Setup(unittest.TestCase):
    def test_example_person_blocks_every_run(self):
        private = Path(tempfile.mkdtemp())
        with mock.patch.object(setup, "PRIVATE", private), mock.patch.object(scout, "PRIVATE", private):
            self.assertEqual(len(setup.unfinished()), 5)  # nothing there yet
            for name in setup.FILES:
                shutil.copy(ROOT / "templates" / name, private / name)
            self.assertEqual(len(setup.unfinished()), 5)  # all still examples
            with self.assertRaises(SystemExit):
                scout.load_settings()
            for path in private.iterdir():  # flag removed but the sample person still in it
                path.write_text(path.read_text(encoding="utf-8").replace("example: true", ""), encoding="utf-8")
            self.assertEqual(len(setup.unfinished()), 3)
            for path in private.iterdir():
                text = path.read_text(encoding="utf-8")
                for sample in setup.SAMPLE_TEXT:
                    text = text.replace(sample, "Mine")
                path.write_text(text, encoding="utf-8")
            self.assertEqual(setup.unfinished(), [])
            self.assertEqual(list(scout.load_settings()[0]["tracks"]), ["main", "projects"])

    def test_templates_are_valid(self):
        self.assertEqual(claims.validate(BANK), [])
        self.assertEqual(claims.current_employer(BANK), "Example Analytics")
        self.assertTrue(all(e["kind"] in scout.KINDS for e in template("watchlist.yaml")["employers"]))

    def test_dashboard_data(self):
        c = fresh_db()
        add(c, status="candidate", description="Responsibilities:\nSQL")
        with mock.patch.object(scout, "load_settings", return_value=(CONFIG, PROFILE, template("watchlist.yaml")["employers"])):
            data = json.loads(json.dumps(publish.build_payload(c)))
        self.assertEqual([t["key"] for t in data["tracks"]], ["main", "projects"])
        self.assertEqual(len(data["candidates"]), 1)


if __name__ == "__main__":
    unittest.main()
