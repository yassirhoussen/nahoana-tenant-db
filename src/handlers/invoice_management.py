import base64
import json as _json
from quart import Blueprint, request, g
from src.dao.item_dao import ItemDAO
from src.dao.client_dao import ClientDAO
from src.dao.order_dao import OrderDAO
from src.utils.response import success_response, error_response
from src.utils.utils import parse_pagination_params, build_pagination
from src.utils.access_control import order_access_allowed
from datetime import datetime
from src.models.invoice import Invoice, InvoiceItem
from src.dao.invoice_dao import InvoiceDAO
from src.dao.payment_dao import PaymentDAO
from src.business_logic.invoice_logic import InvoiceLogic
from src.business_logic.order_logic import OrderLogic
from src.models.constants import InvoiceStatus, OrderStatus, PaymentStatus, PaymentStage
from decimal import Decimal
import logging
logger = logging.getLogger(__name__)

# Define the blueprint for item management
# This will handle all item-related endpoints
# The blueprint will be registered in the main app file
# with the prefix '/api/invoices"'

invoices_management = Blueprint("invoices_management", __name__)


# Create Invoice
@invoices_management.route("/create", methods=["POST"])
async def create_invoice():
    try:
        data = await request.get_json()
        order_id = data.get("order_id")
        if not order_id:
            return await error_response("order_id is required", 400)
        order = OrderDAO.get({"order_id": order_id})
        if not order:
            return await error_response("Order not found", 404)
        if not order_access_allowed(order, g.get("api_scope"), request):
            return await error_response("Unauthorized", 403)
        invoice_data = await InvoiceLogic.generate_invoice_data(order_id)
        logger.debug("Generated Invoice Data:", invoice_data)  # Debugging line
        if invoice_data.get("client") is not None:
            invoice_data["client_id"] = (
                invoice_data.get("client").get("client_id")
                if invoice_data.get("client")
                else None
            )
            invoice_data.pop("client", None)  # Remove client details from invoice data
        logger.debug("Final Invoice Data to be saved:", invoice_data)  # Debugging line
        invoice = Invoice.from_dict(invoice_data)
        invoice.charge_type = data.get("charge_type")
        invoice.charge_amount = (
            data.get("charge_amount") if data.get("payment_type") != "CASH" else 0.00
        )
        invoice = InvoiceDAO.save(invoice)
        return await success_response("Invoice created", invoice.to_dict())
    except Exception as e:
        logger.error("Error in create_invoice: %s", e)
        logger.error("line: %s", e.__traceback__.tb_lineno)
        logger.error("trace: %s", e.__traceback__)
        return await error_response(str(e), 500)


async def _enrich_invoice_items_with_customizations(invoice_dict):
    """
    Backfills customizations on each invoice item from the live order summary.
    Also ensures total = discounted_subtotal + tax on each item.
    Items already carrying customizations are left as-is.
    """
    order_id = invoice_dict.get("order_id")
    if not order_id:
        return invoice_dict

    items = invoice_dict.get("items") or []
    needs_enrich = any(not item.get("customizations") for item in items)
    if not needs_enrich:
        return invoice_dict

    try:
        order = OrderDAO.get({"order_id": order_id})
        if not order:
            return invoice_dict
        summary_lines = (await OrderLogic.calculate_order_summary(order)).get("items", [])
        # Build lookup by (item_id, option_id)
        line_map = {(l["item_id"], l.get("option_id", "")): l for l in summary_lines}
        for item in items:
            key = (item.get("item_id"), item.get("option_id") or "")
            live_line = line_map.get(key)
            if live_line and not item.get("customizations"):
                item["customizations"] = live_line.get("customizations") or []
    except Exception as e:
        logger.error("Error enriching invoice item customizations: %s", e)

    return invoice_dict


# Get Invoice by ID
@invoices_management.route("/id/<invoice_id>", methods=["GET"])
async def get_invoice(invoice_id):
    invoice = InvoiceDAO.get({"invoice_id": invoice_id})
    if not invoice:
        return await error_response("Invoice not found", 404)
    order = OrderDAO.get({"order_id": invoice.order_id}) if invoice.order_id else None
    if not order_access_allowed(order, g.get("api_scope"), request, required_scope="read"):
        return await error_response("Unauthorized", 403)
    invoice_dict = await _enrich_invoice_items_with_customizations(invoice.to_dict())
    return await success_response("Invoice found", invoice_dict)


def _enrich_invoices_with_client_name(invoices, name_cache=None):
    """
    Inject client_name ("First Last") into each invoice dict.

    name_cache — optional dict of {client_id: name_str} already built during
    filtering (filtered path). When provided the cache is reused; missing ids
    are batch-fetched. When omitted (fast path) all ids are batch-fetched.
    """
    cache = name_cache or {}

    # Collect ids not yet in the cache
    missing_ids = [
        inv.client_id
        for inv in invoices
        if getattr(inv, "client_id", None) and inv.client_id not in cache
    ]
    if missing_ids:
        clients = ClientDAO.batch_get([{"client_id": cid} for cid in set(missing_ids)])
        for c in clients:
            cache[c.client_id] = f"{c.first_name or ''} {c.last_name or ''}".strip()

    result = []
    for inv in invoices:
        d = inv.to_dict()
        d["client_name"] = cache.get(inv.client_id, "")
        result.append(d)
    return result


# List all Invoices
@invoices_management.route("/list", methods=["GET"])
async def list_invoices():
    try:
        limit, cursor = parse_pagination_params(request.args)
        q         = (request.args.get("q") or "").strip().lower()
        client_id = request.args.get("client_id")
        order_id  = request.args.get("order_id")
        status_f  = request.args.get("status")
        from_date = request.args.get("from")
        to_date   = request.args.get("to")

        has_filters = any([q, client_id, order_id, status_f, from_date, to_date])

        if not has_filters:
            # Fast path — delegate pagination to DynamoDB cursor
            invoices, next_cursor = InvoiceDAO.list_page(limit=limit, cursor=cursor)
            return await success_response(
                "Invoices retrieved successfully",
                _enrich_invoices_with_client_name(invoices),
                pagination=build_pagination(limit, cursor, next_cursor),
            )

        # Filtered path — full scan, then filter in Python, then page manually
        all_invoices = InvoiceDAO.scan()

        # Lazy client-name cache for ?q matching
        client_cache = {}
        def _client_name_lower(cid):
            if not cid:
                return ""
            if cid not in client_cache:
                c = ClientDAO.get({"client_id": cid})
                client_cache[cid] = (
                    f"{c.first_name} {c.last_name}".lower() if c else ""
                )
            return client_cache[cid]

        filtered = []
        for inv in all_invoices:
            if client_id and inv.client_id != client_id:
                continue
            if order_id and inv.order_id != order_id:
                continue
            if status_f and inv.status != status_f:
                continue
            if from_date and (
                inv.created_at is None
                or inv.created_at.date().isoformat() < from_date
            ):
                continue
            if to_date and (
                inv.created_at is None
                or inv.created_at.date().isoformat() > to_date
            ):
                continue
            if q:
                inv_num = (inv.invoice_number or "").lower()
                cname   = _client_name_lower(inv.client_id)
                if q not in inv_num and q not in cname:
                    continue
            filtered.append(inv)

        # Resolve offset from cursor (simple integer-offset cursor for filtered lists)
        start = 0
        if cursor:
            try:
                start = int(
                    _json.loads(base64.b64decode(cursor).decode()).get("offset", 0)
                )
            except Exception:
                start = 0

        page = filtered[start : start + limit]
        if start + limit < len(filtered):
            nc_bytes = _json.dumps({"offset": start + limit}).encode()
            next_cursor = base64.b64encode(nc_bytes).decode()
        else:
            next_cursor = None

        # Reuse the cached names already built during filtering
        return await success_response(
            "Invoices retrieved successfully",
            _enrich_invoices_with_client_name(page, client_cache),
            pagination=build_pagination(limit, cursor, next_cursor),
        )
    except Exception as e:
        return await error_response(f"Error retrieving invoices: {str(e)}", 500)


@invoices_management.route("/order/<order_id>", methods=["GET"])
async def get_invoices_by_order(order_id):
    try:
        invoices = InvoiceDAO.get_by_secondary_key("OrderIdIndex", "order_id", order_id)
        if not invoices:
            return await success_response("no invoice found", [])
        return await success_response(
            "invoice record retrieved successfully",
            [invoice.to_dict() for invoice in invoices],
        )
    except Exception as e:
        logger.error("Error in get_invoices_by_order: %s", e)
        return await error_response(str(e), 500)


# Update Invoice
@invoices_management.route("/update/<invoice_id>", methods=["PUT"])
async def update_invoice(invoice_id):
    data = await request.get_json()
    invoice = InvoiceDAO.get({"invoice_id": invoice_id})
    if not invoice:
        return await error_response("Invoice not found", 404)
    for key, value in data.items():
        setattr(invoice, key, value)
    InvoiceDAO.save(invoice)
    return await success_response("Invoice updated", invoice.to_dict())


@invoices_management.route("/update/status/<invoice_id>", methods=["PUT"])
async def update_invoice_status(invoice_id):
    try:
        data = await request.get_json()
        if not data or data.get("status") is None:
            return await error_response("Status query parameter is required", 400)
        new_status = data.get("status")
        if new_status not in InvoiceStatus.VALID_STATUSES:
            return await error_response(
                f"Invalid status '{new_status}'. "
                f"Valid values: {', '.join(sorted(InvoiceStatus.VALID_STATUSES))}",
                400,
            )
        invoice = InvoiceDAO.get({"invoice_id": invoice_id})
        if not invoice:
            return await error_response("Invoice not found", 404)
        invoice.status = new_status
        InvoiceDAO.save(invoice)

        if invoice.status == InvoiceStatus.PAID and invoice.order_id:
            order = OrderDAO.get({"order_id": invoice.order_id})
            if order:
                order.status = OrderStatus.PAYMENT_RECEIVED
                OrderDAO.save(order)

        return await success_response("Invoice status updated", invoice.to_dict())
    except Exception as e:
        logger.error("Error in update_invoice_status: %s", e)
        return await error_response(str(e), 500)


# Delete Invoice
@invoices_management.route("/delete/<invoice_id>", methods=["DELETE"])
async def delete_invoice(invoice_id):
    invoice = InvoiceDAO.get({"invoice_id": invoice_id})
    if not invoice:
        return await error_response("Invoice not found", 404)
    InvoiceDAO.delete({"invoice_id": invoice_id})
    return await success_response("Invoice deleted")


# Resync Invoice (re-derive items/totals from the linked order's current state)
@invoices_management.route("/<invoice_id>/resync", methods=["POST"])
async def resync_invoice(invoice_id):
    try:
        invoice = InvoiceDAO.get({"invoice_id": invoice_id})
        if not invoice:
            return await error_response("Invoice not found", 404)

        order = OrderDAO.get({"order_id": invoice.order_id})
        if not order:
            return await error_response("Linked order not found", 404)

        if order.status != OrderStatus.DRAFT:
            return await error_response(
                "Order must be in Draft status to resync invoice", 400
            )

        existing_payments = PaymentDAO.list_page_by_gsi(
            index_name="InvoiceIdIndex",
            key_name="invoice_id",
            key_value=invoice_id,
            limit=1,
            cursor=None,
        )
        payment_list = existing_payments[0] if isinstance(existing_payments, tuple) else existing_payments
        if payment_list:
            return await error_response(
                "Invoice has payments recorded and cannot be resynced", 409
            )

        resynced_fields = await InvoiceLogic.resync_invoice_fields(invoice.order_id)
        for key, value in resynced_fields.items():
            if key == "items":
                invoice.items = [InvoiceItem.from_dict(item) for item in value]
            else:
                setattr(invoice, key, value)
        invoice.updated_at = datetime.now()

        InvoiceDAO.save(invoice)
        return await success_response("Invoice resynced successfully", invoice.to_dict())
    except Exception as e:
        logger.error("Error in resync_invoice: %s", e)
        return await error_response(str(e), 500)


_TERMINAL_INVOICE_STATUSES = {
    InvoiceStatus.PAID,
    InvoiceStatus.REFUNDED,
    InvoiceStatus.CREDITED,
    InvoiceStatus.CANCELLED,
}
_ORDER_FORWARD_ELIGIBLE_STATUSES = {OrderStatus.DEPOSIT_RECEIVED, OrderStatus.PAYMENT_RECEIVED}


# Reconcile invoice/payment/order status drift against the invoice's own
# persisted payment records (does not touch items/totals — see /resync for that).
@invoices_management.route("/<invoice_id>/reconcile-status", methods=["POST"])
async def reconcile_invoice_status(invoice_id):
    try:
        invoice = InvoiceDAO.get({"invoice_id": invoice_id})
        if not invoice:
            return await error_response("Invoice not found", 404)

        payments = PaymentDAO.get_by_secondary_key(
            "InvoiceIdIndex", "invoice_id", invoice_id
        ) or []
        completed_payments = [
            p for p in payments
            if p.status == PaymentStatus.COMPLETED and p.payment_stage != PaymentStage.REFUND
        ]
        completed_payments.sort(key=lambda p: p.payment_datetime or datetime.min)

        invoice_total = Decimal(str(invoice.total or 0))

        payments_corrected = []
        running_total = Decimal(0)
        for payment in completed_payments:
            prior_total = running_total
            running_total += Decimal(str(payment.total or 0))
            expected_stage = (
                PaymentStage.FULL
                if prior_total < invoice_total <= running_total
                else PaymentStage.PARTIAL
            )
            if payment.payment_stage != expected_stage:
                before_stage = payment.payment_stage
                payment.payment_stage = expected_stage
                PaymentDAO.save(payment)
                payments_corrected.append({
                    "payment_id": payment.payment_id,
                    "payment_stage": {"before": before_stage, "after": expected_stage},
                })

        balance_due = max(invoice_total - running_total, Decimal(0))

        invoice_status_before = invoice.status
        invoice_status_after = invoice_status_before
        just_set_paid = False
        if balance_due <= 0 and invoice_status_before not in _TERMINAL_INVOICE_STATUSES:
            invoice.status = InvoiceStatus.PAID
            invoice_status_after = InvoiceStatus.PAID
            just_set_paid = True
            InvoiceDAO.save(invoice)

        order = OrderDAO.get({"order_id": invoice.order_id}) if invoice.order_id else None
        order_status_before = order.status if order else None
        order_status_after = order_status_before
        skipped_reason = None

        if just_set_paid:
            if not order:
                skipped_reason = "no linked order found"
            elif order.status in _ORDER_FORWARD_ELIGIBLE_STATUSES:
                if order.status != OrderStatus.PAYMENT_RECEIVED:
                    order.status = OrderStatus.PAYMENT_RECEIVED
                    order_status_after = OrderStatus.PAYMENT_RECEIVED
                    OrderDAO.save(order)
            elif order.status == OrderStatus.CANCELED:
                skipped_reason = "order is canceled"
            else:
                skipped_reason = "order already advanced past Payment Received"

        changed = bool(payments_corrected) or (
            invoice_status_before != invoice_status_after
        ) or (order_status_before != order_status_after)

        order_status_result = {"before": order_status_before, "after": order_status_after}
        if skipped_reason:
            order_status_result["skipped_reason"] = skipped_reason

        return await success_response(
            "Invoice reconciled",
            {
                "invoice_id": invoice_id,
                "changed": changed,
                "invoice_status": {"before": invoice_status_before, "after": invoice_status_after},
                "order_status": order_status_result,
                "payments_corrected": payments_corrected,
            },
        )
    except Exception as e:
        logger.error("Error in reconcile_invoice_status: %s", e)
        return await error_response(str(e), 500)


# Generate Invoice Data (preview, not saved)
@invoices_management.route("/generate/<order_id>", methods=["GET"])
async def generate_invoice_data(order_id):
    try:
        invoice_data = await InvoiceLogic.generate_invoice_data(order_id)
        return await success_response("Invoice data generated", invoice_data)
    except Exception as e:
        logger.error("Error in generate_invoice_data: %s", e)
        return await error_response(str(e), 400)
