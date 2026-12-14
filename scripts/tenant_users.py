#!/usr/bin/env python3
"""
Create a tenant's first staff user, or list its users (Phase 4 step 4.6).

The shared admin console can't create the first ADMIN of a new tenant (nobody
can log in yet), so an operator does it here:

    # first ADMIN of a tenant: a set-password link is written to a 0600 file
    python3 scripts/tenant_users.py --env-file .env.test --tenant-id alpha create \\
        --username owner --email owner@alpha.example --role ADMIN [--first-name Ana]

    # a Nahoana operator account (always needs an emailed code at login)
    python3 scripts/tenant_users.py --env-file .env.test --tenant-id alpha create \\
        --username nahoana-ops --email ops@nahoana.example --role SUPER_ADMIN

    python3 scripts/tenant_users.py --env-file .env.test --tenant-id alpha list

    # every tenant's users from tenant file(s): one file, or several (entries for a tenant are merged).
    # Tenants must already exist (provision_tenant.py); a user that already exists is skipped.
    python3 scripts/tenant_users.py --env-file .env.test from-files deploy/tenants/tenants.users.json
    python3 scripts/tenant_users.py --env-file .env.test from-files deploy/tenants/*.json

`create` goes through the same rules as POST /api/users/create (email and
username unique inside the tenant, case ignored; a deleted account with the
same email is reactivated). No password is ever chosen here: the link written
to .tenant-keys/<env>/<tenant_id>-set-password.txt (git-ignored; directory
0700, file 0600) opens the console's set-password page; it is valid for
STAFF_SET_PASSWORD_LINK_MINUTES (default 24 hours) and is never printed.
--send-email also emails the same link to the user through the tenant's own
sender.

Asks you to type the tenant ID before writing anything (--yes skips it).
"""
import argparse
import os
import sys
from datetime import datetime

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)

DEFAULT_KEYS_DIR = os.path.join(REPO_ROOT, ".tenant-keys")


class UsersError(Exception):
    """A refusal: printed as the error message, exit code 1."""


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--env-file", required=True)
    parser.add_argument("--tenant-id", help="the tenant (create and list)")
    parser.add_argument("--keys-dir", default=DEFAULT_KEYS_DIR, help=argparse.SUPPRESS)  # tests only
    parser.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create", help="create a user (or reactivate a deleted one)")
    create.add_argument("--username", required=True)
    create.add_argument("--email", required=True)
    create.add_argument("--role", default="ADMIN", help="VIEWER, MANAGER, ADMIN or SUPER_ADMIN (default ADMIN)")
    create.add_argument("--first-name")
    create.add_argument("--last-name")
    create.add_argument("--mfa", help="email or none (SUPER_ADMIN always needs a code)")
    create.add_argument("--send-email", action="store_true", help="also email the set-password link")
    sub.add_parser("list", help="list the tenant's users")
    files = sub.add_parser("from-files", help="create the users listed in tenant file(s), for every tenant in them")
    files.add_argument("files", nargs="+", metavar="FILE", help="tenant JSON file(s); only their `users` are used")
    args = parser.parse_args(argv)
    if args.command != "from-files" and not args.tenant_id:
        parser.error("--tenant-id is required for create and list")
    if args.command == "from-files" and args.tenant_id:
        parser.error("from-files takes its tenants from the files: don't pass --tenant-id")
    return args


def load_env(env_file):
    if not os.path.isfile(env_file):
        raise UsersError(f"env file not found: {env_file}")
    from dotenv import load_dotenv
    load_dotenv(env_file, override=True)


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
        raise UsersError("No terminal to confirm on: pass --yes to run non-interactively.")
    if input(f"Type the tenant ID ({args.tenant_id}) to proceed: ").strip() != args.tenant_id:
        raise UsersError("Not confirmed: nothing written.")


def link_file(args):
    from src.config.config import config
    from src.utils.tenant_key_file import keys_file_path

    return keys_file_path(args.keys_dir, f"{args.tenant_id}-set-password", config.get("TABLE_PREFIX", ""))


def write_link(path, user, link):
    """Append the set-password link to the owner-only file (directory 0700, file 0600)."""
    from src.utils.tenant_key_file import _secure

    _secure(path)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    os.chmod(path, 0o600)
    with os.fdopen(fd, "a") as fh:
        fh.write(f"# {datetime.now().isoformat(timespec='seconds')} {user.role} {user.username}\n")
        fh.write(f"{user.email}\t{link}\n")
        fh.flush()
        os.fsync(fh.fileno())


def tenant_or_refuse(tenant_id):
    from src.dao.tenant_dao import TenantDAO

    tenant = TenantDAO.get(tenant_id, consistent=True)
    if tenant is None:
        raise UsersError(f"Tenant {tenant_id!r} doesn't exist. Create it first: scripts/provision_tenant.py")
    return tenant


def create_one(args, tenant, fields):
    """Create (or reactivate) one user in `tenant`, write its set-password link. Returns (user, created, link file)."""
    from src.business_logic import user_logic
    from src.exceptions import UserRuleError
    from src.services import staff_email
    from src.utils.tenant_context import tenant_scope

    with tenant_scope(tenant):
        try:
            user, created, reset_code = user_logic.create_user(dict(fields), actor=None)
        except UserRuleError as e:
            raise UsersError(f"{e.message}" + (f" ({e.error_code})" if e.error_code else "")) from e
        link = staff_email.set_password_link(tenant.slug, user.username, reset_code)
        path = link_file(args)
        write_link(path, user, link)
        if getattr(args, "send_email", False):
            staff_email.send_set_password_email(user, reset_code, tenant.slug)
    return user, created, path


def run_from_files(args):
    """Create the users of every tenant in the file(s). Returns the number of failures."""
    from src.config.config import config
    from src.models.constants import ErrorCode
    from src.utils import tenant_files

    try:
        entries = [e for e in tenant_files.load(args.files) if e["users"]]
    except tenant_files.TenantFileError as e:
        raise UsersError(str(e)) from e
    if not entries:
        raise UsersError("The files list no users.")
    tenants = {}
    for entry in entries:
        tenants[entry["tenant_id"]] = tenant_or_refuse(entry["tenant_id"])      # all exist before anything is written
    prefix = config.get("TABLE_PREFIX")
    print(f"Environment file : {args.env_file}\nENVIRONMENT      : {config.get('ENVIRONMENT')}\n"
          f"TABLE_PREFIX     : {prefix!r}\nAWS region       : {config.get('AWS_REGION')}")
    for entry in entries:
        print(f"Users            : {entry['tenant_id']}: " + ", ".join(f"{u['username']} ({u.get('role', 'ADMIN')})" for u in entry["users"]))
    if not args.yes:
        if not sys.stdin.isatty():
            raise UsersError("No terminal to confirm on: pass --yes to run non-interactively.")
        if input(f"Type the table prefix ({prefix!r}) to create these users: ").strip() != prefix:
            raise UsersError("Not confirmed: nothing written.")
    failed = created = 0
    for entry in entries:
        one = argparse.Namespace(**{**vars(args), "tenant_id": entry["tenant_id"], "send_email": False})
        for u in entry["users"]:
            fields = {"username": u["username"], "email": u["email"], "role": u.get("role", "ADMIN")}
            for name, key in (("firstname", "first_name"), ("lastname", "last_name"), ("mfa", "mfa")):
                if u.get(key):
                    fields[name] = u[key]
            try:
                user, was_created, path = create_one(one, tenants[entry["tenant_id"]], fields)
                created += 1
                print(f"- {entry['tenant_id']}: {'created' if was_created else 'reactivated'} {user.role} {user.username!r}")
            except UsersError as e:
                if any(code in str(e) for code in (ErrorCode.EMAIL_TAKEN, ErrorCode.USERNAME_TAKEN)):
                    print(f"- {entry['tenant_id']}: {u['username']!r} already exists, skipped")
                else:
                    failed += 1
                    print(f"- {entry['tenant_id']}: {u['username']!r} FAILED: {e}", file=sys.stderr)
    print(f"\nDone: {created} created, {failed} failed. Set-password links: .tenant-keys/<env>/<tenant>-set-password.txt (never printed).")
    return failed


def run_create(args):
    from src.business_logic import user_logic
    from src.config.config import config
    from src.exceptions import UserRuleError
    from src.models.user import UserRole
    from src.services import staff_email
    from src.utils.tenant_context import tenant_scope

    if args.role not in UserRole.ALL:
        raise UsersError(f"Invalid role {args.role!r}. One of: {', '.join(UserRole.ALL)}")
    tenant = tenant_or_refuse(args.tenant_id)
    confirm(args, f"create {args.role} {args.username!r} <{args.email}> in tenant {args.tenant_id!r}")
    fields = {"username": args.username, "email": args.email, "role": args.role}
    for name, value in (("firstname", args.first_name), ("lastname", args.last_name), ("mfa", args.mfa)):
        if value:
            fields[name] = value
    user, created, path = create_one(args, tenant, fields)
    print(f"{'Created' if created else 'Reactivated'} {user.role} {user.username!r} ({user.user_id}).")
    print(f"Set-password link written to {path} (never printed; valid "
          f"{config['STAFF_AUTH']['SET_PASSWORD_LINK_MINUTES']} minutes).")
    if args.send_email:
        print("Link also emailed to the user (check the sender is verified for this tenant).")


def run_list(args):
    from src.dao.user_dao import UserDAO
    from src.utils.tenant_context import tenant_scope

    tenant = tenant_or_refuse(args.tenant_id)
    with tenant_scope(tenant):
        users = sorted(UserDAO.scan(), key=lambda u: (u.role, u.username or ""))
    print(f"{'user_id':<26} {'username':<20} {'role':<12} {'status':<10} {'locked':<7} email")
    for u in users:
        print(f"{u.user_id:<26} {(u.username or ''):<20} {u.role:<12} {u.status:<10} {str(u.is_locked()):<7} {u.email}")
    print(f"{len(users)} user(s) in tenant {args.tenant_id!r}.")


def main(argv=None):
    args = parse_args(argv)
    try:
        load_env(args.env_file)
        if args.command == "from-files":
            return 1 if run_from_files(args) else 0
        {"create": run_create, "list": run_list}[args.command](args)
    except UsersError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
