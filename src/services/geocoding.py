from src.models.address import Address
from src.models.constants import DeliveryMethod
from src.services.address_calc import geocode_address
import logging
logger = logging.getLogger(__name__)

_DIFF_FIELDS = ("civic_number", "street_name", "town", "postal_code", "province", "country")


async def resolve_delivery_address(addr_data: dict, delivery_method: str, existing_address: Address = None) -> Address:
    """
    Build an Address object for an order, applying geocoding rules:

    - Pickup: return address as-is, no geocoding.
    - Delivery + payload has lat/lng: use them, stamp geocode_source='payload'.
    - Delivery + no payload coords + address changed vs existing (or no existing): geocode.
    - Delivery + no payload coords + address unchanged vs existing: copy existing coords forward.
    - Geocoding failure is non-blocking: address saved without coords, delivery falls back to default price.

    Args:
        addr_data: raw address dict from request payload.
        delivery_method: the delivery method string from the payload.
        existing_address: the Address object currently stored on the order (for update flows). None on create.

    Returns:
        Address object with lat/lng and geocode_source set where possible.
    """
    address = Address.from_dict(addr_data)
    is_delivery = str(delivery_method).upper() == str(DeliveryMethod.DELIVERY).upper()

    if not is_delivery:
        return address

    # Payload already provides coordinates — trust them
    if addr_data.get("latitude") and addr_data.get("longitude"):
        address.geocode_source = "payload"
        return address

    # Determine whether geocoding is needed
    old_addr = existing_address.to_dict() if existing_address else {}
    address_changed = any(
        str(old_addr.get(f, "")).strip().lower() != str(addr_data.get(f, "")).strip().lower()
        for f in _DIFF_FIELDS
    )
    coords_missing = not old_addr.get("latitude") or not old_addr.get("longitude")

    if not address_changed and not coords_missing:
        # Address unchanged — carry forward existing coords
        address.latitude = old_addr.get("latitude")
        address.longitude = old_addr.get("longitude")
        address.geocode_source = old_addr.get("geocode_source")
        return address

    # Geocode: new address or missing coords
    try:
        lat, lon = await geocode_address(addr_data)
        address.latitude = lat
        address.longitude = lon
        address.geocode_source = "nominatim"
    except Exception as geo_err:
        logger.error(f"Geocoding failed (non-blocking): {geo_err}")

    return address
