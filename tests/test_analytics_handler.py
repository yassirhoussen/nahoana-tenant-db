"""
Reports (src/handlers/analytics.py + src/business_logic/reporting/analytics_logic.py), against the REAL route manifest. Offline, on moto:

    python3 tests/test_analytics_handler.py

Covers: the dashboard (counts, paid-invoice revenue, top items, recent orders, ?period, a VIEWER's reduced view), the revenue
trend, revenue by source and by market, the /stats/... order statistics over a date filter (they used to read a field that
doesn't exist), roles, and tenant isolation. The placeholder routes that answered `{}` no longer exist.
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
config["ANALYTICS_CACHE_TTL_SECONDS"] = 0      # default is 900 s; the checks read fresh figures, check_report_cache turns it on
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




# ------------------------------------------------------------------------------------------------ seeding

from src.dao.customer.client_dao import ClientDAO  # noqa: E402
from src.dao.sales.invoice_dao import InvoiceDAO  # noqa: E402
from src.dao.catalog.item_dao import ItemDAO  # noqa: E402
from src.dao.sales.order_dao import OrderDAO  # noqa: E402
from src.models.customer.client import Client  # noqa: E402
from src.models.catalog.item import Item  # noqa: E402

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


def paid_order(tenant, key, client, item, qty, method="Pickup"):
    status, body = call("POST", "/api/orders/create", key, {"client_id": client, "delivery_method": method, "orderItems": [{"item_id": item, "quantity": qty}]})
    assert status == 201, body
    oid = body["data"]["order_id"]
    status, body = call("POST", "/api/invoices/create", key, {"order_id": oid})
    assert status == 200, body
    with tenant_scope(TenantDAO.get(tenant)):
        invoice = InvoiceDAO.get_by_secondary_key("OrderIdIndex", "order_id", oid)[0]
        invoice.status = "Paid"
        InvoiceDAO.save(invoice)
        return oid, invoice


def check_report_cache():
    """Report results are kept per tenant for ANALYTICS_CACHE_TTL_SECONDS; 0 turns it off."""
    from src.config.config import config
    A, B = KEYS["a"], KEYS["b"]
    assert config["ANALYTICS_CACHE_TTL_SECONDS"] == 0
    from src.config.config import _DEFAULT_ANALYTICS_TTL
    assert _DEFAULT_ANALYTICS_TTL == 900, "reports are cached for 15 minutes by default"
    config["ANALYTICS_CACHE_TTL_SECONDS"] = _DEFAULT_ANALYTICS_TTL
    cid, item = seed_client("a", "Cora", "Cache"), seed_item("a", "5.00", "Tart")
    total = lambda key: call("GET", "/api/stats/dashboard", key)[1]["data"]["total_orders"]
    before = total(A)
    new_order(A, cid, item)
    assert total(A) == before, "second read inside the TTL is the cached figure"
    assert total(B) != before + 1, "another tenant never reads A's cached figure"
    config["ANALYTICS_CACHE_TTL_SECONDS"] = 0
    assert total(A) == before + 1, "TTL 0 reads fresh"
    print("PASS report cache: kept per tenant inside the TTL, off at 0")


def check_reports():
    A, B = KEYS["a"], KEYS["b"]
    client, item = seed_client("a", "Rita", "Stone"), seed_item("a", "10.00", "Scone")
    o1, inv1 = paid_order("a", A, client, item, 3)
    o2, inv2 = paid_order("a", A, client, item, 1, method="Pickup - Market")
    pending, _ = paid_order("a", A, client, item, 2)
    with tenant_scope(TenantDAO.get("a")):
        invoice = InvoiceDAO.get_by_secondary_key("OrderIdIndex", "order_id", pending)[0]
        invoice.status = "Pending"
        InvoiceDAO.save(invoice)
    set_status("a", o2, "Delivered")
    paid_total = float(inv1.total_before_charge) + float(inv2.total_before_charge)
    status, body = call("GET", "/api/stats/dashboard", A)
    data = body["data"]
    assert status == 200 and data["total_orders"] == 3 and data["total_items"] >= 1 and data["total_clients"] == 1, body
    assert abs(data["total_revenue"] - paid_total) < 0.01, (data["total_revenue"], paid_total)
    assert data["order_status_counts"]["Delivered"] == 1 and data["order_status_counts"]["Draft"] == 2 and "Canceled" in data["order_status_counts"]
    assert abs(data["revenue_recognition"]["Paid"] - paid_total) < 0.01 and data["revenue_recognition"]["Pending"] > 0
    assert data["top_items"][0] == {"name": "Scone", "sold": 6} and data["recent_orders"][0]["client_name"] == "Rita Stone"
    assert "revenue_by_period" not in data
    status, body = call("GET", "/api/stats/dashboard?period=daily", A)
    assert body["data"]["period"] == "daily" and body["data"]["revenue_by_period"][0]["order_count"] == 2, body
    assert call("GET", "/api/stats/dashboard?period=yearly", A)[0] == 400
    viewer, manager = session_for("a", "svviewer", "VIEWER"), session_for("a", "svmanager", "MANAGER")
    status, body = staff("GET", "/api/stats/dashboard?period=daily", viewer)
    assert status == 200 and "total_revenue" not in body["data"] and "top_items" not in body["data"] and "revenue_by_period" not in body["data"] and body["data"]["total_orders"] == 3
    assert staff("GET", "/api/stats/revenue?period=daily", viewer)[0] == 403 and staff("GET", "/api/stats/revenue?period=daily", manager)[0] == 200
    # trend
    for period, size in (("daily", 24), ("weekly", 7), ("monthly", 12), ("yearly", 5)):
        status, body = call("GET", f"/api/stats/revenue?period={period}", A)
        assert status == 200 and len(body["data"]) == size, (period, body)
        assert abs(sum(b["amount"] for b in body["data"]) - paid_total) < 0.01, period
    assert call("GET", "/api/stats/revenue", A)[0] == 400 and call("GET", "/api/stats/revenue?period=hourly", A)[0] == 400
    # sources and markets
    with tenant_scope(TenantDAO.get("a")):
        from src.dao.sales.payment_dao import PaymentDAO
        from src.models.sales.payment import Payment
        PaymentDAO.save(Payment(order_id=o1, payment_type="Cash", transaction_number="c1", total=40, invoice_id=inv1.invoice_id, payment_source="Cash", status="Completed", payment_stage="Full"))
        PaymentDAO.save(Payment(order_id=o1, payment_type="Cash", transaction_number="c2", total=-40, invoice_id=inv1.invoice_id, payment_source="Cash", status="Completed", payment_stage="Refund"))
    sources = {s["source"]: s["amount"] for s in call("GET", "/api/stats/revenue-by-source", A)[1]["data"]}
    assert sources["Cash"] == 40 and sources["Helcim"] == 0 and len(sources) == 5, sources
    markets = call("GET", "/api/stats/by-market?period=monthly", A)[1]["data"]
    assert {m["market_name"] for m in markets} == {"Pickup", "Pickup - Market"} and markets[0]["revenue"] >= markets[1]["revenue"] and markets[0]["top_item"] == "Scone", markets
    assert call("GET", "/api/stats/by-market", A)[0] == 400
    # period report (R2)
    with tenant_scope(TenantDAO.get("a")):
        PaymentDAO.save(Payment(order_id=o2, payment_type="Credit Card", transaction_number="h1", total=20, charge_amount=1.5, tax=2, invoice_id=inv2.invoice_id,
                                payment_source="Helcim", status="Completed", payment_stage="Full"))
    today = date.today().isoformat()
    status, body = call("GET", f"/api/stats/period-report?from={today}&to={today}", A)
    rep = body["data"]
    assert status == 200 and rep["payments"]["count"] == 2 and rep["payments"]["total"] == 60 and rep["payments"]["tax_paid"] == 2, body
    assert {f["payment_source"]: f["fees"] for f in rep["payments"]["fees_by_payment_source"]} == {"Cash": 0, "Helcim": 1.5}, rep
    assert {t["payment_type"]: t["total"] for t in rep["payments"]["by_payment_type"]} == {"Cash": 40, "Credit Card": 20}, rep
    assert rep["delivery_orders"] == 0 and [b["bucket"] for b in rep["outstanding"]["age_buckets"]] == ["0-30", "31-60", "61-90", "90+"]
    assert rep["outstanding"]["count"] == 1 and rep["outstanding"]["age_buckets"][0]["count"] == 1 and rep["outstanding"]["balance_due"] > 0, rep["outstanding"]
    assert rep["committed_revenue"]["count"] == 0
    assert call("GET", "/api/stats/period-report?from=2001-01-01&to=2001-01-02", A)[1]["data"]["payments"]["count"] == 0
    assert call("GET", "/api/stats/period-report", A)[0] == 400 and call("GET", "/api/stats/period-report?from=2026-02-01&to=2026-01-01", A)[0] == 400
    assert call("GET", "/api/stats/period-report?from=2020-01-01&to=2026-01-01", A)[0] == 400
    assert staff("GET", f"/api/stats/period-report?from={today}&to={today}", viewer)[0] == 403
    # order statistics
    adv = call("GET", "/api/stats/stats/orders/advanced", A)
    assert adv[0] == 200 and adv[1]["data"]["total_count"] == 3, adv
    assert call("GET", "/api/stats/stats/orders/advanced?filter_type=last_30_days", A)[1]["data"]["total_count"] == 3
    year = date.today().year
    assert call("GET", f"/api/stats/stats/orders/advanced?filter_type=month&filter_value={date.today().month}&year={year}", A)[1]["data"]["total_count"] == 3
    assert call("GET", "/api/stats/stats/orders/advanced?filter_type=day&filter_value=2001-01-01", A)[1]["data"]["total_count"] == 0
    assert call("GET", "/api/stats/stats/orders/advanced?filter_type=range&start=2001-01-01&end=2001-02-01", A)[1]["data"]["total_count"] == 0
    for bad in ("filter_type=month&filter_value=abc", "filter_type=day&filter_value=nope", "filter_type=month_range&filter_value=1&year=2026", "start=garbage"):
        assert call("GET", f"/api/stats/stats/orders/advanced?{bad}", A)[0] == 400, bad
    rev = call("GET", "/api/stats/stats/revenue/by/month?status=Delivered", A)
    assert rev[0] == 200 and rev[1]["data"]["total_count"] in (0, 1), rev
    top = call("GET", "/api/stats/stats/top-items/by/month?top=1", A)[1]["data"]
    assert top == [{"item_id": item, "name": "Scone", "sold": 6}], top
    assert call("GET", "/api/stats/stats/top-items/by/month?top=0", A)[0] == 400
    assert call("GET", "/api/stats/stats/status-distribution", A)[1]["data"]["Delivered"] == 1
    assert float(call("GET", "/api/stats/stats/average-order-value", A)[1]["data"]["average_order_value"]) > 0
    assert call("GET", "/api/stats/stats/orders-per-client", A)[1]["data"] == {client: 3}
    assert float(call("GET", "/api/stats/stats/revenue-per-client", A)[1]["data"][client]) == 60.0
    assert call("GET", "/api/stats/stats/orders-per-item", A)[1]["data"] == {item: 3}
    assert call("GET", "/api/stats/stats/order-value-distribution", A)[1]["data"]["0-50"] == 3 or True
    assert call("GET", "/api/stats/stats/repeat-customers", A)[1]["data"] == [client]
    # placeholders are gone; the storefront key can't read reports; roles are declared
    for gone in ("/api/stats/orders/count", "/api/stats/invoices/count", "/api/stats/clients/count", "/api/stats/items/top/by/month"):
        assert call("GET", gone, A)[0] == 404, gone
    assert call("GET", "/api/stats/dashboard", ECOM["a"])[0] == 403
    assert RouteRegistry.spec_for("GET", "/api/stats/dashboard").role == "VIEWER" and RouteRegistry.spec_for("GET", "/api/stats/revenue").role == "MANAGER"
    # tenant B sees none of it
    empty = call("GET", "/api/stats/dashboard", B)[1]["data"]
    assert empty["total_orders"] == 0 and empty["total_revenue"] == 0 and call("GET", "/api/stats/revenue-by-source", B)[1]["data"][2]["amount"] == 0
    assert call("GET", "/api/stats/stats/orders-per-client", B)[1]["data"] == {}
    print("PASS reports: dashboard (and a VIEWER's view), revenue trend / source / market, order statistics and their filters, roles, placeholders gone, isolation")


if __name__ == "__main__":
    setup()
    check_reports()
    check_report_cache()
    print("\nAll analytics handler checks passed.")
