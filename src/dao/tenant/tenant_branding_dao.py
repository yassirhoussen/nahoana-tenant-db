from src.core.base_dao import BaseDAO
from src.models.tenant.tenant_branding import TenantBranding


class TenantBrandingDAO(BaseDAO):
    model_cls = TenantBranding
    requires_tenant = True  # tenant table: one row per tenant
    # Not cached: a branding write must be visible to the console at once (the same moment `config_version`
    # moves), and the record is read once per console load or email, not per request.
    cacheable = False
