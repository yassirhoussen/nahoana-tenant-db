#!/usr/bin/env python3
"""
Show and change a tenant's branding (docs/ADMIN_CONSOLE_BRANDING_CUSTOMIZATION_REQUEST.md).

Branding is its own record per tenant (TenantBranding). Only a Nahoana operator changes it, with this script; a tenant
cannot. A tenant with no record reads as the defaults.

    python3 scripts/tenant_branding.py --env-file .env.test --tenant acme show
    python3 scripts/tenant_branding.py --env-file .env.test --tenant acme set --file acme-branding.json
    python3 scripts/tenant_branding.py --env-file .env.test --tenant acme set --public-mode full
    python3 scripts/tenant_branding.py --env-file .env.test --tenant acme clear

- show: the stored branding, `public_mode` and whether it has been customized (`branding_customized`).
- set: merges the JSON object in --file (and/or --public-mode) into the stored branding, validates every value first
  (unknown field, bad colour, bad URL and unknown font are refused, nothing written), then writes the record, bumps the
  tenant's config_version (the console refetches) and records one audit event, in one transaction. A field set to
  null clears it. Fields: logo_url, login_hero_url, tagline, primary_color, light_color, background_color,
  accent_color, surface_color, ink_color, sidebar_color, sidebar_ink_color, logo_dark_url, favicon_url,
  welcome_image_url, font, preset, public_mode.
- clear: puts every field back to its default and branding_customized to false (public_mode is kept).

Emails use the first six fields only; the rest are for the admin console. `public_mode` ("generic" by default) decides
whether the sign-in page may show the tenant's own look before login.

Asks you to type the tenant ID before writing anything (--yes skips it).
"""
import argparse
import json
import os
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--env-file", required=True)
    parser.add_argument("--tenant", required=True, help="the tenant ID")
    parser.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("show", help="print the branding")
    setter = sub.add_parser("set", help="change branding fields")
    setter.add_argument("--file", help="JSON object of fields to set (null clears one)")
    setter.add_argument("--public-mode", choices=("generic", "full"), help="what the sign-in page may show")
    sub.add_parser("clear", help="reset branding to the defaults")
    args = parser.parse_args(argv)
    if args.command == "set" and not (args.file or args.public_mode):
        parser.error("set needs --file and/or --public-mode")
    return args


def load_env(env_file):
    if not os.path.isfile(env_file):
        sys.exit(f"env file not found: {env_file}")
    from dotenv import load_dotenv
    load_dotenv(env_file, override=True)


def confirm(args, action):
    from src.config.config import config

    print(f"Environment file : {args.env_file}")
    print(f"ENVIRONMENT      : {config.get('ENVIRONMENT')}")
    print(f"TABLE_PREFIX     : {config.get('TABLE_PREFIX')!r}")
    print(f"Action           : {action}")
    if args.yes:
        return
    if not sys.stdin.isatty():
        sys.exit("No terminal to confirm on: pass --yes to run non-interactively.")
    if input(f"Type the tenant ID ({args.tenant}) to proceed: ").strip() != args.tenant:
        sys.exit("Not confirmed: nothing written.")


def read_changes(args):
    changes = {}
    if args.file:
        try:
            with open(args.file) as fh:
                changes = json.load(fh)
        except (OSError, ValueError) as e:
            sys.exit(f"Cannot read {args.file}: {e}")
        if not isinstance(changes, dict):
            sys.exit(f"{args.file} must contain a JSON object.")
    if args.public_mode:
        changes["public_mode"] = args.public_mode
    return changes


def main(argv=None):
    args = parse_args(argv)
    load_env(args.env_file)

    from src.business_logic.tenant.branding_logic import BrandingLogic
    from src.dao.tenant.tenant_dao import TenantDAO
    from src.exceptions import TenantVersionConflict, ValidationFailed
    from src.utils.tenant_context import tenant_scope

    tenant = TenantDAO.get_fresh(args.tenant)   # fresh: the save is refused if the tenant changes after this read
    if tenant is None:
        sys.exit(f"Unknown tenant: {args.tenant!r}")
    print(f"Tenant: {tenant.tenant_id} ({tenant.name})")

    with tenant_scope(tenant):
        if args.command == "show":
            info = BrandingLogic.for_tenant_info()
            print(json.dumps(info, indent=2, sort_keys=True))
            return 0
        changes = read_changes(args) if args.command == "set" else {}
        confirm(args, "reset branding to the defaults" if args.command == "clear"
                else "set " + ", ".join(sorted(changes)))
        try:
            _, changed = BrandingLogic.apply(tenant, changes, reset=args.command == "clear")
        except ValidationFailed as e:
            sys.exit(f"Invalid branding, nothing written:\n  - " + "\n  - ".join(str(e.message).split("; ")))
        except TenantVersionConflict:
            sys.exit(f"The tenant {tenant.tenant_id!r} changed since it was read: nothing was written. Run the command again.")
        print("Changed: " + (", ".join(changed) if changed else "nothing (already as requested)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
