"""Reading query-string parameters the same way in every handler."""
from datetime import date

from quart import request

from src.exceptions import ValidationFailed


def iso_date_arg(name):
    """`?<name>=2026-12-14` as an ISO date string (a date-time's date part is accepted), None when absent, else 400."""
    text = (request.args.get(name) or "").strip()
    if not text:
        return None
    day = text[:10] if len(text) > 10 and text[10] in "T " else text
    try:
        return date.fromisoformat(day).isoformat()
    except ValueError:
        raise ValidationFailed(f"{name} must be an ISO date (2026-12-14)") from None
