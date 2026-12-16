import logging
import time
from datetime import datetime
from decimal import Decimal

from src.business_logic import inventory_logic
from src.business_logic.order_logic import OrderLogic
from src.config.tenant_settings import current_settings
from src.dao.base_dao import transact_save
from src.dao.client_dao import ClientDAO
from src.dao.invoice_dao import InvoiceDAO
from src.dao.order_dao import OrderDAO
from src.dao.payment_claim_dao import PaymentClaimDAO
from src.dao.payment_dao import PaymentDAO
from src.dao.client_credit_dao import ClientCreditDAO
from src.exceptions import Conflict, NotFound, PaymentRejectedError, ValidationFailed
from src.models.constants import InvoiceStatus, OrderStatus, PaymentSource, PaymentStage, PaymentStatus
from src.models.client_credit import ClientCreditEntry
from src.models.payment import Payment
from src.services.email_service import EmailService
from src.services import audit, metrics
from src.services.audit import AuditType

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

# Refunds (docs/new/CLIENT_INVOICE_PAYMENT_HANDLERS.md). Order statuses a refund may start from, invoice statuses
# that are already final, and the sources a refund can be recorded for without a gateway call.
REFUNDABLE_ORDER_STATUSES = {OrderStatus.DEPOSIT_RECEIVED, OrderStatus.PAYMENT_RECEIVED, OrderStatus.DELIVERED, OrderStatus.COMPLETED}
TERMINAL_INVOICE_STATUSES = {InvoiceStatus.REFUNDED, InvoiceStatus.CANCELLED}
MANUAL_REFUND_SOURCES = (PaymentSource.SQUARE, PaymentSource.CASH, PaymentSource.ETRANSFER, PaymentSource.INTERNAL)
# Statuses a payment can still leave for Canceled / Failed: only one that has not settled.
SETTLEABLE_STATUSES = {PaymentStatus.PENDING}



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
        added = audit.build(
            AuditType.PAYMENT_ADDED, target_type="payment", target_id=payment.payment_id,
            changes=[audit.change("order_id", None, payment.order_id), audit.change("total", None, payment.total),
                     audit.change("payment_source", None, payment.payment_source),
                     audit.change("payment_stage", None, payment.payment_stage)])
        # The lookup above is only a fast path: simultaneous requests can all
        # pass it. The claim is what lets exactly one of them through, so
        # nothing with a side effect may happen before this write.
        if claimed:
            if not PaymentDAO.save_with_claim(payment, audit.op(added)):
                claim = PaymentClaimDAO.get_for_transaction(payment.transaction_number)
                winner = PaymentDAO.get({"payment_id": claim.payment_id}) if claim else None
                raise PaymentLogic.duplicate_error([winner] if winner else [], order, invoice)
        else:
            payment = PaymentDAO.save_with(payment, audit.op(added))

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

        metrics.emit("PaymentsCreated")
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

            store_name = current_settings().store.name
            store_email = current_settings().internal_orders_email()

            plain_body, html_body = generate_order_payment_received_email(email_data)
            email_svc.send_email(
                to_address=store_email,
                subject=f"[{store_name}] Payment Received — Order {order_number}",
                body_text=plain_body,
                body_html=html_body,
            )

            client_email = client.email if client and getattr(client, "email", None) else None
            if client_email:
                cust_plain, cust_html = generate_customer_payment_receipt_email(email_data)
                email_svc.send_email(
                    to_address=client_email,
                    subject=f"Your {store_name} receipt — Order #{order_number}",
                    body_text=cust_plain,
                    body_html=cust_html,
                )
        except Exception as email_err:
            logger.error(f"[payment_received_email] Failed to send notification: {email_err}")

    # ----- refunds ----------------------------------------------------------------------------------

    @staticmethod
    def refund_amount(payment, invoice) -> Decimal:
        """What goes back: the invoice's total before the card charge (the charge is never refunded), else the
        payment's total minus its own charge."""
        if invoice is not None and invoice.total_before_charge is not None:
            try:
                return Decimal(str(invoice.total_before_charge))
            except Exception:  # noqa: BLE001
                pass
        try:
            return Decimal(str(payment.total or 0)) - Decimal(str(payment.charge_amount or 0))
        except Exception:  # noqa: BLE001
            return Decimal(str(payment.total or 0))

    @staticmethod
    def refund(payment_id, *, manual, payment_source=None, reason="", manual_ref=""):
        """
        Refund one payment in full and cascade: the payment -> Refunded, its invoice -> Refunded, its order ->
        Canceled, plus a negative `Refund` payment record. No money moves here: the caller (or staff) reverses it
        at the gateway / in person.

        manual=True  (POST /refund/manual): only a Completed payment, source Cash/Square/E-Transfer/Internal taken
                     from the request, an invoice already final or an order already Canceled is a 409.
        manual=False (DELETE /refund): any payment not yet refunded, the source is the original's.

        Returns {"payment", "refund", "invoice", "order", "amount", "manual_ref"}. Raises NotFound,
        ValidationFailed (400) or Conflict (409).
        """
        original = PaymentDAO.get({"payment_id": payment_id})
        if not original:
            raise NotFound("Payment not found")
        if original.status == PaymentStatus.REFUNDED:
            raise ValidationFailed("This payment has already been refunded")
        if manual and original.status != PaymentStatus.COMPLETED:
            raise ValidationFailed(f"Payment is not in a refundable state (current status: '{original.status}'). "
                                   "Only Completed payments can be refunded.")
        order = OrderDAO.get({"order_id": original.order_id})
        if not order:
            raise NotFound("Linked order not found")
        if order.status not in REFUNDABLE_ORDER_STATUSES:
            raise ValidationFailed(f"Refund not allowed at order status '{order.status}'. "
                                   f"Allowed: {', '.join(sorted(REFUNDABLE_ORDER_STATUSES))}")
        invoice = InvoiceDAO.get({"invoice_id": original.invoice_id}) if original.invoice_id else None
        if manual:
            if invoice and invoice.status in TERMINAL_INVOICE_STATUSES:
                raise Conflict(f"Invoice is already in a terminal state ('{invoice.status}') and cannot be refunded.")
            if order.status == OrderStatus.CANCELED:
                raise Conflict("Order is already cancelled.")

        amount = PaymentLogic.refund_amount(original, invoice)
        if manual:
            parts = [f"Manual refund for payment {original.payment_id}"]
            if reason:
                parts.append(f"Reason: {reason}")
            if manual_ref:
                parts.append(f"Ref: {manual_ref}")
            notes = ". ".join(parts)
        else:
            notes = f"Refund for payment {original.payment_id}" + (f". Reason: {reason}" if reason else "")
        refund = Payment(
            order_id=original.order_id, invoice_id=original.invoice_id,
            client_id=getattr(original, "client_id", None),        # carried forward so a client merge re-points it
            total=-amount,                                          # negative: money going back
            sub_total=original.sub_total, tax=original.tax, discount=original.discount,
            charge_type=None, charge_amount=None,                   # the charge is not refundable, not carried over
            payment_type=original.payment_type,
            payment_source=payment_source if manual else getattr(original, "payment_source", None),
            PaymentMethod=original.payment_method,
            payment_stage=PaymentStage.REFUND, status=PaymentStatus.REFUNDED,
            transaction_number=f"{'MANUAL-REFUND' if manual else 'REFUND'}-{original.transaction_number or original.payment_id}",
            payment_datetime=datetime.now(), notes=notes, parent_payment_id=original.payment_id,
        )
        # The refund record, the original, the invoice and the order change together with their audit events:
        # one transaction, so no refund is ever half done and none goes unrecorded.
        original_status = original.status
        original.status = PaymentStatus.REFUNDED
        if manual:
            original.notes = ((original.notes or "") + " | " + notes).strip(" |")
        pairs = [(PaymentDAO, refund), (PaymentDAO, original)]
        events = [audit.build(
            AuditType.REFUND, target_type="payment", target_id=original.payment_id,
            changes=[audit.change("status", original_status, PaymentStatus.REFUNDED),
                     audit.change("refund_amount", None, str(amount)),
                     audit.change("payment_source", None, refund.payment_source)])]
        if invoice:
            invoice_status, invoice.status = invoice.status, InvoiceStatus.REFUNDED
            pairs.append((InvoiceDAO, invoice))
            events.append(audit.build(AuditType.INVOICE_STATUS_CHANGED, target_type="invoice", target_id=invoice.invoice_id,
                                      changes=[audit.change("status", invoice_status, InvoiceStatus.REFUNDED)]))
        order_status, order.status = order.status, OrderStatus.CANCELED
        pairs.append((OrderDAO, order))
        events.append(audit.build(AuditType.ORDER_CANCELED, target_type="order", target_id=order.order_id,
                                  changes=[audit.change("status", order_status, OrderStatus.CANCELED),
                                           audit.change("because", None, f"payment {original.payment_id} refunded")]))
        transact_save(pairs, *[audit.op(e) for e in events])
        inventory_logic.sync_order(order)         # the order is Canceled: its stock goes back (no-op unless inventory is on)
        return {"payment": original, "refund": refund, "invoice": invoice, "order": order, "amount": amount,
                "manual_ref": manual_ref or None}

    # ----- cancel / fail a payment that has not settled ---------------------------------------------------

    @staticmethod
    def settle_as(payment_id, status):
        """Pending -> Canceled or Failed. A payment that already settled (Completed, Refunded, ...) is a 409:
        its invoice and order were already moved by it."""
        payment = PaymentDAO.get({"payment_id": payment_id})
        if not payment:
            raise NotFound("Payment not found")
        if payment.status not in SETTLEABLE_STATUSES:
            raise Conflict(f"Only a Pending payment can be marked {status} (this one is '{payment.status}')")
        payment.status = status
        return PaymentDAO.save(payment)

    # ----- store credit ----------------------------------------------------------------------------------

    @staticmethod
    def redeem_credit(invoice_id, order_id, client_id, amount: Decimal, payment_source="Store Credit"):
        """
        Pay (part of) an invoice from the client's store credit: an Internal payment plus a negative credit-ledger
        entry. If a later write fails, what was already written is removed again (there is no multi-table
        transaction here), so the balance and the invoice never disagree.
        Returns {"payment", "credit_entry", "invoice", "order"}.
        """
        if amount <= 0:
            raise ValidationFailed("Amount must be positive")
        invoice = InvoiceDAO.get({"invoice_id": invoice_id})
        if not invoice:
            raise NotFound("Invoice not found")
        order = OrderDAO.get({"order_id": order_id})
        if not order:
            raise NotFound("Order not found")
        if invoice.order_id != order.order_id:
            raise ValidationFailed("The invoice does not belong to this order")
        if not PaymentLogic.is_payable(order, invoice):
            raise Conflict("This invoice is no longer payable")
        available = ClientCreditDAO.get_credit_balance(client_id)
        if amount > available:
            raise ValidationFailed(f"Insufficient credit balance. Available: {available}, requested: {amount}")
        invoice_dict = invoice.to_dict()
        balance_due = Decimal(str(invoice_dict.get("balance_due", 0)))
        if amount > balance_due:
            raise ValidationFailed(f"Credit amount {amount} exceeds invoice balance due {balance_due}")
        # Worked out BEFORE the payment is saved: balance_due is the state without it.
        try:
            new_invoice_status, new_order_status, stage = OrderLogic.compute_payment_outcome(
                invoice_dict, amount, order.allow_partial_payment, order.status)
        except ValueError as e:
            raise ValidationFailed(str(e)) from None

        payment = PaymentDAO.save(Payment(
            order_id=order_id, invoice_id=invoice_id, client_id=client_id, total=amount, sub_total=amount,
            payment_type="Internal", payment_source=payment_source, payment_stage=stage,
            status=PaymentStatus.COMPLETED, payment_datetime=datetime.now(),
            transaction_number=f"STORE-CREDIT-{invoice_id}", notes="Store credit redeemed"))
        entry = None
        try:
            entry = audit.save(ClientCreditDAO, ClientCreditEntry(
                client_id=client_id, amount=-amount, reason=f"Redeemed toward invoice {invoice_id}",
                redeemed_via_payment_id=payment.payment_id, redeemed_at=datetime.now()),
                AuditType.STORE_CREDIT_REDEEMED, "client", client_id,
                [audit.change("amount", None, -amount), audit.change("invoice_id", None, invoice_id),
                 audit.change("payment_id", None, payment.payment_id)])
            invoice.status = new_invoice_status
            InvoiceDAO.save(invoice)
            order.status = new_order_status
            OrderDAO.save(order)
        except Exception:
            logger.error("redeem_credit write failed for invoice %s; undoing", invoice_id, exc_info=True)
            if entry is not None:
                ClientCreditDAO.hard_delete({"credit_id": entry.credit_id})
            PaymentDAO.hard_delete({"payment_id": payment.payment_id})
            raise
        return {"payment": payment, "credit_entry": entry, "invoice": invoice, "order": order}
