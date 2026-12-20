"""Local dashboard: serves the page to this PC only, saves your decisions, then opens the browser.

Nothing is reachable from the network: the server listens on 127.0.0.1, and only for the page, its data and the decisions. No password: other websites are
kept out by the Host and Origin checks.
Run: .venv\\Scripts\\pythonw -m jobhunter.local   (the desktop icon made by scripts/install.ps1 does this)
"""
import http.server
import json
import threading
import webbrowser

from jobhunter import ROOT
from jobhunter.decisions import FILE as DECISIONS
from jobhunter.publish import DATA_FILE, write_json

PORT = 8792
FILES = {"/": (ROOT / "docs" / "index.html", "text/html; charset=utf-8"),
         "/data.json": (DATA_FILE, "application/json"),
         "/decisions.json": (DECISIONS, "application/json")}
HOSTS = (f"127.0.0.1:{PORT}", f"localhost:{PORT}")
saving = threading.Lock()


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        item = FILES.get(self.path.split("?")[0])
        # The Host check stops other websites from reading this server through a rebound DNS name.
        if self.headers.get("Host") not in HOSTS or not item or not item[0].exists():
            self.send_error(404)
            return
        body = item[0].read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", item[1])
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        """Save one decision: {"id": "123", "entry": {"decision": ..., "at": ...}}."""
        host = self.headers.get("Host")
        if self.path != "/decision" or host not in HOSTS or self.headers.get("Origin") != f"http://{host}":
            self.send_error(403)
            return
        try:
            body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 100_000)))
            job_id, entry = str(int(body["id"])), body["entry"]
            if not entry["decision"] or not entry["at"]:
                raise ValueError
        except (ValueError, KeyError, TypeError):
            self.send_error(400)
            return
        with saving:
            decisions = json.loads(DECISIONS.read_text(encoding="utf-8")) if DECISIONS.exists() else {}
            decisions[job_id] = entry
            write_json(DECISIONS, decisions)
        self.send_response(204)
        self.end_headers()

    def log_message(self, *args):
        pass


class Server(http.server.ThreadingHTTPServer):
    allow_reuse_address = False  # on Windows, reuse would let a second copy share the port


def main():
    url = f"http://127.0.0.1:{PORT}/"
    try:
        server = Server(("127.0.0.1", PORT), Handler)
    except OSError:  # already running
        webbrowser.open(url)
        return
    webbrowser.open(url)
    server.serve_forever()


if __name__ == "__main__":
    main()
