"""
Orders on BaseHandler (docs/new/ORDER_PREORDER_HANDLERS.md). The rules (lines built from the catalogue, create, edit,
status, cancel, link revocation) live in src/business_logic/sales/order_service.py; this class authenticates and shapes.

Who may call what: the staff session (by role), the admin key, or, for the routes marked ecom, the storefront key
with the order's `X-Order-Token` (the real token shown once at creation, or a derived order-view link token whose
scope must satisfy the route: read for the reads, pay for the tip and payments, full for the items edit).

What changes for a caller:
  - `DELETE /cancel/<id>` answers the order (it answered `{"order_id"}`) and is the standard soft delete;
  - a body field a route doesn't know is a 400 VALIDATION_FAILED on every write (it was ignored on some);
  - `PUT /update/<id>/address`, `/<id>/override-address` and `/<id>/override-items` work (they always failed: they built
    models with arguments those models don't take); override-items prices lines from the catalogue like every edit;
  - `GET /overview`, `GET /count/<client_id>/<status>` and `GET /list/items/<item_id>` work (they always failed);
  - `GET /list` filters the same, plus `?client_id`; the other list URLs (`/list/<status>`, `/list/client/<id>`) are
    aliases of it; an unknown list parameter is a 400;
  - `PATCH /status/<id>` also answers PUT and POST; `PATCH /<id>/override-status` refuses a status that doesn't exist.
"""
import logging


from quart import request

from src.business_logic.sales import order_service
from src.dao.catalog.item_dao import ItemDAO
from src.dao.sales.order_dao import OrderDAO
from src.exceptions import NhBaseException, Forbidden, NotFound, ValidationFailed
from src.core.base_handler import DEFAULT_PATHS, BaseHandler, endpoint
from src.models.constants import OrderStatus, PrepStatus, UserRole
from src.models.sales.order import Order
from src.core.security.access_control import order_access_allowed
from src.core.api.list_query import ListQuery
from src.core.api.lookup import Lookup
from src.core.api.request_args import iso_date_arg
from src.core.api.request_schema import parse_body
from src.core.api.response import created, ok
from src.core.api.schema import Bool, Enum, Int, ListOf, Money, Raw, Schema, Str, StrList
from src.utils.utils import build_pagination
from src.core.security.caller import Caller
from src.business_logic.sales.order_service import OrderService
from src.business_logic.sales.prep_queue import PrepQueue
from src.business_logic.tenant.features import Features

logger = logging.getLogger(__name__)

STATUS = Enum(order_service.ORDER_STATUSES)


class OrderBody(Schema):
    """The fields a create and a general or items edit share."""
    delivery_method = Str(max_length=40)
    delivery_date = Str(max_length=40, nullable=True)
    delivery_note = Str(max_length=2000, nullable=True)
    delivery_address = Raw(nullable=True)
    discount_ids = StrList(max_items=10)
    market_id = Str(max_length=64, nullable=True)             # the order's market (must exist); null clears it
    order_id = Str(nullable=True)                             # echoed by callers that merge URL params into the body; the URL wins


class CreateOrder(OrderBody):
    client_id = Str(required=True, allow_blank=False, max_length=64)
    orderItems = ListOf(Raw(), required=True, max_items=200)
    order_status = Str(max_length=40)
    allow_partial_payment = Bool()
    source = Str(max_length=40)
    # The admin console (and sw-db-lambda's callers) send the total they computed. It is accepted and never read:
    # prices and the total are derived server-side. Refusing it made every console create a 400 (found on test, 2026-12-23).
    order_total = Raw(nullable=True)


class UpdateOrder(OrderBody):
    orderItems = ListOf(Raw(), required=True, max_items=200)


class UpdateItems(OrderBody):
    partial = True
    orderItems = ListOf(Raw(), max_items=200)


class TipBody(Schema):
    tip_amount = Money(required=True, min=0)
    order_id = Str(nullable=True)


class AddressBody(Schema):
    delivery_address = Raw(required=True)


class ReleaseDrafts(Schema):
    older_than_days = Int(min=1, max=365, coerce=True)
    dry_run = Bool()


class StatusBody(Schema):
    status = Enum(order_service.ORDER_STATUSES, required=True)


class BulkStatusBody(Schema):
    order_ids = StrList(required=True, max_items=100)
    status = Enum(order_service.ORDER_STATUSES, required=True)


class PrepStatusBody(Schema):
    prep_status = Enum(PrepStatus.ALL, required=True)


class OverrideStatusBody(Schema):
    override_status = Enum(order_service.ORDER_STATUSES, required=True)


class OverrideItemsBody(Schema):
    items = ListOf(Raw(), required=True, max_items=200)


class PartialPaymentBody(Schema):
    allow_partial_payment = Bool(required=True)


class OrderHandler(BaseHandler):
    blueprint_name = "order_management"
    model = Order
    dao = OrderDAO
    hidden = ("active_order_link_exp",)
    searchable = ("order_id", "order_number")
    filters = ("status", "client_id", "source", "market_id")
    sortable = ("created_at", "delivery_date", "order_number", "status")
    default_sort = ()
    list_params = ("from", "to", "delivery_date_from", "delivery_date_to", "delivery_method")
    exposes = ("list", "get", "delete")
    audit_verbs = ()                                   # order_service writes the richer events (order_canceled, order_edited, ...)
    paths = {**DEFAULT_PATHS, "delete": ("DELETE", "/cancel/<{id}>")}
    lookups = {
        "order_number": Lookup(index="OrderNumberIndex", unique=True),
        "client_id": Lookup(index="ClientIdIndex", aliases=("/list/client/<value>",)),
        "status": Lookup(index="StatusIndex", aliases=("/list/<value>",), values=order_service.ORDER_STATUSES),
    }
    deleted_status = OrderStatus.CANCELED
    ecom_verbs = ("get",)
    label = "Order"
    resource = "orders"

    # ----- hooks ---------------------------------------------------------------------------------------

    def check_found(self, order):
        if not order_access_allowed(order, Caller.current(), request, required_scope="read"):
            raise Forbidden("Unauthorized")

    def mark_deleted(self, order):
        OrderService.cancel(order)

    # ----- list: ?q also matches the client's name; dates; client_name on every row ---------------------------

    async def _page(self, records, query):
        page, next_cursor = query.apply(records)
        names = OrderService.client_names(page)
        data = [{**self.response_schema.dump(o), "client_name": names.get(o.client_id, "")} for o in page]
        return await ok(data, "Orders retrieved", pagination=build_pagination(query.limit, query.cursor, next_cursor))


    def _candidates(self, query, start, end, due_from, due_to):
        """
        The orders the list filters (every filter is applied again to them, so this only has to return a superset).
        With a cached whole list there is nothing to save. Otherwise read the narrowest slice an index gives, and only
        scan when no filter has one: ?client_id (ClientIdIndex), ?status (StatusIndex), a delivery-date range
        (DeliveryDateIndex), a created-date range (CreatedAtIndex). A missing index falls back to the scan
        (BaseDAO.lookup_by_index*; run scripts/add_gsi.py).
        """
        if self._cached_list() is not None:
            return self.records()
        client_id, status = query.filters.get("client_id"), query.filters.get("status")
        if client_id:
            return OrderDAO.lookup_by_index("ClientIdIndex", "client_id", client_id)
        if due_from or due_to:
            return OrderDAO.find_by_delivery_date_range(due_from, due_to)
        if start or end:
            return OrderDAO.find_by_created_range(start, (end + "\uffff") if end else None)
        if status:
            return OrderDAO.lookup_by_index("StatusIndex", "status", status)
        return self.records()

    async def list_records(self, query):
        start, end = iso_date_arg("from"), iso_date_arg("to")
        due_from, due_to = iso_date_arg("delivery_date_from"), iso_date_arg("delivery_date_to")
        method = (request.args.get("delivery_method") or "").strip().lower()

        def keep(o):
            made = o.created_at.date().isoformat() if o.created_at else None
            if (start and (made is None or made < start)) or (end and (made is None or made > end)):
                return False
            if (due_from and (not o.delivery_date or o.delivery_date < due_from)) or (due_to and (not o.delivery_date or o.delivery_date > due_to)):
                return False
            how = (o.delivery_method or "").lower()
            return not method or (how.startswith("pickup") if method == "pickup" else how == method)

        records = [o for o in self._candidates(query, start, end, due_from, due_to) if keep(o)]
        if query.q:                                          # the id or number (the standard search) or the client's name
            names = OrderService.client_names(records)
            wanted, query.q = query.q, ""
            records = [o for o in records if wanted in (o.order_id or "").lower() or wanted in (o.order_number or "").lower()
                       or wanted in names.get(o.client_id, "").lower()]
        return await self._page(records, query)

    async def find_records(self, field, value, query, exact):
        if field == "status" or field == "client_id":
            return await self._page(self.find_by(field, value, exact), query)
        return await super().find_records(field, value, query, exact)

    # ----- create and edit -------------------------------------------------------------------------------------

    def _order(self, order_id):
        order = OrderDAO.get({"order_id": order_id})
        if not order:
            raise NotFound("Order not found")
        return order

    @endpoint("/create", methods=["POST"], ecom=True, operation="orders.create")
    async def create(self):
        data = await parse_body(CreateOrder)
        if not data["orderItems"]:
            raise ValidationFailed("orderItems cannot be empty")
        order, token = await OrderService.create(data, is_admin=Caller.current().acts_as_admin)
        return await created({**self.dump_one(order), "access_token": token}, "Order created successfully")

    @endpoint("/update/<order_id>", methods=["PUT", "POST"], ecom=True, operation="orders.edit")
    async def edit(self, order_id):
        data = await parse_body(UpdateOrder)
        order = self._order(order_id)
        if not order_access_allowed(order, Caller.current(), request):
            raise Forbidden("Unauthorized")
        order = await OrderService.update_order(order, data, is_admin=Caller.current().acts_as_admin)
        await OrderService.notify_update(order)
        return await ok(await OrderService.full_payload(order), "Order updated successfully")

    @endpoint("/update/<order_id>/items", methods=["PUT", "POST"], ecom=True, operation="orders.edit_items")
    async def edit_items(self, order_id):
        data = await parse_body(UpdateItems)
        order = self._order(order_id)
        is_admin = Caller.current().acts_as_admin
        if not is_admin and not order_access_allowed(order, Caller.current(), request, required_scope="full"):
            raise Forbidden("Unauthorized")
        order = await OrderService.update_items(order, data, is_admin=is_admin)
        return await ok(await OrderService.edit_result(
            order, orderItems=[oi.to_dict() for oi in order.orderItems], discount_ids=order.discount_ids,
            delivery_method=order.delivery_method, delivery_date=order.delivery_date), "Order updated successfully")

    @endpoint("/update/<order_id>/tip", methods=["PUT", "POST"], ecom=True, operation="orders.edit_tip")
    async def edit_tip(self, order_id):
        data = await parse_body(TipBody)
        order = self._order(order_id)
        if not Caller.current().acts_as_admin and not order_access_allowed(order, Caller.current(), request, required_scope="pay"):
            raise Forbidden("Unauthorized")
        order = await OrderService.update_tip(order, data["tip_amount"])
        return await ok(await OrderService.edit_result(order, tip_amount=str(data["tip_amount"])), "Tip updated")

    @endpoint("/update/<order_id>/address", methods=["PUT", "POST"], operation="orders.edit_address")
    async def edit_address(self, order_id):
        data = await parse_body(AddressBody)
        order = await OrderService.set_address(self._order(order_id), data["delivery_address"])
        return await ok(self.dump_one(order), "Order address updated")

    @endpoint("/<order_id>/partial-payment", methods=["PATCH", "PUT", "POST"], operation="orders.partial_payment")
    @Features.require_feature("partial_payment")
    async def partial_payment(self, order_id):
        data = await parse_body(PartialPaymentBody)
        order = self._order(order_id)
        if order.status not in (OrderStatus.DRAFT, OrderStatus.PAYMENT_RECEIVED):
            raise ValidationFailed(f"Cannot modify partial payment flag in {order.status} status. Only settable while Draft or Payment Received.")
        if data["allow_partial_payment"]:
            await OrderService.check_partial_allowed(order)
        OrderService.set_partial_payment(order, data["allow_partial_payment"])
        return await ok(self.dump_one(order), f"Partial payment flag set to {order.allow_partial_payment}")

    # ----- status ------------------------------------------------------------------------------------------------

    @endpoint("/status/<order_id>", methods=["PATCH", "PUT", "POST"], role=UserRole.VIEWER, operation="orders.set_status")
    async def set_status(self, order_id):
        data = await parse_body(StatusBody)
        if not data.get("status"):
            raise ValidationFailed("Invalid status")
        order = OrderService.change_status(self._order(order_id), data["status"], role=Caller.current().role)
        return await ok({"order_id": order.order_id, "status": order.status}, "Order status updated")

    @endpoint("/bulk-status", methods=["PATCH", "PUT", "POST"], role=UserRole.MANAGER, operation="orders.bulk_status")
    @Features.require_feature("bulk_order_status")
    async def bulk_status(self):
        """One status for up to 100 orders. Partial success: `updated[]` and `errors[]` (always 200 when the request itself is valid)."""
        data = await parse_body(BulkStatusBody)
        if not data["order_ids"]:
            raise ValidationFailed("order_ids is required")
        result = OrderService.change_status_many(data["order_ids"], data["status"], role=Caller.current().role)
        return await ok(result, f"{len(result['updated'])} order(s) updated, {len(result['errors'])} not changed")

    # ----- the kitchen view (feature: order_board) ------------------------------------------------------------------------

    @endpoint("/prep-queue", methods=["GET"], role=UserRole.VIEWER, operation="orders.prep_queue")
    @Features.require_feature("order_board")
    async def prep_queue(self):
        """The day's orders (`?date=YYYY-MM-DD`, default today in the tenant's zone) in production order, with what to make; `?delivery_method`, `?prep_status`."""
        allowed = {"date", "delivery_method", "prep_status"}
        unknown = sorted(set(request.args) - allowed)
        if unknown:
            raise ValidationFailed(f"Unknown query parameter(s): {', '.join(unknown)}")
        return await ok(PrepQueue.queue(iso_date_arg("date"), request.args.get("delivery_method"), request.args.get("prep_status")),
                        "Prep queue retrieved")

    @endpoint("/<order_id>/prep-status", methods=["PATCH", "PUT", "POST"], role=UserRole.VIEWER, operation="orders.prep_status")
    @Features.require_feature("order_board")
    async def set_prep_status(self, order_id):
        """pending / in_prep / ready: the kitchen's own marker. Never changes the order's `status`."""
        data = await parse_body(PrepStatusBody)
        order = PrepQueue.set_prep_status(self._order(order_id), data["prep_status"])
        return await ok({"order_id": order.order_id, "status": order.status, "prep_status": order.prep_status}, "Prep status updated")

    @endpoint("/<order_id>/override-status", methods=["PATCH", "PUT", "POST"], role=UserRole.ADMIN, operation="orders.override_status")
    async def override_status(self, order_id):
        data = await parse_body(OverrideStatusBody)
        order = OrderService.override_status(self._order(order_id), data["override_status"])
        return await ok({"order_id": order.order_id, "status": order.status}, "Order status overridden")

    @endpoint("/<order_id>/override-items", methods=["PUT", "POST"], role=UserRole.ADMIN, operation="orders.override_items")
    async def override_items(self, order_id):
        data = await parse_body(OverrideItemsBody)
        if not data["items"]:
            raise ValidationFailed("items are required")
        order = self._order(order_id)
        if not OrderService.can_update_items(order.status):
            raise ValidationFailed("Cannot override items after payment is received")
        OrderService.override_items(order, data["items"])
        return await ok(self.dump_one(order), "Order items overridden")

    @endpoint("/<order_id>/override-address", methods=["PUT", "POST"], role=UserRole.ADMIN, operation="orders.override_address")
    async def override_address(self, order_id):
        data = await parse_body(AddressBody)
        order = await OrderService.set_address(self._order(order_id), data["delivery_address"])
        return await ok(self.dump_one(order), "Order address overridden")

    # ----- the order-view link ---------------------------------------------------------------------------------------

    @endpoint("/<order_id>/link-token", methods=["GET"], role=UserRole.MANAGER, operation="orders.link_token")
    async def link_token(self, order_id):
        """Mint a derived order-view token (a second form of X-Order-Token). Never reachable with the storefront key."""
        from src.config.config import config
        if not config.get("ORDER_LINK_TOKEN_SECRET"):
            raise NhBaseException("Order-view link service unavailable", 500)
        order = self._order(order_id)
        exp = (request.args.get("exp") or "")
        if not exp.isdigit():
            raise ValidationFailed("exp is required and must be a unix timestamp")
        token, scope = OrderService.mint_link(order, int(exp), request.args.get("scope", "read"))
        return await ok({"order_link_token": token, "scope": scope}, "Order-view link token issued")

    # ----- reads that are not the standard find -------------------------------------------------------------------------

    @endpoint("/full/<order_id>", methods=["GET"], ecom=True, role=UserRole.VIEWER, operation="orders.full")
    async def full(self, order_id):
        order = self._order(order_id)
        if not order_access_allowed(order, Caller.current(), request, required_scope="read"):
            raise Forbidden("Unauthorized")
        return await ok(await OrderService.full_payload(order), "Full order retrieved successfully")

    @endpoint("/items/<order_id>", methods=["GET"], operation="orders.items")
    async def items(self, order_id):
        """The catalogue items the order's lines are for."""
        order = self._order(order_id)
        if not order.orderItems:
            raise NotFound("No items found in this order")
        found = ItemDAO.batch_get([oi.item_id for oi in order.orderItems if oi.item_id not in order_service.SENTINELS])
        if not found:
            raise NotFound("No items found for these item IDs")
        return await ok([i.to_dict() for i in found], "Order items retrieved")

    @endpoint("/address/<order_id>", methods=["GET"], operation="orders.address")
    async def address(self, order_id):
        order = self._order(order_id)
        return await ok(order.delivery_address.to_dict() if order.delivery_address else {}, "Order address retrieved")

    @endpoint("/next_statuses/<order_id>", methods=["GET"], operation="orders.next_statuses")
    async def next_statuses(self, order_id):
        return await ok(OrderService.next_statuses(self._order(order_id).status), "Next statuses retrieved")

    @endpoint("/can_update_items/<order_id>", methods=["GET"], operation="orders.can_update_items")
    async def can_update_items(self, order_id):
        return await ok({"can_update": OrderService.can_update_items(self._order(order_id).status)}, "Can update items")

    @endpoint("/release-stale-drafts", methods=["POST"], operation="orders.release_stale_drafts")
    async def release_stale_drafts(self):
        """Cancel abandoned Draft orders that still hold tracked stock (`inventory` feature). `{older_than_days?, dry_run?}`."""
        data = await parse_body(ReleaseDrafts)
        return await ok(OrderService.release_stale_drafts(data.get("older_than_days"), bool(data.get("dry_run"))), "Stale drafts processed")

    @endpoint("/can_cancel/<order_id>", methods=["GET"], operation="orders.can_cancel")
    async def can_cancel(self, order_id):
        return await ok({"can_cancel": OrderService.can_cancel_order(self._order(order_id).status)}, "Can cancel")

    @endpoint("/list/items/<item_id>", methods=["GET"], operation="orders.by_item")
    async def by_item(self, item_id):
        query = ListQuery.parse(request.args, searchable=self.searchable, filters=self.filters, sortable=self.sortable)
        if query.errors:
            return await self._invalid(query.errors)
        return await self._page([o for o in self.records() if any(oi.item_id == item_id for oi in o.orderItems)], query)

    @endpoint("/count/<client_id>/<status>", methods=["GET"], operation="orders.count")
    async def count(self, client_id, status):
        if status not in order_service.ORDER_STATUSES:
            raise ValidationFailed("Invalid status")
        orders = OrderDAO.get_by_secondary_key("ClientIdIndex", "client_id", client_id) or []
        return await ok({"count": sum(1 for o in orders if o.status == status)}, "Order count retrieved")

    @endpoint("/overview", methods=["GET"], operation="orders.overview")
    async def overview(self):
        return await ok(OrderService.overview(self.records()), "Orders overview retrieved")


order_management = OrderHandler()
