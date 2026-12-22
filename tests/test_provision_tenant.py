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
)
os.environ.update(ENV)

from moto import mock_aws  # noqa: E402

mock = mock_aws()
mock.start()

sys.path.insert(0, "scripts")
import provision_tenant  # noqa: E402
import tenant_keys  # noqa: E402

from src.business_logic.tenant.db_setup import DbSetup  # noqa: E402
from quart_app import app  # noqa: E402

from src.dao.tenant.tenant_api_key_dao import TenantApiKeyDAO  # noqa: E402
from src.dao.tenant.tenant_dao import TenantDAO  # noqa: E402
from src.models.tenant.tenant_api_key import TenantApiKey  # noqa: E402
from src.services import cache  # noqa: E402
from scripts.lib.tenant_key_file import read_keys  # noqa: E402

TMP = tempfile.mkdtemp(prefix="provision-test-")
ENV_FILE = os.path.join(TMP, ".env.test")
KEYS_DIR = os.path.join(TMP, "keys")
with open(ENV_FILE, "w") as fh:
    fh.writelines(f"{k}={v}\n" for k, v in ENV.items())


def provision(*extra):
    """Run the script's main(); returns (exit code, stdout + stderr)."""
    out = io.StringIO()
    extra = list(extra)
    if "--tenant-id" in extra and "--settings" not in extra and "--name" in extra:
        # every new tenant needs its own verified sender (customer mail never uses the shared one): give the test tenants one
        verify_in_ses("orders@tests.test")
        extra += ["--settings", settings_file({"email": {"sender": "orders@tests.test"}})]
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


def verify_in_ses(address):
    """Add an identity to (moto's) SES: moto treats an email identity as verified at once."""
    import boto3
    boto3.client("ses", region_name="ca-central-1").verify_email_identity(EmailAddress=address)


def check_sender_rule():
    from src.dao.tenant.tenant_slug_dao import TenantSlugDAO
    """Customer mail never uses the shared sender: a tenant needs its own, SES-verified sender before anything is written."""
    base = ("--tenant-id", "nosender", "--name", "No Sender Bakery", "--settings")
    code, out = provision(*base, settings_file({"store": {"name": "No Sender Bakery"}}))
    assert code == 1 and "email.sender is required" in out and TenantDAO.get("nosender") is None, out
    code, out = provision(*base, settings_file({"email": {"sender": "orders@unverified.test"}}))
    assert code == 1 and "not a verified SES identity" in out and "NotFound" in out and TenantDAO.get("nosender") is None, out
    assert TenantSlugDAO.get("nosender") is None, "nothing written, not even the slug claim"
    print("PASS sender_rule (no sender and an unverified sender are refused before any write)")


def check_new_tenant():
    verify_in_ses("orders@alpha.test")
    path = settings_file({"store": {"name": "Alpha Test Bakery"}, "tax": {"rate": "0.15"}, "email": {"sender": "orders@alpha.test"}})
    code, out = provision("--tenant-id", "alpha", "--name", "Alpha Test Bakery", "--settings", path)
    assert code == 0, out
    tenant = TenantDAO.get("alpha")
    assert tenant.name == "Alpha Test Bakery" and tenant.is_active and not tenant.legacy_token_secret
    assert tenant.settings.store.name == "Alpha Test Bakery"
    assert tenant.settings.email.sender == "orders@alpha.test" and tenant.settings.email.sender_verified is True, "verified at creation"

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
    # Phase 6: the platform's limits are stored on the tenant from the start
    stored = TenantDAO.get("alpha").settings.to_dict()["limits"]
    assert stored == {"admin_requests_per_minute": 600, "ecom_requests_per_minute": 300, "emails_per_day": 500,
                      "staff_emails_per_day": 100, "geocodes_per_day": 2000}, stored
    print("PASS new_tenant (row, settings, default limits stored, 2 keys in a 0600 file, only hashes stored)")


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


def check_slugs():
    from src.dao.tenant.tenant_slug_dao import TenantSlugDAO

    assert TenantDAO.get("alpha").slug == "alpha" and TenantSlugDAO.get("alpha").tenant_id == "alpha", "default slug = tenant id"
    assert TenantDAO.get("beta").slug == "beta"

    # A slug is unique across tenants, validated, and changeable (old claim released).
    code, out = provision("--tenant-id", "gamma", "--name", "Gamma", "--slug", "alpha")
    assert code == 1 and "already used" in out and TenantDAO.get("gamma") is None, out
    for bad in ("Gamma", "api", "x" * 40):
        code, out = provision("--tenant-id", "gamma", "--name", "Gamma", "--slug", bad)
        assert code == 1 and TenantDAO.get("gamma") is None, (bad, out)
    code, out = provision("--tenant-id", "gamma", "--name", "Gamma", "--slug", "gamma-bakery")
    assert code == 0 and TenantDAO.get("gamma").slug == "gamma-bakery", out
    assert TenantSlugDAO.get("gamma") is None and TenantSlugDAO.get("gamma-bakery").tenant_id == "gamma"

    code, out = provision("--tenant-id", "gamma", "--slug", "beta")
    assert code == 1 and "another tenant" in out, out
    version = TenantDAO.get("gamma", consistent=True).config_version
    code, out = provision("--tenant-id", "gamma", "--slug", "gamma-shop")
    assert code == 0, out
    gamma = TenantDAO.get("gamma", consistent=True)
    assert gamma.slug == "gamma-shop" and gamma.config_version == version + 1, "saving bumps config_version"
    assert TenantSlugDAO.get("gamma-bakery") is None and TenantSlugDAO.get("gamma-shop").tenant_id == "gamma"
    print("PASS slugs (default, unique, validated, change releases the old claim, config_version bumps)")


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


def check_tenants_file():
    def write(entries):
        path = os.path.join(TMP, f"tenants-{len(os.listdir(TMP))}.json")
        with open(path, "w") as fh:
            json.dump({"tenants": entries}, fh)
        return path

    store = {"store": {"name": "S", "email": "a@b.test", "phone": "+1-506-555-0100", "address": {
        "street_name": "1 St", "city": "Moncton", "state": "NB", "postal_code": "E1C 0A1", "country": "Canada",
        "latitude": 46.09, "longitude": -64.78}}, "email": {"sender": "orders@tests.test"}}
    sender = {"email": {"sender": "orders@tests.test"}}
    verify_in_ses("orders@tests.test")
    good = [{"tenant_id": "batcha", "name": "Batch A", "settings": store},
            {"tenant_id": "batchb", "name": "Batch B", "slug": "batch-bee", "issue_keys": "admin", "settings": sender}]
    # the whole file is checked before anything is written
    for bad, text in (([{"tenant_id": "batchc", "name": "C"}, {"tenant_id": "Bad Id", "name": "x"}], "Bad Id"),
                      ([{"tenant_id": "batchc", "name": "C"}, {"tenant_id": "batchc", "name": "C2"}], "given twice with different values"),
                      ([{"tenant_id": "batchc"}], "No name given"),
                      ([{"tenant_id": "batchc", "name": "C", "issue_keys": "root"}], "scope"),
                      ([{"tenant_id": "batchc", "name": "C", "settings": {"nonsense": 1}}], "settings"),
                      ([{"tenant_id": "batchc", "name": "C", "colour": "red"}], "unknown key")):
        code, out = provision("--tenants-file", write(bad))
        assert code == 1 and text in out and "written" in out, (bad, out)
        assert TenantDAO.get("batchc") is None, "a file with a problem creates none of its tenants"
    assert provision("--tenants-file", write([]))[0] == 1
    try:
        provision("--tenants-file", write(good), "--tenant-id", "x")
    except SystemExit as e:                      # argparse: the two ways of naming tenants don't mix
        assert e.code == 2
    else:
        raise AssertionError("--tenants-file with --tenant-id was accepted")
    code, out = provision("--tenants-file", write(good))
    assert code == 0 and "2 of 2 tenant(s) ok" in out, out
    assert TenantDAO.get("batcha").slug == "batcha" and TenantDAO.get("batchb").slug == "batch-bee"
    assert TenantDAO.get("batcha").settings.store.name == "S", "inline settings applied"
    assert [r[0] for r in keys_in(provision_tenant.keys_file(type("A", (), {"keys_dir": KEYS_DIR})(), "batcha"))] == ["admin", "ecom"]
    assert [r[0] for r in keys_in(provision_tenant.keys_file(type("A", (), {"keys_dir": KEYS_DIR})(), "batchb"))] == ["admin"]
    # run again: existing tenants are skipped, nothing changes, no new keys
    code, out = provision("--tenants-file", write(good))
    assert code == 0 and out.count("already exists, skipped") == 2, out
    # one failure doesn't stop the rest, and the exit code says so
    code, out = provision("--tenants-file", write([{"tenant_id": "batchd", "name": "D", "slug": "batch-bee", "settings": sender}, {"tenant_id": "batche", "name": "E", "settings": sender}]))
    assert code == 1 and TenantDAO.get("batche") is not None and TenantDAO.get("batchd") is None, out
    assert "1 of 2 tenant(s) ok, 1 failed" in out
    print("PASS --tenants-file (checked whole before any write, inline settings, per-tenant keys, existing skipped, one failure doesn't stop the rest)")


def check_several_files_and_given_keys():
    def write(name, entries):
        path = os.path.join(TMP, name)
        with open(path, "w") as fh:
            json.dump({"tenants": entries}, fh)
        return path

    def key(scope, seed):
        return f"nk_{scope}_{seed * 43}"[: len(f"nk_{scope}_") + 43]

    verify_in_ses("orders@tests.test")
    sender = {"email": {"sender": "orders@tests.test"}}
    tenants = write("m-tenants.json", [{"tenant_id": "mfa", "name": "Multi A", "settings": sender}, {"tenant_id": "mfb", "name": "Multi B", "slug": "multi-bee", "settings": sender}])
    keys = write("m-keys.json", [{"tenant_id": "mfa", "keys": {"admin": key("admin", "a"), "ecom": key("ecom", "b")}},
                                 {"tenant_id": "mfb", "keys": {"admin": key("admin", "c")}}])
    users = write("m-users.json", [{"tenant_id": "mfa", "users": [{"username": "owner", "email": "o@mfa.test", "role": "ADMIN"}]}])
    # conflicts and bad keys are refused before anything is written
    bad_keys = (({"tenant_id": "mfa", "keys": {"admin": "nk_admin_short"}}, "at least 32"),
                ({"tenant_id": "mfa", "keys": {"admin": key("ecom", "d")}}, "must look like nk_admin_"),
                ({"tenant_id": "mfa", "keys": {"root": key("admin", "d")}}, "unknown scope"),
                ({"tenant_id": "mfd", "name": "D", "keys": {"admin": key("admin", "a")}}, "same key as one of"),
                ({"tenant_id": "mfb", "keys": {"admin": key("admin", "z")}}, "given twice with different values"),
                ({"tenant_id": "mfa", "name": "Another name"}, "name is given twice"))
    for entry, text in bad_keys:
        code, out = provision("--tenants-file", tenants, keys, write("m-bad.json", [entry]))
        assert code == 1 and text in out and "written" in out, (entry, out)
        assert TenantDAO.get("mfa") is None and TenantDAO.get("mfb") is None, "nothing created"
    assert provision("--tenants-file", tenants, "/no/such/file.json")[0] == 1
    # two files for the same tenants: merged; the given keys are the working keys
    code, out = provision("--tenants-file", tenants, keys, users)
    assert code == 0 and "2 of 2 tenant(s) ok" in out, out
    rows = {r[0]: r[2] for r in keys_in(provision_tenant.keys_file(type("A", (), {"keys_dir": KEYS_DIR})(), "mfa"))}
    assert rows == {"admin": key("admin", "a"), "ecom": key("ecom", "b")}, "the keys of the file are the keys issued"
    assert http_status(key("admin", "a")) == 200 and http_status(key("ecom", "b")) == 200, "they authenticate"
    assert http_status(key("admin", "c")) == 200, "mfb: the given admin key works"
    scopes_b = [r[0] for r in keys_in(provision_tenant.keys_file(type("A", (), {"keys_dir": KEYS_DIR})(), "mfb"))]
    assert sorted(scopes_b) == ["admin", "ecom"], "mfb's ecom key was not given: generated"
    assert TenantDAO.get("mfb").slug == "multi-bee"
    # a given key that already exists in the environment is refused, never overwritten
    taken = write("m-taken.json", [{"tenant_id": "mfc", "name": "Multi C", "settings": sender, "keys": {"admin": key("admin", "a")}}])
    code, out = provision("--tenants-file", taken)
    assert code == 1 and "already exists" in out, out
    assert http_status(key("admin", "a")) == 200, "mfa's key still works and still belongs to mfa"
    print("PASS several files merged by tenant_id, given keys stored as given (conflicts, bad formats and reuse refused)")


if __name__ == "__main__":
    check_tables_required()
    DbSetup.setup_all_tables()
    check_sender_rule()
    check_new_tenant()
    check_existing_tenant()
    check_refusals()
    check_confirmation()
    check_second_tenant()
    check_slugs()
    check_rotation()
    check_tenants_file()
    check_several_files_and_given_keys()
    print("\nAll provision_tenant checks passed.")
