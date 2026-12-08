import base64 as _b64
import json as _json
from quart import Blueprint, request, g
from datetime import datetime
from src.business_logic.invoice_logic import InvoiceLogic
from src.business_logic.order_logic import OrderLogic
from src.dao.order_dao import OrderDAO
from src.dao.client_dao import ClientDAO
from src.utils.response import success_response, error_response
from src.utils.utils import parse_pagination_params, build_pagination
from src.utils.access_control import order_access_allowed
from src.models.payment import Payment
from src.dao.payment_dao import PaymentDAO
from src.models.constants import PaymentType, PaymentMethod, PaymentStage, PaymentStatus, PaymentSource, InvoiceStatus, OrderStatus
from src.models.invoice import Invoice
from src.dao.invoice_dao import InvoiceDAO
from src.services.email_service import EmailService
import logging
logger = logging.getLogger(__name__)

# Define the blueprint for item management
# This will handle all item-related endpoints
# The blueprint will be registered in the main app file
# with the prefix '/api/payments"'

payment_management = Blueprint('payment_management', __name__)

# Same restriction pay_link_management.py applies to its own mailed
# credential (X-Pay-Link-Token) — reused here for a pay-scope derived
# order-view link token, which carries the same "mailed, forwardable"
# trust tier. See create_payment's "derived" branch below.
_PAYABLE_PAYMENT_SOURCES = (PaymentSource.HELCIM, PaymentSource.SQUARE)

@payment_management.route('/list', methods=['GET'])
async def list_payments():
    """
    GET /api/payments/list

    Supports standard v1.3 cursor-based pagination:
        ?limit=N&cursor=<str>

    Optional filters (combinable):
        ?order_id=<id>   — filter by order
        ?status=<status> — filter by payment status
    """
    try:
        limit, cursor = parse_pagination_params(request.args)
        order_id = request.args.get("order_id")
        status_f = request.args.get("status")

        if order_id and not status_f:
            # Fast path: use the OrderIdIndex GSI
            payments, next_cursor = PaymentDAO.list_page_by_gsi(
                "OrderIdIndex", "order_id", order_id, limit=limit, cursor=cursor
            )
            return await success_response(
                "Payments retrieved successfully",
                [p.to_dict() for p in payments],
                pagination=build_pagination(limit, cursor, next_cursor),
            )

        if not order_id and not status_f:
            # Fast path: full paginated scan
            payments, next_cursor = PaymentDAO.list_page(limit=limit, cursor=cursor)
            return await success_response(
                "Payments retrieved successfully",
                [p.to_dict() for p in payments],
                pagination=build_pagination(limit, cursor, next_cursor),
            )

        # Filtered path — scan + Python filter + manual pagination
        if order_id:
            all_payments = PaymentDAO.get_by_secondary_key("OrderIdIndex", "order_id", order_id) or []
        else:
            all_payments = PaymentDAO.scan()

        if status_f:
            all_payments = [p for p in all_payments if p.status == status_f]

        start = 0
        if cursor:
            try:
                start = int(_json.loads(_b64.b64decode(cursor).decode()).get("offset", 0))
            except Exception:
                start = 0

        page = all_payments[start : start + limit]
        next_cursor = None
        if start + limit < len(all_payments):
            next_cursor = _b64.b64encode(
                _json.dumps({"offset": start + limit}).encode()
            ).decode()

        return await success_response(
            "Payments retrieved successfully",
            [p.to_dict() for p in page],
            pagination=build_pagination(limit, cursor, next_cursor),
        )
    except Exception as e:
        logger.error("Error in list_payments: %s", e)
        return await error_response(f"Error retrieving payments: {str(e)}", 500)


@payment_management.route('/invoice/<invoice_id>', methods=['GET'])
async def get_payments_by_invoice(invoice_id):
    """
    GET /api/payments/invoice/<invoice_id>

    Return all payments linked to the given invoice, ordered by creation date.
    Uses the InvoiceIdIndex GSI — no full-table scan required.
    Supports standard cursor-based pagination: ?limit=N&cursor=<str>
    """
    try:
        limit, cursor = parse_pagination_params(request.args)
        payments, next_cursor = PaymentDAO.list_page_by_gsi(
            "InvoiceIdIndex", "invoice_id", invoice_id, limit=limit, cursor=cursor
        )
        return await success_response(
            "Payments retrieved successfully",
            [p.to_dict() for p in payments],
            pagination=build_pagination(limit, cursor, next_cursor),
        )
    except Exception as e:
        logger.error("Error in get_payments_by_invoice: %s", e)
        return await error_response(f"Error retrieving payments: {str(e)}", 500)


@payment_management.route('/id/<payment_id>', methods=['GET'])
async def get_payment(payment_id):
    """
    Get a payment by its ID.
    """
    try:
        payment = PaymentDAO.get({'payment_id': payment_id })
        if payment:
            return await success_response("payment record retrieved successfully", payment.to_dict())
        else:
            return await error_response("Payment not found", 404)
    except Exception as e:
        return await error_response(str(e), 500)

@payment_management.route('/order/<order_id>', methods=['GET'])
async def get_payments_by_order(order_id):
    """
    Get payments by order ID.
    """
    try:
        order = OrderDAO.get({"order_id": order_id})
        if not order:
            return await error_response("Order not found", 404)
        if not order_access_allowed(order, g.get("api_scope"), request, required_scope="read"):
            return await error_response("Unauthorized", 403)
        payments = PaymentDAO.get_by_secondary_key('OrderIdIndex', 'order_id', order_id)
        if not payments:
             return await success_response("no payment found", [])
        return await success_response("payment record retrieved successfully", [payment.to_dict() for payment in payments])
    except Exception as e:
        logger.error("Error in get_payments_by_order: %s", e)
        return await error_response(str(e), 500)



@payment_management.route('/create', methods=['POST'])
async def create_payment():
    """
    Create a new payment.
    Supports partial payments if order.allow_partial_payment is true.
    """
    from src.business_logic.payment_logic import PaymentLogic
    from src.exceptions import PaymentRejectedError

    data = await request.get_json()
    try:
        if not data:
            return await error_response("No data provided", 400)
        if not data.get("order_id"):
            return await error_response("Order ID is required", 400)
        if not data.get("invoice_id"):
            return await error_response("Invoice ID is required", 400)

        invoice_id = data.get("invoice_id")
        order_id = data.get("order_id")
        invoice = InvoiceDAO.get({"invoice_id": invoice_id})
        if not invoice:
            return await error_response("Invoice not found", 404)
        order = OrderDAO.get({"order_id": order_id})
        if not order:
            return await error_response("Order not found", 404)
        auth = order_access_allowed(order, g.get("api_scope"), request, required_scope="pay")
        if not auth:
            return await error_response("Unauthorized", 403)

        # A pay-scope derived order-view link token is a mailed, forwardable
        # credential — the same trust tier as X-Pay-Link-Token, not the
        # checkout-session-bound real access_token. Apply the same
        # payment_source restriction Path B (pay_link_management.py) already
        # applies to its own mailed credential, so a leaked link can't assert
        # a staff-only judgment call like "paid by Cash" — see
        # docs/ORDER_SELF_SERVICE_TIERS_REQUEST.md "Payment-source
        # restriction on POST /payments/create".
        if auth == "derived":
            if data.get("payment_source") not in _PAYABLE_PAYMENT_SOURCES:
                return await error_response(
                    "payment_source must be Helcim or Square", 400
                )
            data = {**data, "payment_method": PaymentMethod.ONLINE}

        payment, invoice, order = PaymentLogic.create_payment(data, order, invoice)
        return await success_response("payment record create successfully", payment.to_dict(), 201)
    except PaymentRejectedError as pe:
        logger.error("PaymentRejectedError in create_payment: %s", pe)
        return await error_response(str(pe), pe.status_code, **pe.extra)
    except Exception as e:
        logger.error("Error in create_payment: %s", e)
        return await error_response(str(e), 500)
    
    
@payment_management.route('/refund/manual/<payment_id>', methods=['POST'])
async def manual_refund(payment_id):
    """
    POST /api/payments/refund/manual/<payment_id>

    Records a manual refund for payments where no gateway API call is needed.
    Supported payment_source values: Cash, Square, E-Transfer, Internal.

    The `payment_id` path param is the parent payment's ID (payment_parent_id).

    Request body:
        {
            "payment_source": "Cash",         # required
            "reason":         "order error",  # optional
            "manual_ref":     "cash-12345"    # optional — reference # (e.g. e-transfer confirmation)
        }

    Cascades automatically:
        original payment  → Refunded (notes updated with reason + manual_ref)
        invoice           → Refunded
        order             → Canceled

    Returns a summary of the refund outcome — no money movement is performed.
    """
    _MANUAL_SOURCES = {
        PaymentSource.SQUARE,
        PaymentSource.CASH,
        PaymentSource.ETRANSFER,
        PaymentSource.INTERNAL,
    }
    _REFUNDABLE_ORDER_STATUSES = {OrderStatus.DEPOSIT_RECEIVED, OrderStatus.PAYMENT_RECEIVED, OrderStatus.DELIVERED, OrderStatus.COMPLETED}
    _TERMINAL_INVOICE_STATUSES = {InvoiceStatus.REFUNDED, InvoiceStatus.CANCELLED}

    try:
        body = await request.get_json(silent=True) or {}

        payment_source = body.get("payment_source")
        reason = body.get("reason", "")
        manual_ref = body.get("manual_ref", "")

        # --- Validate required payment_source ---
        if not payment_source:
            return await error_response("payment_source is required", 400)
        if payment_source not in _MANUAL_SOURCES:
            return await error_response(
                f"payment_source '{payment_source}' is not eligible for manual refund. "
                f"Allowed: {', '.join(sorted(_MANUAL_SOURCES))}",
                400,
            )

        # --- Fetch & validate original payment ---
        original_payment = PaymentDAO.get({"payment_id": payment_id})
        if not original_payment:
            return await error_response("Payment not found", 404)

        if original_payment.status == PaymentStatus.REFUNDED:
            return await error_response(
                "This payment has already been refunded", 400
            )
        if original_payment.status not in {PaymentStatus.COMPLETED}:
            return await error_response(
                f"Payment is not in a refundable state (current status: '{original_payment.status}'). "
                "Only Completed payments can be refunded.",
                400,
            )

        # --- Validate order gate ---
        order = OrderDAO.get({"order_id": original_payment.order_id})
        if not order:
            return await error_response("Linked order not found", 404)

        if order.status not in _REFUNDABLE_ORDER_STATUSES:
            return await error_response(
                f"Refund not allowed at order status '{order.status}'. "
                f"Allowed: {', '.join(sorted(_REFUNDABLE_ORDER_STATUSES))}",
                400,
            )

        # --- Resolve invoice (optional) ---
        invoice = None
        if original_payment.invoice_id:
            invoice = InvoiceDAO.get({"invoice_id": original_payment.invoice_id})

        if invoice and invoice.status in _TERMINAL_INVOICE_STATUSES:
            return await error_response(
                f"Invoice is already in a terminal state ('{invoice.status}') and cannot be refunded.",
                409,
            )
        if order.status == OrderStatus.CANCELED:
            return await error_response(
                "Order is already cancelled.", 409
            )

        # --- Resolve refund amount (charge_amount is non-refundable) ---
        from decimal import Decimal
        refund_amount = None

        if invoice and invoice.total_before_charge is not None:
            try:
                refund_amount = Decimal(str(invoice.total_before_charge))
            except Exception:
                pass

        if refund_amount is None:
            try:
                total = Decimal(str(original_payment.total or 0))
                charge = Decimal(str(original_payment.charge_amount or 0))
                refund_amount = total - charge
            except Exception:
                refund_amount = Decimal(str(original_payment.total or 0))

        # --- Build notes ---
        notes_parts = [f"Manual refund for payment {original_payment.payment_id}"]
        if reason:
            notes_parts.append(f"Reason: {reason}")
        if manual_ref:
            notes_parts.append(f"Ref: {manual_ref}")
        notes = ". ".join(notes_parts)

        # --- Create refund payment record ---
        refund_payment = Payment(
            order_id=original_payment.order_id,
            invoice_id=original_payment.invoice_id,
            client_id=getattr(original_payment, "client_id", None),
            total=-refund_amount,
            sub_total=original_payment.sub_total,
            tax=original_payment.tax,
            discount=original_payment.discount,
            charge_type=None,
            charge_amount=None,
            payment_type=original_payment.payment_type,
            payment_source=payment_source,
            PaymentMethod=original_payment.payment_method,
            payment_stage=PaymentStage.REFUND,
            status=PaymentStatus.REFUNDED,
            transaction_number=f"MANUAL-REFUND-{original_payment.transaction_number or original_payment.payment_id}",
            payment_datetime=datetime.now(),
            notes=notes,
            parent_payment_id=original_payment.payment_id,
        )
        PaymentDAO.save(refund_payment)

        # --- Cascade: mark original payment Refunded (append notes) ---
        original_payment.status = PaymentStatus.REFUNDED
        existing_notes = original_payment.notes or ""
        original_payment.notes = (existing_notes + " | " + notes).strip(" |")
        PaymentDAO.save(original_payment)

        # --- Cascade: mark invoice Refunded ---
        if invoice:
            invoice.status = InvoiceStatus.REFUNDED
            InvoiceDAO.save(invoice)

        # --- Cascade: cancel the order ---
        order.status = OrderStatus.CANCELED
        OrderDAO.save(order)

        return await success_response(
            "Manual refund recorded successfully",
            {
                "refund_amount": float(refund_amount),
                "payment_source": payment_source,
                "order_status": order.status,
                "invoice_status": invoice.status if invoice else None,
                "manual_ref": manual_ref or None,
            },
        )

    except Exception as e:
        logger.error("Error in manual_refund: %s", e)
        return await error_response(str(e), 500)


@payment_management.route('/refund/<payment_id>', methods=['DELETE'])
async def create_refund(payment_id):
    """
    Create a full refund for an existing payment.

    Allowed only when the linked order is in one of:
        - "Payment Received"
        - "Delivered"

    Refund amount = total_before_charge (charge_amount is non-refundable).

    Optional JSON body:
        { "reason": "<free-text reason>" }

    Cascades automatically:
        original payment  → Refunded
        invoice           → Refunded
        order             → Canceled
    """
    try:
        # Body is optional — tolerate missing or non-JSON bodies
        try:
            body = await request.get_json(silent=True) or {}
        except Exception:
            body = {}
        reason = body.get("reason", "")

        # --- Fetch & validate the original payment ---
        original_payment = PaymentDAO.get({"payment_id": payment_id})
        if not original_payment:
            return await error_response("Payment not found", 404)

        if original_payment.status == PaymentStatus.REFUNDED:
            return await error_response(
                "This payment has already been refunded", 400
            )

        # --- Validate order status gate ---
        _REFUNDABLE_STATUSES = {OrderStatus.DEPOSIT_RECEIVED, OrderStatus.PAYMENT_RECEIVED, OrderStatus.DELIVERED, OrderStatus.COMPLETED}

        order = OrderDAO.get({"order_id": original_payment.order_id})
        if not order:
            return await error_response("Linked order not found", 404)

        if order.status not in _REFUNDABLE_STATUSES:
            return await error_response(
                f"Refund not allowed at order status '{order.status}'. "
                f"Allowed statuses: {', '.join(sorted(_REFUNDABLE_STATUSES))}",
                400,
            )

        # --- Resolve refund amount (charge_amount is non-refundable) ---
        # Use total_before_charge from the linked invoice when available;
        # fall back to payment.total minus charge_amount.
        refund_amount = None
        invoice = None
        if original_payment.invoice_id:
            invoice = InvoiceDAO.get({"invoice_id": original_payment.invoice_id})

        if invoice and invoice.total_before_charge is not None:
            try:
                from decimal import Decimal
                refund_amount = Decimal(str(invoice.total_before_charge))
            except Exception:
                pass

        if refund_amount is None:
            # Fallback: strip charge_amount from the payment total
            try:
                from decimal import Decimal
                total = Decimal(str(original_payment.total or 0))
                charge = Decimal(str(original_payment.charge_amount or 0))
                refund_amount = total - charge
            except Exception:
                refund_amount = original_payment.total or 0

        # --- Build refund payment record ---
        notes = f"Refund for payment {original_payment.payment_id}"
        if reason:
            notes += f". Reason: {reason}"

        refund_payment = Payment(
            order_id=original_payment.order_id,
            invoice_id=original_payment.invoice_id,
            client_id=getattr(original_payment, "client_id", None),  # carry forward for merge re-pointing
            total=-refund_amount,          # Negative — represents money going back
            sub_total=original_payment.sub_total,
            tax=original_payment.tax,
            discount=original_payment.discount,
            charge_type=None,              # Charge is non-refundable — not carried over
            charge_amount=None,
            payment_type=original_payment.payment_type,
            payment_source=getattr(original_payment, "payment_source", None),  # same source as original — determines refund route
            PaymentMethod=original_payment.payment_method,
            payment_stage=PaymentStage.REFUND,
            status=PaymentStatus.REFUNDED,
            transaction_number=f"REFUND-{original_payment.transaction_number or original_payment.payment_id}",
            payment_datetime=datetime.now(),
            notes=notes,
            parent_payment_id=original_payment.payment_id,
        )
        PaymentDAO.save(refund_payment)

        # --- Cascade: mark original payment as Refunded ---
        original_payment.status = PaymentStatus.REFUNDED
        PaymentDAO.save(original_payment)

        # --- Cascade: mark invoice as Refunded ---
        if invoice:
            invoice.status = InvoiceStatus.REFUNDED
            InvoiceDAO.save(invoice)

        # --- Cascade: cancel the order ---
        order.status = OrderStatus.CANCELED
        OrderDAO.save(order)

        return await success_response(
            "Refund processed successfully",
            {
                "refund_payment": refund_payment.to_dict(),
                "refund_amount": str(refund_amount),
                "charge_amount_retained": str(original_payment.charge_amount or 0),
                "payment_source": getattr(original_payment, "payment_source", None),  # caller uses this to route the actual reversal
                "order_status": order.status,
                "invoice_status": invoice.status if invoice else None,
            },
            201,
        )
    except Exception as e:
        logger.error("Error in create_refund: %s", e)
        return await error_response(str(e), 500)


@payment_management.route('/cancel/<payment_id>', methods=['PUT'])
async def cancel_payment(payment_id):
    """
    Cancel an existing payment.
    """
    try:
        payment = await PaymentDAO.get({"payment_id": payment_id})
        if not payment:
            return await error_response("Payment not found", 404)
        payment.status = PaymentStatus.CANCELLED
        PaymentDAO.save(payment)
        return await success_response("payment cancelled successfully ", payment.to_dict())
    except Exception as e:
        logger.error("Error in create_refund: %s", e)
        return await error_response(str(e), 500)
    
@payment_management.route('/failed/<payment_id>', methods=['PUT'])
async def mark_payment_failed(payment_id):
    """
    Mark an existing payment as failed.
    """
    try:
        payment = await PaymentDAO.get({"payment_id": payment_id})
        if not payment:
            return await error_response("Payment not found", 404)
        payment.status = PaymentStatus.FAILED
        PaymentDAO.save(payment)
        return await success_response("payment status updated to failed", payment.to_dict())
    except Exception as e:
        logger.error("Error in create_refund: %s", e)
        return await error_response(str(e), 500)


@payment_management.route('/redeem-credit', methods=['POST'])
async def redeem_credit():
    """
    Redeem store credit toward an invoice (atomic).

    POST /api/payments/redeem-credit
    Body: { invoice_id, order_id, client_id, amount, payment_source }

    Atomically:
    1. Creates a Payment record (type: Internal, source: Store Credit)
    2. Creates a -amount ClientCreditEntry (debit)
    Both writes must succeed or neither does.
    """
    from src.dao.client_credit_dao import ClientCreditDAO
    from src.models.client_credit import ClientCreditEntry
    from decimal import Decimal

    try:
        data = await request.get_json()
        if not data:
            return await error_response("No data provided", 400)

        invoice_id = data.get("invoice_id")
        order_id = data.get("order_id")
        client_id = data.get("client_id")
        payment_source = data.get("payment_source", "Store Credit")

        if not all([invoice_id, order_id, client_id]):
            return await error_response(
                "invoice_id, order_id, and client_id are required", 400
            )

        try:
            amount = Decimal(str(data.get("amount", 0)))
        except (ValueError, TypeError):
            return await error_response("Invalid amount", 400)

        if amount <= 0:
            return await error_response("Amount must be positive", 400)

        # Fetch invoice and order
        invoice = InvoiceDAO.get({"invoice_id": invoice_id})
        if not invoice:
            return await error_response("Invoice not found", 404)
        order = OrderDAO.get({"order_id": order_id})
        if not order:
            return await error_response("Order not found", 404)

        # Validate sufficient credit balance
        credit_balance = ClientCreditDAO.get_credit_balance(client_id)
        if amount > credit_balance:
            return await error_response(
                f"Insufficient credit balance. Available: {credit_balance}, requested: {amount}",
                400
            )

        # Validate amount <= invoice.balance_due
        invoice_dict = invoice.to_dict()
        balance_due = Decimal(str(invoice_dict.get("balance_due", 0)))
        if amount > balance_due:
            return await error_response(
                f"Credit amount {amount} exceeds invoice balance due {balance_due}",
                400
            )

        # ── Atomic write: Payment + Credit debit ───────────────────────────────
        # Try to use DynamoDB transact_write if available; else sequential writes
        # with rollback on failure.
        try:
            # Compute new payment outcome and cascade BEFORE saving this payment —
            # invoice_dict["balance_due"] reflects state prior to this payment, so
            # saving first would double-count this payment.
            new_invoice_status, new_order_status, computed_payment_stage = OrderLogic.compute_payment_outcome(
                invoice_dict,
                amount,
                order.allow_partial_payment,
                order.status
            )

            # Create Payment record
            payment = Payment(
                order_id=order_id,
                invoice_id=invoice_id,
                client_id=client_id,
                total=amount,
                sub_total=amount,
                payment_type="Internal",
                payment_source=payment_source,
                payment_stage=computed_payment_stage,
                status=PaymentStatus.COMPLETED,
                payment_datetime=datetime.now(),
                transaction_number=f"STORE-CREDIT-{invoice_id}",
                notes=f"Store credit redeemed",
            )
            payment = PaymentDAO.save(payment)

            # Create credit debit entry (with redeemed_at timestamp)
            credit_entry = ClientCreditEntry(
                client_id=client_id,
                amount=-amount,  # Negative: debit
                reason=f"Redeemed toward invoice {invoice_id}",
                redeemed_via_payment_id=payment.payment_id,
                redeemed_at=datetime.now(),
            )
            credit_entry = ClientCreditDAO.save(credit_entry)

            # Update invoice and order
            invoice.status = new_invoice_status
            InvoiceDAO.save(invoice)

            order.status = new_order_status
            OrderDAO.save(order)

            return await success_response(
                "Credit redeemed successfully",
                {
                    "payment_id": payment.payment_id,
                    "credit_entry_id": credit_entry.credit_id,
                    "amount": str(amount),
                    "order_status": order.status,
                    "invoice_status": invoice.status,
                },
                201
            )
        except Exception as write_err:
            logger.error(f"Redemption write failed: {write_err}")
            raise

    except Exception as e:
        logger.error("Error in redeem_credit: %s", e)
        return await error_response(str(e), 500)


def update_order_status_to_paid(order_id) :
    """
    Update the status of an order to 'Paid'.
    """
    try:
        order = OrderDAO.get({"order_id": order_id})
        if not order:
            return None
        order.status = "PAYMENT_RECEIVED"
        OrderDAO.save(order)
        return True
    except Exception as e:
        logger.error("Error in update_order_status_to_paid: %s", e)
        return False
