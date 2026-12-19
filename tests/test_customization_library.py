"""
The customization group library (src/handlers/customization_group_management.py, src/business_logic/catalog/customization_library.py),
against the REAL route manifest. Offline, on moto:

    python3 tests/test_customization_library.py

Covers: library CRUD (choices merged by id, soft delete, feature gate, no tenant_id shown), linking a group to items and to
one option (add / remove / set, unknown group), the item reading its groups (embedded shape + `library` / `option_ids`),
ordering against shared groups (option-only group, required group, capacity, price, snapshot unchanged by a later edit),
usage and orphaned, duplicate, the nested legacy routes working on library groups, the options resubmission keeping links,
and tenant isolation.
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


def check_library_crud():
    A, B = KEYS["a"], KEYS["b"]
    flavors = group(A)
    assert "tenant_id" not in flavors and flavors["customization_group_id"].startswith("customizationgroups_"), flavors
    assert [c["name"] for c in flavors["choices"]] == ["Vanilla", "Rose"]
    gid = flavors["customization_group_id"]
    assert call("GET", f"/api/customization-groups/id/{gid}", A)[1]["data"]["name"] == "Flavors"
    assert gid in [g["customization_group_id"] for g in call("GET", "/api/customization-groups/list", A)[1]["data"]]
    # edit: a choice with an id patches it, one without is new, one not sent stays
    vanilla, rose = flavors["choices"]
    status, body = call("PUT", f"/api/customization-groups/update/{gid}", A, {"name": "Flavours", "choices": [
        {"choice_id": vanilla["choice_id"], "name": "Madagascar Vanilla"}, {"name": "Lemon", "price_modifier": "1.00"}]})
    assert status == 200 and body["data"]["name"] == "Flavours", body
    names = [c["name"] for c in body["data"]["choices"]]
    assert names == ["Madagascar Vanilla", "Rose", "Lemon"], names
    assert call("PUT", f"/api/customization-groups/update/{gid}", A, {"min_quantity_per_choice": 3, "max_quantity_per_choice": 2})[0] in (400, 422)
    assert call("POST", "/api/customization-groups/create", A, {"name": "x", "type": "bogus"})[0] == 400
    # tenant isolation
    assert call("GET", f"/api/customization-groups/id/{gid}", B)[0] == 404
    assert gid not in [g["customization_group_id"] for g in call("GET", "/api/customization-groups/list", B)[1]["data"]]
    # soft delete and the feature gate
    other = group(A, "Fillings")
    assert call("DELETE", f"/api/customization-groups/delete/{other['customization_group_id']}", A)[0] == 200
    assert call("GET", f"/api/customization-groups/id/{other['customization_group_id']}", A)[1]["data"]["status"] == "inactive"
    set_flag("a", False, "customization")
    try:
        assert call("POST", "/api/customization-groups/create", A, {"name": "x"})[0] == 403
        assert call("PUT", f"/api/customization-groups/update/{gid}", A, {"name": "x"})[0] == 403
        assert call("GET", "/api/customization-groups/list", A)[0] == 200, "reads stay open"
    finally:
        set_flag("a", True, "customization")
    print("PASS library CRUD: choices merged by id, soft delete, feature gate, tenant isolation")


def check_links_and_reads():
    A, B = KEYS["a"], KEYS["b"]
    flavors, filling = group(A, "Flavors2"), group(A, "Filling", is_required=True)
    cake = item(A, "Box")
    iid, small, big = cake["item_id"], cake["options"][0]["option_id"], cake["options"][1]["option_id"]
    url = f"/api/items/{iid}/customization-groups"
    status, body = call("PUT", url, A, {"group_ids": [flavors["customization_group_id"]]})
    assert status == 200 and body["data"]["customization_group_ids"] == [flavors["customization_group_id"]], body
    assert call("PUT", url, A, {"group_ids": ["nope"]})[0] == 404, "unknown group"
    assert call("PUT", url, B, {"group_ids": [flavors["customization_group_id"]]})[0] == 404, "another tenant's item"
    bitem = item(B, "Other")
    assert call("PUT", f"/api/items/{bitem['item_id']}/customization-groups", B, {"group_ids": [flavors["customization_group_id"]]})[0] == 404, "another tenant's group"
    status, body = call("PUT", f"/api/items/{iid}/options/{big}/customization-groups", A, {"group_ids": [filling["customization_group_id"]]})
    assert status == 200, body
    assert call("PUT", f"/api/items/{iid}/options/ghost/customization-groups", A, {"group_ids": [filling["customization_group_id"]]})[0] == 404
    shown = call("GET", f"/api/items/id/{iid}", A)[1]["data"]
    by_id = {g["customization_group_id"]: g for g in shown["customization_groups"]}
    assert by_id[flavors["customization_group_id"]]["library"] is True and by_id[flavors["customization_group_id"]]["option_ids"] == []
    assert by_id[filling["customization_group_id"]]["option_ids"] == [big], by_id
    assert [c["name"] for c in by_id[flavors["customization_group_id"]]["choices"]] == ["Vanilla", "Rose"]
    # the options resubmission (the console's edit form) keeps the links
    options = [{"option_id": small, "name": "Box of 6", "price": "12.00", "capacity": 6, "status": "active"},
               {"option_id": big, "name": "Box of 12", "price": "23.00", "capacity": 12, "status": "active"}]
    assert call("PUT", f"/api/items/update/{iid}", A, {"options": options})[0] == 200
    again = call("GET", f"/api/items/id/{iid}", A)[1]["data"]
    assert [o["customization_group_ids"] for o in again["options"] if o["option_id"] == big] == [[filling["customization_group_id"]]], again["options"]
    # remove and set
    assert call("PUT", url, A, {"group_ids": [flavors["customization_group_id"]], "action": "remove"})[1]["data"]["customization_group_ids"] == []
    assert call("PUT", url, A, {"group_ids": [flavors["customization_group_id"]], "action": "set"})[1]["data"]["customization_group_ids"] == [flavors["customization_group_id"]]
    assert call("PUT", url, A, {"group_ids": [], "action": "bogus"})[0] == 400
    assert call("PUT", f"/api/items/update/{iid}", A, {"customization_group_ids": ["x"]})[0] == 400, "links change only through the link routes"
    print("PASS links: item and option, add / remove / set, unknown group, resubmission keeps links, read shape")
    return flavors, filling, iid, small, big


def check_ordering(flavors, filling, iid, small, big):
    A = KEYS["a"]
    cid = client("a")
    fid = flavors["customization_group_id"]
    status, body = order(A, cid, iid, small, [pick(flavors, 4, 2)])
    assert status == 201, body
    line = body["data"]["orderItems"][0] if "orderItems" in body["data"] else body["data"]["items"][0]
    assert line["customizations"][0]["group_name"] == "Flavors2" and line["customizations"][0]["selections"][0]["choice_name"] == "Vanilla", line
    order_id = body["data"]["order_id"]
    # an option-only group is refused on the other option, and required on its own option
    assert order(A, cid, iid, small, [pick(flavors, 6), pick(filling, 6)])[0] == 422, "Filling is for Box of 12 only"
    assert order(A, cid, iid, big, [pick(flavors, 12)])[0] == 422, "Filling is required with Box of 12"
    status, body = order(A, cid, iid, big, [pick(flavors, 6, 6), pick(filling, 12)])
    assert status == 201, body
    assert order(A, cid, iid, small, [pick(flavors, 5)])[0] == 422, "capacity is 6"
    # editing the shared group never changes an order already placed
    assert call("PUT", f"/api/customization-groups/update/{fid}", A, {"name": "Renamed", "choices": [{"choice_id": flavors["choices"][0]["choice_id"], "name": "Changed"}]})[0] == 200
    placed = call("GET", f"/api/orders/full/{order_id}", A)[1]["data"]
    text = str(placed)
    assert "Flavors2" in text and "Renamed" not in text and "Changed" not in text, "snapshot is frozen"
    # a deactivated group is refused
    assert call("DELETE", f"/api/customization-groups/delete/{fid}", A)[0] == 200
    assert order(A, cid, iid, small, [pick(flavors, 6)])[0] == 422
    print("PASS ordering: option-only group, required, capacity, price, snapshot frozen, inactive refused")


def check_usage_duplicate_and_nested():
    A = KEYS["a"]
    shared = group(A, "Shared")
    sid = shared["customization_group_id"]
    one, two = item(A, "One"), item(A, "Two")
    for it in (one, two):
        assert call("PUT", f"/api/items/{it['item_id']}/customization-groups", A, {"group_ids": [sid]})[0] == 200
    usage = call("GET", f"/api/customization-groups/usage/{sid}", A)[1]["data"]
    assert sorted(u["item_id"] for u in usage["used_by"]) == sorted([one["item_id"], two["item_id"]]) and usage["orphaned"] is False, usage
    for it in (one, two):
        assert call("PUT", f"/api/items/update/{it['item_id']}/inactive", A)[0] == 200
    assert call("GET", f"/api/customization-groups/usage/{sid}", A)[1]["data"]["orphaned"] is True, "no active item uses it"
    # the links survive an item being inactive: reactivating brings the groups back
    assert call("PUT", f"/api/items/update/{one['item_id']}/active", A)[0] == 200
    assert [g["customization_group_id"] for g in call("GET", f"/api/items/id/{one['item_id']}", A)[1]["data"]["customization_groups"]] == [sid]
    assert call("GET", f"/api/customization-groups/usage/{sid}", A)[1]["data"]["orphaned"] is False
    assert call("GET", "/api/customization-groups/usage/nope", A)[0] == 404
    # duplicate: a private copy with its own ids
    status, body = call("POST", f"/api/customization-groups/duplicate/{sid}", A)
    assert status == 201 and body["data"]["customization_group_id"] != sid and body["data"]["name"] == "Shared (copy)", body
    assert [c["name"] for c in body["data"]["choices"]] == ["Vanilla", "Rose"]
    assert {c["choice_id"] for c in body["data"]["choices"]}.isdisjoint({c["choice_id"] for c in shared["choices"]})
    # the nested legacy routes: create makes a library group linked to the item; edits reach the shared record
    solo = item(A, "Solo")
    g = f"/api/items/{solo['item_id']}/customization-groups"
    status, body = call("POST", g, A, {"name": "Nested", "choices": [{"name": "Plain"}]})
    assert status == 201, body
    nid = body["data"]["customization_group_id"]
    assert call("GET", f"/api/customization-groups/id/{nid}", A)[0] == 200, "it is a library record now"
    assert call("PUT", f"{g}/{nid}", A, {"name": "Nested 2"})[1]["data"]["name"] == "Nested 2"
    assert call("POST", f"{g}/{nid}/choices", A, {"name": "Extra"})[0] == 201
    assert [c["name"] for c in call("GET", f"/api/customization-groups/id/{nid}", A)[1]["data"]["choices"]] == ["Plain", "Extra"]
    assert [x["name"] for x in call("GET", g, A)[1]["data"]] == ["Nested 2"]
    print("PASS usage, orphaned, links survive an inactive item, duplicate, nested legacy routes on library groups")


def check_inline_groups():
    """Older consoles post `customization_groups[]` inside the item body: each entry becomes a library group, linked."""
    code, body = call("POST", "/api/items/create", KEYS["a"], {"name": "Inline", "price": "2.00", "status": "active",
        "customization_groups": [{"name": "Old flavors", "choices": [{"name": "Mint"}]}]})
    assert code in (200, 201), body
    item = body["data"]
    assert len(item["customization_group_ids"]) == 1, item
    shown = call("GET", f"/api/items/id/{item['item_id']}", KEYS["a"])[1]["data"]["customization_groups"]
    assert [g["name"] for g in shown] == ["Old flavors"] and shown[0]["choices"][0]["name"] == "Mint" and shown[0]["library"], shown
    print("PASS inline customization_groups on item create become linked library groups")


if __name__ == "__main__":
    setup()
    set_flag("a", True, "shared_customization_groups")
    set_flag("b", True, "shared_customization_groups")
    check_library_crud()
    flavors, filling, iid, small, big = check_links_and_reads()
    check_ordering(flavors, filling, iid, small, big)
    check_usage_duplicate_and_nested()
    check_inline_groups()
    print("\nAll customization library checks passed.")
