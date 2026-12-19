#!/usr/bin/env python3
"""
Show, edit and validate a tenant's business settings (Phase 2 record, 2.5).

Settings live in Tenant.settings (platform `Tenants` table), modelled by
TenantSettings and its section classes in src/models/tenant/tenant_settings.py
(fields, defaults, required fields and validation rules). Until the
platform API exists (roadmap Phase 7), this script is how they're edited.

Usage (from the repo root). --env-file picks the environment (e.g. .env.test);
without it, the process env vars are used (plus .env in development):

    python3 scripts/tenant_settings.py --env-file .env.test --tenant acme show
    python3 scripts/tenant_settings.py --tenant acme show
    python3 scripts/tenant_settings.py --tenant acme set --file acme.json
    python3 scripts/tenant_settings.py --tenant acme set --file acme.json --replace
    python3 scripts/tenant_settings.py --tenant acme set --file cache.json --accept-cache-risk "Jane Doe, jane@acme.test"
    python3 scripts/tenant_settings.py --tenant acme validate
    python3 scripts/tenant_settings.py --tenant acme verify-sender
    python3 scripts/tenant_settings.py --tenant acme fill-defaults

- show: the tenant's settings with defaults filled in, then any required
  field not set yet.
- fill-defaults: stores the platform default (config["LIMITS"]) in every `limits` field the tenant doesn't
  have yet, e.g. for a tenant created before limits were stored on it. Never changes a value already set.
  New tenants get them from provision_tenant.py.
- set: deep-merges the JSON file into the stored settings (or replaces them
  with --replace), validates, and writes. Invalid values or unknown keys
  abort without writing. Missing required keys are reported but allowed, so
  a tenant can be configured in steps; `validate` is the completeness gate.
  Changing email.sender resets email.sender_verified to false.
  email.sender_verified can't be set from a file.
  Cache TTLs over 60 s (cache.*_ttl above 60, or "container") are refused
  unless --accept-cache-risk "<name/email of the tenant's representative>"
  is given: the consequences are printed and the acceptance is recorded in
  cache.long_ttl_accepted_by / _at (onboarding, Phase 2 record 2.14). Needed
  again whenever the cache TTLs change to values that include one over
  60 s. The acceptance fields can't be set from a file.
- validate: full check including required keys. Exit code 1 if incomplete.
- verify-sender: asks SES whether email.sender (or its domain) is a verified
  identity in this account and records the answer in email.sender_verified.
  Until it's true, the tenant's emails fail (they never fall back to
  another sender). A tenant with no email.sender uses the shared platform
  sender (SES_SHARED_SENDER) and needs no verification here.
"""
import argparse
import json
import os
import sys
from datetime import datetime
from decimal import Decimal

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# The env file must be loaded before src.config is imported, so --env-file is
# read here, ahead of the full argument parsing in main().
_pre = argparse.ArgumentParser(add_help=False)
_pre.add_argument("--env-file")
_env_file = _pre.parse_known_args()[0].env_file
if _env_file:
    if not os.path.isfile(_env_file):
        sys.exit(f"env file not found: {_env_file}")
    from dotenv import load_dotenv
    load_dotenv(_env_file, override=True)
elif os.getenv("ENVIRONMENT", "development") == "development":
    from dotenv import load_dotenv
    load_dotenv()

from src.config.config import config  # noqa: E402
from src.dao.tenant.tenant_dao import TenantDAO  # noqa: E402
from src.exceptions import TenantVersionConflict  # noqa: E402
from src.models.tenant.tenant_settings import CacheSettings, TenantSettings  # noqa: E402


def _deep_merge(base, update):
    merged = dict(base)
    for key, value in update.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def _json(obj):
    return json.dumps(obj, indent=2, sort_keys=True, default=str)


def _load_tenant(tenant_id):
    tenant = TenantDAO.get_fresh(tenant_id)   # fresh: the save is refused if the tenant changes after this read
    if tenant is None:
        sys.exit(f"Unknown tenant: {tenant_id!r}")
    return tenant


def _save(tenant, settings: TenantSettings):
    tenant.settings = settings
    tenant.updated_at = datetime.now().isoformat()
    try:
        TenantDAO.save(tenant)
    except TenantVersionConflict:
        sys.exit(f"The tenant {tenant.tenant_id!r} changed since it was read (someone else saved it): nothing was written. Run the command again.")


def _missing(settings_dict):
    return [e for e in TenantSettings.validate(settings_dict) if e.endswith(": required")]


def _apply_cache_acceptance(merged, old_cache, accepted_by):
    """
    Keep the recorded acceptance, or record a new one, for cache TTLs over
    60 s. Exits without saving when a longer TTL is requested without
    --accept-cache-risk.
    """
    cache = dict(merged.get("cache") or {})
    for field in CacheSettings.ACCEPTANCE_FIELDS:  # carried over, never from the file
        value = getattr(old_cache, field)
        if value is not None:
            cache[field] = value
        else:
            cache.pop(field, None)
    try:
        new_cache = CacheSettings.from_dict({k: v for k, v in cache.items()
                                             if k not in CacheSettings.ACCEPTANCE_FIELDS})
    except Exception:  # invalid values: reported by validate() below
        merged["cache"] = cache
        return
    ttls_changed = new_cache.ttls() != old_cache.ttls()
    needs_acceptance = new_cache.has_long_ttl() and (ttls_changed or not old_cache.long_ttl_accepted())
    if needs_acceptance:
        print(CacheSettings.CONSEQUENCES)
        if not accepted_by:
            print("\nNot saved. These cache TTLs need the tenant's acceptance of the above: "
                  'rerun with --accept-cache-risk "<name/email of who accepted>".')
            sys.exit(1)
        cache["long_ttl_accepted_by"] = accepted_by
        cache["long_ttl_accepted_at"] = datetime.now().isoformat(timespec="seconds")
        print(f"\nAcceptance recorded: {accepted_by}.")
    elif accepted_by:
        print("--accept-cache-risk ignored: no cache TTL over 60 s is being set.")
    merged["cache"] = cache


def cmd_show(tenant, _args):
    current = tenant.settings.to_dict()
    print(_json(current))
    missing = _missing(current)
    if missing:
        print("\nRequired, not set yet:")
        for e in missing:
            print(f"  - {e}")


def cmd_set(tenant, args):
    with open(args.file) as fh:
        update = json.load(fh, parse_float=Decimal)
    if not isinstance(update, dict):
        sys.exit("The settings file must contain a JSON object.")
    if "sender_verified" in (update.get("email") or {}):
        sys.exit("email.sender_verified can't be set from a file; run verify-sender.")
    if set(CacheSettings.ACCEPTANCE_FIELDS) & set(update.get("cache") or {}):
        sys.exit("cache.long_ttl_accepted_by/_at can't be set from a file; use --accept-cache-risk.")

    old_sender = tenant.settings.email.sender
    old_cache = tenant.settings.cache
    merged = update if args.replace else _deep_merge(tenant.settings.to_dict(), update)
    _apply_cache_acceptance(merged, old_cache, args.accept_cache_risk)

    errors = TenantSettings.validate(merged, require_complete=False)
    if errors:
        print("Not saved. Invalid settings:")
        for e in errors:
            print(f"  - {e}")
        sys.exit(1)
    settings = TenantSettings.from_dict(merged)
    new_sender = settings.email.sender
    if new_sender != old_sender:
        settings.email.sender_verified = False
    _save(tenant, settings)
    print(f"Saved settings for tenant {tenant.tenant_id!r}.")
    missing = _missing(settings.to_dict())
    if missing:
        print("Still missing (required before the tenant can take orders):")
        for e in missing:
            print(f"  - {e}")
    if new_sender and new_sender != old_sender:
        print(f"email.sender changed to {new_sender!r}: run verify-sender before emails can go out.")


def cmd_fill_defaults(tenant, _args):
    filled = tenant.settings.limits.fill_defaults()
    if not filled:
        print(f"Tenant {tenant.tenant_id!r} already has every limit stored: {_json(tenant.settings.limits.to_dict())}")
        return
    _save(tenant, tenant.settings)
    print(f"Stored the platform defaults for {', '.join(filled)} on tenant {tenant.tenant_id!r}:")
    print(_json(tenant.settings.limits.to_dict()))


def cmd_validate(tenant, _args):
    errors = TenantSettings.validate(tenant.settings.to_dict())
    if errors:
        print(f"Tenant {tenant.tenant_id!r} settings are incomplete or invalid:")
        for e in errors:
            print(f"  - {e}")
        sys.exit(1)
    print(f"Tenant {tenant.tenant_id!r} settings are valid and complete.")


def cmd_verify_sender(tenant, _args):
    import boto3

    sender = tenant.settings.email.sender
    if not sender:
        print("No email.sender set: this tenant uses the shared platform sender "
              f"({config.get('SES_SHARED_SENDER') or 'SES_SHARED_SENDER not configured'}).")
        return
    domain = sender.split("@", 1)[1]
    ses = boto3.client("ses", region_name=config.get("AWS_REGION", "ca-central-1"))
    attrs = ses.get_identity_verification_attributes(Identities=[sender, domain])["VerificationAttributes"]
    statuses = {identity: attrs.get(identity, {}).get("VerificationStatus", "NotFound")
                for identity in (sender, domain)}
    verified = "Success" in statuses.values()
    tenant.settings.email.sender_verified = verified
    _save(tenant, tenant.settings)
    for identity, status in statuses.items():
        print(f"  {identity}: {status}")
    print(f"email.sender_verified = {verified}")
    if not verified:
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--env-file", help="environment to run against, e.g. .env.test (loaded before anything else)")
    parser.add_argument("--tenant", required=True, help="tenant_id")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("show")
    p_set = sub.add_parser("set")
    p_set.add_argument("--file", required=True, help="JSON file with the settings to write")
    p_set.add_argument("--replace", action="store_true", help="replace all settings instead of merging")
    p_set.add_argument("--accept-cache-risk", metavar="WHO",
                       help="record that WHO (the tenant's representative) accepted the consequences "
                            "of cache TTLs over 60 s")
    sub.add_parser("validate")
    sub.add_parser("verify-sender")
    sub.add_parser("fill-defaults")
    args = parser.parse_args()

    tenant = _load_tenant(args.tenant)
    {"show": cmd_show, "set": cmd_set, "validate": cmd_validate,
     "verify-sender": cmd_verify_sender, "fill-defaults": cmd_fill_defaults}[args.command](tenant, args)


if __name__ == "__main__":
    main()
