"""
An item in several categories and customization groups offered by a category (docs/ITEM_MULTI_CATEGORY_REQUEST.md,
docs/new/CUSTOMIZATION_GROUP_LIBRARY_REQUEST.md phase 2). Offline, on moto:

    python3 tests/test_item_multi_category.py

Covers: category_ids on create and update (primary stays, extras get their own position), the item listed in every one of its
categories at its own position there, add / remove / set on `PUT /items/update/category` (and the legacy move), a category
discount applying through a non-primary category, purge refused while an item is only an extra member, groups offered by a
category (inherited, per-option rules unchanged, item exclusion, usage, orphaned) and the clearer Draft error.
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





ADDR = {"civic_number": "1", "street_name": "Main", "town": "Moncton", "province": "NB", "postal_code": "E1C0A1", "country": "Canada"}


def setup():
    assert not DbSetup.setup_all_tables()["errors"]
    for tid in ("a", "b"):
        TenantDAO.create(Tenant(tenant_id=tid, name=f"Tenant {tid.upper()}", settings=TenantSettings.from_dict({"tax": {"rate": "0.15"}, "store": {
            "name": f"Tenant {tid.upper()}", "email": f"hello@{tid}.example.test", "phone": "+1-506-555-0100",
            "address": {"street_name": "1 Test St", "city": "Moncton", "state": "NB", "postal_code": "E1C 0A1",
                        "country": "Canada", "latitude": 46.09, "longitude": -64.78}}})))
        assert TenantSlugDAO.claim(tid, tid)
        KEYS[tid], _ = TenantApiKeyDAO.issue(tid, "admin", label="test")


def set_flag(tenant, on, name):
    with tenant_scope(TenantDAO.get(tenant)):
        record = TenantDAO.get_fresh(tenant)
        setattr(record.settings.features, name, on)
        TenantDAO.save(record)


def group(key, name="Flavors", **extra):
    status, body = call("POST", "/api/customization-groups/create", key, {
        "name": name, "choices": [{"name": "Vanilla"}, {"name": "Rose", "price_modifier": "0.50"}], **extra})
    assert status == 201, body
    return body["data"]


def item(key, name="Macarons", **extra):
    status, body = call("POST", "/api/items/create", key, {
        "name": name, "price": "1.00", "sku": f"sku-{name}-{_ip[0]}", "status": "active", "is_front_visible": True,
        "options": [{"name": "Box of 6", "price": "12.00", "capacity": 6, "status": "active"},
                    {"name": "Box of 12", "price": "22.00", "capacity": 12, "status": "active"}], **extra})
    assert status == 201, body
    return body["data"]


def client(tenant):
    with tenant_scope(TenantDAO.get(tenant)):
        from src.dao.customer.client_dao import ClientDAO
        from src.models.customer.client import Client
        c = Client(first_name="Ann", last_name="Lee", email="ann@x.test", phone_number="5061234567", billing_address=ADDR)
        ClientDAO.save(c)
        return c.client_id


def order(key, cid, item_id, option_id, customizations):
    return call("POST", "/api/orders/create", key, {"client_id": cid, "orderItems": [
        {"item_id": item_id, "option_id": option_id, "quantity": 1, "customizations": customizations}]})


def pick(group_data, *quantities):
    return {"customization_group_id": group_data["customization_group_id"], "selections": [
        {"choice_id": c["choice_id"], "quantity": q} for c, q in zip(group_data["choices"], quantities)]}


def set_flag(tenant, on, name):
    with tenant_scope(TenantDAO.get(tenant)):
        record = TenantDAO.get_fresh(tenant)
        setattr(record.settings.features, name, on)
        TenantDAO.save(record)


def category(key, name):
    status, body = call("POST", "/api/categories/create", key, {"name": name, "status": "active"})
    assert status == 201, body
    return body["data"]["category_id"]


def listed(key, category_id):
    status, body = call("GET", f"/api/items/list/category/{category_id}", key)
    assert status == 200, body
    return [(i["item_id"], i["sort_order"]) for i in body["data"]]


def check_feature_gates():
    """Both capabilities are off by default: one category per item, one owner per group, until the tenant switches them on."""
    A = KEYS["a"]
    set_flag("a", True, "customization")
    c1, c2 = category(A, "Gate one"), category(A, "Gate two")
    assert call("POST", "/api/items/create", A, {"name": "Two", "price": "1", "sku": "g-0", "category_ids": [c1, c2]})[0] == 403
    one = call("POST", "/api/items/create", A, {"name": "One", "price": "1", "sku": "g-1", "category_ids": [c1]})
    assert one[0] == 201, one
    iid = one[1]["data"]["item_id"]
    assert call("PUT", f"/api/items/update/{iid}", A, {"category_ids": [c1, c2]})[0] == 403
    assert call("PUT", "/api/items/update/category", A, {"item_ids": [iid], "category_ids": [c2], "action": "add"})[0] == 403
    assert call("PUT", "/api/items/update/category", A, {"item_ids": [iid], "category_ids": [c2], "action": "set"})[0] == 200, "one category is always allowed"
    assert call("PUT", "/api/items/update/category", A, {"item_ids": [iid], "category_id": c1})[0] == 200
    other = call("POST", "/api/items/create", A, {"name": "Other", "price": "1", "sku": "g-2"})[1]["data"]["item_id"]
    group = call("POST", "/api/customization-groups/create", A, {"name": "Private", "choices": [{"name": "Vanilla"}]})[1]["data"]["customization_group_id"]
    assert call("PUT", f"/api/items/{iid}/customization-groups", A, {"group_ids": [group]})[0] == 200, "one owner is fine"
    assert call("PUT", f"/api/items/{iid}/customization-groups", A, {"group_ids": [group]})[0] == 200, "again for the same owner"
    assert call("PUT", f"/api/items/{other}/customization-groups", A, {"group_ids": [group]})[0] == 403
    assert call("PUT", f"/api/categories/{c1}/customization-groups", A, {"group_ids": [group]})[0] == 403
    copy = call("POST", f"/api/customization-groups/duplicate/{group}", A)[1]["data"]["customization_group_id"]
    assert call("PUT", f"/api/items/{other}/customization-groups", A, {"group_ids": [copy]})[0] == 200, "a private copy is the way to reuse it"
    # switched on: both work, and switching off again keeps what exists
    set_flag("a", True, "multi_category")
    set_flag("a", True, "shared_customization_groups")
    assert call("PUT", f"/api/items/update/{iid}", A, {"category_ids": [c1, c2]})[0] == 200
    assert call("PUT", f"/api/items/{other}/customization-groups", A, {"group_ids": [group]})[0] == 200
    set_flag("a", False, "multi_category")
    set_flag("a", False, "shared_customization_groups")
    assert call("PUT", f"/api/items/update/{iid}", A, {"name": "One renamed"})[0] == 200, "an item already in two categories can still be edited"
    assert len(call("GET", f"/api/items/id/{iid}", A)[1]["data"]["category_ids"]) == 2
    assert call("PUT", f"/api/items/update/{iid}", A, {"category_ids": [c1]})[0] == 200, "going down to one is allowed"
    print("PASS feature gates: multi_category and shared_customization_groups refuse (403) when off, allow when on, existing data kept")


def check_multi_category():
    A, B = KEYS["a"], KEYS["b"]
    c1, c2, c3 = category(A, "Cakes"), category(A, "Gifts"), category(A, "Seasonal")
    first = call("POST", "/api/items/create", A, {"name": "Box", "price": "5.00", "sku": "mc-1", "status": "active", "category_ids": [c1, c2]})[1]["data"]
    assert first["category_id"] == c1 and first["category_ids"] == [c1, c2], first
    second = call("POST", "/api/items/create", A, {"name": "Tart", "price": "5.00", "sku": "mc-2", "status": "active", "category_id": c2})[1]["data"]
    assert second["category_ids"] == [c2], second
    # each category lists its own members at their own position there
    assert listed(A, c1) == [(first["item_id"], 0)], listed(A, c1)
    assert listed(A, c2) == [(second["item_id"], 0), (first["item_id"], 1)] or listed(A, c2) == [(first["item_id"], 0), (second["item_id"], 1)], listed(A, c2)
    assert call("GET", f"/api/items/category_id/{c2}", A)[0] == 200
    # storefront key reads it too
    ECOM.setdefault("a", TenantApiKeyDAO.issue("a", "ecom", label="shop")[0])
    assert call("GET", f"/api/items/list/category/{c2}", ECOM["a"])[0] == 200
    # unknown category refused
    assert call("POST", "/api/items/create", A, {"name": "Bad", "price": "1", "sku": "mc-3", "category_ids": ["categories_missing"]})[0] == 404
    # update: add a category, the primary stays; a new primary through the scalar drops it from the extras
    status, body = call("PUT", f"/api/items/update/{first['item_id']}", A, {"category_ids": [c1, c2, c3]})
    assert status == 200 and body["data"]["category_ids"] == [c1, c2, c3], body
    status, body = call("PUT", f"/api/items/update/{first['item_id']}", A, {"category_id": c3})
    assert status == 200 and body["data"]["category_id"] == c3 and c3 not in [e["category_id"] for e in body["data"]["extra_categories"]], body
    # add / remove / set on the bulk route; the last category can't be removed
    ids = [first["item_id"], second["item_id"]]
    status, body = call("PUT", "/api/items/update/category", A, {"item_ids": ids, "category_ids": [c1], "action": "add"})
    assert status == 200, body
    assert {i[0] for i in listed(A, c1)} == set(ids), listed(A, c1)
    assert call("PUT", "/api/items/update/category", A, {"item_ids": ids, "category_ids": [c1, c2, c3], "action": "remove"})[0] == 400
    assert call("PUT", "/api/items/update/category", A, {"item_ids": [second["item_id"]], "category_ids": [c1], "action": "remove"})[0] == 200
    assert call("PUT", "/api/items/update/category", A, {"item_ids": ids, "category_ids": [c2], "action": "set"})[0] == 200
    assert {i[0] for i in listed(A, c2)} == set(ids) and listed(A, c1) == []
    assert call("PUT", "/api/items/update/category", A, {"item_ids": ids, "category_ids": ["categories_missing"], "action": "add"})[0] == 404
    assert call("PUT", "/api/items/update/category", A, {"item_ids": ids, "category_id": c1})[0] == 200, "legacy body moves the items"
    assert {i[0] for i in listed(A, c1)} == set(ids) and listed(A, c2) == []
    # not across tenants
    assert call("GET", f"/api/items/list/category/{c1}", B)[0] == 404
    print("PASS multi-category: create / update, own position per category, add / remove / set, legacy move, storefront, isolation")
    return c1, c2, c3, first["item_id"]


def check_category_discount(c2):
    A = KEYS["a"]
    extra = call("POST", "/api/items/create", A, {"name": "Cookie", "price": "10.00", "sku": "mc-d", "status": "active", "category_ids": [category(A, "Primary"), c2]})[1]["data"]
    status, body = call("POST", "/api/discounts/create", A, {"name": "Cat 10", "code": "CAT10", "type": "percent", "discount_value": 10,
                                                              "scope": "category", "category_id": c2, "status": "active", "description": "ten off",
                                                              "start_datetime": "2020-01-01T00:00", "end_datetime": "2099-01-01T00:00"})
    assert status == 201, body
    cid = client("a")
    status, body = call("POST", "/api/orders/create", A, {"client_id": cid, "discount_ids": [body["data"]["discount_id"]],
                                                          "orderItems": [{"item_id": extra["item_id"], "quantity": 1}]})
    assert status == 201, body
    full = call("GET", f"/api/orders/full/{body['data']['order_id']}", A)[1]["data"]
    summary = full.get("summary") or full
    assert str(summary.get("discount_total")) in ("1.00", "1"), summary
    print("PASS a category discount applies through a non-primary category")


def check_purge_guard(c1):
    A = KEYS["a"]
    only = category(A, "Only extra")
    holder = call("POST", "/api/items/create", A, {"name": "Holder", "price": "1", "sku": "mc-p", "category_ids": [c1, only]})[1]["data"]
    assert holder["category_ids"] == [c1, only]
    assert call("DELETE", f"/api/categories/purge/{only}", A)[0] == 409, "a category is not purgeable while an item is an extra member"
    print("PASS purge refused while an item is only an extra member")


def check_category_groups():
    A = KEYS["a"]
    set_flag("a", True, "customization")
    cat = category(A, "Boxes")
    other = category(A, "Plain")
    flavors = call("POST", "/api/customization-groups/create", A, {"name": "Cat flavors", "choices": [{"name": "Vanilla"}, {"name": "Rose"}]})[1]["data"]
    gid = flavors["customization_group_id"]
    it = call("POST", "/api/items/create", A, {"name": "Cat Box", "price": "2.00", "sku": "cg-1", "status": "active", "category_ids": [cat, other],
                                               "options": [{"name": "Box of 4", "price": "8.00", "capacity": 4, "status": "active"}]})[1]["data"]
    iid, oid = it["item_id"], it["options"][0]["option_id"]
    assert call("PUT", f"/api/categories/{cat}/customization-groups", A, {"group_ids": ["custgroups_missing"]})[0] == 404
    status, body = call("PUT", f"/api/categories/{cat}/customization-groups", A, {"group_ids": [gid]})
    assert status == 200 and body["data"]["customization_group_ids"] == [gid], body
    shown = call("GET", f"/api/items/id/{iid}", A)[1]["data"]["customization_groups"]
    assert [g["customization_group_id"] for g in shown] == [gid] and shown[0]["from_category"] is True and shown[0]["option_ids"] == [], shown
    # required through the category: ordering without it is refused (with the clearer message), with it works
    cid = client("a")
    status, body = order(A, cid, iid, oid, None)
    assert status == 422 and "reopen the item" in str(body), body
    assert order(A, cid, iid, oid, [pick(flavors, 3, 1)])[0] == 201
    # usage names the category and the inherited item
    usage = call("GET", f"/api/customization-groups/usage/{gid}", A)[1]["data"]
    assert [c["category_id"] for c in usage["categories"]] == [cat] and usage["used_by"][0]["via_category"] is True and usage["orphaned"] is False, usage
    # the item opts out: no group, ordering needs none, usage no longer lists it
    assert call("PUT", f"/api/items/{iid}/excluded-customization-groups", A, {"group_ids": [gid]})[0] == 200
    assert call("GET", f"/api/items/id/{iid}", A)[1]["data"]["customization_groups"] == []
    assert order(A, cid, iid, oid, None)[0] == 201
    assert call("GET", f"/api/customization-groups/usage/{gid}", A)[1]["data"]["used_by"] == []
    # opting back in, then linking the group straight to the item: an exclusion never hides the item's own link
    assert call("PUT", f"/api/items/{iid}/customization-groups", A, {"group_ids": [gid]})[0] == 200
    assert [g["from_category"] for g in call("GET", f"/api/items/id/{iid}", A)[1]["data"]["customization_groups"]] == [False]
    # removing the category's link takes the inherited group away
    assert call("PUT", f"/api/items/{iid}/customization-groups", A, {"group_ids": [gid], "action": "remove"})[0] == 200
    assert call("PUT", f"/api/items/{iid}/excluded-customization-groups", A, {"group_ids": [], "action": "set"})[0] == 200
    assert call("PUT", f"/api/categories/{cat}/customization-groups", A, {"group_ids": [gid], "action": "remove"})[0] == 200
    assert call("GET", f"/api/items/id/{iid}", A)[1]["data"]["customization_groups"] == []
    # feature gate and isolation
    set_flag("a", False, "customization")
    assert call("PUT", f"/api/categories/{cat}/customization-groups", A, {"group_ids": [gid]})[0] == 403
    set_flag("a", True, "customization")
    assert call("PUT", f"/api/categories/{cat}/customization-groups", KEYS["b"], {"group_ids": [gid]})[0] == 404
    print("PASS category groups: inherited, required, clearer Draft error, exclusion, usage, own link beats exclusion, gate, isolation")


if __name__ == "__main__":
    setup()
    check_feature_gates()
    set_flag("a", True, "multi_category")
    set_flag("a", True, "shared_customization_groups")
    c1, c2, c3, _ = check_multi_category()
    check_category_discount(c2)
    check_purge_guard(c1)
    check_category_groups()
    print("\nAll multi-category and category group checks passed.")
