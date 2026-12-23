"""
User routes (Phase 4 steps 4.1-4.5,
docs/multi-tenancy/PHASE_04_STAFF_AUTH_SHARED_CONSOLE.md), driven with a tenant
admin key (script credential) and the console key for the public auth routes.
Sessions, roles and rank guards are in tests/test_staff_auth.py.

Offline, on moto (requirements-dev.txt). Run directly:

    python3 tests/test_user_routes.py

Covers: a payload can't set a field the route doesn't own (role through the
status route, a password hash, a one-time code, a user ID); creation can't
replace an existing user; one-time codes are stored hashed and are single use;
forgot-password and reset-password don't reveal whether an email exists; the
login payload (with its password) is never logged; every response carries the
unified {message, data} shape.
"""
import asyncio
import io
import logging
import os
import re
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
    X_API_KEY_CONSOLE="console-test-key",
    STAFF_RESET_LIMIT="100",
    STAFF_FORGOT_MIN_SECONDS="0",
)

from moto import mock_aws  # noqa: E402

mock = mock_aws()
mock.start()

from src.business_logic.tenant.db_setup import DbSetup  # noqa: E402
from quart_app import app  # noqa: E402
from src.dao.tenant.tenant_api_key_dao import TenantApiKeyDAO  # noqa: E402
from src.dao.tenant.tenant_dao import TenantDAO  # noqa: E402
from src.dao.tenant.tenant_slug_dao import TenantSlugDAO  # noqa: E402
from src.services import staff_email  # noqa: E402
from src.models.tenant.tenant import Tenant  # noqa: E402
from src.models.tenant.tenant_settings import TenantSettings  # noqa: E402
from src.services import dynamodb_service as ds  # noqa: E402


class FakeEmail:
    """Stands in for SES: records every message so the tests can read the codes."""
    sent = []

    def send_email(self, to_address, subject, body_text, body_html=None, **_):
        FakeEmail.sent.append({"to": to_address, "subject": subject, "text": body_text})


staff_email.EmailService = FakeEmail

KEYS = {}
PASSWORD = "Correct-horse-1"


def run(coro):
    return asyncio.run(coro)


PUBLIC = ("login", "verify-otp", "resend-otp", "forgot-password", "reset-password")
_ip = [0]


async def _call(method, path, tenant="a", json=None):
    client = app.test_client()
    public = path.startswith("/api/users/") and path.rsplit("/", 1)[-1] in PUBLIC
    _ip[0] += 1
    headers = {"X-API-KEY": "console-test-key" if public else KEYS[tenant], "X-Client-IP": f"10.0.{_ip[0] // 250}.{_ip[0] % 250}"}
    if public and isinstance(json, dict) and "challenge_token" not in json:
        json = {"tenant_slug": tenant, **json}
    response = await client.open(path, method=method, headers=headers, json=json)
    body = await response.get_json()
    return response.status_code, body


def call(method, path, tenant="a", json=None):
    status, body = run(_call(method, path, tenant, json))
    assert isinstance(body, dict) and "message" in body, f"{method} {path} -> {status} has no message: {body}"
    return status, body


def stored(user_id, tenant="a"):
    return ds.get_dynamodb().Table("nh_test_Users").get_item(
        Key={"tenant_id": tenant, "user_id": user_id}).get("Item")


def last_mail():
    return FakeEmail.sent[-1]


def code_from_mail(pattern):
    match = re.search(pattern, last_mail()["text"])
    assert match, last_mail()["text"]
    return match.group(1)


def new_user(username, email, tenant="a", **extra):
    status, body = call("POST", "/api/users/create", tenant, {"username": username, "email": email, **extra})
    assert status == 201, (status, body)
    return body["data"]


def activate(user, password=PASSWORD, tenant="a"):
    """Set a password through the emailed set-password link, as a new user does."""
    code = code_from_mail(r"reset_code=([^&\s\"]+)")
    status, body = call("POST", "/api/users/reset-password", tenant,
                        {"username": user["username"], "reset_code": code, "new_password": password})
    assert status == 200, (status, body)


def setup():
    assert not DbSetup.setup_all_tables()["errors"]
    assert not DbSetup.setup_platform_tables()["errors"]
    for tid in ("a", "b"):
        TenantDAO.create(Tenant(tenant_id=tid, name=f"Tenant {tid.upper()}",
                                settings=TenantSettings.from_dict({"store": {
                                    "name": f"Tenant {tid.upper()}", "email": f"hello@{tid}.example.test",
                                    "phone": "+1-506-555-0100",
                                    "address": {"street_name": "1 Test St", "city": "Moncton", "state": "NB",
                                                "postal_code": "E1C 0A1", "country": "Canada",
                                                "latitude": 46.09, "longitude": -64.78}}})))
        KEYS[tid], _ = TenantApiKeyDAO.issue(tid, "admin", label="test")
        assert TenantSlugDAO.claim(tid, tid)


def check_create():
    new_user("anchor", "anchor@example.com", role="ADMIN")  # a tenant must always keep one active admin
    victim = new_user("victim", "victim@example.com", role="MANAGER")
    assert victim["role"] == "MANAGER"

    # The payload can't choose the user ID, the password, a code or the tenant.
    status, body = call("POST", "/api/users/create", "a", {
        "username": "mallory", "email": "mallory@example.com", "role": "VIEWER",
        "user_id": victim["user_id"], "password_hash": "x", "otp": "000000", "otp_secret": "s",
        "reset_code": "known", "tenant_id": "b", "first_name": "Mal", "last_name": "Lory"})
    assert status == 201, (status, body)
    mallory = body["data"]
    assert mallory["user_id"] != victim["user_id"], "user_id must be generated"
    assert stored(victim["user_id"])["username"] == "victim" and stored(victim["user_id"])["role"] == "MANAGER"
    item = stored(mallory["user_id"])
    assert item["tenant_id"] == "a" and item["password_hash"] != "x"
    assert not item.get("otp") and item.get("reset_code") != "known" and not item.get("otp_secret")
    assert (item["firstname"], item["lastname"]) == ("Mal", "Lory"), "first_name/last_name are stored"
    assert stored(mallory["user_id"], "b") is None

    assert new_user("plain", "plain@example.com")["role"] == "VIEWER", "default role"
    for bad in ({"role": "USER"}, {"role": "ROOT"}, {"mfa": "carrier-pigeon"}, {"status": "gone"}):
        status, body = call("POST", "/api/users/create", "a", {"username": "u" + str(abs(hash(str(bad)))),
                                                               "email": f"{abs(hash(str(bad)))}@example.com", **bad})
        assert status == 400, (bad, status, body)
    status, body = call("POST", "/api/users/create", "a", {"username": "victim", "email": "other@example.com"})
    assert (status, body["error_code"]) == (400, "USERNAME_TAKEN"), body
    status, body = call("POST", "/api/users/create", "a", {"username": "other", "email": "victim@example.com"})
    assert (status, body["error_code"]) == (400, "EMAIL_TAKEN"), body
    # Case is ignored: another spelling of the same email or username is the same one.
    assert call("POST", "/api/users/create", "a", {"username": "VICTIM", "email": "x1@example.com"})[1]["error_code"] == "USERNAME_TAKEN"
    assert call("POST", "/api/users/create", "a", {"username": "xx2", "email": "  Victim@Example.com "})[1]["error_code"] == "EMAIL_TAKEN"
    mixed = new_user("MixedCase", "Mixed.Case@Example.com")
    assert mixed["email"] == "mixed.case@example.com" and mixed["username"] == "MixedCase", "email lowercased, username as typed"
    assert call("POST", "/api/users/create", "a", {"username": "no-email"})[0] == 400

    # Same username and email in another tenant: allowed.
    assert new_user("victim", "victim@example.com", "b")["tenant_id"] == "b"
    print("PASS create (allowlist, generated ID, default role, uniqueness, per-tenant)")


def check_reactivation():
    user = new_user("comeback", "comeback@example.com", role="MANAGER")
    activate(user)
    assert call("DELETE", f"/api/users/{user['user_id']}")[0] == 200
    status, body = call("POST", "/api/users/create", "a",
                        {"username": "comeback", "email": "comeback@example.com", "role": "VIEWER"})
    assert status == 200 and body["data"]["user_id"] == user["user_id"], (status, body)
    assert body["data"]["role"] == "VIEWER" and body["data"]["status"] == "active"
    assert call("POST", "/api/users/login", "a", {"username": "comeback", "password": PASSWORD})[0] == 401, \
        "the old password must not survive a reactivation"
    # A different username on reactivation moves the username claim.
    assert call("DELETE", f"/api/users/{user['user_id']}")[0] == 200
    status, body = call("POST", "/api/users/create", "a", {"username": "comeback2", "email": "comeback@example.com"})
    assert status == 200 and body["data"]["username"] == "comeback2", (status, body)
    assert new_user("comeback", "someone-else@example.com")["username"] == "comeback", "old username claim released"
    print("PASS reactivation (same ID, username change moves the claim, old password dead)")


def check_update_routes():
    user = new_user("target", "target@example.com", role="VIEWER")
    uid = user["user_id"]
    for path, payload in (
        (f"/api/users/{uid}/status", {"status": "active", "role": "SUPER_ADMIN"}),
        (f"/api/users/{uid}/role", {"role": "ADMIN", "status": "deleted"}),
        (f"/api/users/{uid}/mfa", {"mfa": "none", "password_hash": "x"}),
        (f"/api/users/update/{uid}", {"email": "target@example.com", "role": "SUPER_ADMIN"}),
        (f"/api/users/update/{uid}", {"password_hash": "x"}),
        (f"/api/users/update/{uid}", {"otp": "1"}),
    ):
        status, body = call("PUT", path, "a", payload)
        assert status == 400, (path, payload, status, body)
    item = stored(uid)
    assert (item["role"], item["status"], item["mfa"]) == ("VIEWER", "active", "email"), item
    assert item["password_hash"] != "x"

    assert call("PUT", f"/api/users/{uid}/role", "a", {"role": "MANAGER"})[0] == 200
    assert call("PUT", f"/api/users/{uid}/role", "a", {"role": "ROOT"})[0] == 400
    assert call("PUT", f"/api/users/{uid}/role", "a", {})[0] == 400
    assert call("PUT", f"/api/users/{uid}/mfa", "a", {})[0] == 400, "was a server error"
    assert call("PUT", f"/api/users/{uid}/mfa", "a", {"mfa": "none"})[0] == 200
    assert call("PUT", f"/api/users/{uid}/status", "a", {"status": "suspended"})[0] == 200
    assert call("PUT", f"/api/users/{uid}/status", "a", {"status": "nope"})[0] == 400
    status, body = call("PUT", f"/api/users/update/{uid}", "a", {"first_name": "Tara", "phone": "5065550123"})
    assert status == 200 and body["data"]["firstname"] == "Tara" and body["data"]["phone"] == "5065550123"
    assert call("PUT", f"/api/users/update/{uid}", "a", {"email": "Victim@example.com"})[1]["error_code"] == "EMAIL_TAKEN"
    assert call("PUT", f"/api/users/update/{uid}", "a", {"first_name": "Tara", "email": "target.new@example.com"})[0] == 200
    assert new_user("late", "target@example.com")["email"] == "target@example.com", "old email claim released"
    assert call("PUT", f"/api/users/update/{uid}", "a", {"email": "target@example.com"})[1]["error_code"] == "EMAIL_TAKEN"
    assert call("PUT", f"/api/users/update/{uid}", "a", {"username": "late"})[0] == 400, "username is not a profile field"
    assert call("PUT", f"/api/users/update/{uid}", "a", {"email": ""})[0] == 400
    assert call("PUT", "/api/users/update/users_missing", "a", {"phone": "1"})[0] == 404
    assert call("PUT", f"/api/users/update/{uid}", "b", {"phone": "1"})[0] == 404, "another tenant's user"

    assert call("PUT", f"/api/users/{uid}/grant-admin")[0] == 200
    status, body = call("PUT", f"/api/users/{uid}/revoke-admin")
    assert status == 200 and body["data"]["role"] == "VIEWER", (status, body)
    assert call("PUT", f"/api/users/{uid}/revoke-admin")[0] == 400
    print("PASS update routes (own field only, validated, email uniqueness, revoke-admin works)")


def check_bulk():
    status, body = call("POST", "/api/users/bulk-create", "a", [
        {"username": "bulk1", "email": "bulk1@example.com", "role": "MANAGER"},
        {"username": "bulk1", "email": "bulk1b@example.com"},          # same username in the request
        {"username": "bulk2", "email": "bulk1@example.com"},           # same email in the request
        {"username": "bulk3", "email": "bulk3@example.com", "role": "ROOT"},
        {"username": "bulk4", "email": "bulk4@example.com", "user_id": "users_fixed"},
    ])
    assert status == 201, (status, body)
    created, errors = body["data"]["created"], body["data"]["errors"]
    assert [u["username"] for u in created] == ["bulk1", "bulk4"], created
    assert len(errors) == 3, errors
    assert created[1]["user_id"] != "users_fixed"

    uid = created[0]["user_id"]
    status, body = call("PUT", "/api/users/bulk-update", "a", [
        {"user_id": uid, "role": "ADMIN", "first_name": "Bea"},
        {"user_id": uid, "password_hash": "x"},
        {"user_id": uid, "role": "ROOT"},
        {"user_id": "users_missing", "role": "VIEWER"},
        {"role": "VIEWER"},
    ])
    assert status == 200 and len(body["data"]["updated"]) == 1 and len(body["data"]["errors"]) == 4, body
    assert stored(uid)["role"] == "ADMIN" and stored(uid)["firstname"] == "Bea"
    assert stored(uid)["password_hash"] != "x"
    print("PASS bulk (allowlist per entry, duplicates inside one request, enums validated)")


def check_password_flows():
    user = new_user("pwuser", "pw@example.com", role="MANAGER", mfa="none")
    activate(user)

    # forgot-password: same answer for a registered and an unknown email, and no user ID.
    sent_before = len(FakeEmail.sent)
    known = call("POST", "/api/users/forgot-password", "a", {"username": "pwuser"})
    assert len(FakeEmail.sent) == sent_before + 1
    unknown = call("POST", "/api/users/forgot-password", "a", {"username": "nobody"})
    assert len(FakeEmail.sent) == sent_before + 1, "nothing sent for an unknown username"
    assert known == unknown and known[0] == 200 and known[1]["data"] is None, (known, unknown)
    assert user["user_id"] not in str(known)
    # The account's email address works in place of the username, with the same answer.
    by_email = call("POST", "/api/users/forgot-password", "a", {"username": "PW@Example.com"})
    assert len(FakeEmail.sent) == sent_before + 2 and FakeEmail.sent[-1]["to"] == "pw@example.com", "email accepted"
    assert by_email == known
    unknown_email = call("POST", "/api/users/forgot-password", "a", {"username": "nobody@example.com"})
    assert len(FakeEmail.sent) == sent_before + 2 and unknown_email == known, "unknown email looks the same"
    sent_before += 1
    assert call("POST", "/api/users/forgot-password", "a", {})[0] == 400
    ghost_workspace = call("POST", "/api/users/forgot-password", "a", {"tenant_slug": "nope", "username": "pwuser"})
    assert ghost_workspace == known and len(FakeEmail.sent) == sent_before + 1, "unknown workspace looks the same"

    # The reset code is stored hashed, works once, and wrong requests all look alike.
    call("POST", "/api/users/forgot-password", "a", {"username": "pwuser"})
    code = code_from_mail(r"code is:\s*(\S+)")
    item = stored(user["user_id"])
    assert item["reset_code"] != code and len(item["reset_code"]) == 64, "reset code stored in plain text"
    wrong = call("POST", "/api/users/reset-password", "a", {"username": "pwuser", "reset_code": "nope", "new_password": "x" * 12})
    ghost = call("POST", "/api/users/reset-password", "a", {"username": "nobody", "reset_code": code, "new_password": "x" * 12})
    other_tenant = call("POST", "/api/users/reset-password", "b", {"username": "pwuser", "reset_code": code, "new_password": "x" * 12})
    assert wrong == ghost == other_tenant and wrong[0] == 400, (wrong, ghost, other_tenant)
    assert call("POST", "/api/users/reset-password", "a",
                {"username": "pwuser", "reset_code": code, "new_password": "New-pass-2-long",
                 "confirm_password": "mismatch"})[0] == 400
    # Password rules: a weak password is refused without spending the code.
    status, body = call("POST", "/api/users/reset-password", "a",
                        {"username": "pwuser", "reset_code": code, "new_password": "short"})
    assert (status, body["error_code"]) == (400, "PASSWORD_TOO_WEAK") and body["data"]["reasons"] == ["too_short"], body
    assert call("POST", "/api/users/reset-password", "a",
                {"username": "pwuser", "reset_code": code, "new_password": "password1234"})[1]["data"]["reasons"] == ["common"]
    assert call("POST", "/api/users/reset-password", "a",
                {"username": "pwuser", "reset_code": code, "new_password": "New-pass-2-long"})[0] == 200
    assert call("POST", "/api/users/reset-password", "a",
                {"username": "pwuser", "reset_code": code, "new_password": "Again-3-long-pw"})[0] == 400, "single use"
    status, body = call("POST", "/api/users/login", "a", {"username": "pwuser", "password": "New-pass-2-long"})
    assert status == 200 and body["data"]["access_token"], (status, body)
    # The console passes the typed value (an email) from the forgot form to the reset form: it works there too.
    call("POST", "/api/users/forgot-password", "a", {"username": "PW@example.com"})
    code2 = code_from_mail(r"code is:\s*(\S+)")
    assert call("POST", "/api/users/reset-password", "a",
                {"username": "pw@example.com", "reset_code": code2, "new_password": "By-email-4-long"})[0] == 200
    assert call("POST", "/api/users/login", "a", {"username": "pwuser", "password": "By-email-4-long"})[0] == 200
    print("PASS password flows (no email enumeration, hashed single-use code, tenant-scoped)")


def check_login_and_otp():
    user = new_user("otpuser", "otp@example.com", role="MANAGER", mfa="email")
    activate(user)

    wrong = call("POST", "/api/users/login", "a", {"username": "otpuser", "password": "bad"})
    ghost = call("POST", "/api/users/login", "a", {"username": "ghost", "password": "bad"})
    ghost_workspace = call("POST", "/api/users/login", "a", {"tenant_slug": "nope", "username": "otpuser", "password": PASSWORD})
    assert wrong == ghost == ghost_workspace and wrong[0] == 401, (wrong, ghost, ghost_workspace)
    assert call("POST", "/api/users/login", "a", {"username": "otpuser"})[0] == 400
    assert call("POST", "/api/users/login", "b", {"username": "otpuser", "password": PASSWORD})[0] == 401, "other tenant"

    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    root = logging.getLogger()
    old_level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        status, body = call("POST", "/api/users/login", "a", {"username": "OtpUser", "password": PASSWORD})
    finally:
        root.removeHandler(handler)
        root.setLevel(old_level)
    data = body["data"]
    assert status == 200 and data["mfa_required"] is True and data["challenge_token"] and "access_token" not in data, body
    assert PASSWORD not in stream.getvalue(), "the login payload (password) must never be logged"
    challenge = data["challenge_token"]

    otp = code_from_mail(r"\b(\d{6})\b")
    item = stored(user["user_id"])
    assert item["otp"] != otp and len(item["otp"]) == 64, "OTP stored in plain text"
    bad_otp = "000000" if otp != "000000" else "111111"
    assert call("POST", "/api/users/verify-otp", "a", {"challenge_token": challenge, "otp": bad_otp})[0] == 400
    assert call("POST", "/api/users/verify-otp", "a", {"challenge_token": "nope", "otp": otp})[0] == 401
    assert call("POST", "/api/users/verify-otp", "a", {"user_id": user["user_id"], "otp": otp})[0] == 400, "needs a challenge token"
    status, body = call("POST", "/api/users/verify-otp", "a", {"challenge_token": challenge, "otp": otp})
    data = body["data"]
    assert status == 200 and data["access_token"] and data["user"]["user_id"] == user["user_id"], (status, body)
    assert data["tenant"] == {"tenant_id": "a", "slug": "a", "config_version": data["tenant"]["config_version"]}
    assert "otp" not in data["user"] and data["expires_at"]
    assert call("POST", "/api/users/verify-otp", "a", {"challenge_token": challenge, "otp": otp})[0] == 401, "challenge is spent"

    assert call("GET", f"/api/users/resend-otp/{user['user_id']}")[0] in (404, 405), "the user-ID resend route is gone"
    print("PASS login and OTP (identical failures, hashed OTP, challenge token, payload never logged)")


def check_misc():
    status, body = call("GET", "/api/users/list", "a")
    assert status == 200 and all("password_hash" not in u and "otp" not in u and "reset_code" not in u for u in body["data"])
    assert call("GET", "/api/users/id/users_missing")[0] == 404
    assert call("POST", "/api/users/create", "a", None)[0] == 400
    assert call("POST", "/api/users/login", "a", None)[0] == 400
    print("PASS misc (list hides secrets, empty bodies are 400, every response has a message)")


if __name__ == "__main__":
    setup()
    check_create()
    check_reactivation()
    check_update_routes()
    check_bulk()
    check_password_flows()
    check_login_and_otp()
    check_misc()
    print("\nAll user route checks passed.")
