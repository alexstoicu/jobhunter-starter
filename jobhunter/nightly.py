"""Nightly run (Windows Task Scheduler, 01:00; submit-only at 03:30): decisions -> inbox -> Scout -> stale jobs -> Screener
-> Tailor -> extras (cover letters, interview kits on request) -> Submitter -> publish -> notify (a note in the
mailbox's Job Hunter folder when something new needs you).

Each step runs even if an earlier one failed, so the dashboard always gets refreshed.
Log: data/logs/nightly-YYYY-MM-DD.log
"""
import contextlib
import msvcrt
import socket
import sys
import time
import traceback
from datetime import date

from jobhunter import DATA

STEPS = [
    ("decisions", "jobhunter.decisions", []),
    ("inbox", "jobhunter.inbox", []),
    ("scout", "jobhunter.scout", []),
    ("stale", "jobhunter.stale", []),
    ("screen", "jobhunter.screen", []),
    ("tailor", "jobhunter.tailor", []),
    ("extras", "jobhunter.extras", []),
    ("submit", "jobhunter.submit", []),
    ("audit", "jobhunter.audit", []),
    ("history", "jobhunter.history", []),
    ("publish", "jobhunter.publish", []),
    ("alert", "jobhunter.alert", []),
]
# 03:30: act on your decisions (incl. jobs you picked to prepare) without scouting again.
SUBMIT_STEPS = [s for s in STEPS if s[0] in ("decisions", "inbox", "tailor", "extras", "submit", "publish")]


def wait_for_network(minutes=10):
    """A machine waking from sleep can start the run before Wi-Fi is back."""
    for _ in range(minutes * 6):
        try:
            socket.create_connection(("github.com", 443), timeout=5).close()
            return True
        except OSError:
            time.sleep(10)
    return False


def wait_for_other_run(lock, hours=3):
    """Hold the lock for this run. The 03:30 run waits here if the 01:00 run is still going."""
    for _ in range(hours * 120):
        try:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            time.sleep(30)
    return False


def main():
    steps = SUBMIT_STEPS if "--submit-only" in sys.argv else STEPS
    logs = DATA / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    failed = []
    lock = open(DATA / "nightly.lock", "a+")  # released when the process ends, even after a crash
    if not wait_for_other_run(lock):
        sys.exit("another run is still going")
    with open(logs / f"nightly-{date.today().isoformat()}.log", "a", encoding="utf-8", buffering=1) as log, \
            contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
        if not wait_for_network():
            print("no internet after 10 minutes; running anyway")
        for name, module, args in steps:
            print(f"=== {name}")
            try:
                mod = __import__(module, fromlist=["main"])
                mod.main(args)
            except SystemExit as e:
                if e.code not in (0, None):
                    failed.append(name)
                    print(f"{name} exited: {e.code}")
            except ModuleNotFoundError as e:
                if e.name != module:  # a library the step needs is missing: that is a failure
                    failed.append(name)
                    traceback.print_exc()
                else:
                    print(f"{name} skipped: {e}")  # step not built yet
            except Exception:
                failed.append(name)
                traceback.print_exc()
        print("=== notify")  # last: one note in the mailbox's Job Hunter folder if something new needs you
        try:
            from jobhunter import notify
            notify.main(["--failed", ",".join(failed)] if failed else [])
        except Exception:
            failed.append("notify")
            traceback.print_exc()
        print("=== done", "FAILED: " + ", ".join(failed) if failed else "ok")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
