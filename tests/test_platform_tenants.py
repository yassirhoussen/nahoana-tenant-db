"""
Tenant lifecycle checks (docs/multi-tenancy/PHASE_07_TENANT_LIFECYCLE.md): the platform API to list, suspend,
reactivate and rotate keys. Offline, on moto. Run directly:

    python3 tests/test_platform_tenants.py
"""
import asyncio
import json
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, ".")
os.environ.setdefault("ROUTE_MANIFEST_PATH", "tests/route_manifest_full.json")
os.environ.update(
    ENVIRONMENT="production", AWS_REGION="ca-central-1", AWS_DEFAULT_REGION="ca-central-1",
    AWS_ACCESS_KEY_ID="testing", AWS_SECRET_ACCESS_KEY="testing", TABLE_PREFIX="nh_test_",
    X_API_KEY_PLATFORM="platform-test-key", X_API_KEY_CONSOLE="console-test-key",
    ORDER_LINK_TOKEN_SECRET="order-link-master", PAY_LINK_TOKEN_SECRET="pay-link-master",
    OFFBOARDING_BUCKET="test-offboarding", OFFBOARDING_RETENTION_DAYS="90", KEY_ROTATION_DAYS="90",
)

import boto3  # noqa: E402
from moto import mock_aws  # noqa: E402

mock = mock_aws()
mock.start()

from src.business_logic.tenant.auth_logic import AuthLogic  # noqa: E402
from src.business_logic.tenant.db_setup import DbSetup  # noqa: E402
from quart_app import app  # noqa: E402
from src.dao.tenant.audit_log_dao import AuditLog, PlatformAuditLog  # noqa: E402
from src.dao.tenant.tenant_api_key_dao import TenantApiKeyDAO  # noqa: E402
from src.dao.tenant.tenant_dao import TenantDAO  # noqa: E402
from src.models.tenant.tenant import Tenant  # noqa: E402
from src.utils.tenant_context import tenant_scope  # noqa: E402

PLATFORM = "platform-test-key"
SETTINGS = {"store": {"name": "T", "email": "hi@t.test", "address": {
    "street_name": "1 Main St", "city": "Moncton", "state": "NB", "postal_code": "E1C 1A1", "country": "Canada",
    "latitude": "46.0878", "longitude": "-64.7782"}}, "tax": {"rate": "0.15"}}
KEYS = {}
OPS_USERS = {}


TOKENS = {}   # operator username -> bearer token of a signed-in Nahoana operator
OPS_TENANT = "nahoana"


def call(method, path, key, body=None, operator="ops-alice", named=None, token=None):
    """`operator` picks the signed-in operator whose bearer token is sent (None: no token); `token` overrides it;
    `named` sends the X-Platform-Operator header (only the setup-db bootstrap reads it)."""
    async def go():
        headers = {"X-API-KEY": key}
        bearer = token or TOKENS.get(operator)
        if bearer:
            headers["Authorization"] = f"Bearer {bearer}"
        if named:
            headers["X-Platform-Operator"] = named
        r = await getattr(app.test_client(), method.lower())(
            path, headers=headers, **({"json": body} if body is not None else {}))
        return r.status_code, json.loads(await r.get_data() or b"{}")
    return asyncio.run(go())


def setup():
    assert not DbSetup.setup_all_tables()["errors"]
    boto3.client("s3", region_name="ca-central-1").create_bucket(
        Bucket="test-offboarding", CreateBucketConfiguration={"LocationConstraint": "ca-central-1"})
    from werkzeug.security import generate_password_hash
    from src.dao.tenant.user_dao import UserDAO
    from src.models.tenant.staff_session import SessionKind
    from src.models.tenant.user import User
    TenantDAO.create(Tenant(tenant_id=OPS_TENANT, name="Nahoana", settings=SETTINGS))
    with tenant_scope(TenantDAO.get_fresh(OPS_TENANT)):
        for name, role in (("ops-alice", "SUPER_ADMIN"), ("ops-bob", "SUPER_ADMIN"), ("ops-carol", "SUPER_ADMIN"),
                           ("ops-dave", "SUPER_ADMIN"), ("ops-admin", "ADMIN")):
            user = User(username=name, email=f"{name}@nahoana.test", password_hash=generate_password_hash("x"), role=role)
            UserDAO.create(user)
            TOKENS[name], _ = AuthLogic._issue(user, SessionKind.ACCESS, 30)
            if name == "ops-dave":
                OPS_USERS["dave"] = user
    for tid in ("alpha", "beta", "gamma"):
        TenantDAO.create(Tenant(tenant_id=tid, name=tid.title(), settings=SETTINGS))
        KEYS[(tid, "admin")], _ = TenantApiKeyDAO.issue(tid, "admin", label="test")
        KEYS[(tid, "ecom")], _ = TenantApiKeyDAO.issue(tid, "ecom", label="test")


def events(tenant_id, event_type):
    now = datetime.now(timezone.utc)
    with tenant_scope(TenantDAO.get_fresh(tenant_id)):
        found, _ = AuditLog.window(now - timedelta(hours=1), now + timedelta(hours=1), {"event_type": event_type}, limit=50)
    return found


def check_operator_proof():
    """A platform call needs the platform key AND the bearer token of a signed-in Nahoana operator. Only the
    setup-db bootstrap (no operator can exist before the tables) takes a typed name instead."""
    routes = (("GET", "/api/platform/tenants"), ("GET", "/api/platform/tenants/alpha"),
              ("GET", "/api/platform/audit/events?from=2026-01-01&to=2026-01-02"),
              ("POST", "/api/platform/tenants/alpha/suspend"), ("POST", "/api/platform/tenants/alpha/enter"))
    for method, path in routes:
        status, body = call(method, path, PLATFORM, operator=None, named="ops-alice")
        assert status == 401 and body["error_code"] == "SESSION_REQUIRED", (path, status, body)   # a typed name is no proof
        assert call(method, path, PLATFORM, token="not-a-token")[0] == 401, path
        # signed in, but not a Nahoana operator: an ADMIN of the operator tenant, and a staff member of a tenant
        status, body = call(method, path, PLATFORM, operator="ops-admin")
        assert status == 403 and body["error_code"] == "OPERATOR_FORBIDDEN", (path, status, body)
    assert TenantDAO.get_fresh("alpha").status == "active", "nothing changed"
    assert call("POST", "/api/platform/setup-db", PLATFORM, operator=None)[0] == 400
    assert call("POST", "/api/platform/setup-db", PLATFORM, operator=None, named="x")[0] == 400
    assert call("POST", "/api/platform/setup-db", PLATFORM, operator=None, named="ops-alice")[0] == 200
    assert call("GET", "/api/categories/list", PLATFORM)[0] == 403, "the platform key still reaches only /api/platform"
    assert call("GET", "/api/categories/list", KEYS[("alpha", "admin")], operator=None)[0] == 200
    # an operator's token is not a platform credential by itself: the platform key is needed too
    assert call("GET", "/api/platform/tenants", "wrong-key")[0] == 401
    print("PASS check_operator_proof")


def console(method, path, token, body=None):
    """A console call: the console key plus a bearer token (an operator's, or one from `enter`)."""
    return call(method, path, "console-test-key", body, operator=None, token=token)


def check_last_operator():
    """The operator tenant must keep an active SUPER_ADMIN: the last one can't be disabled, deleted or demoted, and the
    operator tenant is a fixed constant (not a setting that could move the protection)."""
    from src.dao.tenant.user_dao import UserDAO
    from src.config.config import config as live_config
    from src.models import constants
    assert constants.OPERATOR_TENANT_ID == OPS_TENANT == "nahoana" and "OPERATOR_TENANT_ID" not in live_config["PLATFORM"]
    with tenant_scope(TenantDAO.get_fresh(OPS_TENANT)):
        ids = {u.username: u.user_id for u in UserDAO.scan()}
    # A staff member can't change their own role or status, so the way to remove the last operator is the tenant's own
    # admin key (or a script): that is the path the guard exists for.
    key, _ = TenantApiKeyDAO.issue(OPS_TENANT, "admin", label="test")

    def admin(method, path, body=None):
        return call(method, path, key, body, operator=None)

    # alice, bob and carol are active (dave was disabled earlier): two can go, the last cannot
    for name in ("ops-bob", "ops-carol"):
        assert admin("PUT", f"/api/users/{ids[name]}/status", {"status": "inactive"})[0] == 200, name
    for label, path, body in (("disable", f"/api/users/{ids['ops-alice']}/status", {"status": "inactive"}),
                              ("demote", f"/api/users/{ids['ops-alice']}/role", {"role": "ADMIN"})):
        code, answer = admin("PUT", path, body)
        assert code == 409 and answer["error_code"] == "LAST_OPERATOR", (label, code, answer)
    code, answer = admin("DELETE", f"/api/users/{ids['ops-alice']}")
    assert code == 409 and answer["error_code"] == "LAST_OPERATOR", (code, answer)
    assert call("GET", "/api/platform/tenants", PLATFORM, operator="ops-alice")[0] == 200, "the last operator still works"
    for name in ("ops-bob", "ops-carol"):       # put them back; reactivation is always allowed
        assert admin("PUT", f"/api/users/{ids[name]}/status", {"status": "active"})[0] == 200, name
    # with others active again, any one of them may be disabled
    assert admin("PUT", f"/api/users/{ids['ops-alice']}/status", {"status": "inactive"})[0] == 200
    assert admin("PUT", f"/api/users/{ids['ops-alice']}/status", {"status": "active"})[0] == 200
    print("PASS check_last_operator")


def check_optimistic_lock():
    """A tenant is saved only if it is still the version that was read (docs/multi-tenancy/PHASE_02 follow-up)."""
    from src.exceptions import TenantVersionConflict
    first = TenantDAO.get_fresh("beta")
    second = TenantDAO.get_fresh("beta")
    version = first.config_version
    first.name = "Beta One"
    TenantDAO.save(first)
    assert first.config_version == version + 1 and TenantDAO.get_fresh("beta").name == "Beta One"
    TenantDAO.save(first)                                  # the same object can be saved again: its version moved with it
    second.name = "Beta Two"
    try:
        TenantDAO.save(second)
        raise AssertionError("a stale copy must not overwrite")
    except TenantVersionConflict as e:
        assert e.status == 409 and e.error_code == "TENANT_VERSION_CONFLICT"
    assert second.config_version == version, "a refused save leaves the object as it was read"
    assert TenantDAO.get_fresh("beta").name == "Beta One" and TenantDAO.get_fresh("beta").config_version == version + 2
    # a row from before the field existed (no config_version) is still accepted
    from src.services.dynamodb_service import update_item
    update_item(Tenant, {"tenant_id": "beta"}, "REMOVE config_version")
    legacy = TenantDAO.get_fresh("beta")
    TenantDAO.save(legacy)
    # the platform API refuses to apply a change on top of a concurrent one, and changes nothing
    stale = TenantDAO.get_fresh("beta")
    other = TenantDAO.get_fresh("beta")
    other.name = "Beta Three"
    TenantDAO.save(other)
    real = TenantDAO.get_fresh
    TenantDAO.get_fresh = classmethod(lambda cls, tid: stale if tid == "beta" else real(tid))
    try:
        status, body = call("POST", "/api/platform/tenants/beta/suspend", PLATFORM)
    finally:
        TenantDAO.get_fresh = real
    assert status == 409 and body["error_code"] == "TENANT_VERSION_CONFLICT", (status, body)
    assert TenantDAO.get_fresh("beta").status == "active" and TenantDAO.get_fresh("beta").name == "Beta Three"
    print("PASS check_optimistic_lock")


def check_operator_entry():
    from src.config.config import config as live_config
    from src.dao.tenant.user_dao import UserDAO
    # the platform door and the console door both open a session in a tenant, as the support entry, SUPER_ADMIN
    status, body = call("POST", "/api/platform/tenants/gamma/enter", PLATFORM)
    assert status == 200 and body["data"]["read_only"] is False, body
    user = body["data"]["user"]
    assert user["role"] == "SUPER_ADMIN" and user["username"] == "nahoana-support" and user["firstname"] == "Nahoana Support", user
    assert "password_hash" not in json.dumps(body)
    status, body = console("GET", "/api/platform/tenants", TOKENS["ops-alice"])
    assert status == 200 and {t["tenant_id"] for t in body["data"]} == {"alpha", "beta", "gamma", "nahoana"}
    assert console("GET", "/api/platform/tenants", TOKENS["ops-admin"])[0] == 403
    assert console("POST", "/api/platform/tenants/gamma/suspend", TOKENS["ops-alice"])[0] == 403, "lifecycle changes need the platform key"
    status, body = console("POST", "/api/platform/tenants/gamma/enter", TOKENS["ops-alice"])
    assert status == 200
    entered = body["data"]["access_token"]
    # inside the tenant it is a normal SUPER_ADMIN staff session
    assert console("GET", "/api/categories/list", entered)[0] == 200
    assert console("GET", "/api/users/list", entered)[0] == 200
    status, body = console("POST", "/api/categories/create", entered, {"name": "Made by support", "description": "x", "status": "active"})
    assert status in (200, 201), body
    cid = body["data"]["category_id"]
    own = console("GET", "/api/categories/list", TOKENS["ops-alice"])
    assert own[0] == 200 and "Made by support" not in json.dumps(own[1]), "the operator's own token is a session in the operator tenant only"
    assert console("POST", "/api/users/update-password", entered, {"current_password": "x", "new_password": "y"})[0] == 403
    # nothing was created in the tenant: it has no record of the entry or the operator
    with tenant_scope(TenantDAO.get_fresh("gamma")):
        names = {u.username for u in UserDAO.scan()}
    assert "nahoana-support" not in names and "ops-alice" not in names, names
    # the audit trail names the operator, the support entry and the caller kind, in both logs
    entered_event = events("gamma", "platform_operator_entered")[-1]
    assert entered_event.operator == "ops-alice" and entered_event.actor_kind == "PLATFORM_KEY"
    created = [e for e in events("gamma", "record_created") if e.target_id == cid][0]
    assert created.operator == "ops-alice" and created.actor_kind == "PLATFORM_OPERATOR", vars(created)
    assert created.actor_username == "nahoana-support" and created.platform_staff is True
    assert any(e.target_id == "gamma" and e.operator == "ops-alice" for e in platform_events("platform_operator_entered"))
    # the tenant can see who has access
    status, body = call("GET", "/api/tenants/current", KEYS[("gamma", "admin")], operator=None)
    assert body["data"]["support_access"] == [{"id": "nahoana-support", "name": "Nahoana Support"}], body
    # a suspended tenant: still enterable, read-only; a session opened while active drops to read-only at once
    assert call("POST", "/api/platform/tenants/gamma/suspend", PLATFORM)[0] == 200
    assert console("GET", "/api/categories/list", entered)[0] == 200
    status, body = console("POST", "/api/categories/create", entered, {"name": "Refused", "description": "x", "status": "active"})
    assert status == 403 and body["error_code"] == "TENANT_READ_ONLY", (status, body)
    status, body = console("POST", "/api/platform/tenants/gamma/enter", TOKENS["ops-alice"])
    assert status == 200 and body["data"]["read_only"] is True
    ro = body["data"]["access_token"]
    assert console("POST", "/api/categories/create", ro, {"name": "Refused", "description": "x", "status": "active"})[0] == 403
    assert console("POST", "/api/users/token/refresh", ro)[0] == 200, "ending or extending the session is still allowed"
    assert console("POST", "/api/users/logout", ro)[0] == 200
    assert console("GET", "/api/categories/list", ro)[0] == 401
    assert call("POST", "/api/platform/tenants/gamma/reactivate", PLATFORM)[0] == 200
    assert console("POST", "/api/categories/create", entered, {"name": "Allowed again", "description": "x", "status": "active"})[0] in (200, 201)
    # support entries: more than one, chosen at entry; an unknown one is refused; removing one ends its sessions
    original = list(live_config["PLATFORM"]["SUPPORT_ENTRIES"])
    live_config["PLATFORM"]["SUPPORT_ENTRIES"] = original + [{"id": "nahoana-billing", "name": "Nahoana Billing"}]
    try:
        status, body = call("POST", "/api/platform/tenants/gamma/enter", PLATFORM, {"entry": "nahoana-billing"})
        assert status == 200 and body["data"]["user"]["firstname"] == "Nahoana Billing"
        billing = body["data"]["access_token"]
        assert console("GET", "/api/categories/list", billing)[0] == 200
        assert call("GET", "/api/tenants/current", KEYS[("gamma", "admin")], operator=None)[1]["data"]["support_access"] == [
            {"id": "nahoana-support", "name": "Nahoana Support"}, {"id": "nahoana-billing", "name": "Nahoana Billing"}]
        assert call("POST", "/api/platform/tenants/gamma/enter", PLATFORM, {"entry": "nope"})[0] == 400
    finally:
        live_config["PLATFORM"]["SUPPORT_ENTRIES"] = original
    assert console("GET", "/api/categories/list", billing)[0] == 401, "an entry removed from the list ends its sessions"
    # an operator who is disabled loses every session they opened, and their own platform access, at once
    status, body = call("POST", "/api/platform/tenants/gamma/enter", PLATFORM, operator="ops-dave")
    dave = body["data"]["access_token"]
    assert console("GET", "/api/categories/list", dave)[0] == 200
    with tenant_scope(TenantDAO.get_fresh(OPS_TENANT)):
        user = UserDAO.get({"user_id": OPS_USERS["dave"].user_id}, consistent=True)
        user.status = "inactive"
        UserDAO.save(user)
    assert console("GET", "/api/categories/list", dave)[0] == 401
    assert call("GET", "/api/platform/tenants", PLATFORM, operator="ops-dave")[0] == 401
    # the operator tenant is protected, and cannot be entered
    for path in ("suspend", "offboard"):
        status, body = call("POST", f"/api/platform/tenants/{OPS_TENANT}/{path}", PLATFORM)
        assert status == 409 and body["error_code"] == "TENANT_STATE", (path, status, body)
    assert call("POST", f"/api/platform/tenants/{OPS_TENANT}/delete", PLATFORM, {"confirm": OPS_TENANT})[0] == 409
    assert call("POST", f"/api/platform/tenants/{OPS_TENANT}/enter", PLATFORM)[0] == 400
    assert call("POST", "/api/platform/tenants/ghost/enter", PLATFORM)[0] == 404
    print("PASS check_operator_entry")


def check_support_entry_config():
    import importlib
    from src.config import config as config_module
    good = '[{"id": "acme-ops", "name": "Acme Ops"}, {"id": "acme-billing", "name": "Acme Billing"}]'
    for raw, expected in ((None, ["nahoana-support"]), ("", ["nahoana-support"]), (good, ["acme-ops", "acme-billing"]),
                          ("not json", ["nahoana-support"]), ("[]", ["nahoana-support"]),
                          ('[{"id": "X", "name": "bad id"}]', ["nahoana-support"]),
                          ('[{"id": "dup-one", "name": "a"}, {"id": "dup-one", "name": "b"}]', ["nahoana-support"]),
                          ('[{"id": "no-name", "name": " "}]', ["nahoana-support"])):
        if raw is None:
            os.environ.pop("PLATFORM_SUPPORT_ENTRIES", None)
        else:
            os.environ["PLATFORM_SUPPORT_ENTRIES"] = raw
        assert [e["id"] for e in config_module._load_support_entries()] == expected, raw
    os.environ.pop("PLATFORM_SUPPORT_ENTRIES", None)
    print("PASS check_support_entry_config")


def check_access():
    base = "/api/platform/tenants"
    assert call("GET", base, PLATFORM)[0] == 200
    for key in (KEYS[("alpha", "admin")], KEYS[("alpha", "ecom")]):
        assert call("GET", base, key)[0] == 403, "only the platform key (or the console's operator routes) reach these routes"
    assert call("POST", base + "/alpha/suspend", "console-test-key")[0] == 403, "the console key reaches only list, get and enter"
    assert call("GET", base, "nope")[0] == 401
    print("PASS check_access")


def check_list_and_get():
    status, body = call("GET", "/api/platform/tenants", PLATFORM)
    rows = {t["tenant_id"]: t for t in body["data"]}
    assert set(rows) == {"alpha", "beta", "gamma", "nahoana"} and rows["alpha"]["active_keys"] == {"admin": 1, "ecom": 1}, rows
    assert rows["alpha"]["status"] == "active"
    status, body = call("GET", "/api/platform/tenants/alpha", PLATFORM)
    assert status == 200 and len(body["data"]["keys"]) == 2
    text = json.dumps(body)
    assert KEYS[("alpha", "admin")] not in text and "key_hash" not in text and "nk_" not in text, "no key secret in answers"
    assert call("GET", "/api/platform/tenants/ghost", PLATFORM)[0] == 404
    print("PASS check_list_and_get")


def check_suspend_and_reactivate():
    key = KEYS[("alpha", "admin")]
    assert call("GET", "/api/categories/list", key)[0] == 200
    status, body = call("POST", "/api/platform/tenants/alpha/suspend", PLATFORM, {"reason": "unpaid invoice"})
    assert status == 200 and body["data"]["status"] == "suspended" and body["data"]["changed"] is True, body
    assert call("GET", "/api/categories/list", key)[0] == 401, "a suspended tenant's keys stop working"
    assert call("GET", "/api/categories/list", KEYS[("beta", "admin")])[0] == 200, "other tenants are untouched"
    again = call("POST", "/api/platform/tenants/alpha/suspend", PLATFORM)[1]["data"]
    assert again["changed"] is False
    assert len(events("alpha", "tenant_suspended")) == 1, "a repeat writes no second event"
    assert any(c.field == "reason" and c.new == "unpaid invoice" for c in events("alpha", "tenant_suspended")[0].changes)
    status, body = call("POST", "/api/platform/tenants/alpha/reactivate", PLATFORM)
    assert status == 200 and body["data"]["status"] == "active"
    assert call("GET", "/api/categories/list", key)[0] == 200
    assert len(events("alpha", "tenant_reactivated")) == 1
    assert call("POST", "/api/platform/tenants/ghost/suspend", PLATFORM)[0] == 404
    print("PASS check_suspend_and_reactivate")


def check_key_rotation():
    old = KEYS[("beta", "ecom")]
    status, body = call("POST", "/api/platform/tenants/beta/keys", PLATFORM, {"scope": "ecom", "label": "rotation"})
    assert status == 201 and body["data"]["api_key"].startswith("nk_ecom_"), body
    new, new_id = body["data"]["api_key"], body["data"]["key_id"]
    assert call("POST", "/api/platform/tenants/beta/keys", PLATFORM, {"scope": "root"})[0] == 400
    # overlap: both work until the old one is revoked
    assert call("GET", "/api/categories/list", old)[0] == 200 and call("GET", "/api/categories/list", new)[0] == 200
    old_id = [k["key_id"] for k in call("GET", "/api/platform/tenants/beta", PLATFORM)[1]["data"]["keys"]
              if k["scope"] == "ecom" and k["key_id"] != new_id][0]
    assert new not in json.dumps(call("GET", "/api/platform/tenants/beta", PLATFORM)[1]), "the key is shown once only"
    status, body = call("POST", f"/api/platform/tenants/beta/keys/{old_id}/revoke", PLATFORM)
    assert status == 200 and body["data"]["status"] == "revoked", body
    assert call("GET", "/api/categories/list", old)[0] == 401 and call("GET", "/api/categories/list", new)[0] == 200
    assert call("POST", f"/api/platform/tenants/beta/keys/{old_id}/revoke", PLATFORM)[1]["data"]["changed"] is False
    # the last active key of a scope is protected
    status, body = call("POST", f"/api/platform/tenants/beta/keys/{new_id}/revoke", PLATFORM)
    assert status == 409, body
    assert call("POST", f"/api/platform/tenants/beta/keys/{new_id}/revoke", PLATFORM, {"allow_last": True})[0] == 200
    assert call("POST", "/api/platform/tenants/beta/keys/deadbeef0000/revoke", PLATFORM)[0] == 404
    assert call("POST", "/api/platform/tenants/alpha/keys/short/revoke", PLATFORM)[0] == 404
    assert len(events("beta", "tenant_key_issued")) == 1 and len(events("beta", "tenant_key_revoked")) == 2
    print("PASS check_key_rotation")


def platform_events(event_type):
    now = datetime.now(timezone.utc)
    found, _ = PlatformAuditLog.window(now - timedelta(hours=1), now + timedelta(hours=1), {"event_type": event_type}, limit=50)
    return found


def check_caller_recorded():
    # a change names the verified operator in the tenant's log and in the platform log
    assert call("POST", "/api/platform/tenants/alpha/suspend", PLATFORM, {"reason": "caller test"}, operator="ops-alice")[0] == 200
    tenant_event = events("alpha", "tenant_suspended")[-1]
    assert tenant_event.actor_kind == "PLATFORM_KEY" and tenant_event.operator == "ops-alice", vars(tenant_event)
    assert tenant_event.request_id, "request id recorded"
    platform_event = [e for e in platform_events("tenant_suspended") if e.target_id == "alpha"][-1]
    assert platform_event.actor_kind == "PLATFORM_KEY" and platform_event.operator == "ops-alice"
    assert call("POST", "/api/platform/tenants/alpha/reactivate", PLATFORM, operator="ops-alice")[0] == 200
    # a read is recorded too
    before = len(platform_events("platform_read"))
    call("GET", "/api/platform/tenants", PLATFORM, operator="ops-bob")
    call("GET", "/api/platform/tenants/beta", PLATFORM, operator="ops-dave")
    reads = platform_events("platform_read")
    assert len(reads) == before + 2 and {r.operator for r in reads[:2]} == {"ops-bob", "ops-dave"}, [vars(r) for r in reads[:2]]
    assert all(r.actor_kind == "PLATFORM_KEY" for r in reads)
    # reading the platform audit log is recorded (the answer then contains the read itself)
    now = datetime.now(timezone.utc)
    window = f"from={(now - timedelta(hours=1)).isoformat().replace('+00:00', 'Z')}&to={(now + timedelta(hours=1)).isoformat().replace('+00:00', 'Z')}"
    status, body = call("GET", f"/api/platform/audit/events?{window}&event_type=platform_read&operator=ops-carol", PLATFORM, operator="ops-carol")
    assert status == 200 and any(e["target_type"] == "platform_audit" and e["operator"] == "ops-carol" for e in
                                 call("GET", f"/api/platform/audit/events?{window}&event_type=platform_read", PLATFORM)[1]["data"])
    print("PASS check_caller_recorded")


def check_rotation_due():
    rows = call("GET", "/api/platform/tenants/alpha", PLATFORM)[1]["data"]
    assert rows["rotation_due"] == [] and all(k["age_days"] == 0 for k in rows["keys"]), rows
    # a key 100 days old is due; a revoked old key never is
    old = TenantApiKeyDAO.list_for_tenant("alpha")[0]
    old.created_at = (datetime.now(timezone.utc) - timedelta(days=100)).isoformat()
    TenantApiKeyDAO.save(old)
    data = call("GET", "/api/platform/tenants/alpha", PLATFORM)[1]["data"]
    assert data["rotation_due"] == [old.key_id], data
    assert [t["tenant_id"] for t in call("GET", "/api/platform/tenants?rotation_due=true", PLATFORM)[1]["data"]] == ["alpha"]
    assert call("POST", f"/api/platform/tenants/alpha/keys/{old.key_id}/revoke", PLATFORM, {"allow_last": True})[0] == 200
    assert call("GET", "/api/platform/tenants/alpha", PLATFORM)[1]["data"]["rotation_due"] == []
    # restore alpha's keys for the later checks
    KEYS[("alpha", old.scope)] = call("POST", "/api/platform/tenants/alpha/keys", PLATFORM, {"scope": old.scope})[1]["data"]["api_key"]
    print("PASS check_rotation_due")


def seed_alpha_records():
    from src.dao.catalog.category_dao import CategoryDAO
    from src.models.catalog.category import Category
    for tid in ("alpha", "beta"):
        with tenant_scope(TenantDAO.get_fresh(tid)):
            for n in range(3):
                CategoryDAO.create(Category(name=f"{tid} cake {n}"))


def check_offboarding():
    s3 = boto3.client("s3", region_name="ca-central-1")
    seed_alpha_records()
    # a failed export changes nothing
    os.environ["OFFBOARDING_BUCKET"] = "missing-bucket"
    from src.config.config import config as live_config
    good = live_config["LIFECYCLE"]["OFFBOARDING_BUCKET"]
    live_config["LIFECYCLE"]["OFFBOARDING_BUCKET"] = "missing-bucket"
    status, body = call("POST", "/api/platform/tenants/alpha/offboard", PLATFORM)
    assert status == 502 and body["error_code"] == "EXPORT_FAILED", (status, body)
    assert TenantDAO.get_fresh("alpha").status == "active" and call("GET", "/api/categories/list", KEYS[("alpha", "admin")])[0] == 200
    live_config["LIFECYCLE"]["OFFBOARDING_BUCKET"] = good
    # a plain export leaves the tenant running
    status, body = call("POST", "/api/platform/tenants/alpha/export", PLATFORM)
    assert status == 200 and body["data"]["location"].startswith("s3://test-offboarding/tenants/alpha/"), body
    assert TenantDAO.get_fresh("alpha").status == "active"
    # offboard
    status, body = call("POST", "/api/platform/tenants/alpha/offboard", PLATFORM, {"reason": "contract ended"})
    assert status == 200 and body["data"]["status"] == "offboarding" and body["data"]["changed"] is True, body
    data = body["data"]
    deadline = datetime.fromisoformat(data["delete_after"])
    assert 89 <= (deadline - datetime.fromisoformat(data["offboarded_at"])).days <= 90
    location = data["export_location"]
    prefix = location.split("/", 3)[3]
    objects = {o["Key"]: o for o in s3.list_objects_v2(Bucket="test-offboarding", Prefix=prefix)["Contents"]}
    manifest = json.loads(s3.get_object(Bucket="test-offboarding", Key=prefix + "manifest.json")["Body"].read())
    assert manifest["tenant_id"] == "alpha" and f"{prefix}manifest.json" in objects and f"{prefix}_tenant.json" in objects
    by_table = {t["table"]: t for t in manifest["tables"]}
    assert by_table["Categories"]["items"] == 3 and by_table["Categories"]["key"] in objects, by_table
    rows = [json.loads(x) for x in s3.get_object(Bucket="test-offboarding", Key=by_table["Categories"]["key"])["Body"].read().decode().splitlines()]
    assert {r["tenant_id"] for r in rows} == {"alpha"} and len(rows) == 3, "only alpha's records, never beta's"
    assert s3.head_object(Bucket="test-offboarding", Key=prefix + "manifest.json")["ServerSideEncryption"] == "AES256"
    registry = json.loads(s3.get_object(Bucket="test-offboarding", Key=prefix + "_tenant.json")["Body"].read())
    assert "key_hash" not in json.dumps(registry) and registry["api_keys"], "keys listed by id, never their hash"
    # the tenant is stopped; others are not
    assert call("GET", "/api/categories/list", KEYS[("alpha", "admin")])[0] == 401
    assert call("GET", "/api/categories/list", KEYS[("beta", "admin")])[0] == 200
    status, body = call("POST", "/api/platform/tenants/alpha/enter", PLATFORM)   # Nahoana can still look, read-only
    assert status == 200 and body["data"]["read_only"] is True and body["data"]["tenant"]["status"] == "offboarding"
    during_offboarding = body["data"]["access_token"]
    assert call("GET", "/api/categories/list", "console-test-key", operator=None, token=during_offboarding)[0] == 200
    assert call("POST", "/api/categories/create", "console-test-key", {"name": "no", "description": "x", "status": "active"},
                operator=None, token=during_offboarding)[0] == 403
    assert call("POST", "/api/platform/tenants/alpha/offboard", PLATFORM)[1]["data"]["changed"] is False
    assert call("POST", "/api/platform/tenants/alpha/suspend", PLATFORM)[0] == 409, "an offboarding tenant is not suspended"
    event = events("alpha", "tenant_offboarding")[0]
    assert event.operator == "ops-alice" and any(c.field == "reason" for c in event.changes)
    # deleting: confirm, status and retention are all enforced
    assert call("POST", "/api/platform/tenants/alpha/delete", PLATFORM, {})[0] == 400
    assert call("POST", "/api/platform/tenants/alpha/delete", PLATFORM, {"confirm": "beta"})[0] == 400
    assert call("POST", "/api/platform/tenants/beta/delete", PLATFORM, {"confirm": "beta"})[1]["error_code"] == "TENANT_STATE"
    status, body = call("POST", "/api/platform/tenants/alpha/delete", PLATFORM, {"confirm": "alpha"})
    assert status == 409 and body["error_code"] == "RETENTION_NOT_REACHED" and body["delete_after"], body
    # reactivating cancels offboarding
    assert call("POST", "/api/platform/tenants/alpha/reactivate", PLATFORM)[1]["data"]["status"] == "active"
    d = call("GET", "/api/platform/tenants/alpha", PLATFORM)[1]["data"]
    assert d["offboarded_at"] is None and d["delete_after"] is None
    assert call("GET", "/api/categories/list", KEYS[("alpha", "admin")])[0] == 200
    # offboard again, then let retention pass
    assert call("POST", "/api/platform/tenants/alpha/offboard", PLATFORM)[0] == 200
    tenant = TenantDAO.get_fresh("alpha")
    tenant.delete_after = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    TenantDAO.save(tenant)
    # ... but not if the export has gone from the bucket
    for o in s3.list_objects_v2(Bucket="test-offboarding", Prefix=tenant.export_location.split("/", 3)[3])["Contents"]:
        if o["Key"].endswith("manifest.json"):
            s3.delete_object(Bucket="test-offboarding", Key=o["Key"])
    status, body = call("POST", "/api/platform/tenants/alpha/delete", PLATFORM, {"confirm": "alpha"})
    assert status == 409 and body["error_code"] == "EXPORT_FAILED", body
    assert call("POST", "/api/platform/tenants/alpha/export", PLATFORM)[0] == 200   # export again, new location
    tenant = TenantDAO.get_fresh("alpha")
    tenant.export_location = call("GET", "/api/platform/tenants/alpha", PLATFORM)[1]["data"]["export_location"]
    # point the tenant at the fresh export (the offboard export it holds lost its manifest)
    latest = sorted(o["Key"] for o in s3.list_objects_v2(Bucket="test-offboarding", Prefix="tenants/alpha/")["Contents"] if o["Key"].endswith("manifest.json"))[-1]
    tenant.export_location = "s3://test-offboarding/" + latest[: -len("manifest.json")]
    TenantDAO.save(tenant)
    status, body = call("POST", "/api/platform/tenants/alpha/delete", PLATFORM, {"confirm": "alpha"})
    assert status == 200 and body["data"]["status"] == "deleted" and body["data"]["deleted"]["Categories"] == 3, body
    assert body["data"]["deleted"]["TenantApiKeys"] >= 2
    # alpha's records are gone, beta's are not, the registry row stays
    with tenant_scope(TenantDAO.get_fresh("beta")):
        from src.dao.catalog.category_dao import CategoryDAO
        assert len(CategoryDAO.scan()) == 3, "beta untouched"
    from src.services.dynamodb_service import _all_pages, get_table
    from src.models.catalog.category import Category
    with tenant_scope(TenantDAO.get_fresh("alpha")):
        from src.services.dynamodb_service import _tenant_key_condition
        assert _all_pages(get_table(Category).query, KeyConditionExpression=_tenant_key_condition()) == []
    assert TenantApiKeyDAO.list_for_tenant("alpha") == []
    row = TenantDAO.get_fresh("alpha")
    assert row.status == "deleted" and row.deleted_at and not row.settings.to_dict()["store"].get("name") and not row.settings.to_dict()["store"].get("email"), row.to_dict()
    assert call("GET", "/api/categories/list", KEYS[("alpha", "admin")])[0] == 401
    assert call("POST", "/api/platform/tenants/alpha/reactivate", PLATFORM)[0] == 409
    assert call("POST", "/api/platform/tenants/alpha/enter", PLATFORM)[0] == 409, "nothing left to enter"
    assert call("POST", "/api/platform/tenants/alpha/keys", PLATFORM, {"scope": "admin"})[0] == 409
    assert call("POST", "/api/platform/tenants/alpha/delete", PLATFORM, {"confirm": "alpha"})[1]["data"]["changed"] is False
    deleted = [e for e in platform_events("tenant_deleted") if e.target_id == "alpha"][0]
    assert deleted.operator == "ops-alice" and deleted.actor_kind == "PLATFORM_KEY"
    assert [e for e in platform_events("tenant_offboarding") if e.target_id == "alpha"]
    print("PASS check_offboarding")


if __name__ == "__main__":
    setup()
    check_access()
    check_operator_proof()
    check_support_entry_config()
    check_list_and_get()
    check_suspend_and_reactivate()
    check_key_rotation()
    check_caller_recorded()
    check_rotation_due()
    check_offboarding()
    check_operator_entry()
    check_optimistic_lock()      # before check_last_operator: that one ends the operators' sessions
    check_last_operator()
    print("\nAll platform tenant checks passed.")
