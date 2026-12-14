import logging
from datetime import datetime
from decimal import Decimal

from src.dao.base_dao import transact_save
from src.dao.invoice_dao import InvoiceDAO
from src.dao.payment_dao import PaymentDAO
from src.dao.order_dao import OrderDAO
from src.dao.client_dao import ClientDAO
from src.dao.item_dao import ItemDAO
from src.dao.discount_dao import DiscountDAO
from src.business_logic.order_logic import OrderLogic
from src.exceptions import Conflict, NotFound, ValidationFailed
from src.models.constants import InvoiceStatus, OrderStatus, PaymentStage, PaymentStatus
from src.models.invoice import Invoice, InvoiceItem, InvoiceTax
from src.utils.model_fields import typed_list
from src.utils import audit
from src.utils.audit import AuditType
from src.utils.utils import decimal_2_places

logger = logging.getLogger(__name__)

TERMINAL_INVOICE_STATUSES = {InvoiceStatus.PAID, InvoiceStatus.REFUNDED, InvoiceStatus.CREDITED, InvoiceStatus.CANCELLED}
ORDER_FORWARD_ELIGIBLE_STATUSES = {OrderStatus.DEPOSIT_RECEIVED, OrderStatus.PAYMENT_RECEIVED}


class InvoiceLogic:
    """
    Orchestrates invoice creation: fetches order, calls OrderLogic for calculations, and assembles invoice data.
    """

    @staticmethod
    def _normalize_item_line(line):
        """Add total and ensure customizations key exists on a raw itemized line dict."""
        from decimal import Decimal
        try:
            total = str(Decimal(str(line.get("discounted_subtotal") or "0")) + Decimal(str(line.get("tax") or "0")))
        except Exception:
            total = None
        return {**line, "total": total, "customizations": line.get("customizations") or []}

    @classmethod
    async def generate_invoice_data(cls, order_id):
        """
        Returns a dict with all invoice details for a given order_id, including client info.
        """
        order = OrderDAO.get({"order_id": order_id})
        if not order:
            raise ValueError(f"Order {order_id} not found.")
        client = ClientDAO.get({"client_id": order.client_id})
        summary = await OrderLogic.calculate_order_summary(order)
        return {
            # Assigned when the Invoice is built (Invoice.__init__ ->
            # generate_unique_number: tenant prefix, collision-checked per
            # tenant). Was "INV-<unix seconds>": no tenant prefix, and two
            # invoices in the same second got the same number (inherited from
            # sw-db-lambda; found by the Phase 3 live exit check, 3.D9).
            "invoice_number": None,
            "order_id": order_id,
            "client": client.to_dict() if client else None,
            "items": [cls._normalize_item_line(line) for line in summary["items"]],
            "payments": summary["payments"],
            "discounts": [],
            "pre_discount_total": summary["pre_discount_total"],
            "discounted_subtotal": summary["discounted_subtotal"],
            "discount_total": summary["discount_total"],
            "taxable_subtotal": summary["taxable_subtotal"],
            "non_taxable_subtotal": summary["non_taxable_subtotal"],
            "tax": summary["tax"],
            "taxes": summary["taxes"],
            "currency": summary["currency"],
            "total_before_charge": summary["total_before_charge"],
            "charge_type": summary["charge_type"],
            "charge_amount": summary["charge_amount"],
            "tip_amount": summary["tip_amount"],
            "tip_tax": summary["tip_tax"],
            "total_before_tip": summary["total_before_tip"],
            "total": summary["total_after_charge"],
            "payment_total": summary["payment_total"],
            "balance_due": summary["balance_due"],
            "created_at": order.created_at.isoformat() if order.created_at else None,
            "updated_at": order.updated_at.isoformat() if order.updated_at else None,
        }

    @classmethod
    async def resync_invoice_fields(cls, order_id):
        """
        Re-derives items[] and computed totals from the order's current state,
        via the same normalization path generate_invoice_data uses. Returns
        only the fields that should be overwritten on an existing invoice —
        invoice_id, invoice_number, client_id, created_at, and status are
        left untouched by the caller.
        """
        invoice_data = await cls.generate_invoice_data(order_id)
        return {
            "items": invoice_data["items"],
            "pre_discount_total": invoice_data["pre_discount_total"],
            "discounted_subtotal": invoice_data["discounted_subtotal"],
            "discount_total": invoice_data["discount_total"],
            "taxable_subtotal": invoice_data["taxable_subtotal"],
            "non_taxable_subtotal": invoice_data["non_taxable_subtotal"],
            "tax": invoice_data["tax"],
            "taxes": invoice_data["taxes"],
            "total_before_charge": invoice_data["total_before_charge"],
            "total": invoice_data["total"],
        }


    # ----- what the invoice routes do (docs/new/CLIENT_INVOICE_PAYMENT_HANDLERS.md) -------------------

    @classmethod
    async def create_for_order(cls, order_id, charge_type=None, charge_amount=None, payment_type=None):
        """A new invoice frozen from the order's current summary. A Cash payment carries no processing charge."""
        try:
            data = await cls.generate_invoice_data(order_id)
        except ValueError as e:
            raise NotFound(str(e)) from None
        client = data.pop("client", None)
        data["client_id"] = client.get("client_id") if client else None
        invoice = Invoice.from_dict(data)
        invoice.charge_type = charge_type
        invoice.charge_amount = Decimal("0.00") if str(payment_type or "").lower() == "cash" else charge_amount
        return audit.save(InvoiceDAO, invoice, AuditType.RECORD_CREATED, "invoice", invoice.invoice_id,
                          [audit.change("order_id", None, invoice.order_id), audit.change("total", None, invoice.total),
                           audit.change("status", None, invoice.status)])

    @staticmethod
    async def with_customizations(invoice_dict):
        """
        Backfill customizations on each line from the live order summary (older invoices lack them); lines that
        already carry some are left alone. A failure here never fails the read.
        """
        order_id = invoice_dict.get("order_id")
        items = invoice_dict.get("items") or []
        if not order_id or not any(not item.get("customizations") for item in items):
            return invoice_dict
        try:
            order = OrderDAO.get({"order_id": order_id})
            if not order:
                return invoice_dict
            lines = {(l["item_id"], l.get("option_id", "")): l for l in (await OrderLogic.calculate_order_summary(order)).get("items", [])}
            for item in items:
                live = lines.get((item.get("item_id"), item.get("option_id") or ""))
                if live and not item.get("customizations"):
                    item["customizations"] = live.get("customizations") or []
        except Exception:  # noqa: BLE001
            logger.error("Error enriching invoice item customizations", exc_info=True)
        return invoice_dict

    @staticmethod
    def apply_resync(invoice, fields):
        """Copy the fields from resync_invoice_fields onto the invoice, as typed values."""
        for key, value in fields.items():
            if key == "items":
                invoice.items = [InvoiceItem.from_dict(item) for item in value]
            elif key == "taxes":
                invoice.taxes = typed_list(InvoiceTax, value)
            else:
                setattr(invoice, key, value)

    @classmethod
    async def resync(cls, invoice):
        """Re-derive items and totals from the order's current lines. Only a Draft order with no payment recorded."""
        order = OrderDAO.get({"order_id": invoice.order_id})
        if not order:
            raise NotFound("Linked order not found")
        if order.status != OrderStatus.DRAFT:
            raise ValidationFailed("Order must be in Draft status to resync invoice")
        was_total = invoice.total
        if PaymentDAO.get_by_secondary_key("InvoiceIdIndex", "invoice_id", invoice.invoice_id):
            raise Conflict("Invoice has payments recorded and cannot be resynced")
        cls.apply_resync(invoice, await cls.resync_invoice_fields(invoice.order_id))
        invoice.updated_at = datetime.now()
        return audit.save(InvoiceDAO, invoice, AuditType.RECORD_UPDATED, "invoice", invoice.invoice_id,
                          [audit.change("total", was_total, invoice.total), audit.change("items", None, "re-derived from the order")])

    @staticmethod
    def set_status(invoice, status):
        """A status change by hand, audited. Paid also moves the order to Payment Received."""
        was = invoice.status
        invoice.status = status
        audit.save(InvoiceDAO, invoice, AuditType.INVOICE_STATUS_CHANGED, "invoice", invoice.invoice_id, [audit.change("status", was, status)])
        if status != InvoiceStatus.PAID:
            return
        order = OrderDAO.get({"order_id": invoice.order_id}) if invoice.order_id else None
        if order:
            order_was, order.status = order.status, OrderStatus.PAYMENT_RECEIVED
            audit.save(OrderDAO, order, AuditType.ORDER_STATUS_ADVANCED, "order", order.order_id,
                       [audit.change("status", order_was, order.status), audit.change("because", None, f"invoice {invoice.invoice_id} set to Paid")])

    @staticmethod
    def reconcile(invoice):
        """
        Repair status drift against the invoice's own payments (never items or totals; see resync): each payment's
        stage (the one that first reaches the total is Full), the invoice to Paid once the balance is zero, and the
        order forward only to Payment Received, never back. Idempotent: nothing to repair writes nothing.
        """
        payments = PaymentDAO.get_by_secondary_key("InvoiceIdIndex", "invoice_id", invoice.invoice_id) or []
        completed = sorted((p for p in payments if p.status == PaymentStatus.COMPLETED and p.payment_stage != PaymentStage.REFUND),
                           key=lambda p: p.payment_datetime or datetime.min)
        total = Decimal(str(invoice.total or 0))
        corrected, running, pairs = [], Decimal(0), []
        for payment in completed:
            before, running = running, running + Decimal(str(payment.total or 0))
            expected = PaymentStage.FULL if before < total <= running else PaymentStage.PARTIAL
            if payment.payment_stage != expected:
                was, payment.payment_stage = payment.payment_stage, expected
                pairs.append((PaymentDAO, payment))
                corrected.append({"payment_id": payment.payment_id, "payment_stage": {"before": was, "after": expected}})
        balance = max(total - running, Decimal(0))

        status_before = status_after = invoice.status
        just_paid = False
        if balance <= 0 and status_before not in TERMINAL_INVOICE_STATUSES:
            invoice.status = status_after = InvoiceStatus.PAID
            just_paid = True
            pairs.append((InvoiceDAO, invoice))

        order = OrderDAO.get({"order_id": invoice.order_id}) if invoice.order_id else None
        order_before = order_after = order.status if order else None
        skipped = None
        if just_paid:
            if not order:
                skipped = "no linked order found"
            elif order.status in ORDER_FORWARD_ELIGIBLE_STATUSES:
                if order.status != OrderStatus.PAYMENT_RECEIVED:
                    order.status = order_after = OrderStatus.PAYMENT_RECEIVED
                    pairs.append((OrderDAO, order))
            elif order.status == OrderStatus.CANCELED:
                skipped = "order is canceled"
            else:
                skipped = "order already advanced past Payment Received"
        order_result = {"before": order_before, "after": order_after}
        if skipped:
            order_result["skipped_reason"] = skipped
        changed = bool(corrected) or status_before != status_after or order_before != order_after
        if changed:
            # Every repair and the audit event are one transaction: nothing is half repaired, nothing goes unrecorded.
            event = audit.build(
                AuditType.INVOICE_RECONCILED, target_type="invoice", target_id=invoice.invoice_id,
                changes=[audit.change("invoice_status", status_before, status_after), audit.change("order_status", order_before, order_after),
                         audit.change("payments_corrected", None, ",".join(c["payment_id"] for c in corrected) or None)])
            try:
                transact_save(pairs, audit.op(event))
            except ValueError:                       # more repairs than one transaction holds: in chunks, event last
                for dao, record in pairs:
                    dao.save(record)
                audit.record(event)
        return {"invoice_id": invoice.invoice_id, "changed": changed,
                "invoice_status": {"before": status_before, "after": status_after}, "order_status": order_result,
                "payments_corrected": corrected}
