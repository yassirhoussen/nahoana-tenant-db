"""
scripts/provision_tenant.py and scripts/tenant_keys.py (Phase 3 record 3.D6, 3.D7).

Offline, on moto (requirements-dev.txt). Run directly:

    python3 tests/test_provision_tenant.py

Key rotation (tenant_keys.py) is checked end to end: a revoked key gets 401
from the app.

Keys are written to a temporary directory, never to the repo's .tenant-keys/.
"""
import asyncio
import contextlib
import io
import json
import os
import stat
import sys
import tempfile

sys.path.insert(0, ".")
ENV = dict(
    ENVIRONMENT="production",
    AWS_REGION="ca-central-1",
    AWS_DEFAULT_REGION="ca-central-1",
    AWS_ACCESS_KEY_ID="testing",
    AWS_SECRET_ACCESS_KEY="testing",
    TABLE_PREFIX="nh_test_",
    X_API_KEY_PLATFORM="platform-test-key",
)
os.environ.update(ENV)

from moto import mock_aws  # noqa: E402

mock = mock_aws()
mock.start()

sys.path.insert(0, "scripts")
import provision_tenant  # noqa: E402
import tenant_keys  # noqa: E402

from quart_app import app  # noqa: E402

from src.dao.tenant_api_key_dao import TenantApiKeyDAO  # noqa: E402
from src.dao.tenant_dao import TenantDAO  # noqa: E402
from src.models.tenant_api_key import TenantApiKey  # noqa: E402
from src.services import cache  # noqa: E402
from src.utils.db_setup import setup_all_tables  # noqa: E402
from src.utils.tenant_key_file import read_keys  # noqa: E402

TMP = tempfile.mkdtemp(prefix="provision-test-")
ENV_FILE = os.path.join(TMP, ".env.test")
KEYS_DIR = os.path.join(TMP, "keys")
with open(ENV_FILE, "w") as fh:
    fh.writelines(f"{k}={v}\n" for k, v in ENV.items())


def provision(*extra):
    """Run the script's main(); returns (exit code, stdout + stderr)."""
    out = io.StringIO()
    argv = ["--env-file", ENV_FILE, "--keys-dir", KEYS_DIR, "--yes", *extra]
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = provision_tenant.main(argv)
    cache.clear()
    return code, out.getvalue()


def keys_cmd(*argv):
    """Run tenant_keys.py's main(); returns (exit code, stdout + stderr)."""
    out = io.StringIO()
    full = ["--env-file", ENV_FILE, "--keys-dir", KEYS_DIR, "--yes", *argv]
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = tenant_keys.main(full)
    cache.clear()
    return code, out.getvalue()


def http_status(api_key):
    async def call():
        client = app.test_client()
        response = await client.get("/api/categories/list", headers={"X-API-KEY": api_key})
        return response.status_code
    cache.clear()
    return asyncio.run(call())


def settings_file(data):
    path = os.path.join(TMP, f"settings-{len(os.listdir(TMP))}.json")
    with open(path, "w") as fh:
        json.dump(data, fh)
    return path


def keys_in(path):
    """[(scope, label, plaintext)] of the file's key lines; checks each key_id matches its key."""
    rows = read_keys(path)
    for _scope, key_id, _label, plaintext, _revoked in rows:
        assert key_id == TenantApiKey.hash_key(plaintext)[:12], (key_id, path)
    return [(scope, label, plaintext) for scope, _k, label, plaintext, _r in rows]


def check_tables_required():
    code, out = provision("--tenant-id", "alpha", "--name", "Alpha Test Bakery")
    assert code == 1 and "POST /api/platform/setup-db" in out, out
    assert "nh_test_Tenants" in out
    print("PASS tables_required (nothing written before setup-db)")


def check_new_tenant():
    path = settings_file({"store": {"name": "Alpha Test Bakery"}, "tax": {"rate": "0.15"}})
    code, out = provision("--tenant-id", "alpha", "--name", "Alpha Test Bakery", "--settings", path)
    assert code == 0, out
    tenant = TenantDAO.get("alpha")
    assert tenant.name == "Alpha Test Bakery" and tenant.is_active and not tenant.legacy_token_secret
    assert tenant.settings.store.name == "Alpha Test Bakery"

    keys_file = os.path.join(KEYS_DIR, "test", "alpha.txt")
    assert stat.S_IMODE(os.stat(keys_file).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(os.path.dirname(keys_file)).st_mode) == 0o700
    rows = keys_in(keys_file)
    assert sorted(r[0] for r in rows) == ["admin", "ecom"], rows
    for scope, _label, plaintext in rows:
        assert plaintext not in out, "plaintext key printed"
        record = TenantApiKeyDAO.find_active(plaintext)
        assert record and record.tenant_id == "alpha" and record.scope == scope
        assert record.key_hash == TenantApiKey.hash_key(plaintext)
        assert plaintext not in json.dumps(record.to_dict())
    assert "tenant_settings.py --env-file" in out and "validate" in out
    print("PASS new_tenant (row, settings, 2 keys in a 0600 file, only hashes stored)")


def check_existing_tenant():
    code, out = provision("--tenant-id", "alpha", "--name", "Alpha again")
    assert code == 1 and "already exists" in out, out
    code, out = provision("--tenant-id", "alpha")
    assert code == 1 and "--issue-keys" in out, out
    code, out = provision("--tenant-id", "alpha", "--settings", settings_file({}))
    assert code == 1 and "tenant_settings.py" in out, out

    code, out = provision("--tenant-id", "alpha", "--issue-keys", "ecom", "--label", "rotation")
    assert code == 0, out
    rows = keys_in(os.path.join(KEYS_DIR, "test", "alpha.txt"))
    assert len(rows) == 3 and rows[-1][:2] == ("ecom", "rotation"), rows
    assert TenantApiKeyDAO.find_active(rows[-1][2]).tenant_id == "alpha"
    assert TenantApiKeyDAO.find_active(rows[0][2]) is not None, "earlier keys must keep working"
    assert TenantDAO.get("alpha").name == "Alpha Test Bakery"
    print("PASS existing_tenant (refuses changes; --issue-keys appends and keeps old keys)")


def check_refusals():
    cases = [
        (("--tenant-id", "Beta", "--name", "x"), "Invalid tenant_id"),
        (("--tenant-id", "platform", "--name", "x"), "reserved"),
        (("--tenant-id", "beta"), "--name is required"),
        (("--tenant-id", "beta", "--name", "x", "--issue-keys", "root"), "unknown or empty scope"),
        (("--tenant-id", "beta", "--name", "x", "--settings",
          settings_file({"email": {"sender": "a@b.test", "sender_verified": True}})), "verify-sender"),
        (("--tenant-id", "beta", "--name", "x", "--settings",
          settings_file({"legacy_token_secret": True})), "legacy_token_secret"),
        (("--tenant-id", "beta", "--name", "x", "--settings",
          settings_file({"cache": {"items_ttl": "container"}})), "acceptance"),
        (("--tenant-id", "beta", "--name", "x", "--settings",
          settings_file({"no_such_section": 1})), "Invalid settings"),
    ]
    for argv, expected in cases:
        code, out = provision(*argv)
        assert code == 1 and expected in out, (argv, out)
    assert TenantDAO.get("beta") is None
    assert not os.path.exists(os.path.join(KEYS_DIR, "test", "beta.txt"))
    print(f"PASS refusals ({len(cases)} cases, nothing written)")


def check_confirmation():
    out = io.StringIO()
    argv = ["--env-file", ENV_FILE, "--keys-dir", KEYS_DIR, "--tenant-id", "beta", "--name", "Beta Test Shop"]
    real_stdin = sys.stdin
    sys.stdin = io.StringIO("")  # not a terminal
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = provision_tenant.main(argv)
    finally:
        sys.stdin = real_stdin
    assert code == 1 and "--yes" in out.getvalue(), out.getvalue()
    assert TenantDAO.get("beta") is None
    print("PASS confirmation (no terminal and no --yes: nothing written)")


def check_second_tenant():
    code, out = provision("--tenant-id", "beta", "--name", "Beta Test Shop")
    assert code == 0, out
    beta = keys_in(os.path.join(KEYS_DIR, "test", "beta.txt"))
    assert {TenantApiKeyDAO.find_active(k).tenant_id for _s, _l, k in beta} == {"beta"}
    assert "store.name: required" in out, out
    print("PASS second_tenant (own keys file; missing required settings listed)")


def check_rotation():
    alpha_file = os.path.join(KEYS_DIR, "test", "alpha.txt")
    before = keys_in(alpha_file)
    old_admin = next(k for s, _l, k in before if s == "admin")
    old_ecom = before[1][2] if before[1][0] == "ecom" else before[0][2]
    rotation_ecom = before[2][2]

    code, out = keys_cmd("--tenant", "alpha", "list")
    assert code == 0 and "3 key(s)" in out, out
    for _s, _l, plaintext in before:
        assert TenantApiKey.hash_key(plaintext)[:12] in out and plaintext not in out

    code, out = keys_cmd("--tenant", "alpha", "issue", "--scopes", "admin", "--label", "admin rotation")
    assert code == 0, out
    new_admin = keys_in(alpha_file)[-1]
    assert new_admin[:2] == ("admin", "admin rotation") and new_admin[2] not in out
    assert http_status(old_admin) == 200 and http_status(new_admin[2]) == 200, "overlap: both keys work"

    old_admin_id = TenantApiKey.hash_key(old_admin)[:12]
    code, out = keys_cmd("--tenant", "alpha", "revoke", "--key-id", old_admin_id)
    assert code == 0 and "Marked it revoked" in out, out
    assert http_status(old_admin) == 401, "revoked key must be refused"
    assert http_status(new_admin[2]) == 200
    record = TenantApiKeyDAO.get(TenantApiKey.hash_key(old_admin))
    assert record.status == "revoked" and record.revoked_at
    marked = [r for r in read_keys(alpha_file) if r[1] == old_admin_id]
    assert marked and marked[0][4] is True, marked
    assert open(alpha_file).read().count("# REVOKED") == 1

    refusals = [
        (("revoke", "--key-id", old_admin_id), "already revoked"),
        (("revoke", "--key-id", old_admin_id[:6]), "at least 8"),
        (("revoke", "--key-id", "ffffffffffff"), "No key of tenant"),
    ]
    beta_key = keys_in(os.path.join(KEYS_DIR, "test", "beta.txt"))[0][2]
    refusals.append((("revoke", "--key-id", TenantApiKey.hash_key(beta_key)[:12]), "No key of tenant"))
    for argv, expected in refusals:
        code, out = keys_cmd("--tenant", "alpha", *argv)
        assert code == 1 and expected in out, (argv, out)
    assert http_status(beta_key) == 200, "another tenant's key is untouched"

    code, out = keys_cmd("--tenant", "alpha", "revoke", "--key-id", TenantApiKey.hash_key(old_ecom)[:12])
    assert code == 0, out
    last_id = TenantApiKey.hash_key(rotation_ecom)[:12]
    code, out = keys_cmd("--tenant", "alpha", "revoke", "--key-id", last_id)
    assert code == 1 and "last active ecom key" in out, out
    assert http_status(rotation_ecom) == 200
    code, out = keys_cmd("--tenant", "alpha", "revoke", "--key-id", last_id, "--allow-last")
    assert code == 0 and http_status(rotation_ecom) == 401, out

    code, out = keys_cmd("--tenant", "nobody", "list")
    assert code == 1 and "Unknown tenant" in out
    print("PASS rotation (issue, overlap, revoke -> 401, file marked, refusals, last-key guard)")


if __name__ == "__main__":
    check_tables_required()
    setup_all_tables()
    check_new_tenant()
    check_existing_tenant()
    check_refusals()
    check_confirmation()
    check_second_tenant()
    check_rotation()
    print("\nAll provision_tenant checks passed.")
