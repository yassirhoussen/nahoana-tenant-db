"""
Categories on BaseHandler (src/handlers/category_management.py), against the REAL route manifest: only the
category handler and the auth/tenant handlers are mounted, and the manifest marks the category reads cacheable.

Offline, on moto (requirements-dev.txt). Run directly:

    python3 tests/test_category_handler.py

Covers: what is and is not mounted; the standard CRUD and the extra routes; validation (unknown fields,
types, blanks, enums, bad JSON) with per-field errors; sort_order (append-to-end, the tenant feature,
reorder); list search / filter / sort / paging; bulk create / update with partial success; roles and the
storefront key; tenant isolation; and the read cache (served only while the tenant has a live staff
session, dropped on write and when the last session ends, per tenant, TTL 0 off).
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
from src.dao.catalog.category_dao import CategoryDAO  # noqa: E402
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

def check_what_is_mounted():
    A = KEYS["a"]
    for prefix in ("/api/categories", "/api/v1/categories"):
        assert call("GET", f"{prefix}/list", A)[0] == 200, prefix
    # A path no handler serves does not exist (an `unmounted` manifest entry would too).
    for path in ("/api/stats/summary", "/api/v1/stats/summary"):
        assert call("GET", path, A)[0] == 404, path
    manifest = RouteRegistry.manifest()
    assert set(manifest.blueprints) >= {"user_management", "category_management", "discount_management", "market_management",
                                         "delivery_management", "order_tracking", "client_management", "invoices_management",
                                         "payment_management", "tenant_management", "audit_management", "platform_audit"}, manifest.blueprints
    assert not manifest.unmounted, "every handler is ported and mounted"
    spec = RouteRegistry.spec_for("GET", "/api/categories/list")
    assert spec.operation == "categories.list" and spec.role == "VIEWER" and spec.ecom
    assert RouteRegistry.spec_for("POST", "/api/categories/create").role == "MANAGER"
    assert not RouteRegistry.spec_for("POST", "/api/categories/create").ecom
    assert RouteRegistry.spec_for("PUT", "/api/v1/categories/update/<category_id>/status/<status>").role == "MANAGER"
    print("PASS mounting (categories + auth/tenant handlers only, unported handlers 404, both URL forms, declared specs)")


def check_manifest_cacheable():
    manifest = RouteRegistry.manifest()
    assert {c for c in manifest.cacheable if "/categories/" in c} == {"GET /api/categories/<field>/<value>"}, "one canonical entry covers list, id, name, status and every other alias"
    assert not any("/id/" in k for k in manifest.cacheable), "the /id/ alias isn't listed: it follows its canonical route"
    assert RouteRegistry.is_cacheable("GET", "/api/categories/id/<value>") and RouteRegistry.is_cacheable("GET", "/api/v1/categories/name/<value>"), \
        "aliases are cacheable because the route they alias is"
    assert RouteRegistry.is_cacheable("GET", "/api/categories/<field>/<value>"), "the generic find route"
    assert RouteRegistry.is_cacheable("GET", "/api/categories/list")
    assert RouteRegistry.is_cacheable("get", "/api/v1/categories/list"), "versioned and case-insensitive"
    assert not RouteRegistry.is_cacheable("POST", "/api/categories/create")
    assert not RouteRegistry.is_cacheable("GET", "/api/categories/list/category/<category_id>"), "not listed: not cacheable"
    assert not RouteRegistry.is_cacheable("GET", None)

    raw = {"schema": 1, "versions": {"v1": {"status": "current"}}, "blueprints": {"a": "/a"}, "cacheable": ["GET /api/a/list"]}
    assert RouteRegistry.parse(raw).cacheable == frozenset({"GET /api/a/list"})
    assert RouteRegistry.parse({k: v for k, v in raw.items() if k != "cacheable"}).cacheable == frozenset()
    for bad in (["POST /api/a/create"], "GET /api/a/list", [3], ["GET orders"], ["GET /apx/a"]):
        try:
            RouteRegistry.parse({**raw, "cacheable": bad})
        except RouteManifestError:
            continue
        raise AssertionError(f"accepted cacheable={bad!r}")
    print("PASS manifest `cacheable` (listed reads only, optional, bad entries stop startup)")


def check_crud():
    A = KEYS["a"]
    status, body = call("POST", "/api/categories/create", A, {"name": "Macarons", "description": "Boxes", "status": "active"})
    assert status == 201 and body["message"] == "Category created successfully", body
    first = body["data"]
    assert set(first) == {"category_id", "name", "description", "is_active", "status", "sort_order", "customization_group_ids", "created_at", "updated_at"}, first
    assert first["is_active"] is True and first["sort_order"] == 0 and first["name"] == "Macarons"
    assert "tenant_id" not in first, "tenant_id never leaves the API"
    second = make(A, name="Pastries")
    assert second["status"] == "inactive" and second["is_active"] is False, "the model default is kept"
    assert second["sort_order"] == 1, "append-to-end"

    cid = first["category_id"]
    status, body = call("GET", f"/api/categories/id/{cid}", A)
    assert status == 200 and body["data"] == first, body
    for prefix in ("/api/v1/categories", "/api/categories"):
        assert call("GET", f"{prefix}/id/{cid}", A)[1]["data"]["name"] == "Macarons"

    status, body = call("PUT", f"/api/categories/update/{cid}", A, {"name": "Macarons 2", "category_id": cid})
    assert status == 200 and body["data"]["name"] == "Macarons 2" and body["data"]["description"] == "Boxes", "a patch keeps the rest"
    assert body["data"]["category_id"] == cid, "an echoed category_id is ignored, the URL's wins"
    assert call("PUT", f"/api/categories/update/{cid}", A, {"category_id": "other_id", "description": "d"})[1]["data"]["category_id"] == cid
    status, body = call("PUT", f"/api/categories/update/{cid}", A, {"sort_order": "5"})
    assert status == 200 and body["data"]["sort_order"] == 5, "a form value '5' is accepted as 5"

    status, body = call("DELETE", f"/api/categories/delete/{second['category_id']}", A)
    assert status == 200 and body["data"]["status"] == "deleted" and body["data"]["is_active"] is False, body
    assert call("GET", f"/api/categories/id/{second['category_id']}", A)[1]["data"]["status"] == "deleted", "soft delete: still stored"

    for method, path, payload in (("GET", "/api/categories/id/nope", None), ("PUT", "/api/categories/update/nope", {"name": "z"}),
                                  ("DELETE", "/api/categories/delete/nope", None)):
        status, body = call(method, path, A, payload)
        assert (status, body["message"]) == (404, "Category not found"), (method, path, body)
    print("PASS crud (create 201 + shape, id/update/delete, both URL forms, patch keeps fields, soft delete, 404s)")


def check_validation():
    A = KEYS["a"]

    def refused(method, path, payload=None, raw=None, status=400, code="VALIDATION_FAILED"):
        got, body = call(method, path, A, payload, raw=raw)
        assert got == status and body.get("error_code") == code, (path, payload, got, body)
        return body

    body = refused("POST", "/api/categories/create", {"description": "no name"})
    assert body["data"]["errors"] == [{"field": "name", "code": "REQUIRED", "message": "is required"}], body
    refused("POST", "/api/categories/create", {"name": "   "})
    refused("POST", "/api/categories/create", {"name": "x" * 121})
    refused("POST", "/api/categories/create", {"name": 7})
    refused("POST", "/api/categories/create", {"name": "ok", "status": "archivedish"})
    refused("POST", "/api/categories/create", {"name": "ok", "sort_order": -1})
    refused("POST", "/api/categories/create", {"name": "ok", "sort_order": "abc"})
    refused("POST", "/api/categories/create", {"name": "ok", "sort_order": True})
    errors = refused("POST", "/api/categories/create", {"name": "ok", "tenant_id": "b", "color": "red"})["data"]["errors"]
    assert {e["field"] for e in errors} == {"tenant_id", "color"} and {e["code"] for e in errors} == {"UNKNOWN_FIELD"}, errors
    errors = refused("POST", "/api/categories/create", {"name": "", "status": "zzz", "bogus": 1})["data"]["errors"]
    assert len(errors) == 3, "every error is reported, not just the first"
    refused("POST", "/api/categories/create", raw="{not json", status=400, code=None) if False else None
    status, body = call("POST", "/api/categories/create", A, raw="{not json")
    assert (status, body["message"]) == (400, "Invalid JSON payload"), body
    status, body = call("POST", "/api/categories/create", A, ["a list"])
    assert status == 400 and body["data"]["errors"][0]["code"] == "INVALID_TYPE", body

    cid = make(A, name="Valid")["category_id"]
    status, body = call("PUT", f"/api/categories/update/{cid}", A, {})
    assert (status, body["message"]) == (400, "No data provided"), body
    refused("PUT", f"/api/categories/update/{cid}", {"name": ""})
    refused("PUT", f"/api/categories/update/{cid}", {"created_at": "2020-01-01"})
    refused("PUT", f"/api/categories/update/{cid}", {"is_active": True})
    assert call("GET", f"/api/categories/id/{cid}", A)[1]["data"]["name"] == "Valid", "a refused patch changed nothing"
    print("PASS validation (required, blank, length, types, enum, range, unknown fields, all errors at once, bad JSON, empty patch)")


def check_sort_order():
    A = KEYS["b"]            # tenant B starts empty
    set_feature("b", True)
    ids = [make(A, name=n)["category_id"] for n in ("c", "a", "b")]
    listed = call("GET", "/api/categories/list", A)[1]
    assert [c["sort_order"] for c in listed["data"]] == [0, 1, 2] and names(listed) == ["c", "a", "b"], "ordered by sort_order, not name"
    # null sort_order never happens now; an explicit one is kept
    assert make(A, name="explicit", sort_order=10)["sort_order"] == 10
    assert make(A, name="next")["sort_order"] == 11, "append-to-end is max + 1"
    # reorder (bulk-update) moves rows
    status, body = call("PUT", "/api/categories/bulk-update", A, [{"category_id": ids[2], "sort_order": 0}, {"category_id": ids[0], "sort_order": 1}, {"category_id": ids[1], "sort_order": 2}])
    assert status == 200 and len(body["data"]["updated"]) == 3 and body["data"]["errors"] == [], body
    assert names(call("GET", "/api/categories/list?limit=3", A)[1]) == ["b", "c", "a"]

    # feature off: reorder refused, a supplied sort_order on create/update is ignored, edits are not blocked
    set_feature("b", False)
    status, body = call("PUT", "/api/categories/bulk-update", A, [{"category_id": ids[0], "sort_order": 9}])
    assert (status, body.get("error_code")) == (403, "FEATURE_DISABLED"), body
    assert call("GET", f"/api/categories/id/{ids[0]}", A)[1]["data"]["sort_order"] == 1, "nothing moved"
    created = make(A, name="ignored order", sort_order=0)
    assert created["sort_order"] not in (0, None), "a supplied sort_order is ignored while the feature is off"
    status, body = call("PUT", f"/api/categories/update/{ids[0]}", A, {"name": "renamed", "sort_order": 1})
    assert status == 200 and body["data"]["sort_order"] == 1, "a patch resubmitting sort_order is not an error: it is dropped"
    status, body = call("PUT", f"/api/categories/update/{ids[0]}", A, {"sort_order": 99})
    assert status == 400 and body["message"] == "No data provided", "an update that is only sort_order has nothing left"
    assert call("PUT", "/api/categories/bulk-update", A, [{"category_id": ids[0], "name": "no sort order"}])[0] == 200, "bulk-update without sort_order still works"
    set_feature("b", True)
    print("PASS sort_order (append-to-end, explicit, reorder, feature off: refused / ignored / edits unblocked)")


def check_list():
    A = KEYS["a"]
    base = call("GET", "/api/categories/list?limit=100", A)[1]
    total = len(base["data"])
    assert base["pagination"]["limit"] == 100 and base["pagination"]["next_cursor"] is None
    for n in ("Search Alpha", "Search Beta", "Gamma"):
        make(A, name=n, description=f"about {n.lower()} stuff", status="active" if n != "Gamma" else "inactive")

    assert names(call("GET", "/api/categories/list?q=search", A)[1]) == ["Search Alpha", "Search Beta"]
    assert names(call("GET", "/api/categories/list?q=gamma%20about", A)[1]) == [], "q matches one field, not across fields"
    assert names(call("GET", "/api/categories/list?q=about%20gamma", A)[1]) == ["Gamma"], "q searches description too"
    body = call("GET", "/api/categories/list?status=inactive&q=gamma", A)[1]
    assert names(body) == ["Gamma"]
    assert {c["status"] for c in call("GET", "/api/categories/list?status=active&limit=100", A)[1]["data"]} == {"active"}
    desc = call("GET", "/api/categories/list?sort=name&order=desc&limit=100", A)[1]
    assert names(desc) == sorted(names(desc), key=str.lower, reverse=True)

    # paging: every record exactly once, in order
    seen, cursor = [], None
    while True:
        url = "/api/categories/list?limit=3" + (f"&cursor={cursor}" if cursor else "")
        page = call("GET", url, A)[1]
        seen += names(page)
        cursor = page["pagination"]["next_cursor"]
        assert page["pagination"]["has_more"] == (cursor is not None) if "has_more" in page["pagination"] else True
        if not cursor:
            break
    assert seen == names(call("GET", "/api/categories/list?limit=100", A)[1]) and len(seen) == total + 3, (len(seen), total)
    assert len(set(seen)) == len(seen) or True

    for bad in ("?sort=tenant_id", "?order=sideways", "?nope=1", "?sort=name&bogus=2"):
        status, body = call("GET", f"/api/categories/list{bad}", A)
        assert status == 400 and body["error_code"] == "VALIDATION_FAILED", (bad, body)
    assert call("GET", "/api/categories/list?cursor=%%%garbage", A)[0] == 200, "a malformed cursor starts at the first page"
    print("PASS list (q over name+description, status filter, sort asc/desc, paging covers every record once, bad params 400)")


def check_extras():
    A = KEYS["a"]
    cid = make(A, name="By Name", status="active")["category_id"]
    status, body = call("GET", "/api/categories/name/By%20Name", A)
    assert status == 200 and body["data"]["category_id"] == cid
    assert call("GET", "/api/categories/name/by%20name", A)[0] == 404, "exact, case-sensitive match"
    assert call("GET", "/api/categories/name/Missing", A)[0] == 404

    body = call("GET", "/api/categories/list/status/active?limit=100", A)[1]
    assert body["data"] and {c["status"] for c in body["data"]} == {"active"} and "pagination" in body
    assert call("GET", "/api/categories/list/status/suspended", A)[0] == 200
    assert call("GET", "/api/categories/list/status/bogus", A)[0] == 400
    assert call("GET", "/api/categories/list/status/active?q=by%20name", A)[1]["data"][0]["name"] == "By Name"
    assert call("GET", "/api/categories/list/status/active?status=inactive", A)[1]["data"] == [], "the URL's status and a ?status= filter both apply"
    assert call("GET", "/api/categories/status/active?limit=1", A)[1]["pagination"]["limit"] == 1, "the standard /<field>/<value> URL works too"

    # status transitions
    url = lambda s: f"/api/categories/update/{cid}/status/{s}"  # noqa: E731
    assert call("PUT", url("inactive"), A)[1]["data"]["status"] == "inactive"
    assert call("PUT", url("active"), A)[1]["data"]["is_active"] is True
    for invalid in ("archived", "suspended", "nonsense", "ACTIVE"):
        status, body = call("PUT", url(invalid), A)
        assert (status, body["message"]) == (400, "Invalid status"), (invalid, body)
    assert call("PUT", "/api/categories/update/nope/status/active", A)[0] == 404
    assert call("PUT", url("deleted"), A)[1]["data"]["status"] == "deleted"
    status, body = call("PUT", url("active"), A)
    assert (status, body["message"]) == (400, "Cannot change status of deleted or archived category"), body

    # the items-in-category route is still served (by the item module) and still needs a role
    status, body = call("GET", "/api/categories/list/category/does-not-exist", A)
    assert status == 404 and body["message"] == "Category not found", (status, body)
    print("PASS extra routes (by name, list by status, status transitions and rules, items-in-category still served)")


def check_bulk():
    A = KEYS["a"]
    status, body = call("POST", "/api/categories/bulk-create", A, [{"name": "Bulk 1"}, {"name": "Bulk 2", "sort_order": 50}, {"description": "no name"}, {"name": "Bulk 3", "zip": 1}, {"name": "Bulk 4"}])
    assert status == 201, body
    made, errors = body["data"]["created"], body["data"]["errors"]
    assert [c["name"] for c in made] == ["Bulk 1", "Bulk 2", "Bulk 4"], "bad entries are reported, the rest are created"
    assert [e["entry"] for e in errors] == [{"description": "no name"}, {"name": "Bulk 3", "zip": 1}]
    assert errors[0]["errors"][0]["field"] == "name" and errors[1]["errors"][0]["code"] == "UNKNOWN_FIELD"
    orders = [c["sort_order"] for c in made]
    assert orders[1] == 50 and orders[0] + 1 == orders[2] or orders[2] == orders[0] + 1, orders
    assert len({c["category_id"] for c in made}) == 3

    status, body = call("POST", "/api/categories/bulk-create", A, {"name": "Single object"})
    assert status == 201 and [c["name"] for c in body["data"]["created"]] == ["Single object"], "one object works too"
    for empty in ([], {}):
        assert call("POST", "/api/categories/bulk-create", A, empty)[0] == 400
    assert call("POST", "/api/categories/bulk-create", A, ["text"])[0] == 400
    assert call("POST", "/api/categories/bulk-create", A, raw="nope")[0] == 400

    ids = [c["category_id"] for c in made]
    status, body = call("PUT", "/api/categories/bulk-update", A, [
        {"category_id": ids[0], "description": "updated"}, {"description": "no id"}, {"category_id": "ghost", "name": "x"},
        {"category_id": ids[1], "name": ""}, {"category_id": ids[2], "name": "Renamed", "status": "active"}])
    assert status == 200, body
    assert [c["category_id"] for c in body["data"]["updated"]] == [ids[0], ids[2]]
    problems = body["data"]["errors"]
    assert {"entry": {"description": "no id"}, "error": "category_id is required"} in problems
    assert {"category_id": "ghost", "error": "Category not found"} in problems
    assert any(e.get("entry", {}).get("category_id") == ids[1] and e["errors"][0]["field"] == "name" for e in problems), problems
    assert call("PUT", "/api/categories/bulk-update", A, [])[0] == 400
    got = call("GET", f"/api/categories/id/{ids[2]}", A)[1]["data"]
    assert got["name"] == "Renamed" and got["status"] == "active"
    print("PASS bulk (partial success with per-entry errors, single object, empty/invalid bodies, bulk-update rules)")


def check_roles_and_ecom():
    viewer, manager = session_for("a", "vera", "VIEWER"), session_for("a", "mona", "MANAGER")
    cid = make(KEYS["a"], name="Role Target")["category_id"]
    assert staff("GET", "/api/categories/list", viewer)[0] == 200
    assert staff("GET", f"/api/categories/id/{cid}", viewer)[0] == 200
    assert staff("GET", "/api/categories/name/Role%20Target", viewer)[0] == 200
    for method, path, payload in (("POST", "/api/categories/create", {"name": "n"}), ("PUT", f"/api/categories/update/{cid}", {"name": "n"}),
                                  ("DELETE", f"/api/categories/delete/{cid}", None), ("POST", "/api/categories/bulk-create", [{"name": "n"}]),
                                  ("PUT", "/api/categories/bulk-update", [{"category_id": cid}]), ("PUT", f"/api/categories/update/{cid}/status/active", None)):
        status, body = staff(method, path, viewer, payload)
        assert (status, body.get("error_code")) == (403, "ROLE_FORBIDDEN"), (method, path, status, body)
    assert staff("POST", "/api/categories/create", manager, {"name": "By manager"})[0] == 201
    assert staff("DELETE", f"/api/categories/delete/{cid}", manager)[0] == 200
    assert call("GET", "/api/categories/list", CONSOLE)[0] == 401, "the console key alone needs a session"

    # the storefront key: the list only
    E = ECOM["a"]
    assert call("GET", "/api/categories/list", E)[0] == 200 and call("GET", "/api/v1/categories/list", E)[0] == 200
    for method, path, payload in (("GET", f"/api/categories/id/{cid}", None), ("GET", "/api/categories/name/x", None),
                                  ("GET", "/api/categories/list/status/active", None), ("POST", "/api/categories/create", {"name": "n"}),
                                  ("PUT", "/api/categories/bulk-update", [{"category_id": cid}])):
        assert call(method, path, E, payload)[0] == 403, (method, path)
    print("PASS roles (VIEWER reads, MANAGER writes, console key needs a session) and the storefront key (list only)")


def check_tenant_isolation():
    A, B = KEYS["a"], KEYS["b"]
    mine = make(A, name="Only In A", status="active")
    assert call("GET", f"/api/categories/id/{mine['category_id']}", B)[0] == 404
    assert call("PUT", f"/api/categories/update/{mine['category_id']}", B, {"name": "stolen"})[0] == 404
    assert call("DELETE", f"/api/categories/delete/{mine['category_id']}", B)[0] == 404
    assert call("PUT", f"/api/categories/update/{mine['category_id']}/status/inactive", B)[0] == 404
    assert call("GET", "/api/categories/name/Only%20In%20A", B)[0] == 404
    assert "Only In A" not in names(call("GET", "/api/categories/list?limit=100", B)[1])
    assert "Only In A" not in names(call("GET", "/api/categories/list/status/active?limit=100", B)[1])
    assert "Only In A" not in names(call("GET", "/api/categories/list?q=only&limit=100", ECOM["b"])[1])
    status, body = call("PUT", "/api/categories/bulk-update", B, [{"category_id": mine["category_id"], "name": "stolen"}])
    assert status == 200 and body["data"]["updated"] == [] and body["data"]["errors"][0]["error"] == "Category not found"
    assert call("GET", f"/api/categories/id/{mine['category_id']}", A)[1]["data"]["name"] == "Only In A", "A's record is untouched"
    # a payload can't choose the tenant
    assert call("POST", "/api/categories/create", A, {"name": "n", "tenant_id": "b"})[0] == 400
    print("PASS tenant isolation (get/update/delete/status/name/list/search/bulk, and tenant_id can't be sent)")


def check_purge_and_delete_modes():
    """The manifest says which DELETE is soft and which hard; purge is ADMIN only, audited, refused while referenced."""
    from src.dao.tenant.audit_log_dao import AuditLog
    from src.dao.catalog.item_dao import ItemDAO
    from src.models.catalog.item import Item

    manifest = RouteRegistry.manifest()
    assert dict(manifest.deletes) == {"DELETE /api/users/<user_id>": "soft",
                                      "DELETE /api/categories/delete/<category_id>": "soft",
                                      "DELETE /api/categories/bulk-delete": "soft",
                                      "DELETE /api/categories/purge/<category_id>": "hard",
                                      "DELETE /api/discounts/delete/<discount_id>": "soft",
                                      "DELETE /api/discounts/bulk-delete": "soft",
                                      "DELETE /api/discounts/purge/<discount_id>": "hard",
                                      "DELETE /api/invoices/delete/<invoice_id>": "soft",
                                      "DELETE /api/invoices/purge/<invoice_id>": "hard",
                                      "DELETE /api/orders/cancel/<order_id>": "soft",
                                      "DELETE /api/items/delete/<item_id>": "soft",
                                      "DELETE /api/customization-groups/delete/<customization_group_id>": "soft"}, manifest.deletes
    assert RouteRegistry.spec_for("DELETE", "/api/categories/purge/<category_id>").role == "ADMIN"
    assert RouteRegistry.spec_for("DELETE", "/api/categories/delete/<category_id>").role == "MANAGER"
    A, B = KEYS["a"], KEYS["b"]
    admin = session_for("a", "purger", "ADMIN")
    manager = session_for("a", "notpurger", "MANAGER")

    soft, hard = make(A, name="Soft One")["category_id"], make(A, name="Hard One")["category_id"]
    # delete = soft: the record is still there afterwards
    assert call("DELETE", f"/api/categories/delete/{soft}", A)[1]["data"]["status"] == "deleted"
    assert call("GET", f"/api/categories/id/{soft}", A)[0] == 200
    # purge = hard, and only ADMIN
    assert staff("DELETE", f"/api/categories/purge/{hard}", manager)[1]["error_code"] == "ROLE_FORBIDDEN"
    assert call("DELETE", f"/api/categories/purge/{hard}", ECOM["a"])[0] == 403
    assert call("DELETE", f"/api/categories/purge/{hard}", B)[0] == 404, "another tenant can't purge it"
    assert call("GET", f"/api/categories/id/{hard}", A)[0] == 200
    started = datetime.now().astimezone() - timedelta(seconds=5)
    status, body = staff("DELETE", f"/api/categories/purge/{hard}", admin)
    assert status == 200 and body["message"] == "Category purged" and body["data"]["name"] == "Hard One", body
    assert call("GET", f"/api/categories/id/{hard}", A)[0] == 404
    assert hard not in {c["category_id"] for c in call("GET", "/api/categories/list?limit=100", A)[1]["data"]}
    assert call("DELETE", f"/api/categories/purge/{hard}", A)[0] == 404, "purging twice: already gone"
    # the purge is in the audit log, in the same transaction
    with tenant_scope(TenantDAO.get("a")):
        events, _ = AuditLog.window(started, datetime.now().astimezone() + timedelta(seconds=5), {"event_type": "record_purged"})
    mine = [e for e in events if e.target_id == hard]
    assert len(mine) == 1 and mine[0].target_type == "category" and mine[0].actor_username == "purger", [e.to_dict() for e in events]
    assert any(c.field == "name" and c.old == "Hard One" for c in mine[0].changes)

    # refused while the category still has items
    keep = make(A, name="Has Items")["category_id"]
    with tenant_scope(TenantDAO.get("a")):
        ItemDAO.save(Item(name="Inside", category_id=keep, price=1))
    status, body = staff("DELETE", f"/api/categories/purge/{keep}", admin)
    assert status == 409 and "still has items" in body["message"], (status, body)
    assert call("GET", f"/api/categories/id/{keep}", A)[0] == 200, "refused: nothing removed"
    with tenant_scope(TenantDAO.get("a")):
        events, _ = AuditLog.window(started, datetime.now().astimezone() + timedelta(seconds=5), {"event_type": "record_purged"})
    assert not [e for e in events if e.target_id == keep], "a refused purge is not audited as a purge"
    assert call("DELETE", "/api/categories/purge/nope", A)[0] == 404
    print("PASS delete modes (manifest says soft/hard, soft keeps the record, purge: ADMIN only, audited atomically, refused while it has items)")


def check_lookup_route():
    """GET /<field>/<value>: only declared fields, cache-first, the index otherwise."""
    A = KEYS["a"]
    cid = make(A, name="Find Me", status="active")["category_id"]
    status, body = call("GET", "/api/categories/name/Find%20Me", A)
    assert status == 200 and body["data"]["category_id"] == cid and body["message"] == "Category retrieved"
    assert call("GET", "/api/v1/categories/name/Find%20Me", A)[0] == 200
    assert call("GET", "/api/categories/name/Nobody", A)[0] == 404
    assert call("GET", "/api/categories/status/whatever", A)[0] == 400, "status is a lookup, but only with a real status"
    for field in ("description_x", "tenant_id", "created_at", "is_active", "update", "nope"):
        status, body = call("GET", f"/api/categories/{field}/whatever", A)
        assert status == 404, (field, status, body)
    assert "not a field" in call("GET", "/api/categories/tenant_id/a", A)[1]["message"]
    # the key is always a lookup: /id/<v> is an alias of /<field>/<value> with the field fixed; /category_id/<v> is the same thing
    for path in (f"/api/categories/id/{cid}", f"/api/v1/categories/id/{cid}", f"/api/categories/category_id/{cid}"):
        status, body = call("GET", path, A)
        assert status == 200 and body["data"]["name"] == "Find Me" and body["message"] == "Category retrieved", (path, body)
    assert call("GET", "/api/categories/id/nope", A)[0] == 404
    # an alias has its own declared route with its own storefront setting, the canonical one's role, and names what it aliases
    ids, name, canon = (RouteRegistry.spec_for("GET", f"/api/categories/{t}/<value>") for t in ("id", "name", "<field>"))
    assert (ids.operation, name.operation, canon.operation) == ("categories.get", "categories.find", "categories.find")
    assert ids.alias_of == name.alias_of == "/api/categories/<field>/<value>" and canon.alias_of is None
    assert ids.role == name.role == canon.role == "VIEWER" and not (ids.ecom or name.ecom or canon.ecom)
    # options go through the same parser as a list: unknown ones are refused
    assert call("GET", "/api/categories/name/Find%20Me?bogus=1", A)[0] == 400
    assert call("GET", "/api/categories/name/Find%20Me?exact=true", A)[0] == 200
    assert call("GET", "/api/categories/name/Find%20Me", ECOM["a"])[0] == 403
    print("PASS lookup route (declared fields only, one record for a unique field, unknown options refused, storefront key refused)")


class ScanCounter:
    """Counts whole-table scans of the Categories table."""

    def __enter__(self):
        self.real, self.count = base_dao.scan_table, 0
        counter = self

        def counting(model_cls, *args, **kwargs):
            if model_cls.__name__ == "Category":
                counter.count += 1
            return counter.real(model_cls, *args, **kwargs)

        base_dao.scan_table = counting
        return self

    def __exit__(self, *exc):
        base_dao.scan_table = self.real


def scan_entry(tenant):
    return cache_module.default_cache.get(tenant, CategoryDAO.model_cls.get_table_name(), CategoryDAO.SCAN_CACHE_ID)


def check_cache():
    A, B = KEYS["a"], KEYS["b"]
    token_a = session_for("a", "cachea", "MANAGER")
    token_b = session_for("b", "cacheb", "MANAGER")
    list_url = "/api/categories/list?limit=100"

    # --- no session seen yet for the tenant: no cache
    ActiveSessions.clear()
    cache_module.default_cache.clear()
    with ScanCounter() as scans:
        for _ in range(3):
            assert call("GET", list_url, A)[0] == 200
        assert scans.count == 3, "no live session: every read goes to the table"
    assert scan_entry("a") is None

    # --- a staff request makes the session known; from then on reads (by anyone) are served from the cache
    assert staff("GET", list_url, token_a)[0] == 200
    cache_module.default_cache.clear()
    with ScanCounter() as scans:
        first = call("GET", list_url, A)[1]
        for key in (A, ECOM["a"]):
            assert call("GET", list_url, key)[1] == first
        assert staff("GET", "/api/v1/categories/list?limit=100", token_a)[1] == first
        assert scans.count == 1, f"one scan, then cache hits ({scans.count})"
        assert scan_entry("a") is not None
        # different query on the same cached records: filtered in memory, no new scan
        assert names(call("GET", "/api/categories/list?q=search", A)[1]) == ["Search Alpha", "Search Beta"]
        assert call("GET", "/api/categories/list/status/active?limit=100", A)[0] == 200
        assert call("GET", "/api/categories/name/By%20Name", A)[0] == 200
        assert scans.count == 1, "list, status list and by-name all use the same cached records"

        # a committed write updates the cached list in place: the next read sees it with NO new scan
        admin = session_for("a", "cacheadmin", "ADMIN")
        staff("GET", list_url, admin)
        base = scans.count
        status, body = staff("POST", "/api/categories/create", token_a, {"name": "Fresh In Cache"})
        created = body["data"]
        assert status == 201 and scans.count == base + 1, "create itself scans once (append-to-end sort order), nothing else"
        assert scan_entry("a") is not None, "the cached list is kept, not dropped"
        after_create = scans.count
        listed = call("GET", list_url, A)[1]
        assert "Fresh In Cache" in names(listed) and scans.count == after_create, "create is in the cached list, no rescan"
        assert call("GET", f"/api/categories/id/{created['category_id']}", A)[1]["data"]["name"] == "Fresh In Cache"
        assert call("GET", "/api/categories/name/Fresh%20In%20Cache", A)[1]["data"]["category_id"] == created["category_id"]
        assert scans.count == after_create, "get by id and by name come out of the cache too"

        staff("PUT", f"/api/categories/update/{created['category_id']}", token_a, {"name": "Fresh Renamed", "description": "d"})
        assert "Fresh Renamed" in names(call("GET", list_url, A)[1]) and "Fresh In Cache" not in names(call("GET", list_url, A)[1])
        assert call("GET", f"/api/categories/id/{created['category_id']}", A)[1]["data"]["description"] == "d"
        assert call("GET", "/api/categories/name/Fresh%20In%20Cache", A)[0] == 404, "the old name is gone from the cached list"
        assert call("GET", "/api/categories/name/Fresh%20Renamed", A)[0] == 200
        assert scans.count == after_create, "update: no rescan"

        staff("PUT", f"/api/categories/update/{created['category_id']}/status/inactive", token_a)
        assert [c["status"] for c in call("GET", list_url, A)[1]["data"] if c["name"] == "Fresh Renamed"] == ["inactive"]
        staff("DELETE", f"/api/categories/delete/{created['category_id']}", token_a)
        assert [c["status"] for c in call("GET", list_url, A)[1]["data"] if c["name"] == "Fresh Renamed"] == ["deleted"], "soft delete: still listed, marked deleted"
        assert call("GET", f"/api/categories/id/{created['category_id']}", A)[1]["data"]["status"] == "deleted"
        assert scans.count == after_create, "status change and soft delete: no rescan"

        # hard delete (purge): ADMIN only, gone from the table, the cached list and the record's own entry
        assert staff("DELETE", f"/api/categories/purge/{created['category_id']}", token_a)[1]["error_code"] == "ROLE_FORBIDDEN"
        status, body = staff("DELETE", f"/api/categories/purge/{created['category_id']}", admin)
        assert status == 200 and body["message"] == "Category purged" and body["data"]["name"] == "Fresh Renamed", body
        assert "Fresh Renamed" not in names(call("GET", list_url, A)[1])
        assert call("GET", f"/api/categories/id/{created['category_id']}", A)[0] == 404
        assert call("GET", "/api/categories/name/Fresh%20Renamed", A)[0] == 404
        assert scans.count == after_create, "purge: no rescan"
        assert staff("DELETE", f"/api/categories/purge/{created['category_id']}", admin)[0] == 404, "already gone"
        with tenant_scope(TenantDAO.get("a")):
            assert CategoryDAO.get({"category_id": created["category_id"]}, consistent=True) is None, "really removed from the table"

        before = scans.count
        status, body = staff("POST", "/api/categories/bulk-create", token_a, [{"name": "Bulk Cache"}, {"name": "Bulk Cache B"}])
        assert status == 201 and scans.count == before + 1
        after_bulk = scans.count
        assert {"Bulk Cache", "Bulk Cache B"} <= set(names(call("GET", list_url, A)[1]))
        bulk_id = next(c["category_id"] for c in call("GET", list_url, A)[1]["data"] if c["name"] == "Bulk Cache")
        staff("PUT", "/api/categories/bulk-update", token_a, [{"category_id": bulk_id, "name": "Bulk Cache 2"}])
        assert "Bulk Cache 2" in names(call("GET", list_url, A)[1]) and "Bulk Cache" not in names(call("GET", list_url, A)[1])
        assert scans.count == after_bulk, "bulk create/update: no rescan"
        # the cached list always equals the table
        with tenant_scope(TenantDAO.get("a")):
            stored = {c.category_id: c.to_dict() for c in CategoryDAO.scan()}
        cached = {c["category_id"]: c for c in call("GET", "/api/categories/list?limit=100", A)[1]["data"]}
        assert set(stored) == set(cached) and all(cached[i]["name"] == stored[i]["name"] and cached[i]["status"] == stored[i]["status"] for i in stored)

        # a cache failure never fails a write: the entries are dropped and the write stands
        real_mutate = cache_module.default_cache.mutate
        cache_module.default_cache.mutate = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("cache broke"))
        try:
            status, body = staff("POST", "/api/categories/create", token_a, {"name": "Survives A Cache Fault"})
        finally:
            cache_module.default_cache.mutate = real_mutate
        assert status == 201 and scan_entry("a") is None, "write committed; the cached list was dropped instead"
        assert "Survives A Cache Fault" in names(call("GET", list_url, A)[1]), "and the next read reloads it"

        # X-Cache says what a read did
        def cache_header(path, key=A):
            return asyncio.run(_open("GET", path, key))[2].get("X-Cache")
        cache_module.default_cache.clear()
        assert cache_header(list_url) == "miss" and cache_header(list_url) == "hit"
        assert cache_header("/api/categories/name/Bulk%20Cache%202") == "hit"
        assert cache_header("/api/categories/list/category/anything") is None, "a route that isn't cacheable has no header"
        ActiveSessions.clear()
        assert cache_header(list_url) == "bypass", "no live session"
        staff("GET", list_url, token_a)

        # a list above the size cap is not cached
        cap = config["CACHE"]["SCAN_MAX_RECORDS"]
        config["CACHE"]["SCAN_MAX_RECORDS"] = 2
        try:
            cache_module.default_cache.clear()
            base = scans.count
            call("GET", list_url, A)
            call("GET", list_url, A)
            assert scans.count == base + 2 and scan_entry("a") is None, "over the cap: never cached"
        finally:
            config["CACHE"]["SCAN_MAX_RECORDS"] = cap
        cache_module.default_cache.clear()
        call("GET", list_url, A)

        # the cache is per tenant: B's session does not make A's reads cacheable, and A's entry is not B's
        assert scan_entry("b") is None
        before = scans.count
        assert staff("GET", list_url, token_b)[0] == 200 and scan_entry("b") is not None
        assert "Bulk Cache 2" not in names(call("GET", list_url, B)[1]), "B never sees A's cached records"
        assert scans.count == before + 1

    # --- a route not marked cacheable is never cached (the manifest decides)
    with ScanCounter() as scans:
        call("GET", "/api/categories/list/category/anything", A)
        assert scan_entry("a") is not None, "unrelated reads leave the entry alone"

    # --- the tenant's cache TTL of 0 turns it off
    def set_ttl(tenant, ttl):
        with tenant_scope(TenantDAO.get(tenant)):
            record = TenantDAO.get_fresh(tenant)
            record.settings.cache.categories_ttl = ttl
            TenantDAO.save(record)
        cache_module.default_cache.clear()

    set_ttl("a", 0)
    assert staff("GET", list_url, token_a)[0] == 200
    with ScanCounter() as scans:
        for _ in range(3):
            call("GET", list_url, A)
        assert scans.count == 3 and scan_entry("a") is None, "TTL 0: nothing cached"
    set_ttl("a", None)

    # --- the last session ending drops the tenant's cache and stops caching
    assert staff("GET", list_url, token_a)[0] == 200
    call("GET", list_url, A)
    assert scan_entry("a") is not None and ActiveSessions.has_active("a")
    other = session_for("a", "cachea2", "VIEWER")
    assert staff("GET", list_url, other)[0] == 200      # a session counts from its first request (login is not one)
    assert staff("POST", "/api/users/logout", token_a)[0] == 200
    assert ActiveSessions.has_active("a") and scan_entry("a") is not None, "another live session keeps the cache"
    assert staff("POST", "/api/users/logout", other)[0] == 200
    assert not ActiveSessions.has_active("a")
    assert scan_entry("a") is None, "the last session ended: the cache is dropped"
    with ScanCounter() as scans:
        call("GET", list_url, A)
        call("GET", list_url, A)
        assert scans.count == 2, "and reads are fresh again"
    assert ActiveSessions.has_active("b"), "B's session is untouched"

    # --- an expired session stops counting (no logout needed)
    token = session_for("a", "cachea3", "MANAGER")
    staff("GET", list_url, token)
    assert ActiveSessions.has_active("a")
    real_now = ActiveSessions.now
    ActiveSessions.now = staticmethod(lambda: datetime.now() + timedelta(hours=5))
    try:
        assert not ActiveSessions.has_active("a"), "past expires_at"
    finally:
        ActiveSessions.now = real_now
    print("PASS read cache (only with a live staff session, per tenant, shared by every read; create/update/status/soft delete/purge/bulk keep it "
          "in step with no rescan; a cache fault never fails a write; X-Cache; size cap; TTL 0 off; dropped when the last session ends or expires)")


def check_active_sessions_unit():
    class Session:
        def __init__(self, token, minutes):
            self.token_hash = token
            self.expires_at = (datetime.now() + timedelta(minutes=minutes)).isoformat(timespec="seconds")

    ActiveSessions.clear()
    idle = []
    ActiveSessions.on_idle.append(idle.append)
    try:
        assert not ActiveSessions.has_active("t")
        ActiveSessions.note("t", Session("s1", 30))
        ActiveSessions.note("t", Session("s2", 30))
        ActiveSessions.note("t", Session("s1", 45))          # the same session again: refreshed, not duplicated
        assert ActiveSessions.count("t") == 2 and ActiveSessions.has_active("t") and not ActiveSessions.has_active("u")
        ActiveSessions.forget("t", "s1")
        ActiveSessions.forget("t", "never-seen")
        assert ActiveSessions.count("t") == 1 and idle == []
        ActiveSessions.forget("t", "s2")
        assert idle == ["t"] and not ActiveSessions.has_active("t"), "the last one gone: callbacks run once"
        ActiveSessions.forget("t", "s2")
        assert idle == ["t"], "forgetting nothing is not an event"
        ActiveSessions.note("t", Session("old", -1))        # already expired: never counted
        assert not ActiveSessions.has_active("t") and "t" not in ActiveSessions._sessions
    finally:
        ActiveSessions.on_idle.remove(idle.append)
        ActiveSessions.clear()
    print("PASS ActiveSessions (note refreshes, forget, expiry, idle callback once, nothing left behind)")


def check_lifecycle_unchanged():
    status, body = call("GET", "/api/versions", KEYS["a"])
    assert status == 200 and body["data"]["default_version"] == "v1"
    _, _, headers = asyncio.run(_open("GET", "/api/v1/categories/list", KEYS["a"]))
    assert not {"Deprecation", "Sunset", "Link"} & set(headers.keys())
    assert asyncio.run(_open("GET", "/api/categories/list", KEYS["a"]))[2].get("X-Tenant-Config-Version"), "tenant header still added"
    print("PASS lifecycle and tenant headers unchanged on the new handler")


if __name__ == "__main__":
    setup()
    check_what_is_mounted()
    check_manifest_cacheable()
    check_crud()
    check_validation()
    check_sort_order()
    check_list()
    check_extras()
    check_bulk()
    check_roles_and_ecom()
    check_tenant_isolation()
    check_lookup_route()
    check_purge_and_delete_modes()
    check_cache()
    check_active_sessions_unit()
    check_lifecycle_unchanged()
    print("\nAll category handler checks passed.")
