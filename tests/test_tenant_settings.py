"""
Tenant settings and branding checks (docs/MULTI_TENANCY_ROADMAP.md, Phase 2 exit criteria).

Offline, on moto (requirements-dev.txt). Run directly:

    python3 tests/test_tenant_settings.py

Tenants:
  A  own verified sender, 15% tax, store in Moncton, order prefix AA
  B  shared platform sender, 14% tax, store in Halifax, order prefix BB
  C  complete settings but its own sender is NOT verified
  D  no settings at all
"""
import asyncio
import os
import re
import sys
import time
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, ".")
# Handlers not yet ported are unmounted in the real manifest; these suites keep exercising them.
os.environ.setdefault("ROUTE_MANIFEST_PATH", "tests/route_manifest_full.json")
os.environ.update(
    ENVIRONMENT="production",
    AWS_REGION="ca-central-1",
    AWS_DEFAULT_REGION="ca-central-1",
    AWS_ACCESS_KEY_ID="testing",
    AWS_SECRET_ACCESS_KEY="testing",
    TABLE_PREFIX="nh_test_",
    X_API_KEY_PLATFORM="platform-test-key",
    SES_SHARED_SENDER="noreply@platform.test",
    ORDER_LINK_TOKEN_SECRET="order-link-master",
    PAY_LINK_TOKEN_SECRET="pay-link-master",
)

from moto import mock_aws  # noqa: E402

mock = mock_aws()
mock.start()

import boto3  # noqa: E402

from src.business_logic.tenant.db_setup import DbSetup  # noqa: E402
from quart_app import app  # noqa: E402
from src.business_logic.sales.order_logic import OrderLogic  # noqa: E402
from src.config.tenant_settings import current_settings  # noqa: E402
from src.exceptions import TenantSettingsError  # noqa: E402
from src.models.tenant.tenant_settings import TaxSettings, TenantSettings  # noqa: E402
from src.dao.customer.inquiry_dao import InquiryDAO  # noqa: E402
from src.dao.catalog.item_dao import ItemDAO  # noqa: E402
from src.dao.tenant.tenant_api_key_dao import TenantApiKeyDAO  # noqa: E402
from src.business_logic.tenant.branding_logic import BrandingLogic  # noqa: E402
from src.dao.tenant.tenant_dao import TenantDAO  # noqa: E402
from src.email_template.order_confirmation import generate_order_confirmation_email  # noqa: E402
from src.models.constants import ItemStatus  # noqa: E402
from src.models.catalog.item import Item  # noqa: E402
from src.models.sales.order import Order, OrderItem  # noqa: E402
from src.models.tenant.tenant import Tenant  # noqa: E402
from src.services.email_service import EmailService, resolve_sender  # noqa: E402
from src.core.security import access_control, pay_link_access_control  # noqa: E402
from src.utils.tenant_context import tenant_scope  # noqa: E402


def settings(name, email, city, lat, lon, rate, prefix, color, sender=None, verified=False):
    s = {
        "store": {
            "name": name, "email": email, "phone": "+1-555-0100",
            "address": {"street_name": "1 Main St", "city": city, "state": "",
                        "postal_code": "X0X 0X0", "country": "Canada",
                        "latitude": lat, "longitude": lon},
        },
        "tax": {"rate": rate},
        "delivery": {"base_price": "6.00", "per_km_price": "1.00", "max_distance_km": "500"},
        "order_number_prefix": prefix,
    }
    if sender:
        s["email"] = {"sender": sender, "sender_verified": verified}
    return s


TENANTS = {
    "a": settings("Acme Bakery", "hi@acme.test", "Moncton", "46.0878", "-64.7782", "0.15", "AA", "#aa0000",
                  sender="orders@acme.test", verified=True),
    "b": settings("Bluenose Cakes", "hello@bluenose.test", "Halifax", "44.6488", "-63.5752", "0.14", "BB", "#0000bb"),
    "c": settings("Cedar Sweets", "hi@cedar.test", "Fredericton", "45.9636", "-66.6431", "0.15", "CC", "#00cc00",
                  sender="orders@cedar.test", verified=False),
    "d": {},
}
T = {}
KEYS = {}
BRAND_COLORS = {"a": "#aa0000", "b": "#0000bb", "c": "#00cc00"}


def run(coro):
    return asyncio.run(coro)


def setup():
    assert not DbSetup.setup_all_tables()["errors"]  # once per environment, shared by all tenants
    for tid, s in TENANTS.items():
        tenant = Tenant(tenant_id=tid, name=tid.upper(), settings=s)
        TenantDAO.create(tenant)
        if tid in BRAND_COLORS:   # branding is its own record, written by an operator
            with tenant_scope(TenantDAO.get_fresh(tid)) as scoped:
                BrandingLogic.apply(scoped, {"primary_color": BRAND_COLORS[tid]})
        T[tid] = TenantDAO.get(tid)
        KEYS[tid], _ = TenantApiKeyDAO.issue(tid, "admin", label="test")
        KEYS[(tid, "ecom")], _ = TenantApiKeyDAO.issue(tid, "ecom", label="test")
    ses = boto3.client("ses", region_name="ca-central-1")
    ses.verify_email_identity(EmailAddress="orders@acme.test")
    ses.verify_email_identity(EmailAddress="noreply@platform.test")


# ── exit criterion 1: nothing tenant-specific in config.py or the templates ──
def check_no_tenant_values_in_code():
    config_src = Path("src/config/config.py").read_text()
    for key in ("NB_TAX_RATE", "STORE_ADDRESS", "STORE_EMAIL", "STORE_NAME", "DELIVERY_PRICING",
                "TIP_TAXABLE", "DELIVERY_TAXABLE", "SES_SOURCE_EMAIL", "CUSTOM_PRODUCT_SUBJECT",
                "SEND_ORDER_CONFIRMATION_EMAIL", "SEND_ORDER_UPDATE_EMAIL", "ORDER_NUMBER_TENANT_PREFIX"):
        assert f'"{key}"' not in config_src, f"{key} is still in config.py"
    sv = re.compile(r"sweet|vanilla|506-898|#(b5581a|2d6a4f|3a2e28|b5451b|b5477a)", re.I)
    for path in Path("src/email_template").glob("*.py"):
        assert not sv.search(path.read_text()), f"Sweet Vanilla value left in {path}"
    print("PASS check_no_tenant_values_in_code")


def check_typed_model():
    # Stored as a typed object on the Tenant, not a dict
    a = TenantDAO.get("a")
    assert isinstance(a.settings, TenantSettings)
    assert a.settings.tax.rate == Decimal("0.15") and a.settings.store.address.city == "Moncton"
    assert a.settings.email.sender == "orders@acme.test" and a.settings.email.sender_verified is True
    # Defaults for fields the tenant didn't set
    assert a.settings.delivery.default_price == Decimal("15.00")
    assert a.settings.email.send_order_confirmation is True and a.settings.urls.shop is None
    # Console request defaults (owner decisions 2.8, 2.11)
    assert (a.settings.locale.timezone, a.settings.locale.currency, a.settings.locale.country) == ("UTC", "CAD", "CA")
    assert a.settings.locale.locales == ["en-CA"]
    assert not hasattr(a.settings, "branding")  # branding is its own record (tests/test_tenant_branding.py)
    f = a.settings.features
    assert (f.customization, f.partial_payment, f.store_credit, f.sort_order, f.order_self_service_mode) == (
        True, False, False, True, "pay_only")
    assert a.settings.partial_payment.schedule == [Decimal("30"), Decimal("30"), Decimal("40")]
    assert a.settings.links.order_view_expiry_seconds == 604800 and a.settings.board.default_window_days == 60
    assert a.settings.markets.default_country == "Canada" and a.settings.payments.gateways == []
    # orders_group falls back to the store's contact email
    assert a.settings.internal_orders_email() == "hi@acme.test"
    # Round trip through to_dict / from_dict
    assert TenantSettings.from_dict(a.settings.to_dict()).to_dict() == a.settings.to_dict()
    # A required field that isn't set raises when read, with its path
    try:
        TaxSettings().rate
        raise AssertionError("a missing required field must raise")
    except TenantSettingsError as e:
        assert "tax.rate" in str(e)
    print("PASS check_typed_model")


def check_validation():
    assert TenantSettings.validate(TENANTS["a"]) == []
    errors = TenantSettings.validate({"store": {"nme": "x"}, "locale": {"currency": "cad"}})
    assert "store.nme: unknown setting" in errors
    assert any(e.startswith("locale.currency:") for e in errors)
    assert "tax.rate: required" in errors and "store.address.latitude: required" in errors
    assert TenantSettings.validate({"store": {"name": "<b>x</b>"}}, require_complete=False)
    assert TenantSettings.validate({"tax": {"rate": "1.5"}}, require_complete=False)
    good = {
        "locale": {"timezone": "America/Halifax", "locales": ["fr-CA", "en-CA"], "currency": "CAD", "country": "CA"},
        "features": {"partial_payment": True, "order_self_service_mode": "full_self_service"},
        "partial_payment": {"schedule": [50, 50], "min_deposit_percent": 25},
        "links": {"pay_link_expiry_seconds": 86400},
        "board": {"swimlane_mode": "pickup_delivery", "default_window_days": 30},
        "payments": {"gateways": ["square"], "square_environment": "sandbox"},
        "email": {"orders_group": "orders@acme.test", "prep_group": "kitchen@acme.test"},
    }
    assert TenantSettings.validate(good, require_complete=False) == []
    bad = {
        "locale": {"timezone": "Mars/Olympus", "currency": "cad", "locales": "en-CA"},
        "features": {"order_self_service_mode": "everything", "loyalty": True},
        "partial_payment": {"schedule": [30, 30], "min_deposit_percent": 120},
        "links": {"order_view_expiry_seconds": 10 ** 9},
        "board": {"default_window_days": 1.5},
        "payments": {"gateways": ["stripe"]},
    }
    errors = TenantSettings.validate(bad, require_complete=False)
    for path in ("locale.timezone", "locale.currency", "locale.locales", "features.order_self_service_mode",
                 "features.loyalty", "partial_payment.schedule", "partial_payment.min_deposit_percent",
                 "links.order_view_expiry_seconds", "board.default_window_days", "payments.gateways"):
        assert any(e.startswith(path + ":") for e in errors), (path, errors)
    # sharing groups needs customization on (absent counts as on, the default)
    assert TenantSettings.validate({"features": {"shared_customization_groups": True, "customization": False}}, require_complete=False)
    assert TenantSettings.validate({"features": {"shared_customization_groups": "true", "customization": "false"}}, require_complete=False)
    assert TenantSettings.validate({"features": {"shared_customization_groups": True}}, require_complete=False) == []
    assert TenantSettings.validate({"features": {"shared_customization_groups": False, "customization": False}}, require_complete=False) == []
    print("PASS check_validation")


# ── exit criterion 2: separate summaries, numbers, delivery and emails ──────
def summary_for(tid):
    with tenant_scope(T[tid]):
        item = Item(name="Cake", sku=f"CAKE-{tid}", category_id="categories_x", price="100.00", is_taxable=True, status=ItemStatus.ACTIVE)
        ItemDAO.save(item)
        order = Order(client_id="c1", status="Draft", delivery_address=None, delivery_method="Pickup",
                      orderItems=[OrderItem(item_id=item.item_id, quantity=1, price="100.00", is_taxable=True)])
        return order, run(OrderLogic.calculate_order_summary(order))


def check_separate_calculations():
    order_a, sum_a = summary_for("a")
    order_b, sum_b = summary_for("b")
    assert str(sum_a["tax"]) == "15.00" and str(sum_b["tax"]) == "14.00", (sum_a["tax"], sum_b["tax"])
    assert order_a.order_number.startswith("AA-") and order_b.order_number.startswith("BB-")

    # Invoice numbers use the same per-tenant format (they used to be
    # "INV-<unix seconds>", set by InvoiceLogic; Phase 3 record 3.D9).
    from src.dao.sales.order_dao import OrderDAO

    async def create_invoice(tid, order_id):
        response = await app.test_client().post("/api/invoices/create",
                                                headers={"X-API-KEY": KEYS[tid]}, json={"order_id": order_id})
        return response.status_code, (await response.get_json()).get("data")

    for tid, order, prefix in (("a", order_a, "AA-"), ("b", order_b, "BB-")):
        with tenant_scope(T[tid]):
            OrderDAO.save(order)
        status, invoice = run(create_invoice(tid, order.order_id))
        assert status in (200, 201), (status, invoice)
        number = invoice["invoice_number"]
        assert number.startswith(prefix) and len(number.split("-")) == 3, number

    # Same destination (A's store), priced from each tenant's own store.
    dest = {"latitude": 46.0878, "longitude": -64.7782}
    with tenant_scope(T["a"]):
        price_a = run(OrderLogic._calculate_delivery_price(dest))
    with tenant_scope(T["b"]):
        price_b = run(OrderLogic._calculate_delivery_price(dest))
    assert price_a == 6.0, price_a          # 0 km from A's store: base price
    assert price_b > 150, price_b           # ~200 km from B's store
    print("PASS check_separate_calculations")


def check_separate_emails():
    with tenant_scope(T["a"]):
        from_a, reply_a = resolve_sender()
        plain_a, html_a = generate_order_confirmation_email({"order": {}, "client": {}, "summary": {"items": []}})
    from src.exceptions import SenderUnavailableError
    with tenant_scope(T["b"]):                       # no own sender: customer mail is refused, never sent from the shared sender
        try:
            resolve_sender()
        except SenderUnavailableError as e:
            assert "never uses the shared sender" in str(e)
        else:
            raise AssertionError("customer mail must not fall back to the shared sender")
        from_b, reply_b = resolve_sender(staff=True)  # staff sign-in mail does use it
        own = T["b"].settings.email
        own.sender, own.sender_verified = "orders@bluenose.test", False
        try:
            resolve_sender()
        except SenderUnavailableError as e:
            assert "not verified" in str(e)
        else:
            raise AssertionError("an unverified own sender must fail")
        own.sender = None
    assert from_a == "Acme Bakery <orders@acme.test>" and reply_a == "hi@acme.test", from_a
    assert from_b == "Bluenose Cakes <noreply@platform.test>" and reply_b == "hello@bluenose.test", from_b
    with tenant_scope(T["a"]):
        staff_from, staff_reply = resolve_sender(staff=True)
    assert staff_from == "Acme Bakery <noreply@platform.test>" and staff_reply == "hi@acme.test", "staff mail always leaves from the platform sender"
    assert "Acme Bakery" in html_a and "#aa0000" in html_a and "hi@acme.test" in html_a
    assert "Bluenose" not in html_a and "#0000bb" not in html_a
    print("PASS check_separate_emails")


# ── exit criterion 3: a token minted for A is refused for B ─────────────────
class _Order:
    order_id = "orders_same"
    active_order_link_exp = None


class _Invoice:
    invoice_id = "invoices_same"
    order_id = "orders_same"


def check_tokens_per_tenant():
    exp = int(time.time()) + 3600
    order = _Order()
    order.active_order_link_exp = exp
    with tenant_scope(T["a"]):
        token = access_control.mint_order_link_token(order, exp, "read")
        assert access_control._derived_order_link_scope_satisfies(order, token, "read")
        pay_a = pay_link_access_control.mint_pay_link_token(_Invoice(), exp)
    with tenant_scope(T["b"]):
        assert not access_control._derived_order_link_scope_satisfies(order, token, "read")
        assert pay_link_access_control.mint_pay_link_token(_Invoice(), exp) != pay_a

    # legacy_token_secret: signs with the raw master secret, as sw-db-lambda does
    import hashlib
    import hmac
    legacy = Tenant(tenant_id="legacy", name="L", legacy_token_secret=True)
    with tenant_scope(legacy):
        expected = hmac.new(b"order-link-master", f"orders_same:read:{exp}".encode(), hashlib.sha256).hexdigest()
        assert access_control.mint_order_link_token(order, exp, "read") == f"{exp}.read.{expected}"
    print("PASS check_tokens_per_tenant")


# ── exit criterion 4: no usable sender fails the send, not the request ──────
def check_unverified_sender():
    with tenant_scope(T["c"]):
        svc = EmailService()
        with patch.object(svc.ses_client, "send_email", side_effect=AssertionError("SES must not be called")):
            result = svc.send_email("x@example.test", "s", "body")
    assert result["success"] is False and "not verified" in result["error"], result

    body = {"first_name": "Ada", "last_name": "L", "email": "ada@example.test", "message": "Hello"}

    async def post(tid):
        response = await app.test_client().post("/api/notifications/inquiry",
                                                headers={"X-API-KEY": KEYS[tid]}, json=body)
        return response.status_code, (await response.get_json())["data"]

    status, data = run(post("c"))
    assert status == 201, (status, data)
    with tenant_scope(T["c"]):
        stored = InquiryDAO.get(data["inquiry_id"])
    assert stored.internal_email_status == "failed" and stored.customer_email_status == "failed"

    # A (verified own sender) sends; B (no own sender: the shared sender is never used for customer mail) fails.
    status, data = run(post("a"))
    assert status == 201, (status, data)
    with tenant_scope(T["a"]):
        stored = InquiryDAO.get(data["inquiry_id"])
    assert stored.internal_email_status == "sent" and stored.customer_email_status == "sent"
    status, data = run(post("b"))
    assert status == 201, (status, data)
    with tenant_scope(T["b"]):
        stored = InquiryDAO.get(data["inquiry_id"])
    assert stored.internal_email_status == "failed" and stored.customer_email_status == "failed", "no own sender: nothing is sent"
    print("PASS check_unverified_sender")


def check_missing_required_setting():
    with tenant_scope(T["d"]):
        for read in (lambda: current_settings().tax.rate, lambda: OrderLogic.calculate_tax("10")):
            try:
                read()
            except TenantSettingsError:
                continue
            raise AssertionError("a missing required setting must raise, not fall back")
        # optional keys still fall back to platform defaults
        assert current_settings().delivery.base_price == Decimal("6.00")
        assert current_settings().order_number_prefix == "NH"
        # D has no store.name: sending fails cleanly instead of raising
        assert EmailService().send_email("x@example.test", "s", "b")["success"] is False
    print("PASS check_missing_required_setting")


def check_settings_script():
    import argparse
    import importlib.util
    import json
    import tempfile
    spec = importlib.util.spec_from_file_location("tenant_settings_script", "scripts/tenant_settings.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)

    def set_from(update, tenant_id="a"):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
            json.dump(update, fh)
        script.cmd_set(TenantDAO.get(tenant_id), argparse.Namespace(file=fh.name, replace=False, accept_cache_risk=None))

    # merge keeps other keys; changing the sender resets its verification
    set_from({"email": {"sender": "billing@acme.test"}, "tax": {"rate": 0.13}})
    a = TenantDAO.get("a")
    assert a.settings.email.sender_verified is False
    assert a.settings.store.name == "Acme Bakery" and a.settings.tax.rate == Decimal("0.13")
    # invalid values, unknown keys and a hand-set sender_verified are refused without writing
    for bad in ({"branding": {"primary_color": "red"}}, {"stor": {}}, {"email": {"sender_verified": True}}):
        try:
            set_from(bad)
            raise AssertionError(f"{bad} was accepted")
        except SystemExit:
            pass
    assert TenantDAO.get("a").settings.to_dict() == a.settings.to_dict()
    print("PASS check_settings_script")


def _status(method, path, key):
    async def go():
        response = await app.test_client().open(path, method=method, headers={"X-API-KEY": key})
        return response.status_code
    return run(go())


def _set_settings(tid, update):
    tenant = TenantDAO.get(tid)
    data = tenant.settings.to_dict()
    data.update(update)
    assert not TenantSettings.validate(data, require_complete=False), TenantSettings.validate(data, require_complete=False)
    tenant.settings = TenantSettings.from_dict(data)
    TenantDAO.save(tenant)  # invalidates the cached tenant in this container
    T[tid] = TenantDAO.get(tid)


def check_ecom_routes_per_tenant():
    # Default for both tenants: categories list yes, clients list no.
    for tid in ("a", "b"):
        assert _status("GET", "/api/categories/list", KEYS[(tid, "ecom")]) == 200
        assert _status("GET", "/api/clients/list", KEYS[(tid, "ecom")]) == 403
    # A turns a default route off and opens one of its own.
    _set_settings("a", {"api_access": {
        "ecom_deny": [{"method": "GET", "rule": "/api/categories/list"}],
        "ecom_allow": [{"method": "get", "rule": "/api/clients/list"}],
    }})
    assert T["a"].settings.api_access.ecom_allow[0].method == "GET", "method normalized"
    assert _status("GET", "/api/categories/list", KEYS[("a", "ecom")]) == 403, "denied for A"
    assert _status("GET", "/api/clients/list", KEYS[("a", "ecom")]) == 200, "allowed for A"
    assert _status("GET", "/api/categories/list", KEYS[("b", "ecom")]) == 200, "B unaffected"
    assert _status("GET", "/api/clients/list", KEYS[("b", "ecom")]) == 403, "B unaffected"
    assert _status("GET", "/api/categories/list", KEYS["a"]) == 200, "admin key unaffected"

    # Never-allowed routes can't be granted, and are dropped even if stored anyway.
    for route in ({"method": "GET", "rule": "/api/pay-link/<invoice_id>/token"},
                  {"method": "GET", "rule": "/api/orders/<order_id>/link-token"},
                  {"method": "POST", "rule": "/api/setup-db"},
                  {"method": "POST", "rule": "/api/users/create"},
                  {"method": "POST", "rule": "/api/platform/tenants"}):
        errors = TenantSettings.validate({"api_access": {"ecom_allow": [route]}}, require_complete=False)
        assert errors and "can never be opened" in errors[0], (route, errors)
    for bad in ({"method": "TRACE", "rule": "/api/items/list"}, {"method": "GET", "rule": "items/list"},
                {"method": "GET", "rule": "/api/x", "extra": 1}):
        assert TenantSettings.validate({"api_access": {"ecom_allow": [bad]}}, require_complete=False), bad
    from src.models.tenant.tenant_settings import ApiAccessSettings, EcomRoute
    smuggled = ApiAccessSettings(ecom_allow=[EcomRoute("POST", "/api/setup-db")])
    assert ("POST", "/api/setup-db") not in smuggled.ecom_routes(set()), "runtime filter"
    _set_settings("a", {"api_access": {}})
    print("PASS check_ecom_routes_per_tenant")


def check_cache_ttl_per_tenant():
    import argparse
    import importlib.util
    import json
    import tempfile
    from src.dao.catalog.category_dao import CategoryDAO
    from src.dao.catalog.item_dao import ItemDAO
    from src.models.catalog.category import Category
    from src.models.tenant.tenant_settings import CacheSettings
    from src.services import cache as _cache

    # Default: 60 s, explicit on the model.
    assert CacheSettings().default_ttl == 60 and CacheSettings().ttl_for("Items") == 60
    assert TenantDAO.get("a").settings.cache.ttl_for("Markets") == 60
    for bad in ({"items_ttl": -1}, {"items_ttl": 86401}, {"items_ttl": "forever"}, {"other_ttl": 5}):
        assert TenantSettings.validate({"cache": bad}, require_complete=False), bad
    # Over 60 s needs a recorded acceptance; 60 s or less doesn't.
    errors = TenantSettings.validate({"cache": {"items_ttl": "container"}}, require_complete=False)
    assert errors and "acceptance" in errors[0], errors
    assert not TenantSettings.validate({"cache": {"items_ttl": 30}}, require_complete=False)
    # Stored without acceptance anyway (validation bypassed): falls back to 60 s.
    assert CacheSettings(items_ttl="container").ttl_for("Items") == 60

    # Onboarding through the script.
    spec = importlib.util.spec_from_file_location("tenant_settings_script", "scripts/tenant_settings.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)

    def set_from(update, accept=None):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
            json.dump(update, fh)
        script.cmd_set(TenantDAO.get("b"), argparse.Namespace(file=fh.name, replace=False, accept_cache_risk=accept))

    before = TenantDAO.get("b").settings.to_dict()
    for bad, accept in (({"cache": {"items_ttl": "container"}}, None),               # no acceptance
                        ({"cache": {"long_ttl_accepted_by": "me"}}, None),            # forged in the file
                        ({"cache": {"items_ttl": 300, "long_ttl_accepted_at": "2026-12-07T00:00:00"}}, "x")):
        try:
            set_from(bad, accept)
            raise AssertionError(f"{bad} was saved")
        except SystemExit:
            pass
    assert TenantDAO.get("b").settings.to_dict() == before, "nothing written"

    set_from({"cache": {"items_ttl": "container", "categories_ttl": 0}}, accept="Bea Owner, bea@bluenose.test")
    cache_b = TenantDAO.get("b").settings.cache
    assert cache_b.long_ttl_accepted_by == "Bea Owner, bea@bluenose.test" and cache_b.long_ttl_accepted_at
    assert cache_b.ttl_for("Items") == "container" and cache_b.ttl_for("Categories") == 0
    # Unrelated edits keep the acceptance; raising a TTL again needs a new one.
    set_from({"delivery": {"base_price": "7.00"}})
    assert TenantDAO.get("b").settings.cache.long_ttl_accepted()
    try:
        set_from({"cache": {"markets_ttl": 3600}})
        raise AssertionError("changed long TTLs without a new acceptance")
    except SystemExit:
        pass
    T["b"] = TenantDAO.get("b")

    _cache.clear()
    with tenant_scope(T["b"]):
        item = Item(name="Cake", price="10.00", sku="CAKE-B", status=ItemStatus.ACTIVE)
        ItemDAO.create(item)
        ItemDAO.get(item.item_id)
        cat = Category(name="Cakes")
        CategoryDAO.create(cat)
        CategoryDAO.get(cat.category_id)
    assert _cache.default_cache._stores["b"][f"nh_test_Items:{item.item_id}"][1] == float("inf"), "kept for the container"
    assert f"nh_test_Categories:{cat.category_id}" not in _cache.default_cache._stores["b"], "ttl 0: not cached"
    # Tenant A keeps the 60 s default; the Tenants table always uses the platform TTL.
    with tenant_scope(T["a"]):
        a_item = Item(name="Bun", price="2.00", sku="BUN-A", status=ItemStatus.ACTIVE)
        ItemDAO.create(a_item)
        ItemDAO.get(a_item.item_id)
    assert _cache.default_cache._stores["a"][f"nh_test_Items:{a_item.item_id}"][1] != float("inf")
    _cache.clear()
    TenantDAO.get("b")
    assert _cache.default_cache._stores[_cache.PLATFORM_OWNER]["nh_test_Tenants:b"][1] != float("inf"), "platform table not extended"
    print("PASS check_cache_ttl_per_tenant")


if __name__ == "__main__":
    try:
        setup()
        check_no_tenant_values_in_code()
        check_typed_model()
        check_validation()
        check_separate_calculations()
        check_separate_emails()
        check_tokens_per_tenant()
        check_unverified_sender()
        check_missing_required_setting()
        check_settings_script()
        check_ecom_routes_per_tenant()
        check_cache_ttl_per_tenant()
        print("\nAll tenant settings checks passed.")
    finally:
        mock.stop()
