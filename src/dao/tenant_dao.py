import secrets

from src.dao.base_dao import BaseDAO
from src.models.tenant import Tenant, validate_table_prefix
from src.models.tenant_api_key import ApiKeyScope, TenantApiKey


class TenantDAO(BaseDAO):
    model_cls = Tenant
    # Read on every request by check_api_key(). Cached for the shared TTL
    # (src/services/cache.py, 60 s): a suspension takes effect within that.
    cacheable = True

    @classmethod
    def create(cls, tenant):
        validate_table_prefix(tenant.table_prefix)
        return super().create(tenant)

    @classmethod
    def save(cls, tenant):
        validate_table_prefix(tenant.table_prefix)
        return super().save(tenant)


class TenantApiKeyDAO(BaseDAO):
    model_cls = TenantApiKey
    cacheable = True  # same TTL: a revocation takes effect within 60 s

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
    def issue(cls, tenant_id, scope, label=None):
        """
        Create a new key for a tenant. Returns (plaintext, record). The
        plaintext exists only in this return value; it is never stored.
        """
        if scope not in ApiKeyScope.ALL:
            raise ValueError(f"Unknown API key scope: {scope}")
        plaintext = f"nk_{scope}_{secrets.token_urlsafe(32)}"
        record = TenantApiKey(
            key_hash=TenantApiKey.hash_key(plaintext),
            tenant_id=tenant_id,
            scope=scope,
            label=label,
        )
        cls.create(record)
        return plaintext, record
