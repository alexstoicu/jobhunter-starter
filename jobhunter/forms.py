"""Greenhouse and Ashby application fillers (Playwright). Same flow as the Lever filler:

one page, no account. Read every question, answer from the answer bank (contact fields by code, the rest
through answers.answer), fill, screenshot, and stop with the form filled (status ready) until you tap
Submit. A question the bank doesn't settle, a CAPTCHA challenge or an unexpected page goes to you.

Greenhouse: the questions, their answer options and the EEO survey come from the public job board API
(boards-api.greenhouse.io), so nothing is guessed from the page. Some Greenhouse forms email a security
code on Submit; with the inbox set up (inbox.py) the code is read from the email, otherwise you get it.
Ashby: questions are read from the page (one block per question).
"""
import json
import re
import urllib.request

from jobhunter import answers, checks
from jobhunter.workday import Escalation, _get

GH_API = "https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{id}?questions=true"


def _plain(label):
    return re.sub(r"\s*[✱*]\s*$", "", (label or "").strip()).strip()


class FormApplication:
    """Shared flow. Subclasses give apply_url(), read_fields(), fill() and the confirmation words."""
    site = "form"
    submit_button = "Submit"
    confirm_words = ("thank you for applying", "thanks for applying", "application submitted",
                     "application has been submitted", "application was submitted", "application received")

    def __init__(self, page, job, conn, pdf_path, out_dir, submit=False, log=print, board=None, cover_path=None):
        self.page, self.job, self.conn = page, job, conn
        self.pdf_path, self.out_dir, self.submit, self.log = pdf_path, out_dir, submit, log
        self.board, self.cover_path = board, cover_path
        self.bank = answers.load_bank()
        self.salary = json.loads(job.get("screen") or "{}").get("apply_figure")
        self.record = {"steps": [], "answers": [], "needs_you": [], "skipped": [], "screens": [], "account": None}

    # --- shared ---
    def shot(self, name):
        path = self.out_dir / f"{len(self.record['screens']) + 1:02d}_{name}.jpg"
        self.page.screenshot(path=str(path), full_page=True, type="jpeg", quality=55)
        self.record["screens"].append(str(path))

    def step_name(self):
        return "Application"

    def known(self, f):
        """Contact fields answered by code, by label."""
        b = lambda k: _get(self.bank, k)
        label = _plain(f["label"]).lower()
        first, last = b("contact.first_name"), b("contact.last_name")
        rules = [
            (r"^(legal )?(full )?name$|^(legal )?first and last name$|^your name$", f"{first} {last}"),
            (r"^(legal )?first name$", first),
            (r"^preferred first name$|^preferred name$", b("contact.preferred_name") or first),
            (r"^(legal |preferred )?last name$|^surname$", last),
            (r"^e-?mail( address)?$", b("contact.email")),
            (r"^(phone|phone number|mobile|mobile phone|cell phone)$", b("contact.phone")),
        ]
        for pattern, value in rules:
            if re.search(pattern, label) and value:
                return value
        return None

    def run(self):
        page = self.page
        page.goto(self.apply_url(), wait_until="domcontentloaded")
        page.wait_for_timeout(4000)
        self.open_form()
        self.upload()
        self.fill_form()
        if self.record["needs_you"]:
            self.shot("needs_you")
            raise Escalation(f"{len(self.record['needs_you'])} question(s) need you")
        self.shot("filled")
        if not self.submit:
            self.record["steps"].append("form filled; waiting for Submit")
            return "ready"
        return self.send()

    def open_form(self):
        pass

    def upload(self):
        pass

    def fill_form(self):
        todo = []
        for f in self.read_fields():
            direct = self.known(f)
            if direct:
                self._fill_logged(f, direct, "contact")
            else:
                todo.append(f)
        questions = [{"key": f["key"], "label": _plain(f["label"]), "kind": f["kind"], "options": f["options"],
                      "required": f["required"]} for f in todo]
        mapped = answers.answer(self.conn, questions, self.job, self.salary) if questions else {}
        for f in todo:
            reply, source = mapped.get(f["key"], (None, "none"))
            if reply is None:
                entry = {"step": "Application", "question": _plain(f["label"]), "kind": f["kind"], "options": f["options"]}
                self.record["needs_you" if f["required"] else "skipped"].append(entry)
                continue
            self._fill_logged(f, reply, source)
        if self.record["needs_you"]:
            self.shot("needs_you")
            raise Escalation(f"{len(self.record['needs_you'])} question(s) need you")

    def _fill_logged(self, f, reply, source):
        try:
            self.fill(f, reply)
            self.record["answers"].append({"step": "Application", "question": _plain(f["label"])[:80], "answer": reply,
                                           "source": source})
        except Exception as e:
            self.record["needs_you"].append({"step": "Application", "question": _plain(f["label"])[:80],
                                             "problem": f"could not fill: {str(e).splitlines()[0][:120]}"})

    def pick_option(self, text):
        """Click the visible dropdown option whose text is exactly `text`."""
        option = self.page.get_by_role("option", name=text, exact=True)
        if not option.count():
            option = self.page.locator("[role=option]", has_text=text)
        option.first.click()

    def captcha_visible(self):
        frames = self.page.locator("iframe[title*='challenge' i], iframe[src*='hcaptcha.com'][src*='challenge'], "
                                   "iframe[src*='recaptcha'][src*='bframe']")
        return any(frames.nth(i).is_visible() for i in range(frames.count()))

    def send(self):
        page = self.page
        page.get_by_role("button", name=re.compile(self.submit_button, re.I)).last.click()
        for _ in range(60):
            page.wait_for_timeout(1000)
            body = page.inner_text("body").lower()
            if any(w in body for w in self.confirm_words) or "confirmation" in page.url:
                self.shot("submitted")
                self.record["steps"].append("submitted")
                return "submitted"
            if self.security_code():
                continue
            if self.captcha_visible():
                self.shot("captcha")
                self.record["needs_you"].append({"step": "Submit", "problem":
                    "The employer's site showed a CAPTCHA, which only you can solve. Open the job page and submit "
                    "with the tailored PDF, then tap \"I applied myself\"."})
                raise Escalation("captcha")
        self.shot("no_confirmation")
        errs = [t.strip() for t in page.locator("[class*='error' i], [role='alert']").all_inner_texts() if t.strip()]
        self.record["needs_you"].append({"step": "Submit", "problem": "Clicked Submit but did not see a confirmation.",
                                         "details": errs[:5]})
        raise Escalation("no submission confirmation")

    def security_code(self):
        return False


class GreenhouseApplication(FormApplication):
    site = "greenhouse"
    submit_button = r"^submit( application)?$"

    def apply_url(self):
        return f"https://job-boards.greenhouse.io/{self.board}/jobs/{self.job['external_id']}"

    def api(self):
        req = urllib.request.Request(GH_API.format(board=self.board, id=self.job["external_id"]),
                                     headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)

    def upload(self):
        box = self.page.locator("input[type=file]#resume")
        if not box.count():
            self.record["needs_you"].append({"step": "Application", "question": "Resume",
                                             "problem": "no resume upload box found on the form"})
        else:
            box.first.set_input_files(str(self.pdf_path))
            self.page.wait_for_timeout(3000)
            self.record["answers"].append({"step": "Application", "question": "Resume", "answer": self.pdf_path.name,
                                           "source": "tailored resume"})
        cover = self.page.locator("input[type=file]#cover_letter")
        if self.cover_path and cover.count():
            cover.first.set_input_files(str(self.cover_path))
            self.record["answers"].append({"step": "Application", "question": "Cover letter",
                                           "answer": self.cover_path.name, "source": "cover letter"})

    def read_fields(self):
        data = self.api()
        groups = list(data.get("questions") or [])
        for c in data.get("compliance") or []:
            groups += c.get("questions") or []
        for q in data.get("location_questions") or []:
            groups.append(q)
        fields = []
        if self.page.locator("#hispanic_ethnicity").count():
            # On the page but not in the API; the race question appears only after it is answered.
            fields.append({"key": "hispanic_ethnicity", "label": "Are you Hispanic/Latino?", "kind": "select",
                           "options": ["Yes", "No", "Decline To Self Identify"], "required": False})
        for q in groups:
            for f in q.get("fields") or []:
                kind = {"input_text": "text", "textarea": "textarea", "multi_value_single_select": "select",
                        "multi_value_multi_select": "checkboxes"}.get(f["type"])
                if not kind or f["name"].endswith("_text") or f["name"] in ("resume", "cover_letter"):
                    continue
                if f["name"] != "race" and not self.page.locator(f"#{f['name']}").count():
                    continue  # on the API but not on this page (e.g. optional EEO left off)
                fields.append({"key": f["name"], "label": q.get("label") or f["name"], "kind": kind,
                               "options": [v["label"] for v in f.get("values") or []], "required": bool(q.get("required"))})
        return fields

    def fill(self, f, reply):
        box = self.page.locator(f"#{f['key']}").first
        if f["kind"] in ("text", "textarea"):
            box.fill(str(reply))
            return
        values = [reply] if f["kind"] == "select" else [p.strip() for p in str(reply).split(";") if p.strip()]
        for value in values:
            if value not in f["options"]:
                raise ValueError(f"option {value!r} not offered")
            box.click()
            box.fill(value[:40])
            self.page.wait_for_timeout(400)
            self.pick_option(value)

    def security_code(self):
        """Greenhouse may ask for a code it emails to the applicant. Read it from the inbox when that's set up."""
        box = self.page.locator("input[id*='security' i], input[name*='security' i], input[autocomplete='one-time-code']")
        if not box.count() or not box.first.is_visible() or self.record.get("code_filled"):
            return False
        from jobhunter import inbox
        code = inbox.wait_for_code(("greenhouse",), minutes=4)
        if not code:
            self.shot("security_code")
            self.record["needs_you"].append({"step": "Submit", "problem":
                "Greenhouse emailed you a security code. Inbox reading isn't set up, or the code didn't arrive. "
                "Open the job page, submit with the tailored PDF, then tap \"I applied myself\"."})
            raise Escalation("security code")
        box.first.fill(code)
        self.record["code_filled"] = True
        self.record["steps"].append("security code read from the inbox")
        self.page.get_by_role("button", name=re.compile(self.submit_button, re.I)).last.click()
        return True


# One block per question; radio groups are fieldsets outside the usual field-entry class.
ASHBY_BLOCKS = ".ashby-application-form-field-entry, fieldset.ashby-application-form-input-radio-group"
# Runs in the page: one entry per Ashby question block.
ASHBY_JS = r"""
() => Array.from(document.querySelectorAll(ASHBY_BLOCKS)).map((b, i) => {
  const title = b.querySelector('legend, .ashby-application-form-question-title, label');
  const inputs = Array.from(b.querySelectorAll('input, textarea, select'));
  const types = inputs.map(e => e.getAttribute('role') === 'combobox' ? 'combobox' : e.tagName === 'TEXTAREA' ? 'textarea' : e.type);
  const buttons = Array.from(b.querySelectorAll('button')).map(x => x.innerText.trim()).filter(Boolean);
  const optionLabels = inputs.filter(e => e.type === 'radio' || e.type === 'checkbox')
    .map(e => ((e.closest('label') || (e.id && document.querySelector(`label[for="${CSS.escape(e.id)}"]`)) || e.parentElement).innerText || '').trim())
    .filter(Boolean);
  return { index: i, label: (title ? title.innerText : '').trim().slice(0, 400), types, buttons, optionLabels,
           key: (inputs[0] && (inputs[0].name || inputs[0].id)) || `q${i}`,
           required: inputs.some(e => e.required) || /required/i.test(title ? title.className : '') || /\*\s*$/.test(title ? title.innerText : '') };
})
""".replace("ASHBY_BLOCKS", repr(ASHBY_BLOCKS))


class AshbyApplication(FormApplication):
    site = "ashby"
    submit_button = r"^submit application$"
    confirm_words = FormApplication.confirm_words + ("successfully submitted", "we've received your application")

    def apply_url(self):
        return re.sub(r"/application/?$", "", self.job["url"].split("?")[0]) + "/application"

    def entries(self):
        return self.page.locator(ASHBY_BLOCKS)

    def open_form(self):
        self.page.wait_for_selector(".ashby-application-form-field-entry", timeout=30000)

    def upload(self):
        box = self.page.locator("input[type=file]#_systemfield_resume")
        if not box.count():
            self.record["needs_you"].append({"step": "Application", "question": "Resume",
                                             "problem": "no resume upload box found on the form"})
        else:
            box.first.set_input_files(str(self.pdf_path))
            self.page.wait_for_timeout(6000)  # Ashby reads the resume and fills some fields itself
            self.record["answers"].append({"step": "Application", "question": "Resume", "answer": self.pdf_path.name,
                                           "source": "tailored resume"})

    def read_fields(self):
        fields = []
        for q in self.page.evaluate(ASHBY_JS):
            types = set(q["types"])
            if types <= {"file"} or not q["label"]:
                continue
            if {"Yes", "No"} <= set(q["buttons"]):
                kind, options = "radio", ["Yes", "No"]
            elif "radio" in types:
                kind, options = "radio", q["optionLabels"]
            elif "checkbox" in types and q["optionLabels"]:
                kind, options = ("checkboxes" if len(q["optionLabels"]) > 1 else "consent"), q["optionLabels"]
            elif "combobox" in types:
                kind, options = "location" if "location" in q["label"].lower() else "select", []
            elif "textarea" in types:
                kind, options = "textarea", []
            else:
                kind, options = "text", []
            fields.append({"key": q["key"], "index": q["index"], "label": q["label"].split("\n")[0], "kind": kind,
                           "options": options, "required": q["required"]})
        return fields

    def known(self, f):
        if f["kind"] == "location":
            city, state = _get(self.bank, "contact.city"), _get(self.bank, "contact.state")
            return f"{city}, {state}" if city else None
        return super().known(f) if f["kind"] == "text" else None

    def fill(self, f, reply):
        entry = self.entries().nth(f["index"])
        if f["kind"] in ("text", "textarea"):
            entry.locator("input, textarea").first.fill(str(reply))
        elif f["kind"] in ("location", "select"):
            box = entry.locator("[role=combobox]").first
            for term in checks.search_terms(reply):
                box.fill(term)
                self.page.wait_for_timeout(1500)
                options = self.page.locator("[role=option]")
                j = checks.match_suggestion([t.strip() for t in options.all_inner_texts()], term)
                if j is not None:
                    options.nth(j).click()
                    return
            raise ValueError(f"no suggestion matched {reply!r}")
        elif f["kind"] == "radio" and f["options"] == ["Yes", "No"] and entry.get_by_role("button", name="Yes").count():
            entry.get_by_role("button", name=str(reply), exact=True).click()
        else:
            wanted = [str(reply)] if f["kind"] == "radio" else [p.strip() for p in str(reply).split(";")]
            if f["kind"] == "consent":
                cb = entry.locator("input[type=checkbox]").first
                cb.set_checked(str(reply).lower().startswith(("checked", "yes", "i agree", "true")), force=True)
                return
            for part in wanted:
                if part not in f["options"]:
                    raise ValueError(f"option {part!r} not offered")
                entry.get_by_text(part, exact=True).first.click()
