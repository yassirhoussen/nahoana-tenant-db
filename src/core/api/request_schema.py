"""Parse a request body with a Schema inside a handler that is not a BaseHandler (service endpoints)."""
from quart import request

from src.exceptions import ValidationFailed
from src.models.constants import ErrorCode
from src.core.api.schema import Schema


async def parse_body(schema: type[Schema], optional: bool = False) -> dict:
    """
    The cleaned body, or ValidationFailed (400 VALIDATION_FAILED with `data.errors[] = {field, code, message}`).
    `optional=True` is for a route whose every field is optional: no body at all is the empty body (a body that is
    there but is not valid JSON is still refused).
    """
    try:
        body = await request.get_json(silent=optional)
    except Exception:  # noqa: BLE001 - invalid JSON is the caller's mistake
        body = None
    if body is None and optional and not await request.get_data():
        body = {}
    if body is None:
        raise ValidationFailed("Invalid JSON payload")
    parsed = schema.parse(body)
    if parsed.errors:
        raise ValidationFailed("The request does not fit this resource", error_code=ErrorCode.VALIDATION_FAILED,
                               data={"errors": [e.to_dict() for e in parsed.errors]})
    return parsed.data
