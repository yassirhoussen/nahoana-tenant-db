"""
Invoice email routes (POST /api/invoices/<id>/send and /send-balance-reminder), offline on moto SES:

    python3 tests/test_invoice_email.py

Covers: the invoice mail (pay link, receipt wording when Paid, no link when cancelled or staff-only), the balance reminder
(preconditions, amount rules, final vs instalment), 409 DUPLICATE_SEND, the daily cap (429), roles, audit events, tenant isolation.
"""
import asyncio
import boto3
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
    SHOP_CANONICAL_ORIGIN="https://shop.example.test",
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
        TenantDAO.create(Tenant(tenant_id=tid, name=f"Tenant {tid.upper()}", settings=TenantSettings.from_dict({"email": {"sender": f"orders@{tid}.example.test", "sender_verified": True}, "store": {
            "name": f"Tenant {tid.upper()}", "email": f"hello@{tid}.example.test", "phone": "+1-506-555-0100",
            "address": {"street_name": "1 Test St", "city": "Moncton", "state": "NB", "postal_code": "E1C 0A1",
                        "country": "Canada", "latitude": 46.09, "longitude": -64.78}}})))
        assert TenantSlugDAO.claim(tid, tid)
        boto3.client("ses", region_name="ca-central-1").verify_email_identity(EmailAddress=f"orders@{tid}.example.test")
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
from src.dao.tenant.audit_log_dao import AuditLog  # noqa: E402
from src.models.customer.client import Client  # noqa: E402
from src.models.sales.invoice import Invoice  # noqa: E402
from src.models.sales.order import Order  # noqa: E402
from src.models.sales.payment import Payment  # noqa: E402
from src.services import email_service  # noqa: E402

ADDR = {"civic_number": "1", "street_name": "A St", "town": "B", "province": "NB", "postal_code": "E1E 1E1"}
OUT = []                                                     # what the real EmailService handed to SES


class Spy(email_service.EmailService):
    def send_email(self, to_address, subject, body_text, body_html=None, **kw):
        result = super().send_email(to_address, subject, body_text, body_html, **kw)
        OUT.append({"to": to_address, "subject": subject, "text": body_text, "html": body_html, "result": result})
        return result


import src.business_logic.customer.invoice_email_logic as logic  # noqa: E402

logic.EmailService = Spy


def seed(tenant, first="Ann", partial=True, status="Confirmed", email=True):
    with tenant_scope(TenantDAO.get(tenant)):
        client = Client(first_name=first, last_name="Lee", email=f"{first.lower()}@x.test" if email else None, phone_number="5061234567", billing_address=ADDR)
        ClientDAO.save(client)
        order = Order(client_id=client.client_id, status=status, delivery_address=None, delivery_method="Pickup", allow_partial_payment=partial)
        OrderDAO.save(order)
        invoice = Invoice(order_id=order.order_id, discounts=[], pre_discount_total=100, discount_total=0, tax=0, total=100, client_id=client.client_id, status="Draft",
                          items=[{"name": "Box", "quantity": 1, "subtotal": "100.00", "customizations": [{"group_name": "Flavor", "summary": "Vanilla x6"}]}])
        InvoiceDAO.save(invoice)
        return order.order_id, invoice.invoice_id


def pay(tenant, order_id, invoice_id, amount, number):
    with tenant_scope(TenantDAO.get(tenant)):
        PaymentDAO.save(Payment(order_id=order_id, payment_type="Cash", transaction_number=number, total=amount, invoice_id=invoice_id,
                                payment_source="Cash", status="Completed", payment_stage="Partial"))


def set_invoice(tenant, invoice_id, **fields):
    with tenant_scope(TenantDAO.get(tenant)):
        invoice = InvoiceDAO.get({"invoice_id": invoice_id})
        for k, v in fields.items():
            setattr(invoice, k, v)
        InvoiceDAO.save(invoice)


def tenant_set(tenant, section, **values):
    with tenant_scope(TenantDAO.get(tenant)):
        record = TenantDAO.get_fresh(tenant)
        for k, v in values.items():
            setattr(getattr(record.settings, section), k, v)
        TenantDAO.save(record)


def audit_types(tenant):
    with tenant_scope(TenantDAO.get(tenant)):
        return [e.event_type for e in AuditLog.all_in_window(datetime.now() - timedelta(days=1), datetime.now() + timedelta(days=1))]


def send(tenant, iid, body=None, route="send", key=None):
    return call("POST", f"/api/invoices/{iid}/{route}", key or KEYS[tenant], body or {})


def check_invoice_mail():
    tenant_set("a", "features", order_self_service_mode="pay_only")
    oid, iid = seed("a")
    OUT.clear()
    status, body = send("a", iid)
    assert status == 200, body
    data = body["data"]
    assert data["sent_to"] == "ann@x.test" and data["pay_link_included"] is True and data["receipt"] is False, data
    mail = OUT[-1]
    assert mail["result"]["success"] and "orders@a.example.test" in str(mail["result"]) or mail["result"]["success"]
    assert f"https://shop.example.test/order/{oid}?t=" in mail["text"] and "Vanilla x6" in mail["text"], mail["text"]
    assert send("a", iid)[0] == 409 and send("a", iid)[1].get("error_code") == "DUPLICATE_SEND", "same invoice + recipient inside a minute"
    status, body = send("a", iid, {"recipient_email": "boss@y.test"})
    assert status == 200 and body["data"]["sent_to"] == "boss@y.test", "another recipient is a different mail"
    assert send("a", iid, {"recipient_email": "nope"})[0] == 400 and send("a", iid, {"oops": 1})[0] == 400
    assert send("a", "invoices_missing")[0] == 404
    assert "invoice_emailed" in audit_types("a")
    print("PASS invoice mail: pay link, customizations, 409 DUPLICATE_SEND, recipient override, validation, audit")

    # paid: receipt wording, payments, no link
    oid2, iid2 = seed("a", "Eve")
    pay("a", oid2, iid2, "100.00", "T-1")
    set_invoice("a", iid2, status="Paid")
    status, body = send("a", iid2)
    assert status == 200 and body["data"]["receipt"] is True and body["data"]["pay_link_included"] is False, body
    assert "receipt" in OUT[-1]["subject"] and "100.00" in OUT[-1]["text"] and "/order/" not in OUT[-1]["text"], OUT[-1]
    # cancelled: no link; staff_only: no link; no client email: 400
    oid3, iid3 = seed("a", "Fay")
    set_invoice("a", iid3, status="Cancelled")
    assert send("a", iid3)[1]["data"]["pay_link_included"] is False
    tenant_set("a", "features", order_self_service_mode="staff_only")
    oid4, iid4 = seed("a", "Gus")
    assert send("a", iid4)[1]["data"]["pay_link_included"] is False
    tenant_set("a", "features", order_self_service_mode="pay_only")
    oid5, iid5 = seed("a", "Hal", email=False)
    status, body = send("a", iid5)
    assert status == 400 and "recipient_email" in body["message"], body
    print("PASS receipt wording for Paid, no link when cancelled or staff-only, no client email asks for recipient_email")


def check_reminder():
    tenant_set("a", "features", partial_payment=True)
    oid, iid = seed("a", "Ivy")
    status, body = send("a", iid, route="send-balance-reminder")
    assert status == 200, body
    data = body["data"]
    assert data["amount"] == "30.00" and data["balance_after"] == "70.00" and data["due_context"] == "installment" and data["pay_link_expires_at"] > 0, data
    text = OUT[-1]["text"]
    assert f"/pay-balance/{iid}?amount=3000&exp={data['pay_link_expires_at']}&plt=" in text and "next instalment" in text, text
    assert send("a", iid, route="send-balance-reminder")[1].get("error_code") == "DUPLICATE_SEND"
    status, body = send("a", iid, {"recipient_email": "z@y.test", "amount": "100.00"}, route="send-balance-reminder")
    assert status == 200 and body["data"]["due_context"] == "final" and body["data"]["balance_after"] == "0.00", body
    assert "completes your order" in OUT[-1]["text"]
    assert send("a", iid, {"recipient_email": "q@y.test", "amount": "500"}, route="send-balance-reminder")[1]["data"]["amount"] == "100.00", "capped at the balance"
    status, body = send("a", iid, {"recipient_email": "r@y.test", "amount": "5.00"}, route="send-balance-reminder")
    assert status == 422, ("below the minimum deposit", status, body)
    oid2, iid2 = seed("a", "Jon")
    pay("a", oid2, iid2, "100.00", "T-2")
    assert send("a", iid2, route="send-balance-reminder")[1].get("error_code") == "NO_BALANCE_DUE"
    oid3, iid3 = seed("a", "Kim", partial=False)
    assert send("a", iid3, route="send-balance-reminder")[1].get("error_code") == "PARTIAL_PAYMENT_NOT_ALLOWED"
    oid4, iid4 = seed("a", "Lou")
    set_invoice("a", iid4, status="Cancelled")
    assert send("a", iid4, route="send-balance-reminder")[1].get("error_code") == "INVOICE_NOT_PAYABLE"
    tenant_set("a", "features", partial_payment=False)
    status, body = send("a", iid4, route="send-balance-reminder")
    assert status == 403 and body.get("error_code") == "FEATURE_DISABLED", body
    tenant_set("a", "features", partial_payment=True)
    assert "balance_reminder_sent" in audit_types("a")
    print("PASS reminder: next instalment, final wording, cap at balance, minimum deposit 422, NO_BALANCE_DUE, PARTIAL_PAYMENT_NOT_ALLOWED, feature off 403, audit")


def check_failures_cap_roles_isolation():
    oid, iid = seed("a", "Max")
    # sender unverified: nothing is sent, the error is shown, and the slot is given back (a retry is not a duplicate)
    tenant_set("a", "email", sender_verified=False)
    status, body = send("a", iid)
    assert status == 502 and body.get("error_code") == "EMAIL_SEND_FAILED", body
    tenant_set("a", "email", sender_verified=True)
    assert send("a", iid)[0] == 200, "the failed attempt did not use up the minute"
    # daily cap
    tenant_set("a", "limits", emails_per_day=1)
    oid2, iid2 = seed("a", "Ned")
    first = send("a", iid2)[0]
    status, body = send("a", iid2, {"recipient_email": "other@y.test"})
    assert status == 429 and body.get("error_code") == "RATE_LIMITED", (first, status, body)
    tenant_set("a", "limits", emails_per_day=None)
    # roles, keys, isolation
    viewer, manager = session_for("a", "evw", "VIEWER"), session_for("a", "emg", "MANAGER")
    oid3, iid3 = seed("a", "Ola")
    assert staff("POST", f"/api/invoices/{iid3}/send", viewer)[0] == 403
    assert staff("POST", f"/api/invoices/{iid3}/send-balance-reminder", viewer)[0] == 403
    assert staff("POST", f"/api/invoices/{iid3}/send", manager, {})[0] == 200
    assert call("POST", f"/api/invoices/{iid3}/send", ECOM["a"], {})[0] == 403, "storefront key"
    assert send("b", iid3)[0] == 404, "tenant B cannot send tenant A's invoice"
    for rule in ("/api/invoices/<invoice_id>/send", "/api/invoices/<invoice_id>/send-balance-reminder"):
        assert RouteRegistry.spec_for("POST", rule).role == "MANAGER", rule
    print("PASS failed send shows the error and frees the slot, daily cap 429, VIEWER 403, storefront 403, isolation")


if __name__ == "__main__":
    setup()
    check_invoice_mail()
    check_reminder()
    check_failures_cap_roles_isolation()
    print("\nAll invoice email checks passed.")
