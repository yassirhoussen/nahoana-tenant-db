"""
Staff authentication, sessions, roles and guards (Phase 4 steps 4.2-4.5,
docs/multi-tenancy/PHASE_04_STAFF_AUTH_SHARED_CONSOLE.md).

Offline, on moto (requirements-dev.txt). Run directly:

    python3 tests/test_staff_auth.py

The shared admin console's key alone reaches only the public auth routes; every
other call also carries `Authorization: Bearer <token>`, re-checked on every
call. Covers: tokens (issue, refresh window and absolute cap, logout,
revocation on disable / role / password change), the tenant coming from our own
records, suspension, lockout and rate limits, OTP attempt limits, the route
-> minimum-role table, the rank guards, the last-admin rule, the VIEWER
exceptions, feature gates and the tenants endpoints.
"""
import asyncio
import time
import os
import re
import sys
from datetime import datetime, timedelta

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
    X_API_KEY_CONSOLE="console-test-key",
    STAFF_RESET_LIMIT="100",
    STAFF_FORGOT_MIN_SECONDS="0",
    ORDER_LINK_TOKEN_SECRET="order-link-test-secret",
)

from moto import mock_aws  # noqa: E402

mock = mock_aws()
mock.start()

from src.business_logic.tenant.audit_view import AuditView  # noqa: E402
from src.business_logic.tenant.auth_logic import AuthLogic  # noqa: E402
from src.business_logic.tenant.db_setup import DbSetup  # noqa: E402
from quart_app import app  # noqa: E402
from src.config.config import config  # noqa: E402
from src.dao.sales.order_dao import OrderDAO  # noqa: E402
from src.dao.tenant.staff_session_dao import StaffSessionDAO  # noqa: E402
from src.dao.tenant.tenant_api_key_dao import TenantApiKeyDAO  # noqa: E402
from src.dao.tenant.tenant_dao import TenantDAO  # noqa: E402
from src.dao.tenant.tenant_slug_dao import TenantSlugDAO  # noqa: E402
from src.dao.tenant.user_dao import UserDAO  # noqa: E402
from src.models import constants  # noqa: E402
from src.models.constants import OrderStatus  # noqa: E402
from src.models.sales.order import Order, OrderItem  # noqa: E402
from src.models.tenant.staff_session import StaffSession  # noqa: E402
from src.models.tenant.tenant import Tenant, TenantStatus  # noqa: E402
from src.models.tenant.tenant_settings import TenantSettings  # noqa: E402
from src.services import staff_email  # noqa: E402
from src.utils.tenant_context import tenant_scope  # noqa: E402

from src.core.api.nh_blueprint import NhBlueprint  # noqa: E402
from src.core.api.response import ok  # noqa: E402

# A blueprint that declares its own contract, mounted on the real app (before its first request) to prove
# check_api_key() reads what NhBlueprint routes declare. Not in route_roles.py or ECOM_ALLOWED_ROUTES.
wired = NhBlueprint("wired_test", __name__)


@wired.route("/manage", methods=["GET"], role="MANAGER", operation="wired.manage")
async def wired_manage():
    return await ok({"route": "manage"})


@wired.route("/shop", methods=["GET"], role="VIEWER", ecom=True, operation="wired.shop")
async def wired_shop():
    return await ok({"route": "shop"})


@wired.route("/staff-only", methods=["GET"], role="VIEWER", operation="wired.staff_only")
async def wired_staff_only():
    return await ok({"route": "staff-only"})


for _prefix in ("/api/v1/wiredtest", "/api/wiredtest"):
    app.register_blueprint(wired, url_prefix=_prefix, name="wired_test_" + ("v1" if "v1" in _prefix else "legacy"))
    wired.publish_specs("v1", _prefix)

CONSOLE = "console-test-key"
PASSWORD = "Correct-horse-1"
KEYS = {}
_ip = [0]


class FakeEmail:
    sent = []

    def send_email(self, to_address, subject, body_text, body_html=None, **_):
        FakeEmail.sent.append({"to": to_address, "subject": subject, "text": body_text})


staff_email.EmailService = FakeEmail


async def _open(method, path, key, json=None, token=None, ip=None):
    _ip[0] += 1
    headers = {"X-API-KEY": key, "X-Client-IP": ip or f"10.1.{_ip[0] // 250}.{_ip[0] % 250}"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    response = await app.test_client().open(path, method=method, headers=headers, json=json)
    return response.status_code, await response.get_json(), response.headers


def call(method, path, key=CONSOLE, json=None, token=None, ip=None):
    status, body, headers = asyncio.run(_open(method, path, key, json, token, ip))
    assert isinstance(body, dict) and "message" in body and "data" in body, (method, path, status, body)
    return status, body


def code_of(body):
    return body.get("error_code")


def last_code(pattern):
    match = re.search(pattern, FakeEmail.sent[-1]["text"])
    assert match, FakeEmail.sent[-1]["text"]
    return match.group(1)


BILLING = {"civic_number": "1", "street_name": "Main", "town": "Moncton", "province": "NB",
           "postal_code": "E1C 0A1", "country": "Canada"}


def client_payload(first, email, phone):
    return {"first_name": first, "last_name": "Test", "email": email, "phone_number": phone, "billing_address": BILLING}


def setup():
    assert not DbSetup.setup_all_tables()["errors"]
    for tid in ("a", "b"):
        TenantDAO.create(Tenant(tenant_id=tid, name=f"Tenant {tid.upper()}", settings=TenantSettings.from_dict({"store": {
            "name": f"Tenant {tid.upper()}", "email": f"hello@{tid}.example.test", "phone": "+1-506-555-0100",
            "address": {"street_name": "1 Test St", "city": "Moncton", "state": "NB", "postal_code": "E1C 0A1",
                        "country": "Canada", "latitude": 46.09, "longitude": -64.78}}})))
        assert TenantSlugDAO.claim(tid, tid)
        KEYS[tid], _ = TenantApiKeyDAO.issue(tid, "admin", label="test")


def make_user(tenant, username, role="VIEWER", mfa="none"):
    """Create a user with the tenant admin key and give them PASSWORD through the emailed link."""
    status, body = call("POST", "/api/users/create", KEYS[tenant],
                        {"username": username, "email": f"{username}@{tenant}.example.test", "role": role, "mfa": mfa})
    assert status == 201, (status, body)
    user = body["data"]
    status, _ = call("POST", "/api/users/reset-password", CONSOLE, {
        "tenant_slug": tenant, "username": user["username"], "reset_code": last_code(r"reset_code=([^&\s\"]+)"),
        "new_password": PASSWORD})
    assert status == 200
    return user


def login(tenant, username, password=PASSWORD, ip=None):
    return call("POST", "/api/users/login", CONSOLE, {"tenant_slug": tenant, "username": username, "password": password}, ip=ip)


def session_for(tenant, username, role="VIEWER"):
    """(user, token) for a fresh user logged in without OTP."""
    user = make_user(tenant, username, role)
    status, body = login(tenant, username)
    assert status == 200 and body["data"]["access_token"], body
    return user, body["data"]["access_token"]


def staff(method, path, token, json=None):
    return call(method, path, CONSOLE, json=json, token=token)


def as_session(token):
    return StaffSessionDAO.find(token)


def check_tokens():
    user, token = session_for("a", "tokenuser", "MANAGER")
    assert call("GET", "/api/orders/list", CONSOLE)[1]["error_code"] == "SESSION_REQUIRED", "console key alone is not enough"
    assert call("GET", "/api/orders/list", CONSOLE)[0] == 401
    status, body = staff("GET", "/api/orders/list", "not-a-token")
    assert (status, code_of(body)) == (401, "SESSION_EXPIRED"), body
    assert staff("GET", "/api/orders/list", token)[0] == 200

    # The token is stored hashed; the tenant and role come from our records, never from the request.
    stored = as_session(token)
    assert stored.token_hash != token and stored.tenant_id == "a" and stored.user_id == user["user_id"]
    status, body = call("GET", "/api/orders/list", CONSOLE, token=token, json=None)
    assert status == 200

    # A tenant admin key can't use the console-only routes; the console key can't use tenant routes without a token.
    for path in ("/api/users/login", "/api/users/forgot-password", "/api/users/logout", "/api/users/token/refresh",
                 "/api/users/update-password"):
        assert call("POST", path, KEYS["a"], {})[0] == 403, path
    assert call("GET", "/api/tenants/public/a", KEYS["a"])[0] == 403
    assert call("POST", "/api/platform/setup-db", CONSOLE)[0] == 403

    # A staff token of tenant A only ever sees tenant A: tenant B's data is invisible.
    userb, token_b = session_for("b", "tokenuser-b", "MANAGER")
    status, body = staff("POST", "/api/clients/create", token, client_payload("Ann", "ann@x.test", "5065550101"))
    assert status in (200, 201), body
    cid = body["data"]["client_id"]
    assert staff("GET", f"/api/clients/id/{cid}", token_b)[0] == 404, "tenant A's client leaked to tenant B staff"
    print("PASS tokens (hashed, required, tenant from our records, tenant keys refused on console routes, isolation)")


def check_refresh_and_logout():
    user, token = session_for("a", "refresher", "MANAGER")
    session = as_session(token)
    first_expiry = session.expires_at
    assert staff("POST", "/api/users/token/refresh", token)[1]["data"]["expires_at"] == first_expiry, "not near expiry: unchanged"

    # Near expiry: extended by the session length.
    session.expires_at = (datetime.now() + timedelta(minutes=5)).isoformat(timespec="seconds")
    StaffSessionDAO.save(session)
    status, body = staff("POST", "/api/users/token/refresh", token)
    new_expiry = datetime.fromisoformat(body["data"]["expires_at"])
    assert status == 200 and new_expiry > datetime.now() + timedelta(minutes=25), body

    # Never beyond 4 hours from login.
    session = as_session(token)
    session.login_at = (datetime.now() - timedelta(minutes=235)).isoformat(timespec="seconds")
    session.expires_at = (datetime.now() + timedelta(minutes=2)).isoformat(timespec="seconds")
    StaffSessionDAO.save(session)
    status, body = staff("POST", "/api/users/token/refresh", token)
    cap = datetime.now() + timedelta(minutes=6)
    assert status == 200 and datetime.fromisoformat(body["data"]["expires_at"]) <= cap, body

    # Expired is expired.
    session = as_session(token)
    session.expires_at = (datetime.now() - timedelta(seconds=5)).isoformat(timespec="seconds")
    StaffSessionDAO.save(session)
    assert code_of(staff("GET", "/api/orders/list", token)[1]) == "SESSION_EXPIRED"

    _, live = session_for("a", "leaver", "MANAGER")
    assert staff("POST", "/api/users/logout", live)[0] == 200
    status, body = staff("GET", "/api/orders/list", live)
    assert (status, code_of(body)) == (401, "SESSION_REVOKED"), body
    assert staff("POST", "/api/users/logout", live)[0] == 200, "logout is idempotent"
    assert call("POST", "/api/users/logout", CONSOLE)[0] == 200, "no token: still a success"
    assert call("POST", "/api/users/logout", CONSOLE, token="garbage")[0] == 200
    print("PASS refresh and logout (window, 4h cap, expiry, revoked after logout, idempotent)")


def check_revocation():
    admin, admin_token = session_for("a", "boss", "ADMIN")
    user, token = session_for("a", "worker", "MANAGER")
    uid = user["user_id"]

    assert staff("GET", "/api/orders/list", token)[0] == 200
    assert staff("PUT", f"/api/users/{uid}/role", admin_token, {"role": "VIEWER"})[0] == 200
    assert code_of(staff("GET", "/api/orders/list", token)[1]) == "SESSION_REVOKED", "role change ends sessions"

    _, token = (user, login("a", "worker")[1]["data"]["access_token"])
    assert staff("PUT", f"/api/users/{uid}/status", admin_token, {"status": "suspended"})[0] == 200
    assert code_of(staff("GET", "/api/orders/list", token)[1]) == "SESSION_REVOKED", "disable ends sessions"
    assert login("a", "worker")[0] == 401, "a disabled account can't log in"
    assert staff("PUT", f"/api/users/{uid}/status", admin_token, {"status": "active"})[0] == 200

    # revoke-sessions by an admin; change of password ends the others but not the current one.
    t1 = login("a", "worker")[1]["data"]["access_token"]
    t2 = login("a", "worker")[1]["data"]["access_token"]
    assert staff("POST", f"/api/users/{uid}/revoke-sessions", admin_token)[1]["data"]["revoked"] == 2
    assert code_of(staff("GET", "/api/orders/list", t1)[1]) == "SESSION_REVOKED"
    t1 = login("a", "worker")[1]["data"]["access_token"]
    t2 = login("a", "worker")[1]["data"]["access_token"]
    status, body = staff("POST", "/api/users/update-password", t1, {"current_password": "wrong", "new_password": "Another-long-pw-9"})
    assert status == 400 and code_of(body) is None, "wrong current password is not a 401 (it would log the console out)"
    status, body = staff("POST", "/api/users/update-password", t1, {"current_password": PASSWORD, "new_password": "short"})
    assert (status, code_of(body), body["data"]["reasons"]) == (400, "PASSWORD_TOO_WEAK", ["too_short"])
    assert staff("POST", "/api/users/update-password", t1, {"current_password": PASSWORD, "new_password": "Another-long-pw-9"})[0] == 200
    assert staff("GET", "/api/orders/list", t1)[0] == 200, "the session that changed the password stays"
    assert code_of(staff("GET", "/api/orders/list", t2)[1]) == "SESSION_REVOKED", "the others end"

    # Password reset ends every session.
    call("POST", "/api/users/forgot-password", CONSOLE, {"tenant_slug": "a", "username": user["username"]})
    code = last_code(r"code is:\s*(\S+)")
    assert call("POST", "/api/users/reset-password", CONSOLE, {"tenant_slug": "a", "username": user["username"], "reset_code": code, "new_password": PASSWORD})[0] == 200
    assert code_of(staff("GET", "/api/orders/list", t1)[1]) == "SESSION_REVOKED"

    # Deleting the user ends sessions and the account can't act.
    t3 = login("a", "worker")[1]["data"]["access_token"]
    assert staff("DELETE", f"/api/users/{uid}", admin_token)[0] == 200
    assert code_of(staff("GET", "/api/orders/list", t3)[1]) == "SESSION_REVOKED"
    print("PASS revocation (role, disable, revoke-sessions, password change keeps current, reset, delete)")


def check_tenant_suspension():
    _, token = session_for("b", "susp", "MANAGER")
    assert staff("GET", "/api/orders/list", token)[0] == 200
    tenant = TenantDAO.get("b", consistent=True)
    tenant.status = TenantStatus.SUSPENDED
    TenantDAO.save(tenant)
    status, body = staff("GET", "/api/orders/list", token)
    assert (status, code_of(body)) == (401, "TENANT_SUSPENDED"), body
    assert login("b", "susp")[0] == 401
    unknown = call("GET", "/api/tenants/public/not-a-workspace")
    suspended = call("GET", "/api/tenants/public/b")
    assert unknown == suspended and unknown[0] == 404, (unknown, suspended)
    tenant = TenantDAO.get("b", consistent=True)
    tenant.status = TenantStatus.ACTIVE
    TenantDAO.save(tenant)
    assert staff("GET", "/api/orders/list", token)[0] == 200, "reactivation applies at once"
    print("PASS tenant suspension (immediate, TENANT_SUSPENDED, public slug 404 identical to unknown)")


def check_lockout_and_limits():
    cfg = config["STAFF_AUTH"]
    user = make_user("a", "locky", "MANAGER")
    admin, admin_token = session_for("a", "unlocker", "ADMIN")
    uid = user["user_id"]

    for _ in range(cfg["LOGIN_MAX_FAILURES"] - 1):
        assert login("a", "locky", "wrong-password")[0] == 401
    assert UserDAO and stored_user(uid)["failed_login_count"] == cfg["LOGIN_MAX_FAILURES"] - 1
    assert login("a", "locky", "wrong-password")[0] == 401
    assert stored_user(uid).get("locked_until"), "locked after the 5th failure"
    ok = login("a", "locky")
    bad = login("a", "locky", "wrong-password")
    assert ok == bad and ok[0] == 401, "a locked account answers the generic error even with the right password"
    assert staff("GET", f"/api/users/id/{uid}", admin_token)[1]["data"]["locked"] is True

    assert staff("POST", f"/api/users/{uid}/unlock", admin_token)[0] == 200
    status, body = login("a", "locky")
    assert status == 200 and body["data"]["access_token"]
    item = stored_user(uid)
    assert item["failed_login_count"] == 0 and not item.get("locked_until") and item["last_login_at"], item

    # A success resets the counter; unknown usernames never lock anything.
    login("a", "locky", "wrong-password")
    assert login("a", "locky")[0] == 200 and stored_user(uid)["failed_login_count"] == 0
    for _ in range(cfg["LOGIN_MAX_FAILURES"] + 2):
        assert login("a", "no-such-user", "x")[0] == 401

    # Per-IP limit: 429 with Retry-After, across tenants.
    cfg_ip = cfg["IP_LIMIT"]
    limited = None
    for i in range(2 * cfg_ip + 4):  # twice over: the fixed window may roll once mid-loop
        status, body = login("a" if i % 2 else "b", "nobody", "x", ip="203.0.113.9")
        if status == 429:
            limited = body
            break
    assert limited and limited["error_code"] == "RATE_LIMITED" and limited["retry_after"] > 0, limited
    _, _, headers = asyncio.run(_open("POST", "/api/users/login", CONSOLE, {"tenant_slug": "a", "username": "x", "password": "x"}, ip="203.0.113.9"))
    assert int(headers["Retry-After"]) > 0

    # Forgot / reset limited per workspace + username (unknown usernames count too).
    cfg["RESET_LIMIT"] = 2
    try:
        codes = [call("POST", "/api/users/forgot-password", CONSOLE, {"tenant_slug": "a", "username": "limit-user"})[0]
                 for _ in range(4)]
    finally:
        cfg["RESET_LIMIT"] = 100
    assert codes == [200, 200, 429, 429], codes
    print("PASS lockout and limits (5 failures lock, generic error, unlock, unknown user, per-IP 429, per-email)")


def stored_user(user_id, tenant="a"):
    from src.services import dynamodb_service as ds
    return ds.get_dynamodb().Table("nh_test_Users").get_item(Key={"tenant_id": tenant, "user_id": user_id}).get("Item")


def check_otp():
    cfg = config["STAFF_AUTH"]
    user = make_user("a", "otpper", "MANAGER", mfa="email")
    status, body = login("a", "otpper")
    challenge = body["data"]["challenge_token"]
    assert status == 200 and body["data"]["mfa_required"] and "access_token" not in body["data"]
    # A challenge token is not a bearer token.
    assert code_of(staff("GET", "/api/orders/list", challenge)[1]) == "SESSION_EXPIRED"

    sent = len(FakeEmail.sent)
    for _ in range(cfg["OTP_MAX_RESENDS"]):
        assert call("POST", "/api/users/resend-otp", CONSOLE, {"challenge_token": challenge})[0] == 200
    assert len(FakeEmail.sent) == sent + cfg["OTP_MAX_RESENDS"]
    status, body = call("POST", "/api/users/resend-otp", CONSOLE, {"challenge_token": challenge})
    assert (status, code_of(body)) == (429, "RATE_LIMITED"), body

    # Wrong guesses are capped; after the cap even the right code fails and the challenge is dead.
    status, body = login("a", "otpper")
    challenge = body["data"]["challenge_token"]
    right = last_code(r"\b(\d{6})\b")
    wrong = "000000" if right != "000000" else "111111"
    for _ in range(cfg["OTP_MAX_ATTEMPTS"]):
        assert call("POST", "/api/users/verify-otp", CONSOLE, {"challenge_token": challenge, "otp": wrong})[0] == 400
    status, body = call("POST", "/api/users/verify-otp", CONSOLE, {"challenge_token": challenge, "otp": right})
    assert status == 401, body
    assert call("POST", "/api/users/verify-otp", CONSOLE, {"challenge_token": challenge, "otp": right})[0] == 401

    # SUPER_ADMIN always needs the code, even with MFA set to none.
    make_user("a", "nahoana-ops", "SUPER_ADMIN", mfa="none")
    status, body = login("a", "nahoana-ops")
    assert status == 200 and body["data"]["mfa_required"] and body["data"]["mfa_type"] == "email", body
    print("PASS otp (challenge is not a bearer token, resend cap, attempt cap, SUPER_ADMIN always)")


def check_roles():
    boss, boss_t = session_for("a", "role-admin", "ADMIN")
    mgr, mgr_t = session_for("a", "role-manager", "MANAGER")
    view, view_t = session_for("a", "role-viewer", "VIEWER")

    # The route -> minimum role table.
    assert staff("GET", "/api/orders/list", view_t)[0] == 200
    status, body = staff("POST", "/api/clients/create", view_t, client_payload("V", "v@x.test", "5065550102"))
    assert (status, code_of(body)) == (403, "ROLE_FORBIDDEN"), body
    assert staff("POST", "/api/clients/create", mgr_t, client_payload("M", "m@x.test", "5065550103"))[0] in (200, 201)
    assert code_of(staff("GET", "/api/users/list", mgr_t)[1]) == "ROLE_FORBIDDEN"
    assert staff("GET", "/api/users/list", boss_t)[0] == 200
    assert code_of(staff("POST", "/api/invoices/some_id/reconcile-status", boss_t)[1]) == "ROLE_FORBIDDEN", "SUPER_ADMIN only"
    assert code_of(staff("GET", "/api/pay-link/some_invoice", boss_t)[1]) == "ROLE_FORBIDDEN", "storefront route, never for staff"
    assert code_of(staff("GET", "/api/stats/revenue", view_t)[1]) == "ROLE_FORBIDDEN"
    assert staff("GET", "/api/stats/dashboard", view_t)[0] == 200

    # Dashboard: money withheld from a VIEWER.
    data = staff("GET", "/api/stats/dashboard", view_t)[1]["data"]
    assert not {"total_revenue", "revenue_recognition", "top_items", "revenue_by_period", "total_clients"} & set(data), data
    assert "total_revenue" in staff("GET", "/api/stats/dashboard?period=monthly", mgr_t)[1]["data"]

    # VIEWER: advance an order along its chain, never cancel, nothing else.
    with tenant_scope(TenantDAO.get("a")):
        order = Order(client_id="c1", status=OrderStatus.PAYMENT_RECEIVED, delivery_address=None, delivery_method="Pickup",
                      orderItems=[OrderItem(item_id="items_x", quantity=1, price="10.00", is_taxable=False)])
        OrderDAO.save(order)
    oid = order.order_id
    status, body = staff("PATCH", f"/api/orders/status/{oid}", view_t, {"status": OrderStatus.CANCELED})
    assert (status, code_of(body)) == (403, "ROLE_FORBIDDEN"), body
    status, body = staff("PATCH", f"/api/orders/status/{oid}", view_t, {"status": OrderStatus.DELIVERED})
    assert (status, code_of(body)) == (403, "ROLE_FORBIDDEN"), "not the next status"
    assert staff("PATCH", f"/api/orders/status/{oid}", view_t, {"status": OrderStatus.IN_PREPARATION})[0] == 200
    assert staff("PATCH", f"/api/orders/status/{oid}", mgr_t, {"status": OrderStatus.CANCELED})[0] == 400, "manager: normal rules (In Preparation can't cancel)"
    assert code_of(staff("PUT", f"/api/orders/{oid}/override-items", view_t, {})[1]) == "ROLE_FORBIDDEN"

    # Feature gates: a tenant with a feature off can't write through it, whoever calls.
    tenant = TenantDAO.get("a", consistent=True)
    assert tenant.settings.features.store_credit is False
    status, body = staff("POST", "/api/clients/some_client/credit", mgr_t, {"amount": 5})
    assert (status, code_of(body)) == (403, "FEATURE_DISABLED"), body
    assert call("POST", "/api/clients/some_client/credit", KEYS["a"], {"amount": 5})[1]["error_code"] == "FEATURE_DISABLED"
    # order_self_service_mode caps the scope of a minted order-view link (default pay_only).
    exp = int(time.time()) + 3600
    for mode, asked, got in (("pay_only", "full", "pay"), ("pay_only", "read", "read"), ("staff_only", "pay", "read"),
                             ("full_self_service", "full", "full")):
        with tenant_scope(TenantDAO.get("a")):
            tenant = TenantDAO.get_fresh("a")
            tenant.settings.features.order_self_service_mode = mode
            TenantDAO.save(tenant)
        status, body = staff("GET", f"/api/orders/{oid}/link-token?exp={exp}&scope={asked}", mgr_t)
        assert status == 200 and body["data"]["scope"] == got, (mode, asked, body)
    with tenant_scope(TenantDAO.get("a")):
        tenant = TenantDAO.get_fresh("a")
        tenant.settings.features.order_self_service_mode = "pay_only"
        TenantDAO.save(tenant)
    print("PASS roles (route table, VIEWER exceptions, dashboard withheld, feature gate, storefront routes closed)")


def check_guards():
    boss, boss_t = session_for("a", "guard-admin", "ADMIN")
    other_admin = make_user("a", "guard-admin2", "ADMIN")
    mgr = make_user("a", "guard-manager", "MANAGER")
    ops = make_user("a", "guard-ops", "SUPER_ADMIN")

    # No granting above one's own role; no acting on someone ranked above.
    status, body = staff("POST", "/api/users/create", boss_t, {"username": "upgrader", "email": "up@a.example.test", "role": "SUPER_ADMIN"})
    assert (status, code_of(body)) == (403, "ROLE_FORBIDDEN"), body
    assert code_of(staff("PUT", f"/api/users/{mgr['user_id']}/role", boss_t, {"role": "SUPER_ADMIN"})[1]) == "ROLE_FORBIDDEN"
    for method, path, payload in (
        ("PUT", f"/api/users/{ops['user_id']}/status", {"status": "suspended"}),
        ("PUT", f"/api/users/{ops['user_id']}/role", {"role": "VIEWER"}),
        ("PUT", f"/api/users/update/{ops['user_id']}", {"phone": "1"}),
        ("DELETE", f"/api/users/{ops['user_id']}", None),
        ("POST", f"/api/users/{ops['user_id']}/unlock", None),
        ("POST", f"/api/users/{ops['user_id']}/revoke-sessions", None),
        ("PUT", f"/api/users/{ops['user_id']}/grant-admin", None),
    ):
        assert code_of(staff(method, path, boss_t, payload)[1]) == "ROLE_FORBIDDEN", (method, path)

    # Bulk: the same rules, per entry.
    status, body = staff("POST", "/api/users/bulk-create", boss_t, [
        {"username": "bulk-ok", "email": "bulk-ok@a.example.test", "role": "MANAGER"},
        {"username": "bulk-up", "email": "bulk-up@a.example.test", "role": "SUPER_ADMIN"}])
    assert [u["username"] for u in body["data"]["created"]] == ["bulk-ok"]
    assert body["data"]["errors"][0]["error_code"] == "ROLE_FORBIDDEN"
    status, body = staff("PUT", "/api/users/bulk-update", boss_t, [
        {"user_id": mgr["user_id"], "role": "VIEWER"}, {"user_id": ops["user_id"], "role": "VIEWER"}])
    assert len(body["data"]["updated"]) == 1 and body["data"]["errors"][0]["error_code"] == "ROLE_FORBIDDEN"

    # No changing one's own role or status; own profile is fine.
    me = boss["user_id"]
    assert code_of(staff("PUT", f"/api/users/{me}/role", boss_t, {"role": "VIEWER"})[1]) == "ROLE_FORBIDDEN"
    assert code_of(staff("PUT", f"/api/users/{me}/status", boss_t, {"status": "suspended"})[1]) == "ROLE_FORBIDDEN"
    assert code_of(staff("DELETE", f"/api/users/{me}", boss_t)[1]) == "ROLE_FORBIDDEN"
    assert staff("PUT", f"/api/users/update/{me}", boss_t, {"phone": "5065550199"})[0] == 200

    # A tenant always keeps one active ADMIN (also for a script's tenant key, which has no rank).
    admins = [u for u in call("GET", "/api/users/list?limit=100", KEYS["a"])[1]["data"]
              if u["role"] == "ADMIN" and u["status"] == "active"]
    for admin in admins[:-1]:
        assert call("PUT", f"/api/users/{admin['user_id']}/status", KEYS["a"], {"status": "suspended"})[0] == 200
    last = admins[-1]
    for method, path, payload in (("PUT", f"/api/users/{last['user_id']}/status", {"status": "suspended"}),
                                  ("PUT", f"/api/users/{last['user_id']}/role", {"role": "VIEWER"}),
                                  ("DELETE", f"/api/users/{last['user_id']}", None)):
        status, body = call(method, path, KEYS["a"], payload)
        assert (status, code_of(body)) == (409, "LAST_ADMIN"), (path, body)
    for admin in admins[:-1]:
        call("PUT", f"/api/users/{admin['user_id']}/status", KEYS["a"], {"status": "active"})

    # Below ADMIN: only your own account.
    mgr_token = login("a", "guard-manager")[1]["data"]["access_token"]
    assert staff("GET", f"/api/users/id/{mgr['user_id']}", mgr_token)[0] == 200
    assert code_of(staff("GET", f"/api/users/id/{other_admin['user_id']}", mgr_token)[1]) == "ROLE_FORBIDDEN"
    assert staff("PUT", f"/api/users/update/{mgr['user_id']}", mgr_token, {"phone": "5065550188"})[0] == 200
    assert code_of(staff("PUT", f"/api/users/update/{other_admin['user_id']}", mgr_token, {"phone": "1"})[1]) == "ROLE_FORBIDDEN"
    print("PASS guards (rank, SUPER_ADMIN protected, bulk per entry, self, last admin, own account only)")


def check_tenants_endpoints():
    _, token = session_for("a", "tenant-info", "VIEWER")
    status, body = staff("GET", "/api/tenants/current", token)
    data = body["data"]
    assert status == 200 and data["tenant_id"] == "a" and data["slug"] == "a" and data["config_version"] >= 1
    assert "features" in data and "branding" in data and "locale" in data
    assert data["public_mode"] == "generic" and data["branding_customized"] is False, data
    assert "email" not in str(data.get("payments", "")) and "sender" not in data
    assert call("GET", "/api/tenants/current", KEYS["a"])[1]["data"]["tenant_id"] == "a", "a tenant admin key can read it too"
    status, body = staff("GET", "/api/tenants/current/settings", token)
    assert status == 200 and body["data"]["config_version"] and set(body["data"]["settings"]["email"]) <= {"sender", "sender_verified"} and "tax" in body["data"]["settings"], body
    assert "payments" in body["data"]["settings"] and "api_key" not in str(body)
    body = call("GET", "/api/tenants/current/settings", KEYS["a"])[1]
    assert {"email", "urls", "limits", "tax"} <= set(body["data"]["settings"]), "the tenant admin key reads every section"
    adm = staff("GET", "/api/tenants/current/settings", session_for("a", "tenant-info-adm", "ADMIN")[1])[1]
    assert {"email", "urls"} <= set(adm["data"]["settings"]), "an ADMIN session reads the admin sections"
    status, body = call("GET", "/api/tenants/public/a")
    assert status == 200 and set(body["data"]) == {"tenant_id", "slug", "name", "config_version", "branding", "public_mode", "locale"}, body
    assert body["data"]["branding"] is None and body["data"]["public_mode"] == "generic", "a generic tenant shows no branding before sign-in"
    # Every tenant response carries the tenant's config_version; it moves when settings change.
    _, _, headers = asyncio.run(_open("GET", "/api/orders/list", CONSOLE, token=token))
    version = int(headers["X-Tenant-Config-Version"])
    assert version == data["config_version"]
    with tenant_scope(TenantDAO.get_fresh("a")):
        tenant = TenantDAO.get_fresh("a")
        TenantDAO.save(tenant)
    _, _, headers = asyncio.run(_open("GET", "/api/orders/list", CONSOLE, token=token))
    assert int(headers["X-Tenant-Config-Version"]) == version + 1
    ecom, _ = TenantApiKeyDAO.issue("a", "ecom", label="t")
    assert call("GET", "/api/tenants/current", ecom)[0] == 403, "the storefront key never reaches /api/tenants/"
    print("PASS tenants endpoints (current, public subset, ecom key refused)")


def check_username_reset():
    """Reset keyed by workspace + username; username rule; rules route; same-as-current; override routes."""
    from src.dao.tenant.user_dao import UserDAO

    def get_user(uid):
        with tenant_scope(TenantDAO.get("a")):
            return UserDAO.get({"user_id": uid})

    def save_user(u):
        with tenant_scope(TenantDAO.get("a")):
            UserDAO.save(u)

    # Username rule: 3-64 of letters, digits, . _ -
    boss = session_for("a", "resetboss", "ADMIN")[1]
    for bad in ("ab", "has space", "a@b.com", "x" * 65, "naïve-user"):
        status, body = staff("POST", "/api/users/create", boss, {"username": bad, "email": "bad@a.example.test"})
        assert status == 400 and "username must be" in body["message"], (bad, body)
    assert staff("POST", "/api/users/create", boss, {"username": "Ok.name_1-x", "email": "okname@a.example.test"})[0] == 201
    assert "username=Ok.name_1-x" in FakeEmail.sent[-1]["text"] and "/t/a/auth/reset-password?" in FakeEmail.sent[-1]["text"]

    # Password-rules route: console key only, before login.
    status, body = call("GET", "/api/users/password-rules")
    assert status == 200 and body["data"]["min_length"] == 12 and "same_as_current" in body["data"]["reasons"], body
    assert call("GET", "/api/users/password-rules", KEYS["a"])[0] == 403, "tenant key refused"

    # Same as current password is refused on update-password.
    user, tok = session_for("a", "samepw")
    status, body = staff("POST", "/api/users/update-password", tok, {"current_password": PASSWORD, "new_password": PASSWORD})
    assert (status, code_of(body), body["data"]["reasons"]) == (400, "PASSWORD_TOO_WEAK", ["same_as_current"])

    # Forgot by username: code to the account's email; same answer for unknown / other workspace.
    sent = len(FakeEmail.sent)
    known = call("POST", "/api/users/forgot-password", CONSOLE, {"tenant_slug": "a", "username": "SamePW"})
    assert len(FakeEmail.sent) == sent + 1 and FakeEmail.sent[-1]["to"] == user["email"]
    for body in ({"tenant_slug": "a", "username": "nobody-here"}, {"tenant_slug": "zz", "username": "samepw"},
                 {"tenant_slug": "b", "username": "samepw"}):
        assert call("POST", "/api/users/forgot-password", CONSOLE, body) == known
    assert len(FakeEmail.sent) == sent + 1, "nothing sent for unknown username / workspace"
    assert call("POST", "/api/users/forgot-password", CONSOLE, {"tenant_slug": "a", "email": user["email"]})[0] == 400, "email no longer accepted"

    # Code lifetime 30 minutes; a new request replaces the code.
    first = last_code(r"code is:\s*(\S+)")
    stored = get_user(user["user_id"])
    left = (stored.reset_code_expiry - datetime.now()).total_seconds()
    assert 29 * 60 < left <= 30 * 60, left
    call("POST", "/api/users/forgot-password", CONSOLE, {"tenant_slug": "a", "username": "samepw"})
    second = last_code(r"code is:\s*(\S+)")
    bad = {"tenant_slug": "a", "username": "samepw", "new_password": "Brand-new-long-1"}
    assert call("POST", "/api/users/reset-password", CONSOLE, {**bad, "reset_code": first})[0] == 400, "old code replaced"

    # A locked account may reset; the reset clears the lock and ends sessions.
    for _ in range(AuthLogic._cfg()["LOGIN_MAX_FAILURES"]):
        login("a", "samepw", "wrong-password")
    assert login("a", "samepw")[0] == 401
    status, _ = call("POST", "/api/users/reset-password", CONSOLE, {**bad, "reset_code": second})
    assert status == 200
    assert login("a", "samepw", "Brand-new-long-1")[0] == 200, "lockout cleared by the reset"
    assert call("POST", "/api/users/reset-password", CONSOLE, {**bad, "reset_code": second})[0] == 400, "single use"

    # Five wrong codes kill the live code.
    call("POST", "/api/users/forgot-password", CONSOLE, {"tenant_slug": "a", "username": "samepw"})
    live = last_code(r"code is:\s*(\S+)")
    for _ in range(5):
        assert call("POST", "/api/users/reset-password", CONSOLE, {**bad, "reset_code": "wrong"})[0] == 400
    assert call("POST", "/api/users/reset-password", CONSOLE, {**bad, "reset_code": live})[0] == 400, "code died"

    # Disabled and deleted accounts get nothing and can never be re-enabled by a reset.
    other, _tok = session_for("a", "disabled-one")
    assert staff("PUT", f"/api/users/{other['user_id']}/status", boss, {"status": "inactive"})[0] == 200
    sent = len(FakeEmail.sent)
    call("POST", "/api/users/forgot-password", CONSOLE, {"tenant_slug": "a", "username": "disabled-one"})
    assert len(FakeEmail.sent) == sent
    victim = get_user(other["user_id"])
    victim.set_reset_code("planted-code")
    save_user(victim)
    status, _ = call("POST", "/api/users/reset-password", CONSOLE, {"tenant_slug": "a", "username": "disabled-one",
                                                                  "reset_code": "planted-code", "new_password": "Brand-new-long-1"})
    assert status == 400 and get_user(other["user_id"]).status != "active"

    # Same username in two workspaces stays separate.
    make_user("b", "samepw")
    assert call("POST", "/api/users/forgot-password", CONSOLE, {"tenant_slug": "b", "username": "samepw"})[0] == 200
    assert FakeEmail.sent[-1]["to"] == "samepw@b.example.test"

    # override-items / override-address need ADMIN for staff.
    mgr = session_for("a", "overridemgr", "MANAGER")[1]
    for route in ("override-items", "override-address", "override-status"):
        meth = "PATCH" if route == "override-status" else "PUT"
        assert code_of(staff(meth, f"/api/orders/nope/{route}", mgr, {})[1]) == "ROLE_FORBIDDEN", route
        assert staff(meth, f"/api/orders/nope/{route}", boss, {})[0] != 403, route
    print("PASS username reset (rule, rules route, same-as-current, forgot/reset by username, lock, disabled, override roles)")


def check_sort_order_gate():
    """features.sort_order off: reorder is refused, round-tripped sort_order is ignored, nothing is lost."""
    def set_sort(flag):
        with tenant_scope(TenantDAO.get("a")):
            tenant = TenantDAO.get_fresh("a")
            tenant.settings.features.sort_order = flag
            TenantDAO.save(tenant)

    A = KEYS["a"]
    set_sort(True)
    status, body = call("POST", "/api/categories/create", A, {"name": "Sorted", "description": "x", "status": "active", "sort_order": 7})
    assert status in (200, 201) and str(body["data"]["sort_order"]) == "7", body
    cid = body["data"]["category_id"]
    status, body = call("POST", "/api/items/create", A, {
        "name": "SortItem", "description": "x", "price": 5, "category_id": cid, "status": "active", "sort_order": 3,
        "options": [{"name": "Small", "price": 5, "status": "active", "sort_order": 4}]})
    assert status == 201, body
    iid = body["data"]["item_id"]

    set_sort(False)
    assert call("PUT", "/api/categories/bulk-update", A, [{"category_id": cid, "sort_order": 1}])[1].get("error_code") == "FEATURE_DISABLED"
    assert call("PUT", "/api/items/bulk-update", A, [{"item_id": iid, "sort_order": 1}])[1].get("error_code") == "FEATURE_DISABLED"
    # Ordinary edits are not blocked: an edit form that resubmits what it read keeps working.
    status, body = call("PUT", f"/api/categories/update/{cid}", A, {"name": "Sorted 2", "sort_order": 7})
    assert status == 200 and str(body["data"]["sort_order"]) == "7" and body["data"]["name"] == "Sorted 2", body
    item = call("GET", f"/api/items/id/{iid}", A)[1]["data"]
    status, body = call("PUT", f"/api/items/update/{iid}", A, {"description": "edited", "sort_order": 3, "options": item["options"]})
    assert status in (200, 201), (status, body)
    after = call("GET", f"/api/items/id/{iid}", A)[1]["data"]
    assert str(after["sort_order"]) == "3" and str(after["options"][0]["sort_order"]) == "4", after
    # A new record created while off ignores a supplied sort_order (append-to-end default).
    status, body = call("POST", "/api/categories/create", A, {"name": "Later", "description": "x", "status": "active", "sort_order": 0})
    assert status in (200, 201) and str(body["data"]["sort_order"]) != "0", body

    set_sort(True)
    assert call("PUT", "/api/categories/bulk-update", A, [{"category_id": cid, "sort_order": 1}])[0] == 200
    print("PASS sort_order gate (bulk reorder refused when off, edits not blocked, new records get the default, back on)")


def check_audit_log():
    """Phase 4B: every event is written by the backend, only SUPER_ADMIN reads, nothing secret, append-only."""
    from datetime import timezone
    from urllib.parse import quote

    from src.dao.tenant.audit_log_dao import AuditLog  # noqa: F401  (imported to prove the module loads)

    def iso(dt):
        return quote(dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))

    def window(**extra):
        now = datetime.now(timezone.utc)
        query = f"from={iso(now - timedelta(hours=1))}&to={iso(now + timedelta(hours=1))}"
        return query + "".join(f"&{k}={quote(str(v))}" for k, v in extra.items())

    def super_session(tenant, name):
        make_user(tenant, name, "SUPER_ADMIN", mfa="none")
        status, body = login(tenant, name)
        assert status == 200 and body["data"]["mfa_required"], body
        status, body = call("POST", "/api/users/verify-otp", CONSOLE,
                            {"challenge_token": body["data"]["challenge_token"], "otp": last_code(r"\b(\d{6})\b")})
        assert status == 200, body
        return body["data"]["access_token"], body["data"]["user"]

    def events(token, **extra):
        out, cursor = [], None
        while True:
            q = window(limit=100, **extra) + (f"&cursor={quote(cursor)}" if cursor else "")
            status, body = staff("GET", f"/api/audit/events?{q}", token)
            assert status == 200, body
            out += body["data"]
            cursor = body["pagination"]["next_cursor"]
            if not cursor:
                return out

    super_t, super_user = super_session("a", "audit-super")
    got = events(super_t, event_type="login_success", actor_user_id=super_user["user_id"])
    assert got and got[0]["platform_staff"] is True and got[0]["actor_role"] == "SUPER_ADMIN", got
    assert events(super_t, event_type="otp_sent", actor_user_id=super_user["user_id"])
    assert events(super_t, event_type="otp_passed", actor_user_id=super_user["user_id"])

    # Refusals: wrong password x5 (then locked), unknown user, a password typed as the username, unknown workspace.
    victim = make_user("a", "audit-victim", "MANAGER")
    for _ in range(auth_cfg()["LOGIN_MAX_FAILURES"]):
        login("a", "audit-victim", "wrong-password-xyz")
    login("a", "ghost-user", "whatever-pw-1")
    login("a", "Correct horse battery!", "whatever-pw-1")
    login("nope-workspace", "ghost-user", "whatever-pw-1")
    wrong = events(super_t, event_type="login_failure", target_id=victim["user_id"])
    assert len(wrong) == auth_cfg()["LOGIN_MAX_FAILURES"] and {e["failure_reason"] for e in wrong} <= {"wrong_password", "locked"}, wrong
    locked = events(super_t, event_type="account_locked", target_id=victim["user_id"])
    assert len(locked) == 1 and locked[0]["outcome"] == "failure"
    unknown = [e for e in events(super_t, event_type="login_failure") if e["failure_reason"] == "unknown_user"]
    assert any(e["attempted_username"] == "ghost-user" for e in unknown)
    typed = [e for e in unknown if e["attempted_username"] and e["attempted_username"].startswith("sha256:")]
    assert typed and not any("Correct horse" in str(e) for e in events(super_t)), "a typed password is never stored"
    # a platform read needs the platform key and a Nahoana operator's token: here tenant "a" plays the operator tenant
    constants.OPERATOR_TENANT_ID = "a"
    assert call("GET", f"/api/platform/audit/events?{window()}", "platform-test-key")[0] == 401, "no operator token"
    status, body = call("GET", f"/api/platform/audit/events?{window()}", "platform-test-key", token=super_t)
    constants.OPERATOR_TENANT_ID = "nahoana"
    assert status == 200 and any(e["attempted_workspace"] == "nope-workspace" and e["failure_reason"] == "unknown_or_unavailable_workspace"
                                 for e in body["data"]), body
    assert call("GET", f"/api/platform/audit/events?{window()}", KEYS["a"])[0] == 403, "a tenant key never reads platform events"

    # Users: role change, delete, unlock, revoke sessions, logout, forgot / reset / change password.
    boss = session_for("a", "audit-boss", "ADMIN")[1]
    target = make_user("a", "audit-target", "VIEWER")
    assert staff("PUT", f"/api/users/{target['user_id']}/role", boss, {"role": "MANAGER"})[0] == 200
    changed = events(super_t, event_type="user_role_changed", target_id=target["user_id"])
    assert changed and changed[0]["changes"] == [{"field": "role", "old": "VIEWER", "new": "MANAGER"}], changed
    assert changed[0]["actor_username"] == "audit-boss"
    assert staff("POST", f"/api/users/{victim['user_id']}/unlock", boss)[0] == 200
    assert events(super_t, event_type="account_unlocked", target_id=victim["user_id"])
    assert staff("POST", f"/api/users/{target['user_id']}/revoke-sessions", boss)[0] == 200
    assert events(super_t, event_type="user_sessions_revoked", target_id=target["user_id"])
    assert staff("DELETE", f"/api/users/{target['user_id']}", boss)[0] == 200
    assert events(super_t, event_type="user_deleted", target_id=target["user_id"])
    assert events(super_t, event_type="user_created", target_id=target["user_id"])
    quitter = session_for("a", "audit-quitter")
    assert staff("POST", "/api/users/logout", quitter[1])[0] == 200
    assert events(super_t, event_type="logout", target_id=quitter[0]["user_id"])
    call("POST", "/api/users/forgot-password", CONSOLE, {"tenant_slug": "a", "username": "audit-quitter"})
    call("POST", "/api/users/forgot-password", CONSOLE, {"tenant_slug": "a", "username": "no-such-person"})
    forgot = events(super_t, event_type="password_forgot_requested")
    assert {e["outcome"] for e in forgot} == {"success", "failure"}
    tok = session_for("a", "audit-changer")
    assert staff("POST", "/api/users/update-password", tok[1], {"current_password": PASSWORD, "new_password": "Another-long-pw-77"})[0] == 200
    assert events(super_t, event_type="password_changed", target_id=tok[0]["user_id"])
    assert events(super_t, event_type="password_reset")

    # Reading is audited; only SUPER_ADMIN reads; windows are capped; nothing edits the log.
    assert events(super_t, event_type="audit_read", actor_user_id=super_user["user_id"])
    for name, role in (("audit-mgr", "MANAGER"), ("audit-adm", "ADMIN")):
        t = session_for("a", name, role)[1]
        assert staff("GET", f"/api/audit/events?{window()}", t)[0] == 403
        assert staff("GET", f"/api/audit/events/export?{window()}", t)[0] == 403
    assert call("GET", f"/api/audit/events?{window()}", KEYS["a"])[0] == 403, "a tenant admin key has no user, so no log"
    # R5: a tenant ADMIN reads account and sign-in events only; MANAGER and the tenant key are refused.
    adm_t = session_for("a", "audit-adm2", "ADMIN")[1]
    mgr_t = session_for("a", "audit-mgr2", "MANAGER")[1]
    status, body = staff("GET", f"/api/audit/user-events?{window()}", adm_t)
    assert status == 200 and body["data"], body
    allowed = {"login_success", "login_failure", "account_locked", "account_unlocked", "logout", "session_revoked", "password_reset",
               "password_changed", "user_created", "user_updated", "user_role_changed", "user_status_changed", "user_mfa_changed",
               "user_sessions_revoked", "user_deleted"}
    assert {e["event_type"] for e in body["data"]} <= allowed and all(e["tenant_id"] == "a" for e in body["data"]), "no money, order or audit events"
    assert staff("GET", f"/api/audit/user-events?{window(event_type='audit_read')}", adm_t)[0] == 400, "outside the user-management set"
    assert staff("GET", f"/api/audit/user-events?{window(event_type='user_created')}", adm_t)[0] == 200
    assert staff("GET", f"/api/audit/user-events?{window()}", mgr_t)[0] == 403
    assert call("GET", f"/api/audit/user-events?{window()}", KEYS["a"])[0] == 403
    now = datetime.now(timezone.utc)
    status, body = staff("GET", f"/api/audit/events?from={iso(now - timedelta(days=31))}&to={iso(now)}", super_t)
    assert (status, code_of(body)) == (400, "WINDOW_TOO_LARGE"), body
    assert staff("GET", "/api/audit/events", super_t)[0] == 400
    for method in ("PUT", "DELETE", "POST", "PATCH"):
        # No such route (an unlisted method is refused by the role table, or 405): never a success.
        assert call(method, "/api/audit/events", CONSOLE, {}, token=super_t)[0] in (403, 404, 405), method

    # Newest first, pages follow the cursor, a filtered page is full.
    everything = events(super_t)
    ids = [e["event_id"] for e in everything]
    assert ids == sorted(ids, reverse=True) and len(ids) == len(set(ids))
    paged, cursor = [], None
    while True:
        q = window(limit=2, event_type="login_failure") + (f"&cursor={quote(cursor)}" if cursor else "")
        body = staff("GET", f"/api/audit/events?{q}", super_t)[1]
        assert len(body["data"]) == 2 or not body["pagination"]["next_cursor"]
        paged += body["data"]
        cursor = body["pagination"]["next_cursor"]
        if not cursor:
            break
    assert [e["event_id"] for e in paged] == [e["event_id"] for e in everything if e["event_type"] == "login_failure"]

    # Export: CSV, audited, spreadsheet formulas neutralised.
    headers = asyncio.run(_open("GET", f"/api/audit/events/export?{window(event_type='user_created')}", CONSOLE, token=super_t))
    assert headers[0] == 200 and "text/csv" in headers[2]["Content-Type"] and "attachment" in headers[2]["Content-Disposition"]
    assert AuditView.csv_safe("=1+1") == "'=1+1" and AuditView.csv_safe("ok") == "ok" and AuditView.csv_safe(None) == ""
    assert events(super_t, event_type="audit_export")

    # Nothing secret anywhere in the log.
    dump = str(everything)
    assert PASSWORD not in dump and "Another-long-pw-77" not in dump and "wrong-password-xyz" not in dump and "whatever-pw-1" not in dump
    assert not re.search(r"otp_secret|reset_code|password_hash", dump)

    # Another tenant's SUPER_ADMIN sees none of tenant a's events.
    other_t, _ = super_session("b", "audit-super-b")
    mine = events(other_t)
    assert mine and all(e["tenant_id"] == "b" for e in mine) and not any(e["actor_username"] == "audit-boss" for e in mine)
    print("PASS audit log (auth, passwords, users, refusals, platform log, SUPER_ADMIN only, 30-day cap, append-only, paging, export, no secrets, tenant isolation)")


def check_versioned_urls():
    """/api/v1/... and the unversioned /api/... legacy alias are the same route as far as access goes."""
    _, viewer = session_for("a", "v1viewer", "VIEWER")
    for base in ("/api/v1", "/api"):
        assert staff("GET", f"{base}/categories/list", viewer)[0] == 200, base
        status, body = staff("POST", f"{base}/categories/create", viewer, {"name": "x"})
        assert (status, code_of(body)) == (403, "ROLE_FORBIDDEN"), (base, status, body)
        # a tenant admin key is unrestricted inside its tenant; the console key alone is not enough
        assert call("GET", f"{base}/categories/list", KEYS["a"])[0] == 200, base
        assert call("GET", f"{base}/categories/list", CONSOLE)[0] == 401, base
        # the platform prefix is recognised behind the version too: a tenant key never reaches it
        assert call("GET", f"{base}/platform/audit/events", KEYS["a"])[0] == 403, base
    ecom, _ = TenantApiKeyDAO.issue("a", "ecom", label="versioned")
    for base in ("/api/v1", "/api"):
        assert call("GET", f"{base}/categories/list", ecom)[0] == 200, base           # on the storefront list
        assert call("GET", f"{base}/users/list", ecom)[0] == 403, base                # never for the storefront
    print("PASS versioned URLs (/api/v1 and the legacy alias share the same role, tenant-key, storefront and platform rules)")


def check_declared_routes_wired():
    """check_api_key() uses the role and storefront access a route declares, under either URL form."""
    _, viewer = session_for("a", "wireviewer", "VIEWER")
    _, manager = session_for("a", "wiremanager", "MANAGER")
    ecom, _ = TenantApiKeyDAO.issue("a", "ecom", label="wired")
    for base in ("/api/v1/wiredtest", "/api/wiredtest"):
        # staff: the declared minimum role decides, though the route is in no table
        status, body = staff("GET", f"{base}/manage", viewer)
        assert (status, code_of(body)) == (403, "ROLE_FORBIDDEN"), (base, status, body)
        assert staff("GET", f"{base}/manage", manager)[0] == 200, base
        assert staff("GET", f"{base}/shop", viewer)[0] == 200, base
        # tenant admin key: unrestricted in its tenant
        assert call("GET", f"{base}/manage", KEYS["a"])[0] == 200, base
        # storefront key: only what is declared ecom=True
        assert call("GET", f"{base}/shop", ecom)[0] == 200, base
        assert call("GET", f"{base}/manage", ecom)[0] == 403, base
        assert call("GET", f"{base}/staff-only", ecom)[0] == 403, base
        # the console key alone still reaches nothing but the public auth routes
        assert call("GET", f"{base}/shop", CONSOLE)[0] == 401, base

    # a tenant can still remove a declared storefront route (ecom_deny applies on top of the platform default)
    with tenant_scope(TenantDAO.get("a")):
        tenant = TenantDAO.get_fresh("a")
        tenant.settings.api_access = type(tenant.settings.api_access).from_dict({"ecom_deny": [{"method": "GET", "rule": "/api/wiredtest/shop"}]})
        TenantDAO.save(tenant)
    assert call("GET", "/api/wiredtest/shop", ecom)[0] == 403, "tenant ecom_deny removes a declared route"
    with tenant_scope(TenantDAO.get("a")):
        tenant = TenantDAO.get_fresh("a")
        tenant.settings.api_access = type(tenant.settings.api_access).from_dict({})
        TenantDAO.save(tenant)
    assert call("GET", "/api/wiredtest/shop", ecom)[0] == 200
    print("PASS check_api_key() reads declared roles and storefront access (both URL forms, tenant ecom_deny still applies)")


def check_api_versions_endpoint():
    """GET /api/versions: any valid key, never the platform key, no key means 401; a current version adds no headers."""
    for key in (KEYS["a"], TenantApiKeyDAO.issue("a", "ecom", label="versions")[0], CONSOLE):
        status, body = call("GET", "/api/versions", key)
        assert status == 200 and body["data"]["default_version"] == "v1", (key, status, body)
        assert body["data"]["versions"][0]["version"] == "v1" and body["data"]["legacy_alias"]["enabled"] is True
    assert call("GET", "/api/versions", "platform-test-key")[0] == 403
    assert call("GET", "/api/versions", "wrong-key")[0] == 401
    _, _, headers = asyncio.run(_open("GET", "/api/v1/categories/list", KEYS["a"]))
    assert not {"Deprecation", "Sunset", "Link"} & set(headers.keys()), "the manifest's v1 is current: no lifecycle headers"
    print("PASS GET /api/versions (tenant, storefront and console keys; not platform; 401 without a key); current version adds no headers")


def auth_cfg():
    return config["STAFF_AUTH"]


if __name__ == "__main__":
    setup()
    check_tokens()
    check_refresh_and_logout()
    check_revocation()
    check_tenant_suspension()
    check_lockout_and_limits()
    check_otp()
    check_roles()
    check_guards()
    check_tenants_endpoints()
    check_username_reset()
    check_sort_order_gate()
    check_audit_log()
    check_versioned_urls()
    check_declared_routes_wired()
    check_api_versions_endpoint()
    print("\nAll staff auth checks passed.")
