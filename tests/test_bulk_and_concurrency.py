"""
Bulk verbs, optimistic concurrency and the cross-container version stamp, on the category handler (the one
BaseHandler resource so far). Offline (moto). Shares its harness with test_category_handler.py.

  python3 tests/test_bulk_and_concurrency.py
"""
import asyncio
import os
import sys

sys.path.insert(0, "tests")
sys.path.insert(0, ".")
import test_category_handler as T  # noqa: E402  (starts moto, builds the app; its checks only run from its own __main__)

from src.config.config import config  # noqa: E402
from src.dao.catalog.category_dao import CategoryDAO  # noqa: E402
from src.dao.tenant.tenant_dao import TenantDAO  # noqa: E402
from src.exceptions import HandlerDeclarationError  # noqa: E402
from src.handlers.crud.category_management import category_management  # noqa: E402
from src.core.base_handler import BaseHandler  # noqa: E402
from src.models.catalog.category import Category  # noqa: E402
from src.services import cache as cache_module  # noqa: E402
from src.services.cache import TTLCache  # noqa: E402
from src.core.api.schema import Schema, Str  # noqa: E402
from src.utils.tenant_context import tenant_scope  # noqa: E402

call, A = T.call, None


def etag_of(path, key):
    _, _, headers = asyncio.run(T._open("GET", path, key))
    return headers.get("ETag")


def check_declarations():
    class NoKey(BaseHandler):
        blueprint_name = "category_management"
        model, dao = Category, CategoryDAO
        exposes = ("list",)
    for bad in (dict(exposes=("list", "bulk_upsert")),                                  # no upsert_key
                dict(exposes=("list", "bulk_upsert"), upsert_key="status"),             # not unique
                dict(exposes=("list", "bulk_create"), ecom_verbs=("bulk_create",)),     # the storefront can't bulk
                dict(exposes=("list",), require_if_match=True, model=type("NoVersion", (), {"key_schema": Category.key_schema, "__init__": lambda self, name=None: None}))):
        try:
            type("Bad", (NoKey,), bad)
        except HandlerDeclarationError:
            continue
        raise AssertionError(f"declaration accepted: {bad}")
    type("Good", (NoKey,), dict(exposes=("list", "bulk_upsert", "bulk_delete"), upsert_key="name", lookups={"name": category_management.lookups["name"]}))
    print("PASS bulk declarations are checked at class definition (upsert_key, storefront, ...)")


def check_bulk_upsert_and_delete():
    status, body = call("POST", "/api/categories/bulk-create", A, [{"name": "U1", "description": "one"}, {"name": "U2"}])
    assert status == 201 and not body["data"]["errors"] and len(body["data"]["etags"]) == 2, body
    ids = {c["name"]: c["category_id"] for c in body["data"]["created"]}
    status, body = call("PUT", "/api/categories/bulk-upsert", A, [
        {"name": "U1", "description": "changed"},          # update
        {"name": "U3", "description": "new"},              # create
        {"description": "no name"},                        # error: key missing
        {"name": "U4", "bogus": 1},                        # error: unknown field
    ])
    data = body["data"]
    assert status == 200 and [c["name"] for c in data["created"]] == ["U3"] and [c["name"] for c in data["updated"]] == ["U1"], body
    assert data["updated"][0]["category_id"] == ids["U1"] and data["updated"][0]["description"] == "changed"
    assert len(data["errors"]) == 2 and data["errors"][0]["error"] == "name is required", data["errors"]
    assert data["errors"][1]["errors"][0]["code"] == "UNKNOWN_FIELD"
    assert set(data["etags"]) == {ids["U1"], data["created"][0]["category_id"]}

    status, body = call("DELETE", "/api/categories/bulk-delete", A, {"ids": [ids["U1"], ids["U2"], "categories_nope", ids["U1"]]})
    data = body["data"]
    assert status == 200 and sorted(c["name"] for c in data["deleted"]) == ["U1", "U2"] and all(c["status"] == "deleted" for c in data["deleted"]), body
    assert [e["error"] for e in data["errors"]] == ["Category not found", "Category is already deleted"], data["errors"]
    assert call("GET", f"/api/categories/id/{ids['U1']}", A)[1]["data"]["status"] == "deleted", "soft: the record stays"
    assert call("DELETE", "/api/categories/bulk-delete", A, [ids["U2"]])[1]["data"]["errors"], "an array of ids also works (already deleted)"
    for bad in ({}, [], {"ids": []}, {"ids": "x"}):
        assert call("DELETE", "/api/categories/bulk-delete", A, bad)[0] == 400, bad
    print("PASS bulk-upsert (update / create / per-entry errors) and bulk-delete (soft, per-id errors, body shapes)")


def check_limit_sort_and_refusal():
    old = config["BULK_MAX_ENTRIES"]
    config["BULK_MAX_ENTRIES"] = 3
    try:
        for verb, path, body in (("POST", "bulk-create", [{"name": f"L{i}"} for i in range(4)]),
                                 ("PUT", "bulk-update", [{"category_id": f"c{i}"} for i in range(4)]),
                                 ("PUT", "bulk-upsert", [{"name": f"L{i}"} for i in range(4)]),
                                 ("DELETE", "bulk-delete", {"ids": ["a", "b", "c", "d"]})):
            status, resp = call(verb, f"/api/categories/{path}", A, body)
            assert status == 400 and resp["error_code"] == "VALIDATION_FAILED" and "at most 3" in resp["message"], (path, resp)
        assert call("POST", "/api/categories/bulk-create", A, [{"name": f"L{i}"} for i in range(3)])[0] == 201, "at the limit is fine"
    finally:
        config["BULK_MAX_ENTRIES"] = old
    # append-to-end inside one bulk request: read once, then counted
    existing = [c["sort_order"] for c in call("GET", "/api/categories/list?limit=100", A)[1]["data"] if c["sort_order"] is not None]
    made = call("POST", "/api/categories/bulk-create", A, [{"name": "S1"}, {"name": "S2"}, {"name": "S3"}])[1]["data"]["created"]
    assert [c["sort_order"] for c in made] == [max(existing) + 1, max(existing) + 2, max(existing) + 3], made
    # an entry for a feature the tenant has off refuses the whole request, before any write
    T.set_feature("a", False)
    try:
        before = len(call("GET", "/api/categories/list?limit=100", A)[1]["data"])
        status, body = call("PUT", "/api/categories/bulk-update", A, [{"category_id": made[0]["category_id"], "name": "renamed"},
                                                                       {"category_id": made[1]["category_id"], "sort_order": 1}])
        assert status == 403 and body["error_code"] == "FEATURE_DISABLED", body
        assert call("GET", f"/api/categories/id/{made[0]['category_id']}", A)[1]["data"]["name"] == "S1", "nothing was written"
        status, body = call("PUT", "/api/categories/bulk-upsert", A, [{"name": "Reorder via upsert", "sort_order": 5}])
        assert status == 201 or status == 200, body                  # create schema ignores sort_order when off
    finally:
        T.set_feature("a", True)
    print("PASS size limit (all four verbs), one sort-order read per bulk request, a refused feature refuses the whole request")


def check_schema_parameter():
    class NameOnly(Schema):
        name = Str(required=True, max_length=120)

    async def run():
        async with T.app.test_request_context("/"):
            with tenant_scope(TenantDAO.get("a")):
                handler = category_management
                done, errors = await handler.bulk_create_records([{"name": "P1"}, {"name": "P2", "description": "not allowed here"}], schema=NameOnly)
                assert [c.name for c in done] == ["P1"] and errors[0]["errors"][0]["code"] == "UNKNOWN_FIELD", (done, errors)
                done, errors = await handler.bulk_create_records([{"name": "P3", "description": "fine by the class schema"}])
                assert [c.description for c in done] == ["fine by the class schema"] and not errors
    asyncio.run(run())
    print("PASS the schema is a parameter of each bulk method (default: the class's)")


def check_etag_and_if_match():
    cat = T.make(A, name="Etag Cat")
    cid = cat["category_id"]
    url = f"/api/categories/update/{cid}"
    first = etag_of(f"/api/categories/id/{cid}", A)
    assert first and first == f'"{cat["updated_at"]}"', (first, cat)
    assert asyncio.run(T._open("GET", f"/api/categories/name/Etag%20Cat", A))[2].get("ETag") == first
    assert asyncio.run(T._open("GET", "/api/categories/list", A))[2].get("ETag") is None, "a list has no ETag"

    status, body, headers = asyncio.run(T._open("PUT", url, A, {"description": "v2"}, None))
    assert status == 200, body                                       # no If-Match: last write wins, as before
    second = headers["ETag"]
    assert second != first and body["data"]["updated_at"] in second

    # the stale version is refused, and says what is current
    async def put(etag, payload, path=url):
        client = T.app.test_client()
        response = await client.put(path, json=payload, headers={"X-API-KEY": A, "X-Client-IP": "10.9.9.9", **({"If-Match": etag} if etag else {})})
        return response.status_code, await response.get_json(), response.headers

    status, body, headers = asyncio.run(put(first, {"description": "stale"}))
    assert status == 412 and body["error_code"] == "VERSION_CONFLICT", body
    assert body["data"]["current_etag"] == second and body["data"]["current"]["description"] == "v2", body
    assert call("GET", f"/api/categories/id/{cid}", A)[1]["data"]["description"] == "v2", "the stale write was not applied"

    status, body, headers = asyncio.run(put(second, {"description": "v3"}))
    assert status == 200 and headers["ETag"] not in (first, second), body
    third = headers["ETag"]
    assert asyncio.run(put(f"W/{third}", {"description": "v4"}))[0] == 200, "a weak validator is accepted"
    fourth = etag_of(f"/api/categories/id/{cid}", A)
    assert asyncio.run(put(fourth.strip('"'), {"description": "v5"}))[0] == 200, "unquoted is accepted"
    assert asyncio.run(put("*", {"description": "v6"}))[0] == 200, "* = any version, must exist"
    assert asyncio.run(put("*", {"description": "x"}, "/api/categories/update/categories_nope"))[0] == 404
    assert asyncio.run(put('"1999-01-01T00:00:00"', {"description": "x"}, "/api/categories/update/categories_nope"))[0] == 404

    # a bulk entry may carry if_match; a conflict is reported for that entry only
    status, body = call("PUT", "/api/categories/bulk-update", A, [
        {"category_id": cid, "description": "bulk stale", "if_match": first},
        {"category_id": cid, "description": "bulk fresh", "if_match": etag_of(f"/api/categories/id/{cid}", A)},
    ])
    data = body["data"]
    assert status == 200 and len(data["updated"]) == 1 and data["updated"][0]["description"] == "bulk fresh", body
    assert data["errors"][0]["error_code"] == "VERSION_CONFLICT" and data["errors"][0]["category_id"] == cid and data["errors"][0]["current_etag"], data["errors"]
    print("PASS ETag on single answers; If-Match: match -> saved, stale -> 412 with the current version, W/ and * forms; bulk entry if_match")

    # the conditional write itself: two writers who read the same version, only one wins
    with tenant_scope(TenantDAO.get("a")):
        one = CategoryDAO.get({"category_id": cid}, consistent=True)
        two = CategoryDAO.get({"category_id": cid}, consistent=True)
        stored = one.updated_at.isoformat()
        one.description, two.description = "writer one", "writer two"
        assert CategoryDAO.save_if_unchanged(one, stored) is one
        assert CategoryDAO.save_if_unchanged(two, stored) is None, "second writer saw the old version: refused"
        assert CategoryDAO.get({"category_id": cid}, consistent=True).description == "writer one"
        gone = Category(name="never saved")
        assert CategoryDAO.save_if_unchanged(gone, stored) is None, "no such record: nothing created"
        assert CategoryDAO.get({"category_id": gone.category_id}, consistent=True) is None
    print("PASS BaseDAO.save_if_unchanged (one winner, loser changes nothing, never creates)")

    # the race window between the check and the write: the record changes after our read
    original = CategoryDAO.save_if_unchanged.__func__

    def lose_race(cls, obj, expected, *extra_ops):
        other = CategoryDAO.get({"category_id": cid}, consistent=True)
        other.description = "someone got in first"
        CategoryDAO.save(other)
        return original(cls, obj, expected, *extra_ops)

    CategoryDAO.save_if_unchanged = classmethod(lose_race)
    try:
        current = etag_of(f"/api/categories/id/{cid}", A)
        status, body, _ = asyncio.run(put(current, {"description": "mine"}))
    finally:
        CategoryDAO.save_if_unchanged = classmethod(original)
    assert status == 412 and body["data"]["current"]["description"] == "someone got in first", body
    print("PASS a change landing between the read and the write is a 412, not a lost update")

    # require_if_match
    category_management.require_if_match = True
    try:
        status, body = call("PUT", url, A, {"description": "no header"})
        assert status == 428 and body["error_code"] == "IF_MATCH_REQUIRED", body
        assert asyncio.run(put(etag_of(f"/api/categories/id/{cid}", A), {"description": "with header"}))[0] == 200
        status, body = call("PUT", "/api/categories/bulk-update", A, [{"category_id": cid, "description": "x"}])
        assert body["data"]["errors"][0]["error_code"] == "IF_MATCH_REQUIRED" and not body["data"]["updated"], body
    finally:
        category_management.require_if_match = False
    assert call("PUT", url, A, {"description": "optional again"})[0] == 200
    print("PASS require_if_match: 428 without the header (single and bulk entry), fine with it")


def check_post_twins():
    """Callers that can't send PUT/PATCH use POST on the same URLs, with the same rules and answers."""
    cat = T.make(A, name="Post Twin")
    cid = cat["category_id"]
    status, body, headers = asyncio.run(T._open("POST", f"/api/categories/update/{cid}", A, {"description": "via post"}))
    assert status == 200 and body["data"]["description"] == "via post" and headers["ETag"], body
    stale = headers["ETag"]
    assert asyncio.run(T._open("PUT", f"/api/categories/update/{cid}", A, {"description": "via put"}))[0] == 200
    client = T.app.test_client()

    async def post_if_match(etag):
        r = await client.post(f"/api/categories/update/{cid}", json={"description": "late"}, headers={"X-API-KEY": A, "If-Match": etag})
        return r.status_code, await r.get_json()
    status, body = asyncio.run(post_if_match(stale))
    assert status == 412 and body["error_code"] == "VERSION_CONFLICT", "If-Match works the same over POST"
    status, body = call("POST", "/api/categories/bulk-update", A, [{"category_id": cid, "description": "bulk post"}])
    assert status == 200 and body["data"]["updated"][0]["description"] == "bulk post", body
    status, body = call("POST", "/api/categories/bulk-upsert", A, [{"name": "Post Twin", "description": "upsert post"}, {"name": "Post New"}])
    assert status == 200 and len(body["data"]["updated"]) == 1 and len(body["data"]["created"]) == 1, body
    assert call("POST", f"/api/categories/update/{cid}/status/active", A)[0] == 200
    assert call("POST", f"/api/categories/update/{cid}", A, {"bogus": 1})[0] == 400, "same validation"
    assert call("POST", "/api/categories/update/categories_nope", A, {"description": "x"})[0] == 404
    for path in ("/api/categories/update/x", "/api/categories/bulk-update", "/api/categories/bulk-upsert"):
        assert call("POST", path, T.ECOM["a"], {"description": "x"})[0] == 403, "still not for the storefront key"
    # delete and reads keep one method; PATCH can be offered by a handler's `paths`
    assert asyncio.run(T._open("POST", f"/api/categories/delete/{cid}", A))[0] == 405
    assert asyncio.run(T._open("POST", "/api/categories/bulk-delete", A, {"ids": [cid]}))[0] == 405
    for bad, text in (({"delete": (("DELETE", "POST"), "/delete/<{id}>")}, "keeps one method"),
                      ({"update": (("PUT", "FETCH"), "/update/<{id}>")}, "HTTP method"),
                      ({"update": (("PUT", "PUT"), "/update/<{id}>")}, "HTTP method"),
                      ({"list": (("GET", "POST"), "/list")}, "keeps one method")):
        try:
            type("Bad", (type(category_management),), {"paths": {**type(category_management).paths, **bad}})
        except HandlerDeclarationError as e:
            assert text in str(e), (bad, str(e))
        else:
            raise AssertionError(f"accepted {bad}")
    type("Patchy", (type(category_management),), {"paths": {**type(category_management).paths, "update": (("PATCH", "PUT", "POST"), "/update/<{id}>")}})
    print("PASS POST twins of update / bulk-update / bulk-upsert / status (If-Match, validation, 404, storefront refused); deletes and reads keep one method; paths accept PATCH")


def check_ecom_cannot_bulk_or_override():
    for method, path in (("POST", "/api/categories/bulk-create"), ("PUT", "/api/categories/bulk-update"),
                         ("PUT", "/api/categories/bulk-upsert"), ("DELETE", "/api/categories/bulk-delete")):
        assert call(method, path, T.ECOM["a"], [{"name": "x"}])[0] == 403, path
    print("PASS the storefront key can't reach any bulk route")


def check_version_stamp():
    containers = {"one": TTLCache(settings=cache_module._config_limits), "two": TTLCache(settings=cache_module._config_limits)}
    real = cache_module.default_cache
    scans, bumps = [0], [0]
    real_scan, real_bump = CategoryDAO.scan.__func__, TenantDAO.bump_data_version.__func__

    def counting_scan(cls, *a, **k):
        scans[0] += 1
        return real_scan(cls, *a, **k)

    def counting_bump(cls, tenant_id, table):
        bumps[0] += 1
        return real_bump(cls, tenant_id, table)

    CategoryDAO.scan = classmethod(counting_scan)
    TenantDAO.bump_data_version = classmethod(counting_bump)

    def on(name):
        cache_module.default_cache = containers[name]

    def as_staff():
        return tenant_scope(TenantDAO.get_fresh("a"))      # what a staff request does: the tenant row, fresh

    def listed():
        with as_staff():
            return sorted(c.name for c in CategoryDAO.scan_cached())

    try:
        # --- off (the default): a second container's write is invisible until the TTL
        assert config["CACHE"]["VERSION_STAMP"] is False
        on("one"); before = listed(); scans[0] = 0; listed()
        assert scans[0] == 0, "cached"
        on("two")
        with as_staff():
            CategoryDAO.create(Category(name="Written By Two"))
        on("one")
        assert "Written By Two" not in listed(), "stamp off: container one still serves its stale list (until the TTL)"
        assert bumps[0] == 0, "stamp off: no extra write"

        # --- on
        config["CACHE"]["VERSION_STAMP"] = True
        for c in containers.values():
            c.clear()
        on("one"); listed(); scans[0] = 0
        assert listed() == listed() and scans[0] == 0, "container one caches"
        on("two"); listed()
        with as_staff():
            CategoryDAO.create(Category(name="Two Again"))
        assert bumps[0] == 1
        assert "Two Again" in listed() and "Two Again" in listed(), "container two keeps its own write (stamp contiguous)"
        scans[0] = 0
        listed()
        assert scans[0] == 0, "its own write did not drop its own cache"
        on("one")
        scans[0] = 0
        assert "Two Again" in listed(), "container one notices the other container's write at its next cached read"
        assert scans[0] == 1, "...with one reload"
        listed()
        assert scans[0] == 1, "...and caches again"
        # per-record entries go too
        with as_staff():
            record = CategoryDAO.scan()[0]
            CategoryDAO.get({"category_id": record.category_id})              # cached on container one
        on("two")
        with as_staff():
            fresh = CategoryDAO.get({"category_id": record.category_id}, consistent=True)
            fresh.description = "changed on two"
            CategoryDAO.save(fresh)
        on("one")
        with as_staff():
            assert CategoryDAO.get({"category_id": record.category_id}).description == "changed on two", "a cached single record is dropped as well"
        # a counter that jumped by more than one means someone else wrote in between: own entries are dropped
        on("one"); listed()
        on("two")
        with as_staff():
            CategoryDAO.create(Category(name="Two Third"))
        on("one")
        with as_staff():
            CategoryDAO.create(Category(name="One Fourth"))                    # bumps 2 -> 3? no: 3 -> 4, known was 2: dropped
        scans[0] = 0
        assert {"Two Third", "One Fourth"} <= set(listed())
        # the platform tenant row carries the counter
        assert TenantDAO.get_fresh("a").data_versions.get(CategoryDAO._cache_ns(), 0) >= 4, TenantDAO.get_fresh("a").data_versions

        # --- one bump for a whole bulk request
        bumps[0] = 0
        status, body = call("POST", "/api/categories/bulk-create", A, [{"name": f"Stamp {i}"} for i in range(5)])
        assert status == 201 and len(body["data"]["created"]) == 5 and bumps[0] == 1, (bumps[0], body)
        bumps[0] = 0
        with as_staff():
            with CategoryDAO.deferred_stamp():
                with CategoryDAO.deferred_stamp():
                    CategoryDAO.create(Category(name="D1"))
                CategoryDAO.create(Category(name="D2"))
        assert bumps[0] == 1, "nested deferred blocks join the outer one"
        # a failing bump never fails the write
        def broken(cls, tenant_id, table):
            raise RuntimeError("tenant row unreachable")
        TenantDAO.bump_data_version = classmethod(broken)
        with as_staff():
            CategoryDAO.create(Category(name="Bump Failed"))
            assert "Bump Failed" in {c.name for c in CategoryDAO.scan()}
    finally:
        TenantDAO.bump_data_version = classmethod(real_bump)
        CategoryDAO.scan = classmethod(real_scan)
        config["CACHE"]["VERSION_STAMP"] = False
        cache_module.default_cache = real
    print("PASS version stamp (off by default; on: another container's write is noticed, own writes keep own cache, one bump per bulk, a failed bump never fails a write)")


if __name__ == "__main__":
    T.setup()
    A = T.KEYS["a"]
    check_declarations()
    check_bulk_upsert_and_delete()
    check_limit_sort_and_refusal()
    check_schema_parameter()
    check_etag_and_if_match()
    check_post_twins()
    check_ecom_cannot_bulk_or_override()
    check_version_stamp()
    print("\nAll bulk and concurrency checks passed.")
