"""
Field conversions shared by the models' to_dict() / from_dict().

Moved out of the model files (owner rule, 2026-12-07: model files hold only
model classes; helpers live in src/utils/).
"""
from datetime import datetime


def to_iso(value):
    """datetime -> ISO string for DynamoDB/JSON; None and strings pass through."""
    return value.isoformat() if isinstance(value, datetime) else value


def parse_datetime(value, on_error=None):
    """Stored value -> datetime. None stays None; a datetime passes through;
    an unparseable string returns `on_error`."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return on_error


def to_str(value):
    """str(value), or None when value is None (Decimals in API responses)."""
    return str(value) if value is not None else None


def optional_int(value):
    """int(value), or None when empty or not a whole number."""
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def typed_list(cls, values):
    """An embedded list as model instances: dict entries go through cls.from_dict,
    instances pass through, None becomes []."""
    return [cls.from_dict(v) if isinstance(v, dict) else v for v in (values or [])]
