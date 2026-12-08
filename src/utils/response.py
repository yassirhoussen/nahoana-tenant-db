from quart import jsonify

async def success_response(message, data=None, status_code=200, pagination=None):
    response = {
        "message": message,
        "data": data,
    }
    if pagination is not None:
        response["pagination"] = pagination
    return jsonify(response), status_code

async def error_response(message, status_code=400, **extra):
    response = {
        "message": message,
        **extra,
    }
    return jsonify(response), status_code