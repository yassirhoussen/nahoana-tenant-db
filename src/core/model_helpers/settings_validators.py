"""
Field validators for typed settings models (first user: src/models/tenant/tenant_settings.py).

Each converter takes a raw value from a settings dict and returns the typed
value, or raises TenantSettingsError with a short reason ("must be ..."). The
model classes list them per field in their `RULES` (field -> (converter,
required)) and call `validate_fields()` on a raw dict before it's stored.

Use through the module, so a rule reads as what it checks:

    from src.core.model_helpers import settings_validators as check
    RULES = {"email": (check.email, True), "rate": (check.decimal(0, 1), True)}
"""
import re
from decimal import Decimal, InvalidOperation

from src.exceptions import TenantSettingsError
from src.business_logic.sales.tax_regions import TaxRegions

EMAIL_RE = re.compile(r"^[^@\s<>\"']+@[^@\s<>\"']+\.[^@\s<>\"']+$")


def text(v):
    """Non-empty text that's shown in email HTML: no markup characters."""
    if not isinstance(v, str) or not v.strip():
        raise TenantSettingsError("must be a non-empty string")
    if re.search(r"[<>\"]", v):
        raise TenantSettingsError('must not contain < > or "')
    return v.strip()


def email(v):
    if not isinstance(v, str) or not EMAIL_RE.match(v.strip()):
        raise TenantSettingsError("must be an email address")
    return v.strip()


def url(v):
    if not isinstance(v, str) or not re.match(r"^https?://[^\s<>\"']+$", v):
        raise TenantSettingsError("must be an http(s) URL")
    return v.rstrip("/")


def truthy(v):
    """True for True or "true" (what `boolean` accepts), False for anything else."""
    return v is True or (isinstance(v, str) and v.strip().lower() == "true")


def boolean(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, str) and v.strip().lower() in ("true", "false"):
        return v.strip().lower() == "true"
    raise TenantSettingsError("must be true or false")


def decimal(minimum=None, maximum=None):
    def convert(v):
        if isinstance(v, bool):
            raise TenantSettingsError("must be a number")
        try:
            d = Decimal(str(v))
        except (InvalidOperation, ValueError):
            raise TenantSettingsError("must be a number")
        if not d.is_finite():
            raise TenantSettingsError("must be a finite number")
        if minimum is not None and d < Decimal(str(minimum)):
            raise TenantSettingsError(f"must be >= {minimum}")
        if maximum is not None and d > Decimal(str(maximum)):
            raise TenantSettingsError(f"must be <= {maximum}")
        return d
    return convert


def color(v):
    if not isinstance(v, str) or not re.match(r"^#[0-9a-fA-F]{6}$", v):
        raise TenantSettingsError("must be a #rrggbb colour")
    return v


def order_prefix(v):
    if not isinstance(v, str) or not re.match(r"^[A-Z]{2,3}$", v):
        raise TenantSettingsError("must be 2-3 uppercase letters")
    return v


def whole_number(minimum=None, maximum=None):
    """Whole number. `maximum` may be a callable, read at validation time (platform limits)."""
    def convert(v):
        if isinstance(v, bool):
            raise TenantSettingsError("must be a whole number")
        try:
            d = Decimal(str(v))
        except (InvalidOperation, ValueError):
            raise TenantSettingsError("must be a whole number")
        if not d.is_finite() or d != d.to_integral_value():
            raise TenantSettingsError("must be a whole number")
        n = int(d)
        upper = maximum() if callable(maximum) else maximum
        if minimum is not None and n < minimum:
            raise TenantSettingsError(f"must be >= {minimum}")
        if upper is not None and n > upper:
            raise TenantSettingsError(f"must be <= {upper}")
        return n
    return convert


def one_of(options):
    def convert(v):
        if v not in options:
            raise TenantSettingsError(f"must be one of {', '.join(options)}")
        return v
    return convert


def list_of(convert_item):
    def convert(v):
        if not isinstance(v, (list, tuple)):
            raise TenantSettingsError("must be a list")
        return [convert_item(item) for item in v]
    return convert


def timezone(v):
    """IANA time zone name, checked against the zone database when it's available."""
    if not isinstance(v, str) or not re.match(r"^[A-Za-z_]+(/[A-Za-z0-9_+-]+)*$", v):
        raise TenantSettingsError("must be an IANA time zone, e.g. America/Moncton")
    import zoneinfo
    if zoneinfo.available_timezones() and v not in zoneinfo.available_timezones():
        raise TenantSettingsError(f"unknown time zone {v!r}")
    return v


def locale_tag(v):
    if not isinstance(v, str) or not re.match(r"^[a-z]{2,3}(-[A-Z]{2})?$", v):
        raise TenantSettingsError("must be a language tag like en-CA or fr-CA")
    return v


def supported_locale(v):
    """A language tag in a language the emails are written in: French or English (owner answer 5.Q3)."""
    tag = locale_tag(v)
    if tag.split("-")[0] not in ("fr", "en"):
        raise TenantSettingsError("must be French or English: fr-CA, en-CA, ...")
    return tag


def currency(v):
    if not isinstance(v, str) or not re.match(r"^[A-Z]{3}$", v):
        raise TenantSettingsError("must be an ISO 4217 code like CAD")
    return v


def country(v):
    if not isinstance(v, str) or not re.match(r"^[A-Z]{2}$", v):
        raise TenantSettingsError("must be an ISO 3166-1 alpha-2 code like CA")
    return v


def instalment_schedule(v):
    """Instalment percentages: a non-empty list of positive numbers summing to 100."""
    items = list_of(decimal(0))(v)
    if not items or any(d <= 0 for d in items):
        raise TenantSettingsError("must be a non-empty list of positive percentages")
    if sum(items) != 100:
        raise TenantSettingsError(f"must sum to 100 (got {sum(items)})")
    return items


def due_offsets(v):
    """When each instalment is due: a non-empty list, one entry per instalment, each "order" (due when the order is placed) or
    a whole number of days before the delivery / pick-up date (0 = on the day)."""
    if not isinstance(v, (list, tuple)) or not v:
        raise TenantSettingsError('must be a non-empty list of "order" or days before delivery')
    out = []
    for entry in v:
        if entry == "order":
            out.append("order")
            continue
        try:
            number = Decimal(str(entry).strip()) if not isinstance(entry, bool) else None
        except Exception:  # noqa: BLE001
            number = None
        if number is None or number != number.to_integral_value() or not 0 <= number <= 365:
            raise TenantSettingsError('each entry must be "order" or a whole number of days from 0 to 365')
        out.append(int(number))
    return out


def optional(convert):
    """Empty string / None means "not set"."""
    return lambda v: None if v in (None, "") else convert(v)


def required(value, path):
    if value in (None, ""):
        raise TenantSettingsError(
            f"Tenant setting {path!r} is not set (set it with scripts/tenant_settings.py)"
        )
    return value


def convert_field(rules, data, field):
    """Typed value of `field` from a stored dict, or None when absent."""
    value = data.get(field)
    if value in (None, ""):
        return None
    return rules[field][0](value)


def validate_fields(cls, data, prefix, require_complete):
    """Check a raw dict against cls.RULES and cls.SECTIONS. Returns "path: problem" strings."""
    if not isinstance(data, dict):
        return [f"{prefix.rstrip('.') or 'settings'}: must be an object"]
    sections = getattr(cls, "SECTIONS", {})
    errors = []
    for key, value in data.items():
        path = f"{prefix}{key}"
        if key in sections:
            errors += sections[key].validate(value, path + ".", require_complete)
        elif key in cls.RULES:
            if isinstance(value, dict):
                errors.append(f"{path}: must not be an object")
            elif value not in (None, ""):
                try:
                    cls.RULES[key][0](value)
                except TenantSettingsError as e:
                    errors.append(f"{path}: {e}")
        else:
            errors.append(f"{path}: unknown setting")
    if require_complete:
        for field, (_, required) in cls.RULES.items():
            if required and data.get(field) in (None, ""):
                errors.append(f"{prefix}{field}: required")
        for key, section in sections.items():
            if key not in data:
                errors += section.validate({}, f"{prefix}{key}.", require_complete)
    return errors


def drop_none(d):
    return {k: v for k, v in d.items() if v is not None}


HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
_ROUTE_RULE_RE = re.compile(r"^/api/[A-Za-z0-9_\-/<>:.]*$")


def ecom_route(v):
    """{"method": "GET", "rule": "/api/items/id/<item_id>"}: an exact Quart route
    rule (blueprint prefix + path). Used for settings.api_access.ecom_deny."""
    if not isinstance(v, dict) or set(v) - {"method", "rule"}:
        raise TenantSettingsError('must be an object {"method": ..., "rule": ...}')
    method = str(v.get("method", "")).upper()
    rule = v.get("rule")
    if method not in HTTP_METHODS:
        raise TenantSettingsError(f"method must be one of {', '.join(HTTP_METHODS)}")
    if not isinstance(rule, str) or not _ROUTE_RULE_RE.match(rule):
        raise TenantSettingsError("rule must be a route rule starting with /api/, e.g. /api/items/id/<item_id>")
    return {"method": method, "rule": rule}


def grantable_ecom_route(v):
    """An ecom_route that isn't one of the platform's never-allowed routes
    (src/config/config.py). Used for settings.api_access.ecom_allow."""
    from src.config.config import ecom_route_never_allowed
    route = ecom_route(v)
    if ecom_route_never_allowed(route["method"], route["rule"]):
        raise TenantSettingsError(f"{route['method']} {route['rule']} can never be opened to a storefront key")
    return route


def tax_component(v):
    """{"name": "GST", "rate": "0.05"}: one named tax and its rate (0.05 = 5%)."""
    if not isinstance(v, dict) or set(v) - {"name", "rate"}:
        raise TenantSettingsError('must be an object {"name": ..., "rate": ...}')
    try:
        return {"name": text(v.get("name")), "rate": decimal(0, "0.99")(v.get("rate"))}
    except TenantSettingsError as e:
        raise TenantSettingsError(f"tax component: {e}")


def tax_region(v):
    """{"region": "QC", "components": [{"name": "GST", "rate": "0.05"}, ...]}: the taxes charged on
    deliveries to one province or state of the store's own country."""
    if not isinstance(v, dict) or set(v) - {"region", "components"}:
        raise TenantSettingsError('must be an object {"region": ..., "components": [...]}')
    region = text(v.get("region"))
    components = list_of(tax_component)(v.get("components"))
    if not components:
        raise TenantSettingsError("tax region needs at least one component")
    return {"region": region, "components": components}


def tax_regions(v):
    """A list of tax_region entries with no region listed twice."""
    regions = list_of(tax_region)(v)
    codes = [TaxRegions.region_code(r["region"]) for r in regions]
    if len(codes) != len(set(codes)):
        raise TenantSettingsError("a region is listed twice")
    return regions


CACHE_FOR_CONTAINER = "container"
MAX_CACHE_TTL_SECONDS = 24 * 60 * 60


def cache_ttl(v):
    """Seconds (0 = don't cache, up to 24 h) or "container" (until the Lambda container is recycled)."""
    if v == CACHE_FOR_CONTAINER:
        return v
    return whole_number(0, MAX_CACHE_TTL_SECONDS)(v)


def iso_datetime(v):
    """An ISO 8601 date-time string, e.g. 2026-12-07T15:04:05."""
    from datetime import datetime
    if not isinstance(v, str):
        raise TenantSettingsError("must be an ISO date-time string")
    try:
        datetime.fromisoformat(v)
    except ValueError:
        raise TenantSettingsError("must be an ISO date-time string")
    return v

