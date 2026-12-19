import secrets
from datetime import datetime

from src.core.base_dao import BaseDAO
from src.models.tenant.tenant_api_key import ApiKeyScope, ApiKeyStatus, TenantApiKey
from src.services.dynamodb_service import scan_by_attribute


class TenantApiKeyDAO(BaseDAO):
    """
    The platform `TenantApiKeys` table (hashed keys -> tenant). Platform table:
    read before any tenant is known, to find the tenant, so it needs no
    tenant context.
    """

    model_cls = TenantApiKey
    requires_tenant = False  # platform table
    cacheable = True  # same TTL as TenantDAO: a revocation takes effect within 60 s

    @classmethod
    def find_active(cls, plaintext_key):
        """The active key record for a presented key, or None."""
        if not plaintext_key:
            return None
        record = cls.get(TenantApiKey.hash_key(plaintext_key))
        if record is None or not record.is_active:
            return None
        return record

    @classmethod
    def list_for_tenant(cls, tenant_id):
        """Every key of a tenant (active and revoked), oldest first. Reads the
        whole platform table (no tenant index; it holds a few keys per tenant)."""
        keys = scan_by_attribute(TenantApiKey, "tenant_id", tenant_id)
        return sorted(keys, key=lambda k: str(k.created_at or ""))

    @classmethod
    def revoke(cls, record):
        """Mark a key revoked. Effective at once in this process; other warm
        Lambda containers keep their cached copy for up to the cache TTL (60 s)."""
        record.status = ApiKeyStatus.REVOKED
        record.revoked_at = datetime.now().isoformat(timespec="seconds")
        cls.save(record)
        return record

    @staticmethod
    def new_key(tenant_id, scope, label=None, plaintext=None):
        """
        Generate a key without storing it. Returns (plaintext, record); store
        the record with create(). Lets a caller hand the plaintext over first
        (provision_tenant.py writes it to its keys file), so a stored hash
        never exists without its plaintext having been kept. `plaintext` is for a key whose value is already
        decided (a tenant file); the caller must store it with create_if_absent so it never replaces another key.
        """
        if scope not in ApiKeyScope.ALL:
            raise ValueError(f"Unknown API key scope: {scope}")
        if plaintext is None:
            plaintext = f"nk_{scope}_{secrets.token_urlsafe(32)}"
        elif not plaintext.startswith(f"nk_{scope}_"):
            raise ValueError(f"A {scope} key must start with nk_{scope}_")
        record = TenantApiKey(
            key_hash=TenantApiKey.hash_key(plaintext),
            tenant_id=tenant_id,
            scope=scope,
            label=label,
        )
        return plaintext, record

    @classmethod
    def issue(cls, tenant_id, scope, label=None):
        """
        Create and store a new key for a tenant. Returns (plaintext, record).
        The plaintext exists only in this return value; it is never stored.
        """
        plaintext, record = cls.new_key(tenant_id, scope, label)
        cls.create(record)
        return plaintext, record
