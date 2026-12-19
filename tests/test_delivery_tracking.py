"""
Delivery estimate and order tracking (src/handlers/delivery_management.py, order_tracking.py), against the REAL
route manifest. Offline, on moto. Run directly:

    python3 tests/test_delivery_tracking.py

Covers: the estimate (payload coordinates, geocoded, geocoding failure, outside the area, validation, the storefront
key, per-tenant pricing); tracking (step timelines for delivery and pickup, canceled, order token / admin key,
derived read link, unknown order, tenant isolation, the deprecated URL); and that the admin handler is gone.
"""
import asyncio
import os
import re
import sys
from datetime import datetime, timedelta

sys.path.insert(0, ".")
os.environ.pop("ROUTE_MANIFEST_PATH", None)        # this suite is about the real manifest
os.environ.update(
    ENVIRONMENT="production", AWS_REGION="ca-central-1", AWS_DEFAULT_REGION="ca-central-1",
    AWS_ACCESS_KEY_ID="testing", AWS_SECRET_ACCESS_KEY="testing", TABLE_PREFIX="nh_test_",
    X_API_KEY_PLATFORM="platform-test-key", X_API_KEY_CONSOLE="console-test-key",
    STAFF_RESET_LIMIT="100", STAFF_FORGOT_MIN_SECONDS="0", ORDER_LINK_TOKEN_SECRET="order-link-test-secret",
)

from moto import mock_aws  # noqa: E402

mock = mock_aws()
mock.start()

from src.business_logic.sales.delivery_logic import DeliveryLogic  # noqa: E402
from src.business_logic.tenant.db_setup import DbSetup  # noqa: E402
from quart_app import app  # noqa: E402
from src.config.config import config  # noqa: E402
from src.core import base_dao  # noqa: E402
from src.dao.tenant.tenant_api_key_dao import TenantApiKeyDAO  # noqa: E402
from src.dao.tenant.tenant_dao import TenantDAO  # noqa: E402
from src.dao.tenant.tenant_slug_dao import TenantSlugDAO  # noqa: E402
from src.exceptions import RouteManifestError  # noqa: E402
from src.models.tenant.tenant import Tenant  # noqa: E402
from src.models.tenant.tenant_settings import TenantSettings  # noqa: E402
from src.business_logic.sales import delivery_logic  # noqa: E402
from src.services import cache as cache_module, staff_email  # noqa: E402
from src.services.active_sessions import ActiveSessions  # noqa: E402
from src.core.api.route_registry import RouteRegistry  # noqa: E402
from src.utils.tenant_context import tenant_scope  # noqa: E402

CONSOLE = "console-test-key"
PASSWORD = "Correct-horse-1"
KEYS, ECOM = {}, {}
_ip = [0]


class FakeEmail:
    sent = []

    def send_email(self, to_address, subject, body_text, body_html=None, **_):
        FakeEmail.sent.append({"to": to_address, "subject": subject, "text": body_text})


staff_email.EmailService = FakeEmail


async def _open(method, path, key, json=None, token=None, raw=None):
    _ip[0] += 1
    headers = {"X-API-KEY": key, "X-Client-IP": f"10.2.{_ip[0] // 250}.{_ip[0] % 250}"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    kwargs = {"data": raw, "headers": {**headers, "Content-Type": "application/json"}} if raw is not None else {"json": json, "headers": headers}
    response = await app.test_client().open(path, method=method, **kwargs)
    return response.status_code, await response.get_json(), response.headers


def call(method, path, key, json=None, token=None, raw=None):
    status, body, _ = asyncio.run(_open(method, path, key, json, token, raw))
    assert isinstance(body, dict) and "message" in body and "data" in body, (method, path, status, body)
    return status, body


def staff(method, path, token, json=None):
    return call(method, path, CONSOLE, json, token)


def last_code(pattern):
    match = re.search(pattern, FakeEmail.sent[-1]["text"])
    assert match, FakeEmail.sent[-1]["text"]
    return match.group(1)


def setup():
    assert not DbSetup.setup_all_tables()["errors"]
    for tid in ("a", "b"):
        TenantDAO.create(Tenant(tenant_id=tid, name=f"Tenant {tid.upper()}", settings=TenantSettings.from_dict({"store": {
            "name": f"Tenant {tid.upper()}", "email": f"hello@{tid}.example.test", "phone": "+1-506-555-0100",
            "address": {"street_name": "1 Test St", "city": "Moncton", "state": "NB", "postal_code": "E1C 0A1",
                        "country": "Canada", "latitude": 46.09, "longitude": -64.78}}})))
        assert TenantSlugDAO.claim(tid, tid)
        KEYS[tid], _ = TenantApiKeyDAO.issue(tid, "admin", label="test")
        ECOM[tid], _ = TenantApiKeyDAO.issue(tid, "ecom", label="shop")


def session_for(tenant, username, role):
    status, body = call("POST", "/api/users/create", KEYS[tenant],
                        {"username": username, "email": f"{username}@{tenant}.example.test", "role": role, "mfa": "none"})
    assert status == 201, body
    status, _ = call("POST", "/api/users/reset-password", CONSOLE, {
        "tenant_slug": tenant, "username": username, "reset_code": last_code(r"reset_code=([^&\s\"]+)"), "new_password": PASSWORD})
    assert status == 200
    status, body = call("POST", "/api/users/login", CONSOLE, {"tenant_slug": tenant, "username": username, "password": PASSWORD})
    assert status == 200, body
    return body["data"]["access_token"]


def set_feature(tenant, flag):
    with tenant_scope(TenantDAO.get(tenant)):
        record = TenantDAO.get_fresh(tenant)
        record.settings.features.sort_order = flag
        TenantDAO.save(record)


def make(tenant_key, **fields):
    status, body = call("POST", "/api/categories/create", tenant_key, {"name": "x", **fields})
    assert status == 201, body
    return body["data"]


def names(body):
    return [c["name"] for c in body["data"]]



# ------------------------------------------------------------------------------------------------ checks

from src.dao.sales.order_dao import OrderDAO  # noqa: E402
from src.models.sales.order import Order  # noqa: E402
from src.core.security.access_control import generate_access_token, hash_access_token  # noqa: E402

GEOCODED = []
GEO = {"result": (46.09, -64.78)}


async def fake_geocode(address):
    GEOCODED.append(address)
    if GEO["result"] is None:
        raise ValueError("Could not geocode address.")
    return GEO["result"]


delivery_logic.geocode_address = fake_geocode
ADDRESS = {"civic_number": "5", "street_name": "Elm St", "town": "Dieppe", "province": "NB", "postal_code": "E1A 1A1", "country": "Canada"}


def check_estimate():
    A, S = KEYS["a"], ECOM["a"]
    GEOCODED.clear()
    status, body = call("POST", "/api/delivery/estimate", A, {**ADDRESS, "latitude": 46.09, "longitude": -64.78})
    assert status == 200 and body["data"] == {"fee": body["data"]["fee"], "distance_km": 0.0, "in_range": True, "geocode_source": "payload"}, body
    assert body["data"]["fee"] == 6.0 and not GEOCODED, "payload coordinates: base price, no geocoding call"
    status, body = call("POST", "/api/delivery/estimate", S, ADDRESS)
    assert status == 200 and body["data"]["geocode_source"] == "nominatim" and len(GEOCODED) == 1, body
    GEO["result"] = (46.09 + 0.5, -64.78)            # about 55 km north
    status, body = call("POST", "/api/delivery/estimate", S, ADDRESS)
    assert status == 200 and body["data"]["in_range"] is False and body["data"]["fee"] is None and body["data"]["distance_km"] > 40, body
    GEO["result"] = (46.09 + 0.1, -64.78)             # about 11 km: base + km * per_km, rounded up to a quarter
    status, body = call("POST", "/api/delivery/estimate", S, ADDRESS)
    km = body["data"]["distance_km"]
    from src.config.tenant_settings import delivery_pricing
    with tenant_scope(TenantDAO.get("a")):
        pricing = delivery_pricing()
    assert body["data"]["fee"] == DeliveryLogic.fee_for(km, pricing) and body["data"]["fee"] % 0.25 == 0, body
    assert body["data"]["fee"] >= pricing["base_price"] + km * pricing["per_km_price"], "rounded up, never down"
    GEO["result"] = None
    status, body = call("POST", "/api/delivery/estimate", S, ADDRESS)
    assert status == 200 and body["data"]["geocode_source"] == "default" and body["data"]["distance_km"] is None and body["data"]["in_range"], body
    GEO["result"] = (46.09, -64.78)
    print("PASS estimate (payload, geocoded, outside the area, rounded up to a quarter, geocoding failure -> default fee)")


def check_estimate_validation():
    A = KEYS["a"]
    status, body = call("POST", "/api/delivery/estimate", A, {"town": "Dieppe"})
    assert status == 400 and body["error_code"] == "VALIDATION_FAILED", body
    assert {e["field"] for e in body["data"]["errors"]} >= {"civic_number", "street_name", "province", "postal_code", "country"}, body
    status, body = call("POST", "/api/delivery/estimate", A, {**ADDRESS, "oops": 1})
    assert status == 400 and any(e["field"] == "oops" for e in body["data"]["errors"]), body
    status, body = call("POST", "/api/delivery/estimate", A, {**ADDRESS, "latitude": 500, "longitude": 1})
    assert status == 400 and body["data"]["errors"][0]["field"] == "latitude", body
    status, body = call("POST", "/api/delivery/estimate", A, {**ADDRESS, "civic_number": "  "})
    assert status == 400, body
    status, body, _ = asyncio.run(_open("POST", "/api/delivery/estimate", A, raw="not json"))
    assert status == 400, body
    print("PASS estimate validation (every problem listed, unknown field, bad coordinates, blank, invalid JSON)")


def check_estimate_access_and_tenants():
    assert call("POST", "/api/delivery/estimate", ECOM["a"], ADDRESS)[0] == 200, "the storefront key reaches it"
    assert asyncio.run(_open("GET", "/api/delivery/estimate", KEYS["a"]))[0] == 405
    token = session_for("a", "viewer1", "VIEWER")
    assert staff("POST", "/api/delivery/estimate", token, ADDRESS)[0] == 403, "declared MANAGER: a VIEWER is refused"
    token = session_for("a", "manager1", "MANAGER")
    assert staff("POST", "/api/delivery/estimate", token, ADDRESS)[0] == 200
    # each tenant prices with its own settings
    with tenant_scope(TenantDAO.get("b")):
        record = TenantDAO.get_fresh("b")
        record.settings.delivery.base_price = 10
        TenantDAO.save(record)
    GEO["result"] = (46.09, -64.78)
    assert call("POST", "/api/delivery/estimate", KEYS["b"], ADDRESS)[1]["data"]["fee"] >= 10.0
    assert call("POST", "/api/delivery/estimate", KEYS["a"], ADDRESS)[1]["data"]["fee"] < 10.0
    print("PASS estimate access (storefront, roles, GET 405) and per-tenant pricing")


def make_order(tenant, status, method="Delivery", token=None):
    with tenant_scope(TenantDAO.get(tenant)):
        order = Order(client_id="c1", status=status, delivery_address=None, delivery_method=method, delivery_date="2027-01-15",
                      access_token_hash=hash_access_token(token) if token else None)
        OrderDAO.save(order)
        return order.order_id, order.order_number


def states(body):
    return [(s["status"], s["state"]) for s in body["data"]["steps"]]


def check_tracking():
    token = generate_access_token()
    oid, number = make_order("a", "In Transit", "Delivery", token)
    path = f"/api/tracking/{oid}"
    status, body = call("GET", path, ECOM["a"])
    assert status == 403, "the storefront key needs the order token"
    status, body = call("GET", path, KEYS["a"])
    assert status == 200 and body["data"]["status"] == "In Transit" and body["data"]["order_number"] == number, body
    assert states(body) == [("Placed", "done"), ("Confirmed", "done"), ("Payment Received", "done"), ("In Preparation", "done"),
                            ("Ready for delivery", "done"), ("In Transit", "current"), ("Delivered", "upcoming")], states(body)
    assert body["data"]["canceled"] is False and body["data"]["delivery_date"] == "2027-01-15"
    assert "access_token_hash" not in str(body) and "client_id" not in body["data"], "a narrow view"
    async def with_token(path_, key, tok):
        r = await app.test_client().get(path_, headers={"X-API-KEY": key, "X-Order-Token": tok})
        return r.status_code, await r.get_json()
    assert asyncio.run(with_token(path, ECOM["a"], token))[0] == 200, "the real order token"
    assert asyncio.run(with_token(path, ECOM["a"], "wrong"))[0] == 403
    legacy = f"/api/tracking/api/orders/{oid}/tracking"
    assert call("GET", legacy, KEYS["a"])[0] == 200, "deprecated URL still served"
    assert call("GET", "/api/tracking/orders_missing", KEYS["a"])[0] == 404
    assert call("GET", path, KEYS["b"])[0] == 404, "another tenant's order does not exist"
    print("PASS tracking (admin key, order token, narrow view, deprecated URL, 404, isolation)")


def check_flows():
    expectations = {
        ("Draft", "Pickup"): ["upcoming"] * 6,
        ("Placed", "Pickup"): ["current"] + ["upcoming"] * 5,
        ("Deposit Received", "Pickup"): ["done", "done", "current", "upcoming", "upcoming", "upcoming"],
        ("Ready for pick-up", "Pickup"): ["done"] * 4 + ["current", "upcoming"],
        ("Completed", "Pickup"): ["done"] * 6,
        ("Delivered", "Delivery"): ["done"] * 7,
    }
    for (status_name, method), want in expectations.items():
        oid, _ = make_order("a", status_name, method)
        status, body = call("GET", f"/api/tracking/{oid}", KEYS["a"])
        assert status == 200 and [s for _, s in states(body)] == want, (status_name, method, states(body))
    oid, _ = make_order("a", "Canceled", "Pickup")
    status, body = call("GET", f"/api/tracking/{oid}", KEYS["a"])
    assert body["data"]["canceled"] is True and body["data"]["steps"] == []
    print("PASS tracking timelines (pickup and delivery flows, deposit, draft, completed, canceled)")


def check_admin_dropped():
    for path in ("/api/admin/users/list", "/api/admin/override/x"):
        assert asyncio.run(_open("GET", path, KEYS["a"]))[0] == 404 and asyncio.run(_open("PATCH", path, KEYS["a"]))[0] in (404, 405), path
    assert "admin" not in RouteRegistry.manifest().unmounted
    manifest = RouteRegistry.manifest()
    assert manifest.blueprints["delivery_management"] == "/delivery" and manifest.blueprints["order_tracking"] == "/tracking"
    assert RouteRegistry.spec_for("POST", "/api/delivery/estimate").ecom
    assert RouteRegistry.spec_for("GET", "/api/tracking/<order_id>").operation == "tracking.get"
    print("PASS admin handler dropped, delivery and tracking mounted with declared specs")


if __name__ == "__main__":
    setup()
    for tid in ("a", "b"):
        pass
    check_admin_dropped()
    check_estimate()
    check_estimate_validation()
    check_estimate_access_and_tenants()
    check_tracking()
    check_flows()
    print("\nAll delivery and tracking checks passed.")
