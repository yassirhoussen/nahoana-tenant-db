"""
Rehearsal of the end-to-end scenarios (scripts/e2e) against the real app, offline (moto, in-process): the three example
tenants are created with their real settings, then every phase runs for each of them. A step whose expectation is wrong,
or an answer that changed, fails here instead of during the run against the test function.

    python3 tests/test_e2e_scenarios.py [tenant ...] [--write DIR]       # default: all three, nothing written

--write DIR also writes the transcript, report and .http files (what scripts/e2e/run.py writes), to look at them.
Emails and geocoding are faked; the pay-link secret is set so that part of the scenarios runs too.
"""
import asyncio
import os
import sys

sys.path.insert(0, ".")
os.environ.pop("ROUTE_MANIFEST_PATH", None)
os.environ.update(
    ENVIRONMENT="production", AWS_REGION="ca-central-1", AWS_DEFAULT_REGION="ca-central-1",
    AWS_ACCESS_KEY_ID="testing", AWS_SECRET_ACCESS_KEY="testing", TABLE_PREFIX="nh_test_",
    X_API_KEY_PLATFORM="platform-test-key", X_API_KEY_CONSOLE="console-test-key",
    STAFF_RESET_LIMIT="100", STAFF_FORGOT_MIN_SECONDS="0", ORDER_LINK_TOKEN_SECRET="order-link-test-secret", PAY_LINK_TOKEN_SECRET="pay-link-test-secret",
)

from moto import mock_aws  # noqa: E402

mock = mock_aws()
mock.start()

from src.business_logic.tenant.db_setup import DbSetup  # noqa: E402
from quart_app import app  # noqa: E402
from scripts.e2e.tenants import TENANTS  # noqa: E402
from scripts.e2e.run import TENANT_IDS, run_tenant  # noqa: E402
from src.business_logic.sales import delivery_logic
from src.business_logic.catalog import market_logic  # noqa: E402
from src.dao.tenant.tenant_api_key_dao import TenantApiKeyDAO  # noqa: E402
from src.dao.tenant.tenant_dao import TenantDAO  # noqa: E402
from src.dao.tenant.tenant_slug_dao import TenantSlugDAO  # noqa: E402
from src.models.tenant.tenant import Tenant  # noqa: E402
from src.models.tenant.tenant_settings import TenantSettings  # noqa: E402
from src.services import email_service, staff_email  # noqa: E402


class FakeEmail:
    sent = []

    def send_email(self, to_address, subject, body_text, body_html=None, **_):
        FakeEmail.sent.append(body_text)


staff_email.EmailService = FakeEmail
email_service.EmailService = FakeEmail


async def fake_geocode(address):
    return 46.09, -64.78


market_logic.geocode_address = fake_geocode
delivery_logic.geocode_address = fake_geocode

_counter = [0]


def transport(method, path, headers, body):
    """The in-process stand-in for HttpTransport."""
    _counter[0] += 1

    async def go():
        sent = {**headers, "X-Client-IP": f"10.9.{_counter[0] // 250}.{_counter[0] % 250}"}
        kwargs = {"json": body} if body is not None else {}
        response = await app.test_client().open(path, method=method, headers=sent, **kwargs)
        try:
            data = await response.get_json()
        except Exception:  # noqa: BLE001
            data = None
        return response.status_code, data, {k.lower(): v for k, v in response.headers.items()}

    return asyncio.run(go())


PASSWORD = "Correct-horse-9x"
CONSOLE = "console-test-key"


def staff_for(tenant, slug, admin_key):
    """The owner, manager and viewer of the tenant, each with a password (the same reset flow a real user follows)."""
    import re
    staff = {}
    for role, name in (("owner", "ADMIN"), ("manager", "MANAGER"), ("viewer", "VIEWER")):
        username = f"{tenant}-{role}"
        status, body, _ = transport("POST", "/api/users/create", {"X-API-KEY": admin_key, "Content-Type": "application/json"},
                                 {"username": username, "email": f"{role}@{tenant}.example.test", "role": name, "mfa": "none"})
        assert status == 201, body
        code = re.search(r"reset_code=([^&\s\"]+)", FakeEmail.sent[-1]).group(1)
        status, body, _ = transport("POST", "/api/users/reset-password", {"X-API-KEY": CONSOLE, "Content-Type": "application/json"},
                                 {"tenant_slug": slug, "username": username, "reset_code": code, "new_password": PASSWORD})
        assert status == 200, body
        staff[role] = (slug, username, PASSWORD)
    return staff


def provision():
    assert not DbSetup.setup_all_tables()["errors"]
    keys = {}
    for t in TENANTS:
        TenantDAO.create(Tenant(tenant_id=t["tenant_id"], name=t["name"], slug=t["slug"], settings=TenantSettings.from_dict(t["settings"])))
        assert TenantSlugDAO.claim(t["slug"], t["tenant_id"])
        keys[t["tenant_id"]] = {"admin": TenantApiKeyDAO.issue(t["tenant_id"], "admin", label="e2e")[0],
                                "ecom": TenantApiKeyDAO.issue(t["tenant_id"], "ecom", label="e2e")[0]}
    return keys


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = None
    if "--write" in sys.argv:
        out = sys.argv[sys.argv.index("--write") + 1]
        args = [a for a in args if a != out]
    wanted = args or list(TENANT_IDS)
    keys = provision()
    bad = []
    for tenant in wanted:
        other = TENANT_IDS[(TENANT_IDS.index(tenant) + 1) % len(TENANT_IDS)]
        slug = next(t["slug"] for t in TENANTS if t["tenant_id"] == tenant)
        run = run_tenant(tenant, "http://rehearsal.local", {**keys[tenant], "other": keys[other]["admin"], "console": CONSOLE}, transport,
                         os.path.join(out, tenant) if out else None, quiet="--quiet" in sys.argv, staff=staff_for(tenant, slug, keys[tenant]["admin"]))
        total, passed, failed = run.counts()
        print(f"\n{tenant}: {passed}/{total} as expected")
        for step in failed:
            bad.append(f"{tenant} {step['id']} {step['title']}: {'; '.join(step['problems'])}")
            print(f"   FAIL {step['id']} {step['title']}: {'; '.join(step['problems'])}")
    assert not bad, "\n" + "\n".join(bad)
    print("\nAll end-to-end scenario checks passed.")
