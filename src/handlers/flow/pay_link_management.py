"""
Pay links (docs/new/PAY_LINK_NOTIFICATION_HANDLERS.md): a self-serve payment namespace for the storefront's "pay your
balance" page, reached from a mailed link, so it can never hold an order token. Authenticated by `X-Pay-Link-Token`
(an HMAC the tenant admin key mints), never by `X-Order-Token`. Service endpoints: an `NhBlueprint` plus
src/business_logic/sales/pay_link_logic.py.

  GET  /api/pay-link/<invoice_id>/token?exp=   mint a token (staff or the tenant admin key; not the storefront key)
  GET  /api/pay-link/<invoice_id>              what the payer's page shows (storefront key + token)
  POST /api/pay-link/<invoice_id>/intent       ask whether an amount may be charged, before the gateway charge (storefront key + token)
  POST /api/pay-link/<invoice_id>/payments     pay through the link, once (storefront key + token)

The two storefront routes declare no staff role: they are customer routes (NON_STAFF_ROUTES).
"""
from datetime import datetime

from quart import request

from src.exceptions import Forbidden, ValidationFailed
from src.models.constants import PaymentSource, PaymentStatus, UserRole
from src.core.api.nh_blueprint import NhBlueprint
from src.core.security.pay_link_access_control import validate_pay_link_token
from src.core.api.request_schema import parse_body
from src.core.api.response import created, ok
from src.core.api.schema import Enum, Money, Raw, Schema, Str
from src.core.security.caller import Caller
from src.business_logic.sales.pay_link_logic import PayLinkLogic


class PayLinkPayment(Schema):
    amount = Money(required=True, min=0)
    payment_source = Enum((PaymentSource.HELCIM, PaymentSource.SQUARE), required=True)
    transaction_number = Str(required=True, allow_blank=False, max_length=120)
    payment_type = Str(max_length=60, nullable=True)
    sub_total = Money(nullable=True)
    tax = Money(nullable=True)
    discount = Money(nullable=True)
    charge_amount = Money(min=0, nullable=True)
    charge_type = Str(max_length=60, nullable=True)
    transaction_ip = Str(max_length=64, nullable=True)
    payment_datetime = Str(max_length=40, nullable=True)
    status = Enum(PaymentStatus, nullable=True)
    notes = Str(max_length=2000, nullable=True)
    transaction_gateway_detail = Raw(nullable=True)
    intent_token = Str(max_length=200, nullable=True)     # from POST /<invoice_id>/intent, made before the gateway charge
    # sent by older callers, always taken from the link instead
    payment_method = Str(nullable=True)
    order_id = Str(nullable=True)
    invoice_id = Str(nullable=True)


class PayIntent(Schema):
    amount = Money(required=True, min=0)


pay_link_management = NhBlueprint("pay_link_management", __name__)


def _authorized(invoice_id):
    """(invoice, exp) for a valid token on the storefront key, else 403 (never says which check failed)."""
    PayLinkLogic.require_secret()
    result = validate_pay_link_token(request, invoice_id, Caller.current())
    if result is None:
        raise Forbidden("Forbidden")
    return result


@pay_link_management.route("/<invoice_id>/token", methods=["GET"], role=UserRole.MANAGER, operation="pay_link.mint")
async def mint_token(invoice_id):
    PayLinkLogic.require_secret()
    raw = request.args.get("exp")
    if not raw or not raw.isdigit():
        raise ValidationFailed("exp is required and must be a unix timestamp")
    return await ok({"pay_link_token": PayLinkLogic.mint(invoice_id, int(raw))}, "Pay-link token issued")


@pay_link_management.route("/<invoice_id>", methods=["GET"], ecom=True, operation="pay_link.get")
async def get_pay_link_invoice(invoice_id):
    invoice, _ = _authorized(invoice_id)
    return await ok(PayLinkLogic.public_view(invoice), "Pay-link invoice retrieved")


@pay_link_management.route("/<invoice_id>/intent", methods=["POST"], ecom=True, operation="pay_link.intent")
async def create_payment_intent(invoice_id):
    invoice, _ = _authorized(invoice_id)
    data = await parse_body(PayIntent)
    return await created(PayLinkLogic.intent(invoice, data["amount"]), "Payment intent issued")


@pay_link_management.route("/<invoice_id>/payments", methods=["POST"], ecom=True, operation="pay_link.pay")
async def create_pay_link_payment(invoice_id):
    invoice, exp = _authorized(invoice_id)
    data = await parse_body(PayLinkPayment)
    if data.get("payment_datetime"):
        try:
            datetime.fromisoformat(data["payment_datetime"])
        except ValueError:
            raise ValidationFailed("payment_datetime must be an ISO 8601 date-time") from None
    payment, fresh = PayLinkLogic.pay(invoice, exp, data)
    return await created({"payment_id": payment.payment_id, "balance_due_after": fresh.to_dict()["balance_due"],
                          "invoice_status": fresh.status}, "Payment recorded")
