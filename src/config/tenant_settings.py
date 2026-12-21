"""
Read the current tenant's business settings (docs/MULTI_TENANCY_ROADMAP.md, Phase 2).

The settings themselves are modelled in src/models/tenant/tenant_settings.py
(`TenantSettings` and one class per section) and stored on the tenant's row
in the platform `Tenants` table (branding is its own record, see BrandingLogic). Business code reads them as attributes:

    settings = current_settings()
    settings.tax.rate                   # Decimal; raises if the tenant has none
    settings.email.send_order_update    # bool

Platform-wide values (AWS, pagination, token TTLs, ECOM_ALLOWED_ROUTES,
TABLE_PREFIX, the shared SES sender, the geocoding User-Agent, the shared
admin console URL) stay in `src/config/config.py`. Never read a business
value from there.
"""
from src.exceptions import TenantSettingsError  # noqa: F401 (re-exported)
from src.models.tenant.tenant_settings import TenantSettings  # noqa: F401 (re-exported)
from src.utils.tenant_context import get_current_tenant


def current_settings() -> TenantSettings:
    """The current request's tenant settings. Raises TenantContextError with no tenant."""
    return get_current_tenant().settings


def get_branding() -> dict:
    """
    Everything the email templates need about the sender's brand, for the
    current tenant. Templates read only this dict (or one passed in as
    data["branding"]), never config or settings directly.
    """
    from src.business_logic.tenant.branding_logic import BrandingLogic
    s = current_settings()
    b = BrandingLogic.current()
    return {
        "name": s.store.name,
        "contact_email": s.store.email,
        "phone": s.store.phone or "",
        "website": s.store.website or "",
        "footer_address": s.store.address.one_line(),
        "logo_url": b.logo_url or "",
        "primary_color": b.primary_color,
        "light_color": b.light_color,
        "background_color": b.background_color,
    }


def delivery_pricing() -> dict:
    """Delivery pricing for the current tenant, as floats (the delivery maths works in floats)."""
    return {key: float(value) for key, value in current_settings().delivery.to_dict().items()}


def store_coordinates():
    """(latitude, longitude) of the current tenant's store, as floats."""
    address = current_settings().store.address
    return float(address.latitude), float(address.longitude)
