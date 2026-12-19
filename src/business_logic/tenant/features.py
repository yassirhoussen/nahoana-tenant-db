"""
Feature gate for writes (Phase 4 record 4.21): a tenant that has a feature
switched off in settings.features can't write through it, whoever calls.
"""
from functools import wraps

from quart import request

from src.models.constants import ErrorCode
from src.core.api.response import error_response
from src.core.base_logic import BaseLogic
from src.business_logic.constants import FEATURES, SELF_SERVICE_SCOPE_CEILING, INVENTORY_OFF


class Features(BaseLogic):
    """Feature gate for writes (Phase 4 record 4.21)."""


    @classmethod
    def require_feature(cls, name):
        """Route decorator: 403 FEATURE_DISABLED when the tenant has `name` switched off."""
        assert name in FEATURES, name

        def decorator(view):
            @wraps(view)
            async def wrapper(*args, **kwargs):
                if not cls.feature_enabled(name):
                    return await error_response(
                        f"The {name.replace('_', ' ')} feature is not enabled for this workspace", 403,
                        error_code=ErrorCode.FEATURE_DISABLED,
                    )
                return await view(*args, **kwargs)

            return wrapper

        return decorator

    @classmethod
    async def _body(cls):
        """The JSON body via the same cached call the handlers make (Quart caches per `silent` value, so a
        different call would hand back a copy), or None when it isn't valid JSON."""
        try:
            return await request.get_json()
        except Exception:  # noqa: BLE001
            return None

    @classmethod
    def _contains_key(cls, value, key):
        if isinstance(value, dict):
            return key in value or any(cls._contains_key(v, key) for v in value.values())
        if isinstance(value, list):
            return any(cls._contains_key(v, key) for v in value)
        return False

    @classmethod
    def _strip_key(cls, value, key):
        if isinstance(value, dict):
            value.pop(key, None)
            for v in value.values():
                cls._strip_key(v, key)
        elif isinstance(value, list):
            for v in value:
                cls._strip_key(v, key)

    @classmethod
    def require_feature_for_field(cls, name, field):
        """Route decorator for a write whose whole point is `field` (e.g. a bulk reorder): 403
        FEATURE_DISABLED when the tenant has `name` off and the body carries `field` anywhere."""
        assert name in FEATURES, name

        def decorator(view):
            @wraps(view)
            async def wrapper(*args, **kwargs):
                if not cls.feature_enabled(name) and cls._contains_key(await cls._body(), field):
                    return await error_response(
                        f"The {name.replace('_', ' ')} feature is not enabled for this workspace", 403,
                        error_code=ErrorCode.FEATURE_DISABLED,
                    )
                return await view(*args, **kwargs)

            return wrapper

        return decorator

    @classmethod
    def ignore_field_unless_feature(cls, name, field):
        """Route decorator for an ordinary write that round-trips `field` (an edit form resubmitting what
        it read): with `name` off the field is dropped from the body, so the write still succeeds and
        the stored value is untouched (a new record gets the default)."""
        assert name in FEATURES, name

        def decorator(view):
            @wraps(view)
            async def wrapper(*args, **kwargs):
                if not cls.feature_enabled(name):
                    cls._strip_key(await cls._body(), field)
                return await view(*args, **kwargs)

            return wrapper

        return decorator

    @classmethod
    def ensure_inventory(cls):
        """Every stock route, count and movement starts here: 403 FEATURE_DISABLED when the tenant has not turned `inventory` on."""
        cls.ensure_feature("inventory", INVENTORY_OFF)
