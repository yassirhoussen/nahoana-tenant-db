"""
Pre-orders (docs/new/ORDER_PREORDER_HANDLERS.md): a service endpoint, an `NhBlueprint` over
src/business_logic/sales/preorder_logic.py. One route:

  POST /api/preorders/create     the storefront's checkout: a client (new, or an existing one the caller proves they are)
                                 and an order, in one call, then the confirmation email

Body: `{client: {...}, order: {...}, suppress_confirmation?}`. The order part is validated like `POST /api/orders/create`
(catalogue prices, one discount, delivery address); fields it doesn't know (the storefront also sends `order_total`) are
ignored, as before. What changed: a catalogue item that doesn't exist is a 422 (the payload's price used to be trusted),
only staff can open an order past Draft, and a `client_id` that doesn't match the caller's contact details no longer
risks overwriting that client (the new client record took the submitted `client_id`).
"""

from src.exceptions import ValidationFailed
from src.handlers.crud.order_management import CreateOrder
from src.models.constants import ErrorCode, UserRole
from src.core.api.nh_blueprint import NhBlueprint
from src.core.api.request_schema import parse_body
from src.core.api.response import created
from src.core.api.schema import Bool, Raw, Schema
from src.core.security.caller import Caller
from src.business_logic.sales.order_service import OrderService
from src.business_logic.sales.preorder_logic import PreorderLogic

ORDER_FIELDS = tuple(n for n in CreateOrder.field_names() if n not in ("client_id", "order_id"))   # client_id is the client's, never the payload's


class Preorder(Schema):
    client = Raw(required=True)
    order = Raw(required=True)
    suppress_confirmation = Bool()


preorder_management = NhBlueprint("preorder_management", __name__)


@preorder_management.route("/create", methods=["POST"], role=UserRole.MANAGER, ecom=True, operation="preorders.create")
async def preorder_create():
    data = await parse_body(Preorder)
    if not isinstance(data["client"], dict) or not data["client"]:
        raise ValidationFailed("client payload is required")
    if not isinstance(data["order"], dict) or not data["order"]:
        raise ValidationFailed("order payload is required")
    wanted = {k: v for k, v in data["order"].items() if k in ORDER_FIELDS}
    parsed = CreateOrder.parse({**wanted, "client_id": "-"})
    if parsed.errors:
        raise ValidationFailed("The request does not fit this resource", error_code=ErrorCode.VALIDATION_FAILED,
                               data={"errors": [e.to_dict() for e in parsed.errors]})
    order_data = {k: v for k, v in parsed.data.items() if k != "client_id"}
    if not order_data.get("orderItems"):
        raise ValidationFailed("orderItems cannot be empty")
    order, client, token, notification = await PreorderLogic.create(
        data["client"], order_data, is_admin=Caller.current().acts_as_admin, send_email=not data.get("suppress_confirmation", False))
    payload = await OrderService.full_payload(order)
    return await created({**payload, "notification": notification, "access_token": token}, "client and order record successfully created")
