"""
Observability and limits checks (docs/multi-tenancy/PHASE_06_OBSERVABILITY_AND_LIMITS.md, exit criteria).

Offline, on moto. Run directly:

    python3 tests/test_observability.py
"""
import asyncio
import io
import json
import logging
import os
import sys

sys.path.insert(0, ".")
os.environ.setdefault("ROUTE_MANIFEST_PATH", "tests/route_manifest_full.json")
os.environ.update(
    ENVIRONMENT="production", AWS_REGION="ca-central-1", AWS_DEFAULT_REGION="ca-central-1",
    AWS_ACCESS_KEY_ID="testing", AWS_SECRET_ACCESS_KEY="testing", TABLE_PREFIX="nh_test_",
    X_API_KEY_PLATFORM="platform-test-key", SES_SHARED_SENDER="noreply@platform.test",
    ORDER_LINK_TOKEN_SECRET="order-link-master", PAY_LINK_TOKEN_SECRET="pay-link-master",
    LIMIT_ADMIN_REQUESTS_PER_MINUTE="600", LIMIT_ECOM_REQUESTS_PER_MINUTE="300", LIMIT_EMAILS_PER_DAY="500",
)

from moto import mock_aws  # noqa: E402

mock = mock_aws()
mock.start()

import boto3  # noqa: E402

from src.business_logic.tenant.db_setup import DbSetup  # noqa: E402
from quart_app import app  # noqa: E402
from src.dao.tenant.tenant_api_key_dao import TenantApiKeyDAO  # noqa: E402
from src.dao.tenant.tenant_dao import TenantDAO  # noqa: E402
from src.exceptions import TenantMismatchError  # noqa: E402
from src.models.tenant.tenant import Tenant  # noqa: E402
from src.models.tenant.tenant_settings import TenantSettings  # noqa: E402
from src.services.email_service import EmailService  # noqa: E402
from src.services import metrics, structured_logging  # noqa: E402
from src.utils.tenant_context import tenant_scope  # noqa: E402


def base(name, limits=None):
    s = {
        "store": {"name": name, "email": f"hi@{name.lower()}.test",
                  "address": {"street_name": "1 Main St", "city": "Moncton", "state": "NB", "postal_code": "E1C 1A1",
                              "country": "Canada", "latitude": "46.0878", "longitude": "-64.7782"}},
        "tax": {"rate": "0.15"},
        "email": {"sender": f"orders@{name.lower()}.test", "sender_verified": True},     # required: customer mail never uses the shared sender
    }
    if limits:
        s["limits"] = limits
    return s


TENANTS = {
    "busy": base("Busy", {"admin_requests_per_minute": 3, "ecom_requests_per_minute": 2, "emails_per_day": 2,
                                 "staff_emails_per_day": 2, "geocodes_per_day": 2}),
    "calm": base("Calm"),
    "free": base("Free", {"admin_requests_per_minute": 0, "emails_per_day": 0}),
}
T, KEYS = {}, {}
LISTING = "/api/categories/list"


def setup():
    assert not DbSetup.setup_all_tables()["errors"]
    for tid, s in TENANTS.items():
        TenantDAO.create(Tenant(tenant_id=tid, name=tid.upper(), settings=s))
        T[tid] = TenantDAO.get(tid)
        KEYS[(tid, "admin")], _ = TenantApiKeyDAO.issue(tid, "admin", label="test")
        KEYS[(tid, "ecom")], _ = TenantApiKeyDAO.issue(tid, "ecom", label="test")
    ses = boto3.client("ses", region_name="ca-central-1")
    ses.verify_email_identity(EmailAddress="noreply@platform.test")
    for name in ("busy", "calm", "free", "legacy"):
        ses.verify_email_identity(EmailAddress=f"orders@{name}.test")


def get(path, key, headers=None):
    async def go():
        r = await app.test_client().get(path, headers={"X-API-KEY": key, **(headers or {})})
        return r.status_code, r.headers
    return asyncio.run(go())


def captured_metrics():
    buffer = io.StringIO()
    metrics.set_sink(buffer)
    return buffer


def lines(buffer):
    return [json.loads(x) for x in buffer.getvalue().splitlines() if x.strip()]


def check_validation():
    assert TenantSettings.validate(TENANTS["busy"]) == []
    errors = TenantSettings.validate({"limits": {"admin_requests_per_minute": -1, "emails_per_day": "many", "x": 1}},
                                     require_complete=False)
    for path in ("limits.admin_requests_per_minute", "limits.emails_per_day", "limits.x"):
        assert any(e.startswith(path + ":") for e in errors), (path, errors)
    s = TenantSettings.from_dict(TENANTS["busy"])
    assert s.limits.requests_per_minute("admin") == 3 and s.limits.requests_per_minute("ecom") == 2
    assert s.limits.emails_per_day_cap() == 2
    d = TenantSettings.from_dict(TENANTS["calm"])
    assert d.limits.requests_per_minute("admin") == 600 and d.limits.requests_per_minute("ecom") == 300
    assert d.limits.emails_per_day_cap() == 500
    f = TenantSettings.from_dict(TENANTS["free"])  # 0 = no limit
    assert f.limits.requests_per_minute("admin") is None and f.limits.emails_per_day_cap() is None
    assert TenantSettings.from_dict(s.to_dict()).to_dict() == s.to_dict()
    print("PASS check_validation")


def check_default_limits_stored():
    """Limits live in the tenant's settings: fill_defaults stores the platform's, keeps a tenant's own, and the
    scripts do it at creation (see test_provision_tenant) and for older tenants (fill-defaults)."""
    from src.models.tenant.tenant_settings import LimitSettings
    limits = LimitSettings(emails_per_day=50)
    assert limits.fill_defaults() == ["admin_requests_per_minute", "ecom_requests_per_minute", "staff_emails_per_day", "geocodes_per_day"]
    assert limits.to_dict() == {"admin_requests_per_minute": 600, "ecom_requests_per_minute": 300, "emails_per_day": 50,
                                "staff_emails_per_day": 100, "geocodes_per_day": 2000}
    assert limits.fill_defaults() == []  # idempotent
    zero = LimitSettings(admin_requests_per_minute=0)  # 0 is a choice (no limit), not "unset"
    zero.fill_defaults()
    assert zero.admin_requests_per_minute == 0 and zero.requests_per_minute("admin") is None
    # An older tenant with nothing stored: the command fills it, and a second run changes nothing
    sys.path.insert(0, "scripts")
    import tenant_settings as script
    TenantDAO.create(Tenant(tenant_id="legacy", name="Legacy", settings=base("Legacy")))
    tenant = TenantDAO.get_fresh("legacy")
    assert tenant.settings.to_dict().get("limits") in (None, {}), tenant.settings.to_dict().get("limits")
    version = tenant.config_version
    script.cmd_fill_defaults(tenant, None)
    stored = TenantDAO.get_fresh("legacy")
    assert stored.settings.to_dict()["limits"] == LimitSettings.platform_defaults()
    script.cmd_fill_defaults(stored, None)
    assert TenantDAO.get_fresh("legacy").config_version == stored.config_version, "second run wrote nothing"
    assert stored.config_version > version
    print("PASS check_default_limits_stored")


def check_logs():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    root = logging.getLogger("obs_test")
    root.propagate = False
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    structured_logging.install(root)
    rid = structured_logging.begin_request(None, "admin")
    with tenant_scope(T["busy"]):
        root.error("denied key nk_admin_%s and Authorization: Bearer abcdefghijklmnop1234 X-API-KEY: sekret123", "a" * 40)
    root.info("outside any tenant")
    first, second = [json.loads(x) for x in stream.getvalue().splitlines()]
    assert first["tenant_id"] == "busy" and first["api_scope"] == "admin" and first["request_id"] == rid
    assert first["level"] == "ERROR" and "timestamp" in first and first["logger"] == "obs_test"
    text = first["message"]
    assert "aaaaaaaa" not in text and "abcdefghijklmnop" not in text and "sekret123" not in text, text
    assert text.count("[hidden]") == 3, text
    assert second["tenant_id"] == "-" and second["request_id"] == rid
    print("PASS check_logs")


def check_metrics_format():
    buffer = captured_metrics()
    with tenant_scope(T["busy"]):
        metrics.emit("OrdersCreated")
        metrics.emit("Latency", 12.5, "Milliseconds")
    metrics.emit("Requests", tenant_id="calm")
    a, b, c = lines(buffer)
    assert a["TenantId"] == "busy" and a["OrdersCreated"] == 1
    cw = a["_aws"]["CloudWatchMetrics"][0]
    assert cw["Namespace"] == "Nahoana/TenantDb" and cw["Dimensions"] == [["TenantId"], []]
    assert cw["Metrics"] == [{"Name": "OrdersCreated", "Unit": "Count"}]
    assert b["Latency"] == 12.5 and b["_aws"]["CloudWatchMetrics"][0]["Metrics"][0]["Unit"] == "Milliseconds"
    assert c["TenantId"] == "calm"
    metrics.emit("Requests")  # no tenant: the platform
    assert lines(buffer)[-1]["TenantId"] == "platform"
    print("PASS check_metrics_format")


def check_request_limits():
    buffer = captured_metrics()
    statuses = [get(LISTING, KEYS[("busy", "admin")])[0] for _ in range(5)]
    assert statuses == [200, 200, 200, 429, 429], statuses
    status, headers = get(LISTING, KEYS[("busy", "admin")])
    assert status == 429 and 0 < int(headers["Retry-After"]) <= 60
    # Another tenant is untouched by busy's traffic, and busy's ecom bucket is separate from its admin one
    assert all(get(LISTING, KEYS[("calm", "admin")])[0] == 200 for _ in range(6))
    assert get(LISTING, KEYS[("busy", "ecom")])[0] != 429
    # A tenant with 0 (unlimited) is never limited
    assert all(get(LISTING, KEYS[("free", "admin")])[0] == 200 for _ in range(8))
    # The health check and platform calls are not counted
    for _ in range(10):
        assert get("/api/health", KEYS[("busy", "admin")])[0] == 200
    # Metrics: per tenant
    seen = lines(buffer)
    limited = [x for x in seen if "RateLimited" in x]
    assert len(limited) == 3 and {x["TenantId"] for x in limited} == {"busy"}
    requests = [x for x in seen if "Requests" in x]
    assert {x["TenantId"] for x in requests} >= {"busy", "calm", "free"}
    assert any("Latency" in x and x["TenantId"] == "calm" for x in seen)
    print("PASS check_request_limits")


def check_request_id():
    status, headers = get(LISTING, KEYS[("calm", "admin")], {"X-Request-Id": "trace-abc-12345"})
    assert headers["X-Request-Id"] == "trace-abc-12345"
    status, headers = get(LISTING, KEYS[("calm", "admin")], {"X-Request-Id": "bad id with spaces"})
    assert headers["X-Request-Id"] != "bad id with spaces" and len(headers["X-Request-Id"]) == 16
    status, headers = get(LISTING, "wrong-key")  # even a refusal carries one
    assert status == 401 and headers["X-Request-Id"]
    print("PASS check_request_id")


def check_email_cap():
    buffer = captured_metrics()
    with tenant_scope(T["busy"]):
        svc = EmailService()
        results = [svc.send_email("x@example.test", "s", "b")["success"] for _ in range(4)]
        assert results == [True, True, False, False], results
        capped = svc.send_email("x@example.test", "s", "b")
        assert capped["success"] is False and "limit" in capped["error"]
        # Sign-in emails are never capped
        assert svc.send_email("x@example.test", "otp", "123456", capped=False)["success"] is True
    with tenant_scope(T["calm"]):
        assert all(EmailService().send_email("x@example.test", "s", "b")["success"] for _ in range(3))
    with tenant_scope(T["free"]):
        assert all(EmailService().send_email("x@example.test", "s", "b")["success"] for _ in range(5))
    seen = lines(buffer)
    assert sum(1 for x in seen if "EmailsCapped" in x and x["TenantId"] == "busy") == 3
    assert sum(1 for x in seen if "EmailsSent" in x and x["TenantId"] == "busy") == 3  # two counted + the sign-in one
    assert not any("EmailsCapped" in x and x["TenantId"] != "busy" for x in seen)
    print("PASS check_email_cap")


def check_staff_email_and_geocode_caps():
    import asyncio
    from unittest import mock as umock
    from src.services import address_calc
    with tenant_scope(T["busy"]):
        svc = EmailService()
        staff = [svc.send_email("x@example.test", "otp", "1", capped=False, staff=True)["success"] for _ in range(4)]
        assert staff == [True, True, False, False], staff
        # the customer allowance is counted apart: staff sends did not use it up (busy's own cap was used earlier)
        def fake_fetch(*a, **k):
            return [{"lat": "46.1", "lon": "-64.8"}]
        with umock.patch.object(address_calc, "_fetch_json", fake_fetch):
            ok = [asyncio.run(address_calc.geocode_address({"town": "Moncton"})) for _ in range(2)]
            assert ok == [(46.1, -64.8)] * 2
            try:
                asyncio.run(address_calc.geocode_address({"town": "Moncton"}))
                raise AssertionError("third lookup should be refused")
            except ValueError as e:
                assert "limit" in str(e)
    with tenant_scope(T["calm"]):  # platform default (2000): never reached here
        with umock.patch.object(address_calc, "_fetch_json", fake_fetch):
            assert asyncio.run(address_calc.geocode_address({"town": "Moncton"})) == (46.1, -64.8)
    print("PASS check_staff_email_and_geocode_caps")


def check_tenant_mismatch_alert():
    buffer = captured_metrics()
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    log = logging.getLogger("tenant_mismatch")
    log.addHandler(handler)
    # A planted record of another tenant, read as `busy`, through the real ownership check
    from src.models.customer.client import Client
    from src.services.dynamodb_service import check_tenant_items
    with tenant_scope(T["busy"]):
        try:
            check_tenant_items(Client, [{"client_id": "c1", "tenant_id": "calm"}])
            raise AssertionError("a record of another tenant must be refused")
        except TenantMismatchError:
            pass
    log.removeHandler(handler)
    alerts = [x for x in lines(buffer) if "TenantMismatch" in x]
    assert alerts and alerts[0]["TenantId"] == "busy", alerts
    assert "[tenant_mismatch]" in stream.getvalue()
    print("PASS check_tenant_mismatch_alert")


def check_alarm_template():
    text = open("deploy/cloudwatch/alarms.yaml").read()
    for name in ("TenantMismatch", "Errors", "EmailsFailed", "RateLimited"):
        assert name in text, name
    assert "Nahoana/TenantDb" in text
    print("PASS check_alarm_template")


if __name__ == "__main__":
    setup()
    logging.getLogger().setLevel(logging.ERROR)  # the JSON request logs would bury the PASS lines
    check_validation()
    check_default_limits_stored()
    check_logs()
    check_metrics_format()
    check_request_limits()
    check_request_id()
    check_email_cap()
    check_staff_email_and_geocode_caps()
    check_tenant_mismatch_alert()
    check_alarm_template()
    print("\nAll observability checks passed.")
