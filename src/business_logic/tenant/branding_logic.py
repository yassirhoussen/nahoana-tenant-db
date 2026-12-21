"""
Branding rules: what the current tenant's branding is, what each caller may see of it, and how an operator changes it.

Only Nahoana operators write branding (scripts/tenant_branding.py, later a platform-key route); a tenant has no write
path (docs/ADMIN_CONSOLE_BRANDING_CUSTOMIZATION_REQUEST.md, D4). A tenant with no record reads as the defaults.
"""
from src.business_logic.constants import BRANDING_FIELDS_NOT_IN_BLOCK
from src.core.base_logic import BaseLogic
from src.dao.tenant.tenant_branding_dao import TenantBrandingDAO
from src.dao.tenant.tenant_dao import TenantDAO
from src.exceptions import TenantSettingsError, ValidationFailed
from src.models.constants import PublicBrandingMode
from src.models.tenant.tenant_branding import TenantBranding
from src.services import audit
from src.services.audit import AuditType, Outcome


class BrandingLogic(BaseLogic):
    dao = TenantBrandingDAO
    label = "Branding"

    # ----- reading ------------------------------------------------------------------------------------------------

    @classmethod
    def current(cls, fresh=False) -> TenantBranding:
        """The current tenant's branding, or the defaults (unsaved) when no record exists.
        `fresh`: a strongly consistent read, for an answer the console reads right after `config_version` moved."""
        record = cls.dao.get({"branding_id": TenantBranding.ROW_ID}, consistent=fresh)
        return record or TenantBranding()

    @classmethod
    def block(cls, branding: TenantBranding) -> dict:
        """The branding fields as the console reads them (`None` ones dropped; `public_mode` is reported on its own)."""
        return {k: v for k, v in branding.values().items() if k not in BRANDING_FIELDS_NOT_IN_BLOCK}

    @classmethod
    def for_tenant_info(cls, fresh=True) -> dict:
        """What `GET /api/tenants/current` adds to the tenant's information."""
        branding = cls.current(fresh=fresh)
        return {"branding": cls.block(branding), "public_mode": branding.public_mode,
                "branding_customized": branding.customized}

    @classmethod
    def for_public(cls, fresh=True) -> dict:
        """What the pre-login `GET /api/tenants/public/<slug>` may show: nothing for a `generic` tenant."""
        branding = cls.current(fresh=fresh)
        shown = cls.block(branding) if branding.public_mode == PublicBrandingMode.FULL else None
        return {"branding": shown, "public_mode": branding.public_mode}

    # ----- writing (operators only) -------------------------------------------------------------------------------

    @classmethod
    def validated(cls, changes) -> dict:
        """`changes` (a dict of field -> value; `None` or "" clears an optional field) converted to typed values,
        or ValidationFailed listing every problem."""
        errors = TenantBranding.validate(changes)
        if errors:
            raise ValidationFailed("; ".join(errors))
        typed = {}
        for name, value in changes.items():
            try:
                typed[name] = None if value in (None, "") else TenantBranding.RULES[name](value)
            except TenantSettingsError as e:  # validate() passed, so this is only a safety net
                raise ValidationFailed(f"branding.{name}: {e}")
        return typed

    @classmethod
    def apply(cls, tenant, changes, *, reset=False):
        """
        Write branding changes for `tenant` (the current tenant, fresh from `TenantDAO.get_fresh`): the record, the
        tenant's `config_version` bump (so the console refetches) and one audit event, all in one transaction.
        `reset`: first return every field to its default (the `clear` command); `public_mode` is kept.
        Returns (record, changed field names). Raises ValidationFailed, or TenantVersionConflict when the tenant
        changed since it was read.
        """
        typed = cls.validated(changes)
        before = cls.current(fresh=True)
        values = {name: getattr(before, name) for name in TenantBranding.RULES}
        if reset:
            values = {name: TenantBranding.DEFAULTS.get(name) for name in TenantBranding.RULES}
            values["public_mode"] = before.public_mode
        values.update(typed)
        after = TenantBranding(customized_at=before.customized_at, **{k: v for k, v in values.items() if v is not None})
        changed = [name for name in TenantBranding.RULES if getattr(before, name) != getattr(after, name)]
        if reset and before.customized:
            after.customized_at = None
        elif any(name != "public_mode" for name in changed) and not before.customized:
            after.customized_at = TenantBranding.now()
        if not changed and after.customized_at == before.customized_at:
            return before, []
        after.updated_at = TenantBranding.now()
        event = audit.build_platform(
            AuditType.TENANT_SETTINGS_CHANGED, Outcome.SUCCESS, target_type="branding", target_id=tenant.tenant_id,
            changes=audit.diff(before.values(), after.values(), changed))
        TenantDAO.save_with(tenant, ("put", TenantBranding, after, None), audit.op(event))
        return after, changed
