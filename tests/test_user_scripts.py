"""
scripts/tenant_users.py and scripts/backfill_user_claims.py (Phase 4 step 4.6).

Offline, on moto (requirements-dev.txt). Run directly:

    python3 tests/test_user_scripts.py

The set-password link of a first ADMIN goes to a 0600 file (never printed) and
works end to end; the backfill is a dry run by default, idempotent, lowercases
emails, and reports (never resolves) two users sharing an email or username.
Keys / links are written to a temporary directory, never to .tenant-keys/.
"""
import asyncio
import contextlib
import io
import os
import re
import stat
import sys
import tempfile
from datetime import datetime
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, ".")
# Handlers not yet ported are unmounted in the real manifest; these suites keep exercising them.
os.environ.setdefault("ROUTE_MANIFEST_PATH", "tests/route_manifest_full.json")
ENV = dict(
    ENVIRONMENT="production",
    AWS_REGION="ca-central-1",
    AWS_DEFAULT_REGION="ca-central-1",
    AWS_ACCESS_KEY_ID="testing",
    AWS_SECRET_ACCESS_KEY="testing",
    TABLE_PREFIX="nh_test_",
    X_API_KEY_PLATFORM="platform-test-key",
    X_API_KEY_CONSOLE="console-test-key",
    ADMIN_URL="https://console.example.test/",
)
os.environ.update(ENV)

from moto import mock_aws  # noqa: E402

mock = mock_aws()
mock.start()

sys.path.insert(0, "scripts")
import backfill_user_claims  # noqa: E402
import tenant_users  # noqa: E402

from src.business_logic.tenant.db_setup import DbSetup  # noqa: E402
from src.business_logic.tenant.user_logic import UserLogic  # noqa: E402
from quart_app import app  # noqa: E402
from src.dao.tenant.tenant_dao import TenantDAO  # noqa: E402
from src.dao.tenant.tenant_slug_dao import TenantSlugDAO  # noqa: E402
from src.dao.tenant.user_claim_dao import UserClaimDAO  # noqa: E402
from src.dao.tenant.user_dao import UserDAO  # noqa: E402
from src.models.tenant.tenant import Tenant  # noqa: E402
from src.models.tenant.tenant_settings import TenantSettings  # noqa: E402
from src.models.tenant.user import User  # noqa: E402
from src.models.tenant.user_claim import UserClaim  # noqa: E402
from src.services import staff_email  # noqa: E402
from src.utils.tenant_context import tenant_scope  # noqa: E402

TMP = tempfile.mkdtemp(prefix="user-scripts-test-")
ENV_FILE = os.path.join(TMP, ".env.test")
KEYS_DIR = os.path.join(TMP, "keys")
with open(ENV_FILE, "w") as fh:
    fh.writelines(f"{k}={v}\n" for k, v in ENV.items())


class FakeEmail:
    sent = []

    def send_email(self, to_address, subject, body_text, body_html=None, **_):
        FakeEmail.sent.append({"to": to_address, "text": body_text})


staff_email.EmailService = FakeEmail


def script(module, *argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = module.main(["--env-file", ENV_FILE, *argv])
    return code, out.getvalue()


def users_cmd(*argv):
    return script(tenant_users, "--keys-dir", KEYS_DIR, "--yes", *argv)


def console(method, path, json):
    async def go():
        response = await app.test_client().open(path, method=method, json=json, headers={"X-API-KEY": "console-test-key"})
        return response.status_code, await response.get_json()
    return asyncio.run(go())


def setup():
    assert not DbSetup.setup_all_tables()["errors"]
    for tid in ("alpha", "beta"):
        TenantDAO.create(Tenant(tenant_id=tid, name=tid.title(), settings=TenantSettings.from_dict({"store": {
            "name": tid.title(), "email": f"hello@{tid}.example.test", "phone": "+1-506-555-0100",
            "address": {"street_name": "1 Test St", "city": "Moncton", "state": "NB", "postal_code": "E1C 0A1",
                        "country": "Canada", "latitude": 46.09, "longitude": -64.78}}})))
        assert TenantSlugDAO.claim(tid, tid)


def check_create_first_admin():
    code, out = users_cmd("--tenant-id", "alpha", "create", "--username", "owner", "--email", "Owner@Alpha.Example.test",
                          "--role", "ADMIN", "--first-name", "Ana", "--mfa", "none")
    assert code == 0, out
    path = os.path.join(KEYS_DIR, "test", "alpha-set-password.txt")
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600 and stat.S_IMODE(os.stat(os.path.dirname(path)).st_mode) == 0o700
    text = open(path).read()
    link = re.search(r"\t(https://\S+)", text).group(1)
    assert link not in out and "reset_code" not in out, "the link must never be printed"
    query = parse_qs(urlparse(link).query)
    assert urlparse(link).path == "/t/alpha/auth/reset-password" and query["username"] == ["owner"]
    assert not [m for m in FakeEmail.sent if m["to"] == "owner@alpha.example.test"], "no email unless --send-email"

    # The link works end to end: set a password, log in.
    status, _ = console("POST", "/api/users/reset-password", {"tenant_slug": "alpha", "username": query["username"][0],
                                                              "reset_code": query["reset_code"][0], "new_password": "Correct-horse-1"})
    assert status == 200
    status, body = console("POST", "/api/users/login", {"tenant_slug": "alpha", "username": "owner", "password": "Correct-horse-1"})
    assert status == 200 and body["data"]["access_token"] and body["data"]["user"]["role"] == "ADMIN"

    code, out = users_cmd("--tenant-id", "alpha", "create", "--username", "owner", "--email", "other@alpha.example.test")
    assert code == 1 and "USERNAME_TAKEN" in out, out
    code, out = users_cmd("--tenant-id", "alpha", "create", "--username", "xyz", "--email", "OWNER@alpha.example.test")
    assert code == 1 and "EMAIL_TAKEN" in out, out
    code, out = users_cmd("--tenant-id", "alpha", "create", "--username", "xyz", "--email", "x@a.test", "--role", "ROOT")
    assert code == 1 and "Invalid role" in out
    code, out = users_cmd("--tenant-id", "ghost", "create", "--username", "xyz", "--email", "x@a.test")
    assert code == 1 and "doesn't exist" in out

    sent_before = len(FakeEmail.sent)
    code, out = users_cmd("--tenant-id", "alpha", "create", "--username", "nahoana-ops", "--email", "ops@nahoana.test",
                          "--role", "SUPER_ADMIN", "--send-email")
    assert code == 0 and len(FakeEmail.sent) == sent_before + 1 and FakeEmail.sent[-1]["to"] == "ops@nahoana.test", out
    code, out = users_cmd("--tenant-id", "alpha", "list")
    assert code == 0 and "owner" in out and "SUPER_ADMIN" in out and "2 user(s)" in out, out
    code, out = users_cmd("--tenant-id", "beta", "list")
    assert "0 user(s)" in out, "another tenant's users are invisible"

    # Without a terminal and without --yes: nothing written.
    out = io.StringIO()
    real_stdin, sys.stdin = sys.stdin, io.StringIO("")
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = tenant_users.main(["--env-file", ENV_FILE, "--keys-dir", KEYS_DIR, "--tenant-id", "alpha",
                                      "create", "--username", "zed", "--email", "z@a.test"])
    finally:
        sys.stdin = real_stdin
    assert code == 1 and "--yes" in out.getvalue()
    print("PASS tenant_users (first ADMIN link in a 0600 file, works end to end, rules, list, confirmation)")


def check_update_email_and_password():
    # alpha has "owner" and "nahoana-ops" from check_create_first_admin; beta has no "owner".
    code, out = users_cmd("--tenant-id", "alpha", "update-email", "--username", "owner", "--email", "New.Owner@Alpha.Example.test")
    assert code == 0 and "new.owner@alpha.example.test" in out, out
    with tenant_scope(TenantDAO.get("alpha")):
        assert UserLogic.user_by_email("new.owner@alpha.example.test").username == "owner"
        assert UserLogic.user_by_email("owner@alpha.example.test") is None, "the old email is released"
    code, out = users_cmd("--tenant-id", "alpha", "update-email", "--username", "owner", "--email", "ops@nahoana.test")
    assert code == 1 and "EMAIL_TAKEN" in out, out
    code, out = users_cmd("--tenant-id", "alpha", "update-email", "--username", "owner", "--email", "not-an-email")
    assert code == 1, out
    code, out = users_cmd("--tenant-id", "alpha", "update-email", "--username", "ghost", "--email", "g@a.test")
    assert code == 1 and "No user" in out, out
    code, out = users_cmd("--tenant-id", "beta", "update-email", "--username", "owner", "--email", "o@b.test")
    assert code == 1 and "No user" in out, "another tenant's users are out of reach"

    # update-password: no terminal here, so it reads NAHOANA_NEW_PASSWORD; never an argument.
    code, out = users_cmd("--tenant-id", "alpha", "update-password", "--username", "owner")
    assert code == 1 and "NAHOANA_NEW_PASSWORD" in out, out
    os.environ["NAHOANA_NEW_PASSWORD"] = "123"
    code, out = users_cmd("--tenant-id", "alpha", "update-password", "--username", "owner")
    assert code == 1 and "rules" in out, out
    os.environ["NAHOANA_NEW_PASSWORD"] = "Another-horse-2"
    try:
        code, out = users_cmd("--tenant-id", "alpha", "update-password", "--username", "owner")
    finally:
        del os.environ["NAHOANA_NEW_PASSWORD"]
    assert code == 0 and "Another-horse-2" not in out, out
    status, body = console("POST", "/api/users/login", {"tenant_slug": "alpha", "username": "owner", "password": "Another-horse-2"})
    assert status == 200 and body["data"]["access_token"]
    status, _ = console("POST", "/api/users/login", {"tenant_slug": "alpha", "username": "owner", "password": "Correct-horse-1"})
    assert status != 200, "the old password no longer works"
    print("PASS tenant_users update-email / update-password")


def legacy_user(tenant, username, email, created):
    with tenant_scope(TenantDAO.get(tenant)):
        user = User(username=username, email=email, password_hash="x", role="VIEWER")
        user.created_at = datetime.fromisoformat(created)
        UserDAO.save(user)
        return user.user_id


def check_backfill():
    legacy_user("beta", "old-one", "Old.One@Beta.Example.test ", "2025-01-01T00:00:00")
    legacy_user("beta", "Old-Two", "two@beta.example.test", "2025-01-02T00:00:00")
    dup_user = legacy_user("beta", "old-two", "dup@beta.example.test", "2025-01-03T00:00:00")  # same username, case apart
    with tenant_scope(TenantDAO.get("beta")):
        assert UserClaimDAO.get_claim("email#old.one@beta.example.test") is None

    code, out = script(backfill_user_claims, "--tenant-id", "beta")
    assert code == 1 and "dry run" in out and "CONFLICT username 'old-two'" in out, out
    with tenant_scope(TenantDAO.get("beta")):
        assert UserClaimDAO.get_claim("email#old.one@beta.example.test") is None, "dry run writes nothing"

    code, out = script(backfill_user_claims, "--tenant-id", "beta", "--apply")
    assert code == 1 and "1 conflict" in out, out
    with tenant_scope(TenantDAO.get("beta")):
        claim = UserClaimDAO.get_claim("email#old.one@beta.example.test")
        assert claim is not None, "email lowercased and trimmed before claiming"
        assert UserClaimDAO.get_claim("username#old-two").user_id != dup_user, "the older user wins the claim"
        assert UserClaimDAO.get_claim("email#dup@beta.example.test").user_id == dup_user
        assert all(u.email == u.email.strip().lower() for u in UserDAO.scan())

    code, out = script(backfill_user_claims, "--tenant-id", "beta", "--apply")
    assert "already present" in out and "0 conflict" not in out and "1 conflict" in out, "idempotent; the conflict stays reported"
    code, out = script(backfill_user_claims)
    assert "alpha: 2 user(s), would create 0 claim(s), 4 already present" in out, out

    # With the claims in place a new user can't take a legacy user's email.
    from src.exceptions import UserRuleError
    with tenant_scope(TenantDAO.get("beta")):
        try:
            UserLogic.create_user({"username": "fresh", "email": "OLD.ONE@beta.example.test"})
            raise AssertionError("a legacy email must be taken")
        except UserRuleError as e:
            assert e.error_code == "EMAIL_TAKEN"
    print("PASS backfill (dry run default, lowercases, older user wins, conflicts reported, idempotent)")


def check_from_files():
    import json

    def write(name, entries):
        path = os.path.join(TMP, name)
        with open(path, "w") as fh:
            json.dump({"tenants": entries}, fh)
        return path

    def user(name, role, tenant):
        return {"username": name, "email": f"{name}@{tenant}.example.test", "role": role, "first_name": name.title(), "mfa": "none"}

    one = write("u1.json", [{"tenant_id": "alpha", "users": [user("owner", "ADMIN", "alpha"), user("mgr", "MANAGER", "alpha")]}])
    two = write("u2.json", [{"tenant_id": "beta", "users": [user("owner", "ADMIN", "beta"), user("viewer", "VIEWER", "beta")]},
                            {"tenant_id": "alpha", "users": [user("watcher", "VIEWER", "alpha")]}])
    # a tenant that doesn't exist, or a bad file, stops everything before any user is written
    ghost = write("u-ghost.json", [{"tenant_id": "ghost", "users": [user("x", "ADMIN", "ghost")]}])
    code, out = users_cmd("from-files", two, ghost)
    assert code == 1 and "doesn't exist" in out, out
    code, out = users_cmd("from-files", write("u-bad.json", [{"tenant_id": "beta", "users": [{"username": "a", "email": "a@b.test", "role": "ROOT"}]}]))
    assert code == 1 and "role must be one of" in out and "written" in out, out
    code, out = users_cmd("from-files", write("u-dup.json", [{"tenant_id": "beta", "users": [user("d", "VIEWER", "beta"), user("D", "VIEWER", "beta")]}]))
    assert code == 1 and "listed twice" in out, out
    code, out = users_cmd("--tenant-id", "beta", "list")
    assert "owner" not in out, "nothing was written by the refused runs"

    code, out = users_cmd("from-files", one, two)           # two files, alpha spread over both
    assert code == 0 and "created" in out, out
    names = lambda tenant: sorted(l.split()[1] for l in users_cmd("--tenant-id", tenant, "list")[1].splitlines()[1:-1])  # noqa: E731
    assert {"mgr", "owner", "watcher"} <= set(names("alpha")), names("alpha")       # owner existed from the earlier check
    assert {"owner", "viewer"} <= set(names("beta")), names("beta")
    assert "already exists, skipped" in out and "'owner'" in out
    code, out = users_cmd("from-files", one, two)           # second run: everything exists, nothing fails
    assert code == 0 and out.count("already exists, skipped") == 5, out
    assert os.path.isfile(os.path.join(KEYS_DIR, "test", "beta-set-password.txt"))
    assert "reset_code" not in out, "links are never printed"
    try:
        users_cmd("--tenant-id", "alpha", "from-files", one)
    except SystemExit as e:
        assert e.code == 2
    print("PASS from-files (several files merged per tenant, whole set checked first, existing users skipped, links written not printed)")


if __name__ == "__main__":
    setup()
    check_create_first_admin()
    check_update_email_and_password()
    check_backfill()
    check_from_files()
    print("\nAll user script checks passed.")
