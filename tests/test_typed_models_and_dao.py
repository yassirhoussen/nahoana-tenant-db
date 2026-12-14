"""
Typed models, the DAO tenant guard and the cache (Phase 2 record 2.D16; Phase 1 record 1.D13 / 1.D14).

Runs fully offline against moto's in-process DynamoDB mock. Run directly:

    python3 tests/test_typed_models_and_dao.py

Checks:
- every DAO method of a tenant table raises TenantNotSetError with no tenant;
  the platform DAOs work without one;
- a hard delete never removes another tenant's record;
- nested structures load as typed classes and round-trip through to_dict(),
  including values assigned with setattr() by the update handlers;
- the market endpoints work on a market loaded back from DynamoDB.
"""
import asyncio
import os
import sys
from datetime import date, timedelta
from decimal import Decimal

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
)

from moto import mock_aws  # noqa: E402

mock = mock_aws()
mock.start()

from quart_app import app  # noqa: E402
from src.dao.category_dao import CategoryDAO  # noqa: E402
from src.dao.client_credit_dao import ClientCreditDAO  # noqa: E402
from src.dao.client_dao import ClientDAO  # noqa: E402
from src.dao.discount_dao import DiscountDAO  # noqa: E402
from src.dao.inquiry_dao import InquiryDAO  # noqa: E402
from src.dao.invoice_dao import InvoiceDAO  # noqa: E402
from src.dao.item_dao import ItemDAO  # noqa: E402
from src.dao.market_dao import MarketDAO  # noqa: E402
from src.dao.order_dao import OrderDAO  # noqa: E402
from src.dao.pay_link_consumption_dao import PayLinkConsumptionDAO  # noqa: E402
from src.dao.payment_claim_dao import PaymentClaimDAO  # noqa: E402
from src.dao.payment_dao import PaymentDAO  # noqa: E402
from src.dao.tenant_api_key_dao import TenantApiKeyDAO  # noqa: E402
from src.dao.tenant_dao import TenantDAO  # noqa: E402
from src.dao.user_dao import UserDAO  # noqa: E402
from src.exceptions import TenantContextError, TenantMismatchError, TenantNotSetError  # noqa: E402
from src.business_logic.market_logic import generate_available_dates, active_messages as get_active_market_messages  # noqa: E402
from src.models.address import Address  # noqa: E402
from src.models.client import Client, ClientNotes  # noqa: E402
from src.models.invoice import InvoiceItem, InvoiceItemCustomization, InvoiceLineDiscount  # noqa: E402
from src.models.item import Item, ItemImage, ItemOption  # noqa: E402
from src.models.market import Market, MarketExtraDate, MarketMessage  # noqa: E402
from src.models.order import CustomizationSelection, Order, OrderItem, OrderItemCustomization  # noqa: E402
from src.models.pay_link_consumption import PayLinkConsumption  # noqa: E402
from src.models.payment_claim import PaymentClaim  # noqa: E402
from src.models.tenant import Tenant  # noqa: E402
from src.services import dynamodb_service as ds  # noqa: E402
from src.utils.db_setup import setup_all_tables  # noqa: E402
from src.utils.tenant_context import tenant_scope  # noqa: E402

TENANTS = {}
KEYS = {}
TENANT_DAOS = [
    CategoryDAO, ClientCreditDAO, ClientDAO, DiscountDAO, InquiryDAO, InvoiceDAO, ItemDAO,
    MarketDAO, OrderDAO, PayLinkConsumptionDAO, PaymentClaimDAO, PaymentDAO, UserDAO,
]


def setup():
    assert not setup_all_tables()["errors"]  # once per environment, no tenant needed
    for tid in ("a", "b"):
        tenant = Tenant(tenant_id=tid, name=f"Tenant {tid.upper()}")
        TenantDAO.create(tenant)
        TENANTS[tid] = tenant
        KEYS[tid], _ = TenantApiKeyDAO.issue(tid, "admin", label="test")


async def call(method, path, key, json=None):
    response = await app.test_client().open(path, method=method, headers={"X-API-KEY": key}, json=json)
    return response.status_code, await response.get_json()


def run(coro):
    return asyncio.run(coro)


def expect(exc, fn, label):
    try:
        fn()
    except exc:
        return
    except Exception as e:  # noqa: BLE001
        raise AssertionError(f"{label}: expected {exc.__name__}, got {type(e).__name__}: {e}")
    raise AssertionError(f"{label}: expected {exc.__name__}, nothing raised")


# ── DAO tenant guard ─────────────────────────────────────────────────────────
def check_dao_requires_tenant():
    obj = object()  # never reached: the guard runs before the argument is used
    base_calls = {
        "get": lambda d: d.get("x"),
        "batch_get": lambda d: d.batch_get(["x"]),
        "get_by_ids": lambda d: d.get_by_ids(["x"]),
        "scan": lambda d: d.scan(),
        "get_all": lambda d: d.get_all(),
        "list_page": lambda d: d.list_page(),
        "list_page_by_gsi": lambda d: d.list_page_by_gsi("Index", "k", "v"),
        "get_by_secondary_key": lambda d: d.get_by_secondary_key("Index", "k", "v"),
        "get_by_secondary_key_2": lambda d: d.get_by_secondary_key_2("Index", k="v"),
        "find_by_attribute": lambda d: d.find_by_attribute("a", "v"),
        "create": lambda d: d.create(obj),
        "create_if_absent": lambda d: d.create_if_absent(obj, "attribute_not_exists(x)"),
        "save": lambda d: d.save(obj),
        "delete": lambda d: d.delete("x"),
        "hard_delete": lambda d: d.hard_delete({"x": "y"}),
    }
    for dao in TENANT_DAOS:
        for name, fn in base_calls.items():
            expect(TenantNotSetError, lambda: fn(dao), f"{dao.__name__}.{name}")
    extra = {
        "PaymentClaimDAO.get_for_transaction": lambda: PaymentClaimDAO.get_for_transaction("t"),
        "PaymentClaimDAO.get(consistent=True)": lambda: PaymentClaimDAO.get({"claim_key": "t"}, consistent=True),
        "PaymentDAO.save_with_claim": lambda: PaymentDAO.save_with_claim(obj),
        "ClientCreditDAO.get_by_client_id": lambda: ClientCreditDAO.get_by_client_id("c"),
        "ClientCreditDAO.get_credit_balance": lambda: ClientCreditDAO.get_credit_balance("c"),
    }
    for label, fn in extra.items():
        expect(TenantNotSetError, fn, label)
    # TenantNotSetError is a TenantContextError: existing handlers of that still catch it.
    assert issubclass(TenantNotSetError, TenantContextError)
    # Platform DAOs need no tenant.
    assert TenantDAO.get("a").tenant_id == "a"
    assert TenantApiKeyDAO.find_active(KEYS["a"]).tenant_id == "a"
    print("PASS check_dao_requires_tenant")


def check_every_dao_method_guards_explicitly():
    """Each public method a tenant DAO defines itself (BaseDAO's and subclasses')
    must call require_tenant_id() in its own body, not rely on a method it calls."""
    import inspect
    from src.dao.base_dao import BaseDAO
    missing = []
    for dao in [BaseDAO] + TENANT_DAOS:
        for name, attr in vars(dao).items():
            fn = getattr(attr, "__func__", None)
            if name.startswith("_") or fn is None or name == "require_tenant_id":
                continue
            if "require_tenant_id()" not in inspect.getsource(fn):
                missing.append(f"{dao.__name__}.{name}")
    assert not missing, f"DAO methods without an explicit require_tenant_id(): {missing}"
    print("PASS check_every_dao_method_guards_explicitly")


def check_requires_tenant_declared():
    """Every DAO states requires_tenant; a missing or wrong declaration fails at class definition."""
    from src.dao.base_dao import BaseDAO
    from src.models.category import Category
    for dao in TENANT_DAOS:
        assert vars(dao).get("requires_tenant") is True, dao.__name__
    for dao in (TenantDAO, TenantApiKeyDAO):
        assert vars(dao).get("requires_tenant") is False, dao.__name__
    expect(TypeError, lambda: type("NoDeclDAO", (BaseDAO,), {"model_cls": Category}), "missing declaration")
    expect(TypeError, lambda: type("WrongDAO", (BaseDAO,), {"model_cls": Category, "requires_tenant": False}),
           "tenant table declared as platform")
    expect(TypeError, lambda: type("WrongDAO2", (BaseDAO,), {"model_cls": Tenant, "requires_tenant": True}),
           "platform table declared as tenant")
    print("PASS check_requires_tenant_declared")


def check_write_of_foreign_model_refused():
    with tenant_scope(TENANTS["a"]):
        category = Category_new("Owned by A")
    with tenant_scope(TENANTS["b"]):
        expect(TenantMismatchError, lambda: CategoryDAO.save(category), "save A's model under B")
    print("PASS check_write_of_foreign_model_refused")


def Category_new(name):
    from src.models.category import Category
    return Category(name=name)


def check_delete_barrier():
    """A hard delete only ever reaches the current tenant's record (tenant_id is part of the key)."""
    planted = {"category_id": "categories_shared", "name": "A's", "status": "active", "tenant_id": "a"}
    ds.get_dynamodb().Table("nh_test_Categories").put_item(Item=planted)
    with tenant_scope(TENANTS["b"]):
        assert CategoryDAO.hard_delete({"category_id": "categories_shared"}) is True, "B's (missing) key: no-op"
        assert CategoryDAO.hard_delete({"category_id": "categories_missing"}) is True, "missing key is a no-op"
        own = Category_new("B's own")
        CategoryDAO.create(own)
        assert CategoryDAO.hard_delete({"category_id": own.category_id}) is True
        assert CategoryDAO.get(own.category_id) is None, "deleted (and not served from cache)"
    raw = ds.get_dynamodb().Table("nh_test_Categories").get_item(Key={"tenant_id": "a", "category_id": "categories_shared"})
    assert "Item" in raw, "A's record is still there"
    print("PASS check_delete_barrier")


# ── cache ────────────────────────────────────────────────────────────────────
def check_cache_behaviour():
    from src.config.config import config
    from src.services import cache as _cache
    saved = dict(config["CACHE"])
    try:
        _cache.clear()
        with tenant_scope(TENANTS["a"]):
            cat = Category_new("Cached")
            CategoryDAO.create(cat)
            first = CategoryDAO.get(cat.category_id)            # from DynamoDB, now cached
            first.name = "changed but never saved"
            again = CategoryDAO.get(cat.category_id)             # cache hit
            assert again.name == "Cached", "a hit returns a copy: unsaved changes don't leak"
            assert again is not CategoryDAO.get(cat.category_id)
            assert _cache.size("a") == 1

        # A tenant-A model sitting in tenant B's cache (as if the key barrier
        # failed) is refused on the hit and dropped.
        ns = "nh_test_Categories"
        _cache.set("b", ns, cat.category_id, first)
        with tenant_scope(TENANTS["b"]):
            expect(TenantMismatchError, lambda: CategoryDAO.get(cat.category_id), "foreign cached model")
        assert _cache.get("b", ns, cat.category_id) is None, "entry dropped"

        # One dictionary per tenant: the same table and ID never collide (P5).
        _cache.clear()
        _cache.set("a", ns, "same_id", "A's")
        _cache.set("b", ns, "same_id", "B's")
        assert _cache.get("a", ns, "same_id") == "A's" and _cache.get("b", ns, "same_id") == "B's"
        _cache.invalidate("a", ns, "same_id")
        assert _cache.get("b", ns, "same_id") == "B's", "invalidating A's entry leaves B's"

        # Per-tenant cap: A filling the cache evicts only A's oldest entries.
        _cache.clear()
        config["CACHE"].update(MAX_ENTRIES=100, MAX_ENTRIES_PER_OWNER=3)
        _cache.set("b", "nh_test_Items", "b1", "B")
        for i in range(10):
            _cache.set("a", "nh_test_Items", f"a{i}", i)
        assert _cache.size("a") == 3 and _cache.get("a", "nh_test_Items", "a9") == 9
        assert _cache.get("a", "nh_test_Items", "a0") is None, "A's oldest evicted"
        assert _cache.get("b", "nh_test_Items", "b1") == "B", "B untouched by A"

        # Global cap: the least recently used tenant's oldest entry goes first.
        _cache.clear()
        config["CACHE"].update(MAX_ENTRIES=4, MAX_ENTRIES_PER_OWNER=100)
        for i in range(4):
            _cache.set("a" if i % 2 else "b", "ns", f"k{i}", i)
        _cache.get("b", "ns", "k0")                             # B is now the most recent tenant
        _cache.set("a", "ns", "k4", 4)
        assert _cache.size() == 4 and _cache.get("a", "ns", "k1") is None and _cache.get("b", "ns", "k0") == 0

        # Expired entries are removed when read.
        _cache.clear()
        config["CACHE"].update(TTL_SECONDS=0)
        _cache.set("a", "ns", "old", 1)
        assert _cache.get("a", "ns", "old") is None and _cache.size() == 0
    finally:
        config["CACHE"].clear()
        config["CACHE"].update(saved)
        _cache.clear()
    print("PASS check_cache_behaviour")


# ── typed models ─────────────────────────────────────────────────────────────
def check_order_item_customizations():
    stored = {
        "item_id": "items_box", "quantity": 1, "option_id": "opt6", "price": "18.00", "is_taxable": True,
        "customizations": [{
            "customization_group_id": "custgroups_1", "group_name": "Flavor Selection",
            "selections": [
                {"choice_id": "c1", "choice_name": "Vanilla", "quantity": 2},
                {"choice_id": "c2", "choice_name": "Pistachio", "quantity": "4"},
            ],
        }],
    }
    oi = OrderItem.from_dict(stored)
    group = oi.customizations[0]
    assert isinstance(group, OrderItemCustomization) and isinstance(group.selections[0], CustomizationSelection)
    assert group.selections[1].quantity == 4
    assert group.summary() == "Vanilla ×2, Pistachio ×4"
    assert oi.to_dict()["customizations"][0]["selections"][1] == {"choice_id": "c2", "choice_name": "Pistachio", "quantity": 4}
    assert OrderItem.from_dict({"item_id": "x", "quantity": 1}).customizations is None
    with tenant_scope(TENANTS["a"]):
        order = Order.from_dict({"order_id": "orders_t", "order_number": "NH-1", "client_id": "c", "status": "Draft",
                                 "delivery_address": None, "orderItems": [stored]})
        assert order.delivery_address is None
        assert isinstance(order.orderItems[0], OrderItem)
        assert order.to_dict()["orderItems"][0]["customizations"] == oi.to_dict()["customizations"]
    print("PASS check_order_item_customizations")


def check_invoice_item():
    summary_line = {  # as produced by OrderLogic.itemized_lines (extra keys ignored)
        "item_id": "items_box", "category_id": "cat", "name": "Box", "quantity": 1, "option_id": "opt6",
        "option_name": "Box of 6", "unit_price": Decimal("18.00"), "subtotal": Decimal("18.00"),
        "discounts": [{"discount_id": "d1", "name": "10%", "scope": "order", "type": "percent", "amount": Decimal("1.80")}],
        "discounted_subtotal": Decimal("16.20"), "is_taxable": True, "tax": Decimal("2.43"),
        "customizations": [{"group_name": "Flavor Selection", "summary": "Vanilla ×6"}],
    }
    line = InvoiceItem.from_dict(summary_line)
    assert isinstance(line.discounts[0], InvoiceLineDiscount)
    assert isinstance(line.customizations[0], InvoiceItemCustomization)
    d = line.to_dict()
    assert d["total"] == "18.63" and d["discounts"][0]["amount"] == "1.80"
    assert d["customizations"] == [{"group_name": "Flavor Selection", "summary": "Vanilla ×6"}]
    assert InvoiceItem.from_dict(d).to_dict() == d, "round trip"
    print("PASS check_invoice_item")


def check_item_embedded_lists():
    with tenant_scope(TENANTS["a"]):
        item = Item.from_dict({
            "item_id": "items_t", "name": "Box", "sku": "BOX-T",
            "options": [{"option_id": "o1", "name": "Box of 6", "price": "18", "capacity": 6, "unexpected": "ignored"}],
            "images": [{"image_id": "i1", "url": "https://x/1.png"}],
            "customization_groups": [{"customization_group_id": "g1", "name": "Flavor",
                                      "choices": [{"choice_id": "c1", "name": "Vanilla"}]}],
        })
        assert isinstance(item.options[0], ItemOption) and item.options[0].capacity == 6
        assert isinstance(item.images[0], ItemImage)
        assert item.customization_groups[0].choices[0].name == "Vanilla"
        # PUT /items/update/<id> assigns request values with setattr().
        setattr(item, "options", [{"option_id": "o2", "name": "Box of 12", "price": "30", "sort_order": 1}])
        assert isinstance(item.options[0], ItemOption) and item.options[0].name == "Box of 12"
        ItemDAO.create(item)
        loaded = ItemDAO.get("items_t")
        assert isinstance(loaded.options[0], ItemOption) and loaded.to_dict()["options"][0]["name"] == "Box of 12"
    print("PASS check_item_embedded_lists")


def check_client_from_dict():
    with tenant_scope(TENANTS["a"]):
        c = Client.from_dict({"first_name": "A", "last_name": "B", "email": "a@b.ca",
                              "phone_number": "5065550100", "notes": "Prefers pickup"})
        assert c.billing_address is None
        assert isinstance(c.notes[0], ClientNotes) and c.notes[0].note == "Prefers pickup"
    print("PASS check_client_from_dict")


def check_market_typed_and_endpoints():
    today = date.today()
    payload = {
        "name": "Saturday Market", "start_date": today.isoformat(),
        "end_date": (today + timedelta(days=14)).isoformat(), "operation_days": [today.weekday()],
        "hours": "8am – 1pm",
        "location": {"civic_number": "1", "street_name": "Main St", "town": "Fredericton", "province": "NB",
                     "postal_code": "E3B 1A1", "country": "Canada", "latitude": "45.96", "longitude": "-66.64"},
        "extra_dates": [{"date": (today + timedelta(days=3)).isoformat(), "label": "Holiday market"}],
        "messages": [{"title": "Welcome", "body": "Open", "start_date": today.isoformat()}],
    }
    status, body = run(call("POST", "/api/markets/create", KEYS["a"], payload))
    assert status == 201, body
    market_id = body["data"]["market_id"]

    with tenant_scope(TENANTS["a"]):
        market = MarketDAO.get(market_id)  # loaded back from DynamoDB (dates are strings there)
        assert isinstance(market.location, Address) and market.location.town == "Fredericton"
        assert isinstance(market.extra_dates[0], MarketExtraDate)
        assert isinstance(market.messages[0], MarketMessage)
        market.to_dict()  # used to fail: a stored message's created_at is a string
        assert [m["title"] for m in get_active_market_messages(market)] == ["Welcome"]
        dates = generate_available_dates(market)
        assert any(d["type"] == "extra" and d["label"] == "Holiday market" and d["hours"] == "8am – 1pm" for d in dates)
        setattr(market, "extra_dates", [{"date": today.isoformat(), "hours": "9-12"}])
        assert isinstance(market.extra_dates[0], MarketExtraDate)

    status, body = run(call("PUT", f"/api/markets/update/{market_id}", KEYS["a"],
                            {"location": dict(payload["location"], civic_number="1"), "extra_dates": []}))
    assert status == 200, body
    assert body["data"]["location"]["latitude"] == "45.96", "coords kept when the address didn't change"
    status, body = run(call("GET", f"/api/markets/available-dates/{market_id}", KEYS["a"]))
    assert status == 200 and body["data"]["location"]["town"] == "Fredericton", body
    status, body = run(call("GET", "/api/markets/active", KEYS["a"]))
    assert status == 200, body
    print("PASS check_market_typed_and_endpoints")


# ── BaseDAO.get: consistent reads and two-attribute keys ─────────────────────
def check_consistent_and_composite_get():
    from unittest.mock import patch
    from src.services import cache as _cache

    # consistent=True reaches DynamoDB as ConsistentRead=True; the default doesn't.
    seen = []
    real_get_table = ds.get_table

    class Spy:
        def __init__(self, table):
            self._table = table

        def get_item(self, **kwargs):
            seen.append(kwargs.get("ConsistentRead"))
            return self._table.get_item(**kwargs)

        def __getattr__(self, name):
            return getattr(self._table, name)

    _cache.clear()
    with tenant_scope(TENANTS["a"]):
        claim = PaymentClaim(claim_key=PaymentClaim.key_for("TXN-1"), payment_id="payments_1")
        PaymentClaimDAO.create(claim)
        with patch.object(ds, "get_table", side_effect=lambda c: Spy(real_get_table(c))):
            got = PaymentClaimDAO.get_for_transaction("TXN-1")
            PaymentClaimDAO.get({"claim_key": claim.claim_key})
        assert got is not None and got.payment_id == "payments_1", got
        assert seen == [True, False], seen
        assert PaymentClaimDAO.get_for_transaction("TXN-unknown") is None

        # consistent=True bypasses the cache: it sees a change the cache doesn't.
        cat = Category_new("Before")
        CategoryDAO.create(cat)
        assert CategoryDAO.get(cat.category_id).name == "Before"  # now cached
        ds.get_dynamodb().Table("nh_test_Categories").update_item(
            Key={"tenant_id": "a", "category_id": cat.category_id},
            UpdateExpression="SET #n = :n", ExpressionAttributeNames={"#n": "name"},
            ExpressionAttributeValues={":n": "After"},
        )
        assert CategoryDAO.get(cat.category_id).name == "Before", "default read is served from the cache"
        assert CategoryDAO.get(cat.category_id, consistent=True).name == "After", "consistent read skips the cache"

        # PayLinkConsumption: one key, "<invoice_id>#<exp>", read through BaseDAO.get.
        key = PayLinkConsumption.key_for("invoices_1", 1900000000)
        assert key == "invoices_1#1900000000"
        assert PayLinkConsumptionDAO.create_if_absent(
            PayLinkConsumption(invoice_id="invoices_1", exp=1900000000, payment_id="payments_1"),
            "attribute_not_exists(consumption_key)",
        ) is True
        assert PayLinkConsumptionDAO.create_if_absent(
            PayLinkConsumption(invoice_id="invoices_1", exp=1900000000), "attribute_not_exists(consumption_key)",
        ) is False, "single use within the tenant"
        row = PayLinkConsumptionDAO.get({"consumption_key": key})
        assert row is not None and row.payment_id == "payments_1" and row.exp == 1900000000, row
        assert PayLinkConsumptionDAO.get({"consumption_key": PayLinkConsumption.key_for("invoices_1", 1900000001)}) is None

    # The same token key in another tenant is a separate record (P2).
    with tenant_scope(TENANTS["b"]):
        assert PayLinkConsumptionDAO.get({"consumption_key": key}) is None
        assert PayLinkConsumptionDAO.create_if_absent(
            PayLinkConsumption(invoice_id="invoices_1", exp=1900000000), "attribute_not_exists(consumption_key)",
        ) is True
    print("PASS check_consistent_and_composite_get")


# ── shared tables: physical keys and indexes (Phase 3 record 3.8 / P1, P2) ──
def check_physical_schema():
    from src.models.discount import Discount
    from src.models.order import Order
    from src.models.tenant_api_key import TenantApiKey
    from src.utils.db_setup import tenant_tables

    client = ds.get_dynamodb().meta.client
    for model in tenant_tables():
        desc = client.describe_table(TableName=model.get_table_name())["Table"]
        assert model.get_table_name() == f"nh_test_{model.base_table_name}", "one table per environment"
        assert desc["KeySchema"] == [
            {"AttributeName": "tenant_id", "KeyType": "HASH"},
            {"AttributeName": model.id_attribute(), "KeyType": "RANGE"},
        ], (model.__name__, desc["KeySchema"])
        for index in desc.get("GlobalSecondaryIndexes", []):
            hash_key = [k for k in index["KeySchema"] if k["KeyType"] == "HASH"]
            assert hash_key == [{"AttributeName": "tenant_id", "KeyType": "HASH"}], (model.__name__, index)
    # a declared second index attribute (CodeIndex: code + status) is not part of the physical index
    code_index = next(i for i in Discount.table_indexes() if i["IndexName"] == "CodeIndex")
    assert [k["AttributeName"] for k in code_index["KeySchema"]] == ["tenant_id", "code"]
    # models keep declaring only their own ID
    assert Order.get_key_schema() == [{"AttributeName": "order_id", "KeyType": "HASH"}]
    # platform tables keep their declared key
    for model in (Tenant, TenantApiKey):
        desc = client.describe_table(TableName=model.get_table_name())["Table"]
        assert desc["KeySchema"] == model.key_schema, (model.__name__, desc["KeySchema"])
    # IDs: base name + "_" + 12 hex characters (P1)
    with tenant_scope(TENANTS["a"]):
        order_id = Order.generate_object_id()
    prefix, suffix = order_id.split("_", 1)
    assert prefix == "orders" and len(suffix) == 12 and all(c in "0123456789abcdef" for c in suffix), order_id
    print("PASS check_physical_schema")


def check_empty_index_keys_dropped():
    """
    An empty string in an index key attribute (an item without SKU; a
    discount without code is not affected: it gets a generated code) is left
    out of the write: DynamoDB (and moto) reject "" in any key attribute,
    index keys included. Phase 3 3.D9.
    """
    from src.services import cache as _cache

    table = ds.get_dynamodb().Table(Item.get_table_name())
    with tenant_scope(TENANTS["a"]):
        no_sku = Item(name="No SKU", price=Decimal("5"))
        with_sku = Item(name="Has SKU", price=Decimal("6"), sku="SKU-EMPTY-CHECK")
        ItemDAO.save(no_sku)
        ItemDAO.save(with_sku)
        raw = table.get_item(Key={"tenant_id": "a", "item_id": no_sku.item_id})["Item"]
        assert "sku" not in raw, raw
        assert raw["item_id"] == no_sku.item_id and raw["tenant_id"] == "a"
        _cache.clear()
        assert ItemDAO.get(no_sku.item_id).sku == "", "missing sku reads back as the default"
        found = ItemDAO.get_by_secondary_key("SkuIndex", "sku", "SKU-EMPTY-CHECK")
        assert [i.item_id for i in found] == [with_sku.item_id], found

    # the table's own key is never dropped: an empty ID still fails
    try:
        with tenant_scope(TENANTS["a"]):
            ds.put_item(Item, {"item_id": "", "name": "bad"})
    except Exception:
        pass
    else:
        raise AssertionError("an empty table key must still be refused")
    print("PASS check_empty_index_keys_dropped")


if __name__ == "__main__":
    try:
        setup()
        check_dao_requires_tenant()
        check_every_dao_method_guards_explicitly()
        check_requires_tenant_declared()
        check_write_of_foreign_model_refused()
        check_delete_barrier()
        check_cache_behaviour()
        check_order_item_customizations()
        check_invoice_item()
        check_item_embedded_lists()
        check_client_from_dict()
        check_market_typed_and_endpoints()
        check_consistent_and_composite_get()
        check_physical_schema()
        check_empty_index_keys_dropped()
        print("\nAll typed model and DAO checks passed.")
    finally:
        mock.stop()
