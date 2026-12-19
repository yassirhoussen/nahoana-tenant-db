"""
The four operations features, offline on moto and against the REAL route manifest:

    python3 tests/test_ops_features.py

  - bulk order status (`PUT /api/orders/bulk-status`): partial success, the single route's rules, roles
  - prep queue (`GET /api/orders/prep-queue`, `PATCH /api/orders/<id>/prep-status`): feature `order_board`, day filter, counts, kitchen marker
  - market business hours (`GET` / `PUT /api/markets/<id>/hours`): validation, open_now, markets' normal update cannot set them
  - waitlist (`POST /api/items/<id>/waitlist`, `GET`, `POST /api/items/<id>/restock-notify`): feature `waitlist`, sold-out rule, one email each
Each ends with roles, the storefront key and tenant isolation.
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

from src.business_logic.catalog.market_hours import MarketHours  # noqa: E402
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
from src.business_logic.customer import waitlist_logic  # noqa: E402
from src.services import cache as cache_module, staff_email  # noqa: E402
from src.services.active_sessions import ActiveSessions  # noqa: E402
from src.core.api.route_registry import RouteRegistry  # noqa: E402
from src.utils.tenant_context import tenant_scope  # noqa: E402
from src.utils.tenant_time import tenant_today  # noqa: E402

CONSOLE = "console-test-key"
PASSWORD = "Correct-horse-1"
KEYS, ECOM = {}, {}
_ip = [0]


class FakeEmail:
    sent = []

    def send_email(self, to_address, subject, body_text, body_html=None, **_):
        FakeEmail.sent.append({"to": to_address, "subject": subject, "text": body_text})
        return {"success": True, "message_id": "fake"}


staff_email.EmailService = FakeEmail
waitlist_logic.EmailService = FakeEmail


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



# ------------------------------------------------------------------------------------------------ helpers

A_TODAY = None


def features(tenant, **flags):
    with tenant_scope(TenantDAO.get(tenant)):
        record = TenantDAO.get_fresh(tenant)
        for name, value in flags.items():
            setattr(record.settings.features, name, value)
        TenantDAO.save(record)
    cache_module.clear()


def new_client(key, tag):
    status, body = call("POST", "/api/clients/create", key, {"first_name": "Ana", "last_name": tag, "email": f"{tag.lower()}@example.test", "phone_number": "5065550199",
        "client_type": "individual", "billing_address": {"civic_number": "1", "street_name": "Test St", "town": "Moncton", "province": "NB", "postal_code": "E1C 0A1", "country": "Canada"}})
    assert status in (200, 201), body
    return body["data"]["client_id"]


def new_item(key, name, qty=None, track=True):
    option = {"name": "Box", "price": "5.00"}
    if track:
        option.update({"track_inventory": True, "initial_quantity": qty or 0})
    status, body = call("POST", "/api/items/create", key, {"name": name, "price": "5.00", "options": [option]})
    assert status == 201, body
    return body["data"]


def new_order(key, client, item, day, status="Confirmed", method="Pickup"):
    status_, body = call("POST", "/api/orders/create", key, {
        "client_id": client, "order_status": status, "delivery_method": method, "delivery_date": day,
        "orderItems": [{"item_id": item["item_id"], "option_id": item["options"][0]["option_id"], "quantity": 2, "price": "5.00"}]})
    assert status_ == 201, body
    return body["data"]["order_id"]


# ------------------------------------------------------------------------------------------------ checks

def check_bulk_status():
    A, B = KEYS["a"], KEYS["b"]
    off = call("PUT", "/api/orders/bulk-status", A, {"order_ids": ["x"], "status": "Canceled"})
    assert off[0] == 403 and off[1]["error_code"] == "FEATURE_DISABLED", "bulk_order_status is off by default"
    features("a", bulk_order_status=True)
    client = new_client(A, "Bulk")
    item = new_item(A, "Bulk item", qty=50)
    day = tenant_today().isoformat()
    one, two, draft = (new_order(A, client, item, day, s) for s in ("Confirmed", "Confirmed", "Draft"))
    status, body = call("PUT", "/api/orders/bulk-status", A, {"order_ids": [one, two, draft, "orders_missing"], "status": "Canceled"})
    assert status == 200, body
    result = body["data"]
    assert sorted(u["order_id"] for u in result["updated"]) == sorted([one, two, draft]), result
    assert [e["order_id"] for e in result["errors"]] == ["orders_missing"] and result["errors"][0]["error"] == "Order not found"
    assert all(call("GET", f"/api/orders/id/{o}", A)[1]["data"]["status"] == "Canceled" for o in (one, two, draft))
    # a transition the single route refuses is refused per order, the rest still go
    fresh_ok, fresh_bad = new_order(A, client, item, day, "Confirmed"), new_order(A, client, item, day, "Draft")
    status, body = call("PUT", "/api/orders/bulk-status", A, {"order_ids": [fresh_ok, fresh_bad], "status": "Payment Received"})
    assert status == 200 and [e["order_id"] for e in body["data"]["errors"]] + [u["order_id"] for u in body["data"]["updated"]] != [], body
    bad = [e for e in body["data"]["errors"] if "Cannot transition" in e["error"]]
    assert fresh_bad in [e["order_id"] for e in body["data"]["errors"]] and bad, body
    # request rules
    assert call("PUT", "/api/orders/bulk-status", A, {"order_ids": [], "status": "Canceled"})[0] == 400
    assert call("PUT", "/api/orders/bulk-status", A, {"order_ids": ["x"], "status": "Nonsense"})[0] == 400
    assert call("PUT", "/api/orders/bulk-status", A, {"order_ids": ["x"] })[0] == 400
    assert call("PUT", "/api/orders/bulk-status", A, {"order_ids": ["x"], "status": "Canceled", "tenant_id": "b"})[0] == 400
    assert call("PUT", "/api/orders/bulk-status", A, {"order_ids": [f"o{i}" for i in range(101)], "status": "Canceled"})[0] == 400, "100 at most"
    assert call("POST", "/api/orders/bulk-status", A, {"order_ids": ["orders_missing"], "status": "Canceled"})[0] == 200, "POST twin"
    # roles, storefront, isolation
    assert call("PUT", "/api/orders/bulk-status", ECOM["a"], {"order_ids": [fresh_ok], "status": "Canceled"})[0] == 403
    viewer, manager = session_for("a", "bulk-viewer", "VIEWER"), session_for("a", "bulk-manager", "MANAGER")
    assert staff("PUT", "/api/orders/bulk-status", viewer, {"order_ids": [fresh_ok], "status": "Canceled"})[0] == 403
    assert staff("PUT", "/api/orders/bulk-status", manager, {"order_ids": [fresh_ok], "status": "Canceled"})[1]["data"]["updated"], "a MANAGER may"
    assert call("PUT", "/api/orders/bulk-status", B, {"order_ids": [fresh_bad], "status": "Canceled"})[0] == 403, "tenant b has bulk_order_status off"
    features("b", bulk_order_status=True)
    other = call("PUT", "/api/orders/bulk-status", B, {"order_ids": [fresh_bad, draft], "status": "Canceled"})[1]["data"]
    assert other["updated"] == [] and len(other["errors"]) == 2, "another tenant's orders are not found"
    print("PASS bulk order status: partial success, flow rules per order, validation, roles, isolation")


def check_prep_queue():
    A, B = KEYS["a"], KEYS["b"]
    day = tenant_today().isoformat()
    tomorrow = (tenant_today() + timedelta(days=1)).isoformat()
    client = new_client(A, "Prep")
    item = new_item(A, "Prep item", qty=50)
    late, early, other_day, draft = (new_order(A, client, item, d, s) for d, s in
                                     ((day + "T15:00", "Confirmed"), (day + "T09:30", "Payment Received"), (tomorrow, "Confirmed"), (day, "Draft")))
    assert call("GET", "/api/orders/prep-queue", A)[0] == 403, "order_board is off"
    assert call("PATCH", f"/api/orders/{late}/prep-status", A, {"prep_status": "ready"})[0] == 403
    features("a", order_board=True)
    status, body = call("GET", f"/api/orders/prep-queue?date={day}", A)
    assert status == 200, body
    queue = body["data"]
    assert queue["date"] == day and [o["order_id"] for o in queue["orders"]] == [early, late], "earliest first; other day and Draft left out"
    assert queue["counts"] == {"pending": 2, "in_prep": 0, "ready": 0}
    line = queue["orders"][0]["items"][0]
    assert line["name"] == "Prep item" and line["option_name"] == "Box" and line["quantity"] == 2 and queue["orders"][0]["client_name"].startswith("Ana")
    assert call("GET", "/api/orders/prep-queue", A)[1]["data"]["date"] == day, "default is today"
    assert [o["order_id"] for o in call("GET", f"/api/orders/prep-queue?date={tomorrow}", A)[1]["data"]["orders"]] == [other_day]
    # the kitchen marker, separate from the sales status
    status, body = call("PATCH", f"/api/orders/{early}/prep-status", A, {"prep_status": "in_prep"})
    assert status == 200 and body["data"]["prep_status"] == "in_prep" and body["data"]["status"] == "Payment Received", body
    assert call("GET", f"/api/orders/id/{early}", A)[1]["data"]["prep_status"] == "in_prep"
    queue = call("GET", f"/api/orders/prep-queue?date={day}", A)[1]["data"]
    assert queue["counts"] == {"pending": 1, "in_prep": 1, "ready": 0}
    only = call("GET", f"/api/orders/prep-queue?date={day}&prep_status=pending", A)[1]["data"]
    assert [o["order_id"] for o in only["orders"]] == [late] and only["counts"]["in_prep"] == 1, "counts ignore the prep_status filter"
    assert call("PUT", f"/api/orders/{early}/prep-status", A, {"prep_status": "pending"})[0] == 200, "a mis-tap can be undone"
    assert call("PATCH", f"/api/orders/{late}/prep-status", A, {"prep_status": "baked"})[0] == 400
    assert call("PATCH", f"/api/orders/{draft}/prep-status", A, {"prep_status": "ready"})[0] == 409, "a Draft is not in the queue"
    assert call("GET", "/api/orders/prep-queue?date=tomorrow", A)[0] == 400
    assert call("GET", "/api/orders/prep-queue?market=m1", A)[0] == 400, "unknown parameter"
    assert call("GET", f"/api/orders/prep-queue?date={day}&delivery_method=delivery", A)[1]["data"]["orders"] == []
    assert len(call("GET", f"/api/orders/prep-queue?date={day}&delivery_method=pickup", A)[1]["data"]["orders"]) == 2
    # roles: a VIEWER (kitchen staff) reads the queue and moves the marker, but cannot move the sales status
    viewer = session_for("a", "prep-viewer", "VIEWER")
    assert staff("GET", f"/api/orders/prep-queue?date={day}", viewer)[0] == 200
    assert staff("PATCH", f"/api/orders/{late}/prep-status", viewer, {"prep_status": "ready"})[0] == 200
    assert staff("PUT", "/api/orders/bulk-status", viewer, {"order_ids": [late], "status": "Canceled"})[0] == 403
    assert call("GET", "/api/orders/prep-queue", ECOM["a"])[0] == 403 and call("PATCH", f"/api/orders/{late}/prep-status", ECOM["a"], {"prep_status": "ready"})[0] == 403
    assert call("GET", f"/api/orders/prep-queue?date={day}", B)[0] == 403, "tenant b has order_board off"
    features("b", order_board=True)
    assert call("GET", f"/api/orders/prep-queue?date={day}", B)[1]["data"]["orders"] == [], "tenant b sees none of a's orders"
    assert call("PATCH", f"/api/orders/{late}/prep-status", B, {"prep_status": "ready"})[0] == 404
    print("PASS prep queue: feature gate, day and order filters, counts, kitchen marker apart from status, roles, isolation")


def check_business_hours():
    A, B = KEYS["a"], KEYS["b"]
    assert call("GET", "/api/markets/markets_x/hours", A)[0] == 403 and call("GET", "/api/markets/markets_x/hours", ECOM["a"])[0] == 403, "market_hours is off by default"
    assert call("PUT", "/api/markets/markets_x/hours", A, {"weekly_hours": []})[0] == 403
    features("a", market_hours=True)
    status, body = call("POST", "/api/markets/create", A, {
        "name": "Hours Market", "status": "Active", "market_type": "seasonal", "start_date": "2026-01-01", "end_date": "2026-12-31",
        "operation_days": [5], "location": {"street_name": "1 Main", "town": "Moncton", "province": "NB", "country": "Canada", "latitude": 46.09, "longitude": -64.78}})
    assert status in (200, 201), body
    mid = (body["data"][0] if isinstance(body["data"], list) else body["data"])["market_id"]
    assert call("GET", f"/api/markets/{mid}/hours", A)[1]["data"]["weekly_hours"] == []
    week = [{"day": d, "open": "08:00", "close": "17:00"} for d in range(5)] + [{"day": 5, "open": "07:30", "close": "13:00"}, {"day": 6, "closed": True}]
    status, body = call("PUT", f"/api/markets/{mid}/hours", A, {"weekly_hours": week})
    assert status == 200, body
    shown = body["data"]
    assert [d["day"] for d in shown["weekly_hours"]] == list(range(7)) and shown["weekly_hours"][6] == {"day": 6, "closed": True, "open": None, "close": None}
    assert shown["weekly_hours"][5]["open"] == "07:30" and isinstance(shown["open_now"], bool) and shown["timezone"]
    assert call("GET", f"/api/markets/{mid}/hours", A)[1]["data"]["weekly_hours"] == shown["weekly_hours"]
    assert call("GET", f"/api/markets/id/{mid}", A)[1]["data"]["weekly_hours"] == shown["weekly_hours"], "the market record carries them"
    from src.models.catalog.market import Market
    with tenant_scope(TenantDAO.get("a")):
        market = Market(name="m", weekly_hours=[{"day": 0, "open": "08:00", "close": "17:00"}, {"day": 1, "closed": True}])
        monday = datetime(2026, 12, 14, 12, 0)                       # a Monday
        from src.utils.tenant_time import tenant_zone
        assert MarketHours.open_now(market, monday.replace(tzinfo=tenant_zone())) is True
        assert MarketHours.open_now(market, monday.replace(hour=17, tzinfo=tenant_zone())) is False, "closing time itself is closed"
        assert MarketHours.open_now(market, (monday + timedelta(days=1)).replace(tzinfo=tenant_zone())) is False, "a closed day"
        assert MarketHours.open_now(market, (monday + timedelta(days=2)).replace(tzinfo=tenant_zone())) is False, "a day with no entry"
    for bad in ([{"day": 0, "open": "08:00", "close": "17:00"}, {"day": 0, "closed": True}],        # a day twice
                [{"day": 0, "open": "17:00", "close": "08:00"}], [{"day": 0, "open": "8:00", "close": "17:00"}],
                [{"day": 0, "open": "08:00"}], [{"day": 0, "closed": True, "open": "08:00"}], [{"day": 7, "closed": True}],
                [{"day": 0, "open": "08:00", "close": "25:00"}]):
        assert call("PUT", f"/api/markets/{mid}/hours", A, {"weekly_hours": bad})[0] == 400, bad
    assert call("PUT", f"/api/markets/{mid}/hours", A, {})[0] == 400 and call("PUT", f"/api/markets/{mid}/hours", A, {"weekly_hours": [], "x": 1})[0] == 400
    assert call("GET", f"/api/markets/{mid}/hours", A)[1]["data"]["weekly_hours"] == shown["weekly_hours"], "a refused PUT changes nothing"
    # the ordinary market update cannot set them, and does not lose them
    assert call("PUT", f"/api/markets/update/{mid}", A, {"weekly_hours": []})[0] == 400
    assert call("PUT", f"/api/markets/update/{mid}", A, {"hours": "all week"})[0] == 200
    assert call("GET", f"/api/markets/{mid}/hours", A)[1]["data"]["weekly_hours"] == shown["weekly_hours"]
    assert call("PUT", f"/api/markets/{mid}/hours", A, {"weekly_hours": []})[1]["data"]["weekly_hours"] == [], "[] clears"
    assert call("PUT", f"/api/markets/{mid}/hours", A, {"weekly_hours": week})[0] == 200 and call("POST", f"/api/markets/{mid}/hours", A, {"weekly_hours": week})[0] == 200
    # roles, storefront, isolation
    viewer, manager = session_for("a", "hrs-viewer", "VIEWER"), session_for("a", "hrs-manager", "MANAGER")
    assert staff("GET", f"/api/markets/{mid}/hours", viewer)[0] == 200 and staff("PUT", f"/api/markets/{mid}/hours", viewer, {"weekly_hours": []})[0] == 403
    assert staff("PUT", f"/api/markets/{mid}/hours", manager, {"weekly_hours": week})[0] == 200
    assert call("GET", f"/api/markets/{mid}/hours", ECOM["a"])[0] == 200 and call("PUT", f"/api/markets/{mid}/hours", ECOM["a"], {"weekly_hours": []})[0] == 403
    assert call("GET", f"/api/markets/{mid}/hours", B)[0] == 403, "tenant b has market_hours off"
    features("b", market_hours=True)
    assert call("GET", f"/api/markets/{mid}/hours", B)[0] == 404 and call("PUT", f"/api/markets/{mid}/hours", B, {"weekly_hours": week})[0] == 404
    print("PASS business hours: set / read / clear, open_now, validation, not settable by a plain update, roles, storefront read, isolation")


def check_waitlist():
    A, B = KEYS["a"], KEYS["b"]
    item = new_item(A, "Sold out cake", qty=0)
    iid, oid = item["item_id"], item["options"][0]["option_id"]
    join = {"email": "Fan@Example.test", "quantity": 2, "option_id": oid, "name": "Fran"}
    assert call("POST", f"/api/items/{iid}/waitlist", ECOM["a"], join)[0] == 403, "waitlist is off"
    features("a", waitlist=True, inventory=True)
    status, body = call("POST", f"/api/items/{iid}/waitlist", ECOM["a"], join)
    assert status == 201 and set(body["data"]) == {"waitlist_id", "item_id", "option_id", "quantity", "status"}, body
    again = call("POST", f"/api/items/{iid}/waitlist", ECOM["a"], {**join, "email": "fan@example.test", "quantity": 4})
    assert again[0] == 200 and again[1]["data"]["waitlist_id"] == body["data"]["waitlist_id"] and again[1]["data"]["quantity"] == 4, "same person: updated, not duplicated"
    assert call("POST", f"/api/items/{iid}/waitlist", ECOM["a"], {"email": "two@example.test", "option_id": oid})[0] == 201
    for bad in ({"email": "nope"}, {"email": ""}, {}, {"email": "a@b.co", "quantity": 0}, {"email": "a@b.co", "option_id": "options_missing"}, {"email": "a@b.co", "tenant_id": "b"}):
        assert call("POST", f"/api/items/{iid}/waitlist", ECOM["a"], bad)[0] in (400, 404), bad
    assert call("POST", "/api/items/items_missing/waitlist", ECOM["a"], join)[0] == 404
    listing = call("GET", f"/api/items/{iid}/waitlist", A)[1]["data"]
    assert listing["count"] == 2 and {e["email"] for e in listing["entries"]} == {"fan@example.test", "two@example.test"}
    assert call("GET", f"/api/items/{iid}/waitlist", ECOM["a"])[0] == 403, "the storefront cannot read the list"
    assert call("GET", f"/api/items/{iid}/waitlist?status=bogus", A)[0] == 400
    # nothing to send while it is still sold out
    FakeEmail.sent.clear()
    quiet = call("POST", f"/api/items/{iid}/restock-notify", A, {})[1]["data"]
    assert quiet["notified"] == 0 and quiet["waiting"] == 2 and FakeEmail.sent == []
    # restock: dry run counts, the real run emails each once, the second run emails nobody
    assert call("POST", f"/api/items/{iid}/options/{oid}/stock-movements", A, {"movement_type": "restock", "delta": 6})[0] == 201
    assert call("POST", f"/api/items/{iid}/waitlist", ECOM["a"], {"email": "late@example.test", "option_id": oid})[0] == 409, "in stock: nothing to wait for"
    dry = call("POST", f"/api/items/{iid}/restock-notify", A, {"dry_run": True})[1]["data"]
    assert dry["would_notify"] == 2 and dry["notified"] == 0 and FakeEmail.sent == []
    done = call("POST", f"/api/items/{iid}/restock-notify", A, {})[1]["data"]
    assert done["notified"] == 2 and done["failed"] == 0 and sorted(m["to"] for m in FakeEmail.sent) == ["fan@example.test", "two@example.test"], (done, FakeEmail.sent)
    mail = next(m for m in FakeEmail.sent if m["to"] == "fan@example.test")
    assert "Sold out cake" in mail["subject"] and "Fran" in mail["text"]
    assert call("POST", f"/api/items/{iid}/restock-notify", A, {})[1]["data"]["notified"] == 0 and len(FakeEmail.sent) == 2, "once each"
    assert {e["status"] for e in call("GET", f"/api/items/{iid}/waitlist?status=notified", A)[1]["data"]["entries"]} == {"notified"}
    # a failed send leaves the entry waiting
    sold = new_item(A, "Another", qty=0)
    call("POST", f"/api/items/{sold['item_id']}/waitlist", ECOM["a"], {"email": "x@example.test", "option_id": sold["options"][0]["option_id"]})
    call("POST", f"/api/items/{sold['item_id']}/options/{sold['options'][0]['option_id']}/stock-movements", A, {"movement_type": "restock", "delta": 1})
    sent_before = FakeEmail.send_email
    FakeEmail.send_email = lambda self, **k: {"success": False, "error": "capped"}
    failed = call("POST", f"/api/items/{sold['item_id']}/restock-notify", A, {})[1]["data"]
    FakeEmail.send_email = sent_before
    assert failed["failed"] == 1 and failed["notified"] == 0 and call("GET", f"/api/items/{sold['item_id']}/waitlist?status=waiting", A)[1]["data"]["count"] == 1
    # an item switched off is sold out too; joining needs no stock tracking
    plain = new_item(A, "Seasonal", track=False)
    assert call("POST", f"/api/items/{plain['item_id']}/waitlist", ECOM["a"], {"email": "p@example.test"})[0] == 409
    assert call("PUT", f"/api/items/update/{plain['item_id']}", A, {"is_available": False})[0] == 200
    assert call("POST", f"/api/items/{plain['item_id']}/waitlist", ECOM["a"], {"email": "p@example.test"})[0] == 201
    # roles, isolation, feature switch
    viewer, manager = session_for("a", "wl-viewer", "VIEWER"), session_for("a", "wl-manager", "MANAGER")
    assert staff("GET", f"/api/items/{iid}/waitlist", viewer)[0] == 200 and staff("POST", f"/api/items/{iid}/restock-notify", viewer, {})[0] == 403
    assert staff("POST", f"/api/items/{iid}/restock-notify", manager, {})[0] == 200
    features("b", waitlist=True)
    assert call("POST", f"/api/items/{iid}/waitlist", ECOM["b"], join)[0] == 404 and call("GET", f"/api/items/{iid}/waitlist", B)[0] == 404
    assert call("POST", f"/api/items/{iid}/restock-notify", B, {})[0] == 404
    features("a", waitlist=False)
    assert call("POST", f"/api/items/{iid}/waitlist", ECOM["a"], join)[0] == 403 and call("GET", f"/api/items/{iid}/waitlist", A)[0] == 403
    print("PASS waitlist: join (idempotent), sold-out rule, validation, one email each, failed send retried, roles, storefront, isolation, feature switch")


if __name__ == "__main__":
    setup()
    features("a", inventory=True)
    features("b", inventory=True)
    check_bulk_status()
    check_prep_queue()
    check_business_hours()
    check_waitlist()
    print("\nAll operations feature checks passed.")
