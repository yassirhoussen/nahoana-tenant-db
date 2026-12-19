"""
The pay-link rules (docs/new/PAY_LINK_NOTIFICATION_HANDLERS.md): minting a link, what the payer's page may see, and
paying through it. Handlers parse and authenticate (`validate_pay_link_token`); nothing here knows `request` or `g`.
"""
import logging
import time
from decimal import Decimal

from src.business_logic.sales.payment_logic import PaymentLogic
from src.config.config import config
from src.dao.customer.client_dao import ClientDAO
from src.dao.sales.invoice_dao import InvoiceDAO
from src.dao.sales.order_dao import OrderDAO
from src.dao.sales.pay_link_consumption_dao import PayLinkConsumptionDAO
from src.exceptions import NhBaseException, Conflict, Forbidden, NotFound, PaymentRejectedError, ValidationFailed
from src.models.constants import PaymentMethod, PaymentType
from src.models.sales.pay_link_consumption import PayLinkConsumption
from src.services import metrics
from src.core.security.pay_link_access_control import mint_pay_link_token
from src.core.base_logic import BaseLogic
from src.business_logic.sales.payment_intent import PaymentIntent
from src.business_logic.sales.payment_schedule import PaymentSchedule
from src.business_logic.constants import FORWARDED

logger = logging.getLogger(__name__)


class PayLinkLogic(BaseLogic):
    """The pay-link rules (docs/new/PAY_LINK_NOTIFICATION_HANDLERS.md)."""

    @classmethod
    def require_secret(cls):
        """500 when the signing secret isn't configured (there is no start-up hook to fail earlier)."""
        if not config.get("PAY_LINK_TOKEN_SECRET"):
            logger.critical("PAY_LINK_TOKEN_SECRET is not configured")
            raise NhBaseException("Pay-link service unavailable", 500)

    @classmethod
    def mint(cls, invoice_id, exp):
        """A new token for an invoice; supersedes any earlier one. `exp` is a unix time."""
        invoice = InvoiceDAO.get({"invoice_id": invoice_id})
        if not invoice:
            raise NotFound("Invoice not found")
        now = int(time.time())
        if exp <= now or exp > now + config.get("MAX_PAY_LINK_TTL_SECONDS"):
            raise ValidationFailed("exp must be in the future and within the allowed pay-link TTL")
        order = OrderDAO.get({"order_id": invoice.order_id})
        if not order:
            raise NotFound("Order not found")
        if not PaymentLogic.is_payable(order, invoice):
            raise Conflict("This invoice is no longer payable")
        token = mint_pay_link_token(invoice, exp)
        invoice.active_pay_link_exp = exp
        InvoiceDAO.save(invoice)
        return token

    @classmethod
    def public_view(cls, invoice):
        """The narrow answer the payer's page gets: never the full invoice, order or client."""
        order = OrderDAO.get({"order_id": invoice.order_id})
        if not order:
            raise Forbidden("Forbidden")
        client = ClientDAO.get({"client_id": invoice.client_id}) if invoice.client_id else None
        invoice_dict = invoice.to_dict()
        schedule = PaymentSchedule.for_invoice(invoice_dict, order)
        return {
            "invoice": {"invoice_number": invoice.invoice_number, "balance_due": invoice_dict["balance_due"], "status": invoice.status},
            # What the payer's page needs to offer the right amount: the instalments, which is next and what is due on it.
            "payment_schedule": {k: schedule[k] for k in ("paid_percent", "instalments", "next", "minimum_deposit", "overdue", "overdue_amount") if k in schedule} if schedule else None,
            "order": {"order_id": order.order_id, "allow_partial_payment": order.allow_partial_payment, "status": order.status},
            "client": {"first_name": client.first_name, "last_name": client.last_name, "email": client.email} if client else None,
        }

    @classmethod
    def intent(cls, invoice, amount):
        """May `amount` be charged now? An intent token if so, 422 with the reason if not (payment_intent.py). Charges nothing."""
        order = OrderDAO.get({"order_id": invoice.order_id})
        if not order:
            raise Forbidden("Forbidden")
        if not PaymentLogic.is_payable(order, invoice):
            raise Conflict("This invoice is no longer payable")
        return PaymentIntent.issue(invoice, order, amount)

    @classmethod
    def pay(cls, invoice, exp, data):
        """
        Record a gateway payment through a link, once. `data` is the cleaned body (amount, payment_source,
        transaction_number, optional detail). Charges min(amount, balance_due). The link is reserved first (an atomic
        conditional write is the real single-use gate); a failed charge releases the reservation so a retry with the
        same still-live link works. Returns (payment, fresh invoice).
        """
        order = OrderDAO.get({"order_id": invoice.order_id})
        if not order:
            raise Forbidden("Forbidden")
        if not PaymentLogic.is_payable(order, invoice):
            raise Conflict("This invoice is no longer payable")
        transaction_number = data["transaction_number"]
        balance_due = Decimal(invoice.to_dict()["balance_due"])
        if balance_due <= 0:
            # If this very transaction paid the invoice off (a retry, or losing a race), say so instead of "nothing owed".
            existing = PaymentLogic.find_recorded_payments(transaction_number)
            if existing:
                raise PaymentLogic.duplicate_error(existing, order, invoice)
            raise Conflict("This invoice has no outstanding balance")
        applied = min(data["amount"], balance_due)
        if applied <= 0:
            raise ValidationFailed("amount must be greater than zero")

        key = {"consumption_key": PayLinkConsumption.key_for(invoice.invoice_id, exp)}
        reserved = PayLinkConsumptionDAO.create_if_absent(
            PayLinkConsumption(invoice_id=invoice.invoice_id, exp=exp), condition_expr="attribute_not_exists(consumption_key)")
        if not reserved:
            raise Forbidden("Forbidden")

        # The money has already moved, so nothing below refuses the payment: a charge that breaks the tenant's amount rules, or that
        # carries a missing / wrong / used / expired intent, is recorded and flagged for staff (payment_intent.py).
        review_reason, intent_id, burned = PaymentIntent.assess(invoice, order, data["amount"], data.get("intent_token"))
        payment_data = {
            "order_id": invoice.order_id, "invoice_id": invoice.invoice_id, "total": str(applied),
            "payment_type": data.get("payment_type") or PaymentType.CREDIT_CARD, "payment_method": PaymentMethod.ONLINE,
            "payment_source": data["payment_source"], "transaction_number": transaction_number, "client_id": invoice.client_id,
            "needs_review": bool(review_reason), "review_reason": review_reason, "intent_id": intent_id,
        }
        for field in FORWARDED:          # only when sent, so absent keys keep Payment.from_dict's own defaults
            if data.get(field) is not None:
                payment_data[field] = str(data[field]) if isinstance(data[field], Decimal) else data[field]
        try:
            payment, invoice, order = PaymentLogic.create_payment(payment_data, order, invoice)
        except Exception as e:
            PayLinkConsumptionDAO.hard_delete(key)        # the charge never landed: release the link
            PaymentIntent.release(burned)                # ... and the intent
            if not isinstance(e, (PaymentRejectedError, NhBaseException)):
                logger.error("pay-link payment failed: %s", e, exc_info=True)
            raise
        PayLinkConsumptionDAO.save(PayLinkConsumption(invoice_id=invoice.invoice_id, exp=exp, payment_id=payment.payment_id))
        if review_reason:
            logger.warning("payment %s recorded and flagged for review: %s", payment.payment_id, review_reason)
            metrics.emit("PaymentNeedsReview")
        return payment, InvoiceDAO.get({"invoice_id": invoice.invoice_id})
