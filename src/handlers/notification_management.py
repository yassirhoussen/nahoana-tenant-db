"""
Notifications on BaseHandler (docs/new/PAY_LINK_NOTIFICATION_HANDLERS.md): the inquiry inbox, the public inquiry form,
and the order confirmation email.

The resource is the `Inquiry` (list and get are the standard verbs, served under `/inquiries`: the URLs are unchanged,
`/inquiries` and `/inquiries/<id>` are aliases). Everything that sends mail or moves a status is an endpoint over
src/business_logic/notification_logic.py. `send_order_confirmation` and `send_order_update_notification` live there;
they are re-exported here because the order and preorder handlers import them from this module.

What changes for a caller:
  - `POST /inquiry` refuses a field it doesn't know and an over-long first/last name, subject, phone, date or
    location (400 VALIDATION_FAILED); it used to cut them silently;
  - `PATCH /inquiries/<id>/status` also answers PUT and POST; an unknown status is a 400 with `errors[]`;
  - the list takes `?status=`, `?email=`, `?q=`, `?sort=` and refuses unknown query parameters; the new lookups are
    `GET /inquiries/status/<s>` and `/inquiries/email/<e>`; records no longer carry `tenant_id`.
"""
from quart import request

from src.business_logic.notification_logic import (  # noqa: F401  (re-exported for the order handlers)
    apply_inquiry_status, send_order_confirmation, send_order_update_notification, set_inquiry_status, submit_inquiry)
from src.dao.inquiry_dao import InquiryDAO
from src.dao.order_dao import OrderDAO
from src.exceptions import Forbidden, NotFound
from src.handlers.base_handler import BaseHandler, DEFAULT_PATHS, endpoint
from src.models.constants import UserRole
from src.models.inquiry import Inquiry, InquiryStatus
from src.core.security.access_control import TOKEN_HEADER, order_access_allowed
from src.core.api.lookup import Lookup
from src.core.api.nh_blueprint import Alias
from src.core.api.request_schema import parse_body
from src.core.api.response import created, ok
from src.core.api.schema import Email, Enum, Schema, Str
from src.core.security.caller import Caller

STATUS = Enum((InquiryStatus.RECEIVED, InquiryStatus.READ, InquiryStatus.ACTIONED, InquiryStatus.COMPLETE))


class InquiryForm(Schema):
    first_name = Str(required=True, allow_blank=False, max_length=100)
    last_name = Str(required=True, allow_blank=False, max_length=100)
    email = Email(required=True, max_length=254)
    message = Str(required=True, allow_blank=False, max_length=1000)
    subject = Str(max_length=200, nullable=True)
    phone = Str(max_length=30, nullable=True)
    expected_date = Str(max_length=100, nullable=True)
    expected_location = Str(max_length=200, nullable=True)


class InquiryStatusBody(Schema):
    status = Enum((InquiryStatus.RECEIVED, InquiryStatus.READ, InquiryStatus.ACTIONED, InquiryStatus.COMPLETE), required=True)


class OrderConfirmationBody(Schema):
    order_id = Str(required=True, allow_blank=False, max_length=64)


class NotificationHandler(BaseHandler):
    blueprint_name = "notification_management"
    model = Inquiry
    dao = InquiryDAO
    exposes = ("list", "get")
    paths = {**DEFAULT_PATHS, "list": ("GET", "/inquiries/list"), "get": ("GET", "/inquiries/id/<value>"),
             "find": ("GET", "/inquiries/<field>/<value>")}
    searchable = ("first_name", "last_name", "email", "subject", "message")
    filters = ("status", "email")
    sortable = ("received_at", "status", "last_name")
    default_sort = ("received_at",)
    lookups = {"status": Lookup(values=(InquiryStatus.RECEIVED, InquiryStatus.READ, InquiryStatus.ACTIONED, InquiryStatus.COMPLETE)),
               "email": Lookup()}
    read_role = UserRole.MANAGER
    write_role = UserRole.MANAGER
    audit_mask = ("first_name", "last_name", "email", "phone", "message")      # what a customer wrote: said to have changed, not shown
    label = "Inquiry"
    resource = "inquiries"

    def _find_aliases(self):
        """The URLs this module always had: `/inquiries` (the list) and `/inquiries/<inquiry_id>`."""
        return [*super()._find_aliases(),
                Alias("/inquiries", {"field": None, "value": None}, operation="inquiries.list"),
                Alias("/inquiries/<value>", {"field": "inquiry_id"}, operation="inquiries.get")]

    # ----- the public form --------------------------------------------------------------------------------

    @endpoint("/inquiry", methods=["POST"], ecom=True, role=None, operation="inquiries.submit")
    async def submit(self):
        """The shop's custom-product / contact form: saved, then a boutique email and a customer email (never fail the 201)."""
        inquiry = submit_inquiry(await parse_body(InquiryForm))
        return await created(self.response_schema.dump(inquiry), "Inquiry sent successfully")

    # ----- staff -----------------------------------------------------------------------------------------

    @endpoint("/inquiries/<inquiry_id>/status", methods=["PATCH", "PUT", "POST"], operation="inquiries.set_status")
    async def set_status(self, inquiry_id):
        data = await parse_body(InquiryStatusBody)
        inquiry = InquiryDAO.get({"inquiry_id": inquiry_id})
        if not inquiry:
            raise NotFound("Inquiry not found")
        before = self.audit_snapshot(inquiry)
        apply_inquiry_status(inquiry, data["status"])
        self.save_audited(inquiry, "update", before)
        return await ok(self.response_schema.dump(inquiry), "Inquiry status updated")

    @endpoint("/order-confirmation", methods=["POST"], ecom=True, operation="notifications.order_confirmation")
    async def order_confirmation(self):
        """Send the order's confirmation email (admin key, or the storefront key with the order's real token)."""
        data = await parse_body(OrderConfirmationBody)
        order = OrderDAO.get({"order_id": data["order_id"]})
        if not order:
            raise NotFound(f"Order {data['order_id']} not found")
        if not order_access_allowed(order, Caller.current(), request):
            raise Forbidden("Forbidden")
        result = await send_order_confirmation(order.order_id, order.client_id, access_token=request.headers.get(TOKEN_HEADER))
        if result.get("skipped"):
            return await ok({"skipped": True, "reason": result["reason"]}, "Confirmation email skipped")
        if not result["success"]:
            if "not found" in result["error"]:
                raise NotFound(result["error"])
            raise RuntimeError(result["error"])
        return await ok({"email": result["email"]}, "Confirmation email sent")


notification_management = NotificationHandler()
