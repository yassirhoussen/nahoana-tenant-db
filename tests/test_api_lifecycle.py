"""
The app-level error mapper (src/core/api/error_mapper.py) and the API version lifecycle
(src/core/api/api_lifecycle.py): Deprecation / Sunset headers, 410 for retired versions and routes, 404 for
routes that don't exist yet in a version, and GET /api/versions.

Offline, no database. Run directly:

    python3 tests/test_api_lifecycle.py

Uses a throwaway Quart app with a fake clock and a two-version manifest (v1 deprecated, v2 current).
"""
import asyncio
import copy
import logging
import os
import sys
from datetime import date

sys.path.insert(0, ".")
os.environ.update(ENVIRONMENT="production", AWS_REGION="ca-central-1", AWS_DEFAULT_REGION="ca-central-1", TABLE_PREFIX="nh_test_")

from quart import Blueprint, Quart  # noqa: E402

from src.exceptions import (  # noqa: E402
    NhBaseException, AuthError, Conflict, Forbidden, Gone, NotFound, RateLimited, RouteManifestError, RuleViolation,
    UserRuleError, ValidationFailed,
)
from src.core.api.api_lifecycle import ApiLifecycle  # noqa: E402
from src.core.api.error_mapper import install_error_mapper  # noqa: E402
from src.core.api.nh_blueprint import NhBlueprint  # noqa: E402
from src.core.api.response import ok  # noqa: E402
from src.core.api.route_registry import RouteRegistry as rr  # noqa: E402

RAW = {
    "schema": 1,
    "versions": {
        "v1": {"status": "deprecated", "deprecated_on": "2027-06-01", "sunset": "2027-12-01", "successor": "v2"},
        "v2": {"status": "current"},
    },
    "legacy_alias": {"enabled": True, "serves": "v1"},
    "blueprints": {"things": "/things", "plain": "/plain"},
    "unmounted": [],
    "routes": {
        "GET /api/things/slow": {"v2": {"deprecated_on": "2027-07-01", "sunset": "2027-08-01", "replaced_by": "/api/v2/things/fast"}},
        "GET /api/things/old": {"v1": {"replaced_by": "/api/v2/things/new"}},
    },
}
MANIFEST = rr.parse(RAW)
CLOCK = [date(2027, 7, 15)]          # between the v1 deprecation and its sunset


def build_app(manifest=MANIFEST):
    rr.clear_specs()
    things = NhBlueprint("things", __name__)

    @things.route("/list", methods=["GET"], operation="things.list")
    async def list_things():
        return await ok({"things": []})

    @things.route("/old", methods=["GET"], operation="things.old", until="v2")
    async def old():
        return await ok({"shape": "v1"})

    @things.route("/new", methods=["GET"], operation="things.new", since="v2")
    async def new():
        return await ok({"shape": "v2"})

    @things.route("/slow", methods=["GET"], operation="things.slow")
    async def slow():
        return await ok({"slow": True})

    plain = Blueprint("plain", __name__)

    @plain.route("/x", methods=["GET"])
    async def x():
        return await ok({"plain": True})

    app = Quart("t")
    install_error_mapper(app)

    @app.route("/boom/<kind>")
    async def boom(kind):
        raise {"not_found": NotFound("Thing not found"), "conflict": Conflict("Taken", error_code="EMAIL_TAKEN"),
               "rate": RateLimited("Slow down", retry_after=42), "validation": ValidationFailed("Bad", data={"errors": [1]}),
               "forbidden": Forbidden(), "rule": RuleViolation("Rule"), "gone": Gone("Gone"),
               "auth": AuthError("Session expired", 401, "SESSION_EXPIRED"), "user_rule": UserRuleError("Weak"),
               "plain": NhBaseException("Server side", 500), "unexpected": RuntimeError("secret detail")}[kind]

    @app.route("/api/health")
    async def health():
        return {"status": "ok"}

    rr.mount(app, manifest, {"things": things, "plain": plain})
    ApiLifecycle.install(app, manifest, today=lambda: CLOCK[0])
    return app


async def _get(app, path):
    response = await app.test_client().get(path)
    return response.status_code, await response.get_json(), response.headers


def get(app, path):
    return asyncio.run(_get(app, path))


def check_error_mapper():
    app = build_app()
    expectations = {
        "not_found": (404, "Thing not found", None), "conflict": (409, "Taken", "EMAIL_TAKEN"),
        "rate": (429, "Slow down", None), "validation": (400, "Bad", None), "forbidden": (403, "Forbidden", None),
        "rule": (422, "Rule", None), "gone": (410, "Gone", None),
        "auth": (401, "Session expired", "SESSION_EXPIRED"), "user_rule": (400, "Weak", None),
    }
    for kind, (status, message, code) in expectations.items():
        got_status, body, headers = get(app, f"/boom/{kind}")
        assert got_status == status and body["message"] == message and body.get("error_code") == code, (kind, got_status, body)
        assert "data" in body, kind
    _, body, headers = get(app, "/boom/rate")
    assert headers["Retry-After"] == "42", "a 429 with retry_after sets the header"
    assert get(app, "/boom/validation")[1]["data"] == {"errors": [1]}, "a `data` extra replaces the null data"
    assert get(app, "/boom/not_found")[1]["data"] is None
    logging.disable(logging.CRITICAL)
    try:
        status, body, _ = get(app, "/boom/plain")
        assert status == 500 and body["message"] == "Server side", "an NhBaseException with status 500 is still an NhBaseException response"
    finally:
        logging.disable(logging.NOTSET)
    assert issubclass(AuthError, NhBaseException) and issubclass(UserRuleError, AuthError)
    print("PASS error mapper: every NhBaseException becomes the standard response (status, error_code, data, Retry-After)")


def check_headers_by_version():
    app = build_app()
    status, body, h = get(app, "/api/v1/things/list")
    assert status == 200 and body["data"] == {"things": []}
    assert h["Deprecation"] == "@1811808000", "RFC 9745: the deprecation date as a unix time"
    assert h["Sunset"] == "Wed, 01 Dec 2027 00:00:00 GMT", "RFC 8594: an HTTP date"
    assert h["Link"] == '</api/v2/things/list>; rel="successor-version"'

    status, _, h = get(app, "/api/v2/things/list")
    assert status == 200 and not {"Deprecation", "Sunset", "Link"} & set(h.keys()), "a current version is left alone"

    status, _, h = get(app, "/api/things/list")                # the unversioned alias stands for v1
    assert status == 200 and h["Deprecation"] == "@1811808000" and h["Link"] == '</api/v2/things/list>; rel="successor-version"', dict(h)

    status, _, h = get(app, "/api/v1/plain/x")                 # an old-style (undeclared) blueprint follows its version too
    assert status == 200 and h["Sunset"] == "Wed, 01 Dec 2027 00:00:00 GMT"

    status, body, h = get(app, "/api/health")                  # not a blueprint route: never touched
    assert status == 200 and "Deprecation" not in h
    print("PASS deprecated versions are served with Deprecation / Sunset / Link; current ones and non-blueprint routes are not touched")


def check_route_level_lifecycle():
    app = build_app()
    status, _, h = get(app, "/api/v2/things/slow")
    assert status == 200, status
    assert h["Deprecation"] == "@1814400000" and h["Sunset"] == "Sun, 01 Aug 2027 00:00:00 GMT", dict(h)
    assert h["Link"] == '</api/v2/things/fast>; rel="successor-version"', "the route's own replaced_by"
    assert "Deprecation" not in get(app, "/api/v2/things/list")[2], "only that route, in that version"
    CLOCK[0] = date(2027, 8, 1)
    try:
        status, body, h = get(app, "/api/v2/things/slow")
        assert status == 410 and body["error_code"] == "API_VERSION_SUNSET" and body["data"]["replaced_by"] == "/api/v2/things/fast", body
        assert get(app, "/api/v2/things/list")[0] == 200, "the rest of v2 still works"
    finally:
        CLOCK[0] = date(2027, 7, 15)
    print("PASS a route can be deprecated, and sunset, on its own inside a current version")


def check_sunset_gives_410():
    app = build_app()
    CLOCK[0] = date(2027, 11, 30)
    try:
        assert get(app, "/api/v1/things/list")[0] == 200, "the day before the sunset date still works"
        CLOCK[0] = date(2027, 12, 1)
        status, body, h = get(app, "/api/v1/things/list")
        assert status == 410 and body["error_code"] == "API_VERSION_SUNSET" and body["message"] == "API v1 has been retired", body
        assert body["data"] == {"version": "v1", "sunset": "2027-12-01", "replaced_by": "/api/v2/things/list"}, body
        assert h["Sunset"] == "Wed, 01 Dec 2027 00:00:00 GMT" and h["Link"] == '</api/v2/things/list>; rel="successor-version"', "the 410 says where to go"
        assert get(app, "/api/things/list")[0] == 410, "the unversioned alias stands for v1, so it is retired too"
        assert get(app, "/api/v1/plain/x")[0] == 410, "old-style blueprints are retired with their version"
        status, _, h = get(app, "/api/v2/things/list")
        assert status == 200 and "Sunset" not in h, "v2 is unaffected"
        assert get(app, "/api/health")[0] == 200 and get(app, "/api/versions")[0] == 200, "infrastructure and /api/versions keep working"
    finally:
        CLOCK[0] = date(2027, 7, 15)

    retired = rr.parse({**RAW, "versions": {"v1": {"status": "sunset", "sunset": "2026-01-01", "successor": "v2"}, "v2": {"status": "current"}},
                        "routes": {}})
    status, body, _ = get(build_app(retired), "/api/v1/things/list")
    assert status == 410 and body["error_code"] == "API_VERSION_SUNSET", "status 'sunset' retires a version whatever the clock says"
    print("PASS a version answers 410 from its sunset date (alias and old-style blueprints included), naming the replacement")


def check_route_until_and_since():
    app = build_app()
    status, body, h = get(app, "/api/v1/things/old")
    assert status == 200 and body["data"] == {"shape": "v1"} and h["Link"] == '</api/v2/things/new>; rel="successor-version"', "live in v1, deprecated by its route entry"
    status, body, h = get(app, "/api/v2/things/old")
    assert status == 410 and body["error_code"] == "API_ROUTE_RETIRED" and body["data"] == {"version": "v2", "replaced_by": "/api/v2/things/new"}, body
    status, body, _ = get(app, "/api/v1/things/new")
    assert status == 404 and "not available in API v1" in body["message"], body
    status, body, _ = get(app, "/api/v2/things/new")
    assert status == 200 and body["data"] == {"shape": "v2"}
    print("PASS a route retired `until` a version answers 410 there, one that begins `since` a later version answers 404 before it")


def check_versions_endpoint():
    app = build_app()
    status, body, _ = get(app, "/api/versions")
    data = body["data"]
    assert status == 200 and body["message"] == "API versions"
    assert data["default_version"] == "v1" and data["legacy_alias"] == {"enabled": True, "serves": "v1"}
    assert [v["version"] for v in data["versions"]] == ["v1", "v2"]
    v1 = data["versions"][0]
    assert v1 == {"version": "v1", "status": "deprecated", "effective_status": "deprecated", "deprecated_on": "2027-06-01",
                  "sunset": "2027-12-01", "successor": "v2"}, v1
    assert {r["route"] for r in data["routes"]} == {"GET /api/things/slow", "GET /api/things/old"}
    CLOCK[0] = date(2028, 1, 1)
    try:
        assert get(app, "/api/versions")[1]["data"]["versions"][0]["effective_status"] == "sunset", "past the date, effective_status says so"
    finally:
        CLOCK[0] = date(2027, 7, 15)
    print("PASS GET /api/versions publishes the versions, the alias and the per-route entries, with the effective status")


def check_bad_lifecycle_data_refused():
    def refused(changes, text, routes=None):
        raw = copy.deepcopy(RAW)
        raw["versions"].update(changes.get("versions", {}))
        raw["routes"] = routes if routes is not None else {}
        try:
            ApiLifecycle.validate(rr.parse(raw))
        except RouteManifestError as e:
            assert text in str(e), (text, str(e))
            return
        raise AssertionError(f"accepted {changes} {routes}")

    refused({"versions": {"v1": {"status": "deprecated", "sunset": "next year"}}}, "ISO date")
    refused({"versions": {"v1": {"status": "deprecated", "deprecated_on": "2027-12-01", "sunset": "2027-06-01"}}}, "before it is deprecated")
    refused({}, "must look like", {"orders/list": {"v1": {}}})
    refused({}, "per-version object", {"GET /api/orders/list": {}})
    refused({}, "not listed", {"GET /api/orders/list": {"v9": {"sunset": "2027-01-01"}}})
    refused({}, "unknown keys", {"GET /api/orders/list": {"v1": {"gone": True}}})
    refused({}, "ISO date", {"GET /api/orders/list": {"v1": {"sunset": "01/02/2027"}}})
    refused({}, "starting /api/", {"GET /api/orders/list": {"v1": {"replaced_by": "orders/search"}}})
    refused({}, "before it is deprecated", {"GET /api/orders/list": {"v1": {"deprecated_on": "2027-09-01", "sunset": "2027-08-01"}}})
    ApiLifecycle.validate(MANIFEST)
    print("PASS bad dates, route keys, versions and replacements in the manifest stop startup")


if __name__ == "__main__":
    check_error_mapper()
    check_headers_by_version()
    check_route_level_lifecycle()
    check_sunset_gives_410()
    check_route_until_and_since()
    check_versions_endpoint()
    check_bad_lifecycle_data_refused()
    rr.clear_specs()
    print("\nAll API lifecycle checks passed.")
