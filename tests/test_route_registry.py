"""
Route manifest and automatic blueprint registration (RouteRegistry in src/core/api/route_registry.py,
src/config/route_manifest.json).

Offline. Run directly:

    python3 tests/test_route_registry.py

Covers: the manifest parses and is validated, it is read once and then served
from memory, every blueprint in src/handlers is mounted under every version and
the legacy alias (and nothing is missing either way), a blueprint or manifest
entry the other side doesn't know stops the app at startup, and bad manifests
are refused.
"""
import asyncio
import copy
import json
import os
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, ".")
# Handlers not yet ported are unmounted in the real manifest; these suites keep exercising them.
os.environ.setdefault("ROUTE_MANIFEST_PATH", "tests/route_manifest_full.json")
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
from src.core.api.route_registry import RouteRegistry as rr  # noqa: E402

RAW = json.loads(rr.manifest_path().read_text(encoding="utf-8"))


def refused(raw, text):
    try:
        rr.parse(raw)
    except RouteManifestError as e:
        assert text in str(e), (text, str(e))
        return
    raise AssertionError(f"manifest accepted, expected a refusal mentioning {text!r}")


def check_manifest_valid_and_cached():
    manifest = rr.manifest()
    assert "v1" in manifest.versions and manifest.versions["v1"].status == "current"
    assert manifest.legacy_enabled and manifest.legacy_serves == "v1"
    assert manifest.blueprints["order_management"] == "/orders" and "admin" not in manifest.unmounted

    rr.clear_cache()
    with mock.patch.object(Path, "read_text", autospec=True, side_effect=Path.read_text) as reads:
        first, second, third = rr.manifest(), rr.manifest(), rr.manifest()
        assert first is second is third
        assert reads.call_count == 1, f"manifest was read {reads.call_count} times, expected once per container"
    print("PASS manifest parses, is validated, and is read once then served from memory")


def check_every_handler_blueprint_is_mounted():
    from quart_app import app

    found = rr.discover()
    manifest = rr.manifest()
    assert set(found) == set(manifest.blueprints) | manifest.unmounted, "a blueprint is not in the manifest, or the reverse"
    rules = {r.rule for r in app.url_map.iter_rules()}
    for name, prefix in manifest.blueprints.items():
        versioned = [r for r in rules if r.startswith(f"/api/v1{prefix}")]
        legacy = [r for r in rules if r.startswith(f"/api{prefix}") and not r.startswith("/api/v1/")]
        assert versioned, f"{name} has no routes under /api/v1{prefix}"
        assert {r.replace("/api/v1", "/api", 1) for r in versioned} == set(legacy), f"{name}: versioned and legacy URLs differ"
    assert not any(r.startswith("/api/v1/admin") or r.startswith("/api/admin") for r in rules), "unmounted blueprint is served"
    print(f"PASS all {len(manifest.blueprints)} blueprints mounted under /api/v1 and the legacy alias; unmounted ones are not served")


def check_startup_refuses_mismatches():
    app = Quart("t")
    a, b = Blueprint("a", __name__), Blueprint("b", __name__)
    manifest = rr.parse({**RAW, "blueprints": {"a": "/a"}, "unmounted": []})
    try:
        rr.register(app, manifest, {"a": a, "b": b})
    except RouteManifestError as e:
        assert "no manifest entry" in str(e) and "'b'" in str(e)
    else:
        raise AssertionError("an unlisted blueprint was mounted")
    try:
        rr.register(Quart("t"), rr.parse({**RAW, "blueprints": {"a": "/a", "c": "/c"}, "unmounted": []}), {"a": a})
    except RouteManifestError as e:
        assert "no blueprint" in str(e) and "'c'" in str(e)
    else:
        raise AssertionError("a manifest entry with no blueprint was accepted")
    print("PASS a blueprint missing from the manifest, or a manifest entry with no blueprint, stops startup")


def check_versions_and_alias_serve():
    two = rr.parse({**RAW, "versions": {"v1": {"status": "deprecated", "sunset": "2027-12-01", "successor": "v2"},
                                                "v2": {"status": "current"}},
                             "blueprints": {"things": "/things"}, "unmounted": []})
    bp = Blueprint("things", __name__)

    @bp.route("/<thing_id>", methods=["GET"])
    async def get_thing(thing_id):
        return {"id": thing_id}

    app = Quart("t")
    mounted = rr.register(app, two, {"things": bp})
    assert mounted == ["/api/v1/things", "/api/v2/things", "/api/things"], mounted

    async def run():
        client = app.test_client()
        return [(await client.get(p)).status_code for p in ("/api/v1/things/1", "/api/v2/things/1", "/api/things/1", "/api/v3/things/1")]

    assert asyncio.run(run()) == [200, 200, 200, 404]
    print("PASS two versions and the alias all answer; an unlisted version does not")


def check_alias_can_be_switched_off():
    off = rr.parse({**RAW, "legacy_alias": {"enabled": False}, "blueprints": {"things": "/things"}, "unmounted": []})
    app = Quart("t")
    assert rr.register(app, off, {"things": Blueprint("things", __name__)}) == ["/api/v1/things"]
    print("PASS the legacy alias is off when the manifest says so")


def check_bad_manifests_refused():
    def variant(**changes):
        raw = copy.deepcopy(RAW)
        raw.update(changes)
        return raw

    refused(variant(schema=2), "schema must be")
    refused(variant(versions={}), "at least one version")
    refused(variant(versions={"1": {"status": "current"}}), "must look like v1")
    refused(variant(versions={"v1": {"status": "live"}}), "needs a status")
    refused(variant(versions={"v1": {"status": "sunset"}}), "without a sunset date")
    refused(variant(versions={"v1": {"status": "current", "successor": "v9"}}), "unknown successor")
    refused(variant(legacy_alias={"enabled": True, "serves": "v9"}), "legacy_alias.serves")
    refused(variant(blueprints={}), "must not be empty")
    refused(variant(blueprints={"a": "orders"}), "must look like")
    refused(variant(blueprints={"a": "/orders/"}), "must look like")
    refused(variant(blueprints={"a": "/x", "b": "/x"}), "is used by both")
    refused(variant(unmounted=["order_management"]), "both mounted and unmounted")
    try:
        rr.load(Path("/nonexistent/route_manifest.json"))
    except RouteManifestError as e:
        assert "cannot be read" in str(e)
    else:
        raise AssertionError("a missing file was accepted")
    print("PASS malformed manifests are refused with a clear reason")


def check_normalize():
    assert rr.normalize("/api/v2/orders/list") == "/api/orders/list"
    assert rr.normalize("/api/orders/list") == "/api/orders/list"
    assert rr.normalize("/api/v1/platform/audit/events") == "/api/platform/audit/events"
    assert rr.normalize("/api/versions") == "/api/versions"
    print("PASS normalize strips only a leading /api/vN/")


if __name__ == "__main__":
    check_manifest_valid_and_cached()
    check_every_handler_blueprint_is_mounted()
    check_startup_refuses_mismatches()
    check_versions_and_alias_serve()
    check_alias_can_be_switched_off()
    check_bad_manifests_refused()
    check_normalize()
    print("\nAll route registry checks passed.")
