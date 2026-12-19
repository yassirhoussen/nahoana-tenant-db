"""
Discounts on BaseHandler (src/handlers/discount_management.py), against the REAL route manifest.

Offline, on moto (requirements-dev.txt). Run directly:

    python3 tests/test_discount_handler.py

Covers: the standard CRUD; validation (per-field errors, dates, percent range, scope targets, unique code); soft
delete vs purge; the legacy URLs now aliases (activate / deactivate / search); the storefront code lookup
(404 / 410 / 200); bulk create / update / upsert / delete with partial success; roles and the storefront key;
tenant isolation.
"""
import asyncio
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

def disc(**over):
    now = datetime.now()
    data = {"name": "Summer", "description": "Summer sale", "scope": "order", "type": "percent", "discount_value": 10,
            "start_datetime": (now - timedelta(days=1)).isoformat(timespec="minutes"),
            "end_datetime": (now + timedelta(days=30)).isoformat(timespec="minutes")}
    data.update(over)
    return data


def make(key, **over):
    status, body = call("POST", "/api/discounts/create", key, disc(**over))
    assert status == 201, body
    return body["data"]


def check_crud():
    A = KEYS["a"]
    status, body = call("POST", "/api/discounts/create", A, disc(code="SUMMER10", status="active"))
    assert status == 201 and body["message"] == "Discount created successfully", body
    d = body["data"]
    assert d["code"] == "SUMMER10" and d["status"] == "active" and d["is_active"] is True and "tenant_id" not in d, d
    assert d["discount_value"] == "10" and d["scope"] == "order" and d["discountApplyType"] == "pre_tax"
    did = d["discount_id"]
    for prefix in ("/api/discounts", "/api/v1/discounts"):
        status, body = call("GET", f"{prefix}/id/{did}", A)
        assert status == 200 and body["data"] == d, (prefix, body)
    assert call("GET", "/api/discounts/code/SUMMER10", A)[1]["data"]["discount_id"] == did, "unique lookup on CodeIndex"
    assert call("GET", "/api/discounts/code/NOPE", A)[0] == 404
    status, body = call("PUT", f"/api/discounts/update/{did}", A, {"discount_value": "15.5", "min_quantity": "2"})
    assert status == 200 and body["data"]["discount_value"] == "15.5" and body["data"]["min_quantity"] == 2 and body["data"]["name"] == "Summer", body
    assert call("POST", f"/api/discounts/update/{did}", A, {"description": "via POST"})[1]["data"]["description"] == "via POST"
    status, body = call("PUT", "/api/discounts/update/discounts_000000000000", A, {"name": "x"})
    assert status == 404, body
    # a code is generated when none is given
    auto = make(A, name="Auto")
    assert auto["code"] and auto["status"] == "inactive"
    print("PASS crud (201, derived fields, id/code lookups, partial update by PUT and POST)")


def check_validation():
    A = KEYS["a"]
    def refuse(over, field=None, text=None, status_code=400):
        status, body = call("POST", "/api/discounts/create", A, disc(**over))
        assert status == status_code, (over, status, body)
        if field:
            assert any(e["field"] == field for e in (body["data"] or {}).get("errors", [])), body
        if text:
            assert text in body["message"], body
    refuse({"bogus": 1}, "bogus")
    refuse({"name": ""}, "name")
    refuse({"name": None}, "name")
    refuse({"description": "  "}, "description")
    refuse({"discount_value": "abc"}, "discount_value")
    refuse({"discount_value": -1}, "discount_value")
    refuse({"scope": "galaxy"}, "scope")
    refuse({"type": "bitcoin"}, "type")
    refuse({"start_datetime": "yesterday"}, "start_datetime")
    refuse({"start_datetime": "2026-12-01"}, "start_datetime")
    refuse({"start_datetime": "2026-12-01T09:00:00Z"}, "start_datetime")
    refuse({"associated_item_ids": "a"}, "associated_item_ids")
    refuse({"scope": "item"}, text="item_id is required")
    refuse({"scope": "category"}, text="category_id is required")
    refuse({"scope": "associated_items"}, text="associated_item_ids is required")
    refuse({"end_datetime": "2000-01-01T00:00"}, text="end_datetime must be after")
    refuse({"discount_value": 150}, text="at most 100")
    assert call("POST", "/api/discounts/create", A, disc(type="fixed", discount_value=150))[0] == 201, "100 is only the percent cap"
    assert call("POST", "/api/discounts/create", A, disc(scope="item", item_id="items_1"))[0] == 201
    assert call("POST", "/api/discounts/create", A, disc(scope="associated_items", associated_item_ids=["i1", "i1", "i2"]))[1]["data"]["associated_item_ids"] == ["i1", "i2"]
    assert call("POST", "/api/discounts/create", A, None, raw="{bad")[0] == 400
    assert call("POST", "/api/discounts/create", A, {})[0] == 400
    # an update that would leave the record inconsistent is refused and not saved
    d = make(A, name="Window", scope="order")
    status, body = call("PUT", f"/api/discounts/update/{d['discount_id']}", A, {"end_datetime": "2000-01-01T00:00"})
    assert status == 400, body
    assert call("GET", f"/api/discounts/id/{d['discount_id']}", A)[1]["data"]["end_datetime"] == d["end_datetime"]
    assert call("PUT", f"/api/discounts/update/{d['discount_id']}", A, {"scope": "item"})[0] == 400, "scope item needs an item_id"
    # unique code
    make(A, name="One", code="DUP1")
    status, body = call("POST", "/api/discounts/create", A, disc(name="Two", code="DUP1"))
    assert status == 409 and "already used" in body["message"], body
    other = make(A, name="Three", code="DUP3")
    assert call("PUT", f"/api/discounts/update/{other['discount_id']}", A, {"code": "DUP1"})[0] == 409
    assert call("PUT", f"/api/discounts/update/{other['discount_id']}", A, {"code": "DUP3"})[0] == 200, "its own code is fine"
    print("PASS validation (per-field errors, dates, percent cap, scope targets, unique code, inconsistent update refused)")


def check_list_and_search():
    B = KEYS["b"]
    make(B, name="Alpha promo", code="AAA1", status="active")
    make(B, name="Beta promo", code="BBB2", scope="category", category_id="c1")
    make(B, name="Gamma", code="CCC3", type="fixed", discount_value=5)
    status, body = call("GET", "/api/discounts/list", B)
    assert status == 200 and [d["name"] for d in body["data"]] == ["Alpha promo", "Beta promo", "Gamma"], body
    assert body["pagination"]["has_more"] is False
    assert [d["name"] for d in call("GET", "/api/discounts/list?q=promo", B)[1]["data"]] == ["Alpha promo", "Beta promo"]
    assert [d["name"] for d in call("GET", "/api/discounts/list?q=ccc", B)[1]["data"]] == ["Gamma"], "q searches the code"
    assert [d["name"] for d in call("GET", "/api/discounts/list?status=active", B)[1]["data"]] == ["Alpha promo"]
    assert [d["name"] for d in call("GET", "/api/discounts/list?type=fixed", B)[1]["data"]] == ["Gamma"]
    assert [d["name"] for d in call("GET", "/api/discounts/list?scope=category", B)[1]["data"]] == ["Beta promo"]
    assert [d["name"] for d in call("GET", "/api/discounts/list?sort=name&order=desc", B)[1]["data"]][0] == "Gamma"
    status, body = call("GET", "/api/discounts/list?limit=2", B)
    assert len(body["data"]) == 2 and body["pagination"]["next_cursor"]
    assert len(call("GET", f"/api/discounts/list?limit=2&cursor={body['pagination']['next_cursor']}", B)[1]["data"]) == 1
    assert call("GET", "/api/discounts/list?colour=red", B)[0] == 400, "an unknown filter is refused"
    # /search is the same list (it was broken before: it called a DAO method that didn't exist)
    status, body = call("GET", "/api/discounts/search?status=active&type=percent", B)
    assert status == 200 and [d["name"] for d in body["data"]] == ["Alpha promo"], body
    assert [d["name"] for d in call("GET", "/api/discounts/status/active", B)[1]["data"]] == ["Alpha promo"]
    print("PASS list (search, filters, sort, paging, unknown filter refused) and /search as an alias of it")


def check_status_routes_and_delete_modes():
    A = KEYS["a"]
    d = make(A, name="Toggle")
    did = d["discount_id"]
    status, body = call("POST", f"/api/discounts/activate/{did}", A)
    assert status == 200 and body["data"]["status"] == "active" and body["data"]["is_active"] is True, body
    assert call("POST", f"/api/discounts/deactivate/{did}", A)[1]["data"]["status"] == "inactive"
    assert call("PUT", f"/api/discounts/update/{did}/status/suspended", A)[1]["data"]["status"] == "suspended"
    assert call("POST", f"/api/discounts/update/{did}/status/active", A)[1]["data"]["status"] == "active"
    assert call("PUT", f"/api/discounts/update/{did}/status/expired", A)[0] == 400
    assert call("POST", "/api/discounts/activate/discounts_000000000000", A)[0] == 404
    # soft delete keeps the record, purge removes it
    status, body = call("DELETE", f"/api/discounts/delete/{did}", A)
    assert status == 200 and body["data"]["status"] == "deleted", body
    assert call("GET", f"/api/discounts/id/{did}", A)[1]["data"]["status"] == "deleted"
    assert call("POST", f"/api/discounts/activate/{did}", A)[0] == 400, "a deleted discount can't be re-activated"
    status, body = call("DELETE", f"/api/discounts/purge/{did}", A)
    assert status == 200, body
    assert call("GET", f"/api/discounts/id/{did}", A)[0] == 404
    print("PASS status routes (activate/deactivate aliases write lowercase), soft delete, purge")


def check_lookup_route():
    A, E = KEYS["a"], ECOM["a"]
    make(A, name="Live", code="LIVE20", status="active")
    make(A, name="Off", code="OFF20", status="inactive")
    make(A, name="Past", code="PAST20", status="active", start_datetime="2000-01-01T00:00", end_datetime="2000-02-01T00:00")
    for key in (A, E):
        status, body = call("GET", "/api/discounts/lookup?code=LIVE20", key)
        assert status == 200 and body["data"]["code"] == "LIVE20", (key, body)
    assert call("GET", "/api/discounts/lookup?code=OFF20", E)[0] == 410
    assert call("GET", "/api/discounts/lookup?code=PAST20", E)[0] == 410
    assert call("GET", "/api/discounts/lookup?code=NOPE", E)[0] == 404
    assert call("GET", "/api/discounts/lookup", E)[0] == 400
    assert call("GET", "/api/discounts/lookup?code=live20", E)[0] == 404, "codes are case-sensitive"
    print("PASS lookup (200 active, 410 inactive or expired, 404 unknown, 400 no code, storefront key allowed)")


def check_bulk():
    A = KEYS["a"]
    status, body = call("POST", "/api/discounts/bulk-create", A, [disc(name="B1", code="BK1"), disc(name="B2", code="BK2"), {"name": "bad"}])
    assert status == 201 and len(body["data"]["created"]) == 2 and len(body["data"]["errors"]) == 1, body
    ids = [d["discount_id"] for d in body["data"]["created"]]
    status, body = call("POST", "/api/discounts/bulk-create", A, disc(name="B3", code="BK1"))
    assert status in (200, 201) and body["data"]["errors"] and "already used" in body["data"]["errors"][0]["error"], body
    for method in ("PUT", "POST"):
        status, body = call(method, "/api/discounts/bulk-update", A, [{"discount_id": ids[0], "description": f"bulk {method}"}, {"discount_id": "nope", "description": "x"}])
        assert status == 200 and len(body["data"]["updated"]) == 1 and len(body["data"]["errors"]) == 1, body
    status, body = call("PUT", "/api/discounts/bulk-upsert", A, [{"code": "BK2", "description": "upserted"}, disc(name="B4", code="BK4")])
    assert status == 200 and len(body["data"]["updated"]) == 1 and len(body["data"]["created"]) == 1, body
    status, body = call("DELETE", "/api/discounts/bulk-delete", A, {"ids": ids})
    assert status == 200, body
    assert call("GET", f"/api/discounts/id/{ids[0]}", A)[1]["data"]["status"] == "deleted"
    print("PASS bulk (partial success, unique code per entry, PUT and POST twins, upsert on code, soft bulk-delete)")


def check_roles_ecom_and_isolation():
    A, B, E = KEYS["a"], KEYS["b"], ECOM["a"]
    did = make(A, name="Private", code="PRIV1")["discount_id"]
    assert call("GET", "/api/discounts/list", E)[0] == 403, "the storefront key can't list"
    assert call("GET", f"/api/discounts/id/{did}", E)[0] == 403
    assert call("POST", "/api/discounts/create", E, disc())[0] == 403
    assert call("POST", f"/api/discounts/activate/{did}", E)[0] == 403
    # staff roles: reads and writes need MANAGER, purge ADMIN
    viewer, manager, admin = (session_for("a", n, r) for n, r in (("disc-viewer", "VIEWER"), ("disc-manager", "MANAGER"), ("disc-admin", "ADMIN")))
    assert staff("GET", "/api/discounts/list", viewer)[0] == 403
    assert staff("GET", f"/api/discounts/id/{did}", manager)[0] == 200
    assert staff("POST", "/api/discounts/create", viewer, disc())[0] == 403
    assert staff("POST", "/api/discounts/create", manager, disc(name="ByManager"))[0] == 201
    assert staff("DELETE", f"/api/discounts/purge/{did}", manager)[0] == 403
    assert staff("DELETE", f"/api/discounts/purge/{did}", admin)[0] == 200
    # tenant isolation
    mine = make(A, name="Mine", code="ISO1")["discount_id"]
    assert call("GET", f"/api/discounts/id/{mine}", B)[0] == 404
    assert call("PUT", f"/api/discounts/update/{mine}", B, {"name": "hijack"})[0] == 404
    assert call("POST", f"/api/discounts/activate/{mine}", B)[0] == 404
    assert call("DELETE", f"/api/discounts/delete/{mine}", B)[0] == 404
    assert call("GET", "/api/discounts/code/ISO1", B)[0] == 404
    assert call("POST", "/api/discounts/create", B, disc(name="Same code", code="ISO1"))[0] == 201, "a code is unique per tenant, not globally"
    assert call("GET", "/api/discounts/lookup?code=ISO1", ECOM["b"])[0] in (404, 410), "the other tenant's code isn't visible"
    print("PASS roles (MANAGER reads/writes, ADMIN purges), storefront key limited to lookup, tenant isolation")


if __name__ == "__main__":
    setup()
    check_crud()
    check_validation()
    check_list_and_search()
    check_status_routes_and_delete_modes()
    check_lookup_route()
    check_bulk()
    check_roles_ecom_and_isolation()
    print("\nAll discount handler checks passed.")
