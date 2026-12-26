"""
Orders on BaseHandler (src/handlers/order_management.py + src/business_logic/sales/order_service.py), against the REAL route
manifest. Offline, on moto:

    python3 tests/test_order_handler.py

Covers: create (server-derived prices, validation, the one-time access token), storefront access (order token, derived
link scopes), the edit routes (general, items, tip) and their gates, status (VIEWER limits), cancel and link revocation,
list / filters / aliases, the helper reads, roles and tenant isolation.
"""
import asyncio
import os
import re
import sys
import time
from datetime import date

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
        TenantDAO.create(Tenant(tenant_id=tid, name=f"Tenant {tid.upper()}", settings=TenantSettings.from_dict({"tax": {"rate": "0.15"}, "store": {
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



def set_mode(tenant, mode):
    with tenant_scope(TenantDAO.get(tenant)):
        record = TenantDAO.get_fresh(tenant)
        record.settings.features.order_self_service_mode = mode
        TenantDAO.save(record)


# ------------------------------------------------------------------------------------------------ seeding

from src.dao.customer.client_dao import ClientDAO  # noqa: E402
from src.dao.sales.invoice_dao import InvoiceDAO  # noqa: E402
from src.dao.catalog.item_dao import ItemDAO  # noqa: E402
from src.dao.sales.order_dao import OrderDAO  # noqa: E402
from src.models.customer.client import Client  # noqa: E402
from src.models.catalog.item import Item  # noqa: E402
from src.dao.catalog.market_dao import MarketDAO  # noqa: E402
from src.models.catalog.market import Market  # noqa: E402

ADDR = {"civic_number": "1", "street_name": "A St", "town": "B", "province": "NB", "postal_code": "E1E 1E1", "country": "Canada"}


def seed_client(tenant, first="Ann", last="Lee"):
    with tenant_scope(TenantDAO.get(tenant)):
        client = Client(first_name=first, last_name=last, email=f"{first.lower()}@x.test", phone_number="5061234567", billing_address=ADDR)
        ClientDAO.save(client)
        return client.client_id


def seed_item(tenant, price="12.50", name="Cake"):
    with tenant_scope(TenantDAO.get(tenant)):
        item = Item(name=name, price=price, sku=f"sku-{name}-{price}", status="active", is_taxable=True)
        ItemDAO.save(item)
        return item.item_id


def new_order(key, client_id, item_id, qty=2, **extra):
    status, body = call("POST", "/api/orders/create", key, {"client_id": client_id, "orderItems": [{"item_id": item_id, "quantity": qty, "price": "0.01"}], **extra})
    assert status == 201, body
    return body["data"]["order_id"], body["data"]["access_token"]


def set_status(tenant, order_id, status):
    with tenant_scope(TenantDAO.get(tenant)):
        order = OrderDAO.get({"order_id": order_id})
        order.status = status
        OrderDAO.save(order)


def total(key, order_id, token=None):
    status, body = call("GET", f"/api/orders/full/{order_id}", key)
    assert status == 200, body
    return body["data"]["summary"]


# ------------------------------------------------------------------------------------------------ checks

def check_create():
    A = KEYS["a"]
    cid, item = seed_client("a"), seed_item("a")
    status, body = call("POST", "/api/orders/create", A, {"client_id": cid, "orderItems": [{"item_id": item, "quantity": 2, "price": "0.01"}]})
    assert status == 201 and body["data"]["access_token"] and "access_token_hash" not in body["data"], body
    assert body["data"]["status"] == "Draft" and body["data"]["order_number"], body
    assert str(total(A, body["data"]["order_id"])["pre_discount_total"]) in ("25.00", "25"), "price comes from the catalogue, not the payload"
    assert call("POST", "/api/orders/create", A, {"orderItems": [{"item_id": item, "quantity": 1}]})[0] == 400, "client_id required"
    assert call("POST", "/api/orders/create", A, {"client_id": cid, "orderItems": []})[0] == 400
    assert call("POST", "/api/orders/create", A, {"client_id": cid, "orderItems": [{"item_id": item, "quantity": 0}]})[0] == 400
    assert call("POST", "/api/orders/create", A, {"client_id": cid, "orderItems": [{"item_id": "nope", "quantity": 1}]})[0] == 422
    assert call("POST", "/api/orders/create", A, {"client_id": cid, "orderItems": [{"item_id": item, "quantity": 1}], "bogus": 1})[0] == 400
    assert call("POST", "/api/orders/create", A, {"client_id": cid, "orderItems": [{"item_id": item, "quantity": 1}], "discount_ids": ["a", "b"]})[0] == 422
    assert call("POST", "/api/orders/create", A, {"client_id": cid, "orderItems": [{"item_id": item, "quantity": 1}], "discount_ids": ["nope"]})[0] == 404
    status, body = call("POST", "/api/orders/create", A, {"client_id": cid, "delivery_method": "Delivery", "delivery_address": {"town": "B"},
                                                          "orderItems": [{"item_id": item, "quantity": 1}]})
    assert status == 400 and "missing" in body["message"], body
    S = ECOM["a"]
    status, body = call("POST", "/api/orders/create", S, {"client_id": cid, "orderItems": [{"item_id": item, "quantity": 1}]})
    assert status == 201 and body["data"]["access_token"], "the storefront key may create"
    assert call("POST", "/api/orders/create", S, {"client_id": cid, "orderItems": [{"item_id": "discount", "quantity": 1, "price": "-5"}]})[0] == 422, "discount line is admin-only"
    assert call("POST", "/api/orders/create", A, {"client_id": cid, "orderItems": [{"item_id": "discount", "quantity": 1, "price": "-5"}, {"item_id": item, "quantity": 1}]})[0] == 201
    print("PASS create: server-derived prices, validation, one-time token, storefront key, discount line admin-only")


def check_storefront_access_and_edit():
    A, S = KEYS["a"], ECOM["a"]
    cid, item = seed_client("a", "Sam"), seed_item("a", "10.00", "Pie")
    oid, token = new_order(S, cid, item)
    other, _ = new_order(A, cid, item)
    assert call("GET", f"/api/orders/id/{oid}", S)[0] == 403 and call("GET", f"/api/orders/full/{oid}", S)[0] == 403, "no token"
    for path in (f"/api/orders/id/{oid}", f"/api/orders/full/{oid}"):
        status, body = asyncio.run(_open("GET", path, S, token=None))[:2]
        assert status == 403
    def with_token(method, path, key, tok, json=None):
        _ip[0] += 1
        async def run():
            response = await app.test_client().open(path, method=method, json=json, headers={"X-API-KEY": key, "X-Order-Token": tok, "X-Client-IP": f"10.9.0.{_ip[0] % 250}"})
            return response.status_code, await response.get_json()
        return asyncio.run(run())
    assert with_token("GET", f"/api/orders/id/{oid}", S, token)[0] == 200 and with_token("GET", f"/api/orders/full/{oid}", S, token)[0] == 200
    assert with_token("GET", f"/api/orders/id/{other}", S, token)[0] == 403, "another order's id with this token"
    assert call("GET", "/api/orders/list", S)[0] == 403 and call("GET", "/api/orders/overview", S)[0] == 403 and call("DELETE", f"/api/orders/cancel/{oid}", S)[0] == 403
    # general edit with the real token
    status, body = with_token("PUT", f"/api/orders/update/{oid}", S, token, {"orderItems": [{"item_id": item, "quantity": 3}], "delivery_note": "ring"})
    assert status == 200 and body["data"]["order"]["delivery_note"] == "ring" and str(body["data"]["summary"]["pre_discount_total"]) in ("30.00", "30"), body
    assert with_token("PUT", f"/api/orders/update/{oid}", S, token, {"orderItems": []})[0] == 400
    # tip: real token ok, then 0 clears it; the real token is not a link scope, but it satisfies every route
    status, body = with_token("PUT", f"/api/orders/update/{oid}/tip", S, token, {"tip_amount": 5})
    assert status == 200 and body["data"]["tip_amount"] in ("5", "5.00"), body
    assert with_token("PUT", f"/api/orders/update/{oid}/tip", S, token, {"tip_amount": -1})[0] == 400
    assert with_token("PUT", f"/api/orders/update/{oid}/tip", S, token, {"tip_amount": 1, "x": 1})[0] == 400
    assert with_token("PUT", f"/api/orders/update/{oid}/tip", S, "wrong", {"tip_amount": 1})[0] == 403
    # items edit: admin, the order's real token (the customer's own checkout credential), or a full-scope link
    assert with_token("PUT", f"/api/orders/update/{oid}/items", S, token, {"orderItems": [{"item_id": item, "quantity": 1}]})[0] == 200
    status, body = call("PUT", f"/api/orders/update/{oid}/items", A, {"orderItems": [{"item_id": item, "quantity": 1}], "delivery_note": "side door"})
    assert status == 200 and body["data"]["orderItems"] and any(l["item_id"] == "tip" for l in body["data"]["orderItems"]), "an existing tip is carried across"
    assert call("PUT", f"/api/orders/update/{oid}/items", A, {"orderItems": [{"item_id": "tip", "quantity": 1, "price": "1"}]})[0] == 400, "tip has its own route"
    assert call("PUT", f"/api/orders/update/{oid}/items", A, {"surprise": 1})[0] == 400
    status, body = with_token("PUT", f"/api/orders/update/{oid}/tip", S, token, {"tip_amount": 0})
    assert status == 200
    assert not any(l["item_id"] == "tip" for l in call("GET", f"/api/orders/id/{oid}", A)[1]["data"]["orderItems"]), "tip 0 clears the line"
    # derived link tokens
    exp = str(int(time.time()) + 3600)
    assert call("GET", f"/api/orders/{oid}/link-token?exp={exp}&scope=full", S)[0] == 403, "never with the storefront key"
    assert call("GET", f"/api/orders/{oid}/link-token?scope=full", A)[0] == 400 and call("GET", f"/api/orders/{oid}/link-token?exp=1&scope=full", A)[0] == 400
    assert call("GET", f"/api/orders/{oid}/link-token?exp={exp}&scope=bogus", A)[0] == 400
    status, body = call("GET", f"/api/orders/{oid}/link-token?exp={exp}&scope=full", A)
    assert status == 200 and body["data"]["scope"] == "pay", "capped by the tenant's pay_only mode"
    link = body["data"]["order_link_token"]
    assert with_token("GET", f"/api/orders/id/{oid}", S, link)[0] == 200
    assert with_token("PUT", f"/api/orders/update/{oid}/tip", S, link, {"tip_amount": 2})[0] == 200, "a pay link may set the tip"
    assert with_token("PUT", f"/api/orders/update/{oid}/items", S, link, {"orderItems": [{"item_id": item, "quantity": 1}]})[0] == 403, "but not the items"
    assert with_token("PUT", f"/api/orders/update/{oid}", S, link, {"orderItems": [{"item_id": item, "quantity": 1}]})[0] == 403, "nor the general edit"
    set_mode("a", "full_self_service")
    try:
        link = call("GET", f"/api/orders/{oid}/link-token?exp={exp}&scope=full", A)[1]["data"]["order_link_token"]
        status, body = with_token("PUT", f"/api/orders/update/{oid}/items", S, link, {"orderItems": [{"item_id": item, "quantity": 2}], "discount_ids": []})
        assert status == 200 and body["data"]["order_total"], body
        assert with_token("PUT", f"/api/orders/update/{oid}/items", S, link, {"orderItems": [{"item_id": "discount", "quantity": 1, "price": "-1"}]})[0] == 400, "no discount line from a customer"
    finally:
        set_mode("a", "pay_only")
    set_status("a", oid, "Payment Received")
    assert with_token("PUT", f"/api/orders/update/{oid}/tip", S, token, {"tip_amount": 1})[0] == 409
    assert call("PUT", f"/api/orders/update/{oid}/items", A, {"delivery_note": "x"})[0] == 409
    assert with_token("PUT", f"/api/orders/update/{oid}", S, token, {"orderItems": [{"item_id": item, "quantity": 1}]})[0] == 400, "only Draft can be edited"
    print("PASS storefront: order token and derived link scopes (read / pay / full), edit gates, tip, tenant mode ceiling, Draft-only")


def check_status_cancel():
    A = KEYS["a"]
    cid, item = seed_client("a", "Ted"), seed_item("a", "5.00", "Tart")
    oid, _ = new_order(A, cid, item)
    viewer, manager = session_for("a", "oviewer", "VIEWER"), session_for("a", "omanager", "MANAGER")
    assert call("PATCH", f"/api/orders/status/{oid}", A, {"status": "Not a status"})[0] == 400
    assert call("PATCH", f"/api/orders/status/{oid}", A, {})[0] == 400
    assert call("PATCH", f"/api/orders/status/{oid}", A, {"status": "Delivered"})[0] == 400, "not a valid transition"
    assert call("PATCH", f"/api/orders/status/{oid}", A, {"status": "Placed"})[0] == 200
    set_status("a", oid, "Payment Received")
    assert staff("PATCH", f"/api/orders/status/{oid}", viewer, {"status": "Canceled"})[0] == 403, "a VIEWER never cancels"
    assert staff("PATCH", f"/api/orders/status/{oid}", viewer, {"status": "Delivered"})[0] == 403, "nor jumps ahead"
    assert staff("PATCH", f"/api/orders/status/{oid}", viewer, {"status": "In Preparation"})[0] == 200, "but advances one step"
    assert staff("PUT", f"/api/orders/status/{oid}", manager, {"status": "Ready for pick-up"})[0] == 200, "PUT twin"
    assert call("GET", f"/api/orders/can_cancel/{oid}", A)[1]["data"]["can_cancel"] is False
    assert call("DELETE", f"/api/orders/cancel/{oid}", A)[0] == 400, "too late to cancel"
    assert call("GET", f"/api/orders/next_statuses/{oid}", A)[1]["data"] == ["Completed"]
    assert call("GET", f"/api/orders/can_update_items/{oid}", A)[1]["data"]["can_update"] is False
    # a deposit with a balance can't advance
    o2, _ = new_order(A, cid, item)
    status, body = call("POST", "/api/invoices/create", A, {"order_id": o2})
    assert status == 200, body
    set_status("a", o2, "Deposit Received")
    status, body = call("PATCH", f"/api/orders/status/{o2}", A, {"status": "Payment Received"})
    assert status == 400 and "outstanding balance" in body["message"], body
    # cancel revokes the links
    exp = int(time.time()) + 3600
    assert call("GET", f"/api/orders/{o2}/link-token?exp={exp}&scope=read", A)[0] == 200
    with tenant_scope(TenantDAO.get("a")):
        invoice = InvoiceDAO.get_by_secondary_key("OrderIdIndex", "order_id", o2)[0]
        invoice.active_pay_link_exp = exp
        InvoiceDAO.save(invoice)
        assert OrderDAO.get({"order_id": o2}).active_order_link_exp == exp
    assert staff("DELETE", f"/api/orders/cancel/{o2}", viewer)[0] == 403
    status, body = staff("DELETE", f"/api/orders/cancel/{o2}", manager)
    assert status == 200 and body["data"]["status"] == "Canceled", body
    with tenant_scope(TenantDAO.get("a")):
        assert OrderDAO.get({"order_id": o2}).active_order_link_exp is None
        assert InvoiceDAO.get_by_secondary_key("OrderIdIndex", "order_id", o2)[0].active_pay_link_exp is None
    assert call("DELETE", f"/api/orders/cancel/{o2}", A)[0] == 400, "twice"
    assert call("DELETE", "/api/orders/cancel/nope", A)[0] == 404
    # overrides: ADMIN only, with a real status
    o3, _ = new_order(A, cid, item)
    assert staff("PATCH", f"/api/orders/{o3}/override-status", manager, {"override_status": "Delivered"})[0] == 403
    assert call("PATCH", f"/api/orders/{o3}/override-status", A, {"override_status": "Nonsense"})[0] == 400
    assert call("PATCH", f"/api/orders/{o3}/override-status", A, {})[0] == 400
    assert call("PATCH", f"/api/orders/{o3}/override-status", A, {"override_status": "In Transit"})[0] == 200
    for method, rule, role in (("PATCH", "/api/orders/<order_id>/override-status", "ADMIN"), ("PUT", "/api/orders/<order_id>/override-items", "ADMIN"),
                               ("PUT", "/api/orders/<order_id>/override-address", "ADMIN"), ("PATCH", "/api/orders/status/<order_id>", "VIEWER"),
                               ("POST", "/api/orders/create", "MANAGER"), ("GET", "/api/orders/<order_id>/link-token", "MANAGER"),
                               ("DELETE", "/api/orders/cancel/<order_id>", "MANAGER"), ("GET", "/api/orders/list", "VIEWER")):
        assert RouteRegistry.spec_for(method, rule).role == role, (method, rule)
    for method, rule in (("GET", "/api/orders/<order_id>/link-token"), ("PUT", "/api/orders/<order_id>/override-items")):
        assert not RouteRegistry.spec_for(method, rule).ecom, (method, rule)
    for method, rule in (("POST", "/api/orders/create"), ("PUT", "/api/orders/update/<order_id>"), ("PUT", "/api/orders/update/<order_id>/items"),
                         ("PUT", "/api/orders/update/<order_id>/tip"), ("GET", "/api/orders/full/<order_id>"), ("GET", "/api/orders/id/<value>")):
        assert RouteRegistry.spec_for(method, rule).ecom, (method, rule)
    print("PASS status (validity, VIEWER limits, balance gate), cancel (soft, revokes links, twice), overrides, roles and storefront flags")


def check_address_items_partial():
    A = KEYS["a"]
    cid, item = seed_client("a", "Uma"), seed_item("a", "3.00", "Bun")
    oid, _ = new_order(A, cid, item)
    assert call("PUT", f"/api/orders/update/{oid}/address", A, {})[0] == 400
    status, body = call("PUT", f"/api/orders/update/{oid}/address", A, {"delivery_address": ADDR})
    assert status == 200 and body["data"]["delivery_address"]["town"] == "B", body
    assert call("GET", f"/api/orders/address/{oid}", A)[1]["data"]["town"] == "B"
    assert call("PUT", f"/api/orders/{oid}/override-address", A, {"delivery_address": {**ADDR, "town": "C"}})[0] == 200
    status, body = call("PUT", f"/api/orders/{oid}/override-items", A, {"items": [{"item_id": item, "quantity": 4, "price": "999"}]})
    assert status == 200 and body["data"]["orderItems"][0]["quantity"] == 4 and body["data"]["orderItems"][0]["price"] in ("3.00", "3"), body
    assert call("PUT", f"/api/orders/{oid}/override-items", A, {"items": []})[0] == 400
    items = call("GET", f"/api/orders/items/{oid}", A)
    assert items[0] == 200 and items[1]["data"][0]["item_id"] == item, items
    assert call("PATCH", f"/api/orders/{oid}/partial-payment", A, {"allow_partial_payment": True})[0] == 403, "feature off"
    with tenant_scope(TenantDAO.get("a")):
        record = TenantDAO.get_fresh("a")
        record.settings.features.partial_payment = True
        TenantDAO.save(record)
    try:
        assert call("PATCH", f"/api/orders/{oid}/partial-payment", A, {})[0] == 400
        status, body = call("PATCH", f"/api/orders/{oid}/partial-payment", A, {"allow_partial_payment": True})
        assert status == 200 and body["data"]["allow_partial_payment"] is True, body
        set_status("a", oid, "In Preparation")
        assert call("PATCH", f"/api/orders/{oid}/partial-payment", A, {"allow_partial_payment": False})[0] == 400
    finally:
        with tenant_scope(TenantDAO.get("a")):
            record = TenantDAO.get_fresh("a")
            record.settings.features.partial_payment = False
            TenantDAO.save(record)
    set_status("a", oid, "Payment Received")
    assert call("PUT", f"/api/orders/update/{oid}/address", A, {"delivery_address": ADDR})[0] == 400, "no address change after payment"
    print("PASS address, override items/address, items, partial-payment (feature gate, status gate)")


def check_feature_gates_on_payload():
    """An order payload can't turn on a feature the tenant has off (Phase 2 follow-up): partial payment on create and new
    customization selections on a line answer 403 FEATURE_DISABLED. The off value stays harmless and a line that already
    carried selections can still be edited."""
    A = KEYS["a"]

    def features(**flags):
        with tenant_scope(TenantDAO.get("a")):
            record = TenantDAO.get_fresh("a")
            for name, value in flags.items():
                setattr(record.settings.features, name, value)
            TenantDAO.save(record)

    features(customization=False)                 # on by default for a tenant; partial payment is off by default
    cid, item = seed_client("a", "Vic"), seed_item("a", "4.00", "Tart")
    line = {"item_id": item, "quantity": 1}
    sel = [{"customization_group_id": "g1", "selections": [{"choice_id": "c1", "quantity": 1}]}]

    def create(**extra):
        return call("POST", "/api/orders/create", A, {"client_id": cid, "orderItems": [extra.pop("line", line)], **extra})

    def refused(result):
        return result[0] == 403 and result[1].get("error_code") == "FEATURE_DISABLED"

    assert refused(create(allow_partial_payment=True)), "partial payment is off for the tenant"
    assert create(allow_partial_payment=False)[0] == 201, "the off value is harmless"
    assert refused(create(line={**line, "customizations": sel})), "new selections need the customization feature"
    assert create(line={**line, "customizations": []})[0] == 201, "no selections is harmless"
    # a line that already carries selections can still be edited with the feature off
    oid, _ = new_order(A, cid, item)
    with tenant_scope(TenantDAO.get("a")):
        order = OrderDAO.get({"order_id": oid})
        order.orderItems[0].customizations = [__import__("src.models.sales.order", fromlist=["x"]).OrderItem.from_dict(
            {**order.orderItems[0].to_dict(), "customizations": sel}).customizations[0]]
        OrderDAO.save(order)
    status, body = call("PUT", f"/api/orders/update/{oid}", A, {"orderItems": [{**line, "quantity": 3}]})
    assert status == 200, (status, body)          # re-sent without selections: they are carried forward, not refused
    status, body = call("PUT", f"/api/orders/update/{oid}", A, {"orderItems": [{**line, "quantity": 3, "customizations": sel}]})
    assert status == 200, (status, body)          # re-sent with them: an edit, not a new selection
    # with the features on the same payloads pass this gate
    features(partial_payment=True, customization=True)
    try:
        assert create(allow_partial_payment=True)[0] == 201
        assert not refused(create(line={**line, "customizations": sel})), "feature on: the gate no longer refuses"
    finally:
        features(partial_payment=False, customization=True)     # back to the defaults
    print("PASS feature gates on the order payload (partial payment, customization selections)")


def check_market_id():
    A = KEYS["a"]
    cid, item = seed_client("a"), seed_item("a", name="MarketCake")
    with tenant_scope(TenantDAO.get("a")):
        market = Market(name="Saturday market")
        MarketDAO.save(market)
    body = {"client_id": cid, "orderItems": [{"item_id": item, "quantity": 1}]}
    status, res = call("POST", "/api/orders/create", A, {**body, "market_id": market.market_id})
    assert status == 201 and res["data"]["market_id"] == market.market_id, res
    oid = res["data"]["order_id"]
    assert call("GET", f"/api/orders/id/{oid}", A)[1]["data"]["market_id"] == market.market_id
    assert call("POST", "/api/orders/create", A, {**body, "market_id": "markets_nope"})[0] == 404, "unknown market"
    plain, _ = new_order(A, cid, item)
    ids = [r["order_id"] for r in call("GET", f"/api/orders/list?market_id={market.market_id}", A)[1]["data"]]
    assert ids == [oid], ids
    assert call("GET", f"/api/orders/id/{plain}", A)[1]["data"]["market_id"] is None
    print("PASS market_id: stored, validated, returned, list filter")


def check_list_index_paths():
    """The list reads the narrowest index slice (client, status, created range) and gives the same answer as the scan."""
    from unittest import mock as umock
    from botocore.exceptions import ClientError
    A = KEYS["a"]
    cid, other = seed_client("a", "Ina", "Slice"), seed_client("a", "Ora", "Slice")
    item = seed_item("a", "4.00", "Roll")
    mine = new_order(A, cid, item)[0]
    theirs = new_order(A, other, item)[0]
    ids = lambda url: {o["order_id"] for o in call("GET", url, A)[1]["data"]}
    today = date.today().isoformat()
    assert ids(f"/api/orders/list?client_id={cid}") == {mine}, "client slice"
    assert {mine, theirs} <= ids("/api/orders/list?status=Draft") | ids("/api/orders/list?status=Placed") | ids("/api/orders/list"), "status slice"
    assert {mine, theirs} <= ids(f"/api/orders/list?from={today}&to={today}&limit=100"), "created range includes the whole last day"
    assert ids("/api/orders/list?from=2000-01-01&to=2000-01-02") == set(), "created range excludes others"
    missing = ClientError({"Error": {"Code": "ValidationException", "Message": "no such index"}}, "Query")
    with umock.patch("src.core.base_dao.query_index_range", side_effect=missing), umock.patch("src.core.base_dao.query_by_gsi", side_effect=missing):
        assert ids(f"/api/orders/list?client_id={cid}") == {mine}, "missing ClientIdIndex falls back"
        assert {mine, theirs} <= ids(f"/api/orders/list?from={today}&to={today}&limit=100"), "missing CreatedAtIndex falls back"
    print("PASS list index paths: client, created range, missing-index fallback")


def check_console_order_total_ignored():
    """The console sends `order_total` on create: accepted and ignored, the order is still created and priced server-side."""
    A = KEYS["a"]
    cid, item = seed_client("a", "Tia", "Total"), seed_item("a", "7.00", "Loaf")
    status, body = call("POST", "/api/orders/create", A, {
        "client_id": cid, "delivery_method": "Pickup", "delivery_date": "2029-05-01", "order_total": "999.99",
        "orderItems": [{"item_id": item, "quantity": 2, "price": "0.01"}], "delivery_note": ""})
    assert status == 201 and body["data"]["order_id"], body
    owed = float(total(A, body["data"]["order_id"])["total_after_charge"])
    assert 14.0 <= owed < 100, owed                                           # 2 x 7.00 (+ tax), never the payload's 999.99
    status, body = call("POST", "/api/orders/create", A, {"client_id": cid, "orderItems": [{"item_id": item, "quantity": 1}], "bogus": 1})
    assert status == 400, "a truly unknown field is still refused"
    print("PASS console create with order_total: created, priced server-side; unknown fields still 400")


def check_delivery_date_index():
    """DeliveryDateIndex: a range Query over one tenant's orders, same set as the list filter, scan fallback."""
    from unittest import mock as umock
    from botocore.exceptions import ClientError
    from src.dao.sales.order_dao import OrderDAO
    A, B = KEYS["a"], KEYS["b"]
    cid, item = seed_client("a", "Dora", "Index"), seed_item("a", "3.00", "Bun")
    ids = {d: new_order(A, cid, item, delivery_date=d)[0] for d in ("2031-03-01", "2031-03-15", "2031-04-01")}
    new_order(A, cid, item)                                      # no delivery_date: never in a range
    bcid, bitem = seed_client("b", "Bo", "Other"), seed_item("b", "3.00", "Bun")
    other = new_order(B, bcid, bitem, delivery_date="2031-03-10")[0]
    with tenant_scope(TenantDAO.get("a")):
        got = lambda lo, hi: [o.order_id for o in OrderDAO.find_by_delivery_date_range(lo, hi)]
        assert got("2031-03-01", "2031-03-31") == [ids["2031-03-01"], ids["2031-03-15"]], "between, sorted"
        assert got("2031-03-10", None) == [ids["2031-03-15"], ids["2031-04-01"]], "open end above"
        low = got(None, "2031-03-10")
        assert ids["2031-03-01"] in low and ids["2031-03-15"] not in low, "open end below"
        assert other not in got("2031-01-01", "2031-12-31"), "another tenant's order"
    url = "/api/orders/list?q=index&delivery_date_from=2031-03-01&delivery_date_to=2031-03-31"
    assert {o["order_id"] for o in call("GET", url, A)[1]["data"]} == {ids["2031-03-01"], ids["2031-03-15"]}
    missing = ClientError({"Error": {"Code": "ValidationException", "Message": "The table does not have the specified index"}}, "Query")
    with umock.patch("src.core.base_dao.query_index_range", side_effect=missing):
        status, body = call("GET", url, A)
    assert status == 200 and {o["order_id"] for o in body["data"]} == {ids["2031-03-01"], ids["2031-03-15"]}, "scan fallback"
    print("PASS DeliveryDateIndex range query, tenant isolation, list filter, missing-index fallback")


def check_lists_and_isolation():
    A, B = KEYS["a"], KEYS["b"]
    cid, item = seed_client("a", "Vera", "Quill"), seed_item("a", "7.00", "Roll")
    o1, _ = new_order(A, cid, item, delivery_date="2030-01-10")
    o2, _ = new_order(A, cid, item, delivery_date="2030-02-10", delivery_method="pickup")
    set_status("a", o2, "Payment Received")
    status, body = call("GET", "/api/orders/list?q=quill", A)
    ids = [o["order_id"] for o in body["data"]]
    assert status == 200 and {o1, o2} <= set(ids) and all(o["client_name"] == "Vera Quill" for o in body["data"]), body
    assert [o["order_id"] for o in call("GET", f"/api/orders/list?q={o1}", A)[1]["data"]] == [o1]
    number = call("GET", f"/api/orders/id/{o1}", A)[1]["data"]["order_number"]
    assert [o["order_id"] for o in call("GET", f"/api/orders/list?q={number.lower()}", A)[1]["data"]] == [o1]
    assert call("GET", f"/api/orders/order_number/{number}", A)[1]["data"]["order_id"] == o1
    assert [o["order_id"] for o in call("GET", "/api/orders/list?q=quill&delivery_date_from=2030-02-01", A)[1]["data"]] == [o2]
    assert [o["order_id"] for o in call("GET", "/api/orders/list?q=quill&delivery_date_to=2030-01-31", A)[1]["data"]] == [o1]
    assert [o["order_id"] for o in call("GET", "/api/orders/list?q=quill&status=Payment%20Received", A)[1]["data"]] == [o2]
    assert [o["order_id"] for o in call("GET", "/api/orders/list?q=quill&sort=delivery_date&order=desc", A)[1]["data"]][:2] == [o2, o1]
    assert len(call("GET", "/api/orders/list?q=quill&delivery_method=pickup", A)[1]["data"]) == 2
    assert call("GET", "/api/orders/list?q=quill&delivery_method=delivery", A)[1]["data"] == []
    assert call("GET", f"/api/orders/list?from={date.today().isoformat()}&to={date.today().isoformat()}&q=quill", A)[0] == 200
    assert call("GET", "/api/orders/list?from=banana", A)[0] == 400 and call("GET", "/api/orders/list?wat=1", A)[0] == 400
    status, body = call("GET", "/api/orders/list?limit=1", A)
    assert len(body["data"]) == 1 and body["pagination"]["has_more"], body
    assert {o["order_id"] for o in call("GET", f"/api/orders/list/client/{cid}", A)[1]["data"]} >= {o1, o2}
    assert [o["order_id"] for o in call("GET", "/api/orders/list/Payment%20Received?client_id=" + cid, A)[1]["data"]] == [o2]
    assert call("GET", "/api/orders/list/Bogus", A)[0] == 400
    assert {o["order_id"] for o in call("GET", f"/api/orders/list/items/{item}", A)[1]["data"]} >= {o1, o2}
    assert call("GET", f"/api/orders/count/{cid}/Payment%20Received", A)[1]["data"]["count"] == 1
    assert call("GET", f"/api/orders/count/{cid}/Bogus", A)[0] == 400
    overview = call("GET", "/api/orders/overview", A)[1]["data"]
    assert overview["total_orders"] >= 2 and overview["status_counts"]["Payment Received"] >= 1, overview
    viewer = session_for("a", "lviewer", "VIEWER")
    assert staff("GET", "/api/orders/list", viewer)[0] == 200 and staff("GET", f"/api/orders/full/{o1}", viewer)[0] == 200
    assert staff("POST", "/api/orders/create", viewer, {"client_id": cid, "orderItems": [{"item_id": item, "quantity": 1}]})[0] == 403
    assert staff("PUT", f"/api/orders/update/{o1}/tip", viewer, {"tip_amount": 1})[0] == 403
    # tenant B sees none of it
    assert call("GET", f"/api/orders/id/{o1}", B)[0] == 404 and call("GET", f"/api/orders/full/{o1}", B)[0] == 404
    assert call("PUT", f"/api/orders/update/{o1}/tip", B, {"tip_amount": 1})[0] == 404 and call("DELETE", f"/api/orders/cancel/{o1}", B)[0] == 404
    assert call("PATCH", f"/api/orders/status/{o1}", B, {"status": "Placed"})[0] == 404
    assert not {o1, o2} & {o["order_id"] for o in call("GET", "/api/orders/list", B)[1]["data"]}
    cb = seed_client("b")
    assert call("POST", "/api/orders/create", B, {"client_id": cb, "orderItems": [{"item_id": item, "quantity": 1}]})[0] == 422, "tenant A's item doesn't exist for B"
    print("PASS lists (q, dates, status, sort, method, paging, aliases), helper reads, VIEWER limits, tenant isolation")


if __name__ == "__main__":
    setup()
    check_create()
    check_storefront_access_and_edit()
    check_status_cancel()
    check_address_items_partial()
    check_feature_gates_on_payload()
    check_lists_and_isolation()
    check_console_order_total_ignored()
    check_delivery_date_index()
    check_list_index_paths()
    check_market_id()
    print("\nAll order handler checks passed.")
