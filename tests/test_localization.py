"""
Localization checks (docs/multi-tenancy/PHASE_05_LOCALIZATION.md, exit criteria).

Offline, on moto. Run directly:

    python3 tests/test_localization.py

Tenants (all store in Moncton, NB, Canada):
  qc   home NB 15%; ships to QC (GST 5% + QST 9.975%) and ON (HST 13%); fr-CA + en-CA, CAD
  on   Ontario-style: home components HST 13%, English only, USD
  fr   French only, EUR
  world  ships internationally (confirmed), no regional table
  plain  single 15% rate, no regional table (the Sweet Vanilla shape)
"""
import asyncio
import os
import sys
from decimal import Decimal

sys.path.insert(0, ".")
os.environ.setdefault("ROUTE_MANIFEST_PATH", "tests/route_manifest_full.json")
os.environ.update(
    ENVIRONMENT="production", AWS_REGION="ca-central-1", AWS_DEFAULT_REGION="ca-central-1",
    AWS_ACCESS_KEY_ID="testing", AWS_SECRET_ACCESS_KEY="testing", TABLE_PREFIX="nh_test_",
    X_API_KEY_PLATFORM="platform-test-key", SES_SHARED_SENDER="noreply@platform.test",
    ORDER_LINK_TOKEN_SECRET="order-link-master", PAY_LINK_TOKEN_SECRET="pay-link-master",
)

from moto import mock_aws  # noqa: E402

mock = mock_aws()
mock.start()

from src.business_logic.sales.order_service import OrderService  # noqa: E402
from src.business_logic.tenant.db_setup import DbSetup  # noqa: E402
from quart_app import app  # noqa: E402,F401
from src.business_logic.sales.invoice_logic import InvoiceLogic  # noqa: E402
from src.business_logic.sales.order_logic import OrderLogic  # noqa: E402
from src.dao.catalog.item_dao import ItemDAO  # noqa: E402
from src.dao.sales.order_dao import OrderDAO  # noqa: E402
from src.dao.tenant.tenant_dao import TenantDAO  # noqa: E402
from src.email_template.order_confirmation import generate_order_confirmation_email  # noqa: E402
from src.email_template.order_updated import generate_order_update_email  # noqa: E402
from src.exceptions import TaxRegionError  # noqa: E402
from src.models.constants import ItemStatus  # noqa: E402
from src.models.sales.invoice import Invoice  # noqa: E402
from src.models.catalog.item import Item  # noqa: E402
from src.models.sales.order import Order, OrderItem  # noqa: E402
from src.models.tenant.tenant import Tenant  # noqa: E402
from src.models.tenant.tenant_settings import TenantSettings  # noqa: E402
from src.utils.money import format_money  # noqa: E402
from src.utils.tenant_context import tenant_scope  # noqa: E402


def base(name, tax, locale):
    return {
        "store": {"name": name, "email": f"hi@{name.lower()}.test", "phone": "+1-555-0100",
                  "address": {"street_name": "1 Main St", "city": "Moncton", "state": "NB",
                              "postal_code": "E1C 1A1", "country": "Canada",
                              "latitude": "46.0878", "longitude": "-64.7782"}},
        "tax": tax,
        "email": {"sender": f"orders@{name.lower()}.test"},     # required: customer mail never uses the shared sender
        "delivery": {"base_price": "6.00", "per_km_price": "0", "max_distance_km": "5000"},
        "locale": locale,
    }


TENANTS = {
    "qc": base("Qc", {"rate": "0.15", "name": "HST", "regions": [
        {"region": "QC", "components": [{"name": "GST", "rate": "0.05"}, {"name": "QST", "rate": "0.09975"}]},
        {"region": "ON", "components": [{"name": "HST", "rate": "0.13"}]}],
        "delivery_taxable": True}, {"locales": ["fr-CA", "en-CA"], "currency": "CAD"}),
    "on": base("On", {"components": [{"name": "HST", "rate": "0.13"}]}, {"locales": ["en-CA"], "currency": "USD"}),
    "fr": base("Fr", {"rate": "0.20", "name": "TVA"}, {"locales": ["fr-FR"], "currency": "EUR", "country": "FR"}),
    "world": base("World", {"rate": "0.15", "ships_internationally": True, "international_no_tax_confirmed": True},
                  {"locales": ["en-CA"]}),
    "plain": base("Plain", {"rate": "0.15"}, {"locales": ["fr-CA", "en-CA"]}),
}
T = {}


def run(coro):
    return asyncio.run(coro)


def setup():
    assert not DbSetup.setup_all_tables()["errors"]
    for tid, s in TENANTS.items():
        TenantDAO.create(Tenant(tenant_id=tid, name=tid.upper(), settings=s))
        T[tid] = TenantDAO.get(tid)


def address(country="Canada", province="NB"):
    return {"street_name": "Rue X", "civic_number": "5", "town": "Town", "postal_code": "X1X 1X1",
            "province": province, "country": country, "latitude": "46.1", "longitude": "-64.8"}


def order_for(tid, province=None, country="Canada", **order_kwargs):
    """A saved order of one $100 taxable cake, pickup or delivered to the given place."""
    with tenant_scope(T[tid]):
        item = Item(name="Cake", sku=f"CAKE-{tid}", category_id="categories_x", price="100.00",
                    is_taxable=True, status=ItemStatus.ACTIVE)
        ItemDAO.save(item)
        delivery = province is not None or country != "Canada"
        order = Order(client_id="c1", status="Draft", delivery_method="Delivery" if delivery else "Pickup",
                      delivery_address=address(country, province or "NB") if delivery else None,
                      orderItems=[OrderItem(item_id=item.item_id, quantity=1, price="100.00", is_taxable=True)],
                      **order_kwargs)
        OrderDAO.save(order)
        return order


def summary(tid, order):
    with tenant_scope(T[tid]):
        return run(OrderLogic.calculate_order_summary(order))


def amounts(s):
    return {t["name"]: str(t["amount"]) for t in s["taxes"]}


def check_validation():
    assert TenantSettings.validate(TENANTS["qc"]) == []
    err = TenantSettings.validate({"tax": {"ships_internationally": True}}, require_complete=False)
    assert any(e.startswith("tax.international_no_tax_confirmed") for e in err), err
    assert TenantSettings.validate({"tax": {"ships_internationally": True, "international_no_tax_confirmed": True}},
                                   require_complete=False) == []
    err = TenantSettings.validate({"tax": {"regions": [{"region": "QC", "components": [{"name": "GST", "rate": "0.05"}]},
                                                       {"region": "Quebec", "components": [{"name": "X", "rate": "0.1"}]}]}},
                                  require_complete=False)
    assert any("listed twice" in e for e in err), err
    assert TenantSettings.validate({"tax": {"regions": [{"region": "QC", "components": []}]}}, require_complete=False)
    assert TenantSettings.validate({"tax": {"components": [{"name": "GST", "rate": "2"}]}}, require_complete=False)
    assert TenantSettings.validate({"locale": {"locales": ["de-DE"]}}, require_complete=False)
    assert TenantSettings.validate({"locale": {"locales": ["fr-CA", "en-US"]}}, require_complete=False) == []
    # a tenant with components needs no single rate; without either it's required
    assert "tax.rate: required" not in TenantSettings.validate({"tax": {"components": [{"name": "HST", "rate": "0.13"}]}})
    assert "tax.rate: required" in TenantSettings.validate({"tax": {}})
    # round trip keeps the regional table
    again = TenantSettings.from_dict(TENANTS["qc"]).to_dict()
    assert again["tax"]["regions"][0]["components"][1]["rate"] == Decimal("0.09975")
    print("PASS check_validation")


def check_home_and_regions():
    # Pickup is taxed in the store's own region
    s = summary("qc", order_for("qc"))
    assert amounts(s) == {"HST": "15.00"} and str(s["tax"]) == "15.00" and s["currency"] == "CAD"
    # Delivery to Quebec: two taxes, each rounded to the cent; tax is their sum
    s = summary("qc", order_for("qc", province="QC"))
    cake = next(i for i in s["items"] if i["item_id"] != "delivery")
    assert {t["name"]: str(t["amount"]) for t in cake["taxes"]} == {"GST": "5.00", "QST": "9.98"}, cake["taxes"]
    assert str(cake["tax"]) == "14.98"
    # The delivery line (taxable for this tenant, $6.00) is taxed at the destination's rate as well, line by line:
    # 0.30 GST + 0.60 QST on top of the cake's 5.00 + 9.98
    line = next(i for i in s["items"] if i["item_id"] == "delivery")
    assert {t["name"]: str(t["amount"]) for t in line["taxes"]} == {"GST": "0.30", "QST": "0.60"}, line["taxes"]
    assert amounts(s) == {"GST": "5.30", "QST": "10.58"} and str(s["tax"]) == "15.88"
    assert str(s["tax"]) == str(sum(Decimal(str(t["amount"])) for t in s["taxes"]))
    # Province written out, or in lower case
    for written in ("Quebec", "Québec", "qc"):
        assert amounts(summary("qc", order_for("qc", province=written)))["GST"] == "5.30", written
    # Ontario, and the home province itself
    assert str(summary("qc", order_for("qc", province="ON"))["taxes"][0]["rate"]) == "0.13"
    assert amounts(summary("qc", order_for("qc", province="New Brunswick")))["HST"] == "15.90"  # 15% of 100 + the $6 delivery
    # A province the tenant hasn't set a rate for is refused
    try:
        summary("qc", order_for("qc", province="BC"))
        raise AssertionError("an unlisted province must be refused")
    except TaxRegionError as e:
        assert e.status == 422 and isinstance(e, ValueError)
    # Several components at home (Ontario-style tenant), no regional table
    s = summary("on", order_for("on"))
    assert amounts(s) == {"HST": "13.00"} and s["currency"] == "USD"
    # A tenant without a regional table taxes every in-country delivery at the home rate (Sweet Vanilla shape)
    s = summary("plain", order_for("plain", province="QC"))
    assert amounts(s) == {"Tax": "15.00"} and str(s["tax"]) == "15.00"
    print("PASS check_home_and_regions")


def check_international():
    # Not enabled: refused
    try:
        summary("plain", order_for("plain", province="FL", country="United States"))
        raise AssertionError("international delivery must be refused unless enabled")
    except TaxRegionError:
        pass
    # Enabled and confirmed: no tax at all, whichever country spelling
    for country in ("United States", "US", "USA"):
        s = summary("world", order_for("world", province="FL", country=country))
        assert s["taxes"] == [] and str(s["tax"]) == "0.00", country
        assert str(s["total_before_charge"]) == str(s["discounted_subtotal"])
    # Enabled without the confirmation (stored by hand, bypassing validation): still refused
    with tenant_scope(T["world"]):
        from src.utils.tenant_context import get_current_tenant
        get_current_tenant().settings.tax.international_no_tax_confirmed = False
        try:
            OrderLogic.tax_components(Order(client_id="c", status="Draft", delivery_method="Delivery",
                                            delivery_address=address("United States", "FL"), orderItems=[]))
            raise AssertionError("unconfirmed international shipping must be refused")
        except TaxRegionError:
            pass
        get_current_tenant().settings.tax.international_no_tax_confirmed = True
    print("PASS check_international")


def check_invoice():
    order = order_for("qc", province="QC")
    with tenant_scope(T["qc"]):
        data = run(InvoiceLogic.generate_invoice_data(order.order_id))
        assert [t["name"] for t in data["taxes"]] == ["GST", "QST"] and data["currency"] == "CAD"
        client = data.pop("client", None)
        invoice = Invoice.from_dict(data)
        d = invoice.to_dict()
        assert d["currency"] == "CAD" and [t["name"] for t in d["taxes"]] == ["GST", "QST"]
        assert d["taxes"][1] == {"name": "QST", "rate": "0.09975", "amount": "10.58"}
        assert [t["name"] for t in d["items"][0]["taxes"]] == ["GST", "QST"]
        # stored and read back
        from src.dao.sales.invoice_dao import InvoiceDAO
        InvoiceDAO.save(invoice)
        back = InvoiceDAO.get({"invoice_id": invoice.invoice_id}).to_dict()
        assert back["taxes"] == d["taxes"] and back["currency"] == "CAD"
        # an older invoice with neither field still loads
        old = Invoice.from_dict({**data, "taxes": None, "currency": None, "invoice_number": "OLD-1"}).to_dict()
        assert old["taxes"] == [] and old["currency"] is None
        # the order payload and the edit answer carry the same breakdown
        payload = run(OrderService.full_payload(order))
        assert payload["summary"]["taxes"][0] == {"name": "GST", "rate": "0.05", "amount": "5.30"}
        assert payload["summary"]["currency"] == "CAD"
    print("PASS check_invoice")


def email_for(tid, kind=generate_order_confirmation_email, province=None):
    order = order_for(tid, province=province)
    s = summary(tid, order)
    with tenant_scope(T[tid]):
        return kind({"order": order.to_dict(), "client": {"first_name": "Ann", "last_name": "Lee"},
                     "summary": s, "order_url": "https://shop.test/o/1"})


def check_emails():
    # Bilingual tenant, French first, CAD with $ and one combined tax row for a single tax
    plain, html = email_for("qc")
    assert "Bonjour / Hello Ann Lee" in plain and "Articles / Items" in plain and "$100.00" not in plain.replace("$115.00", "")
    assert '<html lang="fr">' in html and "Confirmation de commande &nbsp;·&nbsp; Order Confirmation" in html
    # French wording is first, English second, in every pair
    assert plain.index("COMMANDE") < plain.index("ORDER")
    # Several taxes: one row each, with the rate
    plain, html = email_for("qc", province="QC")
    assert "GST (5%)" in plain and "QST (9.975%)" in plain and "GST (5%)" in html
    # The update email follows the same rules
    plain, html = email_for("qc", generate_order_update_email)
    assert "mise à jour" in plain and "updated" in plain
    # English only, in the tenant's currency (USD keeps $)
    plain, html = email_for("on")
    assert "Hello Ann Lee" in plain and "Bonjour" not in plain and "Commande" not in html and "Items" in plain
    assert '<html lang="en">' in html and "Order Confirmation" in html and "Confirmation de commande" not in html
    # French only, euros after the amount with a decimal comma
    plain, html = email_for("fr")
    assert "Bonjour Ann Lee" in plain and "Hello" not in plain and "Items" not in plain
    assert "120,00 €" in plain and "$" not in plain and '<html lang="fr">' in html
    # No tenant-specific text leaks between tenants' emails
    assert "Qc" not in email_for("on")[0] and "On" not in email_for("fr")[0].replace("Confirmation", "")
    print("PASS check_emails")


def check_subjects_and_money():
    from src.email_template.language import Language
    assert Language(["fr-CA", "en-CA"]).t("a", "b") == "a / b"
    assert Language(["en-CA", "fr-CA"]).t("a", "b") == "b / a"
    assert Language(["fr-CA"]).t("a", "b") == "a" and Language([]).t("a", "b") == "b"
    assert format_money("250", "CAD", "en-CA") == "$250.00"
    assert format_money("1234.5", "EUR", "fr-FR") == "1 234,50 €"
    assert format_money(Decimal("-3"), "USD", "en-US") == "-$3.00"
    assert format_money("", "CAD", "en-CA") == ""
    with tenant_scope(T["fr"]):
        assert format_money("10") == "10,00 €"
        s = OrderLogic.__dict__  # noqa: F841 (free-delivery wording uses the tenant's currency)
    print("PASS check_subjects_and_money")


def check_inquiry_confirmation_language():
    from src.email_template.inquiry_confirmation import generate_inquiry_confirmation_email as inquiry
    data = {"first_name": "Ann", "message": "Bon <i>jour</i>"}
    with tenant_scope(T["qc"]):                       # bilingual, French first
        plain, html = inquiry(data)
        assert "Bonjour Ann," in plain and "Hi Ann," in plain, plain
        assert plain.index("Bonjour") < plain.index("Hi Ann") and "Nous avons bien reçu votre demande" in html
        assert "&lt;i&gt;" in html and "<i>jour</i>" not in html, "message stays escaped"
    with tenant_scope(T["on"]):                       # English only
        plain, html = inquiry(data)
        assert "Hi Ann," in plain and "Bonjour" not in plain and "Merci" not in html
    with tenant_scope(T["fr"]):                       # French only
        plain, html = inquiry(data)
        assert "Bonjour Ann," in plain and "Hi Ann" not in plain and "We received" not in html
    print("PASS check_inquiry_confirmation_language")


if __name__ == "__main__":
    setup()
    check_validation()
    check_home_and_regions()
    check_international()
    check_invoice()
    check_emails()
    check_subjects_and_money()
    check_inquiry_confirmation_language()
    print("\nAll localization checks passed.")
