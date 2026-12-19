from src.core.base_dao import BaseDAO
from src.models.tenant.tenant_slug import TenantSlug


class TenantSlugDAO(BaseDAO):
    model_cls = TenantSlug
    requires_tenant = False  # platform table

    @classmethod
    def claim(cls, slug, tenant_id):
        """Atomically claim a slug. Returns True, or False if another tenant (or this one) already holds it."""
        return bool(cls.create_if_absent(TenantSlug(slug, tenant_id), "attribute_not_exists(slug)"))
