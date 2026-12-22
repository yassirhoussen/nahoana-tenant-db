"""
scripts/provision_all.py: tenant + keys + users in one run.

Offline, on moto. Run directly:  python3 tests/test_provision_all.py

Generated keys are recorded in the keys JSON (existing ones untouched, 0600); a tenant with no users gets the
default master user (yha, SUPER_ADMIN, mfa email); explicit users keep their values, mfa defaulting to email.
"""
import contextlib
import io
import json
import os
import stat
import sys
import tempfile

sys.path.insert(0, ".")
os.environ.setdefault("ROUTE_MANIFEST_PATH", "tests/route_manifest_full.json")
ENV = dict(
    ENVIRONMENT="production", AWS_REGION="ca-central-1", AWS_DEFAULT_REGION="ca-central-1",
    AWS_ACCESS_KEY_ID="testing", AWS_SECRET_ACCESS_KEY="testing", TABLE_PREFIX="nh_test_",
    X_API_KEY_PLATFORM="platform-test-key", X_API_KEY_CONSOLE="console-test-key",
    ADMIN_URL="https://console.example.test/",
)
os.environ.update(ENV)

from moto import mock_aws  # noqa: E402

mock = mock_aws()
mock.start()
sys.path.insert(0, "scripts")
import provision_all  # noqa: E402

from src.business_logic.tenant.db_setup import DbSetup  # noqa: E402
from src.dao.tenant.tenant_api_key_dao import TenantApiKeyDAO  # noqa: E402
from src.dao.tenant.tenant_dao import TenantDAO  # noqa: E402
from src.dao.tenant.user_dao import UserDAO  # noqa: E402
from src.models.tenant.tenant_api_key import TenantApiKey  # noqa: E402
from src.services import cache  # noqa: E402
from src.utils.tenant_context import tenant_scope  # noqa: E402

TMP = tempfile.mkdtemp(prefix="provision-all-")
ENV_FILE = os.path.join(TMP, ".env.test")
with open(ENV_FILE, "w") as fh:
    fh.writelines(f"{k}={v}\n" for k, v in ENV.items())


def write(name, entries):
    path = os.path.join(TMP, name)
    with open(path, "w") as fh:
        json.dump({"tenants": entries}, fh)
    return path


def run(*files, extra=()):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = provision_all.main(["--env-file", ENV_FILE, "--keys-dir", os.path.join(TMP, "links"), "--yes",
                                   "--tenants-file", *files, *extra])
    cache.clear()
    return code, out.getvalue()


def users_of(tid):
    with tenant_scope(TenantDAO.get(tid)):
        return {u.username: u for u in UserDAO.scan()}


def main():
    DbSetup.setup_all_tables()
    import boto3
    boto3.client("ses", region_name="ca-central-1").verify_email_identity(EmailAddress="orders@tests.test")   # every tenant needs a verified sender
    sender = {"email": {"sender": "orders@tests.test"}}
    tenants = write("tenants.json", [{"tenant_id": "gamma", "name": "Gamma", "slug": "gamma-co", "settings": sender},
                                     {"tenant_id": "delta", "name": "Delta", "settings": sender}])
    keys = os.path.join(TMP, "tenants.key.json")
    given = "nk_admin_" + "g" * 40
    with open(keys, "w") as fh:
        json.dump({"tenants": [{"tenant_id": "gamma", "keys": {"admin": given}}]}, fh)
    users = write("tenants.users.json", [{"tenant_id": "delta", "users": [
        {"username": "boss", "email": "boss@delta.test", "role": "ADMIN"}]}])

    code, out = run(tenants, keys, users)
    assert code == 0, out
    recorded = {e["tenant_id"]: e["keys"] for e in json.load(open(keys))["tenants"]}
    assert recorded["gamma"]["admin"] == given, "a supplied key is never replaced"
    assert set(recorded["gamma"]) == {"admin", "ecom"} and set(recorded["delta"]) == {"admin", "ecom"}, recorded
    assert stat.S_IMODE(os.stat(keys).st_mode) == 0o600
    for tid, ks in recorded.items():
        for scope, plain in ks.items():
            rec = TenantApiKeyDAO.get(TenantApiKey.hash_key(plain))
            assert rec and rec.tenant_id == tid and rec.scope == scope, (tid, scope)
    gamma = users_of("gamma")
    assert set(gamma) == {"yha"}, gamma
    m = gamma["yha"]
    assert (m.role, m.email, m.mfa, m.firstname, m.lastname) == ("SUPER_ADMIN", "ya.nahoana+gamma@gmail.com", "email", "Y.", "A."), vars(m)
    delta = users_of("delta")
    assert set(delta) == {"boss"} and delta["boss"].mfa == "email" and delta["boss"].role == "ADMIN", delta
    assert "nk_" not in out, "keys are never printed"
    print("PASS creates tenants, generates missing keys into the keys JSON, default master user, mfa email")

    before = open(keys).read()
    code, out = run(tenants, keys, users)
    assert code == 0 and open(keys).read() == before, out
    assert "already exists" in out or "skipped" in out
    print("PASS second run changes nothing")

    # no keys file given: the default location is used, created when keys are generated
    other = write("other.json", [{"tenant_id": "omega", "name": "Omega", "settings": sender}])
    target = os.path.join(TMP, "made.key.json")
    code, out = run(other, extra=("--keys-file", target))
    assert code == 0 and os.path.isfile(target), out
    assert set(json.load(open(target))["tenants"][0]["keys"]) == {"admin", "ecom"}
    assert set(users_of("omega")) == {"yha"}
    print("PASS --keys-file creates the keys JSON")

    code, out = run(write("nameless.json", [{"tenant_id": "ghostly"}]))
    assert code == 1 and "No name given" in out and TenantDAO.get("ghostly") is None, out
    print("PASS nameless new tenant refused before any write")

    # two steps: --keys-only records keys with no environment file and writes nothing to AWS; the deploy run then uses them
    two = write("two.json", [{"tenant_id": "sigma", "name": "Sigma", "settings": sender}])
    two_keys = os.path.join(TMP, "two.keys.json")
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = provision_all.main(["--keys-only", "--tenants-file", two, "--keys-file", two_keys])
    assert code == 0 and "nk_" not in out.getvalue(), out.getvalue()
    assert TenantDAO.get("sigma") is None, "--keys-only must not create the tenant"
    first = json.load(open(two_keys))["tenants"][0]["keys"]
    assert set(first) == {"admin", "ecom"} and stat.S_IMODE(os.stat(two_keys).st_mode) == 0o600
    with contextlib.redirect_stdout(io.StringIO()):
        provision_all.main(["--keys-only", "--tenants-file", two, "--keys-file", two_keys])
    assert json.load(open(two_keys))["tenants"][0]["keys"] == first, "a second --keys-only never replaces keys"
    code, out = run(two, two_keys)
    assert code == 0, out
    for scope, plain in first.items():
        rec = TenantApiKeyDAO.get(TenantApiKey.hash_key(plain))
        assert rec and rec.tenant_id == "sigma" and rec.scope == scope
    print("PASS --keys-only generates locally (no AWS), deploy run stores the same keys' hashes")


if __name__ == "__main__":
    main()
    print("\nAll provision_all checks passed.")
