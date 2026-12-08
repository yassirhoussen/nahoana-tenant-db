#!/usr/bin/env python3
"""
Provision a tenant: create its registry row and issue its API keys
(docs/MULTI_TENANCY_ROADMAP.md, Phase 3; Phase 3 record 3.7, 3.D6).

Usage, from the repo root:

    # new tenant: registry row + one admin and one ecom key
    python3 scripts/provision_tenant.py --env-file .env.test --tenant-id alpha \\
        --name "Alpha Test Bakery" [--settings alpha.json]

    # existing tenant: issue more keys (e.g. a rotation); nothing else changes
    python3 scripts/provision_tenant.py --env-file .env.test --tenant-id alpha \\
        --issue-keys ecom --label "storefront, rotation 2027-01"

What it does:
- validates the tenant ID (validate_tenant_id(): lowercase, 1-31 chars,
  starts with a letter; "platform" reserved)
- checks that every table of the environment exists. It creates none: the
  shared tables are created once per environment by
  POST /api/platform/setup-db, and a new tenant only adds records.
- creates the tenant row (atomic: refused if the tenant_id already exists),
  with the settings file if given, validated like scripts/tenant_settings.py
  set (unknown keys and invalid values refused; missing required fields
  reported, not refused). Never sets legacy_token_secret (Sweet Vanilla only,
  Phase 10), email.sender_verified (run tenant_settings.py verify-sender) or
  a cache TTL over 60 s (needs the tenant's recorded acceptance:
  tenant_settings.py set --accept-cache-risk).
- issues the keys and appends their plaintext to
  .tenant-keys/<env>/<tenant_id>.txt (git-ignored; directory 0700, file 0600;
  <env> is prod for TABLE_PREFIX nh_, test for nh_test_, local otherwise;
  format in src/utils/tenant_key_file.py).
  Each key is written to that file BEFORE its hash is stored, so a working
  key can't exist without its plaintext having been kept. Only the SHA-256
  is stored in DynamoDB. The plaintext is never printed.

An existing tenant's name and settings are changed with
scripts/tenant_settings.py, never here. Listing, issuing and revoking keys
(rotation): scripts/tenant_keys.py.

Asks you to type the tenant ID before writing anything (shows the
environment, table prefix and region first). --yes skips the prompt, for
non-interactive use.
"""
import argparse
import json
import os
import sys
from datetime import datetime
from decimal import Decimal

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)

DEFAULT_KEYS_DIR = os.path.join(REPO_ROOT, ".tenant-keys")
DEFAULT_NEW_TENANT_SCOPES = ("admin", "ecom")


class ProvisionError(Exception):
    """A refusal: printed as the error message, exit code 1."""


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--env-file", required=True, help="environment to run against, e.g. .env.test")
    parser.add_argument("--tenant-id", required=True, help="the tenant's ID, e.g. alpha")
    parser.add_argument("--name", help="display name (new tenant only)")
    parser.add_argument("--settings", metavar="FILE", help="JSON settings file (new tenant only)")
    parser.add_argument("--issue-keys", metavar="SCOPES",
                        help="comma-separated key scopes to issue (admin, ecom). "
                             "Default for a new tenant: admin,ecom. Required for an existing one.")
    parser.add_argument("--label", help="label stored with each issued key (default: '<scope> key, <date>')")
    parser.add_argument("--keys-dir", default=DEFAULT_KEYS_DIR, help=argparse.SUPPRESS)  # tests only
    parser.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    return parser.parse_args(argv)


def load_env(env_file):
    """Load the env file. Must run before anything under src/ is imported."""
    if not os.path.isfile(env_file):
        raise ProvisionError(f"env file not found: {env_file}")
    from dotenv import load_dotenv
    load_dotenv(env_file, override=True)


def _scopes(value):
    from src.models.tenant_api_key import ApiKeyScope

    scopes = [s.strip() for s in value.split(",") if s.strip()]
    unknown = [s for s in scopes if s not in ApiKeyScope.ALL]
    if not scopes or unknown:
        raise ProvisionError(f"--issue-keys: unknown or empty scope(s) {unknown or value!r}; "
                             f"allowed: {', '.join(ApiKeyScope.ALL)}")
    return scopes


def load_settings(path):
    """The settings file as a TenantSettings, after the same checks as tenant_settings.py set."""
    from src.models.tenant_settings import CacheSettings, TenantSettings

    with open(path) as fh:
        data = json.load(fh, parse_float=Decimal)
    if not isinstance(data, dict):
        raise ProvisionError("The settings file must contain a JSON object.")
    if "legacy_token_secret" in data:
        raise ProvisionError("legacy_token_secret is never set by this script (Sweet Vanilla only, Phase 10).")
    if "sender_verified" in (data.get("email") or {}):
        raise ProvisionError("email.sender_verified can't be set from a file; "
                             "run scripts/tenant_settings.py verify-sender after provisioning.")
    if set(CacheSettings.ACCEPTANCE_FIELDS) & set(data.get("cache") or {}):
        raise ProvisionError("cache.long_ttl_accepted_by/_at can't be set from a file; "
                             "use scripts/tenant_settings.py set --accept-cache-risk.")
    errors = TenantSettings.validate(data, require_complete=False)
    if errors:
        raise ProvisionError("Invalid settings:\n" + "\n".join(f"  - {e}" for e in errors))
    return TenantSettings.from_dict(data)


def missing_tables():
    """Names of this environment's tables that don't exist."""
    from botocore.exceptions import ClientError

    from src.models.tenant import Tenant
    from src.models.tenant_api_key import TenantApiKey
    from src.services.dynamodb_service import get_dynamodb
    from src.utils.db_setup import tenant_tables

    client = get_dynamodb().meta.client
    missing = []
    for model_cls in [Tenant, TenantApiKey] + tenant_tables():
        name = model_cls.get_table_name()
        try:
            client.describe_table(TableName=name)
        except ClientError as e:
            if e.response["Error"]["Code"] != "ResourceNotFoundException":
                raise
            missing.append(name)
    return missing


def keys_file(args, tenant_id):
    from src.config.config import config
    from src.utils.tenant_key_file import keys_file_path

    return keys_file_path(args.keys_dir, tenant_id, config.get("TABLE_PREFIX", ""))


def confirm(args, action):
    from src.config.config import config

    print(f"Environment file : {args.env_file}")
    print(f"ENVIRONMENT      : {config.get('ENVIRONMENT')}")
    print(f"TABLE_PREFIX     : {config.get('TABLE_PREFIX')!r}")
    print(f"AWS region       : {config.get('AWS_REGION')}")
    print(f"Action           : {action}")
    if args.yes:
        return
    if not sys.stdin.isatty():
        raise ProvisionError("No terminal to confirm on: pass --yes to run non-interactively.")
    answer = input(f"Type the tenant ID ({args.tenant_id}) to proceed: ").strip()
    if answer != args.tenant_id:
        raise ProvisionError("Not confirmed: nothing written.")


def issue_keys(args, tenant_id, scopes):
    """Write each key's plaintext to the keys file, then store its hash. Returns the file path."""
    from src.dao.tenant_api_key_dao import TenantApiKeyDAO
    from src.utils.tenant_key_file import append_keys

    today = datetime.now().date().isoformat()
    keys = [TenantApiKeyDAO.new_key(tenant_id, scope, args.label or f"{scope} key, {today}") for scope in scopes]
    path = keys_file(args, tenant_id)
    append_keys(path, tenant_id, [(r.scope, r.key_id, r.label, plaintext) for plaintext, r in keys])
    stored = []
    for _plaintext, record in keys:
        try:
            TenantApiKeyDAO.create(record)
        except Exception as e:
            not_stored = [r.scope for _p, r in keys if r not in stored]
            raise ProvisionError(
                f"Storing a key failed ({e}). Keys written to {path} but NOT stored: "
                f"{', '.join(not_stored)} (the last entries of the file). They don't work; "
                "delete those lines and rerun with --issue-keys."
            ) from e
        stored.append(record)
    return path


def run(args):
    from src.dao.tenant_dao import TenantDAO
    from src.exceptions import TenantIdError
    from src.models.tenant import Tenant
    from src.models.tenant_settings import TenantSettings
    from src.utils.tenant_ids import validate_tenant_id

    try:
        validate_tenant_id(args.tenant_id)
    except TenantIdError as e:
        raise ProvisionError(str(e)) from e

    missing = missing_tables()
    if missing:
        raise ProvisionError(
            "These tables don't exist: " + ", ".join(missing)
            + ".\nCreate every table of this environment first: POST /api/platform/setup-db (platform key)."
        )

    existing = TenantDAO.get(args.tenant_id)
    if existing is not None:
        if args.name or args.settings:
            raise ProvisionError(f"Tenant {args.tenant_id!r} already exists. Change its settings with "
                                 "scripts/tenant_settings.py; this script only issues more keys for it (--issue-keys).")
        if not args.issue_keys:
            raise ProvisionError(f"Tenant {args.tenant_id!r} already exists. To issue more keys: --issue-keys admin,ecom")
        scopes = _scopes(args.issue_keys)
        confirm(args, f"issue {', '.join(scopes)} key(s) for existing tenant {args.tenant_id!r} ({existing.name})")
        path = issue_keys(args, args.tenant_id, scopes)
        print(f"Issued {', '.join(scopes)} key(s) for {args.tenant_id!r}. Plaintext appended to {path}.")
        return

    if not args.name:
        raise ProvisionError("--name is required for a new tenant.")
    settings = load_settings(args.settings) if args.settings else TenantSettings.from_dict({})
    scopes = _scopes(args.issue_keys) if args.issue_keys else list(DEFAULT_NEW_TENANT_SCOPES)
    confirm(args, f"create tenant {args.tenant_id!r} ({args.name}) and issue {', '.join(scopes)} key(s)")

    tenant = Tenant(tenant_id=args.tenant_id, name=args.name, settings=settings)
    if not TenantDAO.create_if_absent(tenant):
        raise ProvisionError(f"Tenant {args.tenant_id!r} was created by someone else meanwhile: nothing written.")
    print(f"Created tenant {args.tenant_id!r} ({args.name}).")
    try:
        path = issue_keys(args, args.tenant_id, scopes)
    except ProvisionError as e:
        raise ProvisionError(f"{e}\nThe tenant row exists; rerun with --issue-keys to issue its keys.") from e
    print(f"Issued {', '.join(scopes)} key(s). Plaintext written to {path} (never printed, not stored).")

    ts = f"python3 scripts/tenant_settings.py --env-file {args.env_file} --tenant {args.tenant_id}"
    required = [e for e in TenantSettings.validate(settings.to_dict()) if e.endswith(": required")]
    print("\nNext:")
    if required:
        print("  - settings still required before the tenant can take orders:")
        for e in required:
            print(f"      {e}")
        print(f"    {ts} set --file <json>")
    if settings.email.sender:
        print(f"  - {ts} verify-sender")
    print(f"  - {ts} validate")
    print(f"  - configure each consumer with its key from {path}")


def main(argv=None):
    args = parse_args(argv)
    try:
        load_env(args.env_file)
        run(args)
    except ProvisionError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
