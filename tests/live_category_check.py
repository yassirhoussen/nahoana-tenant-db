"""
Categories (BaseHandler) against the DEPLOYED test function and real DynamoDB.

Calls the test function's URL with the real keys of the provisioned test tenants (alpha, beta) and checks the
routes the offline suites cover in-process: CRUD, lookups, PUT and POST updates, ETag / If-Match, bulk verbs,
soft delete and purge, the storefront key, and isolation between tenants. Every record it creates is removed at
the end (API purge, then a raw hard delete for anything left), even on failure.

    python3 tests/live_category_check.py --env-file .env.test

Refuses to run unless TABLE_PREFIX is nh_test_ (never against prod). Needs .deploy.env, .tenant-keys/test/ and
the operator IAM policy, as the other live checks do.
"""
import argparse
import json
import os
import re
import secrets
import ssl
import sys
import urllib.error
import urllib.request

sys.path.insert(0, ".")


def parse_args():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    p.add_argument("--env-file", required=True)
    p.add_argument("--deploy-env", default=".deploy.env")
    p.add_argument("--keys-dir", default=".tenant-keys")
    return p.parse_args()


args = parse_args()
from dotenv import dotenv_values, load_dotenv  # noqa: E402

load_dotenv(args.env_file, override=True)
if os.environ.get("TABLE_PREFIX") != "nh_test_":
    sys.exit("Refusing: TABLE_PREFIX must be nh_test_ (this check only runs against the test environment).")
DEPLOY = dotenv_values(args.deploy_env)

import boto3  # noqa: E402

from scripts.lib.tenant_key_file import read_keys  # noqa: E402

REGION = DEPLOY.get("AWS_REGION") or os.environ.get("AWS_REGION", "ca-central-1")
URL = boto3.client("lambda", region_name=REGION).get_function_url_config(
    FunctionName=DEPLOY["TEST_FUNCTION_NAME"])["FunctionUrl"].rstrip("/")
DDB = boto3.resource("dynamodb", region_name=REGION)
ID_RE = re.compile(r"^categories_[0-9a-f]{12}$")


def active_keys(tenant):
    keys = {}
    for scope, _kid, _label, plaintext, revoked in read_keys(os.path.join(args.keys_dir, "test", f"{tenant}.txt")):
        if not revoked:
            keys.setdefault(scope, plaintext)
    if set(keys) != {"admin", "ecom"}:
        sys.exit(f"Need an active admin and ecom key for {tenant} in {args.keys_dir}/test/{tenant}.txt")
    return keys


KEYS = {t: active_keys(t) for t in ("alpha", "beta")}


def _ca_bundle():
    try:
        import certifi
        return certifi.where()
    except ImportError:
        import botocore
        return os.path.join(os.path.dirname(botocore.__file__), "cacert.pem")


SSL = ssl.create_default_context(cafile=_ca_bundle())
RUN = secrets.token_hex(3)
CREATED = {}          # category_id -> tenant, for cleanup
PASSED = []


def call(method, path, key=None, body=None, headers=None, raw_headers=False):
    """(status, parsed JSON or text[, response headers]) of one request to the test function."""
    headers = {"Content-Type": "application/json", **(headers or {})}
    if key is not None:
        headers["X-API-KEY"] = key
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"{URL}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60, context=SSL) as r:
            status, raw, hdrs = r.status, r.read(), r.headers
    except urllib.error.HTTPError as e:
        status, raw, hdrs = e.code, e.read(), e.headers
    try:
        parsed = json.loads(raw or b"null")
    except ValueError:
        parsed = raw.decode(errors="replace")
    return (status, parsed, hdrs) if raw_headers else (status, parsed)


def data_of(resp):
    return resp.get("data") if isinstance(resp, dict) else None


def make(tenant, name, **extra):
    status, resp = call("POST", "/api/categories/create", KEYS[tenant]["admin"], {"name": f"LIVE-{RUN}-{name}", **extra})
    assert status == 201, (status, resp)
    cat = data_of(resp)
    CREATED[cat["category_id"]] = tenant
    return cat


def stored(tenant, cid):
    return DDB.Table("nh_test_Categories").get_item(Key={"tenant_id": tenant, "category_id": cid}, ConsistentRead=True).get("Item")


def ok(name):
    PASSED.append(name)
    print(f"PASS {name}")


def check_crud_and_lookups():
    a = KEYS["alpha"]["admin"]
    cat = make("alpha", "one", description="first")
    cid = cat["category_id"]
    assert ID_RE.match(cid) and "tenant_id" not in cat and cat["status"] == "inactive", cat
    assert stored("alpha", cid)["tenant_id"] == "alpha", "record lives under alpha's key"
    status, resp, headers = call("GET", f"/api/categories/id/{cid}", a, raw_headers=True)
    assert status == 200 and data_of(resp)["name"] == cat["name"] and headers.get("ETag"), (status, resp)
    assert call("GET", f"/api/categories/name/{urllib.parse.quote(cat['name'])}", a)[1]["data"]["category_id"] == cid
    status, resp = call("GET", f"/api/categories/list?q=LIVE-{RUN}", a)
    assert status == 200 and [c["category_id"] for c in resp["data"]] == [cid], resp
    assert call("GET", "/api/categories/list/status/inactive?limit=100", a)[0] == 200
    assert call("GET", "/api/categories/status/bogus", a)[0] == 400
    status, resp = call("POST", "/api/categories/create", a, {"name": "x", "tenant_id": "beta"})
    assert status == 400 and resp["error_code"] == "VALIDATION_FAILED", "an unknown body field (tenant_id) is refused"
    assert call("POST", "/api/categories/create", a, {"description": "no name"})[0] == 400
    ok("create / get / by name / list / status, tenant_id refused, record stored under the key's tenant")


def check_updates_and_etag():
    a = KEYS["alpha"]["admin"]
    cat = make("alpha", "etag")
    cid = cat["category_id"]
    status, resp, headers = call("PUT", f"/api/categories/update/{cid}", a, {"description": "v2"}, raw_headers=True)
    assert status == 200 and data_of(resp)["description"] == "v2", resp
    v2 = headers["ETag"]
    status, resp, headers = call("POST", f"/api/categories/update/{cid}", a, {"description": "v3"}, raw_headers=True)
    assert status == 200 and data_of(resp)["description"] == "v3", "POST twin of PUT"
    status, resp = call("PUT", f"/api/categories/update/{cid}", a, {"description": "stale"}, headers={"If-Match": v2})
    assert status == 412 and resp["error_code"] == "VERSION_CONFLICT" and resp["data"]["current"]["description"] == "v3", resp
    status, resp = call("PUT", f"/api/categories/update/{cid}", a, {"description": "v4"}, headers={"If-Match": headers["ETag"]})
    assert status == 200 and stored("alpha", cid)["description"] == "v4"
    assert call("PUT", f"/api/categories/update/{cid}/status/active", a)[0] == 200
    assert call("POST", f"/api/categories/update/{cid}", a, {"bogus": 1})[0] == 400
    ok("update over PUT and POST, ETag / If-Match (412 with the current record), status route, validation")


def check_bulk():
    a = KEYS["alpha"]["admin"]
    status, resp = call("POST", "/api/categories/bulk-create", a,
                        [{"name": f"LIVE-{RUN}-b1"}, {"name": f"LIVE-{RUN}-b2", "sort_order": 900}, {"description": "no name"}])
    assert status == 201 and len(resp["data"]["created"]) == 2 and len(resp["data"]["errors"]) == 1, resp
    ids = [c["category_id"] for c in resp["data"]["created"]]
    CREATED.update({i: "alpha" for i in ids})
    status, resp = call("POST", "/api/categories/bulk-upsert", a, [{"name": f"LIVE-{RUN}-b1", "description": "upserted"}, {"name": f"LIVE-{RUN}-b3"}])
    assert status == 200 and len(resp["data"]["updated"]) == 1 and len(resp["data"]["created"]) == 1, resp
    CREATED[resp["data"]["created"][0]["category_id"]] = "alpha"
    status, resp = call("POST", "/api/categories/bulk-update", a, [{"category_id": ids[0], "sort_order": 800}, {"category_id": "categories_000000000000", "name": "x"}])
    assert status == 200 and len(resp["data"]["updated"]) == 1 and len(resp["data"]["errors"]) == 1, resp
    status, resp = call("DELETE", "/api/categories/bulk-delete", a, {"ids": [ids[1], "categories_000000000000"]})
    assert status == 200 and len(resp["data"]["deleted"]) == 1 and len(resp["data"]["errors"]) == 1, resp
    assert stored("alpha", ids[1])["status"] == "deleted", "soft: the record stays"
    ok("bulk create / upsert / update (POST) / delete, partial success with per-entry errors")


def check_delete_and_purge():
    a = KEYS["alpha"]["admin"]
    cat = make("alpha", "delete")
    cid = cat["category_id"]
    status, resp = call("DELETE", f"/api/categories/delete/{cid}", a)
    assert status == 200 and data_of(resp)["status"] == "deleted" and stored("alpha", cid), "soft delete keeps the record"
    assert call("DELETE", f"/api/categories/purge/{cid}", a)[0] == 200 and stored("alpha", cid) is None, "purge removes it"
    assert call("GET", f"/api/categories/id/{cid}", a)[0] == 404
    assert call("POST", f"/api/categories/delete/{cid}", a)[0] in (404, 405), "delete is DELETE only"
    ok("soft delete keeps the record, purge removes it, POST is not a delete")


def check_keys_and_isolation():
    cat = make("alpha", "iso")
    cid = cat["category_id"]
    ea, eb = KEYS["alpha"]["ecom"], KEYS["beta"]["ecom"]
    assert call("GET", "/api/categories/list", ea)[0] == 200 and call("GET", "/api/categories/list", eb)[0] == 200
    assert call("POST", "/api/categories/create", ea, {"name": "x"})[0] == 403, "storefront key can't write"
    assert call("PUT", f"/api/categories/update/{cid}", ea, {"description": "x"})[0] == 403
    assert call("POST", "/api/categories/bulk-upsert", ea, [{"name": "x"}])[0] == 403
    b = KEYS["beta"]["admin"]
    assert call("GET", f"/api/categories/id/{cid}", b)[0] == 404, "beta can't read alpha's record"
    assert call("PUT", f"/api/categories/update/{cid}", b, {"description": "stolen"})[0] == 404
    assert call("DELETE", f"/api/categories/delete/{cid}", b)[0] == 404
    assert cid not in [c["category_id"] for c in call("GET", "/api/categories/list?limit=100", b)[1]["data"]]
    same = call("POST", "/api/categories/create", b, {"name": cat["name"]})
    assert same[0] == 201, "the same name is free in beta"
    CREATED[same[1]["data"]["category_id"]] = "beta"
    assert stored("beta", same[1]["data"]["category_id"]) and stored("alpha", cid).get("description") != "stolen"
    ok("storefront key read-only, beta can't see or change alpha's records, same name allowed in both")


def check_versions():
    status, resp = call("GET", "/api/versions", KEYS["alpha"]["admin"])
    assert status == 200 and "cacheable" in resp["data"] and "deletes" in resp["data"], resp
    ok("GET /api/versions lists the cacheable reads and the soft/hard deletes")


def cleanup():
    removed = 0
    for cid, tenant in CREATED.items():
        status, _ = call("DELETE", f"/api/categories/purge/{cid}", KEYS[tenant]["admin"])
        if status != 200 and stored(tenant, cid):
            DDB.Table("nh_test_Categories").delete_item(Key={"tenant_id": tenant, "category_id": cid})
        removed += stored(tenant, cid) is None
    # audit events written by purge stay (that is their purpose); the records are gone
    print(f"cleaned up {removed}/{len(CREATED)} records")


if __name__ == "__main__":
    import urllib.parse  # noqa: F401  (used by the checks)
    try:
        assert call("GET", "/api/health")[0] == 200, "test function not reachable"
        for check in (check_crud_and_lookups, check_updates_and_etag, check_bulk, check_delete_and_purge,
                      check_keys_and_isolation, check_versions):
            check()
    finally:
        cleanup()
    print(f"\nAll {len(PASSED)} live category checks passed.")
