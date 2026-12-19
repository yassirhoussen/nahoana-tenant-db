"""
Payment intents (docs/PAYMENT_INTENT_MINIMUM_DEPOSIT_PROPOSAL.md; src/business_logic/sales/payment_intent.py). Offline, on moto:

    python3 tests/test_payment_intent.py

Covers: the default rule (minimum deposit + balance cap), the stricter `instalment_or_balance` rule, the intent token (single use,
amount-bound, expiry, forged), and the fallback: a charge that breaks a rule or carries no/bad intent is recorded and flagged
`needs_review`, then resolved by staff. Reuses the harness of tests/test_payment_schedule.py.
"""
import sys
import time

sys.path.insert(0, "tests")
import test_payment_schedule as T  # noqa: E402

from src.business_logic.sales.pay_link_logic import PayLinkLogic  # noqa: E402
from src.dao.sales.payment_dao import PaymentDAO  # noqa: E402
from src.dao.tenant.tenant_dao import TenantDAO  # noqa: E402
from src.utils.tenant_context import tenant_scope  # noqa: E402

_n = [0]


def plan(total=100, paid=0):
    """(invoice_id, order_id, pay-link headers) for a fresh partial-payment order in tenant a."""
    T.set_features(partial_payment=True)
    T.settings(min_order_value=0, prep_gate_percent=0, intent_rule="minimum_deposit")
    client_id, order_id, invoice_id = T.paid_setup(total=total, partial=True)
    if paid:
        T.pay("a", order_id, invoice_id, paid, f"seed-{invoice_id}")
    with tenant_scope(TenantDAO.get("a")):
        token = PayLinkLogic.mint(invoice_id, int(time.time()) + 3600)
    return invoice_id, order_id, {"X-Pay-Link-Token": token}


def intent(invoice_id, headers, amount):
    return T.post_with(f"/api/pay-link/{invoice_id}/intent", T.ECOM["a"], {"amount": str(amount)}, **headers)


def record(invoice_id, headers, amount, intent_token=None):
    _n[0] += 1
    body = {"amount": str(amount), "payment_source": "Helcim", "transaction_number": f"gw-{invoice_id}-{_n[0]}"}
    if intent_token:
        body["intent_token"] = intent_token
    return T.post_with(f"/api/pay-link/{invoice_id}/payments", T.ECOM["a"], body, **headers)


def stored(payment_id):
    with tenant_scope(TenantDAO.get("a")):
        return PaymentDAO.get({"payment_id": payment_id})


def check_default_rule():
    invoice_id, _, h = plan()
    status, body = intent(invoice_id, h, 10)
    assert status == 422 and body["error_code"] == "BELOW_MINIMUM_DEPOSIT" and body["data"]["minimum"] == "30.00", (status, body)
    status, body = intent(invoice_id, h, 150)
    assert status == 422 and body["error_code"] == "OVER_BALANCE", body
    status, body = intent(invoice_id, h, 0)
    assert status == 400, body
    for amount in (30, 55, 100):                       # the minimum, anything above it, and the whole balance
        status, body = intent(invoice_id, h, amount)
        assert status == 201 and body["data"]["intent_token"] and body["data"]["amount"] == f"{amount}.00", (amount, body)
    # once the minimum is paid, a smaller top-up is fine under the default rule
    invoice_id, _, h = plan(paid=30)
    assert intent(invoice_id, h, 5)[0] == 201
    # an order that does not allow partial payment can only be paid in full
    T.set_features(partial_payment=True)
    c, o = T.seed("a", partial=False)
    i = T.make_invoice("a", c, o, total=80)
    with tenant_scope(TenantDAO.get("a")):
        h2 = {"X-Pay-Link-Token": PayLinkLogic.mint(i, int(time.time()) + 3600)}
    status, body = intent(i, h2, 20)
    assert status == 422 and body["error_code"] == "AMOUNT_NOT_ALLOWED" and body["data"]["allowed"] == ["80.00"], body
    assert intent(i, h2, 80)[0] == 201
    print("PASS default rule: minimum deposit, balance cap, full balance always, non-partial order pays in full")


def check_instalment_rule():
    invoice_id, _, h = plan()
    T.settings(intent_rule="instalment_or_balance")
    status, body = intent(invoice_id, h, 50)
    assert status == 422 and body["error_code"] == "AMOUNT_NOT_ALLOWED" and body["data"]["allowed"] == ["30.00", "100.00"], body
    assert intent(invoice_id, h, 30)[0] == 201 and intent(invoice_id, h, 100)[0] == 201
    assert intent(invoice_id, h, 10)[1]["error_code"] == "BELOW_MINIMUM_DEPOSIT"
    T.settings(intent_rule="minimum_deposit")
    assert intent(invoice_id, h, 50)[0] == 201, "back on the default rule"
    print("PASS instalment_or_balance rule: next instalment or the whole balance")


def check_flow():
    invoice_id, _, h = plan()
    token = intent(invoice_id, h, 30)[1]["data"]["intent_token"]
    status, body = record(invoice_id, h, 30, token)
    assert status == 201, body
    p = stored(body["data"]["payment_id"])
    assert not p.needs_review and p.review_reason is None and p.intent_id, p.to_dict()
    # an intent is single-use: a second charge under it is recorded, flagged
    invoice_id, _, h = plan()
    token = intent(invoice_id, h, 30)[1]["data"]["intent_token"]
    assert record(invoice_id, h, 30, token)[0] == 201
    # the pay link itself is single-use, so use a fresh link on the same invoice for the reuse
    with tenant_scope(TenantDAO.get("a")):
        h = {"X-Pay-Link-Token": PayLinkLogic.mint(invoice_id, int(time.time()) + 3601)}
    status, body = record(invoice_id, h, 30, token)
    assert status == 201 and stored(body["data"]["payment_id"]).review_reason == "intent_reused", body
    # wrong amount for the intent
    invoice_id, _, h = plan()
    token = intent(invoice_id, h, 30)[1]["data"]["intent_token"]
    status, body = record(invoice_id, h, 50, token)
    p = stored(body["data"]["payment_id"])
    assert status == 201 and p.needs_review and p.review_reason == "intent_mismatch", p.to_dict()
    # forged / garbage / expired
    for bad in ("garbage", token[:-4] + "0000"):
        invoice_id, _, h = plan()
        status, body = record(invoice_id, h, 30, bad)
        assert status == 201 and stored(body["data"]["payment_id"]).review_reason == "intent_invalid", (bad, body)
    invoice_id, _, h = plan()
    from src.config.config import config
    config["PAYMENT_INTENT_TTL_SECONDS"] = -5
    try:
        expired = intent(invoice_id, h, 30)[1]["data"]["intent_token"]
    finally:
        config["PAYMENT_INTENT_TTL_SECONDS"] = 900
    status, body = record(invoice_id, h, 30, expired)
    assert status == 201 and stored(body["data"]["payment_id"]).review_reason == "intent_invalid", body
    # an intent for another invoice does not carry over
    other, _, ho = plan()
    foreign = intent(other, ho, 30)[1]["data"]["intent_token"]
    invoice_id, _, h = plan()
    assert stored(record(invoice_id, h, 30, foreign)[1]["data"]["payment_id"]).review_reason == "intent_invalid"
    print("PASS intent token: recorded clean when it matches; reuse, wrong amount, forged, expired, foreign -> recorded and flagged")


def check_fallback_without_intent():
    invoice_id, _, h = plan()
    status, body = record(invoice_id, h, 10)             # below the minimum, no intent: money moved, so recorded and flagged
    p = stored(body["data"]["payment_id"])
    assert status == 201 and p.needs_review and p.review_reason == "below_minimum_deposit", p.to_dict()
    invoice_id, _, h = plan()
    status, body = record(invoice_id, h, 30)             # a compliant charge without an intent keeps working, unflagged
    assert status == 201 and not stored(body["data"]["payment_id"]).needs_review
    invoice_id, _, h = plan()
    T.settings(intent_rule="instalment_or_balance")
    status, body = record(invoice_id, h, 50)
    assert stored(body["data"]["payment_id"]).review_reason == "not_an_allowed_amount"
    T.settings(intent_rule="minimum_deposit")
    invoice_id, _, h = plan()
    status, body = record(invoice_id, h, 250)            # more than the balance: charged min(amount, balance), flagged
    p = stored(body["data"]["payment_id"])
    assert status == 201 and str(p.total) in ("100", "100.00") and not p.needs_review, p.to_dict()
    print("PASS fallback: below-minimum and not-allowed charges are recorded and flagged; compliant ones are not")


def check_review_routes():
    A = T.KEYS["a"]
    invoice_id, _, h = plan()
    payment_id = record(invoice_id, h, 10)[1]["data"]["payment_id"]
    status, body = T.call("GET", "/api/payments/review", A)
    assert status == 200 and payment_id in [p["payment_id"] for p in body["data"]] and all(p["needs_review"] for p in body["data"]), body
    status, body = T.call("POST", f"/api/payments/review/{payment_id}/resolve", A, {})
    assert status == 400, body
    status, body = T.call("POST", f"/api/payments/review/{payment_id}/resolve", A, {"note": "customer topped up by e-transfer"})
    assert status == 200 and not body["data"]["needs_review"] and body["data"]["review_reason"] == "below_minimum_deposit" \
        and body["data"]["review_note"] and body["data"]["reviewed_at"], body
    assert payment_id not in [p["payment_id"] for p in T.call("GET", "/api/payments/review", A)[1]["data"]]
    assert T.call("POST", f"/api/payments/review/{payment_id}/resolve", A, {"note": "again"})[0] == 409
    assert T.call("POST", "/api/payments/review/nope/resolve", A, {"note": "x"})[0] == 404
    # the storefront key cannot reach the review routes; the other tenant sees none of it
    assert T.call("GET", "/api/payments/review", T.ECOM["a"])[0] == 403
    assert T.call("GET", "/api/payments/review", T.KEYS["b"])[1]["data"] == []
    print("PASS review routes: list, resolve with a note (once), storefront key refused, tenant-isolated")


def check_settings():
    from src.models.tenant.tenant_settings import TenantSettings
    v = lambda **parts: TenantSettings.validate(parts, require_complete=False)
    assert v(partial_payment={"intent_rule": "instalment_or_balance"}) == [] and v(partial_payment={"intent_rule": "whatever"})
    assert TenantSettings.from_dict({}).partial_payment.intent_rule == "minimum_deposit", "the default for every tenant"
    print("PASS settings: intent_rule values and default")


if __name__ == "__main__":
    T.setup()
    check_settings()
    check_default_rule()
    check_instalment_rule()
    check_flow()
    check_fallback_without_intent()
    check_review_routes()
    print("\nAll payment intent checks passed.")
