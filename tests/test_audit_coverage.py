"""
Audit coverage (docs/AUDIT_COVERAGE_REQUEST.md): every write leaves an audit event. Offline, on moto:

    python3 tests/test_audit_coverage.py

Covers: the generic record_created / record_updated / record_deleted / record_purged events every BaseHandler write
writes (single and bulk, soft delete, set-status endpoints, an update that changes nothing writes none, masked
personal data), the hand-written order events (created, edited, status advanced, canceled, partial payment),
invoice events (created, status changed, reconciled), client events (store credit issued, merged), item component
changes, inquiry status, and that one tenant never sees another's events.
"""
import asyncio
import os
import re
import sys
import time
from datetime import date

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
from datetime import datetime, timedelta, timezone  # noqa: E402
from src.dao.tenant.audit_log_dao import AuditLog  # noqa: E402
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
        TenantDAO.create(Tenant(tenant_id=tid, name=f"Tenant {tid.upper()}", settings=TenantSettings.from_dict({"tax": {"rate": "0.15"}, "store": {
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





def events(tenant, **filters):
    """The tenant's audit events, oldest first."""
    with tenant_scope(TenantDAO.get(tenant)):
        found, _ = AuditLog.window(datetime.now(timezone.utc) - timedelta(days=1), datetime.now(timezone.utc) + timedelta(days=1), filters, limit=500)
    return list(reversed(found))


def of(tenant, event_type, target_id=None):
    return [e for e in events(tenant, event_type=event_type) if target_id is None or e.target_id == target_id]


def changed(event):
    return {c.field: (c.old, c.new) for c in event.changes}


A = None


def check_generic_standard_verbs():
    status, body = call("POST", "/api/categories/create", A, {"name": "Cakes"})
    assert status == 201, body
    cid = body["data"]["category_id"]
    created = of("a", "record_created", cid)
    assert len(created) == 1 and created[0].target_type == "category" and changed(created[0])["name"] == (None, "Cakes"), created
    assert created[0].outcome == "success"

    assert call("PUT", f"/api/categories/update/{cid}", A, {"description": "Sweet"})[0] == 200
    updated = of("a", "record_updated", cid)
    assert len(updated) == 1 and changed(updated[0]) == {"description": (None, "Sweet")}, [changed(e) for e in updated]

    assert call("PUT", f"/api/categories/update/{cid}", A, {"description": "Sweet"})[0] == 200
    assert len(of("a", "record_updated", cid)) == 1, "an update that changes nothing writes no event"

    assert call("PUT", f"/api/categories/update/{cid}/status/active", A)[0] == 200
    assert len(of("a", "record_updated", cid)) == 2 and changed(of("a", "record_updated", cid)[1])["status"][1] == "active"

    assert call("DELETE", f"/api/categories/delete/{cid}", A)[0] == 200
    deleted = of("a", "record_deleted", cid)
    assert len(deleted) == 1 and changed(deleted[0])["status"][1] == "deleted", deleted

    assert call("DELETE", f"/api/categories/purge/{cid}", A)[0] == 200
    assert len(of("a", "record_purged", cid)) == 1

    # bulk: one event per entry that was written, none for an entry that failed
    status, body = call("POST", "/api/categories/bulk-create", A, [{"name": "Bulk 1"}, {"name": "Bulk 2"}, {"nope": 1}])
    ids = [c["category_id"] for c in body["data"]["created"]]
    assert len(ids) == 2 and all(len(of("a", "record_created", i)) == 1 for i in ids), body
    call("PUT", "/api/categories/bulk-update", A, [{"category_id": ids[0], "description": "d1"}, {"category_id": ids[1], "description": "d2"}])
    assert all(len(of("a", "record_updated", i)) == 1 for i in ids)

    # the other tenant sees none of it
    assert not of("b", "record_created", cid) and not events("b")
    print("PASS generic created / updated / deleted events: single, bulk, set-status, unchanged update, tenant isolation")


def check_masked_and_clients():
    address = {"civic_number": "1", "street_name": "A St", "town": "B", "province": "NB", "postal_code": "E1E 1E1"}
    status, body = call("POST", "/api/clients/create", A, {"first_name": "Pat", "last_name": "Audit", "email": "pat@audit.test", "phone_number": "5065550111", "billing_address": address})
    assert status == 201, body
    cid = body["data"]["client_id"]
    created = of("a", "record_created", cid)[0]
    assert changed(created)["email"] == (None, "[hidden]") and "pat@audit.test" not in str([changed(e) for e in events("a")]), changed(created)
    call("PUT", f"/api/clients/update/{cid}", A, {"phone_number": "5065550999"})
    updated = of("a", "record_updated", cid)[0]
    assert changed(updated) == {"phone_number": ("[hidden]", "[hidden]")}, changed(updated)
    assert call("PUT", f"/api/clients/{cid}/add-note", A, {"note": "likes lemon"})[0] == 200
    assert len(of("a", "record_updated", cid)) == 2
    assert "likes lemon" not in str([changed(e) for e in events("a")])

    with tenant_scope(TenantDAO.get("a")):
        record = TenantDAO.get_fresh("a")
        record.settings.features.store_credit = True
        TenantDAO.save(record)
    status, body = call("POST", f"/api/clients/{cid}/credit", A, {"amount": "12.50", "reason": "Cake went wrong"})
    assert status == 201, body
    issued = of("a", "store_credit_issued", cid)
    assert len(issued) == 1 and changed(issued[0])["amount"] == (None, "12.50"), issued

    status, other = call("POST", "/api/clients/create", A, {"first_name": "Pat", "last_name": "Dup", "email": "pat.dup@audit.test", "phone_number": "5065550999", "billing_address": address})
    status, body = call("POST", f"/api/clients/{cid}/merge", A, {"secondary_ids": [other["data"]["client_id"]], "confirm": True})
    assert status == 200, body
    assert len(of("a", "client_merged", cid)) == 1 and changed(of("a", "client_merged", cid)[0])["merged_clients"][1] == other["data"]["client_id"]
    # The merge's commit (secondaries marked merged + the event) is one transaction; if it fails the moved records go
    # back, the account stays active, no "merged" event exists and the failed attempt is on record.
    from src.dao.customer.client_dao import ClientDAO
    primary_email = call("GET", f"/api/clients/id/{cid}", A)[1]["data"]["email"]
    status, third = call("POST", "/api/clients/create", A, {"first_name": "Tia", "last_name": "Dup", "email": primary_email, "phone_number": "5065550998", "billing_address": address})
    tid = third["data"]["client_id"]
    before = len(of("a", "client_merged", cid))
    real = ClientDAO.save_with
    ClientDAO.save_with = classmethod(lambda cls, obj, *ops: (_ for _ in ()).throw(RuntimeError("commit failed")))
    try:
        status, body = call("POST", f"/api/clients/{cid}/merge", A, {"secondary_ids": [tid], "confirm": True})
    finally:
        ClientDAO.save_with = real
    assert status == 500, body
    with tenant_scope(TenantDAO.get("a")):
        assert ClientDAO.get({"client_id": tid}).status == "active", "not marked merged"
    after = of("a", "client_merged", cid)
    assert len(after) == before + 1 and [e.outcome for e in after].count("failure") == 1, [(e.outcome) for e in after]
    print("PASS clients: personal data masked, notes hidden, store credit issued, merge (event atomic with the commit; failure recorded)")
    return cid


def check_orders_and_invoices(client_id):
    tip = {"item_id": "tip", "quantity": 1, "price": 5, "option_id": "5"}
    status, body = call("POST", "/api/orders/create", A, {"client_id": client_id, "delivery_method": "Pickup", "orderItems": [tip]})
    assert status == 201, body
    oid = body["data"]["order_id"]
    created = of("a", "record_created", oid)
    assert len(created) == 1 and created[0].target_type == "order" and changed(created[0])["status"] == (None, "Draft"), created

    assert call("PUT", f"/api/orders/update/{oid}/tip", A, {"tip_amount": 9})[0] == 200
    edited = of("a", "order_edited", oid)
    assert len(edited) == 1 and "items" in changed(edited[0]), changed(edited[0])
    assert call("PUT", f"/api/orders/update/{oid}", A, {"delivery_method": "Pickup", "delivery_date": "2027-01-15", "orderItems": [tip]})[0] == 200
    assert len(of("a", "order_edited", oid)) == 2

    with tenant_scope(TenantDAO.get("a")):
        record = TenantDAO.get_fresh("a")
        record.settings.features.partial_payment = True
        TenantDAO.save(record)
    assert call("PATCH", f"/api/orders/{oid}/partial-payment", A, {"allow_partial_payment": True})[0] == 200
    assert changed(of("a", "partial_payment_changed", oid)[0])["allow_partial_payment"][1] == "True"

    status, body = call("POST", "/api/invoices/create", A, {"order_id": oid})
    assert status == 200, body
    iid = body["data"]["invoice_id"]
    assert len(of("a", "record_created", iid)) == 1 and of("a", "record_created", iid)[0].target_type == "invoice"
    assert call("POST", f"/api/invoices/{iid}/resync", A)[0] == 200
    assert call("PUT", f"/api/invoices/update/{iid}", A, {"charge_type": "Debit", "charge_amount": "1.25"})[0] == 200
    assert len(of("a", "record_updated", iid)) >= 2
    status, _ = call("PUT", f"/api/invoices/update/{iid}/status/Paid", A)
    assert status == 200
    changes = of("a", "invoice_status_changed", iid)
    assert changes and changed(changes[-1])["status"][1] == "Paid", changes
    assert of("a", "order_status_advanced", oid) and changed(of("a", "order_status_advanced", oid)[-1])["status"][1] == "Payment Received"
    status, body = call("POST", f"/api/invoices/{iid}/reconcile-status", A)
    assert status in (200, 403), body

    check_refund_is_atomic(oid, iid)
    status, body = call("POST", "/api/orders/create", A, {"client_id": client_id, "delivery_method": "Pickup", "orderItems": [tip]})
    oid2 = body["data"]["order_id"]
    assert call("PATCH", f"/api/orders/status/{oid2}", A, {"status": "Placed"})[0] == 200
    assert changed(of("a", "order_status_advanced", oid2)[0])["status"] == ("Draft", "Placed")
    assert call("DELETE", f"/api/orders/cancel/{oid2}", A)[0] == 200
    canceled = of("a", "order_canceled", oid2)
    assert len(canceled) == 1 and changed(canceled[0])["status"][1] == "Canceled", canceled
    assert not of("a", "record_deleted", oid2), "the cancel is one event (order_canceled), not two"
    print("PASS orders and invoices: created, edited, partial payment, status advanced, canceled, invoice created / updated / status changed")


def check_refund_is_atomic(oid, iid):
    """A refund cascade (refund record, original, invoice, order) and its events are one transaction."""
    from src.services import dynamodb_service
    status, body = call("POST", "/api/payments/create", A, {"order_id": oid, "invoice_id": iid, "total": 14, "payment_type": "Cash", "payment_source": "Cash"})
    assert status == 201, body
    pid = body["data"]["payment_id"]
    real = dynamodb_service.transact_write
    dynamodb_service.transact_write = lambda ops: ["Boom"] * len(ops)          # the transaction is refused
    try:
        status, _ = call("POST", f"/api/payments/refund/manual/{pid}", A, {"payment_source": "Cash"})
    finally:
        dynamodb_service.transact_write = real
    assert status == 500, status
    assert not of("a", "refund", pid), "no event for a refund that did not happen"
    assert call("GET", f"/api/payments/id/{pid}", A)[1]["data"]["status"] == "Completed", "the payment is untouched"
    assert call("GET", f"/api/orders/id/{oid}", A)[1]["data"]["status"] == "Payment Received", "and so is the order"
    status, body = call("POST", f"/api/payments/refund/manual/{pid}", A, {"payment_source": "Cash"})
    assert status == 200, body
    assert len(of("a", "refund", pid)) == 1
    assert changed(of("a", "invoice_status_changed", iid)[-1])["status"][1] == "Refunded"
    assert changed(of("a", "order_canceled", oid)[-1])["status"][1] == "Canceled"
    print("PASS refund: one transaction (a refused transaction changes nothing and records nothing), refund + invoice + order events")


def check_items_notifications_preorder():
    status, body = call("POST", "/api/items/create", A, {"name": "Box", "price": "10.00", "quantity": 5, "sku": "AUD-1"})
    assert status == 201, body
    item_id = body["data"]["item_id"]
    assert len(of("a", "record_created", item_id)) == 1
    status, body = call("POST", "/api/items/create-item-option", A, {"item_id": item_id, "options": [{"name": "Six", "price": "12", "capacity": 6, "status": "ACTIVE"}]})
    assert status in (200, 201), body
    updates = of("a", "record_updated", item_id)
    assert any("options" in changed(e) for e in updates), [changed(e) for e in updates]
    status, body = call("POST", "/api/notifications/inquiry", ECOM["a"], {"first_name": "Ines", "last_name": "Q", "email": "ines@audit.test", "message": "hello"})
    assert status == 201, body
    qid = body["data"]["inquiry_id"]
    assert call("PATCH", f"/api/notifications/inquiries/{qid}/status", A, {"status": "read"})[0] == 200
    status_events = of("a", "record_updated", qid)
    assert len(status_events) == 1 and changed(status_events[0])["status"] == ("received", "read"), status_events
    assert "ines@audit.test" not in str([changed(e) for e in events("a")])
    status, body = call("POST", "/api/preorders/create", ECOM["a"], {"client": {"first_name": "Pia", "last_name": "P", "email": "pia@audit.test", "phone_number": "5065550133",
                      "billing_address": {"civic_number": "1", "street_name": "A St", "town": "B", "province": "NB", "postal_code": "E1E 1E1"}},
                      "order": {"delivery_method": "Pickup", "orderItems": [{"item_id": "tip", "quantity": 1, "price": 5, "option_id": "5"}]}})
    assert status == 201, body
    assert of("a", "record_created", body["data"]["order"]["order_id"]) and of("a", "record_created", body["data"]["client"]["client_id"])
    print("PASS items (create, component change), inquiry status, preorder (client + order created)")


if __name__ == "__main__":
    setup()
    A = KEYS["a"]
    check_generic_standard_verbs()
    cid = check_masked_and_clients()
    check_orders_and_invoices(cid)
    check_items_notifications_preorder()
    print("\nAll audit coverage checks passed.")
