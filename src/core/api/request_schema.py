"""Parse a request body with a Schema inside a handler that is not a BaseHandler (service endpoints)."""
from quart import request

from src.exceptions import ValidationFailed
from src.models.constants import ErrorCode
from src.core.api.schema import Schema


async def parse_body(schema: type[Schema]) -> dict:
    """The cleaned body, or ValidationFailed (400 VALIDATION_FAILED with `data.errors[] = {field, code, message}`)."""
    try:
        body = await request.get_json()
    except Exception:  # noqa: BLE001 - invalid JSON is the caller's mistake
        body = None
    if body is None:
        raise ValidationFailed("Invalid JSON payload")
    parsed = schema.parse(body)
    if parsed.errors:
        raise ValidationFailed("The request does not fit this resource", error_code=ErrorCode.VALIDATION_FAILED,
                               data={"errors": [e.to_dict() for e in parsed.errors]})
    return parsed.data
