"""
Staff sign-in flow against the DEPLOYED test function: one real user, a real emailed code.

Two steps, because the 6-digit code arrives by email and must be typed in by a person:

    python3 tests/live_staff_check.py --env-file .env.test --step login            # password + code request
    python3 tests/live_staff_check.py --env-file .env.test --step verify --otp 123456   # the checks

`--step login`: sets the user's password (from the set-password link `scripts/tenant_users.py` wrote), tries a wrong password and an
unknown user (both must answer the same 401), then signs in. The user has `mfa: email`, so the answer is `mfa_required` and a code is
emailed. The challenge (valid 5 minutes) and the password are kept in a 0600 state file under .tenant-keys/test/, never printed.
`--step verify --otp <code>`: verifies the code, then checks what a signed-in ADMIN may and may not do (listed in the output), and
signs out. If the 5 minutes passed, run `--step login` again (a new code is sent).

Create the user first (the email follows ya.nahoana+<tenant slug>_<username>@gmail.com):
    python3 scripts/tenant_users.py --env-file .env.test --tenant-id alpha create --username livecheck \\
        --email ya.nahoana+alpha-bakery_livecheck@gmail.com --role ADMIN --mfa email

Refuses to run unless TABLE_PREFIX is nh_test_. Creates one category and purges it again.
"""
import argparse
import json
import os
import re
import secrets
import string
import sys
import urllib.error
import urllib.request

sys.path.insert(0, ".")
from scripts.e2e.engine import ssl_context  # noqa: E402
from scripts.e2e.run import default_base_url, read_env_value  # noqa: E402

failures = []


def say(ok, text):
    print(("PASS " if ok else "FAIL ") + text)
    if not ok:
        failures.append(text)


def call(base, method, path, key, body=None, bearer=None):
    headers = {"Content-Type": "application/json", "X-API-KEY": key, "X-Client-IP": "10.0.0.7"}
    if bearer:
        headers["Authorization"] = f"Bearer {bearer}"
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(base.rstrip("/") + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=60, context=ssl_context()) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as error:
        status, raw = error.code, error.read()
    try:
        parsed = json.loads(raw.decode() or "null")
    except ValueError:
        parsed = {}
    return status, (parsed if isinstance(parsed, dict) else {})


def strong_password():
    return "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(14)) + "-Aa1"


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    p.add_argument("--env-file", required=True)
    p.add_argument("--step", required=True, choices=("login", "verify"))
    p.add_argument("--otp")
    p.add_argument("--tenant-id", default="alpha")
    p.add_argument("--slug", default="alpha-bakery")
    p.add_argument("--username", default="livecheck")
    p.add_argument("--keys-dir", default=".tenant-keys/test")
    p.add_argument("--base-url")
    args = p.parse_args()
    if read_env_value(args.env_file, "TABLE_PREFIX") != "nh_test_":
        sys.exit("Refusing: TABLE_PREFIX must be nh_test_ (this check only runs against the test environment).")
    console = read_env_value(args.env_file, "X_API_KEY_CONSOLE")
    platform = read_env_value(args.env_file, "X_API_KEY_PLATFORM")
    if not console:
        sys.exit("X_API_KEY_CONSOLE is not in the env file")
    base = args.base_url or default_base_url()
    state_path = os.path.join(args.keys_dir, f"{args.tenant_id}-{args.username}-live-state.json")
    who = {"tenant_slug": args.slug, "username": args.username}

    if args.step == "login":
        state = json.load(open(state_path)) if os.path.exists(state_path) else {}
        if not state.get("password"):
            code = None
            for line in open(os.path.join(args.keys_dir, f"{args.tenant_id}-set-password.txt")):
                m = re.search(rf"username={re.escape(args.username)}&reset_code=([^&\s]+)", line)
                if m:
                    code = m.group(1)
            if not code:
                sys.exit("No set-password link for this user: create it with scripts/tenant_users.py")
            password = strong_password()
            status, body = call(base, "POST", "/api/users/reset-password", console, {**who, "reset_code": code, "new_password": password})
            say(status == 200, f"set the password from the set-password link (HTTP {status})")
            if status != 200:
                sys.exit(1)
            state["password"] = password
            fd = os.open(state_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as fh:
                json.dump(state, fh)
        status, body = call(base, "POST", "/api/users/login", console, {**who, "password": strong_password()})
        status2, body2 = call(base, "POST", "/api/users/login", console, {"tenant_slug": args.slug, "username": "nobody-here", "password": strong_password()})
        say(status == 401 and status2 == 401 and body.get("message") == body2.get("message"),
            f"wrong password and unknown user answer the same 401 (HTTP {status}/{status2}, same message: {body.get('message') == body2.get('message')})")
        status, body = call(base, "POST", "/api/users/login", console, {**who, "password": state["password"]})
        data = body.get("data") or {}
        say(status == 200 and data.get("mfa_required") is True and bool(data.get("challenge_token")), f"sign-in asks for the emailed code (HTTP {status}, mfa_required={data.get('mfa_required')})")
        if failures:
            sys.exit(1)
        state["challenge_token"] = data["challenge_token"]
        fd = os.open(state_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump(state, fh)
        print("A 6-digit code was emailed to the user. Valid for 5 minutes. Next:\n"
              f"  .venv/bin/python tests/live_staff_check.py --env-file {args.env_file} --step verify --otp <code>")
        return 0

    state = json.load(open(state_path))
    status, body = call(base, "POST", "/api/users/verify-otp", console, {"challenge_token": state["challenge_token"], "otp": args.otp})
    data = body.get("data") or {}
    token = data.get("access_token")
    say(status == 200 and bool(token), f"the emailed code signs the user in (HTTP {status}{'' if token else ', ' + str(body.get('message'))})")
    if not token:
        sys.exit(1)
    s, b = call(base, "GET", "/api/categories/list", console, bearer=token)
    say(s == 200, f"ADMIN reads the tenant's categories (HTTP {s})")
    s, b = call(base, "GET", "/api/categories/list", console)
    say(s == 401 and b.get("error_code") == "SESSION_REQUIRED", f"console key without a session is refused (HTTP {s} {b.get('error_code')})")
    s, b = call(base, "GET", "/api/categories/list", console, bearer="not-a-real-token")
    say(s == 401, f"a made-up token is refused (HTTP {s} {b.get('error_code')})")
    if platform:
        s, b = call(base, "POST", "/api/platform/setup-db", console, {}, bearer=token)
        say(s in (401, 403), f"a staff session cannot use a platform route (HTTP {s})")
    s, b = call(base, "POST", "/api/categories/create", console, {"name": f"live-staff-check-{secrets.token_hex(3)}"}, bearer=token)
    cid = (b.get("data") or {}).get("category_id")
    say(s == 201 and bool(cid), f"ADMIN creates a category (HTTP {s})")
    if cid:
        s, b = call(base, "DELETE", f"/api/categories/purge/{cid}", console, bearer=token)
        say(s == 200, f"ADMIN purges it again (HTTP {s})")
    s, b = call(base, "POST", "/api/users/token/refresh", console, bearer=token)
    say(s == 200, f"token refresh answers (HTTP {s})")
    s, b = call(base, "POST", "/api/users/logout", console, bearer=token)
    say(s == 200, f"sign out (HTTP {s})")
    s, b = call(base, "GET", "/api/categories/list", console, bearer=token)
    say(s == 401 and b.get("error_code") == "SESSION_REVOKED", f"the signed-out token is refused (HTTP {s} {b.get('error_code')})")
    s, b = call(base, "POST", "/api/users/verify-otp", console, {"challenge_token": state["challenge_token"], "otp": args.otp})
    say(s in (400, 401, 403, 404, 410), f"the same code cannot be used twice (HTTP {s})")
    state.pop("challenge_token", None)          # the code is spent; the password stays so the next run needs only a new code
    fd = os.open(state_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(state, fh)
    print("\nAll live staff checks passed." if not failures else f"\n{len(failures)} check(s) failed.")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
