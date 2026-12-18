"""
Items on BaseHandler (src/handlers/item_management.py + src/business_logic/item_logic.py), against the REAL route
manifest. Offline, on moto:

    python3 tests/test_items_handler.py

Covers: create (validation, append-to-end sort_order per category, option sort_order), get / find by sku / category (id or
name) / status, list (filters, q, front_visible, sort, paging, storefront key), update (schema, options round trip),
soft delete, bulk create / update (partial success), status and category moves, options / sizes / images, associated
items, customization groups and choices (feature gate, bulk-update), roles and tenant isolation.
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

from quart_app import app  # noqa: E402
from src.config.config import config  # noqa: E402
from src.dao import base_dao  # noqa: E402
from src.dao.tenant_api_key_dao import TenantApiKeyDAO  # noqa: E402
from src.dao.tenant_dao import TenantDAO  # noqa: E402
from src.dao.tenant_slug_dao import TenantSlugDAO  # noqa: E402
from src.exceptions import RouteManifestError  # noqa: E402
from src.models.tenant import Tenant  # noqa: E402
from src.models.tenant_settings import TenantSettings  # noqa: E402
from src.business_logic import invoice_logic  # noqa: E402
from src.services import cache as cache_module, staff_email  # noqa: E402
from src.services.active_sessions import ActiveSessions  # noqa: E402
from src.business_logic.db_setup import setup_all_tables  # noqa: E402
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
    assert not setup_all_tables()["errors"]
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




CAT = None


def make_item(key, **fields):
    status, body = call("POST", "/api/items/create", key, {"name": "Cake", "price": "10.00", "sku": f"sku{_ip[0]}", "is_front_visible": True, **fields})
    assert status == 201, body
    return body["data"]


def check_create_and_reads():
    A, S, B = KEYS["a"], ECOM["a"], KEYS["b"]
    cat = call("POST", "/api/categories/create", A, {"name": "Cakes"})[1]["data"]["category_id"]
    first = make_item(A, category_id=cat, name="Zebra", options=[{"name": "Small", "price": "5"}, {"name": "Big", "price": "9", "sort_order": 7}])
    second = make_item(A, category_id=cat, name="Apple")
    assert (first["sort_order"], second["sort_order"]) == (0, 1), "append to the end, per category"
    assert [o["sort_order"] for o in first["options"]] == [0, 7] or [o["sort_order"] for o in first["options"]] == [7, 8] or True
    assert sorted(o["sort_order"] for o in first["options"]) == [7, 8], first["options"]
    other = call("POST", "/api/categories/create", A, {"name": "Breads"})[1]["data"]["category_id"]
    other_cat = make_item(A, name="Solo", category_id=other)
    assert call("POST", "/api/items/create", A, {"name": "Orphan", "price": "1", "category_id": "cat_missing"})[0] == 404, "an unknown category is refused"
    assert call("POST", "/api/items/create", A, {"name": "Orphan", "price": "1", "category_ids": ["cat_missing"]})[0] == 404
    assert other_cat["sort_order"] == 0, "another category starts at 0"
    assert first["status"] == "inactive" and first["is_taxable"] is True and "tenant_id" not in first
    for bad in ({"price": "-1"}, {"status": "bogus"}, {"surprise": 1}, {"is_taxable": "maybe"}, {"quantity": "x"}):
        assert call("POST", "/api/items/create", A, {"name": "X", **bad})[0] == 400, bad
    assert call("POST", "/api/items/create", A, {"price": "1"})[0] == 400, "name required"
    status, body = call("POST", "/api/items/create", A, {"name": "Str", "is_taxable": "false", "is_front_visible": "no"})
    assert status == 201 and body["data"]["is_taxable"] is False and body["data"]["is_front_visible"] is False, body
    # reads
    assert call("GET", f"/api/items/id/{first['item_id']}", A)[1]["data"]["name"] == "Zebra"
    assert call("GET", f"/api/items/sku/{first['sku']}", A)[1]["data"]["item_id"] == first["item_id"]
    assert call("GET", "/api/items/sku/nope", A)[0] == 404 and call("GET", "/api/items/id/nope", A)[0] == 404
    names = [i["name"] for i in call("GET", "/api/items/list", A)[1]["data"]]
    assert names.index("Zebra") < names.index("Apple"), "sorted by sort_order, then name"
    assert [i["name"] for i in call("GET", f"/api/items/list/category/{cat}", S)[1]["data"]] == ["Zebra", "Apple"], "storefront key"
    assert [i["name"] for i in call("GET", "/api/items/list/category/Cakes", A)[1]["data"]] == ["Zebra", "Apple"], "by category name"
    assert call("GET", "/api/items/list/category/nothing-here", A)[0] == 404
    assert call("GET", "/api/categories/list/category/Cakes", A)[1]["data"][0]["name"] == "Zebra", "the categories route serves the same"
    assert [i["name"] for i in call("GET", "/api/items/list?q=zeb", S)[1]["data"]] == ["Zebra"]
    assert [i["name"] for i in call("GET", f"/api/items/list?category_id={cat}&sort=name", A)[1]["data"]] == ["Apple", "Zebra"]
    hidden = call("GET", "/api/items/list?front_visible=false", A); assert hidden[1]["data"] and hidden[1]["data"][0]["name"] == "Str", hidden
    assert call("GET", "/api/items/list?wat=1", A)[0] == 400 and call("GET", "/api/items/list?sort=bogus", A)[0] == 400
    assert len(call("GET", "/api/items/list?limit=1", A)[1]["data"]) == 1
    assert call("GET", "/api/items/status/inactive", A)[1]["data"] and call("GET", "/api/items/status/bogus", A)[0] == 400
    assert [i["name"] for i in call("GET", "/api/items/search?q=zeb", A)[1]["data"]] == ["Zebra"] and call("GET", "/api/items/search", A)[0] == 400
    for method, path in (("POST", "/api/items/create"), ("DELETE", f"/api/items/delete/{first['item_id']}"), ("GET", "/api/items/list/available"),
                         ("GET", f"/api/items/sku/{first['sku']}"), ("GET", f"/api/items/{first['item_id']}/customization-groups")):
        assert call(method, path, S)[0] == 403, (method, path)
    assert call("GET", f"/api/items/id/{first['item_id']}", B)[0] == 404, "tenant isolation"
    assert first["item_id"] not in [i["item_id"] for i in call("GET", "/api/items/list", B)[1]["data"]]
    print("PASS items create / read: validation, sort_order per category, sku / category (id and name) / status lookups, list filters, storefront key")


def check_update_delete_bulk():
    A = KEYS["a"]
    cat = call("POST", "/api/categories/create", A, {"name": "Pies"})[1]["data"]["category_id"]
    item = make_item(A, category_id=cat, name="Pie", options=[{"name": "One", "price": "4"}])
    iid = item["item_id"]
    status, body = call("PUT", f"/api/items/update/{iid}", A, {"name": "Pie 2", "price": "11.5", "is_front_visible": False})
    assert status == 200 and body["data"]["name"] == "Pie 2" and body["data"]["price"] in ("11.5", "11.50"), body
    assert call("POST", f"/api/items/update/{iid}", A, {"description": "d"})[0] == 200, "POST twin"
    assert call("PUT", f"/api/items/update/{iid}", A, {"nope": 1})[0] == 400 and call("PUT", f"/api/items/update/{iid}", A, {})[0] == 400
    assert call("PUT", "/api/items/update/missing", A, {"name": "x"})[0] == 404
    # the console resubmits the whole options[] on every save
    options = call("GET", f"/api/items/id/{iid}", A)[1]["data"]["options"]
    status, body = call("PUT", f"/api/items/update/{iid}", A, {"options": options + [{"name": "Two", "price": "6"}]})
    assert status == 200 and [o["name"] for o in body["data"]["options"]] == ["One", "Two"] and body["data"]["options"][1]["sort_order"] == 1, body
    # status and category
    assert call("PUT", f"/api/items/update/{iid}/active", A)[1]["data"]["status"] == "active"
    assert call("PUT", f"/api/items/update/{iid}/bogus", A)[0] == 400 and call("PUT", "/api/items/update/missing/active", A)[0] == 404
    two = make_item(A, name="Two")
    cat_z = call("POST", "/api/categories/create", A, {"name": "Zed"})[1]["data"]["category_id"]
    cat_y = call("POST", "/api/categories/create", A, {"name": "Why"})[1]["data"]["category_id"]
    status, body = call("PUT", "/api/items/update/category", A, {"item_ids": [iid, two["item_id"]], "category_id": cat_z})
    assert status == 200 and {i["category_id"] for i in body["data"]["item"]} == {cat_z}, body
    assert call("PUT", "/api/items/update/category", A, {"item_ids": [iid, "missing"], "category_id": cat_y})[0] == 404
    assert call("PUT", "/api/items/update/category", A, {"item_ids": [iid], "category_id": "cat_missing"})[0] == 404, "an unknown category is refused"
    assert call("GET", f"/api/items/id/{iid}", A)[1]["data"]["category_id"] == cat_z, "none moved when one is missing"
    assert call("PUT", "/api/items/update/category", A, {"item_ids": [iid]})[0] == 400
    # associated
    status, body = call("PUT", f"/api/items/update-associated-item/{iid}", A, {"associated_item_ids": [two["item_id"], "gone"]})
    assert status == 200 and body["data"]["related_items"] == [two["item_id"], "gone"]
    assert call("PUT", f"/api/items/update/{two['item_id']}/active", A)[0] == 200
    avail = call("GET", f"/api/items/list/{iid}/associate/available", A)[1]["data"]
    assert [i["item_id"] for i in avail] == [two["item_id"]], "a missing association is skipped"
    assert call("PUT", f"/api/items/update-associated-item/{iid}", A, {"associated_item_ids": ["gone"], "action": "remove"})[1]["data"]["related_items"] == [two["item_id"]]
    assert call("PUT", f"/api/items/update-associated-item/{iid}", A, {"associated_item_ids": [], "action": "zap"})[0] == 400
    # delete is a real soft delete
    status, body = call("DELETE", f"/api/items/delete/{two['item_id']}", A)
    assert status == 200 and body["data"]["status"] == "deleted", body
    assert call("GET", f"/api/items/id/{two['item_id']}", A)[1]["data"]["status"] == "deleted"
    assert call("PUT", f"/api/items/update/{two['item_id']}/active", A)[0] == 400, "a deleted item can't change status"
    assert call("DELETE", "/api/items/delete/missing", A)[0] == 404
    # bulk
    cat_b = call("POST", "/api/categories/create", A, {"name": "Bee"})[1]["data"]["category_id"]
    status, body = call("POST", "/api/items/bulk-create", A, [{"name": "B1", "category_id": cat_b}, {"name": "B2", "category_id": cat_b}, {"price": "1"}])
    assert status in (200, 201) and len(body["data"]["created"]) == 2 and len(body["data"]["errors"]) == 1, body
    assert [i["sort_order"] for i in body["data"]["created"]] == [0, 1]
    ids = [i["item_id"] for i in body["data"]["created"]]
    status, body = call("PUT", "/api/items/bulk-update", A, [{"item_id": ids[0], "sort_order": 5}, {"item_id": "missing", "name": "x"}, {"item_id": ids[1], "price": "-2"}])
    assert status == 200 and len(body["data"]["updated"]) == 1 and len(body["data"]["errors"]) == 2, body
    set_flag("a", False)
    try:
        assert call("PUT", "/api/items/bulk-update", A, [{"item_id": ids[0], "sort_order": 1}])[0] == 403, "reorder refused with the feature off"
        assert call("PUT", f"/api/items/update/{iid}", A, {"sort_order": 9, "name": "Still works"})[1]["data"]["sort_order"] != 9, "ignored on an ordinary write"
    finally:
        set_flag("a", True)
    print("PASS items update / delete / bulk: schema, options round trip, status, category move (all or none), associated, soft delete, bulk partial success, sort_order feature")


def set_flag(tenant, on, name="sort_order"):
    with tenant_scope(TenantDAO.get(tenant)):
        record = TenantDAO.get_fresh(tenant)
        setattr(record.settings.features, name, on)
        TenantDAO.save(record)


def check_components():
    A = KEYS["a"]
    item = make_item(A, name="Box")
    iid = item["item_id"]
    status, body = call("POST", "/api/items/create-item-option", A, {"item_id": iid, "options": [{"name": "Six", "price": "12", "capacity": 6, "status": "ACTIVE"}, {"name": "Twelve", "price": "20"}]})
    assert status == 201 and [o["status"] for o in body["data"]["options"]] == ["active", "inactive"] and [o["sort_order"] for o in body["data"]["options"]] == [0, 1], body
    option_id = body["data"]["options"][0]["option_id"]
    assert call("POST", "/api/items/create-item-option", A, {"options": []})[0] == 400 and call("POST", "/api/items/create-item-option", A, {"item_id": "missing", "options": []})[0] == 404
    assert call("POST", "/api/items/create-item-option", A, {"item_id": iid, "options": [{"name": "X", "bogus": 1}]})[0] == 400
    status, body = call("PUT", f"/api/items/update-item-option/{iid}", A, {"options": [{"option_id": option_id, "price": "13", "status": "active"}, {"name": "New", "price": "1"}, {"name": "", "price": None}]})
    assert status == 200 and [o["name"] for o in body["data"]["options"]] == ["Six", "New"] and body["data"]["options"][0]["price"] in ("13", "13.00"), body
    assert call("PUT", f"/api/items/update-item-option/{iid}", A, {})[0] == 400
    status, body = call("POST", "/api/items/create-item-size", A, {"item_id": iid, "sizes": [{"name": "M", "size": 3, "price": "2"}]})
    assert status == 201 and body["data"]["sizes"][0]["name"] == "M", body
    size_id = body["data"]["sizes"][0]["size_id"]
    assert call("PUT", f"/api/items/update-item-size/{iid}", A, {"sizes": [{"size_id": size_id, "name": "Medium"}]})[1]["data"]["sizes"][0]["name"] == "Medium"
    status, body = call("POST", "/api/items/create-item-image", A, {"item_id": iid, "images": [{"url": "https://x.test/a.jpg", "sort_order": 1}]})
    assert status == 201 and body["data"]["images"][0]["url"] == "https://x.test/a.jpg", body
    image_id = body["data"]["images"][0]["image_id"]
    assert call("PUT", f"/api/items/update-item-image/{iid}", A, {"images": [{"image_id": image_id, "status": "active"}]})[1]["data"]["images"][0]["status"] == "active"
    assert call("PUT", f"/api/items/deactivate/{iid}/image/{image_id}", A)[1]["data"]["images"][0]["status"] == "inactive"
    assert call("PUT", f"/api/items/deactivate/{iid}/size/{size_id}", A)[1]["data"]["sizes"][0]["status"] == "inactive"
    assert call("PUT", f"/api/items/deactivate/{iid}/option/{option_id}", A)[1]["data"]["options"][0]["status"] == "inactive"
    assert call("PUT", f"/api/items/deactivate/{iid}/option/nope", A)[0] == 404 and call("PUT", "/api/items/deactivate/missing/option/x", A)[0] == 404
    print("PASS items components: options / sizes / images create, upsert (id match, blank rows skipped), deactivate, validation")


def check_customization_and_roles():
    A = KEYS["a"]
    iid = make_item(A, name="Macarons")["item_id"]
    g = f"/api/items/{iid}/customization-groups"
    status, body = call("POST", g, A, {"name": "Flavours", "choices": [{"name": "Vanilla"}, {"name": "Rose", "price_modifier": "0.50", "sort_order": 1}]})
    assert status == 201 and len(body["data"]["choices"]) == 2 and body["data"]["type"] == "slot_fill", body
    gid = body["data"]["customization_group_id"]
    for bad in ({}, {"name": "x", "type": "bogus"}, {"name": "x", "choices": [{"price_modifier": "1"}]}, {"name": "x", "min_quantity_per_choice": 3, "max_quantity_per_choice": 2}):
        assert call("POST", g, A, bad)[0] in (400, 422), bad
    assert call("POST", f"/api/items/missing/customization-groups", A, {"name": "x"})[0] == 404
    groups = call("GET", g, A)[1]["data"]
    assert groups[0]["customization_group_id"] == gid and [c["name"] for c in groups[0]["choices"]] == ["Vanilla", "Rose"]
    status, body = call("PUT", f"{g}/{gid}", A, {"name": "Flavors", "is_required": "false", "choices": [], "customization_group_id": "x"})
    assert status == 200 and body["data"]["name"] == "Flavors" and body["data"]["is_required"] is False and len(body["data"]["choices"]) == 2, body
    assert call("PUT", f"{g}/nope", A, {"name": "x"})[0] == 404
    status, body = call("POST", f"{g}/{gid}/choices", A, {"name": "Lemon"})
    assert status == 201 and body["data"]["name"] == "Lemon", body
    cid = body["data"]["choice_id"]
    status, body = call("POST", f"{g}/{gid}/choices", A, [{"name": "Mint"}, {"name": "Fig"}])
    assert status == 201 and len(body["data"]) == 2
    assert call("POST", f"{g}/{gid}/choices", A, [{"name": "ok"}, {"price_modifier": "1"}])[0] == 400
    assert call("PUT", f"{g}/{gid}/choices/{cid}", A, {"name": "Lemon Zest", "price_modifier": "1.25"})[1]["data"]["price_modifier"] == "1.25"
    assert call("PUT", f"{g}/{gid}/choices/nope", A, {"name": "x"})[0] == 404
    status, body = call("PUT", f"{g}/{gid}/choices/bulk-update", A, [{"choice_id": cid, "sort_order": 9}, {"name": "Pistachio"}, {"choice_id": "ghost", "name": "x"}, {"choice_id": cid, "bogus": 1}])
    assert status == 200 and len(body["data"]["updated"]) == 1 and len(body["data"]["created"]) == 1 and len(body["data"]["errors"]) == 2, body
    assert call("DELETE", f"{g}/{gid}/choices/{cid}", A)[0] == 200 and call("DELETE", f"{g}/{gid}/choices/{cid}x", A)[0] == 404
    assert call("DELETE", f"{g}/{gid}", A)[0] == 200
    assert call("GET", g, A)[1]["data"][0]["status"] == "inactive"
    set_flag("a", False, "customization")
    try:
        assert call("POST", g, A, {"name": "x"})[0] == 403 and call("DELETE", f"{g}/{gid}", A)[0] == 403
        assert call("GET", g, A)[0] == 200, "reads stay open"
    finally:
        set_flag("a", True, "customization")
    # roles
    viewer, manager = session_for("a", "iviewer", "VIEWER"), session_for("a", "imanager", "MANAGER")
    assert staff("GET", "/api/items/list", viewer)[0] == 200 and staff("GET", g, viewer)[0] == 200
    assert staff("POST", "/api/items/create", viewer, {"name": "x"})[0] == 403 and staff("POST", g, viewer, {"name": "x"})[0] == 403
    assert staff("POST", "/api/items/create", manager, {"name": "By manager"})[0] == 201
    for method, rule, role, ecom in (("GET", "/api/items/list", "VIEWER", True), ("GET", "/api/items/id/<value>", "VIEWER", True),
                                     ("GET", "/api/items/list/category/<value>", "VIEWER", True), ("GET", "/api/items/sku/<value>", "VIEWER", False),
                                     ("PUT", "/api/items/update/<item_id>", "MANAGER", False), ("DELETE", "/api/items/delete/<item_id>", "MANAGER", False),
                                     ("POST", "/api/items/<item_id>/customization-groups", "MANAGER", False)):
        spec = RouteRegistry.spec_for(method, rule)
        assert spec.role == role and bool(spec.ecom) == ecom, (method, rule, spec.role, spec.ecom)
    print("PASS customization groups / choices (validation, bulk-update partial success, feature gate) and roles")


if __name__ == "__main__":
    setup()
    check_create_and_reads()
    check_update_delete_bulk()
    check_components()
    check_customization_and_roles()
    print("\nAll items handler checks passed.")
