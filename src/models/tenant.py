from datetime import datetime

from src.models.base_model import BaseModel


def _iso(value):
    """BaseDAO.create/save set timestamps as datetime; DynamoDB needs strings."""
    return value.isoformat() if isinstance(value, datetime) else value


class TenantStatus:
    ACTIVE = "active"
    SUSPENDED = "suspended"
    ALL = (ACTIVE, SUSPENDED)


# A tenant prefix: lowercase letters/digits/underscores, ending in "_",
# 2-21 chars. "test_" is reserved: on the prod Lambda ("nh_") it would
# produce "nh_test_..." names, the test Lambda's namespace.
import re as _re

_TENANT_PREFIX_RE = _re.compile(r"^[a-z][a-z0-9_]{0,19}_$")
RESERVED_TENANT_PREFIXES = ("test_",)


def validate_table_prefix(prefix):
    """Raise ValueError unless prefix is a valid, non-reserved tenant prefix."""
    if not prefix or not _TENANT_PREFIX_RE.match(prefix):
        raise ValueError(
            f"Invalid tenant table_prefix {prefix!r}: lowercase letters, digits and "
            "underscores, starting with a letter and ending in '_' (e.g. 'acme_')."
        )
    if any(prefix.startswith(r) for r in RESERVED_TENANT_PREFIXES):
        raise ValueError(f"Tenant table_prefix {prefix!r} is reserved.")
    return prefix


class Tenant(BaseModel):
    """
    One business served by this backend (docs/MULTI_TENANCY_ROADMAP.md).

    Platform table: it carries only the environment TABLE_PREFIX and needs no
    tenant context, because it is what the tenant context is built from.

    - table_prefix: picks the tenant's own tables, after the environment
      prefix (e.g. "nh_" + "acme_" -> "nh_acme_Orders"). Required, validated
      by validate_table_prefix(), immutable after provisioning.
    - settings: per-tenant business settings (moved here from env in Phase 2).
    - legacy_token_secret: sign links with the raw master secret (Sweet
      Vanilla only, Phase 10). Used from Phase 2.
    - allow_untagged_records: accept records with no tenant_id (Sweet Vanilla
      only, until its backfill in Phase 10).
    """

    base_table_name = "Tenants"
    tenant_scoped = False
    key_schema = [{"AttributeName": "tenant_id", "KeyType": "HASH"}]
    attribute_definitions = [{"AttributeName": "tenant_id", "AttributeType": "S"}]
    global_secondary_indexes = None
    provisioned_throughput = None

    def __init__(
        self,
        tenant_id,
        name,
        table_prefix,
        status=TenantStatus.ACTIVE,
        settings=None,
        legacy_token_secret=False,
        allow_untagged_records=False,
        created_at=None,
        updated_at=None,
    ):
        self.tenant_id = tenant_id
        self.name = name
        self.table_prefix = table_prefix
        self.status = status
        self.settings = settings or {}
        self.legacy_token_secret = bool(legacy_token_secret)
        self.allow_untagged_records = bool(allow_untagged_records)
        self.created_at = created_at or datetime.now().isoformat()
        self.updated_at = updated_at

    @property
    def is_active(self):
        return self.status == TenantStatus.ACTIVE

    def to_dict(self):
        return {
            "tenant_id": self.tenant_id,
            "name": self.name,
            "table_prefix": self.table_prefix,
            "status": self.status,
            "settings": self.settings,
            "legacy_token_secret": self.legacy_token_secret,
            "allow_untagged_records": self.allow_untagged_records,
            "created_at": _iso(self.created_at),
            "updated_at": _iso(self.updated_at),
        }

    @classmethod
    def from_dict(cls, data):
        return cls(
            tenant_id=data.get("tenant_id"),
            name=data.get("name"),
            table_prefix=data.get("table_prefix", ""),
            status=data.get("status", TenantStatus.ACTIVE),
            settings=data.get("settings") or {},
            legacy_token_secret=data.get("legacy_token_secret", False),
            allow_untagged_records=data.get("allow_untagged_records", False),
            created_at=data.get("created_at"),
            updated_at=data.get("updated_at"),
        )
