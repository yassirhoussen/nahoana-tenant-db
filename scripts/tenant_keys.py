#!/usr/bin/env python3
"""
List, issue and revoke a tenant's API keys: key rotation (Phase 3 record 3.D7).

Usage, from the repo root:

    python3 scripts/tenant_keys.py --env-file .env.test --tenant alpha list
    python3 scripts/tenant_keys.py --env-file .env.test --tenant alpha issue --scopes ecom --label "rotation 2027-01"
    python3 scripts/tenant_keys.py --env-file .env.test --tenant alpha revoke --key-id 3f9a1c07b2de

Rotation (no downtime):
  1. issue a new key of the same scope
  2. configure the consumer (storefront or admin console) with it, deploy,
     and check its traffic works
  3. revoke the old key by its key_id (shown by `list`, and next to each key
     in the keys file)

- list: every key of the tenant, active and revoked: key_id (the first 12
  hex characters of its SHA-256, not secret), scope, status, label, dates.
  Never shows a plaintext key (only hashes are stored).
- issue: same as provision_tenant.py --issue-keys: the plaintext is appended
  to .tenant-keys/<prod|test|local>/<tenant_id>.txt before the hash is
  stored, and never printed.
- revoke: marks one key revoked (a key_id prefix of 8+ characters that
  matches exactly one of this tenant's keys), and marks its line
  "# REVOKED <date>" in the keys file. Refuses to revoke the tenant's last
  active key of a scope (that consumer would be cut off) unless
  --allow-last. Takes effect at once for new Lambda containers; warm
  containers keep their cached copy for up to 60 s (the platform cache TTL).
  For a leaked key, also consider suspending the tenant.

issue and revoke show the environment and ask for the tenant ID to be typed
(--yes skips it). Keys are rows of the platform TenantApiKeys table.
"""
import argparse
import os
import sys

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(SCRIPTS_DIR))
sys.path.insert(0, SCRIPTS_DIR)

import provision_tenant  # noqa: E402  (shared: load_env, confirm, issue_keys, keys_file)
from provision_tenant import ProvisionError  # noqa: E402

MIN_KEY_ID_PREFIX = 8


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--env-file", required=True, help="environment to run against, e.g. .env.test")
    parser.add_argument("--tenant", dest="tenant_id", required=True, help="tenant_id")
    parser.add_argument("--keys-dir", default=provision_tenant.DEFAULT_KEYS_DIR, help=argparse.SUPPRESS)  # tests
    parser.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    p_issue = sub.add_parser("issue")
    p_issue.add_argument("--scopes", required=True, help="comma-separated: admin, ecom")
    p_issue.add_argument("--label", help="label stored with each key (default: '<scope> key, <date>')")
    p_revoke = sub.add_parser("revoke")
    p_revoke.add_argument("--key-id", required=True, help=f"key_id from `list` ({MIN_KEY_ID_PREFIX}+ characters)")
    p_revoke.add_argument("--allow-last", action="store_true",
                          help="allow revoking the tenant's last active key of that scope")
    return parser.parse_args(argv)


def load_tenant(tenant_id):
    from src.dao.tenant.tenant_dao import TenantDAO

    tenant = TenantDAO.get(tenant_id)
    if tenant is None:
        raise ProvisionError(f"Unknown tenant: {tenant_id!r}")
    return tenant


def cmd_list(args, tenant):
    from src.dao.tenant.tenant_api_key_dao import TenantApiKeyDAO

    keys = TenantApiKeyDAO.list_for_tenant(tenant.tenant_id)
    print(f"Tenant {tenant.tenant_id!r} ({tenant.name}): {len(keys)} key(s)")
    for k in keys:
        revoked = f"  revoked {k.revoked_at}" if k.revoked_at else ""
        print(f"  {k.key_id}  {k.scope:<5}  {k.status:<7}  created {k.created_at}{revoked}  {k.label or ''}")


def cmd_issue(args, tenant):
    scopes = provision_tenant._scopes(args.scopes)
    provision_tenant.confirm(args, f"issue {', '.join(scopes)} key(s) for tenant {tenant.tenant_id!r} ({tenant.name})")
    path = provision_tenant.issue_keys(args, tenant.tenant_id, scopes)
    print(f"Issued {', '.join(scopes)} key(s). Plaintext appended to {path}.")
    print("Next: configure the consumer with the new key, check it works, then revoke the old one.")


def cmd_revoke(args, tenant):
    from src.dao.tenant.tenant_api_key_dao import TenantApiKeyDAO
    from scripts.lib.tenant_key_file import mark_revoked

    prefix = args.key_id.strip().lower()
    if len(prefix) < MIN_KEY_ID_PREFIX:
        raise ProvisionError(f"--key-id needs at least {MIN_KEY_ID_PREFIX} characters.")
    keys = TenantApiKeyDAO.list_for_tenant(tenant.tenant_id)
    matches = [k for k in keys if k.key_hash.startswith(prefix)]
    if not matches:
        raise ProvisionError(f"No key of tenant {tenant.tenant_id!r} has key_id {prefix!r} (see `list`).")
    if len(matches) > 1:
        raise ProvisionError(f"key_id {prefix!r} matches {len(matches)} keys; give more characters.")
    key = matches[0]
    if not key.is_active:
        raise ProvisionError(f"Key {key.key_id} is already {key.status}.")
    others = [k for k in keys if k.is_active and k.scope == key.scope and k.key_hash != key.key_hash]
    if not others and not args.allow_last:
        raise ProvisionError(
            f"Key {key.key_id} is tenant {tenant.tenant_id!r}'s last active {key.scope} key: revoking it cuts "
            f"that consumer off. Issue a replacement first, or pass --allow-last."
        )
    provision_tenant.confirm(args, f"revoke {key.scope} key {key.key_id} ({key.label or 'no label'}) "
                                   f"of tenant {tenant.tenant_id!r}")
    TenantApiKeyDAO.revoke(key)
    print(f"Revoked {key.scope} key {key.key_id}. Warm Lambda containers may accept it for up to 60 s more.")
    path = provision_tenant.keys_file(args, tenant.tenant_id)
    if mark_revoked(path, key.key_id):
        print(f"Marked it revoked in {path}.")
    else:
        print(f"(Not found in {path}: nothing to mark there.)")


def main(argv=None):
    args = parse_args(argv)
    try:
        provision_tenant.load_env(args.env_file)
        tenant = load_tenant(args.tenant_id)
        {"list": cmd_list, "issue": cmd_issue, "revoke": cmd_revoke}[args.command](args, tenant)
    except ProvisionError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
