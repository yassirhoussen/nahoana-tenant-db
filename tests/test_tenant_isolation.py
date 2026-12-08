"""
Tenant isolation checks (docs/MULTI_TENANCY_ROADMAP.md, Phase 1 exit criteria).

Runs fully offline against moto's in-process DynamoDB mock: no Docker, no AWS.
Needs the dev dependencies (requirements-dev.txt). Run directly:

    python3 tests/test_tenant_isolation.py

Two tenants, A ("a_" tables) and B ("b_" tables), each with an admin and an
ecom key. Every check prints PASS or raises.
"""
import asyncio
import os
import sys

sys.path.insert(0, ".")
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

from quart_app import app  # noqa: E402
from src.dao.category_dao import CategoryDAO  # noqa: E402
from src.dao.client_dao import ClientDAO  # noqa: E402
from src.dao.tenant_api_key_dao import TenantApiKeyDAO  # noqa: E402
from src.dao.tenant_dao import TenantDAO  # noqa: E402
from src.models.category import Category  # noqa: E402
from src.models.client import Client  # noqa: E402
from src.models.tenant import Tenant, TenantStatus  # noqa: E402
from src.models.tenant_api_key import ApiKeyStatus, TenantApiKey  # noqa: E402
from src.services import cache as _cache  # noqa: E402
from src.services import dynamodb_service as ds  # noqa: E402
from src.utils.db_setup import setup_all_tables, setup_platform_tables  # noqa: E402
from src.exceptions import TenantContextError, TenantMismatchError  # noqa: E402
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
    assert not setup_platform_tables()["errors"]
    for tid, prefix in (("a", "a_"), ("b", "b_")):
        tenant = Tenant(tenant_id=tid, name=f"Tenant {tid.upper()}", table_prefix=prefix)
        TenantDAO.create(tenant)
        TENANTS[tid] = tenant
        with tenant_scope(tenant):
            assert not setup_all_tables()["errors"]
        for scope in ("admin", "ecom"):
            KEYS[(tid, scope)], _ = TenantApiKeyDAO.issue(tid, scope, label="test")


async def call(method, path, key=None, json=None):
    client = app.test_client()
    headers = {"X-API-KEY": key} if key else {}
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
    payload = dict(CLIENT_PAYLOAD, tenant_id="b")  # must be ignored
    status, body = run(call("POST", "/api/clients/create", KEYS[("a", "admin")], payload))
    assert status == 201, body
    created = body["data"]
    client_id = created["client_id"]
    assert created["tenant_id"] == "a", "the model shows its owning tenant, never the body's"
    assert client_id.startswith("clients_"), "IDs must not reveal the tenant or environment prefix"

    # physically in A's table, stamped with A, absent from B's table
    stored = raw_table("nh_test_a_Clients").get_item(Key={"client_id": client_id}).get("Item")
    assert stored and stored["tenant_id"] == "a", stored
    assert "Item" not in raw_table("nh_test_b_Clients").get_item(Key={"client_id": client_id})

    assert run(call("GET", f"/api/clients/id/{client_id}", KEYS[("a", "admin")]))[0] == 200
    status, _ = run(call("GET", f"/api/clients/id/{client_id}", KEYS[("b", "admin")]))
    assert status == 404, "tenant B must not see tenant A's client"

    _, listing = run(call("GET", "/api/clients/list", KEYS[("b", "admin")]))
    assert client_id not in {c["client_id"] for c in listing["data"]}
    _, listing = run(call("GET", "/api/clients/list", KEYS[("a", "admin")]))
    assert client_id in {c["client_id"] for c in listing["data"]}
    assert all(c["tenant_id"] == "a" for c in listing["data"])

    # an update body can't re-home the record either
    status, body = run(call("PUT", f"/api/clients/update/{client_id}", KEYS[("a", "admin")],
                            {"tenant_id": "b", "first_name": "Ada2"}))
    assert status == 200, body
    stored = raw_table("nh_test_a_Clients").get_item(Key={"client_id": client_id})["Item"]
    assert stored["tenant_id"] == "a" and stored["first_name"] == "Ada2", stored
    print("PASS check_cross_tenant")


# ── exit criterion 4: barrier 2 works on its own ─────────────────────────────
def check_record_barrier():
    # A record stamped for A, planted inside B's table (as if barrier 1 failed)
    raw_table("nh_test_b_Clients").put_item(Item=planted_client("clients_planted", tenant_id="a"))
    with tenant_scope(TENANTS["b"]):
        for read in (
            lambda: ClientDAO.get("clients_planted"),
            lambda: ClientDAO.scan(),
            lambda: ClientDAO.batch_get(["clients_planted"]),
            lambda: ClientDAO.find_by_attribute("first_name", "X"),
            lambda: ClientDAO.list_page(limit=50),
        ):
            try:
                read()
            except TenantMismatchError:
                continue
            raise AssertionError("a foreign record was returned")
    status, _ = run(call("GET", "/api/clients/id/clients_planted", KEYS[("b", "admin")]))
    assert status == 500, "the API must fail, not return the record"

    # A record with no tenant_id is rejected unless the tenant allows it
    raw_table("nh_test_b_Clients").delete_item(Key={"client_id": "clients_planted"})
    raw_table("nh_test_b_Clients").put_item(Item=planted_client("clients_untagged"))
    with tenant_scope(TENANTS["b"]):
        try:
            ClientDAO.get("clients_untagged")
            raise AssertionError("an untagged record was returned")
        except TenantMismatchError:
            pass
    legacy = Tenant(tenant_id="b", name="Tenant B", table_prefix="b_", allow_untagged_records=True)
    with tenant_scope(legacy):
        assert ClientDAO.get("clients_untagged").client_id == "clients_untagged"
    raw_table("nh_test_b_Clients").delete_item(Key={"client_id": "clients_untagged"})
    # A model built for A can't be written under B
    with tenant_scope(TENANTS["a"]):
        category = Category(name="built in A")
        assert category.tenant_id == "a"
        category.tenant_id = "b"  # ignored: set once
        assert category.tenant_id == "a"
    with tenant_scope(TENANTS["b"]):
        try:
            CategoryDAO.save(category)
            raise AssertionError("A's model was written into B's table")
        except TenantMismatchError:
            pass
    print("PASS check_record_barrier")


# ── exit criterion 3: fail closed with no tenant ─────────────────────────────
def check_no_context():
    for attempt in (lambda: ClientDAO.get("x"), lambda: CategoryDAO.save(Category(name="n")), lambda: Client.get_table_name()):
        try:
            attempt()
        except TenantContextError:
            continue
        raise AssertionError("tenant data was reachable with no tenant context")
    # platform tables need no tenant
    assert Tenant.get_table_name() == "nh_test_Tenants" and TenantApiKey.get_table_name() == "nh_test_TenantApiKeys"
    print("PASS check_no_context")


def check_prefix_rules():
    from src.config import config as cfg
    from src.utils.tenant_prefix import validate_table_prefix
    for bad in ("", "acme", "Acme_", "test_", "test_acme_", "1abc_"):
        try:
            validate_table_prefix(bad)
        except ValueError:
            continue
        raise AssertionError(f"prefix {bad!r} must be refused")
    assert validate_table_prefix("acme_") == "acme_"
    try:
        TenantDAO.create(Tenant(tenant_id="z", name="Z", table_prefix=""))
        raise AssertionError("a tenant with an empty prefix was created")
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
    print("PASS check_cache_isolation")


if __name__ == "__main__":
    try:
        setup()
        check_auth()
        check_scopes()
        check_cross_tenant()
        check_record_barrier()
        check_no_context()
        check_prefix_rules()
        check_cache_isolation()
        print("\nAll tenant isolation checks passed.")
    finally:
        mock.stop()
