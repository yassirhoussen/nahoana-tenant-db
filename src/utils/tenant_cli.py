"""
Run a script as one tenant (docs/MULTI_TENANCY_ROADMAP.md, Phase 1).

Scripts have no API key, so they must name the tenant explicitly:

    with script_tenant_scope(args.tenant):
        main()

Loads the tenant from the platform Tenants table and sets the tenant context
for the block. Exits with an error if the tenant doesn't exist; a script
never falls back to a default tenant.
"""
import sys
from contextlib import contextmanager

from src.utils.tenant_context import tenant_scope


@contextmanager
def script_tenant_scope(tenant_id):
    from src.dao.tenant_dao import TenantDAO

    if not tenant_id:
        sys.exit("--tenant is required: scripts must name the tenant whose tables they touch.")
    tenant = TenantDAO.get(tenant_id)
    if tenant is None:
        sys.exit(f"Unknown tenant: {tenant_id!r}")
    print(f"Tenant: {tenant.tenant_id} ({tenant.name}), table prefix {tenant.table_prefix!r}")
    with tenant_scope(tenant):
        yield tenant
