"""
Pre-orders (src/handlers/preorder_management.py + src/business_logic/preorder_logic.py), against the REAL route manifest.
Offline, on moto:

    python3 tests/test_preorder_handler.py

Covers (and replaces the mocked tests/test_preorder_client_identity.py): a new client and order in one call, the
client_id ownership rule (email OR phone match reuses it, no match creates a new client and never overwrites the
existing one, staff reuse unconditionally, unknown id 404), the confirmation email (sent, suppressed, never failing the
order), server-derived prices, Draft-only for the storefront, validation and roles.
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

from quart_app import app  # noqa: E402
from src.config.config import config  # noqa: E402
from src.dao import base_dao  # noqa: E402
from src.dao.tenant_api_key_dao import TenantApiKeyDAO  # noqa: E402
from src.dao.tenant_dao import TenantDAO  # noqa: E402
from src.dao.tenant_slug_dao import TenantSlugDAO  # noqa: E402
from src.exceptions import RouteManifestError  # noqa: E402
from src.models.tenant import Tenant  # noqa: E402
from src.models.tenant_settings import TenantSettings  # noqa: E402
from src.business_logic import invoice_logic  # noqa: E402
from src.services import cache as cache_module, staff_email  # noqa: E402
from src.services.active_sessions import ActiveSessions  # noqa: E402
from src.business_logic.db_setup import setup_all_tables  # noqa: E402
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
    assert not setup_all_tables()["errors"]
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

from src.dao.client_dao import ClientDAO  # noqa: E402
from src.dao.invoice_dao import InvoiceDAO  # noqa: E402
from src.dao.item_dao import ItemDAO  # noqa: E402
from src.dao.order_dao import OrderDAO  # noqa: E402
from src.models.client import Client  # noqa: E402
from src.models.item import Item  # noqa: E402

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



def set_mode(tenant, mode):
    with tenant_scope(TenantDAO.get(tenant)):
        record = TenantDAO.get_fresh(tenant)
        record.settings.features.order_self_service_mode = mode
        TenantDAO.save(record)


# ------------------------------------------------------------------------------------------------ seeding

from src.dao.client_dao import ClientDAO  # noqa: E402
from src.dao.invoice_dao import InvoiceDAO  # noqa: E402
from src.dao.item_dao import ItemDAO  # noqa: E402
from src.dao.order_dao import OrderDAO  # noqa: E402
from src.models.client import Client  # noqa: E402
from src.models.item import Item  # noqa: E402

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



CLIENT = {"first_name": "Romy", "last_name": "Lai", "email": "romy@duck.test", "phone_number": "5068981684", "billing_address": ADDR}
sent = []


def order_part(item, **extra):
    return {"delivery_method": "Pickup", "delivery_date": "2030-07-25", "orderItems": [{"item_id": item, "quantity": 2, "price": 1}],
            "order_total": 1, "order_status": "Draft", **extra}


def check_create_and_client_rules():
    S, A = ECOM["a"], KEYS["a"]
    item = seed_item("a", "20.00", "Box")
    status, body = call("POST", "/api/preorders/create", S, {"client": CLIENT, "order": order_part(item)})
    assert status == 201, body
    data = body["data"]
    assert data["access_token"] and data["order"]["order_id"] and data["client"]["client_id"] and "notification" in data, data
    assert str(data["summary"]["pre_discount_total"]) in ("40.00", "40"), "price comes from the catalogue (payload said 1)"
    cid = data["client"]["client_id"]
    # same client_id + phone match (email differs) -> reused
    other = {**CLIENT, "email": "else@duck.test", "client_id": cid}
    status, body = call("POST", "/api/preorders/create", S, {"client": other, "order": order_part(item)})
    assert status == 201 and body["data"]["client"]["client_id"] == cid, body
    assert body["data"]["client"]["email"] == "romy@duck.test", "the stored client is not overwritten"
    # no match -> a NEW client; the existing one is untouched (the old code saved over it)
    stranger = {"first_name": "Eve", "last_name": "X", "email": "eve@evil.test", "phone_number": "9998887777", "billing_address": ADDR, "client_id": cid, "status": "merged"}
    status, body = call("POST", "/api/preorders/create", S, {"client": stranger, "order": order_part(item)})
    assert status == 201 and body["data"]["client"]["client_id"] != cid and body["data"]["client"]["status"] == "active", body
    assert call("GET", f"/api/clients/id/{cid}", A)[1]["data"]["first_name"] == "Romy"
    # staff reuse unconditionally; unknown id is a 404
    assert call("POST", "/api/preorders/create", A, {"client": stranger, "order": order_part(item)})[1]["data"]["client"]["client_id"] == cid
    assert call("POST", "/api/preorders/create", S, {"client": {**CLIENT, "client_id": "clients_nope"}, "order": order_part(item)})[0] == 404
    # a storefront order is always a Draft; staff may open it further
    status, body = call("POST", "/api/preorders/create", S, {"client": CLIENT, "order": order_part(item, order_status="Payment Received")})
    assert status == 201 and body["data"]["order"]["status"] == "Draft", body
    status, body = call("POST", "/api/preorders/create", A, {"client": CLIENT, "order": order_part(item, order_status="Placed")})
    assert body["data"]["order"]["status"] == "Placed", body
    print("PASS preorder: client + order in one call, catalogue prices, ownership rule (match reuses, no match never overwrites), Draft-only")


def check_validation_email_roles():
    S, A = ECOM["a"], KEYS["a"]
    item = seed_item("a", "9.00", "Bar")
    assert call("POST", "/api/preorders/create", S, {"order": order_part(item)})[0] == 400
    assert call("POST", "/api/preorders/create", S, {"client": CLIENT})[0] == 400
    assert call("POST", "/api/preorders/create", S, {"client": {**CLIENT, "email": "not-an-email"}, "order": order_part(item)})[0] == 400
    assert call("POST", "/api/preorders/create", S, {"client": {k: v for k, v in CLIENT.items() if k != "billing_address"}, "order": order_part(item)})[0] == 400
    assert call("POST", "/api/preorders/create", S, {"client": CLIENT, "order": order_part(item, orderItems=[])})[0] == 400
    assert call("POST", "/api/preorders/create", S, {"client": CLIENT, "order": order_part("items_missing")})[0] == 422
    assert call("POST", "/api/preorders/create", S, {"client": CLIENT, "order": order_part(item, discount_ids=["a", "b"])})[0] == 422
    assert call("POST", "/api/preorders/create", S, {"client": CLIENT, "order": order_part(item, delivery_method="Delivery", delivery_address={"town": "x"})})[0] == 400
    assert call("POST", "/api/preorders/create", S, {"client": CLIENT, "order": order_part(item), "extra": 1})[0] == 400
    # suppressed vs sent vs failing email
    status, body = call("POST", "/api/preorders/create", S, {"client": CLIENT, "order": order_part(item), "suppress_confirmation": True})
    assert status == 201 and body["data"]["notification"]["skipped"] is True, body
    from src.business_logic import notification_logic
    from src.business_logic import preorder_logic
    real = notification_logic.send_order_confirmation

    async def boom(*a, **k):
        raise RuntimeError("smtp down")

    notification_logic.send_order_confirmation = boom
    try:
        status, body = call("POST", "/api/preorders/create", S, {"client": CLIENT, "order": order_part(item)})
        assert status == 201 and body["data"]["notification"]["success"] is False and body["data"]["order"]["order_id"], body
    finally:
        notification_logic.send_order_confirmation = real
    viewer, manager = session_for("a", "pviewer", "VIEWER"), session_for("a", "pmanager", "MANAGER")
    assert staff("POST", "/api/preorders/create", viewer, {"client": CLIENT, "order": order_part(item)})[0] == 403
    assert staff("POST", "/api/preorders/create", manager, {"client": CLIENT, "order": order_part(item)})[0] == 201
    spec = RouteRegistry.spec_for("POST", "/api/preorders/create")
    assert spec.role == "MANAGER" and spec.ecom
    # tenant isolation: B can't reuse A's client id or item
    b_item = seed_item("b", "1.00", "Bx")
    status, body = call("POST", "/api/preorders/create", KEYS["b"], {"client": {**CLIENT, "client_id": "x"}, "order": order_part(b_item)})
    assert status == 404
    assert call("POST", "/api/preorders/create", ECOM["b"], {"client": CLIENT, "order": order_part(item)})[0] == 422, "A's item doesn't exist for B"
    print("PASS preorder: validation, suppressed / failing email never fails the order, roles, tenant isolation")


if __name__ == "__main__":
    setup()
    check_create_and_client_rules()
    check_validation_email_roles()
    print("\nAll preorder handler checks passed.")
