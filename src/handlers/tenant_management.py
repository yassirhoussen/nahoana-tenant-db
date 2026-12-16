"""
Tenant information for the shared admin console (Phase 4 record 4.18).

- GET /api/tenants/public/<slug>: console key only. Branding and name for the
  login page of /t/<slug>. An unknown and a suspended slug answer the same 404,
  so the route doesn't reveal which workspaces exist.
- GET /api/tenants/current: the signed-in tenant's public settings subset
  (features, branding, locale, store), for a staff session or a tenant admin key.
"""
from quart import Blueprint

from src.business_logic import auth_logic, platform_access
from src.core.api.response import error_response, success_response
from src.utils.tenant_context import get_current_tenant

tenant_management = Blueprint("tenant_management", __name__)

NOT_FOUND = "Workspace not found"


def _public_block(tenant):
    settings = tenant.settings
    return {
        "tenant_id": tenant.tenant_id,
        "slug": tenant.slug,
        "name": tenant.name,
        "config_version": tenant.config_version,
        "branding": settings.branding.to_dict(),
        "locale": settings.locale.to_dict(),
    }


@tenant_management.route("/public/<slug>", methods=["GET"])
async def public_info(slug):
    tenant = auth_logic.resolve_tenant(slug)
    if tenant is None:
        return await error_response(NOT_FOUND, 404)
    return await success_response("Workspace found", _public_block(tenant))


@tenant_management.route("/current", methods=["GET"])
async def current():
    tenant = get_current_tenant()
    settings = tenant.settings
    data = _public_block(tenant)
    data.update({
        "status": tenant.status,
        # Who at Nahoana can act inside this workspace (always, in any state until it is deleted): transparency
        "support_access": [{"id": e["id"], "name": e["name"]} for e in platform_access.support_entries()],
        "features": settings.features.to_dict(),
        "store": {
            "name": settings.store.name,
            "email": settings.store.email,
            "phone": settings.store.phone,
            "website": settings.store.website,
        },
    })
    return await success_response("Workspace settings", data)
