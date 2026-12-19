"""
Payments on BaseHandler (docs/new/CLIENT_INVOICE_PAYMENT_HANDLERS.md).

A payment is a financial record that other records depend on (its invoice, its order, the client's credit), so a
caller never writes one directly: only the read verbs are standard (`list`, `get`, lookups). Recording money
(`/create`), reversing it (`/refund/...`), closing one that never settled (`/cancel`, `/failed`) and paying from
store credit (`/redeem-credit`) are endpoints over src/business_logic/sales/payment_logic.py, which keeps the invoice and
order statuses in step. Order-scoped access (the storefront key with the order's X-Order-Token) is checked in the
two routes the storefront may call: `/order/<order_id>` and `/create`.

What changes for a caller:
  - `POST /create` refuses a field it doesn't know (400 VALIDATION_FAILED) and an invoice that isn't the order's;
    the amount may be sent as `amount` (documented) or `total` (what the logic always read), and must be > 0;
  - `PUT /cancel/<id>` and `PUT /failed/<id>` used to answer 500 every time (a coding error); they now move a
    Pending payment to Canceled / Failed and answer 409 for a payment that already settled;
  - `POST /redeem-credit` also refuses an invoice that isn't the order's, or one that's no longer payable (409),
    and undoes its first write if a later one fails;
  - `GET /list` and the lookups answer the same page envelope; an unknown filter is a 400; `GET /invoice/<id>` is
    now the lookup `GET /invoice_id/<id>` (the old URL still works).
"""
from datetime import datetime
from decimal import Decimal

from quart import request

from src.business_logic.sales.payment_logic import PaymentLogic
from src.business_logic.constants import MANUAL_REFUND_SOURCES
from src.dao.sales.invoice_dao import InvoiceDAO
from src.dao.sales.order_dao import OrderDAO
from src.dao.sales.payment_dao import PaymentDAO
from src.exceptions import Conflict, Forbidden, NotFound, ValidationFailed
from src.core.base_handler import BaseHandler, endpoint
from src.models.constants import ErrorCode, PaymentMethod, PaymentSource, PaymentStatus, PaymentType, UserRole
from src.models.sales.payment import Payment
from src.core.security.access_control import order_access_allowed
from src.core.api.list_query import ListQuery
from src.core.api.lookup import Lookup
from src.core.api.request_schema import parse_body
from src.core.api.response import created, ok
from src.core.api.schema import Enum, Money, Raw, Schema, Str
from src.core.security.caller import Caller
from src.business_logic.tenant.features import Features

# A pay-scope derived order-view link is a mailed, forwardable credential (the same trust tier as X-Pay-Link-Token),
# so it may only record gateway payments, as Online: it can't assert a staff judgment such as "paid in Cash".
_DERIVED_SOURCES = (PaymentSource.HELCIM, PaymentSource.SQUARE)


class CreatePayment(Schema):
    order_id = Str(required=True, allow_blank=False, max_length=64)
    invoice_id = Str(required=True, allow_blank=False, max_length=64)
    amount = Money(min=0)                                    # the documented name; `total` is accepted too
    total = Money(min=0)
    sub_total = Money(nullable=True)
    tax = Money(nullable=True)
    discount = Money(nullable=True)
    charge_amount = Money(min=0, nullable=True)
    charge_type = Str(max_length=60, nullable=True)
    payment_type = Enum(PaymentType, nullable=True)
    payment_source = Enum(PaymentSource, nullable=True)
    payment_method = Enum(PaymentMethod, nullable=True)
    payment_stage = Str(max_length=20, nullable=True)        # ignored: recomputed from the balance
    status = Enum(PaymentStatus, nullable=True)
    transaction_number = Str(max_length=120, nullable=True)
    transaction_ip = Str(max_length=64, nullable=True)
    transaction_idempotency_key = Str(max_length=64, nullable=True)
    payment_datetime = Str(max_length=40, nullable=True)     # ISO 8601
    notes = Str(max_length=2000, nullable=True)
    client_id = Str(max_length=64, nullable=True)
    transaction_gateway_detail = Raw(nullable=True)


class ManualRefund(Schema):
    payment_source = Enum(MANUAL_REFUND_SOURCES, required=True)
    reason = Str(max_length=500, nullable=True)
    manual_ref = Str(max_length=120, nullable=True)


class RefundBody(Schema):
    reason = Str(max_length=500, nullable=True)


class ResolveReview(Schema):
    note = Str(required=True, allow_blank=False, max_length=1000)     # what staff did about it (topped up, refunded, accepted)


class RedeemCredit(Schema):
    invoice_id = Str(required=True, allow_blank=False, max_length=64)
    order_id = Str(required=True, allow_blank=False, max_length=64)
    client_id = Str(required=True, allow_blank=False, max_length=64)
    amount = Money(required=True, min=0)
    payment_source = Str(max_length=60, nullable=True)


async def _optional_body(schema):
    """A body that may be absent (DELETE /refund): {} when there is none, else parsed like parse_body."""
    try:
        body = await request.get_json(silent=True)
    except Exception:  # noqa: BLE001
        body = None
    return await parse_body(schema) if body else {}


class PaymentHandler(BaseHandler):
    blueprint_name = "payment_management"
    model = Payment
    dao = PaymentDAO
    hidden = ("PaymentMethod", "Created_at", "Updated_at")   # constructor spellings of payment_method / created_at
    show = ("payment_method", "created_at", "updated_at")
    searchable = ("transaction_number", "payment_id", "order_id", "invoice_id")
    filters = ("order_id", "invoice_id", "client_id", "status", "payment_type", "payment_source", "payment_stage")
    sortable = ("created_at", "payment_datetime", "status", "total")
    default_sort = ("created_at",)
    exposes = ("list", "get")
    lookups = {
        "invoice_id": Lookup(index="InvoiceIdIndex", aliases=("/invoice/<value>",)),
        "transaction_number": Lookup(index="TransactionNumberIndex"),
        "status": Lookup(values=tuple(sorted(v for k, v in vars(PaymentStatus).items() if not k.startswith("_")))),
    }
    read_role = UserRole.MANAGER
    write_role = UserRole.MANAGER
    label = "Payment"
    resource = "payments"

    # ----- list: an order's payments come from its index, not a scan -----------------------------------

    async def list_records(self, query):
        order_id = query.filters.get("order_id")
        records = self.dao.get_by_secondary_key("OrderIdIndex", "order_id", order_id) or [] if order_id else self.records()
        return await self._page(records, query)

    # ----- reads that are not the standard find ---------------------------------------------------------

    @endpoint("/order/<order_id>", methods=["GET"], ecom=True, operation="payments.by_order")
    async def by_order(self, order_id):
        order = OrderDAO.get({"order_id": order_id})
        if not order:
            raise NotFound("Order not found")
        if not order_access_allowed(order, Caller.current(), request, required_scope="read"):
            raise Forbidden("Unauthorized")
        payments = self.dao.get_by_secondary_key("OrderIdIndex", "order_id", order_id) or []
        if not payments:
            return await ok([], "no payment found")
        return await ok([self.response_schema.dump(p) for p in payments], "payment record retrieved successfully")

    # ----- recording money ------------------------------------------------------------------------------

    @endpoint("/create", methods=["POST"], ecom=True, operation="payments.create")
    async def create(self):
        """Record a payment against an invoice (partial when the order allows it); the stage is worked out here."""
        data = await parse_body(CreatePayment)
        invoice = InvoiceDAO.get({"invoice_id": data["invoice_id"]})
        if not invoice:
            raise NotFound("Invoice not found")
        order = OrderDAO.get({"order_id": data["order_id"]})
        if not order:
            raise NotFound("Order not found")
        auth = order_access_allowed(order, Caller.current(), request, required_scope="pay")
        if not auth:
            raise Forbidden("Unauthorized")
        if invoice.order_id != order.order_id:
            raise ValidationFailed("The invoice does not belong to this order")

        amount = data.pop("total", None) if data.get("total") is not None else data.get("amount")
        data.pop("amount", None)
        if amount is None or amount <= 0:
            raise ValidationFailed("amount must be greater than zero", error_code=ErrorCode.VALIDATION_FAILED)
        if data.get("payment_datetime"):
            try:
                datetime.fromisoformat(data["payment_datetime"])
            except ValueError:
                raise ValidationFailed("payment_datetime must be an ISO 8601 date-time") from None
        if auth == "derived":
            if data.get("payment_source") not in _DERIVED_SOURCES:
                raise ValidationFailed("payment_source must be Helcim or Square")
            data["payment_method"] = PaymentMethod.ONLINE

        payload = {k: (str(v) if isinstance(v, Decimal) else v) for k, v in data.items() if v is not None}
        payload["total"] = str(amount)
        payment, _, _ = PaymentLogic.create_payment(payload, order, invoice)
        return await created(self.response_schema.dump(payment), "payment record create successfully")

    # ----- payments recorded against the tenant's amount rules (src/business_logic/sales/payment_intent.py) ------

    @endpoint("/review", methods=["GET"], operation="payments.review_list")
    async def review_list(self):
        """Payments flagged `needs_review` and not yet resolved: the money moved, so each is recorded and waits for staff."""
        query = ListQuery.parse(request.args, searchable=self.searchable, filters=self.filters,
                                sortable=self.sortable, default_sort=self.default_sort, extra=self.list_params)
        if query.errors:
            return await self._invalid(query.errors)
        return await self._page([p for p in self.records() if p.needs_review], query)

    @endpoint("/review/<payment_id>/resolve", methods=["POST"], operation="payments.review_resolve")
    async def review_resolve(self, payment_id):
        """Clear a payment's review flag with a note of what was done; the reason stays on the record."""
        data = await parse_body(ResolveReview)
        payment = self.dao.get({"payment_id": payment_id})
        if not payment:
            raise NotFound("Payment not found")
        if not payment.needs_review:
            raise Conflict("This payment is not waiting for review")
        before = self.audit_snapshot(payment)
        payment.needs_review = False
        payment.review_note = data["note"]
        payment.reviewed_at = datetime.now().isoformat()
        self.save_audited(payment, "update", before)
        return await ok(self.response_schema.dump(payment), "Payment review resolved")

    # ----- reversing money --------------------------------------------------------------------------------

    @endpoint("/refund/manual/<payment_id>", methods=["POST"], operation="payments.refund_manual")
    async def refund_manual(self, payment_id):
        """Record a refund for a Cash / Square / E-Transfer / Internal payment: no gateway call, staff reverse it offline."""
        data = await parse_body(ManualRefund)
        done = PaymentLogic.refund(payment_id, manual=True, payment_source=data["payment_source"],
                                   reason=data.get("reason") or "", manual_ref=data.get("manual_ref") or "")
        return await ok({
            "refund_amount": float(done["amount"]),
            "payment_source": data["payment_source"],
            "order_status": done["order"].status,
            "invoice_status": done["invoice"].status if done["invoice"] else None,
            "manual_ref": done["manual_ref"],
        }, "Manual refund recorded successfully")

    @endpoint("/refund/<payment_id>", methods=["DELETE"], operation="payments.refund")
    async def refund(self, payment_id):
        """Refund a payment in full (any source); the answer's payment_source tells the caller where to reverse it."""
        data = await _optional_body(RefundBody)
        done = PaymentLogic.refund(payment_id, manual=False, reason=data.get("reason") or "")
        return await created({
            "refund_payment": self.response_schema.dump(done["refund"]),
            "refund_amount": str(done["amount"]),
            "charge_amount_retained": str(done["payment"].charge_amount or 0),
            "payment_source": getattr(done["payment"], "payment_source", None),
            "order_status": done["order"].status,
            "invoice_status": done["invoice"].status if done["invoice"] else None,
        }, "Refund processed successfully")

    # ----- closing a payment that never settled ---------------------------------------------------------

    @endpoint("/cancel/<payment_id>", methods=["PUT"], operation="payments.cancel")
    async def cancel(self, payment_id):
        payment = PaymentLogic.settle_as(payment_id, PaymentStatus.CANCELED)
        return await ok(self.response_schema.dump(payment), "payment cancelled successfully")

    @endpoint("/failed/<payment_id>", methods=["PUT"], operation="payments.fail")
    async def mark_failed(self, payment_id):
        payment = PaymentLogic.settle_as(payment_id, PaymentStatus.FAILED)
        return await ok(self.response_schema.dump(payment), "payment status updated to failed")

    # ----- store credit -----------------------------------------------------------------------------------

    @endpoint("/redeem-credit", methods=["POST"], operation="payments.redeem_credit")
    @Features.require_feature("store_credit")
    async def redeem_credit(self):
        data = await parse_body(RedeemCredit)
        done = PaymentLogic.redeem_credit(data["invoice_id"], data["order_id"], data["client_id"], data["amount"],
                                          data.get("payment_source") or "Store Credit")
        return await created({
            "payment_id": done["payment"].payment_id,
            "credit_entry_id": done["credit_entry"].credit_id,
            "amount": str(data["amount"]),
            "order_status": done["order"].status,
            "invoice_status": done["invoice"].status,
        }, "Credit redeemed successfully")


payment_management = PaymentHandler()
