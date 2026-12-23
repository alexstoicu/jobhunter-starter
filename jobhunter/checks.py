"""Plain checks the form fillers use so that a wrong or missing answer can't slip through unnoticed.

No browser here: every function takes text and returns a verdict, so tests can cover them.
"""
import re
import unicodedata

# (how a degree in the claim bank may start, words that mark that level in a form's list)
DEGREE_LEVELS = [
    (("ph", "doct", "d.", "md", "m.d", "jd", "j.d"), ("doctor", "ph.d", "phd")),
    (("m",), ("master", "m.s", "msc", "m.sc", "ms ", "m.a", "ma ", "mba")),
    (("b",), ("bachelor", "b.s", "bsc", "b.sc", "bs ", "b.a", "ba ")),
    (("a",), ("associate", "a.a", "a.s")),
    (("high", "ged"), ("high school", "ged", "secondary")),
]
# Degree names that belong to one field; never picked for a degree that doesn't name that field.
FIELD_WORDS = ("business", "fine art", "music", "law", "education", "social work", "nursing", "engineering",
               "architecture", "public", "library", "divinity", "theology")


def plain(text):
    """Lower case, no accents or punctuation."""
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def discipline(text):
    """'science', 'arts' or None, from a degree name such as "M.Sc. Chemistry" or "Bachelor of Arts (BA)"."""
    t = str(text).lower()
    if "science" in t or re.search(r"(?<![a-z])[bm]\.?\s?sc?\.?(?![a-z])", t):
        return "science"
    if re.search(r"\barts?\b", t) or re.search(r"(?<![a-z])[bm]\.?\s?a\.?(?![a-z])", t):
        return "arts"
    return None


def degree_score(option, degree):
    """How well a form's degree option fits a degree from the claim bank; 0 = never pick it.

    The level must match (a master's for "M.Sc. ..."). Then the field: "Masters of Arts (MA)" contains
    "master" too, but is wrong for an M.Sc.; the option naming the same field ranks first.
    """
    d = degree.lower().strip()
    words = next((w for starts, w in DEGREE_LEVELS if d.startswith(starts)), (d,))
    if not any(w in option.lower() + " " for w in words):
        return 0
    want, got = discipline(degree), discipline(option)
    # A degree written as its short name ("MBA", "PhD", "BSN") matches the option carrying that short name.
    short = next((t for t in plain(degree).split() if len(t) >= 3 and not t.startswith(
        ("master", "bachelor", "doctor", "associate", "high"))), None)
    if short and short == plain(degree).split()[0] and re.search(rf"\b{short}\b", plain(option)):
        return 4
    if want and got:
        return 3 if want == got else 0
    named_field = next((w for w in FIELD_WORDS if w in option.lower()), None)
    if named_field and named_field not in d:
        return 0 if got else 1
    if got:  # an Arts or Science option for a degree that names neither
        return 1
    return 2 if want else 3


def best_degree(options, degree):
    """The option to pick for this degree, or None."""
    scored = [(degree_score(o, degree), o) for o in options]
    best = max(scored, default=(0, None), key=lambda x: x[0])
    return best[1] if best[0] else None


US_STATES = {
    "al": "alabama", "ak": "alaska", "az": "arizona", "ar": "arkansas", "ca": "california", "co": "colorado",
    "ct": "connecticut", "de": "delaware", "dc": "district of columbia", "fl": "florida", "ga": "georgia",
    "hi": "hawaii", "id": "idaho", "il": "illinois", "in": "indiana", "ia": "iowa", "ks": "kansas", "ky": "kentucky",
    "la": "louisiana", "me": "maine", "md": "maryland", "ma": "massachusetts", "mi": "michigan", "mn": "minnesota",
    "ms": "mississippi", "mo": "missouri", "mt": "montana", "ne": "nebraska", "nv": "nevada", "nh": "new hampshire",
    "nj": "new jersey", "nm": "new mexico", "ny": "new york", "nc": "north carolina", "nd": "north dakota",
    "oh": "ohio", "ok": "oklahoma", "or": "oregon", "pa": "pennsylvania", "ri": "rhode island",
    "sc": "south carolina", "sd": "south dakota", "tn": "tennessee", "tx": "texas", "ut": "utah", "vt": "vermont",
    "va": "virginia", "wa": "washington", "wv": "west virginia", "wi": "wisconsin", "wy": "wyoming",
}


def search_terms(reply):
    """A search-list answer may list fallbacks: "LinkedIn | Job Board" -> ["LinkedIn", "Job Board"]."""
    return [t.split(">")[-1].strip() for t in str(reply).split("|") if t.strip()]


def match_suggestion(texts, term):
    """Index of the suggestion that matches the search term, or None. Never just the first suggestion."""
    low = term.lower().strip()
    exact = next((i for i, t in enumerate(texts) if t.lower().strip() == low), None)
    if exact is not None:
        return exact
    lead = low.split(",")[0].strip()  # "Durham, NC" -> "Durham, North Carolina, United States"
    rest = re.findall(r"\w+", low)[len(re.findall(r"\w+", lead)):]

    def has(word, text):  # a word, or a US state code for a state named in full ("OH" = "Ohio")
        return re.search(rf"\b{re.escape(word)}\b", text) or (word in US_STATES and US_STATES[word] in text)
    return next((i for i, t in enumerate(texts)
                 if t.lower().startswith(lead) and all(has(w, t.lower()) for w in rest)), None)


def same_value(shown, reply, kind="select"):
    """Does what the form shows match the answer? Exact (case and punctuation aside). A search list
    matches when its chosen item contains one of the fallbacks. "unchecked" never matches "checked"."""
    shown = plain(shown)
    if kind == "multiselect":
        return any(plain(a) and plain(a) in shown for a in search_terms(reply))
    return bool(shown) and shown == plain(reply)


def stuck(kind, field_id, shown, reply):
    """True when a field read back from the page doesn't hold the answer just entered."""
    if kind == "checkbox":
        want = str(reply).lower().startswith(("checked", "yes", "i agree", "true"))
        return shown != ("checked" if want else "unchecked")
    if kind in ("checkboxes", "date"):
        return False  # checked while filling
    if kind == "radio":
        return not shown
    if kind in ("text", "textarea"):
        if "phone" in field_id.lower():
            return re.sub(r"\D", "", shown)[-10:] != re.sub(r"\D", "", str(reply))[-10:]
        squash = lambda t: re.sub(r"[^a-z0-9]", "", str(t).lower())
        return squash(shown) != squash(reply)
    return not shown or shown.lower() == "select one" or not same_value(shown, reply, kind)


ARTS_ON_PAGE = r"\b(master|bachelor)s?('s)? of (fine )?arts\b|\((ma|ba|bfa)\)"
SCIENCE_ON_PAGE = r"\b(master|bachelor)s?('s)? of science\b|\((ms|bs|msc|bsc)\)"


def review_problems(text, contact, titles, schools, degrees, resume_name):
    """What the Review page gets wrong compared with the answer bank and claim bank.

    contact: {"first name": ..., "last name": ..., "email": ..., "phone": ...}; titles, schools, degrees: lists.
    """
    page = plain(text)
    problems = []
    for label, value in contact.items():
        if not value:
            continue
        if label == "phone":
            if re.sub(r"\D", "", str(value))[-10:] not in re.sub(r"\D", "", text):
                problems.append("phone number not on the Review page")
        elif plain(value) not in page:
            problems.append(f"{label} {value!r} not on the Review page")
    if resume_name and resume_name.lower() not in text.lower():
        problems.append(f"resume {resume_name} not on the Review page")
    missing = [t for t in titles if plain(t) not in page]
    if missing:
        problems.append(f"jobs missing from the Review page: {', '.join(missing)}")
    for s in schools:
        if plain(s) not in page and "not listed" not in page:
            problems.append(f"school {s!r} not on the Review page")
    wants = {discipline(d) for d in degrees} - {None}
    if wants == {"science"} and re.search(ARTS_ON_PAGE, text, re.I):
        problems.append("an Arts degree is on the Review page; the claim bank lists Science degrees")
    if wants == {"arts"} and re.search(SCIENCE_ON_PAGE, text, re.I):
        problems.append("a Science degree is on the Review page; the claim bank lists Arts degrees")
    return problems


def confirmed(body, still_on_review, errors):
    """Did the site confirm the submission? "resume successfully uploaded" is not a confirmation."""
    if still_on_review or errors:
        return False
    return bool(re.search(r"application (was |has been )?(submitted|received)|thank(s| you) for (applying|your application)"
                          r"|successfully (submitted|applied)", body.lower()))
