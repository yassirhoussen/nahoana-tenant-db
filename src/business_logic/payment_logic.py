import logging
import time
from datetime import datetime
from decimal import Decimal

from src.business_logic.order_logic import OrderLogic
from src.config.config import config
from src.dao.client_dao import ClientDAO
from src.dao.invoice_dao import InvoiceDAO
from src.dao.order_dao import OrderDAO
from src.dao.payment_claim_dao import PaymentClaimDAO
from src.dao.payment_dao import PaymentDAO
from src.models.constants import InvoiceStatus, OrderStatus, PaymentSource, PaymentStage, PaymentStatus
from src.models.payment import Payment
from src.services.email_service import EmailService

logger = logging.getLogger(__name__)

# Order/invoice states where money should never be accepted. Deliberately
# narrow: Delivered/Completed are terminal but still legitimately payable
# (a customer can owe a balance after fulfillment — see CLAUDE.md's Order
# Flow section), so only the "this is not happening" statuses are blocked.
_DEAD_ORDER_STATUSES = {OrderStatus.CANCELED}
_DEAD_INVOICE_STATUSES = {
    InvoiceStatus.CANCELLED,
    InvoiceStatus.REFUNDED,
    InvoiceStatus.CREDITED,
}

# Only gateway/external references are claimed. Internal numbers are not unique
# by construction (store credit uses STORE-CREDIT-<invoice_id>).
_CLAIMED_SOURCES = (PaymentSource.HELCIM, PaymentSource.SQUARE)
_DUPLICATE_CODE = "duplicate_transaction"
_FOLLOW_UP_ATTEMPTS = 3


class PaymentRejectedError(Exception):
    """Raised for business-rule payment rejections. Callers map status_code
    to the HTTP response (400 for input/outcome errors, 409 for conflicts)
    and add `.extra` (machine-readable fields) to the response body."""

    def __init__(self, message, status_code=400, **extra):
        super().__init__(message)
        self.status_code = status_code
        self.extra = extra


class PaymentLogic:
    """
    Shared payment-creation logic used by both POST /api/payments/create
    (staff/admin-operated) and the pay-link payments endpoint (self-serve,
    ecom-scoped). Callers are responsible for their own auth gate
    (order_access_allowed / validate_pay_link_token) before calling this —
    this class has no awareness of request/g/scope.
    """

    @staticmethod
    def is_payable(order, invoice) -> bool:
        """True if money can legitimately be accepted against this order/invoice."""
        if order.status in _DEAD_ORDER_STATUSES:
            return False
        if invoice.status in _DEAD_INVOICE_STATUSES:
            return False
        return True

    @staticmethod
    def find_recorded_payments(transaction_number):
        """Non-refund, Completed payments already carrying this transaction number."""
        existing = PaymentDAO.get_by_secondary_key(
            "TransactionNumberIndex", "transaction_number", transaction_number
        )
        return [
            p for p in (existing or [])
            if p.payment_stage != PaymentStage.REFUND
            and p.status == PaymentStatus.COMPLETED
        ]

    @staticmethod
    def duplicate_error(existing_payments, order, invoice):
        """
        The 409 for an already-recorded transaction number. payment_id is
        included only for a payment on this request's own order: `order` is
        what the caller was authorized against, and `invoice` counts only if
        it belongs to that order, so no other customer's ids are revealed.
        """
        extra = {"code": _DUPLICATE_CODE}
        own_invoice_id = invoice.invoice_id if invoice.order_id == order.order_id else None
        for payment in existing_payments:
            if payment.order_id == order.order_id or (
                own_invoice_id and payment.invoice_id == own_invoice_id
            ):
                extra["payment_id"] = payment.payment_id
                break
        return PaymentRejectedError(
            "A payment with this transaction number already exists", 409, **extra
        )

    @staticmethod
    def _needs_claim(payment):
        return bool(
            payment.transaction_number
            and payment.payment_source in _CLAIMED_SOURCES
            and payment.status == PaymentStatus.COMPLETED
            and payment.payment_stage != PaymentStage.REFUND
        )

    @staticmethod
    def create_payment(data: dict, order, invoice):
        """
        Validates and creates a Payment against the given order/invoice,
        cascading invoice/order status per OrderLogic.compute_payment_outcome,
        then fires the payment-received notification emails (best-effort).

        `data` is the raw payment payload (same shape POST /api/payments/create
        already accepts) with `order_id`/`invoice_id` already resolved into the
        `order`/`invoice` objects passed in. Raises PaymentRejectedError for
        business-rule violations; caller maps `.status_code` to the response.
        """
        if not PaymentLogic.is_payable(order, invoice):
            raise PaymentRejectedError("This invoice is no longer payable", 409)

        transaction_number = data.get("transaction_number")
        if transaction_number:
            existing = PaymentLogic.find_recorded_payments(transaction_number)
            if existing:
                raise PaymentLogic.duplicate_error(existing, order, invoice)

        payment_amount = Decimal(str(data.get("total", 0)))
        try:
            new_invoice_status, new_order_status, computed_payment_stage = (
                OrderLogic.compute_payment_outcome(
                    invoice.to_dict(),
                    payment_amount,
                    order.allow_partial_payment,
                    order.status,
                )
            )
        except ValueError as ve:
            raise PaymentRejectedError(str(ve), 400)

        # Override payment_stage with computed value (don't trust the caller)
        data = {**data, "payment_stage": computed_payment_stage}
        payment = Payment.from_dict(data)
        claimed = PaymentLogic._needs_claim(payment)
        # The lookup above is only a fast path: simultaneous requests can all
        # pass it. The claim is what lets exactly one of them through, so
        # nothing with a side effect may happen before this write.
        if claimed:
            if not PaymentDAO.save_with_claim(payment):
                claim = PaymentClaimDAO.get_for_transaction(payment.transaction_number)
                winner = PaymentDAO.get({"payment_id": claim.payment_id}) if claim else None
                raise PaymentLogic.duplicate_error([winner] if winner else [], order, invoice)
        else:
            payment = PaymentDAO.save(payment)

        try:
            invoice.status = new_invoice_status
            PaymentLogic._save_follow_up(InvoiceDAO, invoice, claimed)

            order.status = new_order_status
            PaymentLogic._save_follow_up(OrderDAO, order, claimed)
        except Exception:
            if claimed:
                # The money was taken and the claim is permanent, so the
                # payment stays; a retry gets duplicate_transaction.
                logger.critical(
                    "[payment_follow_up_failed] payment %s recorded but status update failed; "
                    "intended invoice %s -> %s, order %s -> %s",
                    payment.payment_id, invoice.invoice_id, new_invoice_status,
                    order.order_id, new_order_status,
                )
            else:
                PaymentDAO.delete({"payment_id": payment.payment_id})
            raise

        PaymentLogic._send_payment_received_emails(order, invoice, payment, computed_payment_stage)
        return payment, invoice, order

    @staticmethod
    def _save_follow_up(dao, obj, retry):
        attempts = _FOLLOW_UP_ATTEMPTS if retry else 1
        for attempt in range(1, attempts + 1):
            try:
                return dao.save(obj)
            except Exception:
                if attempt == attempts:
                    raise
                time.sleep(0.1 * attempt)

    @staticmethod
    def _send_payment_received_emails(order, invoice, payment, payment_stage):
        # Fire-and-forget: a failure here must never roll back the payment.
        try:
            from src.email_template.order_payment_received import generate_order_payment_received_email
            from src.email_template.customer_payment_receipt import generate_customer_payment_receipt_email

            client = ClientDAO.get({"client_id": order.client_id}) if order and order.client_id else None
            invoice_dict = invoice.to_dict()
            email_data = {
                "order": order.to_dict() if order else {},
                "invoice": invoice_dict,
                "payment": payment.to_dict(),
                "client": client.to_dict() if client else {},
                "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "payment_stage": payment_stage,
                "balance_due": invoice_dict["balance_due"],
            }
            order_number = order.order_number if order else payment.order_id
            email_svc = EmailService()

            store_name = config.get("STORE_NAME") or ""
            store_email = config.get("STORE_EMAIL") or ""

            plain_body, html_body = generate_order_payment_received_email(email_data)
            if store_email:
                email_svc.send_email(
                    to_address=store_email,
                    subject=f"[{store_name}] Payment Received — Order {order_number}" if store_name
                    else f"Payment Received — Order {order_number}",
                    body_text=plain_body,
                    body_html=html_body,
                )
            else:
                logger.warning("[payment_received_email] STORE_EMAIL not configured — internal notification skipped")

            client_email = client.email if client and getattr(client, "email", None) else None
            if client_email:
                cust_plain, cust_html = generate_customer_payment_receipt_email(email_data)
                email_svc.send_email(
                    to_address=client_email,
                    subject=f"Your {store_name} receipt — Order #{order_number}" if store_name
                    else f"Your receipt — Order #{order_number}",
                    body_text=cust_plain,
                    body_html=cust_html,
                )
        except Exception as email_err:
            logger.error(f"[payment_received_email] Failed to send notification: {email_err}")
