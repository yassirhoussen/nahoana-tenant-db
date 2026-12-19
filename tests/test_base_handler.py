"""
BaseHandler (src/core/base_handler.py): the standard CRUD served from declarations.

Offline, on moto (requirements-dev.txt). Run directly:

    python3 tests/test_base_handler.py

Uses the real Category model and DAO. Covers: declarations are required and checked when the class is
defined; the five routes (create, get, list, patch, delete) with their statuses, envelopes and
messages; schema validation (unknown fields, types, required, invalid JSON, empty patch); list search,
filter, sort and paging; soft delete; tenant isolation; a feature-tied field; the build() hook; an
@endpoint route; and that every route is published to RouteRegistry with its role, storefront access
and operation id.
"""
import asyncio
import os
import sys

sys.path.insert(0, ".")
os.environ.update(
    ENVIRONMENT="production",
    AWS_REGION="ca-central-1",
    AWS_DEFAULT_REGION="ca-central-1",
    AWS_ACCESS_KEY_ID="testing",
    AWS_SECRET_ACCESS_KEY="testing",
    TABLE_PREFIX="nh_test_",
)

from moto import mock_aws  # noqa: E402

mock = mock_aws()
mock.start()

from quart import Quart  # noqa: E402

from src.business_logic.tenant.db_setup import DbSetup  # noqa: E402
from src.dao.catalog.category_dao import CategoryDAO  # noqa: E402
from src.dao.tenant.tenant_dao import TenantDAO  # noqa: E402
from src.exceptions import HandlerDeclarationError  # noqa: E402
from src.core.base_handler import BaseHandler, endpoint  # noqa: E402
from src.models.catalog.category import Category  # noqa: E402
from src.models.constants import CategoryStatus, UserRole  # noqa: E402
from src.models.tenant.tenant import Tenant  # noqa: E402
from src.core.api.response import ok  # noqa: E402
from src.core.api.route_registry import RouteRegistry as rr  # noqa: E402
from src.core.api.schema import Enum, Int, Schema, Str  # noqa: E402
from src.utils.tenant_context import clear_current_tenant, set_current_tenant, tenant_scope  # noqa: E402


class CategoryIn(Schema):
    name = Str(required=True, max_length=40, allow_blank=False)
    description = Str(default="")
    status = Enum(CategoryStatus, default=CategoryStatus.ACTIVE)
    sort_order = Int(min=0, feature="sort_order", when_disabled="ignore")


class CategoryPatch(CategoryIn):
    partial = True


class CategoryOut(Schema):
    category_id = Str()
    name = Str()
    description = Str()
    status = Str()
    sort_order = Int()


class CategoryHandler(BaseHandler):
    blueprint_name = "category_management"
    model = Category
    dao = CategoryDAO
    create_schema = CategoryIn
    update_schema = CategoryPatch
    response_schema = CategoryOut
    searchable = ("name", "description")
    filters = ("status",)
    sortable = ("name", "sort_order")
    default_sort = ("sort_order", "name")
    ecom_verbs = ("list",)

    def build(self, data):                       # the one category-specific rule: append to the end
        category = super().build(data)
        if category.sort_order is None:
            existing = [c.sort_order for c in CategoryDAO.scan() if c.sort_order is not None]
            category.sort_order = (max(existing) + 1) if existing else 0
        return category

    @endpoint("/count", methods=["GET"], operation="categories.count")
    async def count(self):
        return await ok({"count": len(CategoryDAO.scan())}, "Counted")

    @endpoint("/purge", methods=["DELETE"])
    async def purge(self):
        return await ok(None, "Nothing purged")


handler = CategoryHandler()
app = Quart("t")
MANIFEST = rr.parse({"schema": 1, "versions": {"v1": {"status": "current"}}, "legacy_alias": {"enabled": False},
                     "blueprints": {"category_management": "/categories"}, "unmounted": [], "routes": {},
                     "deletes": {"DELETE /api/categories/delete/<category_id>": "soft"}})


@app.before_request
async def pick_tenant():
    from quart import request
    set_current_tenant(TenantDAO.get_fresh(request.headers.get("X-Tenant", "a")))


@app.teardown_request
async def clear(exc=None):
    clear_current_tenant()


rr.mount(app, MANIFEST, {"category_management": handler})
BASE = "/api/v1/categories"


async def _open(method, path, json=None, data=None, tenant="a"):
    kwargs = {"headers": {"X-Tenant": tenant}}
    if data is not None:
        kwargs["data"] = data
        kwargs["headers"]["Content-Type"] = "application/json"
    else:
        kwargs["json"] = json
    response = await app.test_client().open(path, method=method, **kwargs)
    return response.status_code, await response.get_json()


def call(method, path, json=None, data=None, tenant="a"):
    status, body = asyncio.run(_open(method, path, json, data, tenant))
    assert isinstance(body, dict) and "message" in body and "data" in body, (method, path, status, body)
    return status, body


def codes(body):
    return {(e["field"], e["code"]) for e in body["data"]["errors"]}


def setup():
    assert not DbSetup.setup_all_tables()["errors"] and not DbSetup.setup_platform_tables()["errors"]
    for tid in ("a", "b"):
        TenantDAO.create(Tenant(tenant_id=tid, name=f"Tenant {tid}"))


def check_declarations_are_required():
    def declares(**changes):
        attrs = dict(blueprint_name="x_management", model=Category, dao=CategoryDAO, create_schema=CategoryIn,
                     update_schema=CategoryPatch, response_schema=CategoryOut)
        attrs.update(changes)
        return type("Declared", (BaseHandler,), attrs)

    declares()                                                       # a complete declaration is fine
    declares(exposes=("list", "get"), create_schema=None, update_schema=None)   # read-only needs no write schemas
    for changes, text in (
        ({"response_schema": dict}, "response_schema"),          # a schema that isn't a Schema is refused (none = derived from the model)
        ({"create_schema": dict}, "create_schema"),
        ({"update_schema": dict}, "update_schema"),
        ({"model": None}, "`model`"),
        ({"dao": None}, "`dao`"),
        ({"exposes": ()}, "exposes"),
        ({"exposes": ("list", "explode")}, "exposes"),
        ({"ecom_verbs": ("create",), "exposes": ("list", "get")}, "ecom_verbs"),
        ({"filters": ("colour",)}, "filters"),
        ({"sortable": ("price",)}, "sortable"),
    ):
        try:
            declares(**changes)
        except HandlerDeclarationError as e:
            assert text in str(e), (changes, str(e))
        else:
            raise AssertionError(f"accepted {changes}")
    print("PASS a handler must declare its model, DAO and schemas, consistently, or the class is refused")


def check_crud_flow():
    status, body = call("POST", f"{BASE}/create", {"name": "Cakes", "description": "Sweet"})
    assert status == 201 and body["message"] == "Category created successfully", body
    cake = body["data"]
    assert set(cake) == {"category_id", "name", "description", "status", "sort_order"}, "only declared fields leave the API"
    assert cake["status"] == "active" and cake["sort_order"] == 0, "schema default and build() hook applied"
    cid = cake["category_id"]

    status, body = call("GET", f"{BASE}/id/{cid}")
    assert status == 200 and body["message"] == "Category retrieved" and body["data"] == cake, body
    assert call("GET", f"{BASE}/id/nope")[0] == 404 and call("GET", f"{BASE}/id/nope")[1]["message"] == "Category not found"

    status, body = call("PUT", f"{BASE}/update/{cid}", {"description": "Very sweet"})
    assert status == 200 and body["message"] == "Category updated successfully", body
    assert body["data"]["description"] == "Very sweet" and body["data"]["name"] == "Cakes", "a patch changes only what it sends"
    assert call("GET", f"{BASE}/id/{cid}")[1]["data"]["description"] == "Very sweet", "and it is saved"
    assert call("PUT", f"{BASE}/update/nope", {"name": "x"})[0] == 404

    status, body = call("DELETE", f"{BASE}/delete/{cid}")
    assert status == 200 and body["message"] == "Category deleted successfully" and body["data"]["status"] == "deleted", body
    assert call("GET", f"{BASE}/id/{cid}")[1]["data"]["status"] == "deleted", "soft delete: the record is still there"
    assert call("DELETE", f"{BASE}/delete/nope")[0] == 404
    print("PASS create / get / update / delete: statuses, messages, declared fields only, soft delete, 404s")


def check_validation():
    status, body = call("POST", f"{BASE}/create", {"description": "no name", "colour": "red", "status": "gone", "tenant_id": "b"})
    assert status == 400 and body["error_code"] == "VALIDATION_FAILED", body
    assert codes(body) == {("name", "REQUIRED"), ("colour", "UNKNOWN_FIELD"), ("status", "INVALID_VALUE"), ("tenant_id", "UNKNOWN_FIELD")}, body
    assert call("POST", f"{BASE}/create", {"name": "x" * 41})[0] == 400
    assert call("POST", f"{BASE}/create", {"name": "   "})[0] == 400, "blank name"
    assert call("POST", f"{BASE}/create", [{"name": "a"}])[0] == 400, "a list is not an object"
    status, body = call("POST", f"{BASE}/create", data="{not json")
    assert (status, body["message"]) == (400, "Invalid JSON payload"), body
    assert call("POST", f"{BASE}/create")[0] == 400, "no body at all"

    cid = call("POST", f"{BASE}/create", {"name": "Valid"})[1]["data"]["category_id"]
    assert call("PUT", f"{BASE}/update/{cid}", {})[1]["message"] == "No data provided", "an empty patch"
    status, body = call("PUT", f"{BASE}/update/{cid}", {"tenant_id": "b"})
    assert status == 400 and codes(body) == {("tenant_id", "UNKNOWN_FIELD")}, "tenant_id can never be set from a body"
    assert call("PUT", f"{BASE}/update/{cid}", {"sort_order": "first"})[0] == 400
    print("PASS validation: unknown fields, types, required, blank, bad JSON, empty patch, tenant_id never accepted")


def check_list():
    for i, name in enumerate(("Bread", "apple pie", "Cookies", "Tarts", "Muffins")):
        assert call("POST", f"{BASE}/create", {"name": name, "description": f"{name} desc", "sort_order": 10 - i})[0] == 201
    names = lambda body: [c["name"] for c in body["data"]]  # noqa: E731

    status, body = call("GET", f"{BASE}/list?limit=100")
    assert status == 200 and body["message"] == "Categories retrieved" and "pagination" in body
    ordered = names(body)
    assert ordered.index("Muffins") < ordered.index("Tarts") < ordered.index("Cookies") < ordered.index("apple pie") < ordered.index("Bread"), \
        "default order: sort_order ascending"

    body = call("GET", f"{BASE}/list?q=APPLE")[1]
    assert names(body) == ["apple pie"], "search is case-insensitive"
    body = call("GET", f"{BASE}/list?status=deleted")[1]
    assert all(c["status"] == "deleted" for c in body["data"]) and body["data"], "filter"
    body = call("GET", f"{BASE}/list?sort=name&order=desc&limit=100")[1]
    assert names(body) == sorted(names(body), key=str.lower, reverse=True), "sort by a declared field"

    first = call("GET", f"{BASE}/list?limit=2")[1]
    assert len(first["data"]) == 2 and first["pagination"]["has_more"] and first["pagination"]["next_cursor"]
    second = call("GET", f"{BASE}/list?limit=2&cursor={first['pagination']['next_cursor']}")[1]
    assert second["pagination"]["cursor"] and not set(names(first)) & set(names(second)), "the next page continues"

    for bad in ("colour=red", "sort=price", "order=sideways"):
        status, body = call("GET", f"{BASE}/list?{bad}")
        assert status == 400 and body["error_code"] == "VALIDATION_FAILED", (bad, body)
    print("PASS list: default order, search, filter, sort, paging, bad parameters refused")


def check_tenant_isolation():
    cid = call("POST", f"{BASE}/create", {"name": "Only A"}, tenant="a")[1]["data"]["category_id"]
    assert call("GET", f"{BASE}/id/{cid}", tenant="b")[0] == 404, "another tenant's id is not found"
    assert call("PUT", f"{BASE}/update/{cid}", {"name": "stolen"}, tenant="b")[0] == 404
    assert call("DELETE", f"{BASE}/delete/{cid}", tenant="b")[0] == 404
    assert "Only A" not in [c["name"] for c in call("GET", f"{BASE}/list?limit=100", tenant="b")[1]["data"]]
    assert call("GET", f"{BASE}/id/{cid}", tenant="a")[1]["data"]["name"] == "Only A", "and A's record is untouched"
    print("PASS tenant isolation: another tenant can't read, change or delete (404), and doesn't list it")


def check_feature_field():
    def set_sort(flag):
        with tenant_scope(TenantDAO.get("a")):
            tenant = TenantDAO.get_fresh("a")
            tenant.settings.features.sort_order = flag
            TenantDAO.save(tenant)

    set_sort(True)
    assert call("POST", f"{BASE}/create", {"name": "Pinned", "sort_order": 77})[1]["data"]["sort_order"] == 77
    set_sort(False)
    status, body = call("POST", f"{BASE}/create", {"name": "Unpinned", "sort_order": 0})
    assert status == 201 and body["data"]["sort_order"] != 0, "feature off: the supplied sort_order is ignored, the default applies"
    cid = body["data"]["category_id"]
    status, body = call("PUT", f"{BASE}/update/{cid}", {"sort_order": 0, "description": "kept"})
    assert status == 200 and body["data"]["sort_order"] != 0 and body["data"]["description"] == "kept", "ignored on a patch too"
    set_sort(True)
    print("PASS a feature-tied field is ignored while the tenant has the feature off")


def check_endpoint_and_specs():
    status, body = call("GET", f"{BASE}/count")
    assert status == 200 and body["data"]["count"] >= 1, body

    expect = {
        ("GET", "list"): (UserRole.VIEWER, True, "categories.list"),
        ("GET", "id/<value>"): (UserRole.VIEWER, False, "categories.get"),            # the alias of find with the key fixed
        ("GET", "<field>/<value>"): (UserRole.VIEWER, False, "categories.find"),      # find: the one read-by-field route
        ("POST", "create"): (UserRole.MANAGER, False, "categories.create"),
        ("PUT", "update/<category_id>"): (UserRole.MANAGER, False, "categories.update"),
        ("POST", "update/<category_id>"): (UserRole.MANAGER, False, "categories.update"),   # the POST twin of the PUT
        ("DELETE", "delete/<category_id>"): (UserRole.MANAGER, False, "categories.delete"),
        ("GET", "count"): (UserRole.VIEWER, False, "categories.count"),       # @endpoint: GET -> read role
        ("DELETE", "purge"): (UserRole.MANAGER, False, "categories.purge"),   # @endpoint: write -> write role, default operation
    }
    for (method, tail), (role, ecom, operation) in expect.items():
        spec = rr.spec_for(method, f"{BASE}/{tail}")
        assert spec is not None, (method, tail)
        assert (spec.role, spec.ecom, spec.operation) == (role, ecom, operation), (method, tail, spec)
        assert spec.since == "v1"
    assert rr.spec_for("GET", f"/api/categories/list") is not None, "found by the unversioned URL too"
    assert rr.spec_for("GET", f"{BASE}/id/<value>").alias_of == "/api/categories/<field>/<value>", "the alias names its canonical route"
    assert rr.spec_for("GET", f"{BASE}/<field>/<value>").alias_of is None
    assert len(handler.specs) == len(expect), "no route without a declaration"
    print("PASS every route is published with its role, storefront access and operation id (@endpoint included)")


if __name__ == "__main__":
    setup()
    check_declarations_are_required()
    check_crud_flow()
    check_validation()
    check_list()
    check_tenant_isolation()
    check_feature_field()
    check_endpoint_and_specs()
    print("\nAll base handler checks passed.")
