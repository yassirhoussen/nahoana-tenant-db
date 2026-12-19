"""
Markets on BaseHandler (src/handlers/market_management.py), against the REAL route manifest.

Offline, on moto (requirements-dev.txt); geocoding is replaced by a counting fake. Run directly:

    python3 tests/test_market_handler.py

Covers: create (one object, an all-or-nothing array), validation of the typed nested fields, geocoding on create and
only when an address changes, update (partial, messages, cross-field rules), list / search / filter / sort / paging,
`/active` and `/available-dates` (cutoff, excluded and extra dates, live messages), roles, the storefront key and
tenant isolation.
"""
import asyncio
import os
import re
import sys
from datetime import datetime, timedelta

sys.path.insert(0, ".")
os.environ.pop("ROUTE_MANIFEST_PATH", None)        # this suite is about the real manifest
os.environ.update(
    ENVIRONMENT="production", AWS_REGION="ca-central-1", AWS_DEFAULT_REGION="ca-central-1",
    AWS_ACCESS_KEY_ID="testing", AWS_SECRET_ACCESS_KEY="testing", TABLE_PREFIX="nh_test_",
    X_API_KEY_PLATFORM="platform-test-key", X_API_KEY_CONSOLE="console-test-key",
    STAFF_RESET_LIMIT="100", STAFF_FORGOT_MIN_SECONDS="0", ORDER_LINK_TOKEN_SECRET="order-link-test-secret",
)

from moto import mock_aws  # noqa: E402

mock = mock_aws()
mock.start()

from src.business_logic.tenant.db_setup import DbSetup  # noqa: E402
from quart_app import app  # noqa: E402
from src.config.config import config  # noqa: E402
from src.core import base_dao  # noqa: E402
from src.dao.tenant.tenant_api_key_dao import TenantApiKeyDAO  # noqa: E402
from src.dao.tenant.tenant_dao import TenantDAO  # noqa: E402
from src.dao.tenant.tenant_slug_dao import TenantSlugDAO  # noqa: E402
from src.exceptions import RouteManifestError  # noqa: E402
from src.models.tenant.tenant import Tenant  # noqa: E402
from src.models.tenant.tenant_settings import TenantSettings  # noqa: E402
from src.business_logic.catalog import market_logic  # noqa: E402
from src.services import cache as cache_module, staff_email  # noqa: E402
from src.services.active_sessions import ActiveSessions  # noqa: E402
from src.core.api.route_registry import RouteRegistry  # noqa: E402
from src.utils.tenant_context import tenant_scope  # noqa: E402

CONSOLE = "console-test-key"
PASSWORD = "Correct-horse-1"
KEYS, ECOM = {}, {}
_ip = [0]


class FakeEmail:
    sent = []

    def send_email(self, to_address, subject, body_text, body_html=None, **_):
        FakeEmail.sent.append({"to": to_address, "subject": subject, "text": body_text})


staff_email.EmailService = FakeEmail


async def _open(method, path, key, json=None, token=None, raw=None):
    _ip[0] += 1
    headers = {"X-API-KEY": key, "X-Client-IP": f"10.2.{_ip[0] // 250}.{_ip[0] % 250}"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    kwargs = {"data": raw, "headers": {**headers, "Content-Type": "application/json"}} if raw is not None else {"json": json, "headers": headers}
    response = await app.test_client().open(path, method=method, **kwargs)
    return response.status_code, await response.get_json(), response.headers


def call(method, path, key, json=None, token=None, raw=None):
    status, body, _ = asyncio.run(_open(method, path, key, json, token, raw))
    assert isinstance(body, dict) and "message" in body and "data" in body, (method, path, status, body)
    return status, body


def staff(method, path, token, json=None):
    return call(method, path, CONSOLE, json, token)


def last_code(pattern):
    match = re.search(pattern, FakeEmail.sent[-1]["text"])
    assert match, FakeEmail.sent[-1]["text"]
    return match.group(1)


def setup():
    assert not DbSetup.setup_all_tables()["errors"]
    for tid in ("a", "b"):
        TenantDAO.create(Tenant(tenant_id=tid, name=f"Tenant {tid.upper()}", settings=TenantSettings.from_dict({"store": {
            "name": f"Tenant {tid.upper()}", "email": f"hello@{tid}.example.test", "phone": "+1-506-555-0100",
            "address": {"street_name": "1 Test St", "city": "Moncton", "state": "NB", "postal_code": "E1C 0A1",
                        "country": "Canada", "latitude": 46.09, "longitude": -64.78}}})))
        assert TenantSlugDAO.claim(tid, tid)
        KEYS[tid], _ = TenantApiKeyDAO.issue(tid, "admin", label="test")
        ECOM[tid], _ = TenantApiKeyDAO.issue(tid, "ecom", label="shop")


def session_for(tenant, username, role):
    status, body = call("POST", "/api/users/create", KEYS[tenant],
                        {"username": username, "email": f"{username}@{tenant}.example.test", "role": role, "mfa": "none"})
    assert status == 201, body
    status, _ = call("POST", "/api/users/reset-password", CONSOLE, {
        "tenant_slug": tenant, "username": username, "reset_code": last_code(r"reset_code=([^&\s\"]+)"), "new_password": PASSWORD})
    assert status == 200
    status, body = call("POST", "/api/users/login", CONSOLE, {"tenant_slug": tenant, "username": username, "password": PASSWORD})
    assert status == 200, body
    return body["data"]["access_token"]


def set_feature(tenant, flag):
    with tenant_scope(TenantDAO.get(tenant)):
        record = TenantDAO.get_fresh(tenant)
        record.settings.features.sort_order = flag
        TenantDAO.save(record)


def make(tenant_key, **fields):
    status, body = call("POST", "/api/categories/create", tenant_key, {"name": "x", **fields})
    assert status == 201, body
    return body["data"]


def names(body):
    return [c["name"] for c in body["data"]]


# ------------------------------------------------------------------------------------------------ checks

GEOCODED = []


async def fake_geocode(address):
    GEOCODED.append(dict(address))
    return 46.0878, -64.7782


market_logic.geocode_address = fake_geocode


def mk(**over):
    data = {"name": "Boyce Market", "start_date": "2026-05-01", "end_date": "2026-10-31", "operation_days": [5],
            "hours": "7:30am - 1:00pm",
            "location": {"civic_number": "665", "street_name": "George St", "town": "Fredericton", "province": "NB",
                         "postal_code": "E3B 1K4", "country": "Canada"}}
    data.update(over)
    return data


def make(key, **over):
    status, body = call("POST", "/api/markets/create", key, mk(**over))
    assert status == 201, body
    return body["data"]


def check_create_and_geocoding():
    A = KEYS["a"]
    GEOCODED.clear()
    status, body = call("POST", "/api/markets/create", A, mk(status="active", market_type="seasonal", cutoff_day=4, cutoff_hour=18))
    assert status == 201, body
    m = body["data"]
    assert m["status"] == "Active", "any letter case is stored as Active / Inactive"
    assert m["location"]["latitude"] and m["location"]["geocode_source"] == "nominatim" and len(GEOCODED) == 1, m["location"]
    assert "tenant_id" not in m and m["extra_dates"] == [] and m["messages"] == [] and m["notes"] == []
    mid = m["market_id"]
    # coordinates sent by the caller are kept, nothing geocoded
    GEOCODED.clear()
    given = make(A, name="Given", location={**mk()["location"], "latitude": 45.5, "longitude": "-66.1"})
    assert given["location"]["geocode_source"] == "payload" and not GEOCODED
    for prefix in ("/api/markets", "/api/v1/markets"):
        got = call("GET", f"{prefix}/id/{mid}", A)[1]["data"]
        assert {k: v for k, v in got.items() if k != "location"} == {k: v for k, v in m.items() if k != "location"}, (got, m)
        assert str(got["location"]["latitude"]) == str(m["location"]["latitude"]), "numbers come back as the same value"
    assert call("GET", "/api/markets/id/markets_000000000000", A)[0] == 404
    # an array: all or nothing, answers a list
    GEOCODED.clear()
    status, body = call("POST", "/api/markets/create", A, [mk(name="Arr 1"), mk(name="Arr 2")])
    assert status == 201 and [x["name"] for x in body["data"]] == ["Arr 1", "Arr 2"] and len(GEOCODED) == 2, body
    status, body = call("POST", "/api/markets/create", A, [mk(name="Arr 3"), mk(name="")])
    assert status == 400 and any(e["field"].startswith("[1].") for e in body["data"]["errors"]), body
    assert call("GET", "/api/markets/list?q=arr 3", A)[1]["data"] == [], "nothing of a refused array is saved"
    assert call("POST", "/api/markets/create", A, [])[0] == 400
    print("PASS create (case-normalised status, geocoded, payload coordinates kept, all-or-nothing array)")


def check_validation():
    A = KEYS["a"]
    def refuse(over, field=None, text=None):
        status, body = call("POST", "/api/markets/create", A, mk(**over))
        assert status == 400, (over, status, body)
        if field:
            assert any(e["field"] == field for e in body["data"]["errors"]), body
        if text:
            assert text in body["message"], body
    refuse({"bogus": 1}, "bogus")
    refuse({"name": " "}, "name")
    refuse({"start_date": "May 1"}, "start_date")
    refuse({"end_date": "2026-13-45"}, "end_date")
    refuse({"operation_days": [7]}, "operation_days")
    refuse({"operation_days": "6"}, "operation_days")
    refuse({"status": "paused"}, "status")
    refuse({"market_type": "weekly"}, "market_type")
    refuse({"cutoff_hour": 24}, "cutoff_hour")
    refuse({"location": {"town": "X", "planet": "Mars"}}, "location")
    refuse({"location": {"latitude": 95}}, "location")
    refuse({"location": "Fredericton"}, "location")
    refuse({"extra_dates": [{"label": "no date"}]}, "extra_dates")
    refuse({"messages": [{"type": "shout"}]}, "messages")
    refuse({"end_date": "2026-04-01"}, text="end_date must not be before")
    refuse({"cutoff_day": 4}, text="go together")
    body = mk(); del body["location"]
    assert call("POST", "/api/markets/create", A, body)[0] == 400
    assert call("POST", "/api/markets/create", A, None, raw="{bad")[0] == 400
    # null echoes are fine (a console sending a record back)
    assert call("POST", "/api/markets/create", A, mk(hours=None, cutoff_day=None, cutoff_hour=None,
                extra_dates=[{"date": "2026-06-01", "label": None, "hours": None}]))[0] == 201
    print("PASS validation (per-field errors for nested fields, dates, weekdays, enums, cross-field rules, null echoes)")


def check_update():
    A = KEYS["a"]
    m = make(A, name="Updatable")
    mid = m["market_id"]
    GEOCODED.clear()
    status, body = call("PUT", f"/api/markets/update/{mid}", A, {"end_date": "2026-11-30", "hours": "8am", "market_id": mid})
    assert status == 200 and body["data"]["end_date"] == "2026-11-30" and body["data"]["name"] == "Updatable", body
    assert not GEOCODED, "no location sent: nothing geocoded"
    # the same address: coordinates carried forward, no geocoding
    same = call("PUT", f"/api/markets/update/{mid}", A, {"location": {**mk()["location"], "street_name": " george st "}})[1]["data"]["location"]
    assert not GEOCODED and str(same["latitude"]) == str(m["location"]["latitude"]) and same["geocode_source"] == "nominatim", (same, GEOCODED)
    # a changed address is geocoded again
    moved = call("PUT", f"/api/markets/update/{mid}", A, {"location": {**mk()["location"], "street_name": "Queen St"}})[1]["data"]["location"]
    assert len(GEOCODED) == 1 and moved["street_name"] == "Queen St"
    # messages can be updated now (the old handler ignored them)
    status, body = call("POST", f"/api/markets/update/{mid}", A, {"messages": [{"title": "Closed", "type": "alert", "is_active": True}]})
    assert status == 200 and body["data"]["messages"][0]["title"] == "Closed" and body["data"]["messages"][0]["message_id"], body
    # a patch can't leave it inconsistent
    assert call("PUT", f"/api/markets/update/{mid}", A, {"end_date": "2026-01-01"})[0] == 400
    assert call("GET", f"/api/markets/id/{mid}", A)[1]["data"]["end_date"] == "2026-11-30"
    assert call("PUT", f"/api/markets/update/{mid}", A, {"colour": "red"})[0] == 400
    assert call("PUT", f"/api/markets/update/{mid}", A, {})[0] == 400
    assert call("PUT", "/api/markets/update/markets_000000000000", A, {"name": "x"})[0] == 404
    print("PASS update (partial, geocoding only on a changed address, messages, cross-field rules, 404, unknown field)")


def check_list_and_filters():
    B = KEYS["b"]
    make(B, name="Alpha Market", status="Active")
    make(B, name="Beta Market", status="Inactive", market_type="pop-up")
    make(B, name="Gamma", start_date="2026-01-01", end_date="2026-02-01")
    status, body = call("GET", "/api/markets/list", B)
    assert status == 200 and [x["name"] for x in body["data"]] == ["Alpha Market", "Beta Market", "Gamma"], body
    assert [x["name"] for x in call("GET", "/api/markets/list?q=market", B)[1]["data"]] == ["Alpha Market", "Beta Market"]
    assert [x["name"] for x in call("GET", "/api/markets/list?status=Inactive", B)[1]["data"]] == ["Beta Market"]
    assert [x["name"] for x in call("GET", "/api/markets/list?market_type=pop-up", B)[1]["data"]] == ["Beta Market"]
    assert [x["name"] for x in call("GET", "/api/markets/list?sort=start_date&order=asc", B)[1]["data"]][0] == "Gamma"
    status, body = call("GET", "/api/markets/list?limit=2", B)
    assert len(body["data"]) == 2 and body["pagination"]["next_cursor"]
    assert len(call("GET", f"/api/markets/list?limit=2&cursor={body['pagination']['next_cursor']}", B)[1]["data"]) == 1
    assert call("GET", "/api/markets/list?colour=red", B)[0] == 400
    assert [x["name"] for x in call("GET", "/api/markets/status/Active", B)[1]["data"]] == ["Alpha Market", "Gamma"]
    assert call("GET", "/api/markets/status/paused", B)[0] == 400
    print("PASS list (search, filters, sort, paging, unknown filter refused, /status/<value>)")


def check_active_and_available_dates():
    A = KEYS["a"]
    today = datetime.now().date()
    start, end = today - timedelta(days=1), today + timedelta(days=21)
    weekdays = [(today + timedelta(days=i)).weekday() for i in range(1, 8)]
    skipped = (today + timedelta(days=7)).isoformat()
    live = make(A, name="Live Market", start_date=start.isoformat(), end_date=end.isoformat(), operation_days=weekdays[:1],
                excluded_dates=[skipped], extra_dates=[{"date": (today + timedelta(days=3)).isoformat(), "label": "Special"}],
                messages=[{"title": "On", "is_active": True}, {"title": "Off", "is_active": False},
                          {"title": "Future", "is_active": True, "start_date": (today + timedelta(days=5)).isoformat()}])
    make(A, name="Off Market", status="Inactive")
    status, body = call("GET", "/api/markets/active", A)
    assert status == 200 and "Off Market" not in [x["name"] for x in body["data"]], body
    mine = next(x for x in body["data"] if x["name"] == "Live Market")
    kinds = {d["date"]: d["type"] for d in mine["available_dates"]}
    assert kinds.get((today + timedelta(days=3)).isoformat()) == "extra" and skipped not in kinds, kinds
    assert [m["title"] for m in mine["messages"]] == ["On"], "only live messages"
    status, body = call("GET", f"/api/markets/available-dates/{live['market_id']}", A)
    assert status == 200 and body["data"]["market_id"] == live["market_id"] and body["data"]["dates"] == mine["available_dates"], body
    off = next(x for x in call("GET", "/api/markets/list?status=Inactive", A)[1]["data"] if x["name"] == "Off Market")
    status, body = call("GET", f"/api/markets/available-dates/{off['market_id']}", A)
    assert status == 200 and body["data"] == [] and body["message"] == "Market is not active"
    assert call("GET", "/api/markets/available-dates/markets_000000000000", A)[0] == 404
    # a cutoff already passed removes the date
    cut = make(A, name="Cutoff", start_date=today.isoformat(), end_date=today.isoformat(), operation_days=[today.weekday()],
               cutoff_day=today.weekday(), cutoff_hour=0)
    assert call("GET", f"/api/markets/available-dates/{cut['market_id']}", A)[1]["data"]["dates"] == [] or datetime.now().hour == 0
    print("PASS /active and /available-dates (excluded, extra, cutoff, live messages, inactive)")


def check_roles_ecom_and_isolation():
    A, B, E = KEYS["a"], KEYS["b"], ECOM["a"]
    mid = make(A, name="Mine")["market_id"]
    assert call("GET", "/api/markets/list", E)[0] == 200, "the storefront key lists markets"
    for method, path, body in (("GET", f"/api/markets/id/{mid}", None), ("GET", "/api/markets/active", None),
                               ("POST", "/api/markets/create", mk()), ("PUT", f"/api/markets/update/{mid}", {"hours": "x"})):
        assert call(method, path, E, body)[0] == 403, (method, path)
    viewer, manager = (session_for("a", n, r) for n, r in (("mkt-viewer", "VIEWER"), ("mkt-manager", "MANAGER")))
    assert staff("GET", "/api/markets/list", viewer)[0] == 200 and staff("GET", "/api/markets/active", viewer)[0] == 200
    assert staff("GET", f"/api/markets/id/{mid}", viewer)[0] == 200
    assert staff("POST", "/api/markets/create", viewer, mk(name="V"))[0] == 403
    assert staff("PUT", f"/api/markets/update/{mid}", viewer, {"hours": "x"})[0] == 403
    assert staff("POST", "/api/markets/create", manager, mk(name="M"))[0] == 201
    assert staff("PUT", f"/api/markets/update/{mid}", manager, {"hours": "ok"})[0] == 200
    assert asyncio.run(_open("DELETE", f"/api/markets/delete/{mid}", A))[0] in (404, 405), "markets have no delete route"
    assert call("GET", f"/api/markets/id/{mid}", B)[0] == 404
    assert call("PUT", f"/api/markets/update/{mid}", B, {"hours": "hijack"})[0] == 404
    assert call("GET", f"/api/markets/available-dates/{mid}", B)[0] == 404
    assert mid not in [x["market_id"] for x in call("GET", "/api/markets/list", B)[1]["data"]]
    print("PASS roles (VIEWER reads, MANAGER writes), storefront key lists only, tenant isolation")


if __name__ == "__main__":
    setup()
    check_create_and_geocoding()
    check_validation()
    check_update()
    check_list_and_filters()
    check_active_and_available_dates()
    check_roles_ecom_and_isolation()
    print("\nAll market handler checks passed.")
