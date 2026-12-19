"""
Order tracking (docs/new/DELIVERY_TRACKING_HANDLERS.md): `GET /api/tracking/<order_id>`, the customer's view of
where an order is. It used to be a stub that echoed the order id back, at `/api/tracking/api/orders/<id>/tracking`
(kept as a deprecated alias).

Like every order-scoped route the storefront key can reach, it needs the order capability token
(`X-Order-Token`, read scope is enough, so a mailed order-view link works): the tenant admin key always passes.
No staff session: tracking is a customer route. Not a BaseHandler (no CRUD resource): an NhBlueprint plus
src/business_logic/sales/tracking_logic.py.
"""
from quart import request

from src.dao.sales.order_dao import OrderDAO
from src.exceptions import Forbidden
from src.core.security.access_control import order_access_allowed
from src.core.api.nh_blueprint import Alias, NhBlueprint
from src.core.api.response import error_response, success_response
from src.core.security.caller import Caller
from src.business_logic.sales.tracking_logic import TrackingLogic

order_tracking = NhBlueprint("order_tracking", __name__)


@order_tracking.route("/<order_id>", methods=["GET"], ecom=True, operation="tracking.get",
                      aliases=[Alias("/api/orders/<order_id>/tracking")])
async def track_order(order_id):
    order = OrderDAO.get({"order_id": order_id})
    if order is None:
        return await error_response("Order not found", 404)
    if not order_access_allowed(order, Caller.current(), request, required_scope="read"):
        raise Forbidden("Access to this order is not allowed")
    return await success_response("Order tracking info", TrackingLogic.tracking_view(order))
