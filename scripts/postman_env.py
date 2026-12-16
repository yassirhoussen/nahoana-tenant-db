#!/usr/bin/env python3
"""
Fill a Postman environment from the files that already hold the secrets, so nobody copies keys by hand.

    python3 scripts/postman_env.py --env-file .env.test                      # alpha (+ beta as the "other" tenant)
    python3 scripts/postman_env.py --env-file .env.test --tenant alpha --other-tenant beta --name "nahoana-tenant-db TEST (alpha)"

Reads:   deploy/tenants/tenants.json, tenants.keys.json, tenants.users.json (override with --tenants-file, repeatable)
         the env file's X_API_KEY_CONSOLE and X_API_KEY_PLATFORM
         postman/nahoana-tenant-db.environment.json for base_url and the variable list (override with --base-url)
Writes:  postman/local/<tenant>.environment.json   (gitignored: it holds real keys; import it into Postman)

Never prints a key. A key that can't be found is left empty and reported by name, so you know what to provision
(docs/HOWTO/HOWTO_POSTMAN.md, docs/HOWTO/HOWTO_CREATE_TENANT.md).
"""
import argparse
import glob
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

TEMPLATE = os.path.join(REPO, "postman", "nahoana-tenant-db.environment.json")


def read_env(path):
    values = {}
    with open(path) as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, _, value = line.partition("=")
                values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--env-file", required=True, help="the Lambda's env file, e.g. .env.test")
    parser.add_argument("--tenants-file", action="append", help="default: every deploy/tenants/*.json")
    parser.add_argument("--tenant", default="alpha", help="tenant_id the requests act as (default alpha)")
    parser.add_argument("--other-tenant", default="beta", help="tenant_id for the isolation requests (default beta; '' for none)")
    parser.add_argument("--base-url", help="default: the template environment's base_url")
    parser.add_argument("--name", help="environment name shown in Postman")
    parser.add_argument("--out", help="default: postman/local/<tenant>.environment.json")
    args = parser.parse_args(argv)

    from scripts.lib import tenant_files
    paths = args.tenants_file or sorted(glob.glob(os.path.join(REPO, "deploy", "tenants", "*.json")))
    try:
        entries = {e["tenant_id"]: e for e in tenant_files.load(paths)}
    except tenant_files.TenantFileError as e:
        sys.exit(f"ERROR: {e}")
    if args.tenant not in entries:
        sys.exit(f"ERROR: tenant {args.tenant!r} is not in {', '.join(paths)} (found: {', '.join(entries) or 'none'})")
    env = read_env(args.env_file)
    template = json.load(open(TEMPLATE))
    values = {v["key"]: v for v in template["values"]}

    def put(key, value):
        values[key]["value"] = value or ""
        return bool(value)

    tenant = entries[args.tenant]
    other = entries.get(args.other_tenant) if args.other_tenant else None
    found = {
        "admin_key": put("admin_key", (tenant.get("keys") or {}).get("admin")),
        "ecom_key": put("ecom_key", (tenant.get("keys") or {}).get("ecom")),
        "other_admin_key": put("other_admin_key", ((other or {}).get("keys") or {}).get("admin")),
        "console_key": put("console_key", env.get("X_API_KEY_CONSOLE")),
        "platform_key": put("platform_key", env.get("X_API_KEY_PLATFORM")),
    }
    put("tenant_slug", tenant.get("slug") or args.tenant)
    users = tenant.get("users") or []
    staff = next((u for u in users if u.get("role") == "SUPER_ADMIN"), users[0] if users else None)
    put("staff_username", staff["username"] if staff else "")
    operator_tenant = entries.get("nahoana")
    if operator_tenant:
        put("operator_tenant_slug", operator_tenant.get("slug") or "nahoana")
        ops = operator_tenant.get("users") or []
        op = next((u for u in ops if u.get("role") == "SUPER_ADMIN"), ops[0] if ops else {"username": "yha"})
        put("operator_username", op["username"])
    if args.base_url:
        put("base_url", args.base_url)
    template["name"] = args.name or f"nahoana-tenant-db ({args.tenant})"
    template["values"] = list(values.values())

    out = args.out or os.path.join(REPO, "postman", "local", f"{args.tenant}.environment.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(template, f, indent=2)
        f.write("\n")
    print(f"wrote {os.path.relpath(out, REPO)}  (tenant {args.tenant}, slug {values['tenant_slug']['value']}, staff user {values['staff_username']['value'] or '-'})")
    missing = [k for k, ok in found.items() if not ok]
    if missing:
        print("left empty (provision them, see docs/HOWTO/HOWTO_POSTMAN.md): " + ", ".join(missing))
    print("left for you: staff_password (the password the staff user set through the reset email), and operator_password for the platform collection")


if __name__ == "__main__":
    main()
