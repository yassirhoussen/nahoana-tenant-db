# convert datetine to string
from datetime import datetime
from decimal import Decimal, InvalidOperation
import random
import secrets
from uuid import uuid1, uuid4
import time


def format_datetime(dt):
    """
    Convert a datetime object to an ISO 8601 formatted string.
    """
    if dt:
        return dt.isoformat()
    return None


# convert to datetime if string
def parse_datetime(dt_str):
    """
    Convert an ISO 8601 formatted string to a datetime object.
    If already a datetime object, return as is.
    """
    if not dt_str:
        return None
    if isinstance(dt_str, datetime):
        return dt_str
    return datetime.fromisoformat(dt_str)


def parse_iso_datetime(dt_str):
    try:
        return datetime.fromisoformat(dt_str)
    except Exception:
        # Try adding ":00" if missing seconds
        if dt_str and len(dt_str) == 16:
            return datetime.fromisoformat(dt_str + ":00")
        raise


def dt_to_iso(dt):
    # Only call isoformat if not already a string
    if isinstance(dt, str):
        return dt
    return dt.isoformat() if dt else None


def _encode64(number, size):
    chars = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
    result = list()
    for _ in range(size):
        result.append(chars[number % 64])
        number //= 64
    return "".join(reversed(result))


def timebased_uuid(len=32):
    """
    Generate a time-based UUID string of specified length.
    Default length is 32 characters.
    """
    uid = uuid4()
    now = datetime.utcnow()
    daysSince2000 = (now - datetime(2000, 1, 1)).days
    secondsSinceMidnight = now.hour * 3600 + now.minute * 60 + now.second
    fractionOfSecond = now.microsecond / 1_000_000
    precision = 128
    timeStamp = daysSince2000 * 86400 + int(secondsSinceMidnight)
    timeStamp = timeStamp * precision + int(fractionOfSecond * precision)
    # encode64 and how to use it is not defined in your code, so this line may still error
    # return _encode64(timeStamp << 128 | int(uid), len)
    return str(uuid1()).replace("-", "")[:len]


def generate_url(base_url, path, params=None):
    """
    Generate a URL with the given base URL, path, and query parameters.
    """
    if params:
        query_string = "&".join(f"{key}={value}" for key, value in params.items())
        return f"{base_url}/{path}?{query_string}"
    return f"{base_url}/{path}"


def generate_uuid(len=6):
    """
    Generate a random UUID.
    """
    return str(uuid4()).replace("-", "")[
        :len
    ]  # Remove dashes for a compact representation


def generate_number():
    now = datetime.now()
    # YYMDHHMMSS (Year, Month, Day, Hour, Minute, Second)
    time_part = now.strftime("%y%m%d%H%M%S")
    random_part = f"{random.randint(0, 9999):04d}"
    return time_part + random_part


def generate_human_number(tenant_prefix, random_digits=5):
    """
    Human-readable, tenant-scoped candidate number: "{PREFIX}-{YYMMDD}-{RANDOM}".
    Not unique on its own (see BaseModel.generate_unique_number for the
    collision-checked wrapper) — the date segment only narrows the collision
    domain to one tenant-day rather than eliminating it.
    """
    from src.utils.tenant_time import tenant_now
    date_part = tenant_now().strftime("%y%m%d")      # the tenant's day (UTC outside a request)
    random_part = str(secrets.randbelow(10 ** random_digits)).zfill(random_digits)
    return f"{tenant_prefix}-{date_part}-{random_part}"


def remove_none(d):
    """Recursively remove None values from dicts and lists."""
    if isinstance(d, dict):
        return {k: remove_none(v) for k, v in d.items() if v is not None}
    elif isinstance(d, list):
        return [remove_none(v) for v in d if v is not None]
    else:
        return d


def convert_floats_to_decimal(obj):
    if isinstance(obj, float):
        return Decimal(str(obj))
    elif isinstance(obj, dict):
        return {k: convert_floats_to_decimal(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [convert_floats_to_decimal(v) for v in obj]
    else:
        return obj


def decimal_to_float(obj):
    if isinstance(obj, list):
        return [decimal_to_float(i) for i in obj]
    elif isinstance(obj, dict):
        return {k: decimal_to_float(v) for k, v in obj.items()}
    elif isinstance(obj, Decimal):
        return float(obj)
    else:
        return obj


def safe_decimal(val):
    try:
        if val is None or val == "":
            return Decimal("0.00")
        return Decimal(str(val))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0.00")


def decimal_2_places(value):
    """
    Ensure a Decimal value has two decimal places.
    """
    if not isinstance(value, Decimal):
        value = safe_decimal(value)
    return value.quantize(Decimal("0.01"))


def safe_int(val):
    try:
        if val is None or val == "":
            return 0
        return int(val)
    except (TypeError, ValueError):
        return 0


def normalize_bool(value, default=True):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ["true", "1", "yes", "on"]
    return bool(value)


def parse_pagination_params(request_args):
    """
    Parse ?limit=N&cursor=<str> from a Quart request.args dict.
    Returns (limit: int, cursor: str|None).
    limit is clamped to [1, MAX_PAGE_SIZE] using values from config.
    """
    from src.config.config import config  # local import to avoid circular deps
    pagination_cfg = config.get("PAGINATION", {})
    default_size = pagination_cfg.get("DEFAULT_PAGE_SIZE", 20)
    max_size = pagination_cfg.get("MAX_PAGE_SIZE", 100)

    try:
        limit = int(request_args.get("limit", default_size))
    except (TypeError, ValueError):
        limit = default_size
    limit = max(1, min(limit, max_size))
    cursor = request_args.get("cursor") or None
    return limit, cursor


def build_pagination(limit, cursor, next_cursor):
    """Return the pagination envelope dict for success_response."""
    return {
        "limit": limit,
        "cursor": cursor,
        "next_cursor": next_cursor,
        "has_more": next_cursor is not None,
    }

