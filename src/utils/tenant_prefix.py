"""
Validation of a tenant's table prefix (Phase 1 record).

A tenant prefix: lowercase letters/digits/underscores, starting with a letter,
ending in "_", 2-21 chars. "test_" is reserved: on the prod Lambda ("nh_") it
would produce "nh_test_..." names, the test Lambda's namespace.
"""
import re

from src.exceptions import TenantPrefixError

TENANT_PREFIX_RE = re.compile(r"^[a-z][a-z0-9_]{0,19}_$")
RESERVED_TENANT_PREFIXES = ("test_",)


def validate_table_prefix(prefix):
    """Return prefix, or raise TenantPrefixError (a ValueError) if it's invalid or reserved."""
    if not prefix or not TENANT_PREFIX_RE.match(prefix):
        raise TenantPrefixError(
            f"Invalid tenant table_prefix {prefix!r}: lowercase letters, digits and "
            "underscores, starting with a letter and ending in '_' (e.g. 'acme_')."
        )
    if any(prefix.startswith(r) for r in RESERVED_TENANT_PREFIXES):
        raise TenantPrefixError(f"Tenant table_prefix {prefix!r} is reserved.")
    return prefix
