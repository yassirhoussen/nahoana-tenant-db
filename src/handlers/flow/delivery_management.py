"""
Delivery estimate (docs/new/DELIVERY_TRACKING_HANDLERS.md): one stateless route, `POST /api/delivery/estimate`.

Not a resource (no model, no table), so it is not a BaseHandler: an NhBlueprint declares the route's role, its
storefront access and its operation id, a Schema validates the body, and the maths lives in
src/business_logic/sales/delivery_logic.py. The fee comes from the calling tenant's settings (delivery pricing and store
location).

What changes for a caller: a missing address field is `400 VALIDATION_FAILED` with `data.errors[]` (it was `422` with
`missing: [...]`), and a field the API doesn't know is refused.
"""
from src.core.api.nh_blueprint import NhBlueprint
from src.core.api.request_schema import parse_body
from src.core.api.response import success_response
from src.core.api.schema import Coordinate, Schema, Str
from src.business_logic.sales.delivery_logic import DeliveryLogic

delivery_management = NhBlueprint("delivery_management", __name__)


class EstimateRequest(Schema):
    civic_number = Str(required=True, allow_blank=False, max_length=20)
    street_name = Str(required=True, allow_blank=False, max_length=120)
    town = Str(required=True, allow_blank=False, max_length=120)
    province = Str(required=True, allow_blank=False, max_length=60)
    postal_code = Str(required=True, allow_blank=False, max_length=20)
    country = Str(required=True, allow_blank=False, max_length=60)
    latitude = Coordinate(limit=90, nullable=True)       # both given: used as-is, no geocoding call
    longitude = Coordinate(limit=180, nullable=True)
    # Fields the storefront's address object also carries; accepted and ignored.
    address_id = Str(max_length=100, nullable=True)
    geocode_source = Str(max_length=20, nullable=True)


@delivery_management.route("/estimate", methods=["POST"], role="MANAGER", ecom=True, operation="delivery.estimate")
async def estimate_delivery():
    message, data = await DeliveryLogic.estimate(await parse_body(EstimateRequest))
    return await success_response(message, data)
