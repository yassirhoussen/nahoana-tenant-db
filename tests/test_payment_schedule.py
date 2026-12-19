"""
The instalment schedule of a partial-payment order (docs/PARTIAL_PAYMENT_SCHEDULE_REQUEST.md; src/business_logic/sales/payment_schedule.py).
Offline, on moto:

    python3 tests/test_payment_schedule.py

Covers: the arithmetic (30/30/40, cents, uneven and over-payments, paid in full, empty total), `payment_schedule` on the invoice
reads and the pay-link read (null when the order does not allow partial payment or the tenant has the feature off), the preparation gate
(`partial_payment.prep_gate_percent`), the minimum order value for partial payment, and that payment lists keep `status` / `payment_stage`.
"""
import asyncio
from decimal import Decimal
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

from src.business_logic.sales.pay_link_logic import PayLinkLogic  # noqa: E402
from src.business_logic.sales.payment_schedule import PaymentSchedule  # noqa: E402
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


def settings(**partial):
    with tenant_scope(TenantDAO.get("a")):
        record = TenantDAO.get_fresh("a")
        for name, value in partial.items():
            setattr(record.settings.partial_payment, name, value)
        TenantDAO.save(record)


def check_arithmetic():
    s = PaymentSchedule.compute("100.00", "100.00", ["30", "30", "40"], 30, 0)
    assert [i["amount"] for i in s["instalments"]] == ["30.00", "30.00", "40.00"] and s["next"] == {"number": 1, "amount_due": "30.00"}, s
    assert s["minimum_deposit"] == "30.00" and [i["status"] for i in s["instalments"]] == ["next", "upcoming", "upcoming"]
    s = PaymentSchedule.compute("100.00", "70.00", ["30", "30", "40"])
    assert [i["status"] for i in s["instalments"]] == ["paid", "next", "upcoming"] and s["next"] == {"number": 2, "amount_due": "30.00"} and s["minimum_deposit"] == "0.00", s
    s = PaymentSchedule.compute("100.00", "50.00", ["30", "30", "40"])      # 50 paid: stage 1 met, stage 2 half-way
    assert [i["status"] for i in s["instalments"]] == ["paid", "partial", "upcoming"] and s["next"] == {"number": 2, "amount_due": "10.00"}, s
    s = PaymentSchedule.compute("100.00", "0.00", ["30", "30", "40"])       # paid in full in one go
    assert [i["status"] for i in s["instalments"]] == ["paid"] * 3 and s["next"] is None and s["paid_percent"] == "100.00", s
    s = PaymentSchedule.compute("100.00", "20.00", ["30", "30", "40"])      # overpaying the first stage by paying 80 at once
    assert [i["status"] for i in s["instalments"]] == ["paid", "paid", "partial"] and s["next"]["amount_due"] == "20.00", s
    s = PaymentSchedule.compute("10.00", "10.00", ["33.33", "33.33", "33.34"])   # cents: the last instalment absorbs rounding
    assert sum(float(i["amount"]) for i in s["instalments"]) == 10.0 and s["instalments"][-1]["due_cumulative"] == "10.00", s
    assert PaymentSchedule.compute("0", "0", ["30", "70"])["next"] is None
    assert PaymentSchedule.compute("100", "100", ["50", "50"], 0, 40)["prep_gate"] == {"percent": "40", "met": False}
    print("PASS schedule arithmetic: stages by cumulative target, partial stage, over-payment, cents, empty total, gate")


def check_reads():
    A = KEYS["a"]
    set_features(partial_payment=True)
    settings(min_order_value=0, prep_gate_percent=0)
    client_id, order_id = seed("a", partial=True)
    invoice_id = make_invoice("a", client_id, order_id, total=100)
    first = call("GET", f"/api/invoices/id/{invoice_id}", A)[1]["data"]["payment_schedule"]
    assert first["next"] == {"number": 1, "amount_due": "30.00"} and first["paid"] == "0.00", first
    pay("a", order_id, invoice_id, 30, "sched-1")
    pay("a", order_id, invoice_id, 40, "sched-2")
    shown = call("GET", f"/api/invoices/id/{invoice_id}", A)[1]["data"]
    s = shown["payment_schedule"]
    assert [i["status"] for i in s["instalments"]] == ["paid", "paid", "partial"] and s["next"] == {"number": 3, "amount_due": "30.00"} and s["paid_percent"] == "70.00", s
    by_order = call("GET", f"/api/invoices/order/{order_id}", A)[1]["data"][0]
    assert by_order["payment_schedule"]["next"]["amount_due"] == "30.00"
    assert shown["payments"] and all("status" in p and "payment_stage" in p for p in shown["payments"]), "payment lists keep status and payment_stage"
    # the pay-link read carries the narrow version
    with tenant_scope(TenantDAO.get("a")):
        view = PayLinkLogic.public_view(InvoiceDAO.get({"invoice_id": invoice_id}))
    assert view["payment_schedule"]["next"] == {"number": 3, "amount_due": "30.00"} and set(view["payment_schedule"]) == {"paid_percent", "instalments", "next", "minimum_deposit"}, view
    # not a partial order, or the feature off: null
    c2, o2 = seed("a", partial=False)
    i2 = make_invoice("a", c2, o2, total=50)
    assert call("GET", f"/api/invoices/id/{i2}", A)[1]["data"]["payment_schedule"] is None
    set_features(partial_payment=False)
    assert call("GET", f"/api/invoices/id/{invoice_id}", A)[1]["data"]["payment_schedule"] is None
    set_features(partial_payment=True)
    print("PASS reads: invoice, by order, pay-link; null when not partial or feature off; payment lists keep status and stage")
    return client_id


def check_prep_gate():
    A = KEYS["a"]
    set_features(partial_payment=True)
    settings(prep_gate_percent=50)
    client_id, order_id = seed("a", status="Deposit Received", partial=True)
    invoice_id = make_invoice("a", client_id, order_id, total=100)
    pay("a", order_id, invoice_id, 30, "gate-1")
    status, body = call("PATCH", f"/api/orders/status/{order_id}", A, {"status": "In Preparation"})
    assert status == 400 and "50%" in body["message"] and "30.00%" in body["message"], body
    pay("a", order_id, invoice_id, 30, "gate-2")
    assert call("PATCH", f"/api/orders/status/{order_id}", A, {"status": "In Preparation"})[0] == 200, "60% >= 50%"
    settings(prep_gate_percent=0)
    c3, o3 = seed("a", status="Deposit Received", partial=True)
    i3 = make_invoice("a", c3, o3, total=100)
    pay("a", o3, i3, 10, "gate-3")
    assert call("PATCH", f"/api/orders/status/{o3}", A, {"status": "In Preparation"})[0] == 200, "gate 0 = no gate (the earlier behaviour)"
    print("PASS preparation gate: refused below the percentage, allowed at or above it, off at 0")


def check_min_order_value():
    A = KEYS["a"]
    set_features(partial_payment=True)
    settings(min_order_value=500)
    client_id, order_id = seed("a", partial=False)
    status, body = call("PATCH", f"/api/orders/{order_id}/partial-payment", A, {"allow_partial_payment": True})
    assert status == 400 and "at least" in body["message"], body
    assert call("PATCH", f"/api/orders/{order_id}/partial-payment", A, {"allow_partial_payment": False})[0] == 200, "turning it off is always allowed"
    settings(min_order_value=0)
    assert call("PATCH", f"/api/orders/{order_id}/partial-payment", A, {"allow_partial_payment": True})[0] == 200
    print("PASS minimum order value for partial payment (set on an existing order)")


def check_due_dates():
    from datetime import date
    dates = {"offsets": ["order", 7, 2], "event": date(2027, 1, 15), "placed": date(2026, 12, 1), "today": date(2027, 1, 10)}
    s = PaymentSchedule.compute("100.00", "70.00", ["30", "30", "40"], dates=dates)
    rows = s["instalments"]
    assert [r["due_date"] for r in rows] == ["2026-12-01", "2027-01-08", "2027-01-13"], rows
    assert [r["due_basis"] for r in rows] == ["order", "delivery_date", "delivery_date"]
    assert [r["overdue"] for r in rows] == [False, True, False] and rows[1]["days_overdue"] == 2 and rows[1]["overdue_from"] == "2027-01-09", rows
    assert s["overdue"] is True and s["overdue_amount"] == "30.00", s          # 60 should be paid by now, 30 is
    assert s["next"]["due_date"] == "2027-01-08" and s["next"]["overdue"] is True, s["next"]
    # paid instalments are never overdue; nothing late when nothing is due yet
    assert PaymentSchedule.compute("100", "100", ["30", "30", "40"], dates={**dates, "today": date(2026, 12, 1)})["overdue"] is False
    assert PaymentSchedule.compute("100", "100", ["100"], dates={**dates, "offsets": ["order"], "today": date(2026, 12, 2)})["overdue_amount"] == "100.00"
    # no delivery date: the dated instalments have no due date (and so are never overdue); the deposit still does
    s = PaymentSchedule.compute("100", "100", ["30", "30", "40"], dates={**dates, "event": None})
    assert [r["due_date"] for r in s["instalments"]] == ["2026-12-01", None, None] and [r["due_basis"] for r in s["instalments"]][1] == "no_delivery_date", s
    # a due date is never before the order was placed (a short-notice order)
    s = PaymentSchedule.compute("100", "100", ["50", "50"], dates={"offsets": ["order", 30], "event": date(2026, 12, 10), "placed": date(2026, 12, 5), "today": date(2026, 12, 5)})
    assert s["instalments"][1]["due_date"] == "2026-12-05"
    # a list shorter than the schedule repeats its last entry
    s = PaymentSchedule.compute("100", "100", ["30", "30", "40"], dates={**dates, "offsets": ["order", 5]})
    assert [r["due_date"] for r in s["instalments"]] == ["2026-12-01", "2027-01-10", "2027-01-10"]
    # the answer has no due fields without the dates
    assert "due_date" not in PaymentSchedule.compute("100", "100", ["100"])["instalments"][0]
    print("PASS due dates: order / days before delivery, never before placing, overdue and amount, no delivery date, short list, absent without dates")


def check_due_dates_reads_and_flag():
    from datetime import datetime
    A = KEYS["a"]
    set_features(partial_payment=True, payment_due_dates=False)
    client_id, order_id = seed("a", partial=True)
    with tenant_scope(TenantDAO.get("a")):
        order = OrderDAO.get({"order_id": order_id})
        order.created_at, order.delivery_date = datetime(2020, 1, 1), "2020-01-20"
        OrderDAO.save(order)
    invoice_id = make_invoice("a", client_id, order_id, total=100)
    pay("a", order_id, invoice_id, 30, "due-1")
    plain = call("GET", f"/api/invoices/id/{invoice_id}", A)[1]["data"]["payment_schedule"]
    assert "due_date" not in plain["instalments"][0] and "overdue" not in plain, "flag off: no due fields"
    set_features(payment_due_dates=True)
    s = call("GET", f"/api/invoices/id/{invoice_id}", A)[1]["data"]["payment_schedule"]
    assert [r["due_date"] for r in s["instalments"]] == ["2020-01-01", "2020-01-13", "2020-01-18"], s      # default: order, 7, 2
    assert s["overdue"] is True and s["overdue_amount"] == "70.00" and s["next"]["days_overdue"] > 1000, s
    assert [r["overdue"] for r in s["instalments"]] == [False, True, True]
    with tenant_scope(TenantDAO.get("a")):
        view = PayLinkLogic.public_view(InvoiceDAO.get({"invoice_id": invoice_id}))
    assert view["payment_schedule"]["overdue"] is True and view["payment_schedule"]["overdue_amount"] == "70.00"
    # a tenant's own plan: 50/50, deposit at order and the rest on the day
    settings(schedule=[Decimal("50"), Decimal("50")], due_days_before=["order", 0])
    s = call("GET", f"/api/invoices/id/{invoice_id}", A)[1]["data"]["payment_schedule"]
    assert [r["due_date"] for r in s["instalments"]] == ["2020-01-01", "2020-01-20"], s
    settings(schedule=[Decimal("30"), Decimal("30"), Decimal("40")], due_days_before=["order", 7, 2])
    set_features(partial_payment=False)
    assert call("GET", f"/api/invoices/id/{invoice_id}", A)[1]["data"]["payment_schedule"] is None, "partial_payment off: no schedule, so no due dates"
    set_features(partial_payment=True, payment_due_dates=False)
    print("PASS due dates on the reads: flag off hides them, default and tenant plans, pay-link read, off with partial_payment")


def check_flag_rules():
    from src.models.tenant.tenant_settings import TenantSettings
    v = lambda **parts: TenantSettings.validate(parts, require_complete=False)
    assert v(features={"payment_due_dates": True}), "default partial_payment is off"
    assert v(features={"payment_due_dates": True, "partial_payment": False})
    assert v(features={"payment_due_dates": True, "partial_payment": True}) == []
    assert v(features={"payment_due_dates": False, "partial_payment": False}) == []
    assert v(partial_payment={"schedule": [50, 50], "due_days_before": ["order", 3]}) == []
    assert v(partial_payment={"schedule": [50, 50], "due_days_before": ["order"]}), "one entry per instalment"
    assert v(partial_payment={"due_days_before": ["order", -1]}) and v(partial_payment={"due_days_before": ["soon"]}) and v(partial_payment={"due_days_before": []})
    assert v(partial_payment={"due_days_before": ["order", 1.5]}) and v(partial_payment={"due_days_before": ["order", 400]})
    assert TenantSettings.from_dict({}).partial_payment.due_days_before == ["order", 7, 2], "the default for every tenant"
    print("PASS flag rules: due dates need partial_payment; due_days_before shape, length and default")


if __name__ == "__main__":
    setup()
    check_arithmetic()
    check_reads()
    check_prep_gate()
    check_min_order_value()
    check_due_dates()
    check_due_dates_reads_and_flag()
    check_flag_rules()
    print("\nAll payment schedule checks passed.")
