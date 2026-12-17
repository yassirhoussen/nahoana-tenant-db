"""
The scenario engine: sends requests, checks what came back, and records every request and answer.

A scenario is plain Python calling `run.call(...)`. Each call is one step: it is sent (over HTTPS to a deployed
function, or in-process for the offline rehearsal), compared with what the scenario EXPECTS (a status, optionally an
error_code and a check), recorded, and printed as PASS or FAIL. An expected failure (a 400, 403, 404, 409...) is a
PASS when that failure is what came back: those steps are the "this request does not meet the requirements" cases.

What is written (scripts/e2e/run.py picks the folder, default e2e-output/<run>/<tenant>/, git-ignored):

    transcript.jsonl         one JSON line per step: request, answer, expectation, verdict
    report.md                the table of every step, then the full payloads
    NN-<phase>.http          the same steps as .http files for the VS Code extension httpYac or REST Client:
                             every request ready to send, with the recorded answer under it as comments
    http-client.env.json     base_url and the tenant's keys for those files (0600: it holds real keys)

API keys never appear in the transcript, report or .http files: they are written as {{admin_key}} and so on.
"""
import json
import os
import re
import time
import urllib.error
import urllib.parse
import ssl
import urllib.request
from contextlib import contextmanager
from datetime import datetime

KEY_VARS = {"admin": "admin_key", "ecom": "ecom_key", "other": "other_admin_key", "console": "console_key"}
_VAR = re.compile(r"\{\{(\w+)\}\}")
SHOWN_HEADERS = ("etag", "x-request-id", "retry-after", "deprecation", "sunset", "x-tenant-config-version")



def ssl_context():
    """HTTPS trust store. python.org builds of Python on macOS ship without root certificates (CERTIFICATE_VERIFY_FAILED
    until 'Install Certificates.command' is run), so prefer a CA bundle already in the venv: certifi, else the one
    botocore ships (boto3 is a requirement). Falls back to the system default. Verification is never turned off."""
    for finder in (lambda: __import__("certifi").where(), lambda: os.path.join(os.path.dirname(__import__("botocore").__file__), "cacert.pem")):
        try:
            path = finder()
            if os.path.isfile(path):
                return ssl.create_default_context(cafile=path)
        except ImportError:
            continue
    return ssl.create_default_context()

class StepFailed(Exception):
    """A step marked required=True did not come back as expected: the scenario cannot go on."""


def substitute(value, variables):
    """{{name}} in a string (also inside dicts and lists). A string that is only {{name}} becomes the variable itself."""
    if isinstance(value, str):
        whole = _VAR.fullmatch(value)
        if whole and whole.group(1) in variables:
            return variables[whole.group(1)]
        return _VAR.sub(lambda m: str(variables.get(m.group(1), m.group(0))), value)
    if isinstance(value, dict):
        return {k: substitute(v, variables) for k, v in value.items()}
    if isinstance(value, list):
        return [substitute(v, variables) for v in value]
    return value


def dig(body, path):
    """'data.options.0.option_id' from an answer, or None."""
    node = body
    for part in path.split("."):
        if isinstance(node, list) and part.isdigit() and int(part) < len(node):
            node = node[int(part)]
        elif isinstance(node, dict) and part in node:
            node = node[part]
        else:
            return None
    return node


class Reply:
    def __init__(self, status, body, headers, ok):
        self.status, self.body, self.headers, self.ok = status, body, headers, ok

    @property
    def data(self):
        return self.body.get("data") if isinstance(self.body, dict) else None

    def __repr__(self):
        return f"<Reply {self.status} ok={self.ok}>"


class HttpTransport:
    """A deployed function (a Lambda URL): plain HTTPS, no extra packages."""

    def __init__(self, base_url, timeout=60):
        self.base_url, self.timeout = base_url.rstrip("/"), timeout

    def __call__(self, method, path, headers, body):
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(self.base_url + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout, context=ssl_context()) as response:
                status, raw, got = response.status, response.read(), response.headers
        except urllib.error.HTTPError as error:
            status, raw, got = error.code, error.read(), error.headers
        try:
            parsed = json.loads(raw.decode() or "null")
        except ValueError:
            parsed = {"raw": raw.decode(errors="replace")[:2000]}
        return status, parsed, {k.lower(): v for k, v in got.items()}


class Run:
    def __init__(self, tenant, base_url, keys, transport, out_dir=None, quiet=False):
        self.tenant, self.base_url, self.keys = tenant, base_url, keys      # keys: {"admin": ..., "ecom": ..., "other": ...}
        self.transport, self.out_dir, self.quiet = transport, out_dir, quiet
        self.vars = {}
        self.bearers = set()        # names of the staff-token variables used (their values go to the env file, never the report)
        self.staff = {}             # {"owner": (tenant_slug, username, password), "manager": ..., "viewer": ...} for the staff phase
        self.steps = []
        self.phase_id, self.phase_title, self._n = "00", "", 0
        self.started = datetime.now().isoformat(timespec="seconds")

    # -- structure --------------------------------------------------------------------------------------------------
    @contextmanager
    def phase(self, phase_id, title):
        self.phase_id, self.phase_title, self._n = phase_id, title, 0
        self._say(f"\n== {phase_id} {title} ({self.tenant}) ==")
        yield self

    def _say(self, text):
        if not self.quiet:
            print(text, flush=True)

    # -- one step ---------------------------------------------------------------------------------------------------
    def call(self, title, method, path, *, body=None, query=None, key="admin", headers=None, expect=200, code=None,
             check=None, save=None, note=None, required=False, bearer=None):
        """Send one request. key: admin | ecom | other | console | none | bad (a made-up key).
        expect: a status or a tuple of statuses. code: the error_code the answer must carry. check: f(reply) -> None or a
        message (a failed extra assertion). save: {variable: 'data.dotted.path'} kept for later steps ({{variable}}).
        required: stop the scenario when this step does not come back as expected.
        bearer: the NAME of a saved variable holding a staff session token (key="console"): sent as Authorization: Bearer."""
        self._n += 1
        step_id = f"{self.phase_id}.{self._n:02d}"
        path = substitute(path, self.vars)
        body = substitute(body, self.vars) if body is not None else None
        query = substitute(query, self.vars) if query else None
        extra = substitute(headers or {}, self.vars)
        url = path + ("?" + "&".join(f"{k}={urllib.parse.quote(str(v), safe='')}" for k, v in query.items()) if query else "")
        send_headers = {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "nahoana-e2e/1"}
        if key in ("admin", "ecom", "other", "console"):
            send_headers["X-API-KEY"] = self.keys[key]
        elif key == "bad":
            send_headers["X-API-KEY"] = "not-a-real-key-" + "0" * 40
        if bearer:
            send_headers["Authorization"] = "Bearer " + str(self.vars[bearer])
            self.bearers.add(bearer)
        send_headers.update(extra)
        started = time.time()
        status, parsed, got = self.transport(method, url, send_headers, body)
        elapsed = int((time.time() - started) * 1000)
        wanted = tuple(expect) if isinstance(expect, (list, tuple)) else (expect,)
        problems = []
        if status not in wanted:
            problems.append(f"status {status}, expected {'/'.join(map(str, wanted))}")
        if code and (parsed or {}).get("error_code") != code:
            problems.append(f"error_code {(parsed or {}).get('error_code')!r}, expected {code!r}")
        reply = Reply(status, parsed, got, not problems)
        if check and not problems:
            message = check(reply)
            if message:
                problems.append(message)
        reply.ok = not problems
        if reply.ok and save and isinstance(parsed, dict):
            for var, dotted in save.items():
                value = dig(parsed, dotted)
                if value is not None:
                    self.vars[var] = value
        shown_headers = {k: v for k, v in got.items() if k in SHOWN_HEADERS}
        record = {
            "id": step_id, "phase": self.phase_id, "phase_title": self.phase_title, "title": title, "note": note,
            "method": method, "path": url, "key": key, "request_headers": self._redact(send_headers, key, bearer),
            "request_body": body, "status": status, "response_headers": shown_headers, "response_body": parsed,
            "expected": list(wanted), "expected_code": code, "ok": reply.ok, "problems": problems, "ms": elapsed,
            "kind": "expected failure" if min(wanted) >= 400 else "success",
        }
        self.steps.append(record)
        mark = "PASS" if reply.ok else "FAIL"
        self._say(f"  {mark} {step_id} {title}  [{method} {url.split('?')[0]} -> {status}{'' if reply.ok else ' !! ' + '; '.join(problems)}]")
        if required and not reply.ok:
            raise StepFailed(f"{step_id} {title}: {'; '.join(problems)}\n{json.dumps(parsed, indent=1)[:800]}")
        return reply

    def _redact(self, headers, key, bearer=None):
        out = {}
        for name, value in headers.items():
            if name == "Authorization" and bearer:
                out[name] = "Bearer {{" + bearer + "}}"
            elif name == "X-API-KEY":
                out[name] = "{{" + KEY_VARS[key] + "}}" if key in KEY_VARS else value if key == "bad" else value
            else:
                out[name] = value
        return out

    # -- results ----------------------------------------------------------------------------------------------------
    def counts(self):
        failed = [s for s in self.steps if not s["ok"]]
        return len(self.steps), len(self.steps) - len(failed), failed

    def write(self):
        """Write transcript.jsonl, report.md, the .http files and the environment file; returns the folder."""
        if not self.out_dir:
            return None
        os.makedirs(self.out_dir, exist_ok=True)
        with open(os.path.join(self.out_dir, "transcript.jsonl"), "w") as fh:
            for step in self.steps:
                fh.write(json.dumps(step, default=str, sort_keys=True) + "\n")
        with open(os.path.join(self.out_dir, "report.md"), "w") as fh:
            fh.write(self._report())
        phases = {}
        for step in self.steps:
            phases.setdefault((step["phase"], step["phase_title"]), []).append(step)
        for (pid, title), steps in phases.items():
            name = f"{pid}-{re.sub(r'[^a-z0-9]+', '-', title.lower()).strip('-')}.http"
            with open(os.path.join(self.out_dir, name), "w") as fh:
                fh.write(self._http(pid, title, steps))
        env_path = os.path.join(self.out_dir, "http-client.env.json")
        fd = os.open(env_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump({self.tenant: {"base_url": self.base_url, **{KEY_VARS[k]: v for k, v in self.keys.items() if k in KEY_VARS},
                                     **{name: self.vars[name] for name in sorted(self.bearers)}}}, fh, indent=2)
        os.chmod(env_path, 0o600)
        return self.out_dir

    def _report(self):
        total, passed, failed = self.counts()
        lines = [f"# {self.tenant}: scenario run {self.started}", "",
                 f"{passed}/{total} steps came back as expected" + (f", **{len(failed)} did not**" if failed else ""), "",
                 "| step | what | request | expected | got | |", "|---|---|---|---|---|---|"]
        for s in self.steps:
            exp = "/".join(map(str, s["expected"])) + (f" {s['expected_code']}" if s["expected_code"] else "")
            code = (s["response_body"] or {}).get("error_code") if isinstance(s["response_body"], dict) else None
            got = f"{s['status']}" + (f" {code}" if code else "")
            lines.append(f"| {s['id']} | {s['title']} | `{s['method']} {s['path'].split('?')[0]}` | {exp} | {got} | {'✅' if s['ok'] else '❌ ' + '; '.join(s['problems'])} |")
        lines += ["", "## Every request and answer", ""]
        for s in self.steps:
            lines += [f"### {s['id']} {s['title']}", "", f"`{s['method']} {s['path']}` as **{s['key']}** → **{s['status']}** ({s['ms']} ms), expected {s['expected']}"
                      + ("" if s["ok"] else f" ❌ {'; '.join(s['problems'])}"), ""]
            if s["note"]:
                lines += [f"> {s['note']}", ""]
            if s["request_body"] is not None:
                lines += ["Request body:", "", "```json", json.dumps(s["request_body"], indent=2, ensure_ascii=False), "```", ""]
            lines += ["Answer:", "", "```json", json.dumps(s["response_body"], indent=2, ensure_ascii=False, default=str), "```", ""]
        return "\n".join(lines)

    def _http(self, pid, title, steps):
        out = [f"# {self.tenant}: {pid} {title}",
               "# Open with the VS Code extension httpYac (or REST Client). Choose the environment named after the tenant",
               "# (http-client.env.json beside this file). Each request is ready to send; the recorded answer follows it.",
               "# Records created by earlier steps carry the real IDs of this run, so run the files in order, or re-run the script.", ""]
        for s in steps:
            out += [f"### {s['id']} {s['title']}", f"# expect {'/'.join(map(str, s['expected']))}"
                    + (f" {s['expected_code']}" if s["expected_code"] else "") + f" · got {s['status']} · {'ok' if s['ok'] else 'NOT AS EXPECTED'}"]
            if s["note"]:
                out.append(f"# {s['note']}")
            out.append(f"{s['method']} {{{{base_url}}}}{s['path']}")
            for name, value in s["request_headers"].items():
                if name not in ("Accept", "User-Agent"):
                    out.append(f"{name}: {value}")
            out.append("")
            if s["request_body"] is not None:
                out += [json.dumps(s["request_body"], indent=2, ensure_ascii=False), ""]
            out.append(f"# --- recorded answer: {s['status']} " + " ".join(f"{k}={v}" for k, v in s["response_headers"].items()))
            for line in json.dumps(s["response_body"], indent=2, ensure_ascii=False, default=str).splitlines():
                out.append("# " + line)
            out.append("")
        return "\n".join(out)
