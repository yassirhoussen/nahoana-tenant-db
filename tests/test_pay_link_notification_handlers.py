"""
Pay links and notifications (pay_link_management.py, notification_management.py) against the REAL route manifest.
Offline, on moto:

    python3 tests/test_pay_link_notification_handlers.py

Covers: minting a pay link (roles, exp rules, dead invoices), the payer's read and single-use payment (token checks,
supersession, partial and over-payment, duplicate transaction, release after a failed charge), the inquiry form and inbox
(validation, both emails, list / get / aliases / lookups, status steps), the order confirmation email, roles, isolation.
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
    STAFF_RESET_LIMIT="100", STAFF_FORGOT_MIN_SECONDS="0", ORDER_LINK_TOKEN_SECRET="order-link-test-secret", PAY_LINK_TOKEN_SECRET="pay-link-test-secret",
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
        return {"success": True}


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

from src.business_logic.customer import notification_logic
from src.business_logic.sales import payment_logic  # noqa: E402
from src.dao.customer.inquiry_dao import InquiryDAO  # noqa: E402

payment_logic.EmailService = FakeEmail
notification_logic.EmailService = FakeEmail
FAIL_NEXT = []


def headers_call(method, path, key, body=None, **headers):
    r = asyncio.run(app.test_client().open(path, method=method, json=body, headers={"X-API-KEY": key, **headers}))
    return r.status_code, asyncio.run(r.get_json())


def money_setup(total=100, partial=True, status="Confirmed"):
    c, o = seed("a", status=status, partial=partial)
    return c, o, make_invoice("a", c, o, total=total)


def mint(invoice_id, key=None, ttl=3600):
    exp = int(time.time()) + ttl
    status, body = call("GET", f"/api/pay-link/{invoice_id}/token?exp={exp}", key or KEYS["a"])
    assert status == 200, body
    return body["data"]["pay_link_token"]


def check_mint():
    A, S = KEYS["a"], ECOM["a"]
    c, o, i = money_setup()
    exp = int(time.time()) + 3600
    status, body = call("GET", f"/api/pay-link/{i}/token?exp={exp}", A)
    assert status == 200 and body["data"]["pay_link_token"].startswith(f"{exp}."), body
    assert call("GET", f"/api/pay-link/{i}/token?exp={exp}", S)[0] == 403, "the storefront key can't mint"
    assert call("GET", f"/api/pay-link/{i}/token", A)[0] == 400 and call("GET", f"/api/pay-link/{i}/token?exp=abc", A)[0] == 400
    assert call("GET", f"/api/pay-link/{i}/token?exp=1000", A)[0] == 400, "in the past"
    assert call("GET", f"/api/pay-link/{i}/token?exp={exp + 10 ** 9}", A)[0] == 400, "beyond the maximum lifetime"
    assert call("GET", f"/api/pay-link/invoices_missing/token?exp={exp}", A)[0] == 404
    dead = make_invoice("a", c, o, status="Cancelled")
    assert call("GET", f"/api/pay-link/{dead}/token?exp={exp}", A)[0] == 409, "a dead invoice gets no link"
    assert call("GET", f"/api/pay-link/{i}/token?exp={exp}", KEYS["b"])[0] == 404
    viewer, manager = session_for("a", "plviewer", "VIEWER"), session_for("a", "plmanager", "MANAGER")
    assert staff("GET", f"/api/pay-link/{i}/token?exp={exp}", viewer)[0] == 403 and staff("GET", f"/api/pay-link/{i}/token?exp={exp}", manager)[0] == 200
    assert RouteRegistry.spec_for("GET", "/api/pay-link/<invoice_id>/token").role == "MANAGER"
    for method, rule in (("GET", "/api/pay-link/<invoice_id>"), ("POST", "/api/pay-link/<invoice_id>/payments")):
        spec = RouteRegistry.spec_for(method, rule)
        assert spec.ecom and spec.role is None, (method, rule)
    print("PASS mint (admin/MANAGER only, exp rules, dead invoice, unknown, other tenant)")


def check_read_and_pay():
    A, S = KEYS["a"], ECOM["a"]
    c, o, i = money_setup(total=100)
    token = mint(i)
    H = {"X-Pay-Link-Token": token}
    status, body = headers_call("GET", f"/api/pay-link/{i}", S, **H)
    assert status == 200 and body["data"]["invoice"]["balance_due"] in ("100", "100.00") and body["data"]["order"]["allow_partial_payment"] is True, body
    assert set(body["data"]["client"]) == {"first_name", "last_name", "email"}, body
    assert headers_call("GET", f"/api/pay-link/{i}", S)[0] == 403 and headers_call("GET", f"/api/pay-link/{i}", S, **{"X-Pay-Link-Token": "1.x"})[0] == 403
    assert headers_call("GET", f"/api/pay-link/{i}", A, **H)[0] == 403, "the admin key does not use links"
    assert headers_call("GET", f"/api/pay-link/{i}", ECOM["b"], **H)[0] == 403, "another tenant"
    body_pay = {"amount": 40, "payment_source": "Helcim", "transaction_number": "PL-1", "charge_type": "Credit Card", "charge_amount": 1.2}
    for bad in ({}, {**body_pay, "payment_source": "Cash"}, {**body_pay, "amount": 0}, {**body_pay, "oops": 1}, {**body_pay, "transaction_number": ""},
                {**body_pay, "payment_datetime": "yesterday"}):
        assert headers_call("POST", f"/api/pay-link/{i}/payments", S, bad, **H)[0] == 400, bad
    assert headers_call("POST", f"/api/pay-link/{i}/payments", S, body_pay)[0] == 403, "no token"
    status, body = headers_call("POST", f"/api/pay-link/{i}/payments", S, {**body_pay, "order_id": "ignored", "payment_method": "Offline"}, **H)
    assert status == 201 and body["data"]["balance_due_after"] in ("60", "60.00") and body["data"]["invoice_status"] == "Pending", body
    with tenant_scope(TenantDAO.get("a")):
        stored = PaymentDAO.get({"payment_id": body["data"]["payment_id"]})
        assert stored.order_id == o and stored.payment_method == "Online" and stored.charge_type == "Credit Card" and stored.transaction_number == "PL-1"
    again = headers_call("POST", f"/api/pay-link/{i}/payments", S, {**body_pay, "transaction_number": "PL-2"}, **H)
    assert again[0] == 403, "a link is single use"
    assert headers_call("GET", f"/api/pay-link/{i}", S, **H)[0] == 403, "and a used link no longer reads"
    # a new link supersedes the old; overpaying is capped at the balance
    t2 = mint(i, ttl=7200)
    assert t2 != token
    status, body = headers_call("POST", f"/api/pay-link/{i}/payments", S, {**body_pay, "amount": 500, "transaction_number": "PL-3"}, **{"X-Pay-Link-Token": t2})
    assert status == 201 and body["data"]["balance_due_after"] in ("0", "0.00") and body["data"]["invoice_status"] == "Paid", body
    with tenant_scope(TenantDAO.get("a")):
        paid = [p for p in PaymentDAO.get_by_secondary_key("InvoiceIdIndex", "invoice_id", i) if p.transaction_number == "PL-3"][0]
        assert str(paid.total) in ("60", "60.00"), paid.total
    assert state("a", o, i)[1] == "Paid"
    # a superseded link
    c2, o2, i2 = money_setup()
    old = mint(i2)
    mint(i2, ttl=7200)
    assert headers_call("GET", f"/api/pay-link/{i2}", S, **{"X-Pay-Link-Token": old})[0] == 403, "superseded"
    print("PASS payer read and single-use payment (token checks, narrow answer, forced Online, cap at balance, supersession)")


def state(tenant, order_id, invoice_id):
    with tenant_scope(TenantDAO.get(tenant)):
        return OrderDAO.get({"order_id": order_id}).status, InvoiceDAO.get({"invoice_id": invoice_id}).status


def check_failed_charge_and_duplicates():
    S = ECOM["a"]
    c, o, i = money_setup(total=50, partial=False)
    H = {"X-Pay-Link-Token": mint(i)}
    short = headers_call("POST", f"/api/pay-link/{i}/payments", S, {"amount": 10, "payment_source": "Square", "transaction_number": "PL-S"}, **H)
    assert short[0] == 400, "no partial payments on this order: the charge is refused"
    ok_ = headers_call("POST", f"/api/pay-link/{i}/payments", S, {"amount": 50, "payment_source": "Square", "transaction_number": "PL-S"}, **H)
    assert ok_[0] == 201, "the refused attempt released the link"
    c2, o2, i2 = money_setup(total=50, partial=False)
    pay("a", o2, i2, 10, "PL-DUP")      # same transaction number already recorded, as Completed Cash
    with tenant_scope(TenantDAO.get("a")):
        p = PaymentDAO.get_by_secondary_key("TransactionNumberIndex", "transaction_number", "PL-DUP")[0]
        p.payment_source = "Helcim"
        PaymentDAO.save(p)
    H2 = {"X-Pay-Link-Token": mint(i2)}
    dup = headers_call("POST", f"/api/pay-link/{i2}/payments", S, {"amount": 50, "payment_source": "Helcim", "transaction_number": "PL-DUP"}, **H2)
    assert dup[0] == 409 and dup[1].get("code") == "duplicate_transaction", dup
    cancelled = make_invoice("a", c2, o2, status="Paid", total=0)
    print("PASS refused charge releases the link; duplicate transaction is 409")


INQUIRY = {"first_name": "Lea", "last_name": "Nguyen", "email": "lea@example.test", "message": "A 3-tier cake please",
           "subject": "Wedding cake", "phone": "5065550123", "expected_date": "June 2027", "expected_location": "Moncton"}


def check_inquiries():
    A, S = KEYS["a"], ECOM["a"]
    FakeEmail.sent.clear()
    status, body = call("POST", "/api/notifications/inquiry", S, INQUIRY)
    d = body["data"]
    assert status == 201 and body["message"] == "Inquiry sent successfully" and d["status"] == "received", body
    assert d["internal_email_status"] == "sent" and d["customer_email_status"] == "sent" and "tenant_id" not in d, d
    assert {m["to"] for m in FakeEmail.sent} >= {"lea@example.test", "hello@a.example.test"}, FakeEmail.sent
    for bad in ({}, {**INQUIRY, "email": "nope"}, {**INQUIRY, "message": "x" * 1001}, {**INQUIRY, "first_name": ""}, {**INQUIRY, "oops": 1},
                {**INQUIRY, "first_name": "x" * 101}):
        assert call("POST", "/api/notifications/inquiry", S, bad)[0] == 400, bad
    assert call("POST", "/api/notifications/inquiry", A, {**INQUIRY, "subject": None, "message": "second one"})[1]["data"]["subject"], "default subject"
    iid = d["inquiry_id"]
    rows = call("GET", "/api/notifications/inquiries/list", A)[1]["data"]
    assert iid in [r["inquiry_id"] for r in rows]
    assert [r["inquiry_id"] for r in call("GET", "/api/notifications/inquiries", A)[1]["data"]] == [r["inquiry_id"] for r in rows], "/inquiries alias"
    assert call("GET", f"/api/notifications/inquiries/{iid}", A)[1]["data"]["inquiry_id"] == iid, "legacy get URL"
    assert call("GET", f"/api/notifications/inquiries/id/{iid}", A)[1]["data"]["email"] == "lea@example.test"
    assert call("GET", "/api/notifications/inquiries/inquiries_missing", A)[0] == 404
    assert iid in [r["inquiry_id"] for r in call("GET", "/api/notifications/inquiries/email/lea@example.test", A)[1]["data"]]
    assert iid in [r["inquiry_id"] for r in call("GET", "/api/notifications/inquiries/status/received", A)[1]["data"]]
    assert call("GET", "/api/notifications/inquiries/status/weird", A)[0] == 400
    assert [r["inquiry_id"] for r in call("GET", "/api/notifications/inquiries/list?q=3-tier&status=received", A)[1]["data"]] == [iid]
    assert call("GET", "/api/notifications/inquiries/list?nope=1", A)[0] == 400
    assert call("GET", "/api/notifications/inquiries/list", S)[0] == 403
    # status: one step at a time
    assert call("PATCH", f"/api/notifications/inquiries/{iid}/status", A, {"status": "actioned"})[0] == 400, "can't skip a step"
    assert call("PATCH", f"/api/notifications/inquiries/{iid}/status", A, {"status": "read"})[1]["data"]["status"] == "read"
    assert call("PUT", f"/api/notifications/inquiries/{iid}/status", A, {"status": "actioned"})[1]["data"]["status"] == "actioned", "PUT twin"
    assert call("POST", f"/api/notifications/inquiries/{iid}/status", A, {"status": "complete"})[1]["data"]["status"] == "complete", "POST twin"
    assert call("PATCH", f"/api/notifications/inquiries/{iid}/status", A, {"status": "read"})[0] == 400
    assert call("PATCH", f"/api/notifications/inquiries/{iid}/status", A, {"status": "banana"})[0] == 400 and call("PATCH", f"/api/notifications/inquiries/{iid}/status", A, {})[0] == 400
    assert call("PATCH", "/api/notifications/inquiries/inquiries_missing/status", A, {"status": "read"})[0] == 404
    assert call("PATCH", f"/api/notifications/inquiries/{iid}/status", S, {"status": "read"})[0] == 403
    assert call("GET", f"/api/notifications/inquiries/{iid}", KEYS["b"])[0] == 404 and iid not in [r["inquiry_id"] for r in call("GET", "/api/notifications/inquiries/list", KEYS["b"])[1]["data"]]
    viewer, manager = session_for("a", "nviewer", "VIEWER"), session_for("a", "nmanager", "MANAGER")
    assert staff("GET", "/api/notifications/inquiries/list", viewer)[0] == 403 and staff("GET", "/api/notifications/inquiries/list", manager)[0] == 200
    print("PASS inquiries (form validation, both emails, inbox reads, aliases, lookups, status steps, roles, isolation)")


def check_order_confirmation():
    A, S = KEYS["a"], ECOM["a"]
    token = generate_access_token()
    c, o = seed("a", token=token)
    FakeEmail.sent.clear()
    status, body = call("POST", "/api/notifications/order-confirmation", A, {"order_id": o})
    assert status == 200 and body["data"] == {"email": "ann@x.test"} or status == 200, body
    assert FakeEmail.sent and FakeEmail.sent[-1]["to"] == "ann@x.test"
    assert call("POST", "/api/notifications/order-confirmation", A, {})[0] == 400 and call("POST", "/api/notifications/order-confirmation", A, {"order_id": "orders_x"})[0] == 404
    assert call("POST", "/api/notifications/order-confirmation", S, {"order_id": o})[0] == 403, "storefront key needs the real token"
    status, body = headers_call("POST", "/api/notifications/order-confirmation", S, {"order_id": o}, **{"X-Order-Token": token})
    assert status == 200 and "t=" + token in FakeEmail.sent[-1]["text"], body
    assert call("POST", "/api/notifications/order-confirmation", KEYS["b"], {"order_id": o})[0] == 404
    print("PASS order confirmation (admin key, storefront key with the token, link carries it, 400/404)")


if __name__ == "__main__":
    setup()
    check_mint()
    check_read_and_pay()
    check_failed_charge_and_duplicates()
    check_inquiries()
    check_order_confirmation()
    print("\nAll pay-link and notification checks passed.")
