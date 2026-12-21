"""The one place that talks to an AI. Every other module calls run() and doesn't know which one answers.

The provider is chosen in config.yaml (section `ai`):
  claude   Claude Code, signed in (`claude -p`)
  codex    Codex CLI, signed in (`codex exec`)
  api      any service with an OpenAI-style /chat/completions address, including local models
  command  any other program that reads a prompt on stdin and prints JSON
  auto     Claude Code or Codex, whichever is installed (Claude Code when both are)

To add another one: write a function like _claude() below and list it in PROVIDERS.

Every answer is checked against the JSON schema the caller asked for, and asked for once more if it doesn't fit.
The AI gets no tools, or as few as its program allows: job postings come from outside and must not be able to
make it do anything.

Try it: .venv\\Scripts\\python -m jobhunter.ai
"""
import copy
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import urlparse

import jsonschema
import yaml

from jobhunter import ROOT, db

# A neutral folder, so the command-line tools don't load this project's instructions or files.
WORKDIR = Path(tempfile.gettempdir()) / "jobhunter-ai"
KEY_SERVICE = "jobhunter-starter-ai"  # Windows Credential Manager entry for the api provider's key
NOT_JSON = "the answer was not JSON"


class AIError(RuntimeError):
    pass


def settings():
    with open(ROOT / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)["ai"]


def find(name):
    """Path of a command-line tool, or None."""
    local = Path.home() / ".local" / "bin" / f"{name}.exe"
    return shutil.which(name) or (str(local) if local.exists() else None)


def provider(cfg):
    name = cfg.get("provider") or "auto"
    if name == "auto":
        name = next((n for n in ("claude", "codex") if find(n)), None)
        if not name:
            raise AIError("no AI found: install Claude Code or Codex, or choose another provider in config.yaml (section ai)")
    if name not in PROVIDERS:
        raise AIError(f"unknown ai.provider {name!r} in config.yaml; choose one of: auto, {', '.join(PROVIDERS)}")
    return name


def run(conn, step, system, prompt, schema, model="everyday", jobs=1, timeout=600, effort=None, research=False):
    """Send one prompt; return the answer, a dict matching `schema`.

    model is "everyday" or "best", translated by config.yaml (ai.models), or a model name of your provider.
    research=True lets the AI search the web, where its program allows it (Claude Code; used only by the interview kit).
    """
    cfg = {**settings(), "_research": research}
    name = provider(cfg)
    chosen = ((cfg.get("models") or {}).get(name) or {}).get(model, None if model in ("everyday", "best") else model)
    problem = None
    for _ in range(2):
        ask = prompt if not problem else f"{prompt}\n\nYour previous answer was rejected: {problem}. Return corrected JSON."
        started, usage = time.monotonic(), {}
        try:
            answer = fit(PROVIDERS[name](cfg, system, ask, strict(schema), chosen, effort, timeout, usage), schema)
            jsonschema.validate(answer, schema)
        except jsonschema.ValidationError as e:
            problem = f"{'/'.join(map(str, e.absolute_path)) or 'answer'}: {e.message[:300]}"
        except AIError as e:
            _log(conn, step, name, chosen, jobs, usage, started, ok=False)
            if str(e) != NOT_JSON:
                raise
            problem = NOT_JSON
            continue
        except subprocess.TimeoutExpired:
            _log(conn, step, name, chosen, jobs, usage, started, ok=False)
            raise AIError(f"{name} gave no answer within {timeout} seconds")
        else:
            _log(conn, step, name, chosen, jobs, usage, started, ok=True)
            return answer
        _log(conn, step, name, chosen, jobs, usage, started, ok=False)
    raise AIError(f"{name} gave no usable answer: {problem}")


# --- The answer's shape ------------------------------------------------------------------

def strict(schema):
    """The same schema in the strict form OpenAI-style services require: every property required, no extra ones."""
    if isinstance(schema, list):
        return [strict(x) for x in schema]
    if not isinstance(schema, dict):
        return schema
    out = {k: ({name: strict(s) for name, s in v.items()} if k == "properties" else v if k in ("enum", "required") else strict(v))
           for k, v in schema.items()}
    if "properties" in out:
        out["required"] = list(out["properties"])
        out["additionalProperties"] = False
    if "enum" in out and "type" not in out:
        out["type"] = "string"
    return out


def fit(value, schema):
    """Harmless corrections: cut lists and numbers to the schema's limits, drop properties nobody asked for."""
    if isinstance(value, dict) and "properties" in schema:
        return {k: fit(v, schema["properties"][k]) for k, v in value.items() if k in schema["properties"]}
    if isinstance(value, list) and "items" in schema:
        return [fit(v, schema["items"]) for v in value[:schema.get("maxItems")]]
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = max(value, schema.get("minimum", value))
        value = min(value, schema.get("maximum", value))
    return value


def parse_json(text):
    """The JSON object in a reply, also when it is wrapped in a code block or a sentence."""
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)  # some local models think out loud
    start = text.find("{")
    while start >= 0:
        try:
            value, _ = json.JSONDecoder().raw_decode(text[start:])
            if isinstance(value, dict):
                return value
        except json.JSONDecodeError:
            pass
        start = text.find("{", start + 1)
    raise AIError(NOT_JSON)


def with_schema(prompt, schema):
    return f"{prompt}\n\nAnswer with one JSON object and nothing else. It must match this JSON Schema:\n{json.dumps(schema)}"


# --- Providers: (cfg, system, prompt, schema, model, effort, timeout, usage) -> dict -----------
# Each one fills `usage` with what its service reports: input, cached, output (tokens) and cost (USD), when known.

def _start(cmd, stdin, timeout, env=None):
    WORKDIR.mkdir(exist_ok=True)
    return subprocess.run(cmd, input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          cwd=WORKDIR, timeout=timeout, env={**os.environ, **(env or {})})


def _temp(suffix, text=None):
    WORKDIR.mkdir(exist_ok=True)
    path = WORKDIR / f"{uuid.uuid4().hex}{suffix}"
    if text is not None:
        path.write_text(text, encoding="utf-8")
    return path


def _claude(cfg, system, prompt, schema, model, effort, timeout, usage):
    exe = find("claude")
    if not exe:
        raise AIError("Claude Code is not installed")
    instructions = _temp(".txt", system)
    try:
        tools = "WebSearch,WebFetch" if cfg.get("_research") else ""
        cmd = [exe, "-p", "--output-format", "json", "--tools", tools, "--strict-mcp-config", "--no-session-persistence",
               "--system-prompt-file", str(instructions), "--json-schema", json.dumps(schema)]
        cmd += ["--allowedTools", tools] if tools else []
        cmd += (["--model", model] if model else []) + (["--effort", effort] if effort else [])
        done = _start(cmd, prompt, timeout, {"CLAUDE_CODE_ENTRYPOINT": "jobhunter"})
    finally:
        instructions.unlink(missing_ok=True)
    try:
        out = json.loads(done.stdout)
    except json.JSONDecodeError:
        raise AIError(f"claude exited {done.returncode}: {(done.stderr or done.stdout)[-500:]}")
    u = out.get("usage") or {}
    usage.update(input=u.get("input_tokens"), cache_write=u.get("cache_creation_input_tokens"), cached=u.get("cache_read_input_tokens"),
                 output=u.get("output_tokens"), cost=out.get("total_cost_usd"), model=",".join(out.get("modelUsage") or {}))
    if out.get("is_error") or out.get("structured_output") is None:
        raise AIError(f"claude returned no structured output: {str(out.get('result'))[:500]}")
    return out["structured_output"]


def _codex(cfg, system, prompt, schema, model, effort, timeout, usage):
    exe = find("codex")
    if not exe:
        raise AIError("Codex is not installed")
    own = cfg.get("codex") or {}
    shape, reply = _temp(".json", json.dumps(schema)), _temp(".out")
    try:
        # A read-only sandbox, no saved session, none of your own Codex settings or connected tools.
        cmd = [exe, "exec", "--sandbox", "read-only", "--skip-git-repo-check", "--ephemeral", "--ignore-user-config", "--json",
               "--output-schema", str(shape), "-o", str(reply), "-c", "web_search=disabled"]
        for feature in own.get("turn_off") or []:
            cmd += ["--disable", feature]
        cmd += (["-m", model] if model else []) + (["-c", f"model_reasoning_effort={effort}"] if effort else [])
        cmd += [*(own.get("extra_args") or []), "-"]
        done = _start(cmd, f"{system}\n\nEverything you need is in this message: don't run commands or look for files.\n\n{prompt}", timeout)
        text = reply.read_text(encoding="utf-8") if reply.exists() else ""
    finally:
        shape.unlink(missing_ok=True)
        reply.unlink(missing_ok=True)
    errors = []
    for line in done.stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("type") == "turn.completed":
            u = event.get("usage") or {}
            cached = u.get("cached_input_tokens") or 0
            usage.update(input=(u.get("input_tokens") or 0) - cached, cached=cached, output=u.get("output_tokens"))
        elif event.get("type") in ("error", "turn.failed"):
            errors.append(str(event.get("message") or (event.get("error") or {}).get("message") or event))
    if done.returncode or not text.strip():
        raise AIError(f"codex exited {done.returncode}: {(' / '.join(errors) or done.stderr)[-500:]}")
    return parse_json(text)


def api_key(own):
    """The key from the environment variable named in config.yaml, else from Windows Credential Manager, else None."""
    key = os.environ.get(own.get("key_variable") or "")
    if not key:
        import keyring
        key = keyring.get_password(KEY_SERVICE, "api")
    return key


def _post(url, body, key, timeout):
    headers = {"Content-Type": "application/json", "User-Agent": "jobhunter/0.1"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    for attempt in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, json.dumps(body).encode(), headers), timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if (e.code == 429 or e.code >= 500) and attempt < 3:
                time.sleep(10 * 2 ** attempt)
                continue
            raise


def _api(cfg, system, prompt, schema, model, effort, timeout, usage):
    own = cfg.get("api") or {}
    base = (own.get("base_url") or "").rstrip("/")
    if not base or not model:
        raise AIError("set ai.api.base_url and both ai.models.api names in config.yaml")
    where = urlparse(base)
    key = api_key(own)
    if key and where.scheme != "https" and where.hostname not in ("localhost", "127.0.0.1"):
        raise AIError("ai.api.base_url must start with https:// so your key is not sent in the open")
    body = {"model": model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": with_schema(prompt, schema)}],
            "response_format": {"type": "json_schema", "json_schema": {"name": "answer", "strict": True, "schema": schema}},
            **(own.get("extra_body") or {})}
    try:
        try:
            out = _post(f"{base}/chat/completions", body, key, timeout)
        except urllib.error.HTTPError as e:
            if e.code not in (400, 404, 422):
                raise
            body.pop("response_format")  # not every service or model accepts a schema; the prompt describes it too
            out = _post(f"{base}/chat/completions", body, key, timeout)
    except urllib.error.HTTPError as e:
        raise AIError(f"{where.hostname} answered {e.code}: {e.read()[:300].decode('utf-8', 'replace')}")
    except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError) as e:
        raise AIError(f"could not get an answer from {where.hostname}: {e}")
    u = out.get("usage") or {}
    cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
    usage.update(input=(u.get("prompt_tokens") or 0) - cached, cached=cached, output=u.get("completion_tokens"), cost=u.get("cost"))
    try:
        return parse_json(out["choices"][0]["message"]["content"])
    except (KeyError, IndexError, TypeError):
        raise AIError(f"unexpected answer from {where.hostname}: {str(out)[:300]}")


def _command(cfg, system, prompt, schema, model, effort, timeout, usage):
    words = (cfg.get("command") or {}).get("run") or []
    if not words:
        raise AIError("set ai.command.run in config.yaml")
    exe = find(words[0])
    if not exe:
        raise AIError(f"{words[0]} is not installed")
    done = _start([exe, *(str(w).replace("{model}", model or "") for w in words[1:])], f"{system}\n\n{with_schema(prompt, schema)}", timeout)
    if done.returncode:
        raise AIError(f"{words[0]} exited {done.returncode}: {(done.stderr or done.stdout)[-500:]}")
    return parse_json(done.stdout)


PROVIDERS = {"claude": _claude, "codex": _codex, "api": _api, "command": _command}


# --- Usage log and self-test ---------------------------------------------------------------

def _log(conn, step, name, model, jobs, usage, started, ok):
    conn.execute(
        """INSERT INTO usage (at, step, model, jobs, input_tokens, cache_write, cache_read, output_tokens,
                              cost_usd, duration_ms, ok) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (db.now(), step, f"{name}: {usage.get('model') or model or 'default'}", jobs, usage.get("input") or 0, usage.get("cache_write") or 0,
         usage.get("cached") or 0, usage.get("output") or 0, usage.get("cost"), int((time.monotonic() - started) * 1000), int(ok)))
    conn.commit()


def main():
    """Ask each configured model one small question, to see that the provider works."""
    schema = {"type": "object", "required": ["word", "sum"], "properties": {"word": {"enum": ["ready", "other"]}, "sum": {"type": "integer"}}}
    try:
        print("provider:", provider(settings()))
        for model in ("everyday", "best"):
            answer = run(db.connect(), "test", "You answer test questions.", 'Set word to "ready" and sum to 19 + 23.', schema, model=model)
            print(f"{model}: {'works' if answer == {'word': 'ready', 'sum': 42} else f'answered, but wrongly: {answer}'}")
    except AIError as e:
        print("PROBLEM:", e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
