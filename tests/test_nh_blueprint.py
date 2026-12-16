"""
NhBlueprint (src/core/api/nh_blueprint.py) and how RouteRegistry publishes what it declares.

Offline. Run directly:

    python3 tests/test_nh_blueprint.py

Covers: a declared route still routes like any Quart route (and an undeclared one is untouched),
unknown body fields are refused (single and list bodies), the specs NhBlueprint.register() keeps on
the app, and the new publish path: RouteRegistry.mount() registers the blueprints under every
version and publishes their specs, so RouteRegistry.spec_for() finds a route whatever URL form is
used. A route live only in some versions (since/until) is published only there, and a route naming a
version the manifest doesn't list stops startup.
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

from quart import Blueprint, Quart  # noqa: E402

from src.exceptions import RouteManifestError  # noqa: E402
from src.core.api.nh_blueprint import Alias, NhBlueprint, RouteSpec  # noqa: E402
from src.core.api.route_registry import RouteRegistry as rr  # noqa: E402

RAW = {"schema": 1,
       "versions": {"v1": {"status": "deprecated", "sunset": "2027-12-01", "successor": "v2"}, "v2": {"status": "current"}},
       "legacy_alias": {"enabled": True, "serves": "v1"},
       "blueprints": {"cats": "/categories"}, "unmounted": [], "routes": {}}
TWO = rr.parse(RAW)


def make_blueprint():
    bp = NhBlueprint("cats", __name__)

    @bp.route("/list", methods=["GET"], role="VIEWER", ecom=True, operation="categories.list")
    async def list_cats():
        return {"ok": True}

    @bp.route("/update/<cid>", methods=["PUT"], role="MANAGER", fields=("name", "description"))
    async def update(cid):
        return {"ok": True}

    @bp.route("/bulk", methods=["PUT"], role="MANAGER", fields=("id", "name"), many=True)
    async def bulk():
        return {"ok": True}

    @bp.route("/old", methods=["GET"])
    async def old():
        return {"ok": True}

    @bp.route("/get/<cid>", methods=["GET"], role="VIEWER", operation="categories.get", until="v2")
    async def get_v1(cid):
        return {"ok": "v1 shape"}

    @bp.route("/summary", methods=["GET"], role="VIEWER", operation="categories.summary", since="v2")
    async def summary():
        return {"ok": "new in v2"}

    return bp


def run(app, calls):
    async def go():
        client = app.test_client()
        return [(await getattr(client, method)(path, json=body)).status_code for method, path, body in calls]
    return asyncio.run(go())


def run_json(app, path):
    async def go():
        return await (await app.test_client().get(path)).get_json()
    return asyncio.run(go())


def check_declared_routes_still_route():
    bp = make_blueprint()
    app = Quart("t")
    app.register_blueprint(bp, url_prefix="/api/v1/categories")
    got = run(app, [("get", "/api/v1/categories/list", None), ("get", "/api/v1/categories/old", None),
                    ("put", "/api/v1/categories/update/1", {"name": "a"}),
                    ("put", "/api/v1/categories/update/1", {"name": "a", "tenant_id": "x"}),
                    ("put", "/api/v1/categories/bulk", [{"id": 1}, {"id": 2, "name": "b"}]),
                    ("put", "/api/v1/categories/bulk", [{"id": 1, "extra": 1}])])
    assert got == [200, 200, 200, 400, 200, 400], got
    assert len(bp.specs) == 6 and bp.specs[0] == RouteSpec("categories.list", "GET", "/list", "VIEWER", True)
    assert bp.specs[3].operation == "cats.old" and bp.specs[3].role is None, "an undeclared route gets an empty spec"
    print("PASS declared routes route like Quart routes; unknown body fields are refused; undeclared routes are untouched")


def check_register_unchanged():
    """NhBlueprint.register() still keeps its table on the app, as before."""
    app = Quart("t")
    app.register_blueprint(make_blueprint(), url_prefix="/api/v2/categories")
    table = app.extensions["nh_routes"]
    assert table[("GET", "/api/categories/list")].operation == "categories.list"
    assert ("GET", "/api/v2/categories/list") not in table, "keys are version-less"
    print("PASS NhBlueprint.register() still records the specs on the app, version-less")


def check_mount_publishes_by_version():
    rr.clear_specs()
    app = Quart("t")
    bp = make_blueprint()
    rr.cache.set(rr.CACHE_OWNER, rr.CACHE_NAMESPACE, str(rr.MANIFEST_PATH), TWO)     # the manifest check_versions() reads
    try:
        mounted = rr.mount(app, TWO, {"cats": bp})
        assert mounted == ["/api/v1/categories", "/api/v2/categories", "/api/categories"], mounted

        for url in ("/api/v1/categories/list", "/api/v2/categories/list", "/api/categories/list"):
            spec = rr.spec_for("GET", url)
            assert spec and spec.operation == "categories.list" and spec.role == "VIEWER" and spec.ecom, url
        # the unversioned URL stands for the default version (the manifest's legacy_alias.serves = v1)
        assert rr.default_version(TWO) == "v1"
        assert rr.spec_for("GET", "/api/categories/get/<cid>").operation == "categories.get"        # live in v1
        assert rr.spec_for("GET", "/api/v1/categories/get/<cid>") is not None
        assert rr.spec_for("GET", "/api/v2/categories/get/<cid>") is None, "until=v2: not published for v2"
        assert rr.spec_for("GET", "/api/v1/categories/summary") is None, "since=v2: not published for v1"
        assert rr.spec_for("GET", "/api/v2/categories/summary").operation == "categories.summary"
        assert rr.spec_for("GET", "/api/v2/categories/old").role is None, "declared nothing: empty spec"
        assert rr.spec_for("GET", "/api/v2/nope") is None
        assert rr.spec_for("get", "/api/v1/categories/list") is not None, "method is case-insensitive"
        # every mounted URL still answers (retiring a route in a version is the lifecycle step, not routing)
        assert run(app, [("get", "/api/v1/categories/list", None), ("get", "/api/v2/categories/list", None),
                         ("get", "/api/categories/list", None)]) == [200, 200, 200]
    finally:
        rr.clear_cache()
        rr.clear_specs()
    print("PASS mount() registers every version and publishes specs by version (since/until, alias = default version)")


def alias_blueprint():
    bp = NhBlueprint("cats", __name__)

    @bp.route("/<field>/<value>", methods=["GET"], role="VIEWER", operation="cats.find",
              aliases=[Alias("/name/<value>", {"field": "name"}),
                       Alias("/id/<value>", {"field": "cat_id"}, ecom=True, operation="cats.get")])
    async def find(field, value):
        return {"field": field, "value": value}

    @bp.route("/stuff", methods=["GET", "POST"], role="MANAGER", aliases=[Alias("/things", {})])
    async def stuff():
        return {"ok": True}

    return bp


def check_aliases():
    """An alias is another URL for the same view with some arguments fixed, published as its own route."""
    bp = alias_blueprint()
    by_rule = {(s.method, s.rule): s for s in bp.specs}
    canon, name, ident = by_rule[("GET", "/<field>/<value>")], by_rule[("GET", "/name/<value>")], by_rule[("GET", "/id/<value>")]
    assert canon.alias_of is None and name.alias_of == ident.alias_of == "/<field>/<value>"
    assert (name.role, name.ecom, name.operation) == ("VIEWER", False, "cats.find"), "inherits role, ecom and operation"
    assert (ident.role, ident.ecom, ident.operation) == ("VIEWER", True, "cats.get"), "may set its own storefront access and operation"
    assert by_rule[("POST", "/things")].alias_of == "/stuff" and by_rule[("GET", "/things")].role == "MANAGER", "one alias per method"
    assert len(bp.specs) == 7, len(bp.specs)

    app = Quart("alias")
    rr.cache.set(rr.CACHE_OWNER, rr.CACHE_NAMESPACE, str(rr.manifest_path()), TWO)
    rr.clear_specs()
    mounted = rr.mount(app, TWO, {"cats": bp})
    assert "/api/v2/categories" in mounted
    got = run(app, [("get", "/api/v2/categories/name/x", None), ("get", "/api/v1/categories/id/7", None),
                    ("get", "/api/categories/tags/z", None), ("get", "/api/v2/categories/things", None),
                    ("post", "/api/v2/categories/things", {}), ("put", "/api/v2/categories/things", {})])
    assert got == [200, 200, 200, 200, 200, 405], got
    for url, expect in (("/api/v2/categories/name/x", {"field": "name", "value": "x"}),
                        ("/api/v1/categories/id/7", {"field": "cat_id", "value": "7"}),
                        ("/api/categories/tags/z", {"field": "tags", "value": "z"})):
        assert run_json(app, url) == expect, url
    # published under every version (and the alias), each with its canonical route named in full
    for version in ("v1", "v2"):
        spec = rr.spec_for("GET", f"/api/{version}/categories/name/<value>")
        assert spec.alias_of == "/api/categories/<field>/<value>" and spec.operation == "cats.find", (version, spec)
    assert rr.spec_for("GET", "/api/categories/id/<value>").ecom and ("GET", "/api/categories/id/<value>") in rr.ecom_routes()
    assert ("GET", "/api/categories/name/<value>") not in rr.ecom_routes()

    # a route declared twice (same method and URL), by hand or through an alias, is refused when the class is built
    def twice(b):
        b.route("/x", methods=["GET"])(lambda: None)
        b.route("/x", methods=["GET"])(lambda: None)

    for build in (twice, lambda b: b.route("/y", methods=["GET"], aliases=[Alias("/y")])(lambda: None)):
        try:
            build(NhBlueprint("dup", __name__))
        except ValueError as e:
            assert "declared twice" in str(e), e
        else:
            raise AssertionError("a duplicate route was accepted")
    NhBlueprint("ok", __name__).route("/x", methods=["GET"])(lambda: None)     # no aliases: as before
    print("PASS aliases (same view, fixed arguments, own route entries, inherited role/ecom/operation with overrides, published per version, duplicates refused)")


def check_plain_blueprint_publishes_nothing():
    rr.clear_specs()
    plain = Blueprint("plain", __name__)

    @plain.route("/x", methods=["GET"])
    async def x():
        return {"ok": True}

    raw = {**RAW, "blueprints": {"plain": "/plain"}}
    rr.mount(Quart("t"), rr.parse(raw), {"plain": plain})
    assert rr.spec_for("GET", "/api/v1/plain/x") is None and not rr.specs
    print("PASS a plain Blueprint is mounted and publishes nothing")


def check_unknown_version_stops_startup():
    rr.clear_specs()
    bad = NhBlueprint("bad", __name__)

    @bad.route("/x", methods=["GET"], since="v9", operation="bad.x")
    async def x():
        return {}

    inverted = NhBlueprint("inv", __name__)

    @inverted.route("/y", methods=["GET"], since="v2", until="v1", operation="inv.y")
    async def y():
        return {}

    for name, blueprint, text in (("bad", bad, "v9"), ("inv", inverted, "until v1 but since v2")):
        manifest = rr.parse({**RAW, "blueprints": {name: f"/{name}"}})
        try:
            rr.mount(Quart("t"), manifest, {name: blueprint})
        except RouteManifestError as e:
            assert text in str(e), str(e)
        else:
            raise AssertionError(f"{name}: accepted")
    rr.clear_specs()
    print("PASS a route naming a version the manifest doesn't list, or ending before it begins, stops startup")


def check_helpers():
    assert rr.version_of("/api/v2/orders") == "v2" and rr.version_of("/api/v10") == "v10"
    assert rr.version_of("/api/orders") is None and rr.version_of("/api/versions") is None
    assert rr.serves(RouteSpec("o", "GET", "/", since="v2"), "v1") is False
    assert rr.serves(RouteSpec("o", "GET", "/", since="v1", until="v3"), "v2") is True
    assert rr.serves(RouteSpec("o", "GET", "/", since="v1", until="v3"), "v3") is False
    assert rr.spec_for("GET", None) is None and rr.spec_for("PUT", "") is None, "a request that matched no route has no rule"
    assert rr.availability("GET", "/api/never/declared", "v1") == ("undeclared", None)
    print("PASS version helpers (version_of, serves, no-route requests)")


if __name__ == "__main__":
    check_declared_routes_still_route()
    check_register_unchanged()
    check_mount_publishes_by_version()
    check_aliases()
    check_plain_blueprint_publishes_nothing()
    check_unknown_version_stops_startup()
    check_helpers()
    print("\nAll NhBlueprint checks passed.")
