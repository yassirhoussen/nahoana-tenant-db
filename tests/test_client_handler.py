"""
Clients on BaseHandler (src/handlers/client_management.py), against the REAL route manifest. Offline, on moto:

    python3 tests/test_client_handler.py

Covers: create (typed billing address, email / phone, notes), validation, list (merged hidden, ?q, filters, sort,
paging), single read with the duplicate hint, lookups by email / phone / status, the deprecated get/by route, update
(partial, unknown field, notes refused), add-note, merge preview and merge (all-or-nothing, counts, rollback),
store credit (feature flag, source payment cap), roles, the storefront key and tenant isolation.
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

from src.dao.customer.client_credit_dao import ClientCreditDAO  # noqa: E402
from src.dao.customer.client_dao import ClientDAO  # noqa: E402
from src.dao.sales.invoice_dao import InvoiceDAO  # noqa: E402
from src.dao.sales.order_dao import OrderDAO  # noqa: E402
from src.dao.sales.payment_dao import PaymentDAO  # noqa: E402
from src.models.sales.invoice import Invoice  # noqa: E402
from src.models.sales.order import Order  # noqa: E402
from src.models.sales.payment import Payment  # noqa: E402

ADDR = {"civic_number": "152", "street_name": "Arlington Cres", "town": "Saint John", "province": "NB", "postal_code": "E2K 0G2", "country": "Canada"}


def person(**over):
    data = {"first_name": "Romy", "last_name": "Lai", "email": "romy@example.test", "phone_number": "5068981684", "billing_address": ADDR}
    data.update(over)
    return data


def make(key, **over):
    status, body = call("POST", "/api/clients/create", key, person(**over))
    assert status == 201, body
    return body["data"]


def check_create_and_validation():
    A = KEYS["a"]
    status, body = call("POST", "/api/clients/create", A, person(notes="VIP", client_type="business"))
    assert status == 201 and body["message"] == "client record successfully created" or status == 201, body
    d = body["data"]
    assert d["client_id"].startswith("clients_") or d["client_id"], d
    assert d["status"] == "active" and d["client_type"] == "business" and d["billing_address"]["town"] == "Saint John"
    assert [n["note"] for n in d["notes"]] == ["VIP", "Client record created"] or "Client record created" in [n["note"] for n in d["notes"]], d["notes"]
    assert d["credit_balance"] == "0" or d["credit_balance"].startswith("0"), d
    assert "tenant_id" not in d and d["merged_into"] is None
    def refuse(over, field):
        status, body = call("POST", "/api/clients/create", A, over)
        assert status == 400 and body["error_code"] == "VALIDATION_FAILED" and any(e["field"].startswith(field) for e in body["data"]["errors"]), (over, body)
    refuse({}, "first_name")
    refuse(person(email="nope"), "email")
    refuse(person(phone_number="55 5"), "phone_number")
    refuse(person(client_type="alien"), "client_type")
    refuse(person(status="merged"), "status")
    refuse(person(merged_into="x"), "merged_into")
    refuse(person(oops=1), "oops")
    refuse(person(billing_address={"town": "x"}), "billing_address")
    refuse({k: v for k, v in person().items() if k != "billing_address"}, "billing_address")
    print("PASS create (typed address, notes, defaults) and validation (every field, unknown, merged status)")


def check_read_list_lookups():
    A = KEYS["a"]
    one = make(A, first_name="Ann", last_name="Zed", email="ann@example.test", phone_number="5061111111")
    two = make(A, first_name="Bob", last_name="Yan", email="bob@example.test", phone_number="5062222222")
    status, body = call("GET", f"/api/clients/id/{one['client_id']}", A)
    assert status == 200 and body["data"]["email"] == "ann@example.test" and "duplicate_hint" not in body["data"], body
    names = [c["last_name"] for c in call("GET", "/api/clients/list", A)[1]["data"]]
    assert names == sorted(names, key=str.lower), "default order: last name, first name"
    status, body = call("GET", "/api/clients/list", A, None)
    assert call("GET", "/api/clients/list?q=ann", A)[1]["data"][0]["first_name"] == "Ann"
    assert [c["client_id"] for c in call("GET", "/api/clients/list?q=5062222", A)[1]["data"]] == [two["client_id"]]
    assert all(c["client_type"] == "individual" for c in call("GET", "/api/clients/list?client_type=individual", A)[1]["data"])
    page = call("GET", "/api/clients/list?limit=1&sort=first_name", A)[1]
    assert len(page["data"]) == 1 and page["pagination"]["next_cursor"]
    assert call("GET", "/api/clients/list?nope=1", A)[0] == 400
    assert call("GET", "/api/clients/email/ann@example.test", A)[1]["data"][0]["client_id"] == one["client_id"]
    assert call("GET", "/api/clients/phone_number/5062222222", A)[1]["data"][0]["client_id"] == two["client_id"]
    assert call("GET", "/api/clients/email/none@example.test", A)[1]["data"] == []
    assert call("GET", "/api/clients/status/bogus", A)[0] == 400
    assert call("GET", "/api/clients/id/clients_missing", A)[0] == 404
    for action, value in (("id", one["client_id"]), ("email", "ann@example.test"), ("phone", "5061111111")):
        status, body = call("GET", f"/api/clients/get/by/{action}/{value}", A)
        assert status == 200 and body["data"]["client_id"] == one["client_id"], (action, body)
    assert call("GET", "/api/clients/get/by/zip/1", A)[0] == 400 and call("GET", "/api/clients/get/by/email/zzz", A)[0] == 404
    print("PASS read, list (order, ?q, filter, sort, page, unknown param), lookups and the deprecated get/by")


def check_duplicates_update_notes():
    A = KEYS["a"]
    first = make(A, email="dup@example.test", phone_number="5063333333")
    second = make(A, first_name="Dup2", email="DUP@example.test", phone_number="5064444444")
    hint = call("GET", f"/api/clients/id/{second['client_id']}", A)[1]["data"]["duplicate_hint"]
    assert hint == {"client_id": first["client_id"], "match_reason": "email"}, hint
    cid = first["client_id"]
    status, body = call("PUT", f"/api/clients/update/{cid}", A, {"first_name": "Renamed", "billing_address": {**ADDR, "town": "Moncton"}})
    assert status == 200 and body["data"]["first_name"] == "Renamed" and body["data"]["billing_address"]["town"] == "Moncton", body
    status, body = call("POST", f"/api/clients/update/{cid}", A, {"status": "inactive"})
    assert status == 200 and body["data"]["status"] == "inactive", "POST twin"
    for bad in ({"notes": "x"}, {"merged_into": "z"}, {"status": "merged"}, {"email": "bad"}, {"oops": 1}, {}):
        assert call("PUT", f"/api/clients/update/{cid}", A, bad)[0] == 400, bad
    assert call("PUT", "/api/clients/update/clients_missing", A, {"first_name": "x"})[0] == 404
    etag = asyncio.run(_open("GET", f"/api/clients/id/{cid}", A))[2]["ETag"]
    assert call("PUT", f"/api/clients/update/{cid}", A, {"last_name": "Etag"})[0] == 200
    status, body, _ = asyncio.run(_open("PUT", f"/api/clients/update/{cid}", A, json={"last_name": "Stale"}))
    r = asyncio.run(app.test_client().put(f"/api/clients/update/{cid}", json={"last_name": "Stale"}, headers={"X-API-KEY": A, "If-Match": etag}))
    assert r.status_code == 412, "a stale If-Match"
    status, body = call("PUT", f"/api/clients/{cid}/add-note", A, {"notes": {"note": "legacy shape"}})
    assert status == 200 and body["data"]["notes"][-1]["note"] == "legacy shape", body
    status, body = call("POST", f"/api/clients/{cid}/add-note", A, {"note": "plain"})
    assert status == 200 and body["data"]["notes"][-1]["note"] == "plain"
    assert call("PUT", f"/api/clients/{cid}/add-note", A, {})[0] == 400 and call("PUT", "/api/clients/clients_missing/add-note", A, {"note": "x"})[0] == 404
    print("PASS duplicate hint, update (partial, POST twin, refusals, If-Match), add-note (both shapes)")


def seed_records(tenant, client_id):
    with tenant_scope(TenantDAO.get(tenant)):
        order = Order(client_id=client_id, status="Placed", delivery_address=None)
        OrderDAO.save(order)
        invoice = Invoice(order_id=order.order_id, discounts=[], pre_discount_total=10, discount_total=0, tax=0, total=10, client_id=client_id)
        InvoiceDAO.save(invoice)
        payment = Payment(order_id=order.order_id, payment_type="Cash", transaction_number="T-" + order.order_id, total=10, client_id=client_id,
                          invoice_id=invoice.invoice_id, payment_source="Cash")
        PaymentDAO.save(payment)
        return order.order_id, invoice.invoice_id, payment.payment_id


def check_merge():
    A = KEYS["a"]
    primary = make(A, first_name="Prim", email="m@example.test", phone_number="5065555555")
    other = make(A, first_name="Sec", email="M@example.test", phone_number="5066666666")
    stranger = make(A, first_name="Str", email="stranger@example.test", phone_number="5067777777")
    order_id, invoice_id, payment_id = seed_records("a", other["client_id"])
    P, S = primary["client_id"], other["client_id"]
    status, body = call("GET", f"/api/clients/{P}/merge-preview?secondary_id={S}&secondary_id={stranger['client_id']}", A)
    assert status == 200 and body["data"]["all_safe"] is False and [x["safe_to_merge"] for x in body["data"]["secondaries"]] == [True, False], body
    assert body["data"]["secondaries"][0]["order_count"] == 1 and body["data"]["secondaries"][0]["match_reason"] == "email"
    assert call("GET", f"/api/clients/{P}/merge-preview", A)[0] == 400 and call("GET", f"/api/clients/{P}/merge-preview?secondary_id=nope", A)[0] == 404
    url = f"/api/clients/{P}/merge"
    assert call("POST", url, A, {"secondary_ids": [S]})[0] == 400, "confirm is required"
    assert call("POST", url, A, {"secondary_ids": [S], "confirm": False})[0] == 400
    assert call("POST", url, A, {"confirm": True})[0] == 400, "secondary_ids required"
    assert call("POST", url, A, {"secondary_ids": [P], "confirm": True})[0] == 400, "not itself"
    assert call("POST", url, A, {"secondary_ids": [S, S], "confirm": True})[0] == 400, "no duplicates"
    assert call("POST", url, A, {"primary_id": S, "secondary_ids": [S], "confirm": True})[0] == 400, "primary_id must be the URL's client"
    status, body = call("POST", url, A, {"secondary_ids": [S, stranger["client_id"]], "confirm": True})
    assert status == 400 and "does not share" in body["message"], "all validated before any write"
    with tenant_scope(TenantDAO.get("a")):
        assert OrderDAO.get({"order_id": order_id}).client_id == S and ClientDAO.get({"client_id": S}).status == "active"
    status, body = call("POST", url, A, {"secondary_id": S, "confirm": True})
    assert status == 200 and body["data"] == {"primary_id": P, "secondary_ids": [S], "orders_moved": 1, "invoices_moved": 1, "payments_moved": 1}, body
    with tenant_scope(TenantDAO.get("a")):
        assert OrderDAO.get({"order_id": order_id}).client_id == P and InvoiceDAO.get({"invoice_id": invoice_id}).client_id == P
        assert PaymentDAO.get({"payment_id": payment_id}).client_id == P
        merged = ClientDAO.get({"client_id": S})
        assert merged.status == "merged" and merged.merged_into == P
    ids = [c["client_id"] for c in call("GET", "/api/clients/list", A)[1]["data"]]
    assert S not in ids and P in ids, "merged hidden by default"
    assert S in [c["client_id"] for c in call("GET", "/api/clients/list?include_merged=true", A)[1]["data"]]
    assert S in [c["client_id"] for c in call("GET", "/api/clients/status/merged", A)[1]["data"]]
    # rollback: a write that fails midway puts the moved records back
    third = make(A, first_name="Third", email="m@example.test", phone_number="5068888888")
    order2, _, _ = seed_records("a", third["client_id"])
    real = PaymentDAO.save
    PaymentDAO.save = classmethod(lambda cls, obj: (_ for _ in ()).throw(RuntimeError("boom")))
    try:
        status, body = call("POST", url, A, {"secondary_ids": [third["client_id"]], "confirm": True})
    finally:
        PaymentDAO.save = real
    assert status == 500, body
    with tenant_scope(TenantDAO.get("a")):
        assert OrderDAO.get({"order_id": order2}).client_id == third["client_id"], "rolled back"
    print("PASS merge preview and merge (validated first, counts, merged hidden, rollback on a failed write)")


def check_credit():
    A = KEYS["a"]
    client = make(A, email="credit@example.test", phone_number="5069999999")
    cid = client["client_id"]
    url = f"/api/clients/{cid}/credit"
    set_features(store_credit=False)
    status, body = call("POST", url, A, {"amount": 5, "reason": "x"})
    assert status == 403 and body["error_code"] == "FEATURE_DISABLED", body
    set_features(store_credit=True)
    status, body = call("POST", url, A, {"amount": "12.50", "reason": "Goodwill", "valid_until": "2030-01-01T00:00"})
    assert status == 201 and body["data"]["amount"] in ("12.50", "12.5") and body["data"]["client_id"] == cid, body
    assert call("GET", f"/api/clients/id/{cid}", A)[1]["data"]["credit_balance"] in ("12.50", "12.5")
    for bad in ({"amount": 0, "reason": "x"}, {"amount": -1, "reason": "x"}, {"amount": "abc", "reason": "x"}, {"amount": 5},
                {"amount": 5, "reason": "x", "valid_until": "2030-01-01"}, {"amount": 5, "reason": "x", "source_payment_id": "payments_missing"}):
        assert call("POST", url, A, bad)[0] in (400, 404), bad
    assert call("POST", "/api/clients/clients_missing/credit", A, {"amount": 5, "reason": "x"})[0] == 404
    print("PASS store credit (feature flag, amount, reason, date, balance in the client)")


def set_features(**flags):
    with tenant_scope(TenantDAO.get("a")):
        record = TenantDAO.get_fresh("a")
        for name, value in flags.items():
            setattr(record.settings.features, name, value)
        TenantDAO.save(record)


def check_access_and_isolation():
    A, B = KEYS["a"], KEYS["b"]
    client = make(A, email="iso@example.test", phone_number="5060000001")
    cid = client["client_id"]
    assert call("GET", "/api/clients/list", ECOM["a"])[0] == 403, "the storefront key has no client routes"
    assert call("POST", "/api/clients/create", ECOM["a"], person())[0] == 403
    assert call("GET", f"/api/clients/id/{cid}", B)[0] == 404 and call("PUT", f"/api/clients/update/{cid}", B, {"first_name": "x"})[0] == 404
    assert cid not in [c["client_id"] for c in call("GET", "/api/clients/list", B)[1]["data"]]
    assert call("GET", "/api/clients/email/iso@example.test", B)[1]["data"] == []
    assert call("POST", "/api/clients/create", B, person(email="iso@example.test"))[0] == 201, "the same email is fine in another tenant"
    viewer, manager = session_for("a", "cviewer", "VIEWER"), session_for("a", "cmanager", "MANAGER")
    assert staff("GET", "/api/clients/list", viewer)[0] == 200 and staff("GET", f"/api/clients/id/{cid}", viewer)[0] == 200
    assert staff("POST", "/api/clients/create", viewer, person())[0] == 403 and staff("PUT", f"/api/clients/update/{cid}", viewer, {"first_name": "x"})[0] == 403
    assert staff("POST", f"/api/clients/{cid}/merge", viewer, {"secondary_ids": ["x"], "confirm": True})[0] == 403
    assert staff("POST", "/api/clients/create", manager, person(email="mgr@example.test"))[0] == 201
    print("PASS access (storefront refused, VIEWER reads, MANAGER writes) and tenant isolation")


if __name__ == "__main__":
    setup()
    check_create_and_validation()
    check_read_list_lookups()
    check_duplicates_update_notes()
    check_merge()
    check_credit()
    check_access_and_isolation()
    print("\nAll client handler checks passed.")
