"""
One response structure for every endpoint (Phase 4 record 4.10, 4.17).

Offline, on moto (requirements-dev.txt). Run directly:

    python3 tests/test_response_shape.py

Every JSON response, success or error, is {"message": ..., "data": ...}
(extra keys such as pagination, error_code or path sit beside them). The one
exception is GET /api/health, the infrastructure probe: {"status": "ok"}.

Two parts: a source scan (no raw jsonify outside src/core/api/response.py, every
success_response / error_response call awaited) and a run against the app for
the responses that don't come from a handler (auth hook, error handlers).
"""
import ast
import asyncio
import os
import pathlib
import sys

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
    X_API_KEY_PLATFORM="platform-test-key",
)

from moto import mock_aws  # noqa: E402

mock = mock_aws()
mock.start()

from src.business_logic.tenant.db_setup import DbSetup  # noqa: E402
from quart_app import app  # noqa: E402
from src.dao.tenant.tenant_api_key_dao import TenantApiKeyDAO  # noqa: E402
from src.dao.tenant.tenant_dao import TenantDAO  # noqa: E402
from src.models.tenant.tenant import Tenant  # noqa: E402
from src.core.api.response import created, ok  # noqa: E402

RESPONSE_HELPERS = {"success_response", "error_response", "ok", "created"}
SOURCE_FILES = [*pathlib.Path("src").rglob("*.py"), pathlib.Path("quart_app.py")]
KEYS = {}


def check_source():
    for path in SOURCE_FILES:
        if path.as_posix() == "src/core/api/response.py":
            continue
        tree = ast.parse(path.read_text())
        awaited = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Await)}
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            assert name != "jsonify", f"{path}:{node.lineno}: raw jsonify (use success_response / error_response)"
            if name in RESPONSE_HELPERS:
                assert id(node) in awaited, f"{path}:{node.lineno}: {name}(...) is not awaited"
    print(f"PASS source ({len(SOURCE_FILES)} files: no raw jsonify, every response helper awaited)")


async def _call(method, path, key=None, json=None):
    headers = {"X-API-KEY": key} if key else {}
    if key == "platform-test-key":
        headers["X-Platform-Operator"] = "test-operator"
    response = await app.test_client().open(path, method=method, headers=headers, json=json)
    return response.status_code, await response.get_json()


def call(method, path, key=None, json=None):
    return asyncio.run(_call(method, path, key, json))


def shaped(status, body, expected_status):
    assert status == expected_status, (status, body)
    assert isinstance(body, dict) and "message" in body and "data" in body, body
    return body


def check_runtime():
    assert not DbSetup.setup_all_tables()["errors"] and not DbSetup.setup_platform_tables()["errors"]
    TenantDAO.create(Tenant(tenant_id="a", name="Tenant A"))
    KEYS["admin"], _ = TenantApiKeyDAO.issue("a", "admin", label="t")
    KEYS["ecom"], _ = TenantApiKeyDAO.issue("a", "ecom", label="t")

    shaped(*call("GET", "/api/clients/list"), 401)                                  # no key
    shaped(*call("GET", "/api/clients/list", "nope"), 401)                          # unknown key
    shaped(*call("GET", "/api/clients/list", "platform-test-key"), 403)             # platform key, tenant route
    shaped(*call("POST", "/api/platform/setup-db", KEYS["admin"]), 403)             # tenant key, platform route
    shaped(*call("GET", "/api/users/list", KEYS["ecom"]), 403)                      # ecom key outside its routes
    body = shaped(*call("GET", "/api/no/such/route", KEYS["admin"]), 404)
    assert body["data"] is None and body["message"]
    shaped(*call("GET", "/"), 418)                                                  # "/" needs no key

    body = shaped(*call("POST", "/api/platform/setup-db", "platform-test-key"), 200)
    assert set(body["data"]) == {"tables", "errors"} and body["data"]["errors"] == []

    assert call("GET", "/api/health") == (200, {"status": "ok"}), "health probe keeps its own shape"

    body = shaped(*call("POST", "/api/delivery/estimate", KEYS["admin"], {}), 400)
    assert body["error_code"] == "VALIDATION_FAILED" and {e["field"] for e in body["data"]["errors"]} >= {"civic_number", "country"}
    body = shaped(*call("POST", "/api/discounts/create", KEYS["admin"]), 400)
    assert body["message"] == "Invalid JSON payload"

    body = shaped(*call("POST", "/api/categories/create", KEYS["admin"],
                        {"name": "Cakes", "description": "x", "status": "active"}), 201)
    category_id = body["data"]["category_id"]
    body = shaped(*call("POST", "/api/items/create", KEYS["admin"], {
        "name": "Cake", "description": "x", "price": 10, "category_id": category_id, "status": "active",
        "options": [{"name": "6 inch", "price": 10, "status": "active"}]}), 201)
    assert "result" not in body and "type" not in body, "items/create answers under data like every route"
    assert body["data"]["name"] == "Cake"
    body = shaped(*call("POST", "/api/items/create", KEYS["admin"]), 400)
    assert "type" not in body

    body = shaped(*call("GET", "/api/items/list", KEYS["admin"]), 200)
    assert "pagination" in body
    print("PASS runtime (auth hook, error handlers, platform, delivery, discounts, items)")


def check_ok_and_created():
    """ok() and created() are success_response with the data first: same envelope, 200 / 201."""
    async def run():
        async with app.test_request_context("/"):
            out = {}
            for name, args, kwargs in (
                ("ok", ({"id": 1},), {}),
                ("ok_message", ([1, 2], "Things retrieved"), {}),
                ("ok_empty", (), {}),
                ("ok_page", ([1],), {"pagination": {"limit": 1, "next_cursor": None}}),
                ("created", ({"id": 2},), {}),
                ("created_message", ({"id": 3}, "Thing created"), {}),
            ):
                func = created if name.startswith("created") else ok
                response, status = await func(*args, **kwargs)
                out[name] = (status, await response.get_json())
            return out

    out = asyncio.run(run())
    assert out["ok"] == (200, {"message": "OK", "data": {"id": 1}})
    assert out["ok_message"] == (200, {"message": "Things retrieved", "data": [1, 2]})
    assert out["ok_empty"] == (200, {"message": "OK", "data": None})
    assert out["ok_page"] == (200, {"message": "OK", "data": [1], "pagination": {"limit": 1, "next_cursor": None}})
    assert out["created"] == (201, {"message": "Created", "data": {"id": 2}})
    assert out["created_message"] == (201, {"message": "Thing created", "data": {"id": 3}})
    print("PASS ok() and created() (same envelope as success_response, 200 / 201, data first)")


if __name__ == "__main__":
    check_source()
    check_ok_and_created()
    check_runtime()
    print("\nAll response shape checks passed.")
