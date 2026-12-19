#!/usr/bin/env python3
"""
Backfill the email / username claim rows for users created before Phase 4
(UserClaims; Phase 4 record 4.18). Run once per environment BEFORE deploying
the code that enforces uniqueness through claims, and again after.

    python3 scripts/backfill_user_claims.py --env-file .env.test            # dry run, every tenant
    python3 scripts/backfill_user_claims.py --env-file .env.test --apply
    python3 scripts/backfill_user_claims.py --env-file .env.test --tenant-id alpha --apply

For every user (deleted ones too: a deleted account keeps its claims) it
lowercases and trims the email (stored lowercase from now on) and writes the
`email#<lower>` and `username#<lower>` claim rows with a conditional put, so it
is idempotent and safe to rerun. Two users that share an email or a username
(case ignored) are a CONFLICT: nothing is written for the loser and the pair is
reported; resolve it by hand (rename or delete one) and rerun. Exit code 1 when
any conflict remains. Dry run is the default.
"""
import argparse
import os
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--env-file", required=True)
    parser.add_argument("--tenant-id", help="only this tenant (default: every tenant)")
    parser.add_argument("--apply", action="store_true", help="write the claims (default: dry run)")
    return parser.parse_args(argv)


def backfill_tenant(tenant, apply):
    """Returns {"users", "created", "existing", "conflicts": [...], "emails_lowercased"} for one tenant."""
    from src.dao.tenant.user_claim_dao import UserClaimDAO
    from src.dao.tenant.user_dao import UserDAO
    from src.models.tenant.user_claim import UserClaim
    from src.utils.tenant_context import tenant_scope

    planned = {}
    out = {"users": 0, "created": 0, "existing": 0, "conflicts": [], "emails_lowercased": 0}
    with tenant_scope(tenant):
        users = sorted(UserDAO.scan(), key=lambda u: str(u.created_at or ""))
        for user in users:
            out["users"] += 1
            email = (user.email or "").strip().lower()
            if email != user.email:
                out["emails_lowercased"] += 1
                if apply:
                    user.email = email
                    UserDAO.save(user)
            for label, key in (("email", UserClaim.email_key(email)), ("username", UserClaim.username_key(user.username))):
                owner = UserClaimDAO.get_claim(key)
                if owner is not None:
                    if owner.user_id == user.user_id:
                        out["existing"] += 1
                    else:
                        out["conflicts"].append(f"{label} {key.split('#', 1)[1]!r}: {user.user_id} vs {owner.user_id}")
                    continue
                if planned.get(key, user.user_id) != user.user_id:  # dry run: an earlier user would hold it
                    out["conflicts"].append(f"{label} {key.split('#', 1)[1]!r}: {user.user_id} vs {planned[key]}")
                    continue
                planned[key] = user.user_id
                if apply:
                    if not UserClaimDAO.create_if_absent(UserClaim(key, user.user_id), "attribute_not_exists(claim_key)"):
                        out["conflicts"].append(f"{label} {key.split('#', 1)[1]!r}: claimed by someone else meanwhile")
                        continue
                out["created"] += 1
    return out


def main(argv=None):
    args = parse_args(argv)
    if not os.path.isfile(args.env_file):
        print(f"ERROR: env file not found: {args.env_file}", file=sys.stderr)
        return 1
    from dotenv import load_dotenv
    load_dotenv(args.env_file, override=True)

    from src.config.config import config
    from src.dao.tenant.tenant_dao import TenantDAO

    print(f"ENVIRONMENT {config.get('ENVIRONMENT')}, TABLE_PREFIX {config.get('TABLE_PREFIX')!r}, "
          f"region {config.get('AWS_REGION')}, {'APPLY' if args.apply else 'dry run'}")
    tenants = [TenantDAO.get(args.tenant_id, consistent=True)] if args.tenant_id else TenantDAO.scan()
    if args.tenant_id and tenants[0] is None:
        print(f"ERROR: tenant {args.tenant_id!r} doesn't exist", file=sys.stderr)
        return 1
    conflicts = 0
    for tenant in sorted(tenants, key=lambda t: t.tenant_id):
        r = backfill_tenant(tenant, args.apply)
        verb = "created" if args.apply else "would create"
        print(f"{tenant.tenant_id}: {r['users']} user(s), {verb} {r['created']} claim(s), {r['existing']} already present, "
              f"{r['emails_lowercased']} email(s) to lowercase, {len(r['conflicts'])} conflict(s)")
        for line in r["conflicts"]:
            print(f"  CONFLICT {line}")
        conflicts += len(r["conflicts"])
    return 1 if conflicts else 0


if __name__ == "__main__":
    sys.exit(main())
