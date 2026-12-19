"""
Feature gate for writes (Phase 4 record 4.21): a tenant that has a feature
switched off in settings.features can't write through it, whoever calls.
"""
from functools import wraps

from quart import request

from src.models.constants import ErrorCode
from src.core.api.response import error_response
from src.utils.tenant_context import get_current_tenant

FEATURES = ("customization", "partial_payment", "store_credit", "sort_order", "multi_category", "shared_customization_groups", "payment_due_dates", "inventory", "order_board", "waitlist", "bulk_order_status", "market_hours")

# order_self_service_mode -> the highest order-view link scope a tenant allows.
SELF_SERVICE_SCOPE_CEILING = {
    "staff_only": "read",
    "pay_only": "pay",
    "full_self_service": "full",
}


def feature_enabled(name):
    return bool(getattr(get_current_tenant().settings.features, name))


def ensure_feature(name, message=None):
    """For a rule inside business logic (not a whole route): 403 FEATURE_DISABLED when the tenant has `name` off."""
    from src.exceptions import Forbidden
    if not feature_enabled(name):
        raise Forbidden(message or f"The {name.replace('_', ' ')} feature is not enabled for this workspace", error_code=ErrorCode.FEATURE_DISABLED)


def require_feature(name):
    """Route decorator: 403 FEATURE_DISABLED when the tenant has `name` switched off."""
    assert name in FEATURES, name

    def decorator(view):
        @wraps(view)
        async def wrapper(*args, **kwargs):
            if not feature_enabled(name):
                return await error_response(
                    f"The {name.replace('_', ' ')} feature is not enabled for this workspace", 403,
                    error_code=ErrorCode.FEATURE_DISABLED,
                )
            return await view(*args, **kwargs)

        return wrapper

    return decorator


async def _body():
    """The JSON body via the same cached call the handlers make (Quart caches per `silent` value, so a
    different call would hand back a copy), or None when it isn't valid JSON."""
    try:
        return await request.get_json()
    except Exception:  # noqa: BLE001
        return None


def _contains_key(value, key):
    if isinstance(value, dict):
        return key in value or any(_contains_key(v, key) for v in value.values())
    if isinstance(value, list):
        return any(_contains_key(v, key) for v in value)
    return False


def _strip_key(value, key):
    if isinstance(value, dict):
        value.pop(key, None)
        for v in value.values():
            _strip_key(v, key)
    elif isinstance(value, list):
        for v in value:
            _strip_key(v, key)


def require_feature_for_field(name, field):
    """Route decorator for a write whose whole point is `field` (e.g. a bulk reorder): 403
    FEATURE_DISABLED when the tenant has `name` off and the body carries `field` anywhere."""
    assert name in FEATURES, name

    def decorator(view):
        @wraps(view)
        async def wrapper(*args, **kwargs):
            if not feature_enabled(name) and _contains_key(await _body(), field):
                return await error_response(
                    f"The {name.replace('_', ' ')} feature is not enabled for this workspace", 403,
                    error_code=ErrorCode.FEATURE_DISABLED,
                )
            return await view(*args, **kwargs)

        return wrapper

    return decorator


def ignore_field_unless_feature(name, field):
    """Route decorator for an ordinary write that round-trips `field` (an edit form resubmitting what
    it read): with `name` off the field is dropped from the body, so the write still succeeds and
    the stored value is untouched (a new record gets the default)."""
    assert name in FEATURES, name

    def decorator(view):
        @wraps(view)
        async def wrapper(*args, **kwargs):
            if not feature_enabled(name):
                _strip_key(await _body(), field)
            return await view(*args, **kwargs)

        return wrapper

    return decorator


INVENTORY_OFF = "Inventory management is not enabled for this workspace"


def ensure_inventory():
    """Every stock route, count and movement starts here: 403 FEATURE_DISABLED when the tenant has not turned `inventory` on."""
    ensure_feature("inventory", INVENTORY_OFF)
