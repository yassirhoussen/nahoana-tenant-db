"""
Tenant isolation against the DEPLOYED test function and real DynamoDB
(Phase 3 exit criteria; record 3.D9).

Unlike the other suites (in-process, moto), this calls the test function's
URL with the real keys of the provisioned test tenants, alpha and beta, and
then reads the real nh_test_* tables to see where records landed. Every
record it creates is hard-deleted at the end, even on failure.

Run from the repo root (needs .deploy.env, .env.test, .tenant-keys/test/,
and the operator IAM policy, deploy/iam/operator-test-policy.json):

    python3 tests/live_isolation_check.py --env-file .env.test

Refuses to run unless TABLE_PREFIX is nh_test_ (never against prod).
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

TENANTS = ("alpha", "beta")
ID_RE = re.compile(r"^[a-z]+_[0-9a-f]{12}$")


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
from boto3.dynamodb.conditions import Key  # noqa: E402

from scripts.lib.tenant_key_file import read_keys  # noqa: E402

REGION = DEPLOY.get("AWS_REGION") or os.environ.get("AWS_REGION", "ca-central-1")
URL = boto3.client("lambda", region_name=REGION).get_function_url_config(
    FunctionName=DEPLOY["TEST_FUNCTION_NAME"])["FunctionUrl"].rstrip("/")
DDB = boto3.resource("dynamodb", region_name=REGION)


def active_keys(tenant):
    keys = {}
    for scope, _kid, _label, plaintext, revoked in read_keys(os.path.join(args.keys_dir, "test", f"{tenant}.txt")):
        if not revoked:
            keys.setdefault(scope, plaintext)
    if set(keys) != {"admin", "ecom"}:
        sys.exit(f"Need an active admin and ecom key for {tenant} in {args.keys_dir}/test/{tenant}.txt")
    return keys


KEYS = {t: active_keys(t) for t in TENANTS}


def _ca_bundle():
    # python.org macOS builds ship without system CA certificates; verify with a
    # real bundle (certifi, or botocore's) rather than turning verification off.
    try:
        import certifi
        return certifi.where()
    except ImportError:
        import botocore
        return os.path.join(os.path.dirname(botocore.__file__), "cacert.pem")


SSL = ssl.create_default_context(cafile=_ca_bundle())
RUN = secrets.token_hex(4)
CREATED = []  # (table, key dict) for cleanup
PASSED = []


def call(method, path, key=None, body=None, headers=None):
    """(status, parsed JSON or text) of one request to the test function."""
    headers = {"Content-Type": "application/json", **(headers or {})}
    if key is not None:
        headers["X-API-KEY"] = key
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"{URL}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60, context=SSL) as r:
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read()
    try:
        return status, json.loads(raw or b"null")
    except ValueError:
        return status, raw.decode(errors="replace")


def data_of(resp):
    return resp.get("data") if isinstance(resp, dict) else None


def stored(table, tenant, id_attr, id_value):
    """The raw DynamoDB item at {tenant_id, id}, or None (strongly consistent)."""
    return DDB.Table(table).get_item(Key={"tenant_id": tenant, id_attr: id_value}, ConsistentRead=True).get("Item")


def track(table, tenant, id_attr, id_value):
    CREATED.append((table, {"tenant_id": tenant, id_attr: id_value}))


def ok(name):
    PASSED.append(name)
    print(f"PASS {name}")


def check_auth():
    a = KEYS["alpha"]
    assert call("GET", "/api/health")[0] == 200
    assert call("GET", "/api/categories/list")[0] == 401, "no key"
    assert call("GET", "/api/categories/list", key="nk_admin_" + secrets.token_urlsafe(32))[0] == 401, "unknown key"
    assert call("GET", "/api/categories/list", key=a["admin"])[0] == 200
    assert call("GET", "/api/users/list", key=a["ecom"])[0] == 403, "ecom key on a staff route"
    assert call("GET", "/api/categories/list", key=a["ecom"])[0] == 200, "ecom key on a storefront route"
    assert call("POST", "/api/platform/setup-db", key=a["admin"])[0] == 403, "tenant key on a platform route"
    ok("auth (no/unknown key 401, ecom allowlist, tenant key refused on platform routes)")


def check_cross_tenant_category():
    a, b = KEYS["alpha"]["admin"], KEYS["beta"]["admin"]
    name = f"LIVE-ISO-{RUN}"
    status, resp = call("POST", "/api/categories/create", key=a,
                        body={"name": name, "description": "live isolation check", "tenant_id": "beta"})
    assert status in (200, 201), (status, resp)
    cat = data_of(resp)
    cid = cat["category_id"]
    track("nh_test_Categories", "alpha", "category_id", cid)
    assert ID_RE.match(cid), cid
    assert cat.get("tenant_id") == "alpha", "body tenant_id must be ignored"

    assert stored("nh_test_Categories", "alpha", "category_id", cid), "record must be under alpha's key"
    assert stored("nh_test_Categories", "beta", "category_id", cid) is None, "nothing under beta's key"

    assert call("GET", f"/api/categories/id/{cid}", key=a)[0] == 200
    assert call("GET", f"/api/categories/id/{cid}", key=b)[0] == 404, "beta must not read alpha's category by ID"
    _, listing = call("GET", "/api/categories/list?limit=100", key=b)
    assert cid not in json.dumps(data_of(listing)), "beta's list must not contain alpha's category"
    assert name not in json.dumps(call("GET", f"/api/categories/name/{name}", key=b)[1]), "beta lookup by name"
    status, _ = call("DELETE", f"/api/categories/delete/{cid}", key=b)
    assert status in (400, 404), f"beta deleting alpha's category: {status}"
    item = stored("nh_test_Categories", "alpha", "category_id", cid)
    assert item and item.get("status") != "deleted", "alpha's category must be untouched by beta's delete"
    ok("cross-tenant category (body tenant_id ignored; beta can't get, list, find or delete alpha's record)")


def check_same_id_and_code():
    a, b = KEYS["alpha"]["admin"], KEYS["beta"]["admin"]
    did, code = f"discounts_{secrets.token_hex(6)}", f"LIVEISO{RUN.upper()}"
    created = {}
    for tenant, key, value in (("alpha", a, 10), ("beta", b, 25)):
        status, resp = call("POST", "/api/discounts/create", key=key, body={
            "discount_id": did, "code": code, "name": f"{tenant} live check", "description": "live isolation check",
            "scope": "order", "type": "percent", "discount_value": value, "status": "active",
            "start_datetime": "2026-01-01T00:00:00", "end_datetime": "2099-01-01T00:00:00",
        })
        assert status in (200, 201), (tenant, status, resp)
        track("nh_test_Discounts", tenant, "discount_id", did)
        created[tenant] = data_of(resp)
    for tenant, key, value in (("alpha", a, "10"), ("beta", b, "25")):
        item = stored("nh_test_Discounts", tenant, "discount_id", did)
        assert item and str(item["discount_value"]) == value, (tenant, item)
        status, resp = call("GET", f"/api/discounts/id/{did}", key=key)
        assert status == 200 and str(data_of(resp)["discount_value"]) == value, (tenant, status, resp)
        status, resp = call("GET", f"/api/discounts/lookup?code={code}", key=key)
        assert status == 200 and str(data_of(resp)["discount_value"]) == value, (tenant, status, resp)
    rows = DDB.Table("nh_test_Discounts").query(
        IndexName="CodeIndex", KeyConditionExpression=Key("tenant_id").eq("alpha") & Key("code").eq(code))["Items"]
    assert len(rows) == 1 and str(rows[0]["discount_value"]) == "10", rows
    ok("same discount ID and code in both tenants (two records; each tenant gets its own by ID and by code)")


def check_same_client_email():
    email = f"live-iso-{RUN}@example.test"
    ids = {}
    for tenant in TENANTS:
        key = KEYS[tenant]["admin"]
        status, resp = call("POST", "/api/clients/create", key=key, body={
            "first_name": tenant.title(), "last_name": "Isolation", "email": email, "phone_number": "5065550199",
            "billing_address": {"civic_number": "1", "street_name": "Test St", "town": "Moncton",
                                "province": "NB", "postal_code": "E1C 0A1", "country": "Canada"},
        })
        assert status in (200, 201), (tenant, status, resp)
        ids[tenant] = data_of(resp)["client_id"]
        track("nh_test_Clients", tenant, "client_id", ids[tenant])
    assert ids["alpha"] != ids["beta"]
    for tenant in TENANTS:
        status, resp = call("GET", f"/api/clients/get/by/email/{email}", key=KEYS[tenant]["admin"])
        assert status == 200 and data_of(resp)["client_id"] == ids[tenant], (tenant, status, resp)
    other = {"alpha": "beta", "beta": "alpha"}
    for tenant in TENANTS:
        status, _ = call("GET", f"/api/clients/id/{ids[other[tenant]]}", key=KEYS[tenant]["admin"])
        assert status == 404, f"{tenant} read the other tenant's client: {status}"
    ok("same client email in both tenants (each finds only its own; other tenant's client ID is 404)")


def cleanup():
    removed = 0
    for table, key in CREATED:
        try:
            DDB.Table(table).delete_item(Key=key)
            removed += 1
        except Exception as e:  # report, keep going
            print(f"  cleanup failed for {table} {key}: {e}")
    print(f"Cleanup: {removed}/{len(CREATED)} test records hard-deleted.")


if __name__ == "__main__":
    print(f"Test function URL: {URL} | run {RUN}")
    try:
        check_auth()
        check_cross_tenant_category()
        check_same_id_and_code()
        check_same_client_email()
    finally:
        cleanup()
    print(f"\nAll {len(PASSED)} live isolation checks passed.")
