"""Postman collection for POST /api/delivery/estimate (docs/new/DELIVERY_TRACKING_HANDLERS.md)."""
from scripts.postman.builder import collection, common_folders, folder, req

ADDRESS = {"civic_number": "5", "street_name": "Elm St", "town": "Dieppe", "province": "NB", "postal_code": "E1A 1A1", "country": "Canada"}


def build():
    c = common_folders()
    return collection(
        "nahoana-tenant-db: delivery estimate",
        "One stateless route. The fee comes from the calling tenant's settings (delivery pricing, store location). "
        "Without latitude/longitude the address is geocoded with Nominatim; with them the call is instant. "
        "See docs/HOWTO/HOWTO_POSTMAN.md.",
        {"access_token": ""},
        c["health"],
        folder(
            "1. Estimate (admin key)",
            req("Estimate with payload coordinates (no geocoding)", "POST", "/api/delivery/estimate", expect=200,
                body={**ADDRESS, "latitude": 46.0984, "longitude": -64.7131},
                desc="geocode_source is 'payload'. With the alpha store in Moncton (46.0878, -64.7782) this is about 5 km."),
            req("Estimate by address (geocoded)", "POST", "/api/delivery/estimate", expect=200, body=ADDRESS,
                desc="geocode_source is 'nominatim', or 'default' (and the tenant's default fee) when geocoding is unavailable."),
            req("Far away (in_range false, fee null)", "POST", "/api/delivery/estimate", expect=200,
                body={**ADDRESS, "town": "Halifax", "province": "NS", "latitude": 44.6488, "longitude": -63.5752}),
            req("Missing fields (400, every problem listed)", "POST", "/api/delivery/estimate", expect=400, body={"town": "Dieppe"}),
            req("Unknown field (400)", "POST", "/api/delivery/estimate", expect=400, body={**ADDRESS, "oops": 1}),
            req("Bad latitude (400)", "POST", "/api/delivery/estimate", expect=400, body={**ADDRESS, "latitude": 500, "longitude": 1}),
            req("GET is not allowed (405)", "GET", "/api/delivery/estimate", expect=405),
        ),
        folder(
            "2. Storefront key (ecom)",
            req("Estimate (200)", "POST", "/api/delivery/estimate", key="ecom_key", expect=200, body={**ADDRESS, "latitude": 46.0984, "longitude": -64.7131}),
        ),
        folder(
            "3. Staff session (MANAGER and up)",
            c["login"],
            req("Estimate with a staff session", "POST", "/api/delivery/estimate", key="console_key", bearer=True, expect=200,
                body={**ADDRESS, "latitude": 46.0984, "longitude": -64.7131}),
        ),
        folder(
            "4. Another tenant prices with its own settings",
            req("Same address, the other tenant's key", "POST", "/api/delivery/estimate", key="other_admin_key", expect=200,
                body={**ADDRESS, "latitude": 46.0984, "longitude": -64.7131},
                desc="Compare fee and in_range with folder 1: each tenant has its own base price, per-km rate and store location."),
        ),
    )
