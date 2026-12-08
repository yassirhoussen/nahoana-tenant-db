import logging
import time
from decimal import Decimal, InvalidOperation

from quart import Blueprint, g, request

from src.business_logic.payment_logic import PaymentLogic
from src.exceptions import PaymentRejectedError
from src.config.config import config
from src.dao.client_dao import ClientDAO
from src.dao.invoice_dao import InvoiceDAO
from src.dao.order_dao import OrderDAO
from src.dao.pay_link_consumption_dao import PayLinkConsumptionDAO
from src.models.constants import PaymentMethod, PaymentSource, PaymentType
from src.models.pay_link_consumption import PayLinkConsumption
from src.utils.pay_link_access_control import mint_pay_link_token, validate_pay_link_token
from src.utils.response import error_response, success_response

logger = logging.getLogger(__name__)

# Defined here as a small blueprint separate from payment_management /
# invoice_management on purpose: this namespace is authenticated by
# X-Pay-Link-Token, never by X-Order-Token, and must never be wired into the
# order-scoped access-control path those handlers use.
pay_link_management = Blueprint("pay_link_management", __name__)

_PAYABLE_PAYMENT_SOURCES = (PaymentSource.HELCIM, PaymentSource.SQUARE)


def _secret_configured_guard():
    if not config.get("PAY_LINK_TOKEN_SECRET"):
        logger.critical("PAY_LINK_TOKEN_SECRET is not configured")
        return True
    return False


@pay_link_management.route("/<invoice_id>/token", methods=["GET"])
async def mint_token(invoice_id):
    """
    GET /api/pay-link/<invoice_id>/token?exp=<unix_ts>

    Admin-only (enforced by check_api_key()/quart_app.py — this route is
    deliberately absent from ECOM_ALLOWED_ROUTES, so the ecom key never
    reaches this handler at all). Issues a new pay-link token and supersedes
    any previously issued one for this invoice.
    """
    if _secret_configured_guard():
        return await error_response("Pay-link service unavailable", 500)

    invoice = InvoiceDAO.get({"invoice_id": invoice_id})
    if not invoice:
        return await error_response("Invoice not found", 404)

    exp_raw = request.args.get("exp")
    if not exp_raw or not exp_raw.isdigit():
        return await error_response("exp is required and must be a unix timestamp", 400)
    exp = int(exp_raw)
    now = int(time.time())
    max_ttl = config.get("MAX_PAY_LINK_TTL_SECONDS")
    if exp <= now or exp > now + max_ttl:
        return await error_response(
            "exp must be in the future and within the allowed pay-link TTL", 400
        )

    order = OrderDAO.get({"order_id": invoice.order_id})
    if not order:
        return await error_response("Order not found", 404)
    if not PaymentLogic.is_payable(order, invoice):
        return await error_response("This invoice is no longer payable", 409)

    token = mint_pay_link_token(invoice, exp)

    invoice.active_pay_link_exp = exp
    InvoiceDAO.save(invoice)

    return await success_response("Pay-link token issued", {"pay_link_token": token})


@pay_link_management.route("/<invoice_id>", methods=["GET"])
async def get_pay_link_invoice(invoice_id):
    """
    GET /api/pay-link/<invoice_id>

    ecom key + X-Pay-Link-Token only. Read-only, narrow response shape —
    never the full invoice/order/client records.
    """
    if _secret_configured_guard():
        return await error_response("Pay-link service unavailable", 500)

    result = validate_pay_link_token(request, invoice_id, g.get("api_scope"))
    if result is None:
        return await error_response("Forbidden", 403)
    invoice, _exp = result

    order = OrderDAO.get({"order_id": invoice.order_id})
    if not order:
        return await error_response("Forbidden", 403)

    client = ClientDAO.get({"client_id": invoice.client_id}) if invoice.client_id else None
    invoice_dict = invoice.to_dict()

    return await success_response(
        "Pay-link invoice retrieved",
        {
            "invoice": {
                "invoice_number": invoice.invoice_number,
                "balance_due": invoice_dict["balance_due"],
                "status": invoice.status,
            },
            "order": {
                "order_id": order.order_id,
                "allow_partial_payment": order.allow_partial_payment,
                "status": order.status,
            },
            "client": (
                {
                    "first_name": client.first_name,
                    "last_name": client.last_name,
                    "email": client.email,
                }
                if client
                else None
            ),
        },
    )


@pay_link_management.route("/<invoice_id>/payments", methods=["POST"])
async def create_pay_link_payment(invoice_id):
    """
    POST /api/pay-link/<invoice_id>/payments

    ecom key + X-Pay-Link-Token only. Required body: {"amount",
    "payment_source", "transaction_number"} — payment_method is always
    hardcoded "Online", order_id/invoice_id come from the URL/token, never
    the body. Optional fee-breakdown + gateway-audit fields (sub_total, tax,
    discount, charge_amount, charge_type, payment_type, transaction_ip,
    payment_datetime, status, notes, transaction_gateway_detail) are
    forwarded through to Payment.from_dict when present — see
    docs/PAY_LINK_PAYMENT_DETAIL_REQUEST.md.
    """
    if _secret_configured_guard():
        return await error_response("Pay-link service unavailable", 500)

    result = validate_pay_link_token(request, invoice_id, g.get("api_scope"))
    if result is None:
        return await error_response("Forbidden", 403)
    invoice, exp = result

    data = await request.get_json()
    if not data:
        return await error_response("No data provided", 400)

    payment_source = data.get("payment_source")
    if payment_source not in _PAYABLE_PAYMENT_SOURCES:
        return await error_response("payment_source must be Helcim or Square", 400)
    transaction_number = data.get("transaction_number")
    if not transaction_number:
        return await error_response("transaction_number is required", 400)
    try:
        requested_amount = Decimal(str(data.get("amount", "0")))
    except InvalidOperation:
        return await error_response("amount must be a valid decimal", 400)

    order = OrderDAO.get({"order_id": invoice.order_id})
    if not order:
        return await error_response("Forbidden", 403)
    if not PaymentLogic.is_payable(order, invoice):
        return await error_response("This invoice is no longer payable", 409)

    balance_due = Decimal(invoice.to_dict()["balance_due"])
    if balance_due <= 0:
        # If this very transaction is what paid the invoice off (a retry, or
        # losing a race), say so instead of "nothing owed".
        existing = PaymentLogic.find_recorded_payments(transaction_number)
        if existing:
            pe = PaymentLogic.duplicate_error(existing, order, invoice)
            return await error_response(str(pe), pe.status_code, **pe.extra)
        return await error_response("This invoice has no outstanding balance", 409)

    applied_amount = min(requested_amount, balance_due)
    if applied_amount <= 0:
        return await error_response("amount must be greater than zero", 400)

    # Reserve the token first — this conditional insert is the real atomic
    # single-use gate (a plain existence pre-check has a TOCTOU race under
    # concurrent requests; this doesn't). No payment is attempted if the
    # reservation fails.
    reserved = PayLinkConsumptionDAO.create_if_absent(
        PayLinkConsumption(invoice_id=invoice_id, exp=exp),
        condition_expr="attribute_not_exists(consumption_key)",
    )
    if not reserved:
        return await error_response("Forbidden", 403)

    payment_data = {
        "order_id": invoice.order_id,
        "invoice_id": invoice_id,
        "total": str(applied_amount),
        "payment_type": data.get("payment_type") or PaymentType.CREDIT_CARD,
        "payment_method": PaymentMethod.ONLINE,
        "payment_source": payment_source,
        "transaction_number": transaction_number,
        "client_id": invoice.client_id,
    }
    # Fee breakdown + gateway audit detail — forwarded as sent, only when
    # present, so absent keys still fall through to Payment.from_dict's own
    # defaults (e.g. status -> "Completed") instead of being overridden with
    # None. See docs/PAY_LINK_PAYMENT_DETAIL_REQUEST.md.
    for field in (
        "sub_total", "tax", "discount", "charge_amount", "charge_type",
        "transaction_ip", "payment_datetime", "status", "notes",
        "transaction_gateway_detail",
    ):
        if data.get(field) is not None:
            payment_data[field] = data[field]
    try:
        payment, invoice, order = PaymentLogic.create_payment(payment_data, order, invoice)
    except PaymentRejectedError as pe:
        # Charge never landed — release the reservation so a legitimate
        # retry with the same still-live token is possible.
        PayLinkConsumptionDAO.hard_delete({"consumption_key": PayLinkConsumption.key_for(invoice_id, exp)})
        return await error_response(str(pe), pe.status_code, **pe.extra)
    except Exception as e:
        PayLinkConsumptionDAO.hard_delete({"consumption_key": PayLinkConsumption.key_for(invoice_id, exp)})
        logger.error("Error in create_pay_link_payment: %s", e)
        return await error_response(str(e), 500)

    # Fill in the real payment_id on the already-reserved consumption row —
    # ordinary write, no race to guard: the row already exists and already
    # blocks replay regardless of whether payment_id is populated yet.
    PayLinkConsumptionDAO.save(
        PayLinkConsumption(invoice_id=invoice_id, exp=exp, payment_id=payment.payment_id)
    )

    fresh_invoice = InvoiceDAO.get({"invoice_id": invoice_id})
    fresh_invoice_dict = fresh_invoice.to_dict()
    return await success_response(
        "Payment recorded",
        {
            "payment_id": payment.payment_id,
            "balance_due_after": fresh_invoice_dict["balance_due"],
            "invoice_status": fresh_invoice.status,
        },
        201,
    )
