from quart import jsonify

async def success_response(message, data=None, status_code=200, pagination=None):
    response = {
        "message": message,
        "data": data,
    }
    if pagination is not None:
        response["pagination"] = pagination
    return jsonify(response), status_code

async def ok(data=None, message="OK", pagination=None):
    """
    200 success, data first because that is the part a handler cares about:

        return await ok(category.to_dict())
        return await ok([c.to_dict() for c in page], "Categories retrieved", pagination=build_pagination(...))

    Same envelope as success_response (`{"message", "data"}`, plus "pagination" when given).
    """
    return await success_response(message, data, 200, pagination)


async def created(data=None, message="Created"):
    """201 success for a newly created record: `return await created(category.to_dict())`."""
    return await success_response(message, data, 201)


async def auth_error_response(error):
    """An AuthError / UserRuleError as an error response (error_code and extras beside message/data;
    a 429 also carries a Retry-After header)."""
    extra = dict(error.extra)
    if error.error_code:
        extra["error_code"] = error.error_code
    response, status = await error_response(error.message, error.status, **extra)
    if status == 429 and "retry_after" in error.extra:
        response.headers["Retry-After"] = str(error.extra["retry_after"])
    return response, status


async def app_error_response(error):
    """
    Any NhBaseException as an error response: error_code and the exception's extra keys sit beside
    message/data; a 429 with `retry_after` also carries a Retry-After header.
    """
    extra = dict(error.extra)
    if error.error_code:
        extra["error_code"] = error.error_code
    response, status = await error_response(error.message, error.status, **extra)
    if status == 429 and "retry_after" in error.extra:
        response.headers["Retry-After"] = str(error.extra["retry_after"])
    return response, status


async def error_response(message, status_code=400, **extra):
    # Same envelope as success_response: {"message", "data"}; extra keys
    # (e.g. error_code, missing) sit beside them, and may replace "data".
    response = {
        "message": message,
        "data": None,
        **extra,
    }
    return jsonify(response), status_code