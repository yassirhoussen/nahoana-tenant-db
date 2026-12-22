"""
Tenant information for the shared admin console (Phase 4 record 4.18).

- GET /api/tenants/public/<slug>: console key only. Name, locale and, when the tenant's `public_mode` is
  `full`, its branding, for the login page of /t/<slug>. An unknown and a suspended slug answer the same 404,
  so the route doesn't reveal which workspaces exist.
- GET /api/tenants/current: the signed-in tenant's public settings subset
  (features, branding, locale, store), for a staff session or a tenant admin key.
- GET /api/tenants/current/settings: the operating settings the console needs (tax, delivery, email, payments, ...),
  sections filtered by the caller's role: VIEWER reads the business rules and the two email sender fields
  (`sender`, `sender_verified`), ADMIN (or the tenant admin key) the whole email section and urls, api_access, cache and limits. Never a secret: gateway tokens live in Parameter Store.

Branding is its own record (src/models/tenant/tenant_branding.py), read through BrandingLogic; only Nahoana
operators write it (scripts/tenant_branding.py), never the tenant.
"""
from src.core.api.nh_blueprint import NhBlueprint
from src.core.api.response import ok
from src.exceptions import NotFound
from src.models.constants import UserRole
from src.utils.tenant_context import get_current_tenant
from src.business_logic.tenant.auth_logic import AuthLogic
from src.business_logic.tenant.branding_logic import BrandingLogic
from src.business_logic.tenant.platform_access import PlatformAccess
from src.core.security.caller import Caller

tenant_management = NhBlueprint("tenant_management", __name__)

# Readable by every signed-in role, and the sections only an ADMIN (or the tenant's own admin key) reads.
SETTINGS_VIEWER = ("tax", "delivery", "partial_payment", "inventory", "links", "board", "prep_sheet", "markets", "payments")
SETTINGS_ADMIN = ("email", "urls", "api_access", "cache", "limits")
# Below ADMIN the `email` section is only these two fields: which address mail is sent From (no groups, no switches).
EMAIL_SENDER_FIELDS = ("sender", "sender_verified")

NOT_FOUND = "Workspace not found"


def _base_block(tenant):
    return {
        "tenant_id": tenant.tenant_id,
        "slug": tenant.slug,
        "name": tenant.name,
        "config_version": tenant.config_version,
        "locale": tenant.settings.locale.to_dict(),
    }


# No role: the console key alone reaches it (CONSOLE_PUBLIC_ROUTES), before anyone has signed in.
@tenant_management.route("/public/<slug>", methods=["GET"], operation="tenants.public")
async def public_info(slug):
    tenant = AuthLogic.resolve_tenant(slug)
    if tenant is None:
        raise NotFound(NOT_FOUND)
    return await ok({**_base_block(tenant), **BrandingLogic.for_public()}, "Workspace found")


@tenant_management.route("/current", methods=["GET"], role=UserRole.VIEWER, operation="tenants.current")
async def current():
    tenant = get_current_tenant()
    settings = tenant.settings
    data = _base_block(tenant)
    data.update(BrandingLogic.for_tenant_info())
    data.update({
        "status": tenant.status,
        # Who at Nahoana can act inside this workspace (always, in any state until it is deleted): transparency
        "support_access": [{"id": e["id"], "name": e["name"]} for e in PlatformAccess.support_entries()],
        "features": settings.features.to_dict(),
        "store": {
            "name": settings.store.name,
            "email": settings.store.email,
            "phone": settings.store.phone,
            "website": settings.store.website,
        },
    })
    return await ok(data, "Workspace settings")


@tenant_management.route("/current/settings", methods=["GET"], role=UserRole.VIEWER, operation="tenants.current_settings")
async def current_settings():
    tenant = get_current_tenant()
    caller = Caller.current()
    is_admin = caller.at_least(UserRole.ADMIN) or (not caller.is_staff and caller.acts_as_admin)
    full = tenant.settings.to_dict()
    names = SETTINGS_VIEWER + (SETTINGS_ADMIN if is_admin else ())
    settings = {name: full.get(name, {}) for name in names}
    if not is_admin:
        settings["email"] = {k: v for k, v in full.get("email", {}).items() if k in EMAIL_SENDER_FIELDS}
    data = {"config_version": tenant.config_version, "settings": settings}
    return await ok(data, "Workspace operating settings")
