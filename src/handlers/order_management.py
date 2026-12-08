from quart import Blueprint, request, g
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
import time

from src.utils.response import success_response, error_response
from src.utils.utils import (
    decimal_2_places,
    parse_pagination_params,
    build_pagination,
    safe_decimal,
)
from src.utils.address_calc import geocode_address
from src.utils.geocoding import resolve_delivery_address
from src.utils.access_control import (
    generate_access_token,
    hash_access_token,
    order_access_allowed,
    mint_order_link_token,
    ORDER_LINK_SCOPE_HIERARCHY,
)

from src.business_logic.invoice_logic import InvoiceLogic
from src.business_logic.order_logic import OrderLogic
from src.config.config import config
from src.config.tenant_settings import current_settings
from src.utils.utils import normalize_bool

from src.models.user import User
from src.models.order import Order, OrderItem
from src.models.invoice import InvoiceItem
from src.models.constants import OrderStatus, DeliveryMethod
from src.models.item import Item
from src.models.address import Address
from src.dao.order_dao import OrderDAO
from src.dao.user_dao import UserDAO
from src.dao.client_dao import ClientDAO
from src.dao.item_dao import ItemDAO
from src.dao.invoice_dao import InvoiceDAO
from src.dao.discount_dao import DiscountDAO
from src.handlers.notification_management import send_order_update_notification
import json
import logging

logger = logging.getLogger(__name__)

order_management = Blueprint("order_management", __name__)


def _build_validated_order_item(
    oi, items_master, tip_taxable, allow_discount_sentinel=False
):
    """
    Validates customizations (if any) against the item master, computes
    the resolved price (base option price + customization modifiers),
    snapshots customizations, and returns a fully built OrderItem.
    Raises ValueError with a 422-style message on validation failure.

    Price is now ALWAYS derived from the item master for a real catalogue
    item, unconditionally — never trusted from the payload. Confirmed safe
    to tighten unconditionally (not just for derived-token callers): no
    sw-admin-console workflow submits an arbitrary plain-item price; every
    line price it sends is already computed client-side from the catalogue.
    See docs/ORDER_SELF_SERVICE_EDIT_DB_LAMBDA_IMPLEMENTATION_PLAN.md §5a.

    allow_discount_sentinel defaults to False (fail-closed) — only call
    sites that have confirmed the caller is the admin key should pass True.
    The discount sentinel (OrderLogic.DISCOUNT_SENTINEL) is an admin-
    console-only mechanism with a caller-supplied price by design (see §5b
    of the same doc) — it can never be made safe for a lower-trust caller
    the way a real catalogue item's price now is, so it's gated on caller
    identity instead of validated.
    """
    item_id = oi.get("item_id")
    if item_id == OrderLogic.TIP_SENTINEL:
        return OrderItem.from_dict({**oi, "is_taxable": tip_taxable})

    if item_id == OrderLogic.DISCOUNT_SENTINEL:
        if not allow_discount_sentinel:
            raise ValueError("This item is not permitted via this endpoint")
        return OrderItem.from_dict({**oi, "is_taxable": False})

    master = items_master.get(item_id)
    if master is None:
        raise ValueError(f"Unknown item_id: {item_id}")
    is_taxable = master.is_taxable

    customizations = oi.get("customizations") or None

    if master.to_dict().get("customization_groups"):
        OrderLogic.validate_customizations(oi, master)
        customizations = OrderLogic.snapshot_customizations(customizations, master)

    master_dict = master.to_dict()
    option = None
    if oi.get("option_id"):
        option = next(
            (
                o
                for o in master_dict.get("options", [])
                if o.get("option_id") == oi["option_id"]
            ),
            None,
        )
        if option is None:
            raise ValueError(f"Unknown option_id {oi['option_id']} for item {item_id}")

    if option is not None and customizations:
        resolved_price = OrderLogic.resolve_customization_price(
            option, customizations, master
        )
    elif option is not None:
        resolved_price = Decimal(str(option.get("price", 0)))
    else:
        resolved_price = master.price

    return OrderItem.from_dict(
        {
            **oi,
            "is_taxable": is_taxable,
            "price": str(resolved_price),
            "customizations": customizations,
        }
    )


def can_update_items(order_status):
    """
    Returns True if items can be updated (added/removed) for the given order status.
    Items cannot be updated after PAYMENT_RECEIVED.
    """
    return order_status not in [
        OrderStatus.PAYMENT_RECEIVED,
        OrderStatus.CANCELED,
        OrderStatus.IN_PREPARATION,
        OrderStatus.READY_FOR_PICKUP,
        OrderStatus.READY_FOR_DELIVERY,
        OrderStatus.IN_TRANSIT,
        OrderStatus.DELIVERED,
        OrderStatus.COMPLETED,
    ]


def _revoke_pay_link_if_canceled(order, order_status):
    """
    Kill any live pay-link on this order's invoice(s), and any live derived
    order-view link token on the order itself, the instant the order becomes
    Canceled — an issued link must not remain live against a dead order,
    regardless of which route canceled it. Takes the already-loaded order
    object (not just its id) since every call site already has it in hand.
    """
    if order_status != OrderStatus.CANCELED:
        return
    invoices = (
        InvoiceDAO.get_by_secondary_key("OrderIdIndex", "order_id", order.order_id)
        or []
    )
    for invoice in invoices:
        if invoice.active_pay_link_exp is not None:
            invoice.active_pay_link_exp = None
            InvoiceDAO.save(invoice)

    if order.active_order_link_exp is not None:
        order.active_order_link_exp = None
        OrderDAO.save(order)


async def _resync_invoice_if_exists(order):
    """
    Re-derives items[]/totals on this order's invoice from its current state,
    same normalization path POST /invoices/<id>/resync uses — but only if an
    invoice already exists. No invoice yet — nothing to sync; the eventual
    "Create Invoice" generation will read current items. Mirrors
    sw-admin-console's own OrderController.edit note for the same reason.
    """
    invoices = (
        InvoiceDAO.get_by_secondary_key("OrderIdIndex", "order_id", order.order_id)
        or []
    )
    invoice = invoices[0] if invoices else None
    if not invoice:
        return
    resynced_fields = await InvoiceLogic.resync_invoice_fields(order.order_id)
    for key, value in resynced_fields.items():
        if key == "items":
            invoice.items = [InvoiceItem.from_dict(item) for item in value]
        else:
            setattr(invoice, key, value)
    invoice.updated_at = datetime.now()
    InvoiceDAO.save(invoice)


def can_cancel_order(order_status):
    """
    Returns True if the order can be canceled.
    Order cannot be canceled after it is in any 'Ready' state or beyond.
    """
    ready_states = [
        OrderStatus.READY_FOR_PICKUP,
        OrderStatus.READY_FOR_DELIVERY,
        OrderStatus.IN_TRANSIT,
        OrderStatus.DELIVERED,
        OrderStatus.COMPLETED,
    ]
    return order_status not in ready_states and order_status != OrderStatus.CANCELED


def get_next_statuses(order_status):
    """
    Returns a list of valid next statuses for the given current status.
    """
    workflow = {
        OrderStatus.DEPOSIT_RECEIVED: [
            OrderStatus.PAYMENT_RECEIVED,
            OrderStatus.IN_PREPARATION,
            OrderStatus.CANCELED,
        ],
        OrderStatus.PAYMENT_RECEIVED: [
            OrderStatus.IN_PREPARATION,
            OrderStatus.CANCELED,
        ],
        OrderStatus.IN_PREPARATION: [
            OrderStatus.READY_FOR_PICKUP,
            OrderStatus.READY_FOR_DELIVERY,
            OrderStatus.CANCELED,
        ],
        OrderStatus.READY_FOR_PICKUP: [OrderStatus.COMPLETED],
        OrderStatus.READY_FOR_DELIVERY: [OrderStatus.IN_TRANSIT],
        OrderStatus.IN_TRANSIT: [OrderStatus.DELIVERED],
        OrderStatus.DELIVERED: [],
        OrderStatus.COMPLETED: [],
        OrderStatus.CANCELED: [],
    }
    return workflow.get(order_status, [])


def parse_item(item_data):
    return Item(
        item_id=item_data["item_id"],
        name=item_data["name"],
        quantity=item_data["quantity"],
        price=item_data["price"],
        description=item_data.get("description"),
        images=item_data.get("images"),
        special_prices=item_data.get("special_prices"),
    )


def parse_address(address_data):
    return Address(
        address_id=address_data["id"],
        street_name=address_data["street_name"],
        civic_number=address_data["civic_number"],
        town=address_data["town"],
        postal_code=address_data["postal_code"],
        province=address_data["province"],
        special_note=address_data.get("special_note"),
    )


@order_management.route("/create", methods=["POST"])
async def create_order():
    data = await request.get_json()
    try:
        if not data:
            return await error_response("Invalid JSON payload", 400)
        if "client_id" not in data or not data["client_id"]:
            return await error_response("client_id is required", 400)

        delivery_method = data.get("delivery_method", "pickup")
        delivery_address = None
        if str(delivery_method).upper() == str(DeliveryMethod.DELIVERY).upper():
            required_fields = [
                "civic_number",
                "street_name",
                "town",
                "province",
                "postal_code",
                "country",
            ]
            addr = data.get("delivery_address") or {}
            missing = [f for f in required_fields if not addr.get(f)]
            if missing:
                return await error_response(
                    f"Delivery address missing required fields: {', '.join(missing)}",
                    400,
                )
        if data.get("delivery_address"):
            delivery_address = await resolve_delivery_address(
                data["delivery_address"], delivery_method
            )

        discount_ids = data.get("discount_ids", [])
        if len(discount_ids) > 1:
            return await error_response(
                "Only one discount_id is allowed per order", 422
            )
        if discount_ids:
            discount = DiscountDAO.get({"discount_id": discount_ids[0]})
            if not discount:
                return await error_response(
                    f"Discount {discount_ids[0]} not found", 404
                )
            if not discount.is_active:
                return await error_response("Discount is inactive or has expired", 422)

        order_items = data.get("orderItems", [])
        if not order_items:
            return await error_response("orderItems cannot be empty", 400)

        # Fetch item masters to resolve is_taxable — never trust the payload default.
        # Sentinel items (tip, discount) are excluded from the catalogue lookup.
        tip_taxable = current_settings().tax.tip_taxable
        is_admin_caller = g.get("api_scope") == "admin"
        catalogue_ids = [
            oi["item_id"]
            for oi in order_items
            if oi.get("item_id")
            and oi["item_id"]
            not in (OrderLogic.TIP_SENTINEL, OrderLogic.DISCOUNT_SENTINEL)
        ]
        items_master = {item.item_id: item for item in ItemDAO.batch_get(catalogue_ids)}
        built_order_items = []
        for oi in order_items:
            try:
                built_order_items.append(
                    _build_validated_order_item(
                        oi,
                        items_master,
                        tip_taxable,
                        allow_discount_sentinel=is_admin_caller,
                    )
                )
            except ValueError as ve:
                return await error_response(str(ve), 422)

        # Build order object
        order_data = {
            "client_id": data.get("client_id"),
            "status": data.get("order_status", "Draft"),
            "delivery_address": delivery_address if delivery_address else None,
            "orderItems": built_order_items,
            "delivery_date": data.get("delivery_date"),
            "delivery_note": data.get("delivery_note"),
            "delivery_method": data.get("delivery_method", "pickup"),
            "discount_ids": discount_ids,
            "created_at": datetime.now(),
            "updated_at": datetime.now(),
            "allow_partial_payment": data.get("allow_partial_payment", False),
            "source": data.get("source", "in-store"),
        }
        access_token = generate_access_token()
        order_data["access_token_hash"] = hash_access_token(access_token)
        order = Order(**order_data)
        OrderDAO.save(order)
        response_data = order.to_dict()
        response_data["access_token"] = (
            access_token  # shown once, caller must persist it
        )
        return await success_response("Order created successfully", response_data, 201)
    except Exception as e:
        logger.error("Er4ror in create_order: %s", e)
        return await error_response(f"Error creating order: {str(e)}", 500)


async def build_full_order_payload(order_id):
    order = OrderDAO.get({"order_id": order_id})
    if not order:
        return None

    client = ClientDAO.get({"client_id": order.client_id})
    summary = await OrderLogic.calculate_order_summary(order)
    invoices = InvoiceDAO.get_by_secondary_key(
        "OrderIdIndex", "order_id", order.order_id
    )
    if len(invoices) > 0:
        invoices = [invoice.to_dict() for invoice in invoices]  # One-liner conversion
    return {
        "order": order.to_dict(),
        "client": client.to_dict() if client else {},
        "items": summary["items"],
        "invoices": invoices if invoices else None,
        "summary": {
            "pre_discount_total": str(summary["pre_discount_total"]),
            "discounted_subtotal": str(summary["discounted_subtotal"]),
            "discount_total": str(summary["discount_total"]),
            "taxable_subtotal": str(summary["taxable_subtotal"]),
            "non_taxable_subtotal": str(summary["non_taxable_subtotal"]),
            "tax": str(summary["tax"]),
            "total_before_charge": str(summary["total_before_charge"]),
            "total_after_charge": str(summary["total_after_charge"]),
            "charge_type": str(summary["charge_type"]),
            "charge_amount": str(summary["charge_amount"]),
            "tip_amount": str(summary["tip_amount"]),
            "tip_tax": str(summary["tip_tax"]),
            "total_before_tip": str(summary["total_before_tip"]),
            "payment_total": str(summary["payment_total"]),
            "balance_due": str(summary["balance_due"]),
        },
        "payments": summary.get("payments", []),
    }


@order_management.route("/full/<order_id>", methods=["GET"])
async def get_full_order(order_id):
    try:
        order = OrderDAO.get({"order_id": order_id})
        if not order:
            return await error_response("Order not found", status_code=404)
        if not order_access_allowed(
            order, g.get("api_scope"), request, required_scope="read"
        ):
            return await error_response("Unauthorized", status_code=403)

        full_order = await build_full_order_payload(order_id)
        if not full_order:
            return await error_response("Order not found", status_code=404)
        return await success_response(
            "Full order retrieved successfully", full_order, 200
        )
    except Exception as e:
        logger.error("Error in get_full_order: %s", e)
        return await error_response(
            f"Error retrieving order: {str(e)}", status_code=500
        )


@order_management.route("/id/<order_id>", methods=["GET"])
async def get_order(order_id):
    try:
        order = OrderDAO.get({"order_id": order_id})
        if not order:
            return await error_response("Order not found", status_code=404)
        if not order_access_allowed(
            order, g.get("api_scope"), request, required_scope="read"
        ):
            return await error_response("Unauthorized", status_code=403)
        return await success_response("Order retrieved", order.to_dict())
    except Exception as e:
        return await error_response(
            f"Error retrieving order: {str(e)}", status_code=400
        )


@order_management.route("/<order_id>/link-token", methods=["GET"])
async def mint_order_link_token_endpoint(order_id):
    """
    GET /api/orders/<order_id>/link-token?exp=<unix_ts>&scope=<read|pay|full>

    Admin-only (enforced by check_api_key()/quart_app.py — this route is
    deliberately absent from ECOM_ALLOWED_ROUTES, so the ecom key never
    reaches this handler at all). Mints a derived order-view link token
    accepted as a second form of X-Order-Token — on the four read endpoints
    always; additionally on POST /payments/create and PUT .../tip when scope
    satisfies "pay"; additionally on PUT .../items when scope is "full" (see
    order_access_allowed's required_scope parameter,
    docs/ORDER_SELF_SERVICE_TIERS_REQUEST.md, and
    docs/ORDER_SELF_SERVICE_EDIT_DB_LAMBDA_IMPLEMENTATION_PLAN.md).
    Overwrites/supersedes any previously issued token for this order,
    regardless of its scope — only the most recently minted token is ever
    valid.

    scope defaults to "read" if omitted (backward compatible, fail-closed —
    a caller that hasn't been updated gets the narrower capability, not the
    wider one). Any value outside ORDER_LINK_SCOPE_HIERARCHY is rejected
    with 400 rather than silently downgraded.
    """
    if not config.get("ORDER_LINK_TOKEN_SECRET"):
        logger.critical("ORDER_LINK_TOKEN_SECRET is not configured")
        return await error_response("Order-view link service unavailable", 500)

    order = OrderDAO.get({"order_id": order_id})
    if not order:
        return await error_response("Order not found", status_code=404)

    exp_raw = request.args.get("exp")
    if not exp_raw or not exp_raw.isdigit():
        return await error_response("exp is required and must be a unix timestamp", 400)
    exp = int(exp_raw)
    now = int(time.time())
    max_ttl = config.get("MAX_ORDER_LINK_TTL_SECONDS")
    if exp <= now or exp > now + max_ttl:
        return await error_response(
            "exp must be in the future and within the allowed order-link TTL", 400
        )

    token_scope = request.args.get("scope", "read")
    if token_scope not in ORDER_LINK_SCOPE_HIERARCHY:
        return await error_response("scope must be one of: read, pay", 400)

    token = mint_order_link_token(order, exp, token_scope)

    order.active_order_link_exp = exp
    OrderDAO.save(order)

    return await success_response(
        "Order-view link token issued", {"order_link_token": token}
    )


@order_management.route("/update/<order_id>", methods=["PUT"])
async def update_order(order_id):
    data = await request.get_json()
    try:
        if not data:
            return await error_response("Invalid JSON payload", status=400)
        order = OrderDAO.get({"order_id": order_id})

        if not order:
            return await error_response("Order Not found", status=400)

        if not order_access_allowed(order, g.get("api_scope"), request):
            return await error_response("Unauthorized", status_code=403)

        if str(order.status).strip().lower() != "draft":
            return await error_response("only Draft order can be edited", status=400)

        order_items = data.get("orderItems", [])
        if not order_items:
            return await error_response("orderItems cannot be empty", status_code=400)

        # Build a lookup of existing snapshotted customizations keyed by (item_id, option_id)
        # so that items re-sent without customizations in the payload keep their saved selections.
        existing_customizations = {
            (oi.item_id, oi.option_id or ""): getattr(oi, "customizations", None)
            for oi in order.orderItems
        }

        # Resolve is_taxable from item master — never trust payload default.
        # Sentinel items (tip, discount) are excluded from the catalogue lookup.
        tip_taxable = current_settings().tax.tip_taxable
        # This endpoint is reachable via the admin key OR the real access_token —
        # the latter is the customer's OWN checkout-session credential, not a
        # staff credential. The discount sentinel is admin-console-only, so it
        # must be gated on actual admin-key scope here, not on "auth succeeded".
        is_admin_caller = g.get("api_scope") == "admin"
        update_catalogue_ids = [
            oi["item_id"]
            for oi in order_items
            if oi.get("item_id")
            and oi["item_id"]
            not in (OrderLogic.TIP_SENTINEL, OrderLogic.DISCOUNT_SENTINEL)
        ]
        update_items_master = {
            item.item_id: item for item in ItemDAO.batch_get(update_catalogue_ids)
        }
        updated_order_items = []
        for oi in order_items:
            try:
                # If the payload omits customizations, carry forward the saved snapshot
                # so validation doesn't fail on items that aren't being re-customized.
                if "customizations" not in oi or oi.get("customizations") is None:
                    key = (oi.get("item_id"), oi.get("option_id") or "")
                    saved = existing_customizations.get(key)
                    if saved:
                        oi = {**oi, "customizations": [c.to_dict() for c in saved]}
                updated_order_items.append(
                    _build_validated_order_item(
                        oi,
                        update_items_master,
                        tip_taxable,
                        allow_discount_sentinel=is_admin_caller,
                    )
                )
            except ValueError as ve:
                return await error_response(str(ve), 422)
        order.orderItems = updated_order_items

        if "delivery_note" in data:
            order.delivery_note = data.get("delivery_note")

        if "delivery_date" in data:
            order.delivery_date = data.get("delivery_date")

        if "delivery_method" in data:
            order.delivery_method = data.get("delivery_method")
            # Switching to pickup — clear delivery address so no delivery line is built
            if (
                str(order.delivery_method).upper()
                != str(DeliveryMethod.DELIVERY).upper()
            ):
                order.delivery_address = None

        if "delivery_address" in data and data.get("delivery_address"):
            effective_method = data.get("delivery_method", order.delivery_method)
            order.delivery_address = await resolve_delivery_address(
                data["delivery_address"], effective_method, order.delivery_address
            )

        if "discount_ids" in data:
            incoming_ids = data["discount_ids"]
            if len(incoming_ids) > 1:
                return await error_response(
                    "Only one discount_id is allowed per order", 422
                )
            if incoming_ids:
                discount_id = incoming_ids[0]
                discount = DiscountDAO.get({"discount_id": discount_id})
                if not discount:
                    return await error_response(
                        f"Discount {discount_id} not found", 404
                    )
                if not discount.is_active:
                    return await error_response(
                        "Discount is inactive or has expired", 422
                    )
            order.discount_ids = incoming_ids

        order.updated_at = datetime.now()

        OrderDAO.save(order)

        # Fire-and-forget — gated by tenant setting email.send_order_update, never fails the request.
        try:
            await send_order_update_notification(order)
        except Exception as notif_err:
            logger.error("Order update email failed (non-blocking) for %s: %s", order_id, notif_err)

        full_order = await build_full_order_payload(order_id)
        return await success_response("Order updated successfully", full_order, 200)
    except Exception as e:
        logger.error("Error updating order: %s", e)
        return await error_response(f"Error updating order: {str(e)}", status_code=500)


@order_management.route("/cancel/<order_id>", methods=["DELETE"])
async def delete_order(order_id):
    try:
        order = OrderDAO.get({"order_id": order_id})
        if not order:
            return await error_response("Order not found", status_code=404)
        if not can_cancel_order(order.status):
            return await error_response(
                "Order cannot be canceled after it is in a Ready state or beyond.",
                status_code=400,
            )
        # Soft delete the order
        order.status = OrderStatus.CANCELED
        order = OrderDAO.save(order)
        _revoke_pay_link_if_canceled(order, order.status)
        return await success_response("Order cancel", {"order_id": order_id})
    except Exception as e:
        return await error_response(f"Error deleting order: {str(e)}", status_code=400)


@order_management.route("/status/<order_id>", methods=["PATCH"])
async def update_order_status(order_id):
    data = await request.get_json()
    new_status = data.get("status")
    if new_status not in vars(OrderStatus).values():
        return await error_response("Invalid status", status_code=400)
    try:
        order = OrderDAO.get({"order_id": order_id})
        if not order:
            return await error_response("Order not found", status_code=404)

        # Check status transition validity, including balance_due gating
        balance_due = None
        if order.status == OrderStatus.DEPOSIT_RECEIVED:
            # Fetch invoice to compute balance_due if exiting DEPOSIT_RECEIVED
            invoice = InvoiceDAO.get_by_secondary_key(
                "OrderIdIndex", "order_id", order_id
            )
            if invoice:
                invoice_dict = (
                    invoice[0].to_dict()
                    if isinstance(invoice, list)
                    else invoice.to_dict()
                )
                balance_due = invoice_dict.get("balance_due", "0")

        if not OrderLogic.can_transition_status(
            order.status, new_status, balance_due=balance_due
        ):
            if order.status == OrderStatus.DEPOSIT_RECEIVED and balance_due:
                from decimal import Decimal

                if Decimal(str(balance_due)) > 0:
                    return await error_response(
                        f"Cannot advance from Deposit Received. "
                        f"Order has outstanding balance of ${balance_due}. "
                        f"Payment must be completed first.",
                        status_code=400,
                    )
            return await error_response(
                f"Cannot transition from {order.status} to {new_status}",
                status_code=400,
            )

        order.status = new_status
        OrderDAO.save(order)
        _revoke_pay_link_if_canceled(order, order.status)
        return await success_response(
            "Order status updated", {"order_id": order_id, "status": new_status}
        )
    except Exception as e:
        return await error_response(
            f"Error updating order status: {str(e)}", status_code=400
        )


@order_management.route("/items/<order_id>", methods=["GET"])
async def get_order_items(order_id):
    try:
        order = OrderDAO.get({"order_id": order_id})
        if not order:
            return await error_response("Order not found", status_code=404)
        items = []
        item_ids = []
        if not order.orderItems:
            return await error_response("No items found in this order", status_code=404)
        for oi in order.orderItems:
            item_ids.append(oi.item_id)
            item = ItemDAO.get({"item_id": oi.item_id})
            if item:
                items.append(item)
        orderItems = [item.to_dict() for item in order.orderItems]
        if items:
            return await success_response("Order items retrieved", items)
        else:
            return await error_response(
                "No items found for these item IDs", status_code=404
            )
    except Exception as e:
        logger.error("Error retrieving order items: %s", e)
        return await error_response(
            f"Error retrieving order items: {str(e)}", status_code=400
        )


@order_management.route("/address/<order_id>", methods=["GET"])
async def get_order_address(order_id):
    try:
        order = OrderDAO.get({"order_id": order_id})
        if not order:
            return await error_response("Order not found", status_code=404)
        address = order.delivery_address.to_dict() if order.delivery_address else {}
        return await success_response("Order address retrieved", address)
    except Exception as e:
        return await error_response(
            f"Error retrieving order address: {str(e)}", status_code=400
        )


@order_management.route("/next_statuses/<order_id>", methods=["GET"])
async def get_next_order_statuses(order_id):
    try:
        order = OrderDAO.get({"order_id": order_id})
        if not order:
            return await error_response("Order not found", status_code=404)
        next_statuses = get_next_statuses(order.status)
        return await success_response("Next statuses retrieved", next_statuses)
    except Exception as e:
        return await error_response(
            f"Error retrieving next statuses: {str(e)}", status_code=400
        )


@order_management.route("/can_update_items/<order_id>", methods=["GET"])
async def can_update_order_items(order_id):
    try:
        order = OrderDAO.get({"order_id": order_id})
        if not order:
            return await error_response("Order not found", status_code=404)
        can_update = can_update_items(order.status)
        return await success_response("Can update items", {"can_update": can_update})
    except Exception as e:
        return await error_response(
            f"Error checking if items can be updated: {str(e)}", status_code=400
        )


#: Fields §3a of docs/ORDER_SELF_SERVICE_EDIT_DB_LAMBDA_IMPLEMENTATION_PLAN.md
#: explicitly allowlists on this endpoint. "order_id" is included because
#: sw-admin-console's existing Order.EDIT_ORDER_ITEM call sends it in the
#: body (in addition to the URL) via its generic seedEndpointPayload() —
#: not a field this handler acts on, just tolerated so that already-shipped
#: caller isn't broken by the strict-unknown-field rejection below.
_ITEMS_ENDPOINT_ALLOWED_FIELDS = {
    "order_id",
    "orderItems",
    "delivery_method",
    "delivery_date",
    "delivery_address",
    "delivery_note",
    "discount_ids",
}


@order_management.route("/update/<order_id>/items", methods=["PUT"])
async def update_order_items(order_id):
    """
    PUT /api/orders/update/<order_id>/items

    Admin key (unchanged — this is sw-admin-console's existing
    Order.EDIT_ORDER_ITEM call site) OR X-Order-Token with a `full`-scope
    derived order-view link token (new — see
    docs/ORDER_SELF_SERVICE_EDIT_DB_LAMBDA_IMPLEMENTATION_PLAN.md §3a).
    """
    data = await request.get_json()
    try:
        if not data:
            return await error_response("Invalid JSON payload", status_code=400)

        order = OrderDAO.get({"order_id": order_id})
        if not order:
            return await error_response("Order not found", status_code=404)

        api_scope = g.get("api_scope")
        is_admin_caller = api_scope == "admin"
        if not is_admin_caller:
            auth = order_access_allowed(
                order, api_scope, request, required_scope="full"
            )
            if not auth:
                return await error_response("Unauthorized", status_code=403)

        unknown_fields = set(data.keys()) - _ITEMS_ENDPOINT_ALLOWED_FIELDS
        if unknown_fields:
            return await error_response(
                f"Unsupported field(s): {', '.join(sorted(unknown_fields))}",
                status_code=400,
            )

        # Re-checked here, atomically, at write time — not just whatever
        # status the caller saw when it loaded the edit UI. Draft already
        # implies zero completed payments in this codebase (every
        # successful payment moves status off Draft; nothing moves it back
        # except an admin-only override) — see plan §3a.
        if str(order.status).strip().lower() != "draft":
            return await error_response(
                "This order can no longer be changed online.", status_code=409
            )

        if "orderItems" in data:
            order_items = data["orderItems"]
            if not isinstance(order_items, list):
                return await error_response(
                    "orderItems must be a list", status_code=400
                )
            if len(order_items) == 0:
                return await error_response(
                    "orderItems cannot be empty", status_code=400
                )

            # Tip has exactly one entry point (PUT .../tip) — never accepted
            # here, even for the admin key.
            if any(oi.get("item_id") == OrderLogic.TIP_SENTINEL for oi in order_items):
                return await error_response(
                    "Tip cannot be set via this endpoint", status_code=400
                )
            # Discount sentinel is admin-console-only — a derived-token
            # caller (full scope included) including it is treated as a
            # probe, same posture as any other non-allowlisted field.
            if not is_admin_caller and any(
                oi.get("item_id") == OrderLogic.DISCOUNT_SENTINEL for oi in order_items
            ):
                return await error_response(
                    "Unsupported item in orderItems", status_code=400
                )

            # Fetch item masters up front to resolve is_taxable/price.
            # Sentinel items are excluded from the catalogue lookup.
            tip_taxable = current_settings().tax.tip_taxable
            all_catalogue_ids = [
                oi.get("item_id")
                for oi in order_items
                if oi.get("item_id")
                and oi["item_id"]
                not in (OrderLogic.TIP_SENTINEL, OrderLogic.DISCOUNT_SENTINEL)
            ]
            items_master = {
                item.item_id: item for item in ItemDAO.batch_get(all_catalogue_ids)
            }

            cleaned_order_items = []
            for index, item in enumerate(order_items):
                item_id = item.get("item_id")
                quantity = item.get("quantity")

                if not item_id:
                    return await error_response(
                        f"item_id is required for order item at index {index}",
                        status_code=400,
                    )
                if not quantity or int(quantity) <= 0:
                    return await error_response(
                        f"quantity must be greater than 0 for item {item_id}",
                        status_code=400,
                    )

                try:
                    cleaned_order_items.append(
                        _build_validated_order_item(
                            item,
                            items_master,
                            tip_taxable,
                            allow_discount_sentinel=is_admin_caller,
                        )
                    )
                except ValueError as ve:
                    return await error_response(str(ve), 422)

            # orderItems is a full replace, but this endpoint itself forbids
            # the caller from ever including a tip line (see the rejection
            # above) — so the caller has no way to "preserve" it by resending
            # it. Carry the existing tip line(s) forward across the replace
            # instead, so an item/delivery edit doesn't silently wipe a tip
            # set moments earlier via PUT .../tip.
            existing_tip_items = [
                oi for oi in order.orderItems if oi.item_id == OrderLogic.TIP_SENTINEL
            ]
            order.orderItems = cleaned_order_items + existing_tip_items

        if "delivery_method" in data:
            order.delivery_method = data.get("delivery_method")
            # Switching to pickup — clear delivery address so no delivery line is built
            if (
                str(order.delivery_method).upper()
                != str(DeliveryMethod.DELIVERY).upper()
            ):
                order.delivery_address = None

        if "delivery_date" in data:
            order.delivery_date = data.get("delivery_date")

        if "delivery_note" in data:
            order.delivery_note = data.get("delivery_note")

        if "delivery_address" in data and data.get("delivery_address"):
            effective_method = data.get("delivery_method", order.delivery_method)
            order.delivery_address = await resolve_delivery_address(
                data["delivery_address"], effective_method, order.delivery_address
            )

        # Promo code — present+non-empty replaces, present+empty clears,
        # absent leaves unchanged. Same validation POST /orders/create
        # already applies.
        if "discount_ids" in data:
            incoming_ids = data["discount_ids"]
            if len(incoming_ids) > 1:
                return await error_response(
                    "Only one discount_id is allowed per order", 422
                )
            if incoming_ids:
                discount_id = incoming_ids[0]
                discount = DiscountDAO.get({"discount_id": discount_id})
                if not discount:
                    return await error_response(
                        f"Discount {discount_id} not found", 404
                    )
                if not discount.is_active:
                    return await error_response(
                        "Discount is inactive or has expired", 422
                    )
            order.discount_ids = incoming_ids

        order.updated_at = datetime.now()
        OrderDAO.save(order)

        await _resync_invoice_if_exists(order)

        # Fire-and-forget — gated by tenant setting email.send_order_update, never fails the request.
        try:
            await send_order_update_notification(order)
        except Exception as notif_err:
            logger.error("Order update email failed (non-blocking) for %s: %s", order_id, notif_err)

        summary = await OrderLogic.calculate_order_summary(order)
        return await success_response(
            "Order updated successfully",
            {
                "order_id": order_id,
                "order_total": str(summary["total_after_charge"]),
                "balance_due": str(summary["balance_due"]),
                "orderItems": [oi.to_dict() for oi in order.orderItems],
                "discount_ids": order.discount_ids,
                "delivery_method": order.delivery_method,
                "delivery_date": order.delivery_date,
                # Full summary block, not just the flat fields above — a consumer
                # migrating an existing "apply promo" flow to this endpoint needs
                # discount_total (and friends) the same way it already reads them
                # off the general PUT /update/<order_id> response today.
                "summary": {
                    "pre_discount_total": str(summary["pre_discount_total"]),
                    "discounted_subtotal": str(summary["discounted_subtotal"]),
                    "discount_total": str(summary["discount_total"]),
                    "tax": str(summary["tax"]),
                    "total_before_charge": str(summary["total_before_charge"]),
                    "total_after_charge": str(summary["total_after_charge"]),
                    "balance_due": str(summary["balance_due"]),
                },
            },
            200,
        )
    except ValueError as e:
        return await error_response(
            f"Invalid order item value: {str(e)}", status_code=422
        )
    except Exception as e:
        logger.error("Error updating order items: %s", e)
        return await error_response(
            f"Error updating order items: {str(e)}", status_code=500
        )


@order_management.route("/update/<order_id>/tip", methods=["PUT"])
async def update_order_tip(order_id):
    """
    PUT /api/orders/update/<order_id>/tip

    Admin key OR X-Order-Token with `pay`-scope (or better — `full` also
    satisfies via the hierarchy). Deliberately narrow payload — no
    `orderItems` array at all — so a `pay`-scope caller can never smuggle a
    real item change in under cover of a tip update. See
    docs/ORDER_SELF_SERVICE_EDIT_DB_LAMBDA_IMPLEMENTATION_PLAN.md §3b.
    """
    data = await request.get_json()
    try:
        if not data:
            return await error_response("Invalid JSON payload", status_code=400)

        order = OrderDAO.get({"order_id": order_id})
        if not order:
            return await error_response("Order not found", status_code=404)

        api_scope = g.get("api_scope")
        if api_scope != "admin":
            auth = order_access_allowed(order, api_scope, request, required_scope="pay")
            if not auth:
                return await error_response("Unauthorized", status_code=403)

        # "order_id" tolerated, not required — same reasoning as
        # _ITEMS_ENDPOINT_ALLOWED_FIELDS: BFF callers built on the
        # seedEndpointPayload()-style pattern merge every URL-templated
        # param into the body too, not just the URL.
        unknown_fields = set(data.keys()) - {"tip_amount", "order_id"}
        if unknown_fields:
            return await error_response(
                f"Unsupported field(s): {', '.join(sorted(unknown_fields))}",
                status_code=400,
            )

        tip_amount_raw = data.get("tip_amount")
        if tip_amount_raw is None:
            return await error_response("tip_amount is required", status_code=400)
        # safe_decimal() silently coerces unparseable input to 0.00 rather than
        # raising — not what we want here (a malformed value must 400, not
        # silently become a $0 tip) — so reject non-numeric types explicitly
        # before converting. bool is a subclass of int in Python; exclude it.
        if isinstance(tip_amount_raw, bool) or not isinstance(
            tip_amount_raw, (int, float)
        ):
            return await error_response("tip_amount must be a number", status_code=400)
        tip_amount = safe_decimal(tip_amount_raw)
        if tip_amount < 0:
            return await error_response(
                "tip_amount must be a non-negative number", status_code=400
            )

        if str(order.status).strip().lower() != "draft":
            return await error_response(
                "This order can no longer be changed online.", status_code=409
            )

        order = OrderLogic.set_tip(order, tip_amount)
        order.updated_at = datetime.now()
        OrderDAO.save(order)

        await _resync_invoice_if_exists(order)

        # Fire-and-forget — gated by tenant setting email.send_order_update, never fails the request.
        try:
            await send_order_update_notification(order)
        except Exception as notif_err:
            logger.error("Order update email failed (non-blocking) for %s: %s", order_id, notif_err)

        summary = await OrderLogic.calculate_order_summary(order)
        return await success_response(
            "Tip updated",
            {
                "order_id": order_id,
                "order_total": str(summary["total_after_charge"]),
                "balance_due": str(summary["balance_due"]),
                "tip_amount": str(tip_amount),
            },
            200,
        )
    except Exception as e:
        logger.error("Error updating order tip: %s", e)
        return await error_response(
            f"Error updating order tip: {str(e)}", status_code=500
        )


@order_management.route("/update/<order_id>/address", methods=["PUT"])
async def update_order_address(order_id):
    data = await request.get_json()
    try:
        order = OrderDAO.get({"order_id": order_id})
        if not order:
            return await error_response("Order not found", status_code=404)
        if not data.get("delivery_address"):
            return await error_response("Delivery address is required", status_code=400)
        if not can_update_items(order.status):
            return await error_response(
                "Cannot update address after payment is received. Please call, to update order",
                status_code=400,
            )
        delivery_address = parse_address(data["delivery_address"])
        order.delivery_address = delivery_address
        OrderDAO.save(order)
        return await success_response("Order address updated", order.to_dict())
    except Exception as e:
        return await error_response(
            f"Error updating order address: {str(e)}", status_code=400
        )


@order_management.route("/can_cancel/<order_id>", methods=["GET"])
async def can_cancel_order_route(order_id):
    try:
        order = OrderDAO.get({"order_id": order_id})
        if not order:
            return await error_response("Order not found", status_code=404)
        can_cancel = can_cancel_order(order.status)
        return await success_response("Can cancel order", {"can_cancel": can_cancel})
    except Exception as e:
        return await error_response(
            f"Error checking if order can be canceled: {str(e)}", status_code=400
        )


def _apply_order_filters(
    orders,
    from_date,
    to_date,
    source,
    delivery_date_from=None,
    delivery_date_to=None,
):
    """Filter an order list by ?from/?to (created_at), ?source, and
    ?delivery_date_from/?delivery_date_to (delivery_date), all YYYY-MM-DD."""
    filtered = []
    for order in orders:
        if from_date and (
            order.created_at is None or order.created_at.date().isoformat() < from_date
        ):
            continue
        if to_date and (
            order.created_at is None or order.created_at.date().isoformat() > to_date
        ):
            continue
        if source and getattr(order, "source", "in-store") != source:
            continue
        if delivery_date_from and (
            order.delivery_date is None or order.delivery_date < delivery_date_from
        ):
            continue
        if delivery_date_to and (
            order.delivery_date is None or order.delivery_date > delivery_date_to
        ):
            continue
        filtered.append(order)
    return filtered


def _sort_orders(orders, sort_param, order_param):
    """Sort an order list. Only sort=delivery_date is currently supported;
    unrecognized values are a no-op. Orders with no delivery_date sort last
    regardless of order direction."""
    if sort_param != "delivery_date":
        return orders
    desc = (order_param or "").strip().lower() == "desc"
    with_date = [o for o in orders if o.delivery_date]
    without_date = [o for o in orders if not o.delivery_date]
    with_date.sort(key=lambda o: o.delivery_date, reverse=desc)
    return with_date + without_date


def _enrich_orders_with_client_name(orders):
    """Batch-fetch clients for a list of orders and inject client_name into each dict."""
    client_ids = list({o.client_id for o in orders if getattr(o, "client_id", None)})
    client_map = {}
    if client_ids:
        clients = ClientDAO.batch_get([{"client_id": cid} for cid in client_ids])
        for c in clients:
            client_map[c.client_id] = (
                f"{c.first_name or ''} {c.last_name or ''}".strip()
            )

    result = []
    for order in orders:
        d = order.to_dict()
        d["client_name"] = client_map.get(order.client_id, "")
        result.append(d)
    return result


@order_management.route("/list", methods=["GET"])
async def get_all_orders():
    import base64 as _b64
    import json as _json

    try:
        limit, cursor = parse_pagination_params(request.args)
        from_date = request.args.get("from")
        to_date = request.args.get("to")
        source = request.args.get("source")
        q = (request.args.get("q") or "").strip().lower()
        status_filter = (request.args.get("status") or "").strip()
        delivery_date_from = request.args.get("delivery_date_from")
        delivery_date_to = request.args.get("delivery_date_to")
        sort_param = (request.args.get("sort") or "").strip()
        order_param = request.args.get("order")
        delivery_method = (request.args.get("delivery_method") or "").strip()

        needs_filter = any(
            [
                from_date,
                to_date,
                source,
                q,
                status_filter,
                delivery_date_from,
                delivery_date_to,
                sort_param,
                delivery_method,
            ]
        )
        if not needs_filter:
            orders, next_cursor = OrderDAO.list_page(limit=limit, cursor=cursor)
            return await success_response(
                "Orders retrieved",
                _enrich_orders_with_client_name(orders),
                pagination=build_pagination(limit, cursor, next_cursor),
            )

        all_orders = OrderDAO.scan()
        filtered = _apply_order_filters(
            all_orders,
            from_date,
            to_date,
            source,
            delivery_date_from=delivery_date_from,
            delivery_date_to=delivery_date_to,
        )
        if status_filter:
            filtered = [
                o for o in filtered if (getattr(o, "status", "") or "") == status_filter
            ]
        if delivery_method:
            dm_lower = delivery_method.lower()
            if dm_lower == "pickup":
                filtered = [
                    o
                    for o in filtered
                    if (getattr(o, "delivery_method", "") or "")
                    .lower()
                    .startswith("pickup")
                ]
            elif dm_lower == "delivery":
                filtered = [
                    o
                    for o in filtered
                    if (getattr(o, "delivery_method", "") or "").lower() == "delivery"
                ]
        if q:
            # Build client name map so we can search by client name
            client_ids = list(
                {o.client_id for o in filtered if getattr(o, "client_id", None)}
            )
            client_map = {}
            if client_ids:
                clients = ClientDAO.batch_get(
                    [{"client_id": cid} for cid in client_ids]
                )
                for c in clients:
                    client_map[c.client_id] = (
                        f"{c.first_name or ''} {c.last_name or ''}".strip().lower()
                    )
            filtered = [
                o
                for o in filtered
                if q in (getattr(o, "order_id", "") or "").lower()
                or q in (getattr(o, "order_number", "") or "").lower()
                or q in client_map.get(getattr(o, "client_id", None) or "", "")
            ]

        filtered = _sort_orders(filtered, sort_param, order_param)

        start = 0
        if cursor:
            try:
                start = int(
                    _json.loads(_b64.b64decode(cursor).decode()).get("offset", 0)
                )
            except Exception:
                start = 0

        page = filtered[start : start + limit]
        next_cursor = None
        if start + limit < len(filtered):
            next_cursor = _b64.b64encode(
                _json.dumps({"offset": start + limit}).encode()
            ).decode()

        return await success_response(
            "Orders retrieved",
            _enrich_orders_with_client_name(page),
            pagination=build_pagination(limit, cursor, next_cursor),
        )
    except Exception as e:
        logger.error("Error retrieving orders: %s", e)
        return await error_response(
            f"Error retrieving orders: {str(e)}", status_code=400
        )


@order_management.route("/list/client/<client_id>", methods=["GET"])
async def get_orders_by_client(client_id):
    try:
        import base64 as _b64
        import json as _json

        limit, cursor = parse_pagination_params(request.args)
        from_date = request.args.get("from")
        to_date = request.args.get("to")
        source = request.args.get("source")

        if not any([from_date, to_date, source]):
            orders, next_cursor = OrderDAO.list_page_by_gsi(
                "ClientIdIndex", "client_id", client_id, limit=limit, cursor=cursor
            )
            return await success_response(
                "Orders retrieved",
                [order.to_dict() for order in orders],
                pagination=build_pagination(limit, cursor, next_cursor),
            )

        # Filtered path
        all_orders = OrderDAO.get_by_secondary_key(
            "ClientIdIndex", "client_id", client_id
        )
        filtered = _apply_order_filters(all_orders, from_date, to_date, source)

        start = 0
        if cursor:
            try:
                start = int(
                    _json.loads(_b64.b64decode(cursor).decode()).get("offset", 0)
                )
            except Exception:
                start = 0

        page = filtered[start : start + limit]
        next_cursor = None
        if start + limit < len(filtered):
            next_cursor = _b64.b64encode(
                _json.dumps({"offset": start + limit}).encode()
            ).decode()

        return await success_response(
            "Orders retrieved",
            [order.to_dict() for order in page],
            pagination=build_pagination(limit, cursor, next_cursor),
        )
    except Exception as e:
        logger.error("Error retrieving orders for client: %s", e)
        return await error_response(
            f"Error retrieving orders for client: {str(e)}", status_code=400
        )


# GET /api/orders/list/active (list only active orders, if you have such a status)
# GET /api/orders/list/recent (list recent orders)
# GET /api/orders/list/pending (list pending orders)
# GET /api/orders/list/delivered (list delivered orders)
# GET /api/orders/list/canceled (list canceled orders)
@order_management.route("/list/<status>", methods=["GET"])
async def get_orders_by_status(status):
    try:
        import base64 as _b64
        import json as _json

        if status not in vars(OrderStatus).values():
            return await error_response("Invalid status", status_code=400)
        limit, cursor = parse_pagination_params(request.args)
        from_date = request.args.get("from")
        to_date = request.args.get("to")
        source = request.args.get("source")

        if not any([from_date, to_date, source]):
            orders, next_cursor = OrderDAO.list_page_by_gsi(
                "StatusIndex", "status", status, limit=limit, cursor=cursor
            )
            return await success_response(
                "Orders retrieved",
                [order.to_dict() for order in orders],
                pagination=build_pagination(limit, cursor, next_cursor),
            )

        # Filtered path
        all_orders = OrderDAO.get_by_secondary_key("StatusIndex", "status", status)
        filtered = _apply_order_filters(all_orders, from_date, to_date, source)

        start = 0
        if cursor:
            try:
                start = int(
                    _json.loads(_b64.b64decode(cursor).decode()).get("offset", 0)
                )
            except Exception:
                start = 0

        page = filtered[start : start + limit]
        next_cursor = None
        if start + limit < len(filtered):
            next_cursor = _b64.b64encode(
                _json.dumps({"offset": start + limit}).encode()
            ).decode()

        return await success_response(
            "Orders retrieved",
            [order.to_dict() for order in page],
            pagination=build_pagination(limit, cursor, next_cursor),
        )
    except Exception as e:
        return await error_response(
            f"Error retrieving orders by status: {str(e)}", status_code=400
        )


@order_management.route("/list/items/<item_id>", methods=["GET"])
async def get_orders_by_item(item_id):
    try:
        limit, cursor = parse_pagination_params(request.args)
        orders, next_cursor = OrderDAO.list_page(
            limit=limit,
            cursor=cursor,
            filter_attr="items.item_id",
            filter_value=item_id,
        )
        return await success_response(
            "Orders retrieved",
            [order.to_dict() for order in orders],
            pagination=build_pagination(limit, cursor, next_cursor),
        )
    except Exception as e:
        return await error_response(
            f"Error retrieving orders by item: {str(e)}", status_code=400
        )


@order_management.route("count/<client_id>/<status>", methods=["GET"])
async def count_orders_by_client_and_status(client_id, status):
    try:
        if not client_id:
            return await error_response("Client ID is required", status_code=400)
        if not status:
            return await error_response("Status is required", status_code=400)
        if status not in vars(OrderStatus).values():
            return await error_response("Invalid status", status_code=400)
        list = await get_orders_by_client(client_id)
        if not list:
            return await error_response(
                "No orders found for this client", status_code=404
            )
        count = sum(1 for order in list if order.status == status)
        return await success_response("Order count retrieved", {"count": count})
    except Exception as e:
        return await error_response(f"Error counting orders: {str(e)}", status_code=400)


@order_management.route("/overview", methods=["GET"])
async def get_orders_overview():
    try:
        orders = OrderDAO.scan()
        if not orders:
            return await error_response("No orders found", status_code=404)
        overview = {
            "total_orders": len(orders),
            "total_items": sum(len(order.items) for order in orders),
            "total_value": sum(
                sum(item.price * item.quantity for item in order.items)
                for order in orders
            ),
            "status_counts": {status: 0 for status in vars(OrderStatus).values()},
        }
        for order in orders:
            overview["status_counts"][order.status] += 1
        return await success_response("Orders overview retrieved", overview)
    except Exception as e:
        return await error_response(
            f"Error retrieving orders overview: {str(e)}", status_code=400
        )


# --- Admin order overrides ---


def _parse_item(item_data):
    return Item(
        item_id=item_data["item_id"],
        name=item_data["name"],
        quantity=item_data["quantity"],
        price=item_data["price"],
        description=item_data.get("description"),
        images=item_data.get("images"),
        special_prices=item_data.get("special_prices"),
    )


def _parse_address(address_data):
    return Address(
        address_id=address_data["id"],
        street_name=address_data["street_name"],
        civic_number=address_data["civic_number"],
        town=address_data["town"],
        postal_code=address_data["postal_code"],
        province=address_data["province"],
        special_note=address_data.get("special_note"),
    )


@order_management.route("/<order_id>/override-status", methods=["PATCH"])
async def override_order_status(order_id):
    data = await request.get_json()
    try:
        order = OrderDAO.get({"order_id": order_id})
        if not order:
            return await error_response("Order not found", 404)
        if not data.get("override_status"):
            return await error_response("override_status is required", 400)
        order.status = data["override_status"]
        OrderDAO.save(order)
        _revoke_pay_link_if_canceled(order, order.status)
        return await success_response(
            "Order status overridden", {"order_id": order_id, "status": order.status}
        )
    except Exception as e:
        return await error_response(f"Error overriding order status: {str(e)}", 400)


@order_management.route("/<order_id>/override-items", methods=["PUT"])
async def override_order_items(order_id):
    data = await request.get_json()
    try:
        order = OrderDAO.get({"order_id": order_id})
        if not order:
            return await error_response("Order not found", 404)
        if not data.get("items"):
            return await error_response("items are required", 400)
        if not can_update_items(order.status):
            return await error_response(
                "Cannot override items after payment is received", 400
            )
        order.items = [_parse_item(item) for item in data["items"]]
        OrderDAO.save(order)
        return await success_response("Order items overridden", order.to_dict())
    except Exception as e:
        return await error_response(f"Error overriding order items: {str(e)}", 400)


@order_management.route("/<order_id>/override-address", methods=["PUT"])
async def override_order_address(order_id):
    data = await request.get_json()
    try:
        order = OrderDAO.get({"order_id": order_id})
        if not order:
            return await error_response("Order not found", 404)
        if not data.get("delivery_address"):
            return await error_response("delivery_address is required", 400)
        if not can_update_items(order.status):
            return await error_response(
                "Cannot override address after payment is received", 400
            )
        order.delivery_address = _parse_address(data["delivery_address"])
        OrderDAO.save(order)
        return await success_response("Order address overridden", order.to_dict())
    except Exception as e:
        return await error_response(f"Error overriding order address: {str(e)}", 400)


@order_management.route("/<order_id>/partial-payment", methods=["PATCH"])
async def toggle_partial_payment(order_id):
    """
    PATCH /api/orders/<order_id>/partial-payment
    Toggle allow_partial_payment flag on an order.
    Only settable while order is in Draft or Payment Received status.
    """
    data = await request.get_json()
    try:
        order = OrderDAO.get({"order_id": order_id})
        if not order:
            return await error_response("Order not found", 404)

        if "allow_partial_payment" not in data:
            return await error_response("allow_partial_payment flag is required", 400)

        allow_partial = normalize_bool(data.get("allow_partial_payment"), default=False)

        if order.status not in [OrderStatus.DRAFT, OrderStatus.PAYMENT_RECEIVED]:
            return await error_response(
                f"Cannot modify partial payment flag in {order.status} status. "
                "Only settable while Draft or Payment Received.",
                400,
            )

        order.allow_partial_payment = allow_partial
        order.updated_at = datetime.now()
        OrderDAO.save(order)

        return await success_response(
            f"Partial payment flag set to {allow_partial}", order.to_dict()
        )
    except Exception as e:
        logger.error(f"Error in toggle_partial_payment: {e}")
        return await error_response(
            f"Error updating partial payment flag: {str(e)}", 500
        )
