#!/usr/bin/env python3
"""
Provision a tenant: create its registry row and issue its API keys
(docs/MULTI_TENANCY_ROADMAP.md, Phase 3; Phase 3 record 3.7, 3.D6).

Usage, from the repo root:

    # new tenant: registry row + one admin and one ecom key
    python3 scripts/provision_tenant.py --env-file .env.test --tenant-id alpha \\
        --name "Alpha Test Bakery" [--settings alpha.json]

    # slug (the public name in the console URL /t/<slug>/...; default: the tenant ID)
    python3 scripts/provision_tenant.py --env-file .env.test --tenant-id alpha \\
        --name "Alpha Test Bakery" --slug alpha-bakery

    # existing tenant: claim or change its slug
    python3 scripts/provision_tenant.py --env-file .env.test --tenant-id alpha --slug alpha-bakery

    # several tenants at once, from one file or several (deploy/tenants/*.json): validated first, then created
    python3 scripts/provision_tenant.py --env-file .env.test --tenants-file deploy/tenants/tenants.json
    python3 scripts/provision_tenant.py --env-file .env.test \\
        --tenants-file deploy/tenants/tenants.json deploy/tenants/tenants.keys.json

    # existing tenant: issue more keys (e.g. a rotation); nothing else changes
    python3 scripts/provision_tenant.py --env-file .env.test --tenant-id alpha \\
        --issue-keys ecom --label "storefront, rotation 2027-01"

Tenant files (format and merge rules: scripts/lib/tenant_files.py): one file with one tenant, one with several, or
several files whose entries for the same tenant_id are merged (e.g. test.json for names and settings,
tenants.keys.json for API keys). `settings` is an object or a path to one. A tenant's `keys` ({scope: plaintext}) are
stored as given (their hash only) and also appended to its keys file; a scope without a given key is generated. The
whole set is checked before anything is written (IDs, slugs, key formats and duplicates, scopes, settings, tables).
One confirmation for the batch (type the table prefix of the environment). A tenant that already exists is skipped,
not changed; a failure on one tenant does not stop the others, and the exit code is 1 if any failed. `users` in
the files are created by scripts/tenant_users.py.

What it does:
- validates the tenant ID (validate_tenant_id(): lowercase, 1-31 chars,
  starts with a letter; "platform" reserved)
- checks that every table of the environment exists. It creates none: the
  shared tables are created once per environment by
  POST /api/platform/setup-db, and a new tenant only adds records.
- claims the slug (TenantSlugs, atomic: refused if another tenant holds it; the
  default is the tenant ID) before the tenant row is written. For an existing
  tenant, --slug claims or changes it and releases the old claim.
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
  format in scripts/lib/tenant_key_file.py).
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
from src.business_logic.tenant.db_setup import DbSetup  # noqa: E402

DEFAULT_KEYS_DIR = os.path.join(REPO_ROOT, ".tenant-keys")
DEFAULT_NEW_TENANT_SCOPES = ("admin", "ecom")


class ProvisionError(Exception):
    """A refusal: printed as the error message, exit code 1."""


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--env-file", required=True, help="environment to run against, e.g. .env.test")
    parser.add_argument("--tenant-id", help="the tenant's ID, e.g. alpha (not with --tenants-file)")
    parser.add_argument("--tenants-file", metavar="FILE", nargs="+", action="extend",
                        help="JSON file(s) defining the tenants to provision (one or several files; entries with the same tenant_id are merged)")
    parser.add_argument("--name", help="display name (new tenant only)")
    parser.add_argument("--slug", help="the tenant's slug (default: the tenant ID). For an existing tenant: claim or change it")
    parser.add_argument("--settings", metavar="FILE", help="JSON settings file (new tenant only)")
    parser.add_argument("--branding", metavar="FILE", help="JSON branding file (new tenant only; fields as scripts/tenant_branding.py)")
    parser.add_argument("--issue-keys", metavar="SCOPES",
                        help="comma-separated key scopes to issue (admin, ecom). "
                             "Default for a new tenant: admin,ecom. Required for an existing one.")
    parser.add_argument("--label", help="label stored with each issued key (default: '<scope> key, <date>')")
    parser.add_argument("--keys-dir", default=DEFAULT_KEYS_DIR, help=argparse.SUPPRESS)  # tests only
    parser.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    args = parser.parse_args(argv)
    if bool(args.tenant_id) == bool(args.tenants_file):
        parser.error("give --tenant-id (one tenant) or --tenants-file (several), not both and not neither")
    if args.tenants_file and (args.name or args.slug or args.settings or args.branding or args.issue_keys or args.label):
        parser.error("--tenants-file carries each tenant's name, slug, settings and keys: don't combine it with --name/--slug/--settings/--branding/--issue-keys/--label")
    return args


def load_env(env_file):
    """Load the env file. Must run before anything under src/ is imported."""
    if not os.path.isfile(env_file):
        raise ProvisionError(f"env file not found: {env_file}")
    from dotenv import load_dotenv
    load_dotenv(env_file, override=True)


def _scopes(value):
    from src.models.tenant.tenant_api_key import ApiKeyScope

    scopes = [s.strip() for s in value.split(",") if s.strip()]
    unknown = [s for s in scopes if s not in ApiKeyScope.ALL]
    if not scopes or unknown:
        raise ProvisionError(f"--issue-keys: unknown or empty scope(s) {unknown or value!r}; "
                             f"allowed: {', '.join(ApiKeyScope.ALL)}")
    return scopes


def load_branding(path):
    """The branding file as a dict of fields, after the same checks as tenant_branding.py set."""
    from src.models.tenant.tenant_branding import TenantBranding

    with open(path) as fh:
        data = json.load(fh)
    return _check_branding_object(data, TenantBranding)


def _check_branding_object(data, model=None):
    from src.models.tenant.tenant_branding import TenantBranding

    model = model or TenantBranding
    errors = model.validate(data)
    if errors:
        raise ProvisionError("Invalid branding:\n" + "\n".join(f"  - {e}" for e in errors))
    return data


def write_branding(tenant, branding):
    """Write the new tenant's branding record (a new tenant needs none: it reads as the defaults)."""
    from src.business_logic.tenant.branding_logic import BrandingLogic
    from src.dao.tenant.tenant_dao import TenantDAO
    from src.utils.tenant_context import tenant_scope

    fresh = TenantDAO.get_fresh(tenant.tenant_id)
    with tenant_scope(fresh):
        _, changed = BrandingLogic.apply(fresh, branding)
    print(f"Branding written ({', '.join(changed) or 'defaults'}).")


def require_verified_sender(settings):
    """
    The owner rule (2026-12-22): customer mail never leaves from the shared platform sender, so a tenant is created only
    with its own `email.sender`, already added to SES and verified. Nothing is written when it isn't. A verified sender is
    recorded on the tenant (`sender_verified`) from day one.
    """
    from scripts.lib.ses_sender import sender_status

    sender = settings.email.sender
    if not sender:
        raise ProvisionError("email.sender is required: customer mail never uses the shared platform sender.\n"
                             "Add the tenant's sender address (or its domain) to SES and verify it, then put it in the "
                             "settings file as email.sender (docs/HOWTO/HOWTO_CREATE_TENANT.md, step 0).")
    statuses, verified = sender_status(sender)
    if not verified:
        raise ProvisionError(f"email.sender {sender!r} is not a verified SES identity "
                             f"({', '.join(f'{i}: {s}' for i, s in statuses.items())}).\n"
                             "Verify it in SES first; nothing was written.")
    settings.email.sender_verified = True
    print(f"Sender {sender} is verified in SES.")


def load_settings(path):
    """The settings file as a TenantSettings, after the same checks as tenant_settings.py set."""
    from src.models.tenant.tenant_settings import CacheSettings, TenantSettings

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

    from src.models.tenant.tenant import Tenant
    from src.models.tenant.auth_attempt import AuthAttempt
    from src.models.tenant.staff_session import StaffSession
    from src.models.tenant.tenant_api_key import TenantApiKey
    from src.models.tenant.tenant_slug import TenantSlug
    from src.services.dynamodb_service import get_dynamodb

    client = get_dynamodb().meta.client
    missing = []
    for model_cls in [Tenant, TenantApiKey, TenantSlug, StaffSession, AuthAttempt] + DbSetup.tenant_tables():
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
    from scripts.lib.tenant_key_file import keys_file_path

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


def issue_keys(args, tenant_id, scopes, supplied=None):
    """
    Write each key's plaintext to the keys file, then store its hash. Returns the file path.
    `supplied` ({scope: plaintext}): keys whose value is already decided (a tenant file) are stored as given,
    and refused if that key already exists (it is never overwritten); the other scopes are generated.
    """
    from src.dao.tenant.tenant_api_key_dao import TenantApiKeyDAO
    from scripts.lib.tenant_key_file import append_keys

    supplied = supplied or {}
    today = datetime.now().date().isoformat()
    keys = [TenantApiKeyDAO.new_key(tenant_id, scope, args.label or f"{scope} key, {today}", plaintext=supplied.get(scope))
            for scope in scopes]
    for plaintext, record in keys:
        if plaintext in supplied.values() and TenantApiKeyDAO.get(record.key_hash) is not None:
            raise ProvisionError(f"The {record.scope} key given for {tenant_id!r} already exists in this environment "
                                 "(for this or another tenant): nothing written for it. Use a different key.")
    path = keys_file(args, tenant_id)
    append_keys(path, tenant_id, [(r.scope, r.key_id, r.label, plaintext) for plaintext, r in keys])
    stored = []
    for plaintext, record in keys:
        try:
            if plaintext in supplied.values():
                if not TenantApiKeyDAO.create_if_absent(record, "attribute_not_exists(key_hash)"):
                    raise RuntimeError("that key already exists")
            else:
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


def set_slug(tenant, slug):
    """Claim `slug` for an existing tenant and point the tenant at it; release its old claim."""
    from src.dao.tenant.tenant_dao import TenantDAO
    from src.dao.tenant.tenant_slug_dao import TenantSlugDAO
    from src.exceptions import TenantIdError
    from src.utils.tenant_ids import validate_slug

    try:
        validate_slug(slug)
    except TenantIdError as e:
        raise ProvisionError(str(e)) from e
    holder = TenantSlugDAO.get(slug)
    if holder is not None and holder.tenant_id != tenant.tenant_id:
        raise ProvisionError(f"Slug {slug!r} is already used by another tenant.")
    if holder is None and not TenantSlugDAO.claim(slug, tenant.tenant_id):
        raise ProvisionError(f"Slug {slug!r} was claimed by someone else meanwhile: nothing changed.")
    old = tenant.slug
    tenant.slug = slug
    TenantDAO.save(tenant)
    if old and old != slug:
        previous = TenantSlugDAO.get(old)
        if previous is not None and previous.tenant_id == tenant.tenant_id:
            TenantSlugDAO.hard_delete({"slug": old})


def run(args):
    from src.dao.tenant.tenant_dao import TenantDAO
    from src.dao.tenant.tenant_slug_dao import TenantSlugDAO
    from src.utils.tenant_ids import validate_slug
    from src.exceptions import TenantIdError
    from src.models.tenant.tenant import Tenant
    from src.models.tenant.tenant_settings import TenantSettings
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

    existing = TenantDAO.get_fresh(args.tenant_id)
    if existing is not None:
        if args.slug and not (args.name or args.settings):
            confirm(args, f"set slug {args.slug!r} for existing tenant {args.tenant_id!r} ({existing.name})")
            set_slug(existing, args.slug)
            print(f"Tenant {args.tenant_id!r} now uses slug {args.slug!r} (/t/{args.slug}).")
            if not args.issue_keys:
                return
        if args.name or args.settings or args.branding:
            raise ProvisionError(f"Tenant {args.tenant_id!r} already exists. Change its settings with "
                                 "scripts/tenant_settings.py; this script only issues more keys for it (--issue-keys).")
        if not args.issue_keys and not args.slug:
            raise ProvisionError(f"Tenant {args.tenant_id!r} already exists. To issue more keys: --issue-keys admin,ecom")
        scopes = _scopes(args.issue_keys)
        confirm(args, f"issue {', '.join(scopes)} key(s) for existing tenant {args.tenant_id!r} ({existing.name})")
        path = issue_keys(args, args.tenant_id, scopes)
        print(f"Issued {', '.join(scopes)} key(s) for {args.tenant_id!r}. Plaintext appended to {path}.")
        return

    if not args.name:
        raise ProvisionError("--name is required for a new tenant.")
    settings = load_settings(args.settings) if args.settings else TenantSettings.from_dict({})
    settings.limits.fill_defaults()  # the tenant's request and email limits are stored on it from day one (a value in its settings file wins)
    branding = load_branding(args.branding) if args.branding else None
    scopes = _scopes(args.issue_keys) if args.issue_keys else list(DEFAULT_NEW_TENANT_SCOPES)
    supplied = getattr(args, "supplied_keys", None) or {}
    scopes = list(dict.fromkeys([*scopes, *supplied]))
    slug = args.slug or args.tenant_id
    try:
        validate_slug(slug)
    except TenantIdError as e:
        raise ProvisionError(str(e)) from e
    if TenantSlugDAO.get(slug) is not None:
        raise ProvisionError(f"Slug {slug!r} is already used by a tenant. Choose another with --slug.")
    confirm(args, f"create tenant {args.tenant_id!r} ({args.name}, slug {slug!r}) and issue {', '.join(scopes)} key(s)")
    require_verified_sender(settings)

    tenant = Tenant(tenant_id=args.tenant_id, name=args.name, settings=settings, slug=slug)
    if not TenantSlugDAO.claim(slug, args.tenant_id):
        raise ProvisionError(f"Slug {slug!r} was claimed by someone else meanwhile: nothing written.")
    if not TenantDAO.create_if_absent(tenant):
        TenantSlugDAO.hard_delete({"slug": slug})
        raise ProvisionError(f"Tenant {args.tenant_id!r} was created by someone else meanwhile: nothing written.")
    print(f"Created tenant {args.tenant_id!r} ({args.name}).")
    try:
        path = issue_keys(args, args.tenant_id, scopes, supplied)
    except ProvisionError as e:
        raise ProvisionError(f"{e}\nThe tenant row exists; rerun with --issue-keys to issue its keys.") from e
    print(f"Issued {', '.join(scopes)} key(s). Plaintext written to {path} (never printed, not stored).")
    if branding:
        write_branding(tenant, branding)

    ts = f"python3 scripts/tenant_settings.py --env-file {args.env_file} --tenant {args.tenant_id}"
    required = [e for e in TenantSettings.validate(settings.to_dict()) if e.endswith(": required")]
    print("\nNext:")
    if required:
        print("  - settings still required before the tenant can take orders:")
        for e in required:
            print(f"      {e}")
        print(f"    {ts} set --file <json>")
    print(f"  - {ts} validate")
    print(f"  - configure each consumer with its key from {path}")


def load_tenants_file(paths):
    """The merged entries of the tenant file(s), checked as far as possible without touching DynamoDB."""
    from scripts.lib import tenant_files

    try:
        entries = tenant_files.load(paths)
    except tenant_files.TenantFileError as e:
        raise ProvisionError(str(e)) from e
    problems = []
    for entry in entries:
        where = entry["tenant_id"]
        if entry.get("issue_keys"):
            try:
                _scopes(entry["issue_keys"])
            except ProvisionError as e:
                problems.append(f"{where}: {e}")
        settings = entry.get("settings")
        if isinstance(settings, dict):
            try:
                _check_settings_object(settings)
            except ProvisionError as e:
                problems.append(f"{where}: {e}")
        elif isinstance(settings, str) and not os.path.isfile(settings):
            problems.append(f"{where}: settings file not found: {settings}")
        elif settings is not None and not isinstance(settings, (dict, str)):
            problems.append(f"{where}: settings must be an object or a file path")
        if entry.get("branding") is not None:
            try:
                _check_branding_object(entry["branding"])
            except ProvisionError as e:
                problems.append(f"{where}: {e}")
    if problems:
        raise ProvisionError("The tenant files have problems, nothing was written:\n" + "\n".join(f"  - {p}" for p in problems))
    return entries


def _check_settings_object(data):
    from src.models.tenant.tenant_settings import TenantSettings

    if "legacy_token_secret" in data:
        raise ProvisionError("legacy_token_secret is never set by this script (Sweet Vanilla only, Phase 10).")
    errors = TenantSettings.validate(data, require_complete=False)
    if errors:
        raise ProvisionError("invalid settings: " + "; ".join(errors))


def run_many(args):
    """Provision every tenant of the tenants file. Returns the number that failed."""
    import copy
    import tempfile

    from src.config.config import config
    from src.dao.tenant.tenant_dao import TenantDAO

    entries = load_tenants_file(args.tenants_file)
    missing = missing_tables()
    if missing:
        raise ProvisionError("These tables don't exist: " + ", ".join(missing)
                             + ".\nCreate every table of this environment first: POST /api/platform/setup-db (platform key).")
    prefix = config.get("TABLE_PREFIX")
    print(f"Environment file : {args.env_file}\nENVIRONMENT      : {config.get('ENVIRONMENT')}\n"
          f"TABLE_PREFIX     : {prefix!r}\nAWS region       : {config.get('AWS_REGION')}")
    print("Tenants          : " + ", ".join(f"{e['tenant_id']} ({e.get('name') or 'existing?'})" for e in entries))
    nameless = [e["tenant_id"] for e in entries if not e.get("name") and TenantDAO.get(e["tenant_id"]) is None]
    if nameless:
        raise ProvisionError(f"No name given for new tenant(s): {', '.join(nameless)}. Nothing written.")
    if not args.yes:
        if not sys.stdin.isatty():
            raise ProvisionError("No terminal to confirm on: pass --yes to run non-interactively.")
        if input(f"Type the table prefix ({prefix!r}) to create these {len(entries)} tenant(s): ").strip() != prefix:
            raise ProvisionError("Not confirmed: nothing written.")
    failed = 0
    for entry in entries:
        tid = entry["tenant_id"]
        if TenantDAO.get(tid) is not None:
            print(f"- {tid}: already exists, skipped")
            continue
        one = copy.copy(args)
        one.tenants_file, one.tenant_id, one.yes = None, tid, True
        one.name, one.slug, one.label = entry.get("name"), entry.get("slug"), entry.get("label")
        one.supplied_keys = entry.get("keys") or {}
        one.issue_keys, one.settings, one.branding = entry.get("issue_keys"), None, None
        temp = branding_temp = None
        try:
            settings = entry.get("settings")
            if isinstance(settings, dict):
                temp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
                json.dump(settings, temp)
                temp.close()
                one.settings = temp.name
            elif isinstance(settings, str):
                one.settings = settings
            if isinstance(entry.get("branding"), dict):
                branding_temp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
                json.dump(entry["branding"], branding_temp)
                branding_temp.close()
                one.branding = branding_temp.name
            print(f"- {tid}:")
            run(one)
        except ProvisionError as e:
            failed += 1
            print(f"  ERROR: {e}", file=sys.stderr)
        finally:
            if temp is not None:
                os.unlink(temp.name)
            if branding_temp is not None:
                os.unlink(branding_temp.name)
    print(f"\nDone: {len(entries) - failed} of {len(entries)} tenant(s) ok" + (f", {failed} failed" if failed else ""))
    return failed


def main(argv=None):
    args = parse_args(argv)
    try:
        load_env(args.env_file)
        if args.tenants_file:
            return 1 if run_many(args) else 0
        run(args)
    except ProvisionError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
