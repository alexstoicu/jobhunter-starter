"""Morning alert: a Windows notification when tonight's run prepared applications to review.

It stays in the notification center until you dismiss it. Run: .venv\\Scripts\\python -m jobhunter.alert
"""
import os
import subprocess

from jobhunter import db

SCRIPT = """
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
$x = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent(1)
$t = $x.GetElementsByTagName('text')
$t.Item(0).AppendChild($x.CreateTextNode($env:JH_TITLE)) | Out-Null
$t.Item(1).AppendChild($x.CreateTextNode($env:JH_BODY)) | Out-Null
$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show([Windows.UI.Notifications.ToastNotification]::new($x))
"""


def main(argv=None):
    rows = db.connect().execute("""SELECT employer, title FROM jobs WHERE status = 'prepared'
                                   AND datetime(prepared_at) >= datetime('now', '-6 hours')
                                   ORDER BY rank_score DESC""").fetchall()
    if not rows:
        print("nothing new tonight")
        return
    # Job titles come from outside, so they travel as environment variables, never as script text.
    env = {**os.environ, "JH_TITLE": f"Job Hunter: {len(rows)} application{'s' if len(rows) > 1 else ''} to review",
           "JH_BODY": "; ".join(f"{r['title']} ({r['employer']})" for r in rows[:3])}
    done = subprocess.run(["powershell.exe", "-NoProfile", "-Command", SCRIPT], env=env, capture_output=True, text=True,
                          timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)
    print(f"alert: {len(rows)} to review" if done.returncode == 0 and not done.stderr else f"alert failed: {done.stderr[:300]}")


if __name__ == "__main__":
    main()
