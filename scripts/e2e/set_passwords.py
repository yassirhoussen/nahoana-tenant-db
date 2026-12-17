#!/usr/bin/env python3
"""
Give the example tenants' staff users a password, so the staff-session scenarios (phase 10) can sign in.

    python3 scripts/e2e/set_passwords.py --env-file .env.test [--base-url URL]

scripts/tenant_users.py created the users and wrote each one's set-password link to
.tenant-keys/test/<tenant>-set-password.txt. This script takes the reset code out of each link, generates a strong random password
per user, writes the passwords to .tenant-keys/test/<tenant>-e2e-passwords.txt (0600, git-ignored) BEFORE using them, and
sets them through POST /api/users/reset-password (the console key from the env file). Nothing is printed except
a count: passwords and codes never appear on screen. A link that was already used or expired is reported and skipped.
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

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)
from scripts.e2e.engine import ssl_context                                  # noqa: E402
from scripts.e2e.run import DEFAULT_KEYS_DIR, TENANT_IDS, default_base_url   # noqa: E402
from scripts.e2e.tenants import TENANTS                                        # noqa: E402

ROLES = ("owner", "manager", "viewer")


def read_env(path):
    values = {}
    for line in open(path):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def strong_password():
    pool = string.ascii_letters + string.digits
    return "".join(secrets.choice(pool) for _ in range(14)) + "-Aa1"


def post(base_url, console_key, body):
    request = urllib.request.Request(base_url.rstrip("/") + "/api/users/reset-password", method="POST", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "X-API-KEY": console_key, "X-Client-IP": "10.0.0.1"})
    try:
        with urllib.request.urlopen(request, timeout=60, context=ssl_context()) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code


def read_passwords(path):
    found = {}
    if os.path.exists(path):
        for line in open(path):
            if line.strip() and not line.startswith("#"):
                user, _, password = line.rstrip("\n").partition("\t")
                found[user] = password
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--env-file", required=True)
    parser.add_argument("--base-url")
    parser.add_argument("--keys-dir", default=DEFAULT_KEYS_DIR)
    args = parser.parse_args(argv)
    console_key = read_env(args.env_file).get("X_API_KEY_CONSOLE")
    if not console_key:
        raise SystemExit("X_API_KEY_CONSOLE is not in the env file")
    base_url = args.base_url or default_base_url()
    done = skipped = 0
    for tenant in TENANTS:
        tid = tenant["tenant_id"]
        link_file = os.path.join(args.keys_dir, f"{tid}-set-password.txt")
        pw_file = os.path.join(args.keys_dir, f"{tid}-e2e-passwords.txt")
        if not os.path.exists(link_file):
            print(f"{tid}: no set-password file: create the users first (scripts/provision_all.py)")
            continue
        existing = read_passwords(pw_file)
        links = {}
        for line in open(link_file):
            m = re.search(r"username=([^&\s]+)&reset_code=([^&\s]+)", line)
            if m:
                links[m.group(1)] = m.group(2)                      # the latest link of each user wins
        for role in ROLES:
            username = f"{tid}-{role}"
            if username in existing:
                skipped += 1
                continue
            if username not in links:
                print(f"{tid}: no link for {username}")
                continue
            password = strong_password()
            os.makedirs(os.path.dirname(pw_file), mode=0o700, exist_ok=True)
            fd = os.open(pw_file, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            os.chmod(pw_file, 0o600)
            with os.fdopen(fd, "a") as fh:
                fh.write(f"{username}\t{password}\n")
                fh.flush()
                os.fsync(fh.fileno())
            status = post(base_url, console_key, {"tenant_slug": tenant["slug"], "username": username, "reset_code": links[username], "new_password": password})
            if status == 200:
                done += 1
            else:
                print(f"{username}: the password was not set (HTTP {status}); the link may be used or expired (re-create the user's link with scripts/tenant_users.py)")
                lines = [l for l in open(pw_file) if not l.startswith(username + "\t")]
                open(pw_file, "w").writelines(lines)
    print(f"passwords set: {done}, already set: {skipped}")


if __name__ == "__main__":
    main()
