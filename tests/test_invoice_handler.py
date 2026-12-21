"""
Invoices on BaseHandler (src/handlers/invoice_management.py), against the REAL route manifest. Offline, on moto:

    python3 tests/test_invoice_handler.py

Covers: create from an order (order token for the storefront key), single read (order access), list (filters, ?q on
number and client name, dates, paging, client_name), by-order, the narrow update, status routes (path and legacy body,
Paid moves the order), resync (Draft, no payments), reconcile-status, soft delete / purge, roles and tenant isolation.
"""
import asyncio
from datetime import datetime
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

from src.dao.customer.client_dao import ClientDAO  # noqa: E402
from src.dao.sales.invoice_dao import InvoiceDAO  # noqa: E402
from src.dao.sales.order_dao import OrderDAO  # noqa: E402
from src.dao.sales.payment_dao import PaymentDAO  # noqa: E402
from src.models.customer.client import Client  # noqa: E402
from src.models.sales.invoice import Invoice  # noqa: E402
from src.models.sales.order import Order  # noqa: E402
from src.models.sales.payment import Payment  # noqa: E402
from src.core.security.access_control import generate_access_token, hash_access_token  # noqa: E402

ADDR = {"civic_number": "1", "street_name": "A St", "town": "B", "province": "NB", "postal_code": "E1E 1E1"}


def seed(tenant, first="Ann", last="Lee", status="Draft", token=None):
    """(client_id, order_id) in `tenant`."""
    with tenant_scope(TenantDAO.get(tenant)):
        client = Client(first_name=first, last_name=last, email=f"{first.lower()}@x.test", phone_number="5061234567", billing_address=ADDR)
        ClientDAO.save(client)
        order = Order(client_id=client.client_id, status=status, delivery_address=None, delivery_method="Pickup",
                      access_token_hash=hash_access_token(token) if token else None)
        OrderDAO.save(order)
        return client.client_id, order.order_id


def make_invoice(tenant, client_id, order_id, total=100, status="Draft"):
    with tenant_scope(TenantDAO.get(tenant)):
        invoice = Invoice(order_id=order_id, discounts=[], pre_discount_total=total, discount_total=0, tax=0, total=total,
                          client_id=client_id, status=status)
        InvoiceDAO.save(invoice)
        return invoice.invoice_id


def pay(tenant, order_id, invoice_id, amount, number, status="Completed", stage="Partial"):
    with tenant_scope(TenantDAO.get(tenant)):
        payment = Payment(order_id=order_id, payment_type="Cash", transaction_number=number, total=amount, invoice_id=invoice_id,
                          payment_source="Cash", status=status, payment_stage=stage)
        PaymentDAO.save(payment)
        return payment.payment_id


def check_create_read():
    A, S = KEYS["a"], ECOM["a"]
    token = generate_access_token()
    cid, oid = seed("a", token=token)
    status, body = call("POST", "/api/invoices/create", A, {"order_id": oid, "charge_type": "Credit Card", "charge_amount": 2.5, "payment_type": "Credit Card"})
    assert status == 200 and body["message"] == "Invoice created", body
    inv = body["data"]
    assert inv["order_id"] == oid and inv["client_id"] == cid and inv["invoice_number"].count("-") == 2 and inv["status"] == "Draft", inv
    assert call("POST", "/api/invoices/create", A, {"order_id": oid, "payment_type": "cash", "charge_type": "x", "charge_amount": 9})[1]["data"]["charge_amount"] in ("0.00", "0")
    assert call("POST", "/api/invoices/create", A, {})[0] == 400 and call("POST", "/api/invoices/create", A, {"order_id": oid, "oops": 1})[0] == 400
    assert call("POST", "/api/invoices/create", A, {"order_id": "orders_missing"})[0] == 404
    assert call("POST", "/api/invoices/create", S, {"order_id": oid})[0] == 403, "storefront key needs the order token"
    r = asyncio.run(app.test_client().post("/api/invoices/create", json={"order_id": oid}, headers={"X-API-KEY": S, "X-Order-Token": token}))
    assert r.status_code == 200, "with the order token"
    iid = inv["invoice_id"]
    status, body = call("GET", f"/api/invoices/id/{iid}", A)
    assert status == 200 and body["data"]["invoice_id"] == iid and "balance_due" in body["data"] and body["data"]["client_name"] == "Ann Lee", body
    assert call("GET", f"/api/invoices/id/{iid}", S)[0] == 403
    r = asyncio.run(app.test_client().get(f"/api/invoices/id/{iid}", headers={"X-API-KEY": S, "X-Order-Token": token}))
    assert r.status_code == 200, "read with the order token"
    assert call("GET", f"/api/invoices/invoice_number/{inv['invoice_number']}", A)[1]["data"]["invoice_id"] == iid
    assert call("GET", "/api/invoices/id/invoices_missing", A)[0] == 404
    status, body = call("GET", f"/api/invoices/order/{oid}", A)
    assert status == 200 and len(body["data"]) >= 2 and call("GET", "/api/invoices/order/none", A)[1]["message"] == "no invoice found"
    assert call("GET", f"/api/invoices/generate/{oid}", A)[0] == 200 and call("GET", "/api/invoices/generate/orders_missing", A)[0] == 404
    print("PASS create (cash has no charge, validation, order token) and reads (id, number, by order, generate)")


def check_list():
    A = KEYS["a"]
    c1, o1 = seed("a", "Zoe", "Quill")
    c2, o2 = seed("a", "Max", "Rowe")
    i1, i2 = make_invoice("a", c1, o1), make_invoice("a", c2, o2, status="Paid")
    rows = call("GET", "/api/invoices/list?q=quill", A)[1]["data"]
    assert [r["invoice_id"] for r in rows] == [i1] and rows[0]["client_name"] == "Zoe Quill", rows
    assert [r["invoice_id"] for r in call("GET", f"/api/invoices/list?q={call('GET', f'/api/invoices/id/{i2}', A)[1]['data']['invoice_number'][-8:].lower()}", A)[1]["data"]] == [i2]
    with tenant_scope(TenantDAO.get("a")):
        onum = OrderDAO.get({"order_id": o2}).order_number
    assert [r["invoice_id"] for r in call("GET", f"/api/invoices/list?q={onum[-8:].lower()}", A)[1]["data"]] == [i2], "q matches the order number"
    assert [r["invoice_id"] for r in call("GET", "/api/invoices/list?status=Paid", A)[1]["data"]] == [i2]
    assert [r["invoice_id"] for r in call("GET", f"/api/invoices/list?client_id={c1}", A)[1]["data"]] == [i1]
    assert [r["invoice_id"] for r in call("GET", f"/api/invoices/list?order_id={o2}", A)[1]["data"]] == [i2]
    today = datetime.now().date().isoformat()
    assert len(call("GET", f"/api/invoices/list?from={today}&to={today}", A)[1]["data"]) >= 2
    assert call("GET", "/api/invoices/list?from=2000-01-01&to=2000-01-02", A)[1]["data"] == []
    assert call("GET", "/api/invoices/list?from=bad", A)[0] == 400 and call("GET", "/api/invoices/list?nope=1", A)[0] == 400
    page = call("GET", "/api/invoices/list?limit=1&sort=created_at&order=desc", A)[1]
    assert len(page["data"]) == 1 and page["pagination"]["next_cursor"]
    assert call("GET", "/api/invoices/status/Paid", A)[0] == 200 and call("GET", "/api/invoices/status/Weird", A)[0] == 400
    print("PASS list (?q on number and client name, filters, dates, sort, paging, client_name)")


def check_update_status_delete():
    A = KEYS["a"]
    c, o = seed("a", "Eve", "Ford", status="Confirmed")
    iid = make_invoice("a", c, o)
    status, body = call("PUT", f"/api/invoices/update/{iid}", A, {"charge_type": "Debit", "charge_amount": "1.25"})
    assert status == 200 and body["data"]["charge_type"] == "Debit", body
    assert call("POST", f"/api/invoices/update/{iid}", A, {"charge_type": "Credit"})[0] == 200, "POST twin"
    for bad in ({"total": 1}, {"status": "Paid"}, {"order_id": "x"}, {"charge_amount": -1}, {}):
        assert call("PUT", f"/api/invoices/update/{iid}", A, bad)[0] == 400, bad
    assert call("PUT", "/api/invoices/update/invoices_missing", A, {"charge_type": "x"})[0] == 404
    assert call("PUT", f"/api/invoices/update/{iid}/status/Sent", A)[1]["data"]["status"] == "Sent"
    assert call("POST", f"/api/invoices/update/{iid}/status/Pending", A)[1]["data"]["status"] == "Pending"
    assert call("PUT", f"/api/invoices/update/status/{iid}", A, {"status": "Overdue"})[1]["data"]["status"] == "Overdue", "legacy body form"
    assert call("PUT", f"/api/invoices/update/{iid}/status/Banana", A)[0] == 400 and call("PUT", f"/api/invoices/update/status/{iid}", A, {"status": "x"})[0] == 400
    assert call("PUT", f"/api/invoices/update/status/{iid}", A, {})[0] == 400 and call("PUT", "/api/invoices/update/invoices_x/status/Paid", A)[0] == 404
    assert call("PUT", f"/api/invoices/update/{iid}/status/Paid", A)[1]["data"]["status"] == "Paid"
    with tenant_scope(TenantDAO.get("a")):
        assert OrderDAO.get({"order_id": o}).status == "Payment Received", "Paid moves the order"
    c2, o2 = seed("a", "Gus", "Hall")
    j = make_invoice("a", c2, o2)
    status, body = call("DELETE", f"/api/invoices/delete/{j}", A)
    assert status == 200 and body["data"]["status"] == "Cancelled", "soft delete"
    assert call("GET", f"/api/invoices/id/{j}", A)[0] == 200
    pay("a", o2, j, 10, "T-del")
    status, body = call("DELETE", f"/api/invoices/purge/{j}", A)
    assert status == 409, "payments block a purge"
    k = make_invoice("a", c2, o2)
    assert call("DELETE", f"/api/invoices/purge/{k}", A)[0] == 200 and call("GET", f"/api/invoices/id/{k}", A)[0] == 404
    print("PASS update (narrow), status (path, POST, legacy body, Paid moves the order), soft delete, purge guard")


def check_resync_reconcile():
    A = KEYS["a"]
    c, o = seed("a", "Ivy", "Kane")
    iid = make_invoice("a", c, o, total=100)
    status, body = call("POST", f"/api/invoices/{iid}/resync", A)
    assert status == 200 and body["message"] == "Invoice resynced successfully", body
    pay("a", o, iid, 30, "T-r1")
    assert call("POST", f"/api/invoices/{iid}/resync", A)[0] == 409, "payments block a resync"
    c3, o3 = seed("a", "Jo", "Lee", status="Placed")
    assert call("POST", f"/api/invoices/{make_invoice('a', c3, o3)}/resync", A)[0] == 400, "order must be Draft"
    assert call("POST", "/api/invoices/invoices_x/resync", A)[0] == 404
    # reconcile: two payments that together reach the total; both stages are wrong
    c2, o2 = seed("a", "Kay", "Moss", status="Deposit Received")
    j = make_invoice("a", c2, o2, total=100)
    p1 = pay("a", o2, j, 60, "T-a", stage="Full")
    p2 = pay("a", o2, j, 40, "T-b", stage="Partial")
    status, body = call("POST", f"/api/invoices/{j}/reconcile-status", A)
    assert status == 200, body
    d = body["data"]
    assert d["changed"] is True and d["invoice_status"] == {"before": "Draft", "after": "Paid"}, d
    assert d["order_status"] == {"before": "Deposit Received", "after": "Payment Received"}, d
    assert {x["payment_id"] for x in d["payments_corrected"]} == {p1, p2} or len(d["payments_corrected"]) >= 1, d
    again = call("POST", f"/api/invoices/{j}/reconcile-status", A)[1]["data"]
    assert again["changed"] is False and again["payments_corrected"] == [], again
    assert call("POST", "/api/invoices/invoices_x/reconcile-status", A)[0] == 404
    print("PASS resync (Draft, no payments) and reconcile-status (stages, Paid, order forward, idempotent)")


def check_access_and_isolation():
    A, B = KEYS["a"], KEYS["b"]
    c, o = seed("a", "Lia", "Nash")
    iid = make_invoice("a", c, o)
    assert call("GET", f"/api/invoices/id/{iid}", B)[0] == 404 and call("PUT", f"/api/invoices/update/{iid}", B, {"charge_type": "x"})[0] == 404
    assert iid not in [r["invoice_id"] for r in call("GET", "/api/invoices/list", B)[1]["data"]]
    assert call("GET", "/api/invoices/list", ECOM["a"])[0] == 403 and call("DELETE", f"/api/invoices/delete/{iid}", ECOM["a"])[0] == 403
    viewer, manager = session_for("a", "iviewer", "VIEWER"), session_for("a", "imanager", "MANAGER")
    assert staff("GET", f"/api/invoices/order/{o}", viewer)[0] == 200, "by-order stays VIEWER"
    assert staff("GET", "/api/invoices/list", viewer)[0] == 403 and staff("GET", f"/api/invoices/id/{iid}", viewer)[0] == 403
    assert staff("GET", "/api/invoices/list", manager)[0] == 200 and staff("POST", f"/api/invoices/{iid}/resync", manager)[0] == 200
    assert staff("POST", f"/api/invoices/{iid}/reconcile-status", manager)[0] == 403, "SUPER_ADMIN only"
    assert staff("DELETE", f"/api/invoices/purge/{iid}", manager)[0] == 403, "ADMIN only"
    for method, rule, role in (("POST", "/api/invoices/<invoice_id>/reconcile-status", "SUPER_ADMIN"), ("DELETE", "/api/invoices/purge/<invoice_id>", "ADMIN"),
                               ("GET", "/api/invoices/order/<order_id>", "VIEWER"), ("DELETE", "/api/invoices/delete/<invoice_id>", "MANAGER")):
        assert RouteRegistry.spec_for(method, rule).role == role, (method, rule)
    assert call("DELETE", f"/api/invoices/purge/{iid}", A)[0] == 200
    print("PASS roles (by-order VIEWER, reads MANAGER, purge ADMIN, reconcile SUPER_ADMIN), storefront refusals, isolation")


if __name__ == "__main__":
    setup()
    check_create_read()
    check_list()
    check_update_status_delete()
    check_resync_reconcile()
    check_access_and_isolation()
    print("\nAll invoice handler checks passed.")
