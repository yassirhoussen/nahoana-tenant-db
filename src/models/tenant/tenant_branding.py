"""
A tenant's branding: the look of its emails and of the admin console (docs/ADMIN_CONSOLE_BRANDING_CUSTOMIZATION_REQUEST.md).

One record per tenant, in its own tenant table, so branding has its own version, audit trail and write path and never
rides inside `Tenant.settings`. Only Nahoana operators write it (scripts/tenant_branding.py); a tenant cannot change it
(owner decision D4). The record is delivered with the rest of the tenant's information (`GET /api/tenants/current`).

Emails keep using the six original fields only (owner decision 2.3); the other fields are for the console. Colour
defaults are Sweet Vanilla's palette (owner decision 2.8); the console tells defaults from chosen values with
`customized_at` (the `branding_customized` flag).
"""
import re
from datetime import datetime

from src.core.base_model import BaseModel
from src.core.model_helpers import settings_validators as check
from src.exceptions import TenantSettingsError
from src.models.constants import BrandingFont, PublicBrandingMode

PRESET_RE = re.compile(r"^[a-z0-9-]{1,40}$")


def _preset(v):
    if not isinstance(v, str) or not PRESET_RE.match(v):
        raise TenantSettingsError("must be 1 to 40 characters of a-z, 0-9 and -")
    return v


class TenantBranding(BaseModel):
    """
    The branding record of the current tenant. Key: `branding_id`, always `ROW_ID`, so a tenant has exactly one row
    (the table's partition key is the tenant, see BaseModel.table_key_schema()).
    """

    base_table_name = "TenantBranding"
    key_schema = [{"AttributeName": "branding_id", "KeyType": "HASH"}]
    attribute_definitions = [{"AttributeName": "branding_id", "AttributeType": "S"}]
    global_secondary_indexes = None
    provisioned_throughput = None

    ROW_ID = "current"

    # Fields an operator may write (everything but the key, the tenant and the timestamps).
    RULES = {
        "logo_url": check.optional(check.url),
        "login_hero_url": check.optional(check.url),         # console sign-in page image
        "tagline": check.optional(check.text),               # email and console footers
        "primary_color": check.color,                        # headers, buttons, totals
        "light_color": check.color,                          # table headers, footers, rules
        "background_color": check.color,                     # page background
        "accent_color": check.optional(check.color),         # console: secondary actions, highlights
        "surface_color": check.optional(check.color),        # console: cards, panels, tables
        "ink_color": check.optional(check.color),            # console: main text
        "sidebar_color": check.optional(check.color),        # console: navigation background
        "sidebar_ink_color": check.optional(check.color),    # console: navigation text and icons
        "logo_dark_url": check.optional(check.url),          # console: logo for dark backgrounds
        "favicon_url": check.optional(check.url),            # console: browser tab icon
        "welcome_image_url": check.optional(check.url),      # console: dashboard banner
        "font": check.optional(check.one_of(BrandingFont.ALL)),
        "preset": check.optional(_preset),                   # informational: the palette it started from
        "public_mode": check.one_of(PublicBrandingMode.ALL),  # what the pre-login answer may show
    }
    DEFAULTS = {
        "primary_color": "#b5581a",
        "light_color": "#fdf0e4",
        "background_color": "#fdf6ee",
        "public_mode": PublicBrandingMode.GENERIC,
    }
    # The six fields emails use.
    EMAIL_FIELDS = ("logo_url", "login_hero_url", "tagline", "primary_color", "light_color", "background_color")

    def __init__(self, customized_at=None, updated_at=None, **fields):
        unknown = set(fields) - set(self.RULES)
        if unknown:
            raise TypeError(f"unknown branding field(s): {', '.join(sorted(unknown))}")
        self.tenant_id = self.current_tenant_id()
        self.branding_id = self.ROW_ID
        for name in self.RULES:
            setattr(self, name, fields.get(name, self.DEFAULTS.get(name)))
        # Set by the first operator write of a branding value; None means "never chosen" (branding_customized: false).
        self.customized_at = customized_at
        self.updated_at = updated_at

    @property
    def customized(self):
        return self.customized_at is not None

    def values(self):
        """The branding fields as a dict, `None` ones dropped: what the console and the audit log see."""
        return check.drop_none({name: getattr(self, name) for name in self.RULES})

    def to_dict(self):
        return {
            "tenant_id": self.tenant_id,
            "branding_id": self.branding_id,
            **self.values(),
            "customized_at": self.customized_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data):
        data = data or {}
        fields = {name: check.convert_field({n: (c, False) for n, c in cls.RULES.items()}, data, name)
                  for name in cls.RULES}
        return cls(customized_at=data.get("customized_at"), updated_at=data.get("updated_at"),
                   **{k: v for k, v in fields.items() if v is not None})

    @classmethod
    def validate(cls, data, prefix="branding."):
        """Check a raw dict of changes. Returns "path: problem" strings; `null` or "" clears an optional field."""
        if not isinstance(data, dict):
            return [f"{prefix.rstrip('.') or 'branding'}: must be an object"]
        errors = []
        for key, value in data.items():
            path = f"{prefix}{key}"
            if key not in cls.RULES:
                errors.append(f"{path}: unknown setting")
            elif value in (None, ""):
                if key in cls.DEFAULTS:
                    errors.append(f"{path}: cannot be cleared (it falls back to {cls.DEFAULTS[key]})")
            else:
                try:
                    cls.RULES[key](value)
                except TenantSettingsError as e:
                    errors.append(f"{path}: {e}")
        return errors

    @classmethod
    def now(cls):
        return datetime.now().isoformat()
