from quart import Blueprint, jsonify

admin_management = Blueprint('admin', __name__)

_DEPRECATED = {"error": "This endpoint is deprecated. Use /api/users/* instead."}


@admin_management.route('/users/list', methods=['GET'])
async def list_users():
    # Deprecated — use GET /api/users/list instead.
    return jsonify(_DEPRECATED), 410


@admin_management.route("/users/get/<user_id>", methods=["GET"])
async def get_user(**_):
    # Deprecated — use GET /api/users/id/<user_id> instead.
    return jsonify(_DEPRECATED), 410


@admin_management.route("/users/create", methods=["POST"])
async def create_user(**_):
    # Deprecated — use POST /api/users/create instead.
    return jsonify(_DEPRECATED), 410


@admin_management.route("/users/<user_id>/update", methods=["PUT"])
async def update_user(**_):
    # Deprecated — use PUT /api/users/update/<user_id> instead.
    return jsonify(_DEPRECATED), 410


@admin_management.route("/users/grant/<user_id>/admin", methods=["PUT"])
async def grant_admin(**_):
    # Deprecated — use PUT /api/users/<user_id>/grant-admin instead.
    return jsonify(_DEPRECATED), 410


@admin_management.route("/users/revoke/<user_id>/admin", methods=["PUT"])
async def revoke_admin(**_):
    # Deprecated — use PUT /api/users/<user_id>/revoke-admin instead.
    return jsonify(_DEPRECATED), 410


@admin_management.route("/users/<user_id>/delete", methods=["DELETE"])
async def delete_user(**_):
    # Deprecated — use DELETE /api/users/<user_id> instead.
    return jsonify(_DEPRECATED), 410


@admin_management.route('/override/<order_id>', methods=['PATCH'])
async def override_order(**_):
    # Deprecated — use PATCH /api/users/orders/<order_id>/override-status instead.
    return jsonify(_DEPRECATED), 410


@admin_management.route('override/<order_id>/items', methods=['PUT'])
async def override_order_items(**_):
    # Deprecated — use PUT /api/users/orders/<order_id>/override-items instead.
    return jsonify(_DEPRECATED), 410


@admin_management.route('override/<order_id>/delivery/address', methods=['PUT'])
async def override_order_address(**_):
    # Deprecated — use PUT /api/users/orders/<order_id>/override-address instead.
    return jsonify(_DEPRECATED), 410