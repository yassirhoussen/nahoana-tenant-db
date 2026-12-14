"""
Validation of a tenant_id (Phase 3 record, 3.8 / P2).

tenant_id is the partition key of every tenant table, the owner of the
tenant's cache and part of SSM parameter paths (/nh/<env>/tenants/<tenant_id>/…),
so it is restricted to a safe, stable form: lowercase letters, digits, "_" and
"-", starting with a letter, 1-31 characters. Reserved: "platform" (the cache
owner of the platform tables, src/services/cache.py).
"""
import re

from src.exceptions import TenantIdError

TENANT_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,30}$")
RESERVED_TENANT_IDS = ("platform",)


# A tenant's slug is the public name used in the console URL (/t/<slug>/...).
# Same character rules as a tenant_id; a few words are reserved because they
# would collide with console routes.
RESERVED_SLUGS = ("platform", "api", "admin", "t", "www", "public")


def validate_slug(slug):
    """Return slug, or raise TenantIdError if it's malformed or reserved."""
    if not isinstance(slug, str) or not TENANT_ID_RE.match(slug):
        raise TenantIdError(
            f"Invalid slug {slug!r}: lowercase letters, digits, '_' and '-', "
            "starting with a letter, 1-31 characters (e.g. 'acme')."
        )
    if slug in RESERVED_SLUGS:
        raise TenantIdError(f"slug {slug!r} is reserved.")
    return slug


def validate_tenant_id(tenant_id):
    """Return tenant_id, or raise TenantIdError (a ValueError) if it's malformed or reserved."""
    if not isinstance(tenant_id, str) or not TENANT_ID_RE.match(tenant_id):
        raise TenantIdError(
            f"Invalid tenant_id {tenant_id!r}: lowercase letters, digits, '_' and '-', "
            "starting with a letter, 1-31 characters (e.g. 'acme')."
        )
    if tenant_id in RESERVED_TENANT_IDS:
        raise TenantIdError(f"tenant_id {tenant_id!r} is reserved.")
    return tenant_id
