"""
Payment intents (docs/PAYMENT_INTENT_MINIMUM_DEPOSIT_PROPOSAL.md, accepted 2026-12-16): ask before the gateway charges.

A payment is recorded after the gateway has already taken the money, so a rule about the *amount* cannot be enforced when it is
recorded (refusing it would leave money taken and nothing on file). The storefront therefore asks first:

    POST /api/pay-link/<invoice_id>/intent  {"amount": "30.00"}   ->  a signed, single-use, short-lived intent token
    (charge the gateway for exactly that amount)
    POST /api/pay-link/<invoice_id>/payments  {..., "intent_token": "<token>"}

`issue()` applies the tenant's rule and refuses (422, with a machine-readable code) an amount that breaks it, before any charge.
`assess()` runs when the payment is recorded and never refuses: a payment that carried a valid intent for that amount is recorded
normally; one that breaks a rule, or whose intent is missing, wrong, used or expired, is recorded anyway and flagged
`needs_review` with a reason, so staff can top it up or refund it (the money has moved, so it is never dropped).

The rule (`settings.partial_payment.intent_rule`):
  minimum_deposit (default, every tenant): the first payment of a plan is at least the minimum deposit; nothing exceeds the balance.
  instalment_or_balance: also, every payment is the next instalment's amount or the whole balance.
Paying the whole balance is always allowed. An order that does not allow partial payment can only be paid in full.

The token is `<exp>~<amount>~<nonce>~<hmac>`, signed with the tenant's pay-link key; only the single-use nonce is stored (as a
PayLinkConsumption row with an `intent#` key, written by one conditional put).
"""
import hashlib
import hmac
import secrets
import time
from decimal import Decimal

from src.business_logic import payment_schedule
from src.config.config import config
from src.config.tenant_settings import current_settings
from src.dao.pay_link_consumption_dao import PayLinkConsumptionDAO
from src.exceptions import AppError, ValidationFailed
from src.models.constants import ErrorCode
from src.models.pay_link_consumption import PayLinkConsumption
from src.utils.features import feature_enabled
from src.utils.token_keys import tenant_token_key
from src.utils.utils import decimal_2_places

BELOW_MINIMUM, NOT_ALLOWED, OVER = "below_minimum_deposit", "not_an_allowed_amount", "over_balance"
INVALID, MISMATCH, REUSED = "intent_invalid", "intent_mismatch", "intent_reused"


def _money(value) -> Decimal:
    return decimal_2_places(Decimal(str(value)))


def rule_violation(invoice_dict, order, amount):
    """None when `amount` may be charged now, else (reason, extra) saying why not. Pure of side effects."""
    amount, balance = _money(amount), _money(invoice_dict.get("balance_due") or 0)
    if amount > balance:
        return OVER, {"balance_due": str(balance)}
    if amount == balance:
        return None
    # less than the whole balance: only on a partial-payment plan
    schedule = payment_schedule.for_invoice(invoice_dict, order)
    if schedule is None:
        return NOT_ALLOWED, {"allowed": [str(balance)]}
    minimum = _money(schedule["minimum_deposit"])
    if amount < minimum:
        return BELOW_MINIMUM, {"minimum": str(minimum)}
    if current_settings().partial_payment.intent_rule == "instalment_or_balance":
        allowed = [schedule["next"]["amount_due"]] if schedule["next"] else []
        if str(amount) not in allowed:
            return NOT_ALLOWED, {"allowed": [*allowed, str(balance)]}
    return None


_CODES = {OVER: ErrorCode.OVER_BALANCE, BELOW_MINIMUM: ErrorCode.BELOW_MINIMUM_DEPOSIT, NOT_ALLOWED: ErrorCode.AMOUNT_NOT_ALLOWED}
_TEXT = {OVER: "That is more than the balance due.", BELOW_MINIMUM: "That is below the minimum deposit.",
         NOT_ALLOWED: "That amount is not allowed for this order."}


# ----- the token -------------------------------------------------------------------------------------------------------------

def _sign(invoice_id, amount, exp, nonce) -> str:
    key = tenant_token_key(config.get("PAY_LINK_TOKEN_SECRET"))
    return hmac.new(key, f"intent:{invoice_id}:{amount}:{exp}:{nonce}".encode(), hashlib.sha256).hexdigest()


def _burn_key(invoice_id, nonce) -> PayLinkConsumption:
    return PayLinkConsumption(invoice_id=f"intent#{invoice_id}", exp=nonce)


def issue(invoice, order, amount) -> dict:
    """An intent for charging `amount` now, or ValidationFailed (422) with the reason, before any money moves."""
    amount = _money(amount)
    if amount <= 0:
        raise ValidationFailed("amount must be greater than zero")
    broken = rule_violation(invoice.to_dict(), order, amount)
    if broken:
        reason, extra = broken
        raise AppError(f"{_TEXT[reason]} {_hint(extra)}".strip(), 422, _CODES[reason], data=extra)
    ttl = int(config.get("PAYMENT_INTENT_TTL_SECONDS") or 900)
    exp, nonce = int(time.time()) + ttl, secrets.randbits(48)
    return {"intent_token": f"{exp}~{amount}~{nonce}~{_sign(invoice.invoice_id, amount, exp, nonce)}", "amount": str(amount), "expires_in": ttl}


def _hint(extra) -> str:
    if "minimum" in extra:
        return f"The minimum is {extra['minimum']}."
    if "allowed" in extra:
        return "Allowed: " + ", ".join(extra["allowed"]) + "."
    return ""


def _parse(token, invoice_id):
    """(amount, exp, nonce) of a well-signed, unexpired token for this invoice, else None."""
    try:
        exp_s, amount_s, nonce_s, given = str(token).split("~", 3)
        exp, nonce, amount = int(exp_s), int(nonce_s), _money(amount_s)
    except (ValueError, ArithmeticError, TypeError):
        return None
    if exp <= int(time.time()) or not hmac.compare_digest(_sign(invoice_id, amount, exp, nonce), given):
        return None
    return amount, exp, nonce


# ----- when the payment is recorded: flag, never refuse -------------------------------------------------------------------

def assess(invoice, order, charged, token):
    """
    (review_reason, intent_id, burned): `review_reason` is None when the charge is fine. `burned` is the consumption row to release if
    the payment then fails to record. `charged` is the amount the payer's gateway took.
    """
    invoice_dict = invoice.to_dict()
    if not token:
        broken = rule_violation(invoice_dict, order, min(_money(charged), _money(invoice_dict["balance_due"])))
        return (broken[0] if broken else None), None, None
    parsed = _parse(token, invoice.invoice_id)
    if parsed is None:
        return INVALID, None, None
    amount, _, nonce = parsed
    intent_id = f"{nonce}"
    if _money(charged) != amount:
        return MISMATCH, intent_id, None
    row = _burn_key(invoice.invoice_id, nonce)
    if not PayLinkConsumptionDAO.create_if_absent(row, condition_expr="attribute_not_exists(consumption_key)"):
        return REUSED, intent_id, None
    return None, intent_id, row


def release(row) -> None:
    """The payment did not record: give the intent back so a retry with it works."""
    if row is not None:
        PayLinkConsumptionDAO.hard_delete({"consumption_key": row.consumption_key})
