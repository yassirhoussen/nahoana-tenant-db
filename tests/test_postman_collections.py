"""
Runs every generated Postman collection (postman/*.collection.json) against the app, offline (moto), the way Postman
would: variables substituted, requests in order, each request's expected status (the `pm.test` the builder wrote) and
`save` rules honoured. A collection whose examples don't work against the code fails here, not in someone's Postman.

    python3 tests/test_postman_collections.py [name ...]      # default: every collection

Stays offline: geocoding is faked. The categories collection (hand-maintained, uses the cache and platform routes)
is not run here.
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
    STAFF_RESET_LIMIT="100", STAFF_FORGOT_MIN_SECONDS="0", ORDER_LINK_TOKEN_SECRET="order-link-test-secret", PAY_LINK_TOKEN_SECRET="pay-link-test-secret",
)

from moto import mock_aws  # noqa: E402

mock = mock_aws()
mock.start()

from src.business_logic.tenant.db_setup import DbSetup  # noqa: E402
from quart_app import app  # noqa: E402
from src.config.config import config  # noqa: E402
from src.models import constants  # noqa: E402
from src.core import base_dao  # noqa: E402
from src.dao.tenant.tenant_api_key_dao import TenantApiKeyDAO  # noqa: E402
from src.dao.tenant.tenant_dao import TenantDAO  # noqa: E402
from src.dao.tenant.tenant_slug_dao import TenantSlugDAO  # noqa: E402
from src.exceptions import RouteManifestError  # noqa: E402
from src.models.tenant.tenant import Tenant  # noqa: E402
from src.models.tenant.tenant_settings import TenantSettings  # noqa: E402
from src.business_logic.sales import delivery_logic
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
    for tid in ("a", "b", "ops"):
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
    if "access_token" not in body["data"]:       # SUPER_ADMIN always signs in with an emailed code
        status, body = call("POST", "/api/users/verify-otp", CONSOLE, {"challenge_token": body["data"]["challenge_token"], "otp": last_code(r"\b(\d{6})\b")})
        assert status == 200, body
    return body["data"]["access_token"]


def set_feature(tenant, flag):
    with tenant_scope(TenantDAO.get(tenant)):
        record = TenantDAO.get_fresh(tenant)
        record.settings.features.sort_order = flag
        TenantDAO.save(record)


def set_flag_on(tenant, flag):
    with tenant_scope(TenantDAO.get(tenant)):
        record = TenantDAO.get_fresh(tenant)
        setattr(record.settings.features, flag, True)
        TenantDAO.save(record)


def make(tenant_key, **fields):
    status, body = call("POST", "/api/categories/create", tenant_key, {"name": "x", **fields})
    assert status == 201, body
    return body["data"]


def names(body):
    return [c["name"] for c in body["data"]]




# ------------------------------------------------------------------------------------------------ the runner

import json  # noqa: E402
import time  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from src.dao.sales.order_dao import OrderDAO  # noqa: E402
from src.models.sales.order import Order  # noqa: E402
from src.core.security.access_control import generate_access_token, hash_access_token  # noqa: E402


async def fake_geocode(address):
    return 46.09, -64.78


market_logic.geocode_address = fake_geocode
delivery_logic.geocode_address = fake_geocode


def date_vars():
    """What the collections' pre-request script computes in Postman."""
    def at(days, n):
        return (datetime.now() + timedelta(days=days)).isoformat()[:n]
    return {"start_dt": at(-1, 16), "end_dt": at(60, 16), "past_start_dt": at(-30, 16), "past_end_dt": at(-2, 16),
            "exp": str(int(datetime.now().timestamp()) + 3600), "today": at(0, 10), "in_6_months": at(180, 10), "in_10_days": at(10, 10),
            "audit_from": (datetime.utcnow() - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ"), "audit_to": (datetime.utcnow() + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")}


def walk(items):
    for item in items:
        if "item" in item:
            yield from walk(item["item"])
        else:
            yield item


def expected_codes(item):
    for event in item.get("event", []):
        if event["listen"] == "test":
            for line in event["script"]["exec"]:
                found = re.search(r"pm\.expect\((\[[^\]]*\])\)\.to\.include", line)
                if found:
                    return json.loads(found.group(1))
    return None


def saves(item):
    out = {}
    for event in item.get("event", []):
        if event["listen"] == "test":
            for line in event["script"]["exec"]:
                found = re.search(r'pm\.collectionVariables\.set\("(\w+)", v\)', line)
                path = re.search(r"return (j(?:\[\"[^\"]+\"\]|\[\d+\])+);", line)
                if found and path:
                    out[found.group(1)] = re.findall(r'\["([^"]+)"\]|\[(\d+)\]', path.group(1))
    return out


def pick(body, steps):
    value = body
    try:
        for name, index in steps:
            value = value[int(index)] if index != "" else value[name]
    except (KeyError, IndexError, TypeError):
        return None
    return value


FAILS = []
CAPTURED = []      # with CAPTURE_EXAMPLES=<file>: every request and reply, for scripts/build_contract.py (the contract's examples)


def run(name, environment):
    path = f"postman/nahoana-tenant-db.{name}.collection.json"
    collection = json.load(open(path))
    variables = {v["key"]: v["value"] for v in collection.get("variable", [])}
    variables.update(date_vars())
    variables.update(environment)
    variables["tenant_slug"] = "a"
    sub = lambda text: re.sub(r"\{\{(\$?\w+)\}\}", lambda m: str(int(time.time() * 1000)) if m.group(1) == "$timestamp" else str(variables.get(m.group(1), m.group(0))), text)
    ran = 0
    for item in walk(collection["item"]):
        request = item["request"]
        if item["name"].startswith("(manual)"):
            continue        # needs a code only a mailbox holds
        optional = item["name"].startswith("(optional)")      # a human reads the emailed code; here the fake mailbox does
        if optional and not variables.get("challenge_token"):
            continue
        url = sub(request["url"]["raw"].replace("{{base_url}}", ""))
        headers = {h["key"]: sub(h["value"]) for h in request["header"]}
        body = json.loads(sub(request["body"]["raw"])) if request.get("body") else None
        if optional:
            body["otp"] = last_code(r"\b(\d{6})\b")
        headers.pop("Content-Type", None)
        _ip[0] += 1
        headers["X-Client-IP"] = f"10.9.{_ip[0] // 250}.{_ip[0] % 250}"
        response = asyncio.run(_send(request["method"], url, headers, body))
        status, data, reply_headers = response
        CAPTURED.append({"collection": name, "name": item["name"], "method": request["method"], "url": url, "template": request["url"]["raw"].replace("{{base_url}}", ""),
                         "status": status, "headers": sorted(k for k in headers if k.lower() in ("x-api-key", "authorization", "x-order-token", "x-pay-link-token", "if-match", "x-platform-operator")),
                         "request": body, "response": data})
        want = expected_codes(item)
        if want is not None and status not in want:
            FAILS.append(f"{name}: {item['name']!r} -> {status}, expected {want}\n    {request['method']} {url}\n    {json.dumps(data)[:500]}")
        for variable, steps in saves(item).items():
            value = pick(data, steps)
            if value is not None:
                variables[variable] = value
        if '"ETag"' in json.dumps(item.get("event", [])) and reply_headers.get("ETag"):
            variables["etag"] = reply_headers["ETag"]
        ran += 1
    print(f"{name}: {ran} requests ran")


async def _send(method, url, headers, body):
    kwargs = {"json": body} if body is not None else {}
    response = await app.test_client().open(url, method=method, headers=headers, **kwargs)
    try:
        data = await response.get_json()
    except Exception:  # noqa: BLE001
        data = None
    return response.status_code, data, response.headers


def seed_alpha_staff():
    """A MANAGER the 'Login' request can use, and an order for the tracking collection."""
    session_for("a", "pmstaff", "MANAGER")
    token = generate_access_token()
    with tenant_scope(TenantDAO.get("a")):
        order = Order(client_id="c1", status="In Preparation", delivery_address=None, delivery_method="Pickup",
                      delivery_date="2027-01-15", access_token_hash=hash_access_token(token))
        OrderDAO.save(order)
    return order.order_id, token


def seed_money_orders():
    """The orders the invoices and payments collections expect: a Draft order that allows partial payment, and a
    Confirmed one that does not, each with one priced line (a 50.00 tip line: it needs no catalogue item), for a client that exists."""
    from src.dao.customer.client_dao import ClientDAO
    from src.models.customer.client import Client
    from src.models.sales.order import OrderItem

    token = generate_access_token()
    address = {"civic_number": "1", "street_name": "A St", "town": "B", "province": "NB", "postal_code": "E1E 1E1"}
    with tenant_scope(TenantDAO.get("a")):
        client = Client(first_name="Pat", last_name="Postman", email="pat@postman.test", phone_number="5065550111", billing_address=address)
        ClientDAO.save(client)
        draft = Order(client_id=client.client_id, status="Draft", delivery_address=None, delivery_method="Pickup", allow_partial_payment=True,
                      orderItems=[OrderItem("tip", 1, "10%", price=50)], access_token_hash=hash_access_token(token))
        confirmed = Order(client_id=client.client_id, status="Confirmed", delivery_address=None, delivery_method="Pickup",
                          orderItems=[OrderItem("tip", 1, "10%", price=50)])
        OrderDAO.save(draft)
        OrderDAO.save(confirmed)
    return {"order_id": draft.order_id, "order_token": token, "refund_order_id": confirmed.order_id}


if __name__ == "__main__":
    setup()
    order_id, order_token = seed_alpha_staff()
    environment = {"admin_key": KEYS["a"], "ecom_key": ECOM["a"], "other_admin_key": KEYS["b"], "console_key": CONSOLE,
                   "staff_username": "pmstaff", "staff_password": PASSWORD, "order_id": order_id, "order_token": order_token}
    session_for("ops", "pmoperator", "SUPER_ADMIN")
    constants.OPERATOR_TENANT_ID = "ops"
    environment.update(platform_key="platform-test-key", operator_tenant_slug="ops", operator_username="pmoperator", operator_password=PASSWORD,
                       target_tenant_id="a", operator_tenant_id="ops")
    set_flag_on("a", "customization")
    set_flag_on("a", "multi_category")
    set_flag_on("a", "partial_payment")
    set_flag_on("a", "payment_due_dates")
    set_flag_on("a", "shared_customization_groups")
    set_flag_on("a", "inventory")
    set_flag_on("a", "order_board")
    set_flag_on("a", "waitlist")
    set_flag_on("a", "bulk_order_status")
    set_flag_on("a", "market_hours")
    super_token = session_for("a", "pmsuper", "SUPER_ADMIN")
    for name in (sys.argv[1:] or ["discounts", "markets", "delivery", "tracking", "clients", "invoices", "payments", "orders", "preorders", "items", "stats", "notifications", "pay-link", "platform", "auth", "customization-groups", "users", "audit", "tenants", "inventory", "operations"]):
        run(name, {**environment, **({"access_token": super_token} if name == "audit" else {}), **(seed_money_orders() if name in ("invoices", "payments", "pay-link") else {})})
    if os.environ.get("CAPTURE_EXAMPLES"):
        secret = re.compile(r"(token|password|secret|otp|reset_code|key|hash|authorization|challenge)", re.I)

        def clean(value):
            if isinstance(value, dict):
                return {k: ("<redacted>" if secret.search(str(k)) and isinstance(v, str) and v else clean(v)) for k, v in value.items()}
            if isinstance(value, list):
                return [clean(v) for v in value]
            return value

        for entry in CAPTURED:
            entry["request"], entry["response"] = clean(entry["request"]), clean(entry["response"])
        json.dump(CAPTURED, open(os.environ["CAPTURE_EXAMPLES"], "w"), default=str, indent=1, sort_keys=True)
    assert not FAILS, "\n" + "\n".join(FAILS)
    print("\nAll Postman collection checks passed.")
