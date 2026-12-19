"""
Tenant isolation checks (docs/MULTI_TENANCY_ROADMAP.md, Phase 1 exit criteria).

Runs fully offline against moto's in-process DynamoDB mock: no Docker, no AWS.
Needs the dev dependencies (requirements-dev.txt). Run directly:

    python3 tests/test_tenant_isolation.py

Two tenants, A and B, each with an admin and an ecom key, sharing the same
tables ("nh_test_Clients", ...), where every record is keyed by tenant_id
(Phase 3 record 3.8 / P2). Every check prints PASS or raises.
"""
import asyncio
import os
import sys

sys.path.insert(0, ".")
# Handlers not yet ported are unmounted in the real manifest; these suites keep exercising them.
os.environ.setdefault("ROUTE_MANIFEST_PATH", "tests/route_manifest_full.json")
# Production mode: no local endpoint, so moto intercepts every DynamoDB call.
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

from src.business_logic.tenant.db_setup import DbSetup  # noqa: E402
from quart_app import app  # noqa: E402
from src.dao.catalog.category_dao import CategoryDAO  # noqa: E402
from src.dao.customer.client_dao import ClientDAO  # noqa: E402
from src.dao.catalog.discount_dao import DiscountDAO  # noqa: E402
from src.dao.sales.payment_claim_dao import PaymentClaimDAO  # noqa: E402
from src.dao.tenant.tenant_api_key_dao import TenantApiKeyDAO  # noqa: E402
from src.dao.tenant.tenant_dao import TenantDAO  # noqa: E402
from src.models.catalog.category import Category  # noqa: E402
from src.models.customer.client import Client  # noqa: E402
from src.models.catalog.discount import Discount  # noqa: E402
from src.models.sales.payment_claim import PaymentClaim  # noqa: E402
from src.models.tenant.tenant import Tenant, TenantStatus  # noqa: E402
from src.models.tenant.tenant_api_key import ApiKeyStatus, TenantApiKey  # noqa: E402
from src.services import cache as _cache  # noqa: E402
from src.services import dynamodb_service as ds  # noqa: E402
from src.exceptions import TenantContextError, TenantIdError, TenantMismatchError  # noqa: E402
from src.utils.tenant_context import tenant_scope  # noqa: E402

CLIENT_PAYLOAD = {
    "first_name": "Ada",
    "last_name": "Lovelace",
    "email": "ada@example.com",
    "phone_number": "5065550100",
    "billing_address": {
        "civic_number": "1", "street_name": "Main St", "town": "Moncton",
        "province": "NB", "postal_code": "E1C 1A1", "country": "Canada",
    },
}

KEYS = {}
TENANTS = {}


def raw_table(name):
    return ds.get_dynamodb().Table(name)


def planted_client(client_id, tenant_id=None):
    """A complete stored client record, written straight to a table (bypassing the barriers)."""
    item = {
        "client_id": client_id, "first_name": "X", "last_name": "Y",
        "email": "x@example.com", "phone_number": "5065550199",
        "billing_address": dict(CLIENT_PAYLOAD["billing_address"], address_id="address_planted"),
        "status": "active",
    }
    if tenant_id:
        item["tenant_id"] = tenant_id
    return item


def setup():
    # Tables are created once per environment, with no tenant context.
    assert not DbSetup.setup_all_tables()["errors"]
    assert not DbSetup.setup_platform_tables()["errors"], "idempotent"
    for tid in ("a", "b"):
        tenant = Tenant(tenant_id=tid, name=f"Tenant {tid.upper()}")
        TenantDAO.create(tenant)
        TENANTS[tid] = tenant
        for scope in ("admin", "ecom"):
            KEYS[(tid, scope)], _ = TenantApiKeyDAO.issue(tid, scope, label="test")


async def call(method, path, key=None, json=None):
    client = app.test_client()
    headers = {"X-API-KEY": key} if key else {}
    if key == "platform-test-key":
        headers["X-Platform-Operator"] = "test-operator"
    response = await client.open(path, method=method, headers=headers, json=json)
    return response.status_code, await response.get_json()


def run(coro):
    return asyncio.run(coro)


# ── exit criterion 2: authentication ─────────────────────────────────────────
def check_auth():
    assert run(call("GET", "/api/clients/list"))[0] == 401, "no key"
    assert run(call("GET", "/api/clients/list", "nope"))[0] == 401, "unknown key"
    assert run(call("GET", "/api/clients/list", KEYS[("a", "admin")]))[0] == 200

    # revoked key
    plaintext, record = TenantApiKeyDAO.issue("a", "admin", label="to-revoke")
    record.status = ApiKeyStatus.REVOKED
    TenantApiKeyDAO.save(record)
    assert run(call("GET", "/api/clients/list", plaintext))[0] == 401, "revoked key"

    # suspended tenant (cache bypassed by the save's invalidation)
    tenant = TenantDAO.get("b")
    tenant.status = TenantStatus.SUSPENDED
    TenantDAO.save(tenant)
    assert run(call("GET", "/api/clients/list", KEYS[("b", "admin")]))[0] == 401, "suspended tenant"
    tenant.status = TenantStatus.ACTIVE
    TenantDAO.save(tenant)
    assert run(call("GET", "/api/clients/list", KEYS[("b", "admin")]))[0] == 200
    print("PASS check_auth")


def check_scopes():
    # ecom key is limited to ECOM_ALLOWED_ROUTES
    assert run(call("GET", "/api/clients/list", KEYS[("a", "ecom")]))[0] == 403
    assert run(call("GET", "/api/categories/list", KEYS[("a", "ecom")]))[0] == 200
    # platform key: /api/platform/ only; tenant keys never reach it
    assert run(call("GET", "/api/clients/list", "platform-test-key"))[0] == 403
    assert run(call("POST", "/api/platform/setup-db", "platform-test-key"))[0] == 200
    assert run(call("POST", "/api/platform/setup-db", KEYS[("a", "admin")]))[0] == 403
    print("PASS check_scopes")


# ── exit criteria 1 and 5: cross-tenant access, body tenant_id ignored ──────
def check_cross_tenant():
    # a body can't name a tenant: the field is refused (400), nothing is written
    status, body = run(call("POST", "/api/clients/create", KEYS[("a", "admin")], dict(CLIENT_PAYLOAD, tenant_id="b")))
    assert status == 400 and body["data"]["errors"][0]["field"] == "tenant_id", body
    status, body = run(call("POST", "/api/clients/create", KEYS[("a", "admin")], CLIENT_PAYLOAD))
    assert status == 201, body
    created = body["data"]
    client_id = created["client_id"]
    assert "tenant_id" not in created, "records never show the tenant"
    assert client_id.startswith("clients_"), "IDs must not reveal the tenant or environment prefix"
    suffix = client_id[len("clients_"):]
    assert len(suffix) == 12 and all(c in "0123456789abcdef" for c in suffix), "12 hex characters (P1)"

    # in the shared table under A's partition key, absent under B's
    stored = raw_table("nh_test_Clients").get_item(Key={"tenant_id": "a", "client_id": client_id}).get("Item")
    assert stored and stored["tenant_id"] == "a", stored
    assert "Item" not in raw_table("nh_test_Clients").get_item(Key={"tenant_id": "b", "client_id": client_id})

    assert run(call("GET", f"/api/clients/id/{client_id}", KEYS[("a", "admin")]))[0] == 200
    status, _ = run(call("GET", f"/api/clients/id/{client_id}", KEYS[("b", "admin")]))
    assert status == 404, "tenant B must not see tenant A's client"

    _, listing = run(call("GET", "/api/clients/list", KEYS[("b", "admin")]))
    assert client_id not in {c["client_id"] for c in listing["data"]}
    _, listing = run(call("GET", "/api/clients/list", KEYS[("a", "admin")]))
    assert client_id in {c["client_id"] for c in listing["data"]}
    assert all("tenant_id" not in c for c in listing["data"])

    # an update body can't re-home the record either
    status, body = run(call("PUT", f"/api/clients/update/{client_id}", KEYS[("a", "admin")],
                            {"tenant_id": "b", "first_name": "Ada2"}))
    assert status == 400, body
    status, body = run(call("PUT", f"/api/clients/update/{client_id}", KEYS[("a", "admin")], {"first_name": "Ada2"}))
    assert status == 200, body
    stored = raw_table("nh_test_Clients").get_item(Key={"tenant_id": "a", "client_id": client_id})["Item"]
    assert stored["tenant_id"] == "a" and stored["first_name"] == "Ada2", stored
    print("PASS check_cross_tenant")


# ── exit criterion 4: records are separated by key; barrier 2 on writes ────
def check_record_barrier():
    # A's record, written straight into the shared table under A's key.
    raw_table("nh_test_Clients").put_item(Item=planted_client("clients_shared_id", tenant_id="a"))
    with tenant_scope(TENANTS["b"]):
        assert ClientDAO.get("clients_shared_id") is None
        assert ClientDAO.batch_get(["clients_shared_id"]) == []
        assert all(c.tenant_id == "b" for c in ClientDAO.scan())
        assert "clients_shared_id" not in {c.client_id for c in ClientDAO.find_by_attribute("first_name", "X")}
        page, _ = ClientDAO.list_page(limit=50)
        assert "clients_shared_id" not in {c.client_id for c in page}
    status, _ = run(call("GET", "/api/clients/id/clients_shared_id", KEYS[("b", "admin")]))
    assert status == 404, "B must not see A's record"

    # B gets a record with the very same ID: a different item, A's untouched (P2).
    raw_table("nh_test_Clients").put_item(Item=dict(planted_client("clients_shared_id", tenant_id="b"), first_name="Bea"))
    with tenant_scope(TENANTS["b"]):
        assert ClientDAO.get("clients_shared_id").first_name == "Bea"
        assert ClientDAO.hard_delete({"client_id": "clients_shared_id"}) is True
        assert ClientDAO.get("clients_shared_id") is None
    with tenant_scope(TENANTS["a"]):
        assert ClientDAO.get("clients_shared_id").first_name == "X", "B's delete never reaches A's record"

    # A model built for A can't be written under B
    with tenant_scope(TENANTS["a"]):
        category = Category(name="built in A")
        assert category.tenant_id == "a"
        category.tenant_id = "b"  # ignored: set once
        assert category.tenant_id == "a"
    with tenant_scope(TENANTS["b"]):
        try:
            CategoryDAO.save(category)
            raise AssertionError("A's model was written under B")
        except TenantMismatchError:
            pass
    print("PASS check_record_barrier")


def check_same_business_values():
    """Two tenants may use the same discount code and gateway transaction number (P2, P4)."""
    from datetime import datetime, timedelta
    for tid in ("a", "b"):
        with tenant_scope(TENANTS[tid]):
            DiscountDAO.create(Discount(
                name=f"Welcome {tid}", code="WELCOME10", discount_value=10, status="active",
                start_datetime=datetime.now() - timedelta(days=1), end_datetime=datetime.now() + timedelta(days=30),
            ))
            claim = PaymentClaim(PaymentClaim.key_for("TXN-42"), f"payments_{tid}")
            assert PaymentClaimDAO.create_if_absent(claim, "attribute_not_exists(claim_key)") is True, tid
    for tid in ("a", "b"):
        with tenant_scope(TENANTS[tid]):
            found = DiscountDAO.get_by_secondary_key("CodeIndex", "code", "WELCOME10")
            assert [d.name for d in found] == [f"Welcome {tid}"], found
            assert PaymentClaimDAO.get_for_transaction("TXN-42").payment_id == f"payments_{tid}"
            # the claim is still exclusive within one tenant
            again = PaymentClaim(PaymentClaim.key_for("TXN-42"), "payments_other")
            assert PaymentClaimDAO.create_if_absent(again, "attribute_not_exists(claim_key)") is False
        status, body = run(call("GET", "/api/discounts/lookup?code=WELCOME10", KEYS[(tid, "admin")]))
        assert status == 200 and body["data"]["name"] == f"Welcome {tid}", body
    # same client email in both tenants: each lookup finds its own. Also the
    # regression for get/by/email returning 500 on any match (find_by_attribute
    # returns a list; inherited from sw-db-lambda, found by the live check).
    billing = {"civic_number": "1", "street_name": "Test St", "town": "Moncton",
               "province": "NB", "postal_code": "E1C 0A1", "country": "Canada"}
    ids = {}
    for tid in ("a", "b"):
        status, body = run(call("POST", "/api/clients/create", KEYS[(tid, "admin")], json={
            "first_name": tid, "last_name": "Same", "email": "same@client.test",
            "phone_number": "5065550177", "billing_address": billing}))
        assert status == 201, body
        ids[tid] = body["data"]["client_id"]
    for tid in ("a", "b"):
        for path in ("/api/clients/get/by/email/same@client.test", "/api/clients/get/by/phone/5065550177"):
            status, body = run(call("GET", path, KEYS[(tid, "admin")]))
            assert status == 200 and body["data"]["client_id"] == ids[tid], (tid, path, status, body)
    print("PASS check_same_business_values")


# ── exit criterion 3: fail closed with no tenant ─────────────────────────────
def check_no_context():
    for attempt in (
        lambda: ClientDAO.get("x"),
        lambda: CategoryDAO.save(Category(name="n")),
        lambda: ds.get_item_by_key(Client, {"client_id": "x"}),  # storage layer: no key without a tenant
        lambda: ds.scan_table(Client),
    ):
        try:
            attempt()
        except TenantContextError:
            continue
        raise AssertionError("tenant data was reachable with no tenant context")
    # table names are per environment, shared by all tenants; platform tables need no tenant
    assert Client.get_table_name() == "nh_test_Clients"
    assert Tenant.get_table_name() == "nh_test_Tenants" and TenantApiKey.get_table_name() == "nh_test_TenantApiKeys"
    print("PASS check_no_context")


def check_prefix_rules():
    from src.config import config as cfg
    from src.utils.tenant_ids import validate_tenant_id
    for bad in ("", "Acme", "1abc", "a b", "acme!", "platform", "x" * 40, None):
        try:
            validate_tenant_id(bad)
        except TenantIdError:
            continue
        raise AssertionError(f"tenant_id {bad!r} must be refused")
    assert validate_tenant_id("alpha") == "alpha" and validate_tenant_id("acme-co_2") == "acme-co_2"
    try:
        TenantDAO.create(Tenant(tenant_id="platform", name="P"))
        raise AssertionError("a tenant with a reserved id was created")
    except ValueError:
        pass
    # production refuses any environment prefix other than nh_ / nh_test_
    original = cfg.config["TABLE_PREFIX"]
    try:
        for bad in ("", "test_", "prod_"):
            cfg.config["TABLE_PREFIX"] = bad
            try:
                cfg._check_table_prefix()
            except RuntimeError:
                continue
            raise AssertionError(f"TABLE_PREFIX {bad!r} must be refused in production")
        for good in ("nh_", "nh_test_"):
            cfg.config["TABLE_PREFIX"] = good
            cfg._check_table_prefix()
    finally:
        cfg.config["TABLE_PREFIX"] = original
    print("PASS check_prefix_rules")


def check_cache_isolation():
    # Same primary key in both tenants: the cache must keep them apart.
    for tid in ("a", "b"):
        with tenant_scope(TENANTS[tid]):
            CategoryDAO.save(Category(category_id="categories_same", name=f"Cat {tid}"))
    _cache.clear()
    for tid in ("a", "b", "a"):
        with tenant_scope(TENANTS[tid]):
            assert CategoryDAO.get("categories_same").name == f"Cat {tid}"
    # one cache dictionary per tenant (P5)
    assert _cache.size("a") >= 1 and _cache.size("b") >= 1
    _cache.clear("a")
    assert _cache.size("a") == 0 and _cache.size("b") >= 1, "dropping A's cache leaves B's"
    print("PASS check_cache_isolation")


if __name__ == "__main__":
    try:
        setup()
        check_auth()
        check_scopes()
        check_cross_tenant()
        check_record_barrier()
        check_same_business_values()
        check_no_context()
        check_prefix_rules()
        check_cache_isolation()
        print("\nAll tenant isolation checks passed.")
    finally:
        mock.stop()
