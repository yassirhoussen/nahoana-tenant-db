"""
Tenant definition files (deploy/tenants/*.json): the input of scripts/provision_tenant.py and
scripts/tenant_users.py. A deployment can be one file with one tenant, one file with several, or several files
(tenants.json for names and settings, tenants.keys.json for API keys, tenants.users.json for staff users ...):

    {"tenants": [{
        "tenant_id": "alpha",                      # required in every entry
        "name": "Alpha Test Bakery", "slug": "alpha-bakery", "label": "test setup",
        "issue_keys": "admin,ecom",                # scopes to generate when no key is given for them
        "settings": {...} | "path/to/settings.json",
        "branding": {...},                         # the tenant's branding record (scripts/tenant_branding.py fields)
        "keys":  {"admin": "nk_admin_<32+ chars>", "ecom": "nk_ecom_<32+ chars>"},   # known plaintext keys
        "users": [{"username", "email", "role", "first_name"?, "last_name"?, "mfa"?}]
    }]}

`load(paths)` reads every file and **merges entries with the same tenant_id** (in the order the tenants first
appear), so one tenant's definition can be spread over several files. Conflicts are refused, not resolved: the
same field with two different values, two different `settings` or `branding`, the same key scope with two plaintexts, or a
username or email twice. Everything is checked before any script writes anything.
"""
import json
import os
import re

KEY_FORMAT = re.compile(r"^nk_(?P<scope>[a-z]+)_[A-Za-z0-9_-]{32,}$")
ENTRY_KEYS = {"tenant_id", "name", "slug", "issue_keys", "label", "settings", "branding", "keys", "users"}
SCALARS = ("name", "slug", "issue_keys", "label")
USER_KEYS = {"username", "email", "role", "first_name", "last_name", "mfa"}


class TenantFileError(Exception):
    """One or more problems with the tenant files; `str()` lists them all."""


def load(paths) -> list:
    """The merged entries of every file, or raise TenantFileError listing every problem found."""
    from src.exceptions import TenantIdError
    from src.models.constants import UserRole
    from src.models.tenant.tenant_api_key import ApiKeyScope
    from src.utils.tenant_ids import validate_slug, validate_tenant_id

    paths = [paths] if isinstance(paths, str) else list(paths)
    if not paths:
        raise TenantFileError("no tenant file given")
    problems, merged = [], {}
    for path in paths:
        if not os.path.isfile(path):
            problems.append(f"{path}: file not found")
            continue
        try:
            with open(path) as fh:
                data = json.load(fh)
        except ValueError as e:
            problems.append(f"{path}: not valid JSON ({e})")
            continue
        entries = data.get("tenants") if isinstance(data, dict) else None
        if not isinstance(entries, list) or not entries:
            problems.append(f'{path}: must be {{"tenants": [ {{...}}, ... ]}} with at least one tenant')
            continue
        for i, entry in enumerate(entries, 1):
            where = f"{os.path.basename(path)} tenants[{i}]"
            if not isinstance(entry, dict):
                problems.append(f"{where}: must be an object")
                continue
            unknown = sorted(set(entry) - ENTRY_KEYS)
            if unknown:
                problems.append(f"{where}: unknown key(s) {unknown}")
            tid = entry.get("tenant_id")
            where = f"{where} ({tid})"
            try:
                validate_tenant_id(tid)
            except (TenantIdError, TypeError) as e:
                problems.append(f"{where}: {e}")
                continue
            slot = merged.setdefault(tid, {"tenant_id": tid, "keys": {}, "users": []})
            for field in SCALARS + ("settings", "branding"):
                if entry.get(field) is None:
                    continue
                if slot.get(field) not in (None, entry[field]):
                    problems.append(f"{where}: {field} is given twice with different values")
                slot[field] = entry[field]
            for scope, plaintext in (entry.get("keys") or {}).items() if isinstance(entry.get("keys", {}), dict) else []:
                if scope not in ApiKeyScope.ALL:
                    problems.append(f"{where}: keys.{scope}: unknown scope (allowed: {', '.join(ApiKeyScope.ALL)})")
                elif not isinstance(plaintext, str) or not (m := KEY_FORMAT.match(plaintext)) or m["scope"] != scope:
                    problems.append(f"{where}: keys.{scope} must look like nk_{scope}_ followed by at least 32 letters, digits, - or _")
                elif slot["keys"].get(scope) not in (None, plaintext):
                    problems.append(f"{where}: keys.{scope} is given twice with different values")
                else:
                    slot["keys"][scope] = plaintext
            if "keys" in entry and not isinstance(entry["keys"], dict):
                problems.append(f"{where}: keys must be an object {{scope: plaintext}}")
            users = entry.get("users", [])
            if not isinstance(users, list):
                problems.append(f"{where}: users must be a list")
                users = []
            for j, user in enumerate(users, 1):
                uwhere = f"{where} users[{j}]"
                if not isinstance(user, dict):
                    problems.append(f"{uwhere}: must be an object")
                    continue
                if sorted(set(user) - USER_KEYS):
                    problems.append(f"{uwhere}: unknown key(s) {sorted(set(user) - USER_KEYS)}")
                if not user.get("username") or not user.get("email"):
                    problems.append(f"{uwhere}: username and email are required")
                if user.get("role", UserRole.ADMIN) not in UserRole.ALL:
                    problems.append(f"{uwhere}: role must be one of {', '.join(UserRole.ALL)}")
                slot["users"].append(user)
    for tid, slot in merged.items():
        slug = slot.get("slug") or tid
        try:
            validate_slug(slug)
        except TenantIdError as e:
            problems.append(f"{tid}: {e}")
        seen = {}
        for user in slot["users"]:
            for field in ("username", "email"):
                value = str(user.get(field) or "").casefold()
                if value and seen.setdefault((field, value), user) is not user:
                    problems.append(f"{tid}: {field} {user.get(field)!r} is listed twice")
    slugs = {}
    for tid, slot in merged.items():
        other = slugs.setdefault(slot.get("slug") or tid, tid)
        if other != tid:
            problems.append(f"{tid}: slug {slot.get('slug') or tid!r} is also used by {other}")
    owners = {}
    for tid, slot in merged.items():
        for scope, plaintext in slot["keys"].items():
            other = owners.setdefault(plaintext, tid)
            if other != tid:
                problems.append(f"{tid}: keys.{scope} is the same key as one of {other}'s")
    if problems:
        raise TenantFileError("The tenant files have problems, nothing was written:\n" + "\n".join(f"  - {p}" for p in problems))
    return list(merged.values())


# ---- the keys file: where provisioning records the keys it generated ----------------------------------------

DEFAULT_KEYS_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                                 "deploy", "tenants", "tenants.keys.json")


def keys_file_among(paths) -> str:
    """The keys file for a run: the first given file named *.keys.json, else the default deploy/tenants/tenants.keys.json."""
    return next((p for p in paths if str(p).endswith((".keys.json", ".key.json"))), DEFAULT_KEYS_FILE)


def save_keys(path, tenant_id, keys: dict) -> None:
    """
    Record {scope: plaintext} for a tenant in the keys file (created if missing, owner-only, written atomically and
    flushed to disk). Called BEFORE a generated key's hash is stored, so a working key never exists without its
    plaintext having been kept. A scope already recorded with a different value is refused, never overwritten.
    """
    data = {"tenants": []}
    if os.path.isfile(path):
        with open(path) as fh:
            data = json.load(fh)
    entries = data.setdefault("tenants", [])
    entry = next((e for e in entries if e.get("tenant_id") == tenant_id), None)
    if entry is None:
        entry = {"tenant_id": tenant_id}
        entries.append(entry)
    recorded = entry.setdefault("keys", {})
    for scope, plaintext in keys.items():
        if recorded.get(scope) not in (None, plaintext):
            raise TenantFileError(f"{path}: {tenant_id} already has a different {scope} key recorded")
        recorded[scope] = plaintext
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = f"{path}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    os.chmod(path, 0o600)


def keys_for(tenant_id, paths=None) -> dict:
    """{scope: plaintext} recorded for a tenant in the keys file(s) (default: the default keys file). {} if none."""
    for path in (paths or [DEFAULT_KEYS_FILE]):
        if os.path.isfile(path):
            with open(path) as fh:
                for entry in (json.load(fh).get("tenants") or []):
                    if entry.get("tenant_id") == tenant_id and entry.get("keys"):
                        return dict(entry["keys"])
    return {}
