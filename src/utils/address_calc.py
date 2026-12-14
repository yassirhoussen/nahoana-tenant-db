import math
import aiohttp

from src.config.config import config


def haversine_distance(lat1, lon1, lat2, lon2):
    """
    Calculate the great-circle distance between two points on the Earth using the Haversine formula.
    Returns distance in kilometers.
    """
    R = 6371  # Earth radius in kilometers
    phi1 = math.radians(float(lat1))
    phi2 = math.radians(float(lat2))
    delta_phi = math.radians(float(lat2) - float(lat1))
    delta_lambda = math.radians(float(lon2) - float(lon1))

    a = math.sin(delta_phi / 2) ** 2 + \
        math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2) ** 2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))

    return R * c

async def geocode_address(address):
    """
    Geocode an address using the free Nominatim (OpenStreetMap) API.
    Returns (latitude, longitude) as floats.
    Raises ValueError when the tenant has used up its daily lookups (`limits.geocodes_per_day`); every
    caller already treats a failed lookup as "no coordinates" and falls back to the default delivery fee.
    """
    from src.utils import metrics, rate_limit
    from src.utils.tenant_context import get_current_tenant_or_none
    tenant = get_current_tenant_or_none()
    if tenant is not None and not rate_limit.geocode_allowed(tenant):
        metrics.emit("GeocodesCapped")
        raise ValueError("Daily address lookup limit reached.")
    query = f"{address.get('civic_number', '')} {address.get('street_name', '')}, {address.get('town', '')}, {address.get('province', '')}, {address.get('postal_code', '')}, {address.get('country', '')}"
    url = "https://nominatim.openstreetmap.org/search"
    params = {
        "q": query,
        "format": "json",
        "limit": 1
    }
    headers = {
        # One platform value for every tenant (Phase 2 record, 2.4): Nominatim's
        # usage policy identifies the application, not its customers.
        "User-Agent": config.get("GEOCODING_USER_AGENT")
    }
    async with aiohttp.ClientSession() as session:
        async with session.get(url, params=params, headers=headers, timeout=aiohttp.ClientTimeout(total=10)) as response:
            response.raise_for_status()
            data = await response.json()
    if not data:
        raise ValueError("Could not geocode address.")
    lat = float(data[0]["lat"])
    lon = float(data[0]["lon"])
    return lat, lon