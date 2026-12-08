from quart import Blueprint
from src.utils.response import success_response

order_tracking = Blueprint('order_tracking', __name__)

@order_tracking.route('/api/orders/<order_id>/tracking', methods=['GET'])
async def track_order(order_id):
    # TODO: Add order tracking logic
    return await success_response("Order tracking info", {"order_id": order_id})