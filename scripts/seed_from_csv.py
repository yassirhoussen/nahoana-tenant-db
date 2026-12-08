#!/usr/bin/env python3
"""Seed a deployed nahoana-tenant-db function's DB by hitting its own REST API
with rows read from CSV files in seeds/ — one CSV per table, filename and
header matching the table's (possibly TABLE_PREFIX-prefixed) name and
attribute names, e.g. seeds/test_Categories.csv -> the "test_Categories"
table via POST /api/categories/bulk-create.

The seeds/*.csv files are raw DynamoDB dumps: top-level scalar attributes
are already plain values, but list/map attributes (options, images,
customization_groups, location, ...) still carry one or more levels of
DynamoDB's typed-attribute wrapper (e.g. {"M": {"name": {"S": "..."}}}) —
an artifact of how they were exported. This script recursively strips that
wrapper (deep_convert) before sending, so the payload matches what each
create/bulk-create endpoint actually expects (plain JSON, the same shape
as the corresponding model's to_dict()).

Usage:
  # Resolve the Function URL + admin key automatically from AWS + .env.test
  python3 scripts/seed_from_csv.py --function-name test-nahoana-tenant-db --env-file .env.test

  # Or point at an explicit URL/key
  python3 scripts/seed_from_csv.py --base-url https://xxx.lambda-url.ca-central-1.on.aws --api-key <ADMIN_KEY>

  # Preview payloads without making any request
  python3 scripts/seed_from_csv.py --function-name test-nahoana-tenant-db --env-file .env.test --dry-run

  # Only seed specific domains
  python3 scripts/seed_from_csv.py --function-name test-nahoana-tenant-db --env-file .env.test --only categories,items

Users are skipped by default: POST /api/users/bulk-create overwrites
password_hash with a fresh random value and sends a real "set your
password" email to every user's address, regardless of what the CSV's
password_hash column contains. Pass --include-users to opt in anyway.
"""
import argparse
import csv
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request

SEEDS_DIR_DEFAULT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "seeds")


def _ssl_context():
    """Some python.org macOS builds ship without access to the system CA
    store, causing CERTIFICATE_VERIFY_FAILED on an otherwise-valid host.
    Prefer certifi's bundle when available; fall back to the default
    context (which works fine on most other installs) otherwise."""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()

DDB_TYPE_KEYS = {"S", "N", "B", "BOOL", "NULL", "M", "L", "SS", "NS", "BS"}


def deep_convert(value):
    """Recursively strips DynamoDB typed-attribute wrappers ({"S": "x"},
    {"N": "1"}, {"BOOL": true}, {"M": {...}}, {"L": [...]}, ...) at any
    depth, leaving plain JSON-native values. Values that were never
    wrapped (already-plain dicts/lists/scalars) pass through unchanged."""
    if isinstance(value, dict):
        if len(value) == 1:
            ((key, inner),) = value.items()
            if key in DDB_TYPE_KEYS:
                if key == "M":
                    return {k: deep_convert(v) for k, v in inner.items()}
                if key == "L":
                    return [deep_convert(v) for v in inner]
                if key == "NULL":
                    return None
                if key == "BOOL":
                    return bool(inner)
                # S / N / B / SS / NS / BS — inner value is already the plain form
                return inner
        return {k: deep_convert(v) for k, v in value.items()}
    if isinstance(value, list):
        return [deep_convert(v) for v in value]
    return value


# Per-domain config: which CSV columns are JSON-encoded (list/map) attributes
# needing json.loads + deep_convert, vs. plain scalar columns passed through
# as-is (the create/bulk-create handlers' own safe_int/safe_decimal/
# normalize_bool coerce strings fine — see CLAUDE.md "Boolean normalization").
DOMAINS = [
    {
        "label": "categories",
        "match_suffix": "Categories",
        "method": "POST",
        "path": "/api/categories/bulk-create",
        "json_columns": {},
    },
    {
        "label": "items",
        "match_suffix": "Items",
        "method": "POST",
        "path": "/api/items/bulk-create",
        "json_columns": {
            "combo_items": list,
            "customization_groups": list,
            "images": list,
            "options": list,
            "related_items": list,
            "sizes": list,
        },
    },
    {
        "label": "markets",
        "match_suffix": "Markets",
        "method": "POST",
        "path": "/api/markets/create",
        "json_columns": {
            "excluded_dates": list,
            "extra_dates": list,
            "location": dict,
            "messages": list,
            "notes": list,
            "operation_days": list,
        },
    },
    {
        "label": "users",
        "match_suffix": "Users",
        "method": "POST",
        "path": "/api/users/bulk-create",
        "json_columns": {},
        "side_effects_warning": (
            "POST /api/users/bulk-create overwrites password_hash with a fresh "
            "random value and sends a real 'set your password' email to every "
            "user's address."
        ),
    },
]


def find_domain_for_csv(filename):
    base = os.path.splitext(filename)[0]
    for domain in DOMAINS:
        if base.endswith(domain["match_suffix"]):
            return domain
    return None


def build_payload_row(row, json_columns):
    payload = {}
    for key, raw_value in row.items():
        if key is None:
            continue
        if key in json_columns:
            value = (raw_value or "").strip()
            if not value:
                payload[key] = json_columns[key]()
            else:
                payload[key] = deep_convert(json.loads(value))
        else:
            payload[key] = raw_value
    return payload


def load_csv_payload(csv_path, json_columns):
    with open(csv_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        return [build_payload_row(row, json_columns) for row in reader]


def load_api_key_from_env_file(path):
    if not path or not os.path.exists(path):
        return None
    with open(path) as f:
        for raw in f:
            line = raw.strip()
            # A tenant's admin key; the tenant to seed is implied by the key.
            if line.startswith("TENANT_ADMIN_API_KEY="):
                return line.split("=", 1)[1].strip()
    return None


def resolve_base_url(args):
    if args.base_url:
        return args.base_url.rstrip("/")
    if args.function_name:
        try:
            import boto3
        except ImportError:
            print("❌ boto3 not installed — pass --base-url instead, or `pip install boto3`.", file=sys.stderr)
            sys.exit(1)
        client = boto3.client("lambda", region_name=args.region)
        resp = client.get_function_url_config(FunctionName=args.function_name)
        return resp["FunctionUrl"].rstrip("/")
    print("❌ Pass --base-url or --function-name.", file=sys.stderr)
    sys.exit(1)


def resolve_api_key(args):
    if args.api_key:
        return args.api_key
    env_file = args.env_file
    if not env_file:
        for candidate in (".env.test", ".env"):
            if os.path.exists(candidate):
                env_file = candidate
                break
    key = load_api_key_from_env_file(env_file)
    if not key:
        print(
            f"❌ No TENANT_ADMIN_API_KEY found (checked {env_file!r}). Pass --api-key (the tenant's admin key) or --env-file.",
            file=sys.stderr,
        )
        sys.exit(1)
    print(f"ℹ️  Using TENANT_ADMIN_API_KEY from {env_file}")
    return key


def call_api(base_url, api_key, method, path, payload):
    url = f"{base_url}{path}"
    body = json.dumps(payload).encode()
    req = urllib.request.Request(
        url,
        data=body,
        method=method,
        headers={"Content-Type": "application/json", "X-API-KEY": api_key},
    )
    try:
        with urllib.request.urlopen(req, timeout=300, context=_ssl_context()) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, {"raw_body": raw}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", help="Function URL to call, e.g. https://xxx.lambda-url.ca-central-1.on.aws")
    parser.add_argument("--function-name", help="Resolve --base-url via AWS (aws lambda get-function-url-config)")
    parser.add_argument("--region", default="ca-central-1", help="Region for --function-name (default: ca-central-1)")
    parser.add_argument("--api-key", help="X-API-KEY value: the admin key of the tenant to seed (the key selects the tenant)")
    parser.add_argument("--env-file", help="Read TENANT_ADMIN_API_KEY from this file (default: .env.test, then .env)")
    parser.add_argument("--seeds-dir", default=SEEDS_DIR_DEFAULT, help="Directory of seed CSVs (default: seeds/)")
    parser.add_argument("--only", help="Comma-separated domain labels to seed (categories,items,markets,users)")
    parser.add_argument("--skip", help="Comma-separated domain labels to skip")
    parser.add_argument("--include-users", action="store_true", help="Opt in to seeding users (see side-effects warning)")
    parser.add_argument("--dry-run", action="store_true", help="Print payloads without making any request")
    parser.add_argument("-y", "--yes", action="store_true", help="Skip the confirmation prompt")
    args = parser.parse_args()

    only = {s.strip() for s in args.only.split(",")} if args.only else None
    skip = {s.strip() for s in args.skip.split(",")} if args.skip else set()

    if not os.path.isdir(args.seeds_dir):
        print(f"❌ Seeds directory not found: {args.seeds_dir}", file=sys.stderr)
        sys.exit(1)

    jobs = []
    for filename in sorted(os.listdir(args.seeds_dir)):
        if not filename.endswith(".csv"):
            continue
        domain = find_domain_for_csv(filename)
        if not domain:
            print(f"⚠️  Skipping {filename} — no matching domain (expected suffix like Categories/Items/Markets/Users)")
            continue
        if only is not None and domain["label"] not in only:
            continue
        if domain["label"] in skip:
            continue
        if domain["label"] == "users" and not args.include_users:
            print(f"ℹ️  Skipping {filename} (users) — pass --include-users to opt in.")
            print(f"   {domain['side_effects_warning']}")
            continue
        jobs.append((filename, domain))

    if not jobs:
        print("Nothing to seed (check --only/--skip/--include-users and seeds-dir contents).")
        return

    base_url = resolve_base_url(args)
    api_key = None if args.dry_run else resolve_api_key(args)

    print(f"\nTarget: {base_url}")
    print("Plan:")
    for filename, domain in jobs:
        path = os.path.join(args.seeds_dir, filename)
        count = sum(1 for _ in open(path, encoding="utf-8")) - 1
        print(f"  {domain['method']} {domain['path']}  <-  {filename} ({count} row(s))")
    if "users" in [d["label"] for _, d in jobs]:
        print(f"\n⚠️  {[d for _, d in jobs if d['label'] == 'users'][0]['side_effects_warning']}")

    if not args.dry_run and not args.yes:
        confirm = input("\nProceed? [y/N]: ").strip().lower()
        if confirm != "y":
            print("Aborted.")
            return

    for filename, domain in jobs:
        path = os.path.join(args.seeds_dir, filename)
        payload = load_csv_payload(path, domain["json_columns"])
        if not payload:
            print(f"\n{filename}: no rows, skipping.")
            continue

        print(f"\n=== {filename} -> {domain['method']} {domain['path']} ({len(payload)} row(s)) ===")
        if args.dry_run:
            print(json.dumps(payload, indent=2)[:2000])
            if len(json.dumps(payload)) > 2000:
                print("... (truncated)")
            continue

        status, resp = call_api(base_url, api_key, domain["method"], domain["path"], payload)
        print(f"HTTP {status}")
        data = resp.get("data") if isinstance(resp, dict) else None
        if isinstance(data, dict) and ("created" in data or "errors" in data):
            created = data.get("created", [])
            errors = data.get("errors", [])
            print(f"  created: {len(created)}  errors: {len(errors)}")
            for err in errors:
                print(f"  ⚠️  {err}")
        else:
            print(f"  {json.dumps(resp)[:500]}")

        # Markets endpoint geocodes each record server-side against Nominatim
        # (1 req/sec rate limit, see CLAUDE.md) — space out domains a little
        # as a courtesy even though each domain is a single batched request.
        time.sleep(1)

    print("\nDone.")


if __name__ == "__main__":
    main()
