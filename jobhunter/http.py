"""Small JSON-over-HTTP helper shared by the job feeds and the geo services."""
import json
import time
import urllib.error
import urllib.request

USER_AGENT = "jobhunter/0.1"  # generic on purpose: employers read it, so it names nobody


def _wait(error, attempt):
    """Seconds to wait before a retry. Rate limits (429) need longer, and may say how long."""
    if getattr(error, "code", None) != 429:
        return 5 * (attempt + 1)
    asked = (error.headers.get("Retry-After") or "") if error.headers else ""
    return min(int(asked), 60) if asked.isdigit() else 10 * 2 ** attempt


def request_json(url, payload=None, retries=3, timeout=30):
    """GET (or POST when payload is given) and decode JSON."""
    return json.loads(request_text(url, payload, retries, timeout))


def request_text(url, payload=None, retries=3, timeout=30):
    """GET (or POST) and return the body. Retries on 429/5xx (incl. Cloudflare 52x) and timeouts."""
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json, */*;q=0.8"}
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode()
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, data=data, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if (e.code in (429, 500, 502, 503, 504) or 520 <= e.code <= 530) and attempt < retries:
                time.sleep(_wait(e, attempt))
                continue
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt < retries:
                time.sleep(5 * (attempt + 1))
                continue
            raise
