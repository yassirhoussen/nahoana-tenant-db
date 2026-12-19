"""
Payments on BaseHandler (src/handlers/payment_management.py), against the REAL route manifest. Offline, on moto:

    python3 tests/test_payment_handler.py

Covers: reads (list filters, id, lookups and the legacy /invoice URL, /order with the order token), create (validation,
stage and cascade, partial payments, derived-token restriction, duplicate transactions, invoice of another order),
both refunds with their cascades and guards, cancel / failed, store credit (feature gate, balance, cascade), roles,
storefront refusals and tenant isolation.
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


def seed(tenant, first="Ann", last="Lee", status="Draft", token=None, partial=False):
    """(client_id, order_id) in `tenant`."""
    with tenant_scope(TenantDAO.get(tenant)):
        client = Client(first_name=first, last_name=last, email=f"{first.lower()}@x.test", phone_number="5061234567", billing_address=ADDR)
        ClientDAO.save(client)
        order = Order(client_id=client.client_id, status=status, delivery_address=None, delivery_method="Pickup",
                      access_token_hash=hash_access_token(token) if token else None, allow_partial_payment=partial)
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


import time  # noqa: E402

from src.business_logic.sales import payment_logic  # noqa: E402
from src.dao.customer.client_credit_dao import ClientCreditDAO  # noqa: E402
from src.models.customer.client_credit import ClientCreditEntry  # noqa: E402
from src.core.security.access_control import mint_order_link_token  # noqa: E402

payment_logic.EmailService = FakeEmail


def set_features(**flags):
    with tenant_scope(TenantDAO.get("a")):
        record = TenantDAO.get_fresh("a")
        for name, value in flags.items():
            setattr(record.settings.features, name, value)
        TenantDAO.save(record)


def get_with(path, key, **headers):
    r = asyncio.run(app.test_client().get(path, headers={"X-API-KEY": key, **headers}))
    return r.status_code, asyncio.run(r.get_json())


def post_with(path, key, body, **headers):
    r = asyncio.run(app.test_client().post(path, json=body, headers={"X-API-KEY": key, **headers}))
    return r.status_code, asyncio.run(r.get_json())


def state(tenant, order_id, invoice_id):
    with tenant_scope(TenantDAO.get(tenant)):
        return OrderDAO.get({"order_id": order_id}).status, InvoiceDAO.get({"invoice_id": invoice_id}).status


def paid_setup(tenant="a", total=100, order_status="Confirmed", partial=False, **kw):
    c, o = seed(tenant, status=order_status, partial=partial, **kw)
    return c, o, make_invoice(tenant, c, o, total=total)


# ------------------------------------------------------------------------------------------------ checks


def check_create():
    A, S = KEYS["a"], ECOM["a"]
    token = generate_access_token()
    c, o, i = paid_setup(token=token)
    body = {"order_id": o, "invoice_id": i, "amount": 100, "payment_type": "Credit Card", "payment_source": "Helcim",
            "payment_method": "Online", "transaction_number": "H-1", "charge_type": "Credit Card", "charge_amount": 2.5}
    assert call("POST", "/api/payments/create", S, body)[0] == 403, "storefront key needs the order token"
    status, resp = post_with("/api/payments/create", S, body, **{"X-Order-Token": token})
    assert status == 201 and resp["message"] == "payment record create successfully", resp
    d = resp["data"]
    assert d["total"] in ("100", "100.00") and d["payment_stage"] == "Full" and d["status"] == "Completed" and d["payment_method"] == "Online", d
    assert "tenant_id" not in d and "PaymentMethod" not in d and "Created_at" not in d and d["created_at"], d
    assert state("a", o, i) == ("Payment Received", "Paid"), "full payment cascades"
    assert FakeEmail.sent, "receipt emails go out"
    dup = call("POST", "/api/payments/create", A, {**body, "order_id": o})
    assert dup[0] == 409 and dup[1].get("code") == "duplicate_transaction" and dup[1]["data"] is None, dup
    c2, o2, i2 = paid_setup(total=50)
    assert call("POST", "/api/payments/create", A, {"order_id": o2, "invoice_id": i2, "total": 50, "payment_type": "Cash", "payment_source": "Cash"})[0] == 201, "`total` is accepted too"
    for bad in ({}, {"order_id": o}, {"order_id": o2, "invoice_id": i2}, {"order_id": o2, "invoice_id": i2, "amount": 0},
                {"order_id": o2, "invoice_id": i2, "amount": -5}, {"order_id": o2, "invoice_id": i2, "amount": 5, "oops": 1},
                {"order_id": o2, "invoice_id": i2, "amount": 5, "payment_source": "Bitcoin"},
                {"order_id": o2, "invoice_id": i2, "amount": 5, "payment_datetime": "yesterday"}):
        assert call("POST", "/api/payments/create", A, bad)[0] == 400, bad
    assert call("POST", "/api/payments/create", A, {"order_id": o2, "invoice_id": "invoices_x", "amount": 5})[0] == 404
    assert call("POST", "/api/payments/create", A, {"order_id": "orders_x", "invoice_id": i2, "amount": 5})[0] == 404
    assert call("POST", "/api/payments/create", A, {"order_id": o2, "invoice_id": i, "amount": 5})[0] == 400, "an invoice of another order"
    # no partial payments on this order: a short payment is refused
    c3, o3, i3 = paid_setup(total=100)
    short = call("POST", "/api/payments/create", A, {"order_id": o3, "invoice_id": i3, "amount": 40, "payment_type": "Cash", "payment_source": "Cash"})
    assert short[0] == 400 and "partial" in short[1]["message"].lower(), short
    c4, o4, i4 = paid_setup(total=100, partial=True)
    p = call("POST", "/api/payments/create", A, {"order_id": o4, "invoice_id": i4, "amount": 40, "payment_type": "Cash", "payment_source": "Cash"})
    assert p[0] == 201 and p[1]["data"]["payment_stage"] == "Partial" and state("a", o4, i4) == ("Deposit Received", "Pending"), p
    call("PUT", f"/api/invoices/update/{i4}/status/Cancelled", A)
    assert call("POST", "/api/payments/create", A, {"order_id": o4, "invoice_id": i4, "amount": 10, "payment_type": "Cash", "payment_source": "Cash"})[0] == 409, "a cancelled invoice is not payable"
    print("PASS create (storefront token, cascade, `total` alias, validation, duplicate transaction, foreign invoice, partial rules)")


def check_derived_token():
    A, S = KEYS["a"], ECOM["a"]
    c, o, i = paid_setup(partial=True)
    exp = int(time.time()) + 3600
    with tenant_scope(TenantDAO.get("a")):
        order = OrderDAO.get({"order_id": o})
        order.active_order_link_exp = exp
        OrderDAO.save(order)
        pay_token, read_token = mint_order_link_token(order, exp, "pay"), mint_order_link_token(order, exp, "read")
    base = {"order_id": o, "invoice_id": i, "amount": 30, "payment_type": "Credit Card", "transaction_number": "D-1"}
    assert post_with("/api/payments/create", S, {**base, "payment_source": "Helcim"}, **{"X-Order-Token": read_token})[0] == 403, "read scope can't pay"
    assert post_with("/api/payments/create", S, {**base, "payment_source": "Cash"}, **{"X-Order-Token": pay_token})[0] == 400, "a mailed link can't claim Cash"
    status, resp = post_with("/api/payments/create", S, {**base, "payment_source": "Square", "payment_method": "Offline"}, **{"X-Order-Token": pay_token})
    assert status == 201 and resp["data"]["payment_method"] == "Online", resp
    assert get_with(f"/api/payments/order/{o}", S, **{"X-Order-Token": read_token})[0] == 200, "read scope reads"
    print("PASS derived order-link token (pay scope only, Helcim/Square only, forced Online)")


def check_reads():
    A, S = KEYS["a"], ECOM["a"]
    token = generate_access_token()
    c, o, i = paid_setup(token=token)
    p1 = pay("a", o, i, 30, "R-1")
    p2 = pay("a", o, i, 20, "R-2", status="Pending")
    status, body = call("GET", f"/api/payments/id/{p1}", A)
    d = body["data"]
    assert status == 200 and d["payment_id"] == p1 and d["transaction_number"] == "R-1" and "tenant_id" not in d and "PaymentMethod" not in d, body
    assert call("GET", "/api/payments/id/payments_missing", A)[0] == 404
    ids = lambda path: sorted(r["payment_id"] for r in call("GET", path, A)[1]["data"])  # noqa: E731
    assert ids(f"/api/payments/list?order_id={o}") == sorted([p1, p2]) and ids(f"/api/payments/list?order_id={o}&status=Pending") == [p2]
    assert ids(f"/api/payments/invoice_id/{i}") == sorted([p1, p2]) and ids(f"/api/payments/invoice/{i}") == sorted([p1, p2]), "legacy URL"
    assert ids("/api/payments/transaction_number/R-2") == [p2] and ids(f"/api/payments/list?q=R-1") == [p1]
    assert ids(f"/api/payments/list?invoice_id={i}&payment_source=Cash") == sorted([p1, p2])
    assert p2 in ids("/api/payments/status/Pending") and p1 not in ids("/api/payments/status/Pending")
    assert call("GET", "/api/payments/status/Weird", A)[0] == 400 and call("GET", "/api/payments/list?nope=1", A)[0] == 400
    page = call("GET", f"/api/payments/list?order_id={o}&limit=1", A)[1]
    assert len(page["data"]) == 1 and page["pagination"]["next_cursor"]
    assert get_with(f"/api/payments/order/{o}", S)[0] == 403
    status, body = get_with(f"/api/payments/order/{o}", S, **{"X-Order-Token": token})
    assert status == 200 and len(body["data"]) == 2, body
    assert call("GET", f"/api/payments/order/{o}", A)[0] == 200
    assert call("GET", "/api/payments/order/orders_x", A)[0] == 404
    c2, o2, i2 = paid_setup()
    assert call("GET", f"/api/payments/order/{o2}", A)[1] == {"message": "no payment found", "data": []}
    print("PASS reads (id, list filters, lookups, legacy /invoice URL, /order with the order token, empty order)")


def check_refunds():
    A = KEYS["a"]
    c, o, i = paid_setup(order_status="Payment Received", total=100)
    with tenant_scope(TenantDAO.get("a")):
        inv = InvoiceDAO.get({"invoice_id": i})
        inv.status, inv.total_before_charge = "Paid", 100
        InvoiceDAO.save(inv)
    p = pay("a", o, i, 102.5, "F-1", stage="Full")
    assert call("POST", f"/api/payments/refund/manual/{p}", A, {})[0] == 400 and call("POST", f"/api/payments/refund/manual/{p}", A, {"payment_source": "Helcim"})[0] == 400
    assert call("POST", "/api/payments/refund/manual/payments_x", A, {"payment_source": "Cash"})[0] == 404
    status, body = call("POST", f"/api/payments/refund/manual/{p}", A, {"payment_source": "Cash", "reason": "wrong order", "manual_ref": "cash-1"})
    assert status == 200 and body["data"] == {"refund_amount": 100.0, "payment_source": "Cash", "order_status": "Canceled",
                                                 "invoice_status": "Refunded", "manual_ref": "cash-1"}, body
    assert state("a", o, i) == ("Canceled", "Refunded")
    again = call("POST", f"/api/payments/refund/manual/{p}", A, {"payment_source": "Cash"})
    assert again[0] == 400 and "already been refunded" in again[1]["message"], again
    rows = call("GET", f"/api/payments/list?order_id={o}", A)[1]["data"]
    refund = [r for r in rows if r["payment_stage"] == "Refund"][0]
    assert refund["total"] in ("-100", "-100.00") and refund["parent_payment_id"] == p and refund["transaction_number"] == "MANUAL-REFUND-F-1", refund
    original = [r for r in rows if r["payment_id"] == p][0]
    assert original["status"] == "Refunded" and "Reason: wrong order" in original["notes"] and "Ref: cash-1" in original["notes"], original

    # gateway-agnostic DELETE: source carried from the original, charge retained, 201
    c2, o2, i2 = paid_setup(order_status="Delivered", total=100)
    p2 = pay("a", o2, i2, 100, "F-2", stage="Full")
    status, body = call("DELETE", f"/api/payments/refund/{p2}", A, {"reason": "return"})
    d = body["data"]
    assert status == 201 and d["payment_source"] == "Cash" and d["order_status"] == "Canceled" and d["invoice_status"] == "Refunded" and d["refund_payment"]["transaction_number"] == "REFUND-F-2", body
    assert call("DELETE", f"/api/payments/refund/{p2}", A)[0] == 400, "no double refund"
    c3, o3, i3 = paid_setup(order_status="Completed")
    p3 = pay("a", o3, i3, 10, "F-3", stage="Full")
    assert call("DELETE", f"/api/payments/refund/{p3}", A)[0] == 201, "no body is fine; Completed is refundable"
    c4, o4, i4 = paid_setup(order_status="Placed")
    p4 = pay("a", o4, i4, 10, "F-4", stage="Full")
    gate = call("DELETE", f"/api/payments/refund/{p4}", A)
    assert gate[0] == 400 and "Refund not allowed at order status" in gate[1]["message"], gate
    assert call("POST", f"/api/payments/refund/manual/{p4}", A, {"payment_source": "Cash"})[0] == 400
    c5, o5, i5 = paid_setup(order_status="Delivered")
    p5 = pay("a", o5, i5, 10, "F-5", status="Pending")
    assert call("POST", f"/api/payments/refund/manual/{p5}", A, {"payment_source": "Cash"})[0] == 400, "manual refund needs a Completed payment"
    assert call("DELETE", "/api/payments/refund/payments_x", A)[0] == 404
    print("PASS refunds (manual and gateway forms, cascade, amounts, guards, double refund)")


def check_cancel_failed():
    A = KEYS["a"]
    c, o, i = paid_setup()
    pend, done = pay("a", o, i, 10, "C-1", status="Pending"), pay("a", o, i, 10, "C-2")
    status, body = call("PUT", f"/api/payments/cancel/{pend}", A)
    assert status == 200 and body["data"]["status"] == "Canceled", body
    assert call("PUT", f"/api/payments/cancel/{pend}", A)[0] == 409, "already settled"
    assert call("PUT", f"/api/payments/failed/{done}", A)[0] == 409, "a Completed payment can't be failed"
    again = pay("a", o, i, 10, "C-3", status="Pending")
    status, body = call("PUT", f"/api/payments/failed/{again}", A)
    assert status == 200 and body["data"]["status"] == "Failed", body
    assert call("PUT", "/api/payments/cancel/payments_x", A)[0] == 404 and call("PUT", "/api/payments/failed/payments_x", A)[0] == 404
    print("PASS cancel / failed (Pending only, 409 after, 404)")


def check_redeem_credit():
    A = KEYS["a"]
    c, o, i = paid_setup(total=80, partial=True)
    body = {"invoice_id": i, "order_id": o, "client_id": c, "amount": 30}
    set_features(store_credit=False)
    assert call("POST", "/api/payments/redeem-credit", A, body)[0] == 403, "feature off"
    set_features(store_credit=True)
    assert call("POST", "/api/payments/redeem-credit", A, body)[0] == 400, "no credit yet"
    with tenant_scope(TenantDAO.get("a")):
        ClientCreditDAO.save(ClientCreditEntry(client_id=c, amount=50, reason="gift"))
    for bad in ({}, {**body, "amount": 0}, {**body, "amount": "x"}, {**body, "oops": 1}, {k: v for k, v in body.items() if k != "client_id"}):
        assert call("POST", "/api/payments/redeem-credit", A, bad)[0] == 400, bad
    assert call("POST", "/api/payments/redeem-credit", A, {**body, "amount": 60})[0] == 400, "more than the balance"
    assert call("POST", "/api/payments/redeem-credit", A, {**body, "invoice_id": "invoices_x"})[0] == 404
    other_c, other_o, other_i = paid_setup()
    assert call("POST", "/api/payments/redeem-credit", A, {**body, "order_id": other_o})[0] == 400, "invoice of another order"
    status, resp = call("POST", "/api/payments/redeem-credit", A, body)
    d = resp["data"]
    assert status == 201 and d["amount"] == "30" and d["invoice_status"] == "Pending" and d["order_status"] == "Deposit Received", resp
    assert d["payment_id"] and d["credit_entry_id"], d
    with tenant_scope(TenantDAO.get("a")):
        assert ClientCreditDAO.get_credit_balance(c) == 20
        assert PaymentDAO.get({"payment_id": d["payment_id"]}).payment_stage == "Partial"
    assert call("POST", "/api/payments/redeem-credit", A, {**body, "amount": 60})[0] == 400, "now only 20 of credit left"
    status, resp = call("POST", "/api/payments/redeem-credit", A, {**body, "amount": 20})
    assert status == 201 and resp["data"]["invoice_status"] == "Pending", resp
    with tenant_scope(TenantDAO.get("a")):
        assert ClientCreditDAO.get_credit_balance(c) == 0
    c2, o2, i2 = paid_setup(total=10, partial=True)
    with tenant_scope(TenantDAO.get("a")):
        ClientCreditDAO.save(ClientCreditEntry(client_id=c2, amount=10, reason="gift"))
    full = call("POST", "/api/payments/redeem-credit", A, {"invoice_id": i2, "order_id": o2, "client_id": c2, "amount": 10})
    assert full[0] == 201 and full[1]["data"]["invoice_status"] == "Paid" and full[1]["data"]["order_status"] == "Payment Received", full
    assert call("POST", "/api/payments/redeem-credit", A, {"invoice_id": i2, "order_id": o2, "client_id": c2, "amount": 1})[0] == 400, "nothing left to pay or spend"
    print("PASS redeem-credit (feature gate, validation, balance, foreign invoice, ledger debit)")


def check_access_and_isolation():
    A, B = KEYS["a"], KEYS["b"]
    c, o, i = paid_setup()
    p = pay("a", o, i, 10, "I-1")
    assert call("GET", f"/api/payments/id/{p}", B)[0] == 404 and p not in [r["payment_id"] for r in call("GET", "/api/payments/list", B)[1]["data"]]
    assert call("PUT", f"/api/payments/cancel/{p}", B)[0] == 404 and call("DELETE", f"/api/payments/refund/{p}", B)[0] == 404
    assert call("GET", "/api/payments/list", ECOM["a"])[0] == 403 and call("DELETE", f"/api/payments/refund/{p}", ECOM["a"])[0] == 403
    assert call("POST", "/api/payments/redeem-credit", ECOM["a"], {})[0] == 403 and call("GET", f"/api/payments/id/{p}", ECOM["a"])[0] == 403
    viewer, manager = session_for("a", "pviewer", "VIEWER"), session_for("a", "pmanager", "MANAGER")
    assert staff("GET", "/api/payments/list", viewer)[0] == 403 and staff("GET", "/api/payments/list", manager)[0] == 200
    assert staff("POST", "/api/payments/create", viewer, {})[0] == 403
    for method, rule in (("GET", "/api/payments/list"), ("GET", "/api/payments/order/<order_id>"), ("POST", "/api/payments/create"),
                         ("DELETE", "/api/payments/refund/<payment_id>"), ("POST", "/api/payments/refund/manual/<payment_id>"),
                         ("PUT", "/api/payments/cancel/<payment_id>"), ("POST", "/api/payments/redeem-credit"), ("GET", "/api/payments/invoice/<value>")):
        assert RouteRegistry.spec_for(method, rule).role == "MANAGER", (method, rule)
    for method, rule in (("GET", "/api/payments/order/<order_id>"), ("POST", "/api/payments/create")):
        assert RouteRegistry.spec_for(method, rule).ecom, (method, rule)
    print("PASS roles (all MANAGER), storefront refusals, isolation")


if __name__ == "__main__":
    setup()
    check_create()
    check_derived_token()
    check_reads()
    check_refunds()
    check_cancel_failed()
    check_redeem_credit()
    check_access_and_isolation()
    print("\nAll payment handler checks passed.")
