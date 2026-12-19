"""Delivery fee estimate for an address: the maths behind POST /api/delivery/estimate (docs/new/DELIVERY_TRACKING_HANDLERS.md)."""
import logging
import math

from src.config.tenant_settings import delivery_pricing, store_coordinates
from src.services.address_calc import geocode_address, haversine_distance
from src.core.base_logic import BaseLogic
from src.business_logic.constants import FEE_STEP

logger = logging.getLogger(__name__)


class DeliveryLogic(BaseLogic):
    """Delivery fee estimate for an address."""

    @classmethod
    def fee_for(cls, distance_km: float, pricing: dict) -> float:
        return round(math.ceil((pricing["base_price"] + distance_km * pricing["per_km_price"]) / FEE_STEP) * FEE_STEP, 2)

    @classmethod
    async def estimate(cls, address: dict):
        """
        (message, data) for the current tenant's delivery pricing and store location.
        `address` carries the civic_number/street_name/town/province/postal_code/country fields and, optionally,
        latitude/longitude (used as given, geocode_source "payload"); otherwise the address is geocoded. If geocoding
        fails the tenant's default fee applies (geocode_source "default", distance unknown, in_range true).
        """
        pricing = delivery_pricing()
        store_lat, store_lon = store_coordinates()
        lat, lon = address.get("latitude"), address.get("longitude")
        source = "payload" if (lat is not None and lon is not None) else None

        if source is None:
            try:
                lat, lon = await geocode_address(address)
                source = "nominatim"
            except Exception as error:  # noqa: BLE001 - an estimate must still answer
                logger.error("Geocoding failed in delivery estimate (non-blocking): %s", error)
                return ("Delivery estimate (geocoding unavailable: default fee applied)",
                        {"fee": pricing["default_price"], "distance_km": None, "in_range": True, "geocode_source": "default"})

        distance_km = round(haversine_distance(store_lat, store_lon, float(lat), float(lon)), 1)
        if distance_km > pricing["max_distance_km"]:
            return ("Address is outside the delivery area",
                    {"fee": None, "distance_km": distance_km, "in_range": False, "geocode_source": source})
        return ("Delivery estimate calculated",
                {"fee": cls.fee_for(distance_km, pricing), "distance_km": distance_km, "in_range": True, "geocode_source": source})
