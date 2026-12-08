from src.dao.base_dao import BaseDAO
from src.models.tenant import Tenant
from src.utils.tenant_prefix import validate_table_prefix


class TenantDAO(BaseDAO):
    """
    The platform `Tenants` table (one row per business). Platform table: no
    tenant context needed (it's what the tenant context is built from), so
    BaseDAO.require_tenant_id() returns None here.
    """

    model_cls = Tenant
    requires_tenant = False  # platform table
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
