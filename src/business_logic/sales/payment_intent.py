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
import hmac
import secrets
import time
from decimal import Decimal

from src.config.config import config
from src.config.tenant_settings import current_settings
from src.dao.sales.pay_link_consumption_dao import PayLinkConsumptionDAO
from src.exceptions import NhBaseException, ValidationFailed
from src.models.sales.pay_link_consumption import PayLinkConsumption
from src.core.security.token_keys import sign_hex
from src.utils.utils import decimal_2_places
from src.core.base_logic import BaseLogic
from src.business_logic.sales.payment_schedule import PaymentSchedule
from src.business_logic.constants import BELOW_MINIMUM, NOT_ALLOWED, OVER, INVALID, MISMATCH, REUSED, _CODES, _TEXT


class PaymentIntent(BaseLogic):
    """Payment intents (docs/PAYMENT_INTENT_MINIMUM_DEPOSIT_PROPOSAL.md, accepted 2026-12-16)."""

    @classmethod
    def _money(cls, value) -> Decimal:
        return decimal_2_places(Decimal(str(value)))

    @classmethod
    def rule_violation(cls, invoice_dict, order, amount):
        """None when `amount` may be charged now, else (reason, extra) saying why not. Pure of side effects."""
        amount, balance = cls._money(amount), cls._money(invoice_dict.get("balance_due") or 0)
        if amount > balance:
            return OVER, {"balance_due": str(balance)}
        if amount == balance:
            return None
        # less than the whole balance: only on a partial-payment plan
        schedule = PaymentSchedule.for_invoice(invoice_dict, order)
        if schedule is None:
            return NOT_ALLOWED, {"allowed": [str(balance)]}
        minimum = cls._money(schedule["minimum_deposit"])
        if amount < minimum:
            return BELOW_MINIMUM, {"minimum": str(minimum)}
        if current_settings().partial_payment.intent_rule == "instalment_or_balance":
            allowed = [schedule["next"]["amount_due"]] if schedule["next"] else []
            if str(amount) not in allowed:
                return NOT_ALLOWED, {"allowed": [*allowed, str(balance)]}
        return None

    # ----- the token -------------------------------------------------------------------------------------------------------------

    @classmethod
    def _sign(cls, invoice_id, amount, exp, nonce) -> str:
        return sign_hex(config.get("PAY_LINK_TOKEN_SECRET"), f"intent:{invoice_id}:{amount}:{exp}:{nonce}")

    @classmethod
    def _burn_key(cls, invoice_id, nonce) -> PayLinkConsumption:
        return PayLinkConsumption(invoice_id=f"intent#{invoice_id}", exp=nonce)

    @classmethod
    def issue(cls, invoice, order, amount) -> dict:
        """An intent for charging `amount` now, or ValidationFailed (422) with the reason, before any money moves."""
        amount = cls._money(amount)
        if amount <= 0:
            raise ValidationFailed("amount must be greater than zero")
        broken = cls.rule_violation(invoice.to_dict(), order, amount)
        if broken:
            reason, extra = broken
            raise NhBaseException(f"{_TEXT[reason]} {cls._hint(extra)}".strip(), 422, _CODES[reason], data=extra)
        ttl = int(config.get("PAYMENT_INTENT_TTL_SECONDS") or 900)
        exp, nonce = int(time.time()) + ttl, secrets.randbits(48)
        return {"intent_token": f"{exp}~{amount}~{nonce}~{cls._sign(invoice.invoice_id, amount, exp, nonce)}", "amount": str(amount), "expires_in": ttl}

    @classmethod
    def _hint(cls, extra) -> str:
        if "minimum" in extra:
            return f"The minimum is {extra['minimum']}."
        if "allowed" in extra:
            return "Allowed: " + ", ".join(extra["allowed"]) + "."
        return ""

    @classmethod
    def _parse(cls, token, invoice_id):
        """(amount, exp, nonce) of a well-signed, unexpired token for this invoice, else None."""
        try:
            exp_s, amount_s, nonce_s, given = str(token).split("~", 3)
            exp, nonce, amount = int(exp_s), int(nonce_s), cls._money(amount_s)
        except (ValueError, ArithmeticError, TypeError):
            return None
        if exp <= int(time.time()) or not hmac.compare_digest(cls._sign(invoice_id, amount, exp, nonce), given):
            return None
        return amount, exp, nonce

    # ----- when the payment is recorded: flag, never refuse -------------------------------------------------------------------

    @classmethod
    def assess(cls, invoice, order, charged, token):
        """
        (review_reason, intent_id, burned): `review_reason` is None when the charge is fine. `burned` is the consumption row to release if
        the payment then fails to record. `charged` is the amount the payer's gateway took.
        """
        invoice_dict = invoice.to_dict()
        if not token:
            broken = cls.rule_violation(invoice_dict, order, min(cls._money(charged), cls._money(invoice_dict["balance_due"])))
            return (broken[0] if broken else None), None, None
        parsed = cls._parse(token, invoice.invoice_id)
        if parsed is None:
            return INVALID, None, None
        amount, _, nonce = parsed
        intent_id = f"{nonce}"
        if cls._money(charged) != amount:
            return MISMATCH, intent_id, None
        row = cls._burn_key(invoice.invoice_id, nonce)
        if not PayLinkConsumptionDAO.create_if_absent(row, condition_expr="attribute_not_exists(consumption_key)"):
            return REUSED, intent_id, None
        return None, intent_id, row

    @classmethod
    def release(cls, row) -> None:
        """The payment did not record: give the intent back so a retry with it works."""
        if row is not None:
            PayLinkConsumptionDAO.hard_delete({"consumption_key": row.consumption_key})
