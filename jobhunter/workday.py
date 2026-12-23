"""Workday application filler (Playwright).

Walks the standard flow (Create Account/Sign In -> My Information -> My Experience ->
Application Questions -> Voluntary Disclosures -> [Self Identify] -> Review). On every page it
reads the visible form fields, answers them from the answer bank (answers.answer), fills them,
and moves on. It stops at Review unless submit=True and nothing needed you. Everything it
did is recorded in `self.record` for the dashboard.
"""
import json
import re
import unicodedata
from datetime import date
from urllib.parse import urlparse

import yaml

from jobhunter import PRIVATE, answers, checks, vault

NEXT_NAME = re.compile(r"^\s*(Save and Continue|Next|Continue|Submit)\s*$", re.I)

# Fields answered by code, by data-automation-id fragment -> answer bank path.
KNOWN = {  # container ids as seen on Workday (formField-<id>)
    "formField-legalName--firstName": "contact.first_name",
    "formField-legalName--lastName": "contact.last_name",
    "formField-preferredName--firstName": "contact.preferred_name",
    "formField-preferredName--lastName": "contact.last_name",
    "formField-addressLine1": "contact.address_line_1",
    "formField-city": "contact.city",
    "formField-postalCode": "contact.postal_code",
    "formField-phoneNumber": "contact.phone",
}

# Fields the Submitter never touches: optional extras and profile links.
LEAVE_ALONE = {"formField-preferredCheck", "formField-skills", "formField-linkedInAccount",
               "formField-gradeAverage", "formField-fieldOfStudy", "formField-websiteUrl",
               # filled by fill_experience from the claim bank
               "formField-jobTitle", "formField-companyName", "formField-location", "formField-currentlyWorkHere",
               "formField-startDate", "formField-endDate", "formField-roleDescription", "formField-schoolName",
               "formField-school", "formField-degree"}

WORK_ENTRIES = 10  # work history entries to enter, newest first

# Runs in the page: describe every visible form field and tag it with data-jh-key.
EXTRACT_JS = r"""
() => {
  const out = [];
  const visible = (e) => !!(e.offsetParent || e.getClientRects().length);
  const labelOf = (box) => {
    const l = box.querySelector('legend, label, [data-automation-id="formLabel"], [data-automation-id="richText"]');
    return (l ? l.innerText : box.innerText).trim().replace(/\s+/g, ' ').slice(0, 300);
  };
  let n = 0;
  for (const box of document.querySelectorAll('[data-automation-id^="formField"]')) {
    if (!visible(box) || box.querySelector('[data-automation-id^="formField"]')) continue;
    const key = 'f' + (n++);
    box.setAttribute('data-jh-key', key);
    const label = labelOf(box);
    const required = /\*/.test(label) || !!box.querySelector('[aria-required="true"], [required]');
    const id = box.getAttribute('data-automation-id') || '';
    const inner = Array.from(box.querySelectorAll('[data-automation-id]')).map(e => e.getAttribute('data-automation-id'));
    let kind = null, options = [], value = '';
    const radios = box.querySelectorAll('input[type="radio"]');
    const checks = box.querySelectorAll('input[type="checkbox"]');
    const listbox = box.querySelector('button[aria-haspopup="listbox"]');
    const multi = box.querySelector('[data-automation-id="multiselectInputContainer"], [data-uxi-widget-type="selectinput"]');
    const dateIn = box.querySelector('[data-automation-id="dateSectionMonth-input"], [data-automation-id="dateSectionYear-input"]');
    const file = box.querySelector('input[type="file"]');
    const text = box.querySelector('input[type="text"], input[type="email"], input[type="tel"], input[type="number"], input:not([type]), textarea');
    if (file) kind = 'file';
    else if (radios.length) {
      kind = 'radio';
      options = Array.from(radios).map(r => (box.querySelector(`label[for="${r.id}"]`) || r.parentElement).innerText.trim());
      const sel = Array.from(radios).find(r => r.checked); value = sel ? sel.value : '';
    } else if (listbox) { kind = 'select'; value = listbox.innerText.trim(); }
    else if (multi) { kind = 'multiselect'; value = Array.from(box.querySelectorAll('[data-automation-id="selectedItem"]')).map(e => e.innerText.trim()).join('; '); }
    else if (dateIn) kind = 'date';
    else if (checks.length === 1) { kind = 'checkbox'; value = checks[0].checked ? 'checked' : 'unchecked'; }
    else if (checks.length > 1) {
      kind = 'checkboxes';
      options = Array.from(checks).map(c => (box.querySelector(`label[for="${c.id}"]`) || c.parentElement).innerText.trim());
    } else if (text) { kind = text.tagName === 'TEXTAREA' ? 'textarea' : 'text'; value = text.value; }
    if (kind) out.push({ key, id, inner, label, required, kind, options, value });
  }
  return out;
}
"""


def _get(bank, path):
    node = bank
    for part in path.split("."):
        node = node.get(part) if isinstance(node, dict) else None
        if node is None:
            return None
    return node.get("answer") if isinstance(node, dict) else node


class Escalation(Exception):
    """Stop: something needs you."""


class WorkdayApplication:
    def __init__(self, page, job, conn, pdf_path, out_dir, submit=False, log=print):
        self.page, self.job, self.conn = page, job, conn
        self.pdf_path, self.out_dir, self.submit, self.log = pdf_path, out_dir, submit, log
        self.host = urlparse(job["url"]).netloc
        self.bank = answers.load_bank()
        screen = json.loads(job["screen"] or "{}")
        self.salary = screen.get("apply_figure")
        self.record = {"steps": [], "answers": [], "needs_you": [], "skipped": [], "screens": [], "account": None}
        self.reloads = 0

    # --- helpers ---------------------------------------------------------------------

    def shot(self, name):
        path = self.out_dir / f"{len(self.record['screens']) + 1:02d}_{name}.jpg"
        self.page.screenshot(path=str(path), full_page=True, type="jpeg", quality=55)
        self.record["screens"].append(str(path))

    def click(self, selector_or_locator, timeout=15000):
        loc = self.page.locator(selector_or_locator) if isinstance(selector_or_locator, str) else selector_or_locator
        loc.first.wait_for(state="visible", timeout=timeout)
        try:
            loc.first.click(timeout=5000)
        except Exception:
            loc.first.click(force=True)  # Workday overlays a click_filter div on many buttons

    def settle(self, ms=2000):
        try:
            self.page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass  # some tenants never go quiet (tracking calls); the fixed wait below is enough
        self.page.wait_for_timeout(ms)

    def wait_for_form(self, timeout=45):
        """Wait until the step's fields have rendered and the loading spinner is gone.

        Workday sometimes shows "Something went wrong" when re-entering a saved draft; a reload fixes it.
        """
        for _ in range(timeout * 2):
            if self.recover():
                continue
            ready = self.page.evaluate("""() => {
                const vis = (e) => !!(e.offsetParent || e.getClientRects().length);
                const busy = Array.from(document.querySelectorAll('[data-automation-id="loadingSpinner"], [data-automation-id*="Loading"], [aria-busy="true"]')).some(vis);
                const fields = Array.from(document.querySelectorAll('[data-automation-id^="formField"], input[type="file"]')).some(vis);
                const review = /review/i.test((document.querySelector('[data-automation-id="progressBarActiveStep"]') || {}).innerText || '');
                return !busy && (fields || review);
            }""")
            if ready:
                self.page.wait_for_timeout(800)
                return
            self.page.wait_for_timeout(500)
        self.shot("not_loading")
        raise Escalation(f"the {self.step_name() or 'form'} page didn't finish loading")

    def recover(self):
        """Reload when Workday shows its "Something went wrong" page (common on saved drafts)."""
        if not self.page.get_by_text("Something went wrong").count():
            return False
        if self.reloads >= 4:
            raise Escalation("Workday keeps showing 'Something went wrong'")
        self.reloads += 1
        self.log("Workday error page; reloading")
        self.page.reload(wait_until="networkidle")
        self.page.wait_for_timeout(4000)
        return True

    def next_button(self):
        return self.page.get_by_role("button", name=NEXT_NAME).last

    def step_name(self):
        loc = self.page.locator("[data-automation-id='progressBarActiveStep']")
        return re.sub(r"^current step \d+ of \d+\s*", "", loc.first.inner_text().strip()) if loc.count() else ""

    def errors(self):
        loc = self.page.locator("[data-automation-id='errorMessage'], [data-automation-id='inputErrorMessage'], "
                                "[data-automation-id='errorBanner'] li, [role='alert']")
        # [role='alert'] also carries good news, e.g. "resume.pdf successfully uploaded"
        return [t.strip() for t in loc.all_inner_texts() if t.strip() and not re.search(r"successfully", t, re.I)]

    # --- flow ------------------------------------------------------------------------

    def run(self):
        page = self.page
        page.goto(self.job["url"], wait_until="networkidle")
        accept = page.locator("[data-automation-id='legalNoticeAcceptButton']")
        if accept.count():
            accept.first.click()
        for _ in range(3):  # Workday sometimes serves a blank page; a reload fixes it
            try:
                page.wait_for_selector("[data-automation-id='adventureButton']", state="visible", timeout=30000)
                break
            except Exception:
                page.reload(wait_until="networkidle")
        self.click("[data-automation-id='adventureButton']")
        self.settle(1500)
        manual = page.locator("[data-automation-id='applyManually']")
        if manual.count() and manual.first.is_visible():
            manual.first.click()  # absent when an application is already in progress
            self.settle()
        self.sign_in()

        repeats = {}
        for _ in range(16):  # pages in the flow, with headroom for reloads
            self.wait_for_form()
            step = self.step_name()
            self.log(f"step: {step}")
            repeats[step] = repeats.get(step, 0) + 1
            if repeats[step] > 3:  # Save and Continue keeps returning the same page without showing an error
                self.shot("stuck")
                self.record["needs_you"].append({"step": step, "problem":
                    "Save and Continue keeps returning to this page without an error message; something on it isn't "
                    "accepted. Open the job page to finish it.", "details": self.errors()})
                raise Escalation(f"stuck on {step}")
            if step.lower().startswith("review"):
                return self.review()
            self.fill_page(step)
            if self.recover():
                continue  # the page broke while filling; start this step again
            self.shot(re.sub(r"\W+", "_", step) or "page")
            self.click(self.next_button())
            self.settle()
            errs = self.errors()
            if errs:
                self.record["needs_you"].append({"step": step, "problem": "Form errors after Save and Continue",
                                                 "details": errs})
                self.shot("errors")
                raise Escalation(f"form errors on {step}: {errs[:3]}")
        raise Escalation("did not reach the Review page")

    def signed_in(self):
        """Past the account step. The progress bar also shows on the sign-in page, as "Create Account/Sign In"."""
        if not self.page.locator("[data-automation-id='progressBarActiveStep']").count():
            return False
        return not re.search(r"create account|sign in", self.step_name(), re.I)

    def visible(self, *locators):
        """The first of the locators that is on screen, or None."""
        for loc in locators:
            if loc.count() and loc.first.is_visible():
                return loc.first
        return None

    def email_box(self):
        return self.visible(self.page.locator("[data-automation-id='email']"),
                            self.page.get_by_label(re.compile("^email", re.I)))

    def password_box(self):
        return self.visible(self.page.locator("[data-automation-id='password']"),
                            self.page.get_by_label(re.compile("^password", re.I)))

    def sign_in_form(self):
        """Fill and submit the Sign In form (the account already exists)."""
        page = self.page
        link = self.visible(page.locator("[data-automation-id='signInLink']"),
                            page.get_by_role("link", name=re.compile("^sign in$", re.I)))
        if link and not page.locator("[data-automation-id='signInSubmitButton']").count():
            link.click()
            self.settle(1000)
        self.email_box().fill(_get(self.bank, "contact.email"))
        self.password_box().fill(self.password)
        self.click(self.visible(page.locator("[data-automation-id='signInSubmitButton']"),
                                page.get_by_role("button", name=re.compile("^sign in$", re.I))))
        self.record["account"] = "signed in"

    def create_account_form(self):
        page = self.page
        link = self.visible(page.locator("[data-automation-id='createAccountLink']"),
                            page.get_by_role("link", name=re.compile("^create account$", re.I)),
                            page.get_by_role("button", name=re.compile("^create account$", re.I)))
        if link:
            link.click()
            self.settle(1000)
        self.email_box().fill(_get(self.bank, "contact.email"))
        self.password_box().fill(self.password)
        verify = page.locator("[data-automation-id='verifyPassword']")
        if verify.count():
            verify.first.fill(self.password)
        box = page.locator("[data-automation-id='createAccountCheckbox']")
        if box.count():
            box.first.check(force=True)
        self.click(self.visible(page.locator("[data-automation-id='createAccountSubmitButton']"),
                                page.get_by_role("button", name=re.compile("^create account$", re.I))))
        self.record["account"] = "created"

    def account_state(self, timeout=25):
        """Wait until the page settles: "in" (signed in), "form" (a sign-in form), "verify" or "unknown"."""
        form_seen = 0
        for _ in range(timeout * 2):
            if self.signed_in():
                return "in"
            body = self.page.inner_text("body").lower()
            if "verify your" in body or "verification email" in body:
                return "verify"
            # The sign-in form lingers for a moment after a successful sign-in: count it only once it stays.
            form_seen = form_seen + 1 if self.password_box() else 0
            if form_seen >= 6:
                return "form"
            self.page.wait_for_timeout(500)
        if form_seen:
            return "form"
        return "unknown"

    def sign_in(self):
        page = self.page
        self.password, created = vault.get(self.host)
        self.settle(1500)
        if self.signed_in():
            self.record["account"] = "already signed in"
            return
        entry = self.visible(page.locator("[data-automation-id='utilityButtonSignIn']"))
        if entry and not self.email_box():
            entry.click()
            self.settle(1000)
        if created:
            self.create_account_form()
        else:
            self.sign_in_form()
        self.settle(2000)
        state = self.account_state()
        # A saved password with no account behind it (an earlier attempt never created one): create the account now.
        if state == "form" and not created:
            self.create_account_form()
            created = True
            self.settle(2000)
            state = self.account_state()
        # Some sites send you back to Sign In after creating the account; sign in with the new password.
        if state == "form" and created and not self.errors():
            self.sign_in_form()
            self.record["account"] = "created, then signed in"
            self.settle(2000)
            state = self.account_state()
        if state != "in":
            self.shot("account")
            errs = self.errors()
            if state == "verify":
                why = "The site wants your email address verified first: click the link in this employer's email, then tap Retry."
            elif created and any("wrong email" in e.lower() for e in errs):
                why = ("The site refused the new password. Either it sent a verification email to click first, or you already had an account "
                       "here: then use \"Forgot your password?\" on the site and set the password saved for this site in Windows Credential "
                       "Manager (README, Accounts). Then tap Retry.")
            else:
                why = "The Submitter couldn't get past this employer's sign-in page."
            self.record["needs_you"].append({"step": "Account", "problem": why, "details": errs})
            raise Escalation("account step needs attention")

    def fill_page(self, step):
        """Fill the page; then fill again for questions that appeared because of earlier answers."""
        if "experience" in step.lower():
            self.upload_resume()
            self.fill_experience()
        seen = set()
        for _ in range(3):
            labels = self.fill_fields(step, seen)
            if not labels:
                break
            seen |= labels
            self.page.wait_for_timeout(800)

    def fill_fields(self, step, seen):
        """One pass over the visible fields not handled yet. Returns the fields handled (id, label)."""
        page = self.page
        fields = [f for f in page.evaluate(EXTRACT_JS) if (f["id"], f["label"]) not in seen]
        handled = {(f["id"], f["label"]) for f in fields}
        self.record.setdefault("fields", []).extend(
            {"step": step, "id": f["id"], "label": f["label"][:60], "kind": f["kind"], "value": f["value"][:40]} for f in fields)
        todo, filled = [], []
        for f in fields:
            if f["kind"] == "file" or f["id"] in LEAVE_ALONE:
                continue
            known = KNOWN.get(f["id"])
            if known and f["kind"] == "text":
                value = _get(self.bank, known)
                if value is None and f["required"]:
                    self.record["needs_you"].append({"step": step, "question": f["label"],
                                                     "problem": f"the answer bank has no {known}"})
                self.set_text(f, value, source=known)
                if value is not None:
                    filled.append((f, str(value)))
                continue
            if f["kind"] == "select":
                f["options"] = self.select_options(f)
            # Values already on the form (from the Workday account or a saved draft) are checked too:
            # an earlier run, or Workday itself, may have put a wrong answer there.
            f["current"] = "" if f["value"].lower() in ("select one", "", "unchecked") else f["value"]
            todo.append(f)
        if todo:
            questions = [{k: f[k] for k in ("key", "label", "kind", "options", "required", "current")} for f in todo]
            mapped = answers.answer(self.conn, questions, self.job, self.salary)
        for f in todo:
            reply, source = mapped.get(f["key"], (None, "none"))
            current = f["current"]
            if reply is None:
                # Not in the answer bank: ask, even when the form already shows an answer (from the employer
                # account or a draft). The dashboard shows that answer, so confirming it is one click.
                entry = {"step": step, "question": f["label"], "kind": f["kind"], "options": f["options"]}
                if current and f["kind"] != "checkbox":
                    entry["current"] = current
                    entry["required"] = True  # asked even when optional: the form would send it as it is
                self.record["needs_you" if entry.get("required", f["required"]) else "skipped"].append(entry)
                continue
            if current and checks.same_value(current, reply, f["kind"]):
                self.record["answers"].append({"step": step, "question": f["label"], "answer": current, "source": source})
                continue
            if current and f["kind"] in ("multiselect", "checkboxes"):
                # Adding to a list that already holds a different answer would leave both: you decide.
                self.record["needs_you"].append({"step": step, "question": f["label"], "problem":
                    f"the form already shows {current!r}, but the answer bank says {reply!r}"})
                continue
            try:
                self.fill(f, reply)
                self.record["answers"].append({"step": step, "question": f["label"], "answer": reply, "source": source})
                filled.append((f, reply))
            except Exception as e:
                self.record["needs_you"].append({"step": step, "question": f["label"], "problem": f"could not fill: {e}"})
        self.read_back(step, filled)
        if self.record["needs_you"]:
            self.shot("needs_you")
            raise Escalation(f"{len(self.record['needs_you'])} question(s) need you on {step}")
        return handled

    def read_back(self, step, filled):
        """Read every field just filled back from the page: a value that didn't stick goes to you."""
        if not filled:
            return
        self.page.wait_for_timeout(500)
        now = {g["key"]: g for g in self.page.evaluate(EXTRACT_JS)}
        by_id = {(g["id"], g["label"]): g for g in now.values()}
        for f, reply in filled:
            g = by_id.get((f["id"], f["label"])) or now.get(f["key"])
            if g is None:
                continue  # the field went away (e.g. a follow-up question that no longer applies)
            shown = g["value"]
            ok = not checks.stuck(f["kind"], f["id"], shown, reply)
            if not ok:
                self.record["needs_you"].append({"step": step, "question": f["label"], "problem":
                    f"entered {reply!r} but the form shows {shown!r}"})

    def upload_resume(self):
        page, name = self.page, self.pdf_path.name
        attached = page.get_by_text(name, exact=True)
        # Re-runs on a saved draft must not attach the resume again; remove duplicates left earlier.
        while attached.count() > 1:
            page.locator("[data-automation-id='delete-file']").last.click(force=True)
            page.wait_for_timeout(1500)
        inp = page.locator("input[type='file']")
        if not attached.count():
            if not inp.count():
                self.record["needs_you"].append({"step": "My Experience", "question": "Resume",
                                                 "problem": "no resume upload box found on this page"})
                return
            inp.first.set_input_files(str(self.pdf_path))
            for _ in range(20):
                page.wait_for_timeout(1000)
                if attached.count():
                    break
            if not attached.count():
                self.record["needs_you"].append({"step": "My Experience", "question": "Resume",
                                                 "problem": f"uploaded {name} but the page doesn't show it"})
                return
            self.record["answers"].append({"step": "My Experience", "question": "Resume", "answer": self.pdf_path.name,
                                           "source": "tailored resume"})

    # --- My Experience: work history and education from the claim bank --------------------

    def _claims(self):
        with open(PRIVATE / "claims.yaml", encoding="utf-8") as f:
            return yaml.safe_load(f)

    def _month_year(self, box, iso):
        """Fill a Workday month/year date box from "2024-09"."""
        year, month = iso.split("-")[:2]
        for sel, val in (("dateSectionMonth-input", month), ("dateSectionYear-input", year)):
            part = box.locator(f"[data-automation-id='{sel}']")
            if part.count():
                part.first.fill(val)

    @staticmethod
    def dom_click(loc):
        """Click in the page itself: Workday's sticky Back/Save bar can sit on top of an element and take a mouse click."""
        loc.evaluate("e => { e.scrollIntoView({block: 'center'}); e.click(); }")

    def _add_after(self, anchor):
        """Click the Add button that follows the anchor (a heading or the last entry's field)."""
        # A DOM click: Workday's sticky Back/Save bar can sit on top of the button and take a mouse click.
        anchor.locator("xpath=following::button[@data-automation-id='add-button'][1]").first.evaluate(
            "b => { b.scrollIntoView({block: 'center'}); b.click(); }")
        self.page.wait_for_timeout(1200)

    def fill_experience(self):
        page = self.page
        bank = self._claims()
        titles = page.locator("[data-automation-id='formField-jobTitle']")
        roles = [r for r in bank["roles"] if r.get("employer")][:WORK_ENTRIES]
        if titles.count() > len(roles):
            self.record["needs_you"].append({"step": "My Experience", "question": "Work experience",
                "problem": f"the form has {titles.count()} jobs, the claim bank {len(roles)}: delete the extra ones"})
        # Entries already on the form (a draft from an earlier, maybe interrupted, run) are rewritten from the
        # claim bank, and missing ones added: never trust what is there.
        for i, r in enumerate(roles):
            if i < titles.count():
                pass
            elif i == 0:  # Work Experience comes first on the page, so its Add button is the first one
                page.locator("[data-automation-id='add-button']").first.click(force=True)
                page.wait_for_timeout(1200)
            else:
                self._add_after(page.locator("[data-automation-id='formField-roleDescription']").nth(i - 1))
            if i >= titles.count():
                raise Escalation(f"could not add work experience entry {i + 1}")
            nth = lambda name: page.locator(f"[data-automation-id='formField-{name}']").nth(i)
            nth("jobTitle").locator("input").first.fill(r["title"])
            nth("companyName").locator("input").first.fill(re.sub(r"\s*\(.*\)", "", r["employer"]))
            if r.get("location"):
                nth("location").locator("input").first.fill(r["location"])
            current = str(r["end"]).lower() == "present"
            cb = nth("currentlyWorkHere").locator("input[type='checkbox']").first
            if cb.count() and cb.is_checked() != current:
                self.dom_click(cb)
                page.wait_for_timeout(500)
            self._month_year(nth("startDate"), str(r["start"]))
            desc = "\n".join("- " + b["text"] for b in r["bullets"])[:1800]
            nth("roleDescription").locator("textarea").first.fill(desc)
            self.record["answers"].append({"step": "My Experience", "question": f"Work experience: {r['title']}",
                                           "answer": f"{r['employer']}, {r['start']} to {r['end']}",
                                           "source": "claim bank"})
        self._end_dates(roles)
        self.fill_education(bank)

    def _end_dates(self, roles):
        """End dates. A current job has no "To" box, so the boxes line up with the past jobs only."""
        ends = self.page.locator("[data-automation-id='formField-endDate']")
        past = [r for r in roles if str(r["end"]).lower() != "present"]
        for j, r in enumerate(past[:ends.count()]):
            self._month_year(ends.nth(j), str(r["end"]))

    def pick_degree(self, box, degree):
        """Pick the form's option for this degree: same level, and the same field (an M.Sc. is never "Master of Arts")."""
        button = box.locator("button[aria-haspopup='listbox']").first
        # Options of the open list only: the chips of already chosen schools are listboxes too.
        options = self.page.locator("xpath=//*[@role='listbox'][not(ancestor::*[@data-automation-id='multiSelectContainer'])]"
                                    "//*[@role='option']")
        texts = []
        for _ in range(2):  # a leftover school search popup swallows the first click
            button.click()
            self.page.wait_for_timeout(700)
            texts = [t.strip() for t in options.all_inner_texts()]
            if checks.best_degree(texts, degree):
                break
        best = checks.best_degree(texts, degree)
        if best:
            options.nth(texts.index(best)).click()
            self.page.wait_for_timeout(700)
            shown = button.inner_text().strip()
            if shown.lower() != best.lower():
                raise ValueError(f"degree shows {shown!r} after picking {best!r}")
            return best
        self.page.keyboard.press("Escape")
        raise ValueError(f"no degree option matched {degree}; options: {texts[:12]}")

    @staticmethod
    def _plain(text):
        """Lower case, no accents or punctuation, for comparing school names."""
        text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
        return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()

    def pick_school(self, box, school):
        """Fill a school field. Some tenants use a plain box, others a search list (type, Enter, pick).

        When the list lacks the school, take the form's own "N/A - Not Listed" option, as the form instructs.
        Returns what was entered.
        """
        page = self.page
        if not box.locator("[data-automation-id='multiSelectContainer']").count():
            box.locator("input").first.fill(school)
            return school
        search = box.locator("[data-automation-id='searchBox']").first
        options = page.locator("[data-automation-id='promptOption']")

        def look(term):
            search.fill(term)
            search.press("Enter")
            page.wait_for_timeout(2500)
            return [t.strip() for t in options.all_inner_texts()]

        want = self._plain(school)
        keywords = [w for w in re.split(r"\s+", school) if len(w) > 4 and w.lower() != "university"]
        for term in dict.fromkeys([school, *keywords[-1:]]):
            texts = look(term)
            for j, t in enumerate(texts):
                if self._plain(t) == want:
                    options.nth(j).click()
                    page.wait_for_timeout(500)
                    return t
        texts = look("Not Listed")
        for j, t in enumerate(texts):
            if "not listed" in t.lower():
                options.nth(j).click()
                page.wait_for_timeout(500)
                return t
        search.fill("")
        raise ValueError(f"school {school!r} not in the list and no 'Not Listed' option; saw {texts[:8]}")

    def fill_education(self, bank):
        page = self.page
        sel = "[data-automation-id='formField-school'], [data-automation-id='formField-schoolName']"
        schools = page.locator(sel)

        def done(i):
            box = schools.nth(i)
            return bool(box.locator("[data-automation-id='selectedItem']").count()
                        or box.locator("input").first.input_value()
                        or box.locator("[data-automation-id='promptSelectionLabel']").first.inner_text().strip())

        for i, e in enumerate(bank["education"]):
            if i < schools.count() and done(i):
                # Entered earlier (a draft, or Workday reading the resume): check the degree matches the claim bank.
                degree_box = page.locator("[data-automation-id='formField-degree']").nth(i)
                shown = degree_box.locator("button[aria-haspopup='listbox']").first.inner_text().strip()
                if checks.degree_score(shown, e["degree"]) < 3:
                    chosen = self.pick_degree(degree_box, e["degree"])
                    self.record["answers"].append({"step": "My Experience", "question": f"Education: {e['degree']}",
                                                   "answer": f"(degree corrected to {chosen})", "source": "claim bank"})
                continue
            if i >= schools.count():
                if i:
                    self._add_after(page.locator("[data-automation-id='formField-degree']").nth(i - 1))
                else:  # the Education section starts empty, with only an Add button under its heading
                    self._add_after(page.get_by_role("heading", name=re.compile(r"^Education$", re.I)).first)
            entered = self.pick_school(schools.nth(i), e["school"])
            chosen = self.pick_degree(page.locator("[data-automation-id='formField-degree']").nth(i), e["degree"])
            self.record["answers"].append({"step": "My Experience", "question": f"Education: {e['degree']}",
                                           "answer": f"{entered} ({chosen})", "source": "claim bank"})

    # --- field filling ---------------------------------------------------------------

    def box(self, f):
        """The field's container. Workday re-renders on input and drops our tag; find the field again by id and label."""
        loc = self.page.locator(f"[data-jh-key='{f['key']}']")
        if loc.count():
            return loc
        for g in self.page.evaluate(EXTRACT_JS):
            if g["id"] == f["id"] and g["label"] == f["label"]:
                f["key"] = g["key"]
                break
        return self.page.locator(f"[data-jh-key='{f['key']}']")

    def set_text(self, f, value, source):
        if value is None:
            return
        loc = self.box(f).locator("input, textarea").first
        loc.fill(str(value))
        self.record["answers"].append({"step": self.step_name(), "question": f["label"], "answer": str(value), "source": source})

    def select_options(self, f):
        btn = self.box(f).locator("button[aria-haspopup='listbox']").first
        btn.click()
        self.page.wait_for_timeout(600)
        opts = [t.strip() for t in self.page.locator("[role='listbox'] [role='option']").all_inner_texts() if t.strip()]
        self.page.keyboard.press("Escape")
        self.page.wait_for_timeout(300)
        return opts

    def fill(self, f, reply):
        page, box = self.page, self.box(f)
        kind = f["kind"]
        if kind in ("text", "textarea"):
            box.locator("input, textarea").first.fill(reply)
        elif kind == "select":
            box.locator("button[aria-haspopup='listbox']").first.click()
            page.wait_for_timeout(500)
            page.locator("[role='listbox'] [role='option']").filter(has_text=re.compile(rf"^\s*{re.escape(reply)}\s*$")).first.click()
        elif kind == "multiselect":
            # A search list: try each wording ("A | B | C") until one finds an option, then pick it.
            inp = box.locator("input").first
            tried = []
            for term in checks.search_terms(reply):
                inp.click()
                inp.fill(term)
                inp.press("Enter")
                page.wait_for_timeout(1500)
                option = page.locator("[data-automation-id='promptOption'], [role='option']").filter(
                    has_text=re.compile(re.escape(term), re.I))
                if option.count():
                    option.first.click()
                    page.wait_for_timeout(500)
                    break
                tried.append(term)
                inp.fill("")
            # The list stays open after a pick and covers the next fields: Escape, then click the empty margin.
            prompt = page.locator("[data-automation-id='promptOption']")
            for _ in range(3):
                if not prompt.first.is_visible():
                    break
                page.keyboard.press("Escape")
                page.wait_for_timeout(300)
                if prompt.first.is_visible():
                    page.mouse.click(10, 450)
                    page.wait_for_timeout(400)
            if not self.box(f).locator("[data-automation-id='selectedItem']").count():
                raise ValueError(f"no option found for {', '.join(tried) or reply}")
        elif kind == "radio":
            box.get_by_text(reply, exact=True).first.click()
        elif kind == "checkbox":
            cb = box.locator("input[type='checkbox']").first
            want = reply.lower().startswith(("checked", "yes", "i agree", "true"))
            if cb.is_checked() != want:  # click only to change state; Workday checkboxes toggle on any click
                self.dom_click(cb)
                page.wait_for_timeout(400)
        elif kind == "checkboxes":
            for part in [p.strip() for p in reply.split(";")]:
                label = box.get_by_text(part, exact=True).first
                cb = label.locator("xpath=ancestor-or-self::*[.//input[@type='checkbox']][1]//input[@type='checkbox']").first
                if not cb.count():
                    raise ValueError(f"no checkbox for {part!r}")
                if not cb.is_checked():  # a click on a ticked box would untick it
                    label.click()
                    page.wait_for_timeout(300)
                if not cb.is_checked():
                    raise ValueError(f"{part!r} did not tick")
        elif kind == "date":
            if not re.match(r"\d{4}-\d{2}-\d{2}", reply):
                raise ValueError(f"not a date: {reply!r}")
            d = date.fromisoformat(reply[:10])
            for sel, val in (("dateSectionMonth-input", f"{d.month:02d}"), ("dateSectionDay-input", f"{d.day:02d}"),
                             ("dateSectionYear-input", str(d.year))):
                part = box.locator(f"[data-automation-id='{sel}']")
                if part.count():
                    part.first.fill(val)
        else:
            raise ValueError(f"unsupported field kind {kind}")
        page.wait_for_timeout(300)

    # --- review / submit -------------------------------------------------------------

    def check_review(self, text):
        """Problems seen on the Review page: the last check before your Submit tap."""
        claims = self._claims()
        contact = {label: _get(self.bank, f"contact.{key}") for label, key in
                   (("first name", "first_name"), ("last name", "last_name"), ("email", "email"), ("phone", "phone"))}
        roles = [r for r in claims["roles"] if r.get("employer")][:WORK_ENTRIES]
        edu = claims.get("education") or []
        return checks.review_problems(text, contact, [r["title"] for r in roles], [e["school"] for e in edu],
                                      [e["degree"] for e in edu], self.pdf_path.name)

    def review(self):
        self.shot("Review")
        self.record["review_text"] = self.page.inner_text("main")[:20000] if self.page.locator("main").count() else ""
        problems = self.check_review(self.record["review_text"] or self.page.inner_text("body"))
        if problems:
            self.record["needs_you"].append({"step": "Review", "problem": "The Review page doesn't match your records.",
                                             "details": problems})
            raise Escalation(f"review check: {problems[:2]}")
        if not self.submit:
            self.record["steps"].append("stopped at Review")
            return "ready"
        self.click(self.next_button())  # labelled Submit on the Review page
        self.settle(4000)
        self.shot("Submitted")
        body = self.page.inner_text("body")
        if checks.confirmed(body, self.step_name().lower().startswith("review"), self.errors()):
            self.record["steps"].append("submitted")
            return "submitted"
        self.record["needs_you"].append({"step": "Review", "problem": "Clicked Submit but did not see a confirmation.",
                                         "details": self.errors()})
        raise Escalation("no submission confirmation")
