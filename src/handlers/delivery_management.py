import math

from quart import Blueprint, request

from src.utils.address_calc import geocode_address, haversine_distance
from src.utils.response import error_response, success_response
from src.config.tenant_settings import delivery_pricing, store_coordinates
import logging
logger = logging.getLogger(__name__)

delivery_management = Blueprint("delivery_management", __name__)

_REQUIRED_FIELDS = ["civic_number", "street_name", "town", "province", "postal_code", "country"]


@delivery_management.route("/estimate", methods=["POST"])
async def estimate_delivery():
    body = await request.get_json() or {}

    missing = [f for f in _REQUIRED_FIELDS if not body.get(f)]
    if missing:
        return await error_response("Missing required address fields", 422, missing=missing)

    pricing = delivery_pricing()
    store_lat, store_lon = store_coordinates()

    lat = body.get("latitude")
    lon = body.get("longitude")
    geocode_source = "payload" if (lat and lon) else None

    if not (lat and lon):
        try:
            lat, lon = await geocode_address(body)
            geocode_source = "nominatim"
        except Exception as geo_err:
            logger.error(f"Geocoding failed in delivery estimate (non-blocking): {geo_err}")

    if not (lat and lon):
        return await success_response(
            "Delivery estimate (geocoding unavailable — default fee applied)",
            {
                "fee": pricing["default_price"],
                "distance_km": None,
                "in_range": True,
                "geocode_source": "default",
            },
        )

    distance_km = haversine_distance(store_lat, store_lon, lat, lon)
    distance_km = round(distance_km, 1)
    max_km = pricing["max_distance_km"]

    if distance_km > max_km:
        return await success_response(
            "Address is outside the delivery area",
            {
                "fee": None,
                "distance_km": distance_km,
                "in_range": False,
                "geocode_source": geocode_source,
            },
        )

    raw_price = pricing["base_price"] + (distance_km * pricing["per_km_price"])
    fee = round(math.ceil(raw_price / 0.25) * 0.25, 2)

    return await success_response(
        "Delivery estimate calculated",
        {
            "fee": fee,
            "distance_km": distance_km,
            "in_range": True,
            "geocode_source": geocode_source,
        },
    )
