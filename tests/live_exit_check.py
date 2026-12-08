"""
Phase 3 exit check on the DEPLOYED test function (record 3.D9): a fresh
tenant is usable end to end — catalogue, order, invoice, payment, pay-link,
order-view link, emails.

Runs as tenant alpha with its real keys (.tenant-keys/test/alpha.txt); beta's
keys are used only to confirm it can't reach alpha's order. Records are kept
(names and notes tagged "phase3-exit <run>") as the trace of the run; emails
go to the address given by --customer-email.

    python3 tests/live_exit_check.py --env-file .env.test --customer-email you+alpha-customer@example.com

Refuses to run unless TABLE_PREFIX is nh_test_.
"""
import argparse
import secrets
import sys
import time
from decimal import Decimal

sys.path.insert(0, ".")
sys.path.insert(0, "tests")

parser = argparse.ArgumentParser()
parser.add_argument("--env-file", required=True)
parser.add_argument("--customer-email", required=True)
cli, rest = parser.parse_known_args()
sys.argv = [sys.argv[0], "--env-file", cli.env_file, *rest]

import live_isolation_check as live  # noqa: E402  (URL, keys, call(), refuses non-test prefix)

call, data_of, KEYS = live.call, live.data_of, live.KEYS
RUN = secrets.token_hex(3)
TAG = f"phase3-exit {RUN}"
A, AE = KEYS["alpha"]["admin"], KEYS["alpha"]["ecom"]
BE, BA = KEYS["beta"]["ecom"], KEYS["beta"]["admin"]
STEPS = []


def step(name, cond, detail=""):
    if not cond:
        raise AssertionError(f"{name}: {detail}")
    STEPS.append(name)
    print(f"PASS {name}")


def expect(name, status, resp, ok=(200, 201)):
    step(name, status in ok, f"HTTP {status} {resp}")
    data = data_of(resp)
    if data is None and isinstance(resp, dict):
        # POST /api/items/create answers under "result", not "data" as the
        # contract says (inherited; TODO.md).
        data = resp.get("result")
    return data


def main():
    print(f"Test function: {live.URL.split('//')[1].split('.')[0][:6]}… | run {RUN} | tenant alpha")

    # catalogue
    cat = expect("catalogue: create category", *call("POST", "/api/categories/create", A,
                 {"name": f"Exit Check {RUN}", "description": TAG, "status": "active"}))
    item = expect("catalogue: create item with an option", *call("POST", "/api/items/create", A, {
        "name": f"Exit Cake {RUN}", "description": TAG, "price": 20.00, "category_id": cat["category_id"],
        "is_taxable": True, "is_front_visible": True, "status": "active",
        "options": [{"name": "6 inch", "price": 20.00, "status": "active"}]}))
    item = item[0] if isinstance(item, list) else item
    option_id = item["options"][0]["option_id"]
    status, resp = call("GET", f"/api/items/id/{item['item_id']}", AE)
    step("catalogue: storefront key reads the item", status == 200, status)

    # order (storefront flow, pickup: no geocoding)
    status, resp = call("POST", "/api/preorders/create", AE, {
        "client": {"first_name": "Exit", "last_name": f"Check {RUN}", "email": cli.customer_email,
                   "phone_number": "5065550111",
                   "billing_address": {"civic_number": "1", "street_name": "Test St", "town": "Moncton",
                                       "province": "NB", "postal_code": "E1C 0A1", "country": "Canada"}},
        "order": {"delivery_method": "Pickup", "delivery_date": "2026-12-24", "delivery_note": TAG,
                  "orderItems": [{"item_id": item["item_id"], "option_id": option_id, "quantity": 2}]}})
    pre = expect("order: storefront preorder", status, resp)
    order, token = pre["order"], pre["access_token"]
    oid = order["order_id"]
    step("order: number uses the tenant prefix (AL-)", str(order["order_number"]).startswith("AL-"), order["order_number"])
    step("email: order confirmation sent (SES)", (pre.get("notification") or {}).get("success") is True,
         pre.get("notification"))

    status, resp = call("GET", f"/api/orders/full/{oid}", AE, headers={"X-Order-Token": token})
    full = expect("order: customer reads it with X-Order-Token", status, resp)
    total = Decimal(str(full["summary"]["total_after_charge"]))
    step("order: 2 x 20.00 + 15 % tax = 46.00", total == Decimal("46.00"), total)
    step("isolation: beta storefront key can't read alpha's order with its token",
         call("GET", f"/api/orders/full/{oid}", BE, headers={"X-Order-Token": token})[0] in (403, 404))
    step("isolation: beta admin key gets 404 for alpha's order", call("GET", f"/api/orders/id/{oid}", BA)[0] == 404)
    step("access: storefront key without the token is refused", call("GET", f"/api/orders/full/{oid}", AE)[0] == 403)

    expect("order: allow partial payment", *call("PATCH", f"/api/orders/{oid}/partial-payment", A,
                                                  {"allow_partial_payment": True}))

    # invoice + partial payment (staff)
    inv = expect("invoice: create", *call("POST", "/api/invoices/create", A, {"order_id": oid}))
    iid = inv["invoice_id"]
    step("invoice: number uses the tenant prefix (AL-)", str(inv["invoice_number"]).startswith("AL-"),
         inv["invoice_number"])
    expect("payment: staff records a 20.00 cash deposit", *call("POST", "/api/payments/create", A, {
        "order_id": oid, "invoice_id": iid, "amount": 20.00, "payment_method": "Offline",
        "payment_type": "Cash", "payment_source": "Cash", "payment_stage": "Partial",
        "status": "Completed", "notes": TAG}))

    # pay-link for the balance
    exp = int(time.time()) + 3600
    pl = expect("pay-link: staff mints a token", *call("GET", f"/api/pay-link/{iid}/token?exp={exp}", A))
    pl_token = pl["pay_link_token"]
    view = expect("pay-link: customer page reads the balance",
                  *call("GET", f"/api/pay-link/{iid}", AE, headers={"X-Pay-Link-Token": pl_token}))
    balance = Decimal(str(view["invoice"]["balance_due"]))
    step("pay-link: balance is 26.00", balance == Decimal("26.00"), balance)
    step("isolation: beta storefront key can't use alpha's pay-link",
         call("GET", f"/api/pay-link/{iid}", BE, headers={"X-Pay-Link-Token": pl_token})[0] in (403, 404))
    txn = f"EXIT-{RUN}"
    expect("pay-link: customer pays the balance (Helcim, simulated)", *call(
        "POST", f"/api/pay-link/{iid}/payments", AE,
        {"amount": float(balance), "payment_source": "Helcim", "transaction_number": txn, "notes": TAG},
        headers={"X-Pay-Link-Token": pl_token}))
    step("pay-link: single use (second payment refused)", call(
        "POST", f"/api/pay-link/{iid}/payments", AE,
        {"amount": 1, "payment_source": "Helcim", "transaction_number": txn + "b"},
        headers={"X-Pay-Link-Token": pl_token})[0] == 403)
    step("payment: same gateway transaction number refused (409)", call("POST", "/api/payments/create", A, {
        "order_id": oid, "invoice_id": iid, "amount": 1, "payment_source": "Helcim",
        "transaction_number": txn, "status": "Completed"})[0] == 409)
    inv_now = expect("invoice: read back", *call("GET", f"/api/invoices/id/{iid}", A))
    step("invoice: Paid, balance 0", inv_now["status"] == "Paid" and Decimal(str(inv_now["balance_due"])) == 0,
         (inv_now["status"], inv_now["balance_due"]))

    # derived order-view link (what staff email links to)
    link = expect("order link: staff mints a read link",
                  *call("GET", f"/api/orders/{oid}/link-token?exp={exp}&scope=read", A))
    link_token = link.get("order_link_token") or link.get("token")
    step("order link: token returned", bool(link_token), link)
    step("order link: customer reads the order with it",
         call("GET", f"/api/orders/full/{oid}", AE, headers={"X-Order-Token": link_token})[0] == 200)
    step("isolation: beta storefront key can't use alpha's order link",
         call("GET", f"/api/orders/full/{oid}", BE, headers={"X-Order-Token": link_token})[0] in (403, 404))

    # emails: inquiry records the SES outcome of both its emails
    inq = expect("email: storefront inquiry", *call("POST", "/api/notifications/inquiry", AE, {
        "first_name": "Exit", "last_name": f"Check {RUN}", "email": cli.customer_email,
        "message": f"Live exit check ({TAG}).", "subject": f"Exit check {RUN}"}))
    stored = {}
    for _ in range(10):
        time.sleep(2)
        status, resp = call("GET", f"/api/notifications/inquiries/{inq['inquiry_id']}", A)
        stored = data_of(resp) or {}
        if stored.get("customer_email_status") != "pending" and stored.get("internal_email_status") != "pending":
            break
    step("email: inquiry confirmation + store notification sent (SES)",
         stored.get("customer_email_status") == "sent" and stored.get("internal_email_status") == "sent",
         {k: stored.get(k) for k in ("customer_email_status", "internal_email_status")})

    print(f"\nExit check passed: {len(STEPS)} steps. Order {order['order_number']}, invoice {inv['invoice_number']}.")
    print(f"Check {cli.customer_email} and the store inbox for: order confirmation, payment receipts, "
          "inquiry confirmation and store notifications.")


if __name__ == "__main__":
    main()
