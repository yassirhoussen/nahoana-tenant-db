"""
Invoices on BaseHandler (docs/new/CLIENT_INVOICE_PAYMENT_HANDLERS.md).

An invoice is a financial record built from an order, not something a caller fills in, so only the read, narrow
update, delete and purge verbs are standard; creation, resync, reconcile and the status routes are endpoints that
call src/business_logic/sales/invoice_logic.py. Order-scoped access (the storefront key with the order's X-Order-Token) is
checked in `check_found` for single reads and in `create`.

What changes for a caller:
  - `PUT /update/<id>` accepts only `charge_type` and `charge_amount` (it used to set ANY attribute on the invoice,
    totals and status included): change status with the status route, totals with /resync;
  - `DELETE /delete/<id>` is soft now (status Cancelled, pay link revoked) and `DELETE /purge/<id>` (ADMIN) removes
    the row, refused with 409 while payments exist; it used to hard-delete with no check;
  - a body field the API doesn't know is refused (400 VALIDATION_FAILED); an unknown list filter is a 400;
  - `POST /create` with `payment_type` "Cash" (any letter case) carries no charge (the check was `"CASH"` only, so
    it never matched the real value);
  - the status routes also answer POST; `GET /order/<id>` is unchanged.
"""

from quart import request

from src.business_logic.sales.invoice_logic import InvoiceLogic
from src.dao.customer.client_dao import ClientDAO
from src.dao.sales.invoice_dao import InvoiceDAO
from src.dao.sales.order_dao import OrderDAO
from src.dao.sales.payment_dao import PaymentDAO
from src.exceptions import Conflict, Forbidden, NotFound, ValidationFailed
from src.core.base_handler import BaseHandler, endpoint
from src.models.constants import InvoiceStatus, UserRole
from src.models.sales.invoice import Invoice
from src.core.security.access_control import order_access_allowed
from src.core.api.lookup import Lookup
from src.core.api.request_args import iso_date_arg
from src.core.api.request_schema import parse_body
from src.core.api.response import ok
from src.core.api.schema import Email, Enum, Money, Schema, Str
from src.business_logic.customer.invoice_email_logic import InvoiceEmailLogic
from src.business_logic.tenant.features import Features
from src.utils.utils import build_pagination
from src.core.security.caller import Caller
from src.business_logic.sales.payment_schedule import PaymentSchedule

STATUS = Enum(sorted(InvoiceStatus.VALID_STATUSES))


class InvoicePatch(Schema):
    partial = True
    invoice_id = Str()                                       # the console echoes the key; the URL's id wins
    charge_type = Str(max_length=60, nullable=True)
    charge_amount = Money(min=0, nullable=True)


class CreateInvoice(Schema):
    order_id = Str(required=True, allow_blank=False, max_length=64)
    charge_type = Str(max_length=60, nullable=True)
    charge_amount = Money(min=0, nullable=True)
    payment_type = Str(max_length=60, nullable=True)


class SendInvoiceBody(Schema):
    recipient_email = Email(max_length=254)                  # default: the client's email


class SendReminderBody(Schema):
    recipient_email = Email(max_length=254)
    amount = Money(min=0)                                    # default: the next instalment


class StatusBody(Schema):
    status = Enum(sorted(InvoiceStatus.VALID_STATUSES), required=True)




class InvoiceHandler(BaseHandler):
    blueprint_name = "invoices_management"
    model = Invoice
    dao = InvoiceDAO
    update_schema = InvoicePatch
    readonly = ("order_id", "client_id", "status")
    show = ("balance_due",)
    searchable = ("invoice_number",)
    filters = ("client_id", "order_id", "status")
    sortable = ("created_at", "invoice_number", "status")
    default_sort = ("created_at",)
    list_params = ("from", "to")
    exposes = ("list", "get", "update", "delete", "purge")
    lookups = {"invoice_number": Lookup(index="InvoiceNumberIndex", unique=True), "status": Lookup(values=tuple(sorted(InvoiceStatus.VALID_STATUSES)))}
    deleted_status = InvoiceStatus.CANCELLED
    ecom_verbs = ("get",)                                    # the storefront reads one invoice, with the order's token
    read_role = UserRole.MANAGER
    label = "Invoice"
    resource = "invoices"

    # ----- hooks -------------------------------------------------------------------------------------

    def check_found(self, invoice):
        order = OrderDAO.get({"order_id": invoice.order_id}) if invoice.order_id else None
        if not order_access_allowed(order, Caller.current(), request, required_scope="read"):
            raise Forbidden("Unauthorized")

    def dump_one(self, invoice):
        shown = {**super().dump_one(invoice), "client_name": self._names([invoice]).get(invoice.client_id, "")}
        return self._with_schedule(shown, invoice)

    @staticmethod
    def _with_schedule(shown: dict, invoice, order=None) -> dict:
        """`payment_schedule`: the instalments and what is next, for an order that allows partial payment (else null)."""
        if order is None and invoice.order_id:
            order = OrderDAO.get({"order_id": invoice.order_id})
        return {**shown, "payment_schedule": PaymentSchedule.for_invoice(invoice.to_dict(), order)}

    def mark_deleted(self, invoice):
        invoice.status = InvoiceStatus.CANCELLED
        invoice.active_pay_link_exp = None                   # a cancelled invoice can't be paid through an old link

    def before_purge(self, invoice):
        if PaymentDAO.get_by_secondary_key("InvoiceIdIndex", "invoice_id", invoice.invoice_id):
            raise Conflict("This invoice has payments recorded: cancel it instead of purging it")

    # ----- list: client names, ?q on the number or the client, ?from / ?to on the creation date ---------

    def _names(self, invoices) -> dict:
        ids = {i.client_id for i in invoices if i.client_id}
        found = ClientDAO.batch_get([{"client_id": c} for c in ids]) if ids else []
        return {c.client_id: f"{c.first_name or ''} {c.last_name or ''}".strip() for c in found}

    @staticmethod
    def _order_numbers(invoices) -> dict:
        """order_id -> the order's human number, for the orders these invoices belong to."""
        ids = {i.order_id for i in invoices if i.order_id}
        found = OrderDAO.batch_get([{"order_id": o} for o in ids]) if ids else []
        return {o.order_id: (o.order_number or "") for o in found}

    async def _page(self, records, query):
        page, next_cursor = query.apply(records)
        names = self._names(page)
        data = [{**self.response_schema.dump(i), "client_name": names.get(i.client_id, "")} for i in page]
        return await ok(data, "Invoices retrieved", pagination=build_pagination(query.limit, query.cursor, next_cursor))

    async def list_records(self, query):
        start, end = iso_date_arg("from"), iso_date_arg("to")
        records = [i for i in self.records()
                   if (not start or (i.created_at and i.created_at.date().isoformat() >= start))
                   and (not end or (i.created_at and i.created_at.date().isoformat() <= end))]
        if query.q:                                          # the invoice number (the standard search), the client's name or the order's number
            names = self._names(records)
            order_numbers = self._order_numbers(records)
            wanted, query.q = query.q, ""
            records = [i for i in records if wanted in (i.invoice_number or "").lower() or wanted in names.get(i.client_id, "").lower()
                       or wanted in order_numbers.get(i.order_id, "").lower() or wanted in (i.order_id or "").lower()]
        return await self._page(records, query)

    # ----- reads that are not the standard find -----------------------------------------------------------

    @endpoint("/order/<order_id>", methods=["GET"], role=UserRole.VIEWER, operation="invoices.by_order")
    async def by_order(self, order_id):
        invoices = self.dao.get_by_secondary_key("OrderIdIndex", "order_id", order_id) or []
        order = OrderDAO.get({"order_id": order_id}) if invoices else None
        return await ok([self._with_schedule(i.to_dict(), i, order) for i in invoices],
                        "invoice record retrieved successfully" if invoices else "no invoice found")

    @endpoint("/generate/<order_id>", methods=["GET"], operation="invoices.generate")
    async def generate(self, order_id):
        """The invoice data an order would produce, not saved."""
        try:
            data = await InvoiceLogic.generate_invoice_data(order_id)
        except ValueError as e:
            raise NotFound(str(e)) from None
        return await ok(data, "Invoice data generated")

    # ----- creating and repairing --------------------------------------------------------------------------

    @endpoint("/create", methods=["POST"], ecom=True, operation="invoices.create")
    async def create(self):
        data = await parse_body(CreateInvoice)
        order = OrderDAO.get({"order_id": data["order_id"]})
        if not order:
            raise NotFound("Order not found")
        if not order_access_allowed(order, Caller.current(), request):
            raise Forbidden("Unauthorized")
        invoice = await InvoiceLogic.create_for_order(order.order_id, data.get("charge_type"), data.get("charge_amount"), data.get("payment_type"))
        return await ok(invoice.to_dict(), "Invoice created")

    @endpoint("/<invoice_id>/resync", methods=["POST"], operation="invoices.resync")
    async def resync(self, invoice_id):
        invoice = self._load(invoice_id)
        return await ok((await InvoiceLogic.resync(invoice)).to_dict(), "Invoice resynced successfully")

    @endpoint("/<invoice_id>/reconcile-status", methods=["POST"], role=UserRole.SUPER_ADMIN, operation="invoices.reconcile_status")
    async def reconcile_status(self, invoice_id):
        return await ok(InvoiceLogic.reconcile(self._load(invoice_id)), "Invoice reconciled")

    # ----- mail to the customer (docs/INVOICE_EMAIL_ROUTES_REQUEST.md) ---------------------------------------

    @endpoint("/<invoice_id>/send", methods=["POST"], role=UserRole.MANAGER, operation="invoices.send")
    async def send(self, invoice_id):
        """Email the invoice (a receipt once it is Paid) with a fresh Pay-now link when it can still be paid."""
        data = await parse_body(SendInvoiceBody)
        result = InvoiceEmailLogic.send_invoice(self._load(invoice_id), data.get("recipient_email"))
        return await ok(result, "Invoice sent")

    @endpoint("/<invoice_id>/send-balance-reminder", methods=["POST"], role=UserRole.MANAGER, operation="invoices.send_balance_reminder")
    @Features.require_feature("partial_payment")
    async def send_balance_reminder(self, invoice_id):
        """Email a balance reminder: the amount due now, the balance after it, a pay link."""
        data = await parse_body(SendReminderBody)
        result = InvoiceEmailLogic.send_balance_reminder(self._load(invoice_id), data.get("recipient_email"), data.get("amount"))
        return await ok(result, "Balance reminder sent")

    # ----- status -------------------------------------------------------------------------------------------

    @endpoint("/update/<invoice_id>/status/<status>", methods=["PUT", "POST"], operation="invoices.set_status")
    async def set_status(self, invoice_id, status):
        if status not in InvoiceStatus.VALID_STATUSES:
            raise ValidationFailed(f"Invalid status '{status}'. Valid values: {', '.join(sorted(InvoiceStatus.VALID_STATUSES))}")
        return await self._change_status(self._load(invoice_id), status)

    @endpoint("/update/status/<invoice_id>", methods=["PUT", "POST"], operation="invoices.set_status_body")
    async def set_status_from_body(self, invoice_id):
        """Deprecated: the status in the body. Use /update/<id>/status/<status>."""
        data = await parse_body(StatusBody)
        return await self._change_status(self._load(invoice_id), data["status"])

    async def _change_status(self, invoice, status):
        InvoiceLogic.set_status(invoice, status)
        return await ok(invoice.to_dict(), "Invoice status updated")

    def _load(self, invoice_id):
        invoice = self.dao.get({"invoice_id": invoice_id})
        if not invoice:
            raise NotFound("Invoice not found")
        return invoice


invoices_management = InvoiceHandler()
