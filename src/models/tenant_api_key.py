import hashlib
from datetime import datetime

from src.models.base_model import BaseModel


def _iso(value):
    """BaseDAO.create/save set timestamps as datetime; DynamoDB needs strings."""
    return value.isoformat() if isinstance(value, datetime) else value


class ApiKeyScope:
    ADMIN = "admin"  # unrestricted within its tenant (scripts, integrations, admin console until Phase 4)
    ECOM = "ecom"    # storefront: limited to ECOM_ALLOWED_ROUTES
    ALL = (ADMIN, ECOM)


class ApiKeyStatus:
    ACTIVE = "active"
    REVOKED = "revoked"


class TenantApiKey(BaseModel):
    """
    One API key of one tenant. Only the SHA-256 of the key is stored (same
    approach as Order.access_token_hash); the plaintext is shown once when
    the key is issued. A tenant may have several keys per scope, so keys can
    be rotated without downtime.

    Platform table (environment prefix only, no tenant context needed): it is
    read before the tenant is known, to find the tenant.
    """

    base_table_name = "TenantApiKeys"
    tenant_scoped = False
    key_schema = [{"AttributeName": "key_hash", "KeyType": "HASH"}]
    attribute_definitions = [{"AttributeName": "key_hash", "AttributeType": "S"}]
    global_secondary_indexes = None
    provisioned_throughput = None

    def __init__(self, key_hash, tenant_id, scope, status=ApiKeyStatus.ACTIVE, label=None, created_at=None):
        self.key_hash = key_hash
        self.tenant_id = tenant_id
        self.scope = scope
        self.status = status
        self.label = label
        self.created_at = created_at or datetime.now().isoformat()

    @staticmethod
    def hash_key(plaintext: str) -> str:
        return hashlib.sha256(plaintext.encode("utf-8")).hexdigest()

    @property
    def is_active(self):
        return self.status == ApiKeyStatus.ACTIVE

    def to_dict(self):
        return {
            "key_hash": self.key_hash,
            "tenant_id": self.tenant_id,
            "scope": self.scope,
            "status": self.status,
            "label": self.label,
            "created_at": _iso(self.created_at),
        }

    @classmethod
    def from_dict(cls, data):
        return cls(
            key_hash=data.get("key_hash"),
            tenant_id=data.get("tenant_id"),
            scope=data.get("scope"),
            status=data.get("status", ApiKeyStatus.ACTIVE),
            label=data.get("label"),
            created_at=data.get("created_at"),
        )
