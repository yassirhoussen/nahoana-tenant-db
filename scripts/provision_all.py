#!/usr/bin/env python3
"""
Provision tenants end to end: registry row, settings, API keys and staff users, in one run.

    python3 scripts/provision_all.py --env-file .env.test \\
        --tenants-file deploy/tenants/tenants.json deploy/tenants/tenants.keys.json deploy/tenants/tenants.users.json

Two steps are available: `--keys-only` first (generate and record the keys locally, no AWS, no --env-file), then the
same command without it to deploy. Skipping the first step works: the deploy run generates what is missing itself.

Give one tenant file or several (entries for the same tenant_id are merged; format: scripts/lib/tenant_files.py).
For every tenant in them:

  1. the tenant is created through provision_tenant.py (skipped if it already exists);
  2. keys: any key scope the files don't supply (admin and ecom, or the tenant's `issue_keys`) is generated at
     random (same strength as `openssl rand -hex 128`) and RECORDED in the keys file (the given *.keys.json, else deploy/tenants/tenants.keys.json, created
     0600) before its hash is stored. A key already in the file is never replaced;
  3. users: the users listed are created through tenant_users.py (skipped if they exist). A tenant with no user
     listed gets a default master user:
         username yha, email ya.nahoana+<tenant_id>@gmail.com, role SUPER_ADMIN, first name "Y.", last name "A.".
     Every user without an explicit `mfa` gets mfa "email".

Each user's set-password link is written to .tenant-keys/<env>/<tenant>-set-password.txt (never printed).
Asks you to type the table prefix before writing anything (--yes skips it). Tables must already exist
(POST /api/platform/setup-db).
"""
import argparse
import json
import os
import secrets
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)
sys.path.insert(0, os.path.join(REPO_ROOT, "scripts"))

DEFAULT_SCOPES = ("admin", "ecom")
MASTER_USER = {"username": "yha", "role": "SUPER_ADMIN", "first_name": "Y.", "last_name": "A.", "mfa": "email"}
MASTER_EMAIL = "ya.nahoana+{tenant_id}@gmail.com"


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--env-file", help="environment to run against, e.g. .env.test (required unless --keys-only)")
    parser.add_argument("--tenants-file", metavar="FILE", nargs="+", action="extend", required=True,
                        help="tenant JSON file(s): tenants, keys and users may be in one file or spread over several")
    parser.add_argument("--keys-file", metavar="FILE",
                        help="where generated keys are recorded (default: the given *.keys.json, else deploy/tenants/tenants.keys.json)")
    parser.add_argument("--keys-dir", default=os.path.join(REPO_ROOT, ".tenant-keys"), help=argparse.SUPPRESS)  # tests only
    parser.add_argument("--keys-only", action="store_true",
                        help="only generate the missing keys and record them in the keys file: no environment file, no AWS, "
                             "nothing deployed. Run it first, then run again without it to deploy")
    parser.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    args = parser.parse_args(argv)
    if not args.keys_only and not args.env_file:
        parser.error("--env-file is required (unless --keys-only)")
    return args


def generate_keys_only(args):
    """Step 1 of 2: record a random key for every scope the files don't already supply. Local files only."""
    import provision_tenant as pt
    from scripts.lib import tenant_files

    keys_path = args.keys_file or tenant_files.keys_file_among(args.tenants_file)
    files = list(args.tenants_file) + ([keys_path] if keys_path not in args.tenants_file and os.path.isfile(keys_path) else [])
    entries = pt.load_tenants_file(files)
    print(f"Keys recorded in : {keys_path}   (nothing is sent to AWS)")
    for e in entries:
        gen = missing_keys(e)
        if gen:
            try:
                tenant_files.save_keys(keys_path, e["tenant_id"], {s: f"nk_{s}_{secrets.token_hex(128)}" for s in gen})
            except tenant_files.TenantFileError as err:
                raise pt.ProvisionError(str(err)) from err
        print(f"- {e['tenant_id']}: generated {', '.join(gen) or 'nothing (keys already recorded)'}")
    return 0


def with_defaults(entries):
    """Entries with the default master user added where a tenant lists none, and mfa 'email' where unset."""
    out = []
    for entry in entries:
        users = [dict(u) for u in entry["users"]] or [{**MASTER_USER, "email": MASTER_EMAIL.format(tenant_id=entry["tenant_id"])}]
        for user in users:
            user.setdefault("mfa", "email")
        out.append({"tenant_id": entry["tenant_id"], "users": users})
    return out


def missing_keys(entry):
    """Scopes this tenant should get that no file supplies."""
    scopes = [s.strip() for s in (entry.get("issue_keys") or ",".join(DEFAULT_SCOPES)).split(",") if s.strip()]
    return [s for s in scopes if s not in entry["keys"]]


def main(argv=None):
    args = parse_args(argv)
    import provision_tenant as pt
    import tenant_users as tu

    try:
        if args.keys_only:
            return generate_keys_only(args)
        pt.load_env(args.env_file)
        from src.config.config import config
        from src.dao.tenant.tenant_dao import TenantDAO
        from scripts.lib import tenant_files

        keys_path = args.keys_file or tenant_files.keys_file_among(args.tenants_file)
        files = list(args.tenants_file) + ([keys_path] if keys_path not in args.tenants_file and os.path.isfile(keys_path) else [])
        entries = pt.load_tenants_file(files)
        missing = pt.missing_tables()
        if missing:
            raise pt.ProvisionError("These tables don't exist: " + ", ".join(missing)
                                    + ".\nCreate them first: POST /api/platform/setup-db (platform key).")
        prefix = config.get("TABLE_PREFIX")
        new = [e for e in entries if TenantDAO.get(e["tenant_id"]) is None]
        nameless = [e["tenant_id"] for e in new if not e.get("name")]
        if nameless:
            raise pt.ProvisionError(f"No name given for new tenant(s): {', '.join(nameless)}. Nothing written.")
        users_by_tenant = {e["tenant_id"]: e["users"] for e in with_defaults(entries)}
        print(f"Environment file : {args.env_file}\nENVIRONMENT      : {config.get('ENVIRONMENT')}\n"
              f"TABLE_PREFIX     : {prefix!r}\nAWS region       : {config.get('AWS_REGION')}\nKeys recorded in : {keys_path}")
        for e in entries:
            state = "new" if e in new else "exists"
            gen = missing_keys(e) if e in new else []
            print(f"- {e['tenant_id']} ({state}): keys to generate: {', '.join(gen) or 'none'}; users: "
                  + ", ".join(f"{u['username']} ({u.get('role', 'ADMIN')})" for u in users_by_tenant[e["tenant_id"]]))
        if not args.yes:
            if not sys.stdin.isatty():
                raise pt.ProvisionError("No terminal to confirm on: pass --yes to run non-interactively.")
            if input(f"Type the table prefix ({prefix!r}) to provision these {len(entries)} tenant(s): ").strip() != prefix:
                raise pt.ProvisionError("Not confirmed: nothing written.")

        for e in new:                                   # 2. generate what's missing, record it before any hash is stored
            gen = missing_keys(e)
            if gen:
                try:
                    tenant_files.save_keys(keys_path, e["tenant_id"], {s: f"nk_{s}_{secrets.token_hex(128)}" for s in gen})
                except tenant_files.TenantFileError as err:
                    raise pt.ProvisionError(str(err)) from err
        if new:
            files = list(args.tenants_file) + ([keys_path] if keys_path not in args.tenants_file else [])
        failed = 0
        if new:                                         # 1. tenants + keys
            tenants_args = argparse.Namespace(**{**vars(args), "tenants_file": files, "tenant_id": None, "name": None,
                                                 "slug": None, "settings": None, "issue_keys": None, "label": None, "yes": True})
            failed += pt.run_many(tenants_args)
        users_doc = {"tenants": [{"tenant_id": t, "users": u} for t, u in users_by_tenant.items()]}   # 3. users
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
            json.dump(users_doc, fh)
        try:
            users_args = argparse.Namespace(env_file=args.env_file, keys_dir=args.keys_dir, yes=True, files=[fh.name], tenant_id=None)
            failed += tu.run_from_files(users_args)
        finally:
            os.unlink(fh.name)
        return 1 if failed else 0
    except (pt.ProvisionError, tu.UsersError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
