"""First-time setup: create your private files from the templates, then check that everything is ready.

  .venv\\Scripts\\python -m jobhunter.setup          create missing files in private/ and run the checks
  .venv\\Scripts\\python -m jobhunter.setup --check  run the checks only

Existing files in private/ are never overwritten.
"""
import argparse
import shutil
import sys

import yaml

from jobhunter import PRIVATE, ROOT

TEMPLATES = ROOT / "templates"
HOW_WE_TALK = """
How Job Hunter reaches you
  The dashboard is where Job Hunter talks to you: applications to approve, questions it can't answer from your
  answer bank, forms ready to submit. Nothing moves until you answer there, so look at it often
  (python -m jobhunter.local).
  Optional, and recommended: a short note in a "Job Hunter" folder in your mailbox when something new needs you,
  at most one a night (python -m jobhunter.notify setup). It never sends email to anyone."""
FILES = ("profile.yaml", "tracks.yaml", "watchlist.yaml", "claims.yaml", "answer_bank.yaml")
# Text that only appears in the templates' made-up person.
SAMPLE_TEXT = ("Jordan Sample", "jordan@example.com", "Example Analytics", "100 Example Street")


def unfinished():
    """What still has to be filled in before the pipeline may run; empty when ready."""
    problems = []
    for name in FILES:
        path = PRIVATE / name
        if not path.exists():
            problems.append(f"private/{name} is missing (run: python -m jobhunter.setup)")
            continue
        text = path.read_text(encoding="utf-8")
        try:
            data = yaml.safe_load(text) or {}
        except yaml.YAMLError as e:
            problems.append(f"private/{name} is not valid YAML: {str(e).splitlines()[0]}")
            continue
        left = [s for s in SAMPLE_TEXT if s in text]
        if data.get("example"):
            problems.append(f"private/{name} is still the example (replace its content, then delete the line 'example: true')")
        elif left:
            problems.append(f"private/{name} still contains example text: {', '.join(left)}")
    return problems


def programs():
    """(name, found, what it is for) for everything outside Python."""
    word = False
    if sys.platform == "win32":
        import winreg
        try:
            winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "Word.Application"))
            word = True
        except OSError:
            pass
    return [("Windows", sys.platform == "win32", "scheduled runs, alerts and the password store"),
            ("Microsoft Word", word, "turning resumes into PDF")]


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="only check, create nothing")
    args = parser.parse_args(argv)

    if not args.check:
        PRIVATE.mkdir(exist_ok=True)
        for name in FILES:
            if not (PRIVATE / name).exists():
                shutil.copy(TEMPLATES / name, PRIVATE / name)
                print(f"created private/{name}")

    missing = [f"{name} not found: needed for {use}" for name, found, use in programs() if not found]
    from jobhunter import ai
    try:
        name = ai.provider(ai.settings())
        print(f"AI: {name} (choose another in config.yaml, section ai; try it with: python -m jobhunter.ai)")
        if name in ("claude", "codex") and not ai.find(name):
            missing.append(f"{name} is chosen in config.yaml but not installed")
    except ai.AIError as e:
        missing.append(str(e))
    problems = unfinished()
    if not problems:
        from jobhunter import claims
        problems = [f"claims.yaml: {p}" for p in claims.validate(claims.load())]
    for p in missing + problems:
        print("TO DO:", p)
    print("Ready." if not missing + problems else f"{len(missing + problems)} thing(s) left to do.")
    print(HOW_WE_TALK)
    from jobhunter import inbox
    if not inbox.stored_secret():
        print("Email notes are not set up yet. To get them: python -m jobhunter.notify setup")
    return 1 if missing + problems else 0


if __name__ == "__main__":
    sys.exit(main())
