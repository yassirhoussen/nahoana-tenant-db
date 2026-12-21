"""
Tenant branding checks (docs/ADMIN_CONSOLE_BRANDING_CUSTOMIZATION_REQUEST.md).

Branding is its own record per tenant (TenantBranding); only an operator writes it, with scripts/tenant_branding.py;
it travels with `GET /api/tenants/current`, and before sign-in `GET /api/tenants/public/<slug>` shows it only when the
tenant's `public_mode` is `full`.

Offline, on moto (requirements-dev.txt). Run directly:

    python3 tests/test_tenant_branding.py
"""
import asyncio
import importlib.util
import json
import os
import sys
import tempfile

sys.path.insert(0, ".")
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
    SES_SHARED_SENDER="noreply@platform.test",
    ORDER_LINK_TOKEN_SECRET="order-link-test-secret",
)

from moto import mock_aws  # noqa: E402

mock = mock_aws()
mock.start()

import boto3  # noqa: E402

from quart_app import app  # noqa: E402
from src.business_logic.tenant.branding_logic import BrandingLogic  # noqa: E402
from src.business_logic.tenant.db_setup import DbSetup  # noqa: E402
from src.config.tenant_settings import get_branding  # noqa: E402
from src.dao.tenant.tenant_api_key_dao import TenantApiKeyDAO  # noqa: E402
from src.dao.tenant.tenant_branding_dao import TenantBrandingDAO  # noqa: E402
from src.dao.tenant.tenant_dao import TenantDAO  # noqa: E402
from src.dao.tenant.tenant_slug_dao import TenantSlugDAO  # noqa: E402
from src.exceptions import ValidationFailed  # noqa: E402
from src.models.tenant.tenant import Tenant, TenantStatus  # noqa: E402
from src.models.tenant.tenant_branding import TenantBranding  # noqa: E402
from src.models.tenant.tenant_settings import TenantSettings  # noqa: E402
from src.utils.tenant_context import tenant_scope  # noqa: E402

CONSOLE = "console-test-key"
KEYS = {}
_ip = [0]


def STORE(tid):
    return {"store": {"name": f"Tenant {tid.upper()}", "email": f"hi@{tid}.test", "phone": "+1-506-555-0100",
                      "address": {"street_name": "1 Main St", "city": "Moncton", "state": "", "postal_code": "X0X 0X0",
                                  "country": "Canada", "latitude": "46.0878", "longitude": "-64.7782"}}}


def setup():
    assert not DbSetup.setup_all_tables()["errors"]
    for tid in ("a", "b"):
        TenantDAO.create(Tenant(tenant_id=tid, name=f"Tenant {tid.upper()}", settings=TenantSettings.from_dict(STORE(tid)), slug=tid))
        TenantSlugDAO.claim(tid, tid)
        KEYS[tid], _ = TenantApiKeyDAO.issue(tid, "admin", label="test")


async def _open(method, path, key, json_body=None):
    _ip[0] += 1
    headers = {"X-API-KEY": key, "X-Client-IP": f"10.2.{_ip[0] // 250}.{_ip[0] % 250}"}
    response = await app.test_client().open(path, method=method, headers=headers, json=json_body)
    return response.status_code, await response.get_json(), response.headers


def call(method, path, key=CONSOLE, json_body=None):
    status, body, headers = asyncio.run(_open(method, path, key, json_body))
    return status, body, headers


def fresh(tid):
    return TenantDAO.get_fresh(tid)


def apply(tid, changes, **kw):
    tenant = fresh(tid)
    with tenant_scope(tenant):
        return BrandingLogic.apply(tenant, changes, **kw)


def info(tid):
    with tenant_scope(fresh(tid)):
        return BrandingLogic.for_tenant_info()


def public(tid):
    with tenant_scope(fresh(tid)):
        return BrandingLogic.for_public()


def audit_rows():
    table = boto3.resource("dynamodb", region_name="ca-central-1").Table("nh_test_PlatformAuditEvents")
    return [r for r in table.scan()["Items"] if r.get("event_type") == "tenant_settings_changed" and r.get("target_type") == "branding"]


def check_defaults_without_a_record():
    got = info("a")
    assert got["branding_customized"] is False and got["public_mode"] == "generic", got
    assert got["branding"] == {"primary_color": "#b5581a", "light_color": "#fdf0e4", "background_color": "#fdf6ee"}, got
    assert public("a") == {"branding": None, "public_mode": "generic"}
    with tenant_scope(fresh("a")):
        assert get_branding()["primary_color"] == "#b5581a" and get_branding()["logo_url"] == ""
    print("PASS check_defaults_without_a_record")


def check_write_validates_then_writes_one_transaction():
    before = fresh("a").config_version
    rows = len(audit_rows())
    bad = {"primary_color": "red", "logo_url": "ftp://x", "font": "comic-sans", "nonsense": 1, "preset": "Bad Preset!",
           "tagline": "<b>x</b>"}
    try:
        apply("a", bad)
        raise AssertionError("invalid branding was accepted")
    except ValidationFailed as e:
        for field in bad:
            assert f"branding.{field}:" in e.message, (field, e.message)
    assert fresh("a").config_version == before and len(audit_rows()) == rows, "a refused write must change nothing"
    try:
        apply("a", {"primary_color": None})
        raise AssertionError("a colour with a default was cleared")
    except ValidationFailed:
        pass

    record, changed = apply("a", {"primary_color": "#112233", "logo_url": "https://a.example.test/logo.png",
                                  "sidebar_color": "#000000", "font": "inter", "preset": "harbour-1"})
    assert set(changed) == {"primary_color", "logo_url", "sidebar_color", "font", "preset"}, changed
    got = info("a")
    assert got["branding_customized"] is True and got["branding"]["primary_color"] == "#112233", got
    assert got["branding"]["sidebar_color"] == "#000000" and got["branding"]["font"] == "inter"
    assert "public_mode" not in got["branding"] and got["public_mode"] == "generic"
    assert fresh("a").config_version == before + 1, "the write must bump config_version so the console refetches"
    events = audit_rows()
    assert len(events) == rows + 1
    newest = max(events, key=lambda r: r["event_id"])
    assert newest["target_id"] == "a" and any(c["field"] == "primary_color" and c["new"] == "#112233" for c in newest["changes"]), newest
    # emails read the same record, six fields only
    with tenant_scope(fresh("a")):
        assert get_branding()["primary_color"] == "#112233" and get_branding()["logo_url"] == "https://a.example.test/logo.png"
        assert "sidebar_color" not in get_branding()
    # a no-op write changes nothing
    version = fresh("a").config_version
    assert apply("a", {"primary_color": "#112233"})[1] == []
    assert fresh("a").config_version == version and len(audit_rows()) == rows + 1
    print("PASS check_write_validates_then_writes_one_transaction")


def check_public_mode():
    assert public("a") == {"branding": None, "public_mode": "generic"}, "generic shows nothing before sign-in"
    apply("a", {"public_mode": "full"})
    shown = public("a")
    assert shown["public_mode"] == "full" and shown["branding"]["primary_color"] == "#112233", shown
    # only changing public_mode on a fresh tenant does not mark it customized
    apply("b", {"public_mode": "full"})
    assert info("b")["branding_customized"] is False, "public_mode alone is not a chosen look"
    assert apply("b", {"public_mode": "bogus"} if False else {"public_mode": "generic"})[1] == ["public_mode"]
    try:
        apply("b", {"public_mode": "everyone"})
        raise AssertionError("an unknown public_mode was accepted")
    except ValidationFailed:
        pass
    print("PASS check_public_mode")


def check_http():
    status, body, headers = call("GET", "/api/tenants/public/a")
    assert status == 200 and body["data"]["public_mode"] == "full" and body["data"]["branding"]["primary_color"] == "#112233", body
    assert body["data"]["config_version"] == fresh("a").config_version
    status, body, headers = call("GET", "/api/tenants/public/b")
    assert status == 200 and body["data"] == {**body["data"], "branding": None, "public_mode": "generic"}, body
    status, body, _ = call("GET", "/api/tenants/public/nope")
    assert status == 404
    status, body, headers = call("GET", "/api/tenants/current", KEYS["a"])
    data = body["data"]
    assert status == 200 and data["branding_customized"] is True and data["branding"]["primary_color"] == "#112233", body
    assert data["public_mode"] == "full" and int(headers["X-Tenant-Config-Version"]) == data["config_version"]
    other = call("GET", "/api/tenants/current", KEYS["b"])[1]["data"]
    assert other["branding"].get("primary_color") == "#b5581a" and other["branding_customized"] is False, other
    # a tenant cannot write its own branding: there is no such route
    for method in ("PUT", "POST", "PATCH"):
        status, _, _ = call(method, "/api/tenants/current/branding", KEYS["a"], {"primary_color": "#ffffff"})
        assert status in (404, 405), (method, status)
    assert info("a")["branding"]["primary_color"] == "#112233"
    # a suspended tenant looks like an unknown one before sign-in
    suspended = fresh("b")
    suspended.status = TenantStatus.SUSPENDED
    TenantDAO.save(suspended)
    assert call("GET", "/api/tenants/public/b")[0] == 404
    reactivated = fresh("b")
    reactivated.status = TenantStatus.ACTIVE
    TenantDAO.save(reactivated)
    print("PASS check_http")


def check_tenants_are_isolated():
    with tenant_scope(fresh("b")):
        assert BrandingLogic.current().primary_color == "#b5581a"
        assert TenantBrandingDAO.get({"branding_id": TenantBranding.ROW_ID}) is not None, "b has its own row"
    print("PASS check_tenants_are_isolated")


def check_clear_and_script():
    record, _ = apply("a", {}, reset=True)
    got = info("a")
    assert got["branding_customized"] is False and got["public_mode"] == "full", got
    assert got["branding"] == {"primary_color": "#b5581a", "light_color": "#fdf0e4", "background_color": "#fdf6ee"}, got

    spec = importlib.util.spec_from_file_location("tenant_branding_script", "scripts/tenant_branding.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    with tempfile.NamedTemporaryFile("w", suffix=".env", delete=False) as env:
        env.write("ENVIRONMENT=production\nTABLE_PREFIX=nh_test_\nAWS_REGION=ca-central-1\n")
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as good:
        json.dump({"primary_color": "#abcdef", "tagline": "Fresh daily", "favicon_url": None}, good)
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as bad:
        json.dump({"primary_color": "nope"}, bad)
    base = ["--env-file", env.name, "--tenant", "a", "--yes"]
    version = fresh("a").config_version
    try:
        script.main([*base, "set", "--file", bad.name])
        raise AssertionError("the script accepted an invalid colour")
    except SystemExit as e:
        assert "primary_color" in str(e.code), e.code
    assert fresh("a").config_version == version
    assert script.main([*base, "set", "--file", good.name, "--public-mode", "generic"]) == 0
    got = info("a")
    assert got["branding"]["primary_color"] == "#abcdef" and got["branding"]["tagline"] == "Fresh daily", got
    assert got["branding_customized"] is True and got["public_mode"] == "generic"
    assert script.main([*base, "show"]) == 0
    try:
        script.main(["--env-file", env.name, "--tenant", "nobody", "--yes", "show"])
        raise AssertionError("an unknown tenant was accepted")
    except SystemExit:
        pass
    assert script.main([*base, "clear"]) == 0 and info("a")["branding_customized"] is False
    print("PASS check_clear_and_script")


def check_branding_is_not_a_settings_section():
    assert "branding" not in TenantSettings.SECTIONS
    errors = TenantSettings.validate({"branding": {"primary_color": "#ffffff"}}, require_complete=False)
    assert errors == ["branding: unknown setting"], errors
    print("PASS check_branding_is_not_a_settings_section")


def check_offboarding_covers_branding():
    assert TenantBranding in DbSetup.tenant_tables(), "export and delete walk tenant_tables()"
    print("PASS check_offboarding_covers_branding")


if __name__ == "__main__":
    try:
        setup()
        check_defaults_without_a_record()
        check_write_validates_then_writes_one_transaction()
        check_public_mode()
        check_http()
        check_tenants_are_isolated()
        check_clear_and_script()
        check_branding_is_not_a_settings_section()
        check_offboarding_covers_branding()
        print("\nAll tenant branding checks passed.")
    finally:
        mock.stop()
