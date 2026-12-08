from decimal import Decimal

from src.dao.payment_dao import PaymentDAO
from src.dao.order_dao import OrderDAO
from src.dao.client_dao import ClientDAO
from src.dao.item_dao import ItemDAO
from src.dao.discount_dao import DiscountDAO
from src.business_logic.order_logic import OrderLogic
from src.utils.utils import decimal_2_places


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
            "total_before_charge": invoice_data["total_before_charge"],
            "total": invoice_data["total"],
        }
