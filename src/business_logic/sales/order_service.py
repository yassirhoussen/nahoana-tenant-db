"""
Order rules that are more than one record (docs/new/ORDER_PREORDER_HANDLERS.md): building order lines from the catalogue,
creating and editing an order, status changes, cancelling, the links that must die with a cancelled order, and the
answers the order routes share. Handlers authenticate and parse; nothing here knows `request` or `g`.
"""
import logging
import time
from datetime import datetime
from decimal import Decimal

from src.business_logic.sales.invoice_logic import InvoiceLogic
from src.business_logic.sales.order_logic import OrderLogic
from src.config.config import config
from src.config.tenant_settings import current_settings
from src.dao.customer.client_dao import ClientDAO
from src.dao.catalog.discount_dao import DiscountDAO
from src.dao.catalog.market_dao import MarketDAO
from src.dao.sales.invoice_dao import InvoiceDAO
from src.dao.catalog.item_dao import ItemDAO
from src.dao.sales.order_dao import OrderDAO
from src.exceptions import NhBaseException, Forbidden, NotFound, RuleViolation, ValidationFailed
from src.models.constants import ErrorCode, DeliveryMethod, OrderStatus, UserRole
from src.models.sales.order import Order, OrderItem
from src.core.security.access_control import (ORDER_LINK_SCOPE_HIERARCHY, generate_access_token, hash_access_token,
                                      mint_order_link_token)
from src.services import audit, metrics
from src.services.audit import AuditType
from src.business_logic.constants import SELF_SERVICE_SCOPE_CEILING
from src.services.geocoding import resolve_delivery_address
from src.utils.money import format_money
from src.utils.tenant_context import get_current_tenant
from src.core.base_logic import BaseLogic
from src.business_logic.catalog.customization_library import CustomizationLibrary
from src.business_logic.customer.notification_logic import NotificationLogic
from src.business_logic.inventory.inventory_logic import InventoryLogic
from src.business_logic.sales.payment_schedule import PaymentSchedule
from src.business_logic.tenant.features import Features
from src.business_logic.constants import ADDRESS_REQUIRED, AUDIT_FIELDS, AUDIT_MASKED, SUMMARY_FIELDS, ORDER_STATUSES

SENTINELS = (OrderLogic.TIP_SENTINEL, OrderLogic.DISCOUNT_SENTINEL)

logger = logging.getLogger(__name__)


# ----- what a status allows -----------------------------------------------------------------------------------


class OrderService(BaseLogic):
    """Order rules that are more than one record (docs/new/ORDER_PREORDER_HANDLERS.md)."""

    @classmethod
    def can_update_items(cls, order_status):
        """Items (and the address) can't change once payment is in, the order is cancelled or it is being made / delivered."""
        return order_status not in (OrderStatus.PAYMENT_RECEIVED, OrderStatus.CANCELED, OrderStatus.IN_PREPARATION,
                                    OrderStatus.READY_FOR_PICKUP, OrderStatus.READY_FOR_DELIVERY, OrderStatus.IN_TRANSIT,
                                    OrderStatus.DELIVERED, OrderStatus.COMPLETED)

    @classmethod
    def can_cancel_order(cls, order_status):
        """Not once the order is Ready or beyond, nor twice."""
        return order_status not in (OrderStatus.READY_FOR_PICKUP, OrderStatus.READY_FOR_DELIVERY, OrderStatus.IN_TRANSIT,
                                    OrderStatus.DELIVERED, OrderStatus.COMPLETED, OrderStatus.CANCELED)

    @classmethod
    def next_statuses(cls, order_status):
        flow = {
            OrderStatus.DEPOSIT_RECEIVED: [OrderStatus.PAYMENT_RECEIVED, OrderStatus.IN_PREPARATION, OrderStatus.CANCELED],
            OrderStatus.PAYMENT_RECEIVED: [OrderStatus.IN_PREPARATION, OrderStatus.CANCELED],
            OrderStatus.IN_PREPARATION: [OrderStatus.READY_FOR_PICKUP, OrderStatus.READY_FOR_DELIVERY, OrderStatus.CANCELED],
            OrderStatus.READY_FOR_PICKUP: [OrderStatus.COMPLETED],
            OrderStatus.READY_FOR_DELIVERY: [OrderStatus.IN_TRANSIT],
            OrderStatus.IN_TRANSIT: [OrderStatus.DELIVERED],
        }
        return flow.get(order_status, [])

    @classmethod
    def is_draft(cls, order):
        return str(order.status).strip().lower() == "draft"

    # ----- building lines -----------------------------------------------------------------------------------------

    @classmethod
    def build_item(cls, oi, masters, tip_taxable, allow_discount_sentinel=False):
        """
        One OrderItem from a payload line. The price of a catalogue item is ALWAYS derived from the item master (option
        price plus customization modifiers), never taken from the payload; customizations are validated and snapshotted.
        The tip line takes the tenant's tip taxability; the discount line is admin-only and keeps its caller-supplied
        (typically negative) price. Raises ValueError (callers answer 422).
        """
        item_id = oi.get("item_id")
        if item_id == OrderLogic.TIP_SENTINEL:
            return OrderItem.from_dict({**oi, "is_taxable": tip_taxable})
        if item_id == OrderLogic.DISCOUNT_SENTINEL:
            if not allow_discount_sentinel:
                raise ValueError("This item is not permitted via this endpoint")
            return OrderItem.from_dict({**oi, "is_taxable": False})
        master = masters.get(item_id)
        if master is None:
            raise ValueError(f"Unknown item_id: {item_id}")
        master_dict = master.to_dict()
        customizations = oi.get("customizations") or None
        if CustomizationLibrary.has_groups(master):
            OrderLogic.validate_customizations(oi, master)
            customizations = OrderLogic.snapshot_customizations(customizations, master)
        option = None
        if oi.get("option_id"):
            option = next((o for o in master_dict.get("options", []) if o.get("option_id") == oi["option_id"]), None)
            if option is None:
                raise ValueError(f"Unknown option_id {oi['option_id']} for item {item_id}")
        if option is not None and customizations:
            price = OrderLogic.resolve_customization_price(option, customizations, master)
        elif option is not None:
            price = Decimal(str(option.get("price", 0)))
        else:
            price = master.price
        return OrderItem.from_dict({**oi, "is_taxable": master.is_taxable, "price": str(price), "customizations": customizations})

    @classmethod
    def _require_feature(cls, name):
        """A write that turns a tenant feature on for an order is refused while the feature is off for the tenant
        (403 FEATURE_DISABLED), whoever calls. Sending the off value (an empty list, false) stays harmless."""
        if not Features.feature_enabled(name):
            raise Forbidden(f"The {name.replace('_', ' ')} feature is not enabled for this workspace", error_code=ErrorCode.FEATURE_DISABLED)

    @classmethod
    def build_items(cls, raw_items, *, allow_discount_sentinel=False, carry=None, existing=None):
        """
        OrderItems from payload lines. Every line needs an item_id and a positive quantity (400); a line that doesn't fit
        the catalogue is a 422. `carry` is the order's current lines: a re-sent line without customizations keeps the
        snapshot it already had. An item marked `is_available: false` can't be added (422 ITEM_UNAVAILABLE), but a line the order
        already holds (in `carry` or `existing`) stays.
        """
        saved = {(oi.item_id, oi.option_id or ""): getattr(oi, "customizations", None) for oi in carry or []}
        for index, line in enumerate(raw_items):
            if not isinstance(line, dict) or not line.get("item_id"):
                raise ValidationFailed(f"item_id is required for order item at index {index}")
            try:
                if int(line.get("quantity") or 0) <= 0:
                    raise ValueError
            except (TypeError, ValueError):
                raise ValidationFailed(f"quantity must be greater than 0 for item {line['item_id']}") from None
        ids = [oi["item_id"] for oi in raw_items if oi["item_id"] not in SENTINELS]
        masters = {item.item_id: item for item in ItemDAO.batch_get(ids)}
        tip_taxable = current_settings().tax.tip_taxable
        held = {(oi.item_id, oi.option_id or "") for oi in [*(carry or []), *(existing or [])]}
        for oi in raw_items:
            master = masters.get(oi["item_id"])
            if master is not None and not master.is_available and (oi["item_id"], oi.get("option_id") or "") not in held:
                raise RuleViolation(f"{master.name} is not available right now", error_code=ErrorCode.ITEM_UNAVAILABLE)
        built = []
        for oi in raw_items:
            if oi.get("customizations") and not saved.get((oi.get("item_id"), oi.get("option_id") or "")):
                cls._require_feature("customization")      # new selections only: a line that already carried some is an edit
            if saved and not oi.get("customizations"):
                kept = saved.get((oi.get("item_id"), oi.get("option_id") or ""))
                if kept:
                    oi = {**oi, "customizations": [c.to_dict() for c in kept]}
            try:
                built.append(cls.build_item(oi, masters, tip_taxable, allow_discount_sentinel))
            except ValueError as e:
                raise RuleViolation(str(e)) from None
        return built

    @classmethod
    def check_discounts(cls, discount_ids):
        """At most one, and it must exist and be active right now."""
        if len(discount_ids) > 1:
            raise RuleViolation("Only one discount_id is allowed per order")
        if discount_ids:
            discount = DiscountDAO.get({"discount_id": discount_ids[0]})
            if not discount:
                raise NotFound(f"Discount {discount_ids[0]} not found")
            if not discount.is_active:
                raise RuleViolation("Discount is inactive or has expired")

    @classmethod
    async def delivery_address(cls, address, method, existing=None):
        """The Address to store: a delivery needs all of ADDRESS_REQUIRED (400); coordinates are resolved per the geocoding rules."""
        if str(method).upper() == str(DeliveryMethod.DELIVERY).upper():
            missing = [f for f in ADDRESS_REQUIRED if not (address or {}).get(f)]
            if missing:
                raise ValidationFailed(f"Delivery address missing required fields: {', '.join(missing)}")
        if not address:
            return None
        return await cls.check_delivery_area(await resolve_delivery_address(address, method, existing), method)

    @classmethod
    async def check_delivery_area(cls, address, method):
        """
        A delivery to an address farther than the tenant's `max_distance_km` is refused (422 OUTSIDE_DELIVERY_AREA) instead of being
        priced with no delivery line. Only decided when the address has coordinates: when geocoding failed the order is accepted and the
        delivery charge falls back to the default price (the documented geocoding rule). Pickup is never checked.
        """
        if address is None or str(method).upper() != str(DeliveryMethod.DELIVERY).upper():
            return address
        as_dict = address.to_dict() if hasattr(address, "to_dict") else dict(address)
        if as_dict.get("latitude") and as_dict.get("longitude") and not await OrderLogic.is_delivery_address_in_area(as_dict):
            raise RuleViolation("Delivery address is outside the delivery area", error_code=ErrorCode.OUTSIDE_DELIVERY_AREA)
        return address

    # ----- the audit event of an order write ---------------------------------------------------------------------------

    @classmethod
    def audit_snapshot(cls, order) -> dict:
        """What an order's audit event compares: status, delivery details, discount, partial-payment flag and the lines."""
        address = order.delivery_address.to_dict() if getattr(order.delivery_address, "to_dict", None) else order.delivery_address
        return {
            "status": order.status, "delivery_method": order.delivery_method, "delivery_date": order.delivery_date,
            "delivery_note": order.delivery_note, "delivery_address": str(address) if address else None,
            "discount_ids": ",".join(order.discount_ids or []) or None, "allow_partial_payment": bool(order.allow_partial_payment), "prep_status": order.prep_status,
            "items": "; ".join(f"{i.item_id}/{i.option_id or '-'} x{i.quantity} @{i.price}" for i in order.orderItems or []) or None,
        }

    @classmethod
    def save_audited(cls, order, event_type, before):
        """Save the order together with its audit event (what changed since `before`, an audit_snapshot) in one transaction."""
        after = cls.audit_snapshot(order)
        changes = []
        for name in AUDIT_FIELDS:
            if before.get(name) != after.get(name):
                old, new = before.get(name), after.get(name)
                if name in AUDIT_MASKED:
                    old, new = (None if old is None else "[hidden]"), (None if new is None else "[hidden]")
                changes.append(audit.change(name, old, new))
        event = audit.build(event_type, target_type="order", target_id=order.order_id, changes=changes)
        saved = OrderDAO.save_with(order, audit.op(event))
        InventoryLogic.sync_order(order)        # stock follows the order (no-op unless the tenant has inventory on); never fails the write
        return saved

    # ----- create and edit -------------------------------------------------------------------------------------------

    @classmethod
    def check_market(cls, market_id):
        """`market_id` when the tenant has such a market, None for none; `NotFound` (404) for an unknown one."""
        if not market_id:
            return None
        if MarketDAO.get({"market_id": market_id}) is None:
            raise NotFound(f"Market not found: {market_id}")
        return market_id

    @classmethod
    async def create(cls, data, *, is_admin):
        """A new order for a client; returns (order, the order's access token: shown once, only its hash is stored)."""
        if ClientDAO.get({"client_id": data["client_id"]}) is None:
            raise NotFound(f"Client not found: {data['client_id']}")
        method = data.get("delivery_method") or "pickup"
        market_id = cls.check_market(data.get("market_id"))
        address = await cls.delivery_address(data.get("delivery_address"), method)
        discount_ids = data.get("discount_ids") or []
        cls.check_discounts(discount_ids)
        if data.get("allow_partial_payment"):
            cls._require_feature("partial_payment")
        items = cls.build_items(data["orderItems"], allow_discount_sentinel=is_admin)
        token = generate_access_token()
        order = Order(
            client_id=data["client_id"],
            status=(data.get("order_status") if is_admin else None) or OrderStatus.DRAFT,   # only staff may open an order past Draft
            delivery_address=address,
            orderItems=items, delivery_date=data.get("delivery_date"), delivery_note=data.get("delivery_note"),
            delivery_method=method, discount_ids=discount_ids, allow_partial_payment=bool(data.get("allow_partial_payment")),
            source=data.get("source") or "in-store", access_token_hash=hash_access_token(token), market_id=market_id)
        if order.allow_partial_payment:
            await cls.check_partial_allowed(order)
        InventoryLogic.reserve(order)             # only for a tenant that blocks on insufficient stock: atomic, before the save
        try:
            cls.save_audited(order, AuditType.RECORD_CREATED, {})
        except Exception:
            InventoryLogic.release(order.order_id)
            raise
        metrics.emit("OrdersCreated")
        return order, token

    @classmethod
    async def _apply_delivery(cls, order, data):
        """The delivery fields a general edit and an items edit share."""
        if "delivery_method" in data:
            order.delivery_method = data["delivery_method"]
            if str(order.delivery_method).upper() != str(DeliveryMethod.DELIVERY).upper():
                order.delivery_address = None            # a pickup has no delivery line
        if "delivery_date" in data:
            order.delivery_date = data["delivery_date"]
        if "delivery_note" in data:
            order.delivery_note = data["delivery_note"]
        if data.get("delivery_address"):
            method = data.get("delivery_method") or order.delivery_method
            order.delivery_address = await cls.check_delivery_area(
                await resolve_delivery_address(data["delivery_address"], method, order.delivery_address), method)
        if "market_id" in data:                          # present + id sets it, present + null clears it, absent leaves it
            order.market_id = cls.check_market(data["market_id"])
        if "discount_ids" in data:                       # present + non-empty replaces, present + empty clears, absent leaves
            cls.check_discounts(data["discount_ids"])
            order.discount_ids = data["discount_ids"]

    @classmethod
    async def update_order(cls, order, data, *, is_admin):
        """PUT /update: a Draft order's items (full replace) and delivery details."""
        if not cls.is_draft(order):
            raise ValidationFailed("only Draft order can be edited")
        if not data.get("orderItems"):
            raise ValidationFailed("orderItems cannot be empty")
        before = cls.audit_snapshot(order)
        previous = (list(order.orderItems), order.status)
        order.orderItems = cls.build_items(data["orderItems"], allow_discount_sentinel=is_admin, carry=order.orderItems)
        InventoryLogic.reserve(order, previous)
        try:
            await cls._apply_delivery(order, data)
            order.updated_at = datetime.now()
            cls.save_audited(order, AuditType.ORDER_EDITED, before)
        except Exception:
            InventoryLogic.release(order.order_id, previous)
            raise
        return order

    @classmethod
    async def update_items(cls, order, data, *, is_admin):
        """
        PUT /update/<id>/items: items, delivery method / date / address / note and the promo code, on a Draft order only.
        The tip has its own route (rejected here, even for the admin key) and an existing tip line is carried across a
        replace; the discount line is admin-only.
        """
        if not cls.is_draft(order):
            raise NhBaseException("This order can no longer be changed online.", 409)
        before = cls.audit_snapshot(order)
        previous = (list(order.orderItems), order.status)
        if "orderItems" in data:
            lines = data["orderItems"]
            if not lines:
                raise ValidationFailed("orderItems cannot be empty")
            if any(isinstance(oi, dict) and oi.get("item_id") == OrderLogic.TIP_SENTINEL for oi in lines):
                raise ValidationFailed("Tip cannot be set via this endpoint")
            if not is_admin and any(isinstance(oi, dict) and oi.get("item_id") == OrderLogic.DISCOUNT_SENTINEL for oi in lines):
                raise ValidationFailed("Unsupported item in orderItems")
            built = cls.build_items(lines, allow_discount_sentinel=is_admin, existing=order.orderItems)
            tips = [oi for oi in order.orderItems if oi.item_id == OrderLogic.TIP_SENTINEL]
            order.orderItems = built + tips
            InventoryLogic.reserve(order, previous)
        try:
            await cls._apply_delivery(order, data)
            order.updated_at = datetime.now()
            cls.save_audited(order, AuditType.ORDER_EDITED, before)
        except Exception:
            InventoryLogic.release(order.order_id, previous)
            raise
        await cls.resync_invoice_if_exists(order)
        await cls.notify_update(order)
        return order

    @classmethod
    async def update_tip(cls, order, tip_amount):
        if not cls.is_draft(order):
            raise NhBaseException("This order can no longer be changed online.", 409)
        before = cls.audit_snapshot(order)
        order = OrderLogic.set_tip(order, tip_amount)
        order.updated_at = datetime.now()
        cls.save_audited(order, AuditType.ORDER_EDITED, before)
        await cls.resync_invoice_if_exists(order)
        await cls.notify_update(order)
        return order

    @classmethod
    async def set_address(cls, order, address):
        """The admin-side address replacement (PUT /update/<id>/address, /override-address): refused once payment is in."""
        if not cls.can_update_items(order.status):
            raise ValidationFailed("Cannot update address after payment is received. Please call, to update order")
        before = cls.audit_snapshot(order)
        method = order.delivery_method or DeliveryMethod.DELIVERY
        order.delivery_address = await cls.check_delivery_area(await resolve_delivery_address(address, method, order.delivery_address), method)
        order.updated_at = datetime.now()
        cls.save_audited(order, AuditType.ORDER_EDITED, before)
        return order

    @classmethod
    async def notify_update(cls, order):
        """The order-update email: fire-and-forget, gated by the tenant's setting, never fails the request."""
        try:
            await NotificationLogic.send_order_update_notification(order)
        except Exception as e:  # noqa: BLE001
            logger.error("Order update email failed (non-blocking) for %s: %s", order.order_id, e)

    @classmethod
    async def resync_invoice_if_exists(cls, order):
        """Re-derive the order's invoice from its current lines, only if one exists (nothing to sync before 'Create Invoice')."""
        invoices = InvoiceDAO.get_by_secondary_key("OrderIdIndex", "order_id", order.order_id) or []
        if not invoices:
            return
        invoice = invoices[0]
        InvoiceLogic.apply_resync(invoice, await InvoiceLogic.resync_invoice_fields(order.order_id))
        invoice.updated_at = datetime.now()
        InvoiceDAO.save(invoice)

    # ----- status and cancelling -------------------------------------------------------------------------------------

    @classmethod
    def revoke_links_if_canceled(cls, order):
        """A cancelled order's pay link(s) and order-view link die with it: an issued link must not outlive its order."""
        if order.status != OrderStatus.CANCELED:
            return
        for invoice in InvoiceDAO.get_by_secondary_key("OrderIdIndex", "order_id", order.order_id) or []:
            if invoice.active_pay_link_exp is not None:
                invoice.active_pay_link_exp = None
                InvoiceDAO.save(invoice)
        if order.active_order_link_exp is not None:
            order.active_order_link_exp = None
            OrderDAO.save(order)

    @classmethod
    def cancel(cls, order):
        if not cls.can_cancel_order(order.status):
            raise ValidationFailed("Order cannot be canceled after it is in a Ready state or beyond.")
        before = cls.audit_snapshot(order)
        order.status = OrderStatus.CANCELED
        cls.save_audited(order, AuditType.ORDER_CANCELED, before)
        cls.revoke_links_if_canceled(order)
        return order

    @classmethod
    def release_stale_drafts(cls, older_than_days=None, dry_run=False):
        """
        Cancel Draft orders nobody has touched for `older_than_days` (default `inventory.draft_hold_days`) that still hold tracked stock, so an
        abandoned checkout stops reserving it. Cancelling goes through `cancel()`, which returns the stock. `dry_run` only lists them.
        Returns {"older_than_days", "dry_run", "released": [{order_id, order_number, last_touched}], "failed": [{order_id, error}]}.
        """
        from datetime import timedelta
        Features.ensure_inventory()
        days = older_than_days if older_than_days is not None else current_settings().inventory.draft_hold_days
        cutoff = datetime.now() - timedelta(days=days)
        released, failed = [], []
        for order in OrderDAO.scan():
            if order.status != OrderStatus.DRAFT:
                continue
            touched = order.updated_at
            if isinstance(touched, str):
                try:
                    touched = datetime.fromisoformat(touched)
                except ValueError:
                    continue
            if touched is None or touched >= cutoff or not InventoryLogic.holds_stock(order.order_id):
                continue
            row = {"order_id": order.order_id, "order_number": order.order_number, "last_touched": touched.isoformat()}
            if dry_run:
                released.append(row)
                continue
            try:
                cls.cancel(order)
                released.append(row)
            except Exception as e:  # noqa: BLE001
                logger.error("Releasing stale draft %s failed: %s", order.order_id, e)
                failed.append({"order_id": order.order_id, "error": str(e)})
        if released and not dry_run:
            metrics.emit("StaleDraftsReleased", len(released))
        return {"older_than_days": days, "dry_run": dry_run, "released": released, "failed": failed}

    @classmethod
    def change_status(cls, order, new_status, role=None):
        """
        A step along the order's flow. A VIEWER may only advance to the next status (never Cancel); leaving
        Deposit Received needs the invoice's balance paid.
        """
        if role == UserRole.VIEWER and (new_status == OrderStatus.CANCELED or new_status not in cls.next_statuses(order.status)):
            raise NhBaseException("Your role can only advance an order to its next status", 403, ErrorCode.ROLE_FORBIDDEN)
        balance_due = None
        if order.status == OrderStatus.DEPOSIT_RECEIVED:
            invoices = InvoiceDAO.get_by_secondary_key("OrderIdIndex", "order_id", order.order_id)
            if invoices:
                balance_due = invoices[0].to_dict().get("balance_due", "0")
        if order.status == OrderStatus.DEPOSIT_RECEIVED and new_status == OrderStatus.IN_PREPARATION:
            gate = current_settings().partial_payment.prep_gate_percent
            if gate and Decimal(str(gate)) > 0:
                invoices = InvoiceDAO.get_by_secondary_key("OrderIdIndex", "order_id", order.order_id)
                share = PaymentSchedule.paid_percent(invoices[0].to_dict()) if invoices else Decimal(0)
                if share < Decimal(str(gate)):
                    raise ValidationFailed(f"Preparation starts once {Decimal(str(gate)).normalize():f}% of the order is paid; "
                                           f"{share.quantize(Decimal('0.01'))}% is paid so far.")
        if not OrderLogic.can_transition_status(order.status, new_status, balance_due=balance_due):
            if order.status == OrderStatus.DEPOSIT_RECEIVED and balance_due and Decimal(str(balance_due)) > 0:
                raise ValidationFailed(f"Cannot advance from Deposit Received. Order has outstanding balance of {format_money(balance_due)}. "
                                       "Payment must be completed first.")
            raise ValidationFailed(f"Cannot transition from {order.status} to {new_status}")
        before = cls.audit_snapshot(order)
        order.status = new_status
        cls.save_audited(order, AuditType.ORDER_CANCELED if new_status == OrderStatus.CANCELED else AuditType.ORDER_STATUS_ADVANCED, before)
        cls.revoke_links_if_canceled(order)
        return order

    @classmethod
    def change_status_many(cls, order_ids, new_status, role=None):
        """
        One status for several orders (e.g. everything for Saturday pickup is Ready at the end of prep). Each order goes through
        change_status(), so the flow rules, the VIEWER limits, the audit event and the cancel clean-up are exactly the single route's.
        Partial success: an order that cannot take the status (unknown, wrong flow step, balance owed) is reported in `errors`, the
        rest still change. Returns {"updated": [{order_id, status}], "errors": [{order_id, error, error_code?}]}.
        """
        updated, errors = [], []
        for order_id in order_ids:
            order = OrderDAO.get({"order_id": order_id})
            if not order:
                errors.append({"order_id": order_id, "error": "Order not found", "error_code": None})
                continue
            try:
                changed = cls.change_status(order, new_status, role=role)
                updated.append({"order_id": changed.order_id, "status": changed.status})
            except NhBaseException as err:
                errors.append({"order_id": order_id, "error": str(err), "error_code": getattr(err, "error_code", None)})
        return {"updated": updated, "errors": errors}

    @classmethod
    def override_status(cls, order, new_status):
        """Admin: any status, no flow check. Audited like a status change."""
        before = cls.audit_snapshot(order)
        order.status = new_status
        cls.save_audited(order, AuditType.ORDER_CANCELED if new_status == OrderStatus.CANCELED else AuditType.ORDER_STATUS_ADVANCED, before)
        cls.revoke_links_if_canceled(order)
        return order

    @classmethod
    def override_items(cls, order, items):
        """Admin: replace the lines (the tip and the discount line may be sent)."""
        before = cls.audit_snapshot(order)
        previous = (list(order.orderItems), order.status)
        order.orderItems = cls.build_items(items, allow_discount_sentinel=True, carry=order.orderItems)
        InventoryLogic.reserve(order, previous)
        try:
            order.updated_at = datetime.now()
            cls.save_audited(order, AuditType.ORDER_EDITED, before)
        except Exception:
            InventoryLogic.release(order.order_id, previous)
            raise
        return order

    @classmethod
    async def check_partial_allowed(cls, order) -> None:
        """Partial payment is for orders of at least the tenant's `partial_payment.min_order_value` (0 = any)."""
        minimum = Decimal(str(current_settings().partial_payment.min_order_value or 0))
        if minimum > 0:
            total = Decimal(str((await OrderLogic.calculate_order_summary(order))["total_after_charge"]))
            if total < minimum:
                raise ValidationFailed(f"Partial payment needs an order of at least {format_money(minimum)}; this one is {format_money(total)}.")

    @classmethod
    def set_partial_payment(cls, order, allowed):
        before = cls.audit_snapshot(order)
        order.allow_partial_payment = allowed
        order.updated_at = datetime.now()
        cls.save_audited(order, AuditType.PARTIAL_PAYMENT_CHANGED, before)
        return order

    # ----- order-view link -------------------------------------------------------------------------------------------

    @classmethod
    def mint_link(cls, order, exp, scope):
        """A derived order-view token (a second form of X-Order-Token); supersedes any earlier one. Capped by the tenant's self-service mode."""
        if not config.get("ORDER_LINK_TOKEN_SECRET"):
            logger.critical("ORDER_LINK_TOKEN_SECRET is not configured")
            raise NhBaseException("Order-view link service unavailable", 500)
        now = int(time.time())
        if exp <= now or exp > now + config.get("MAX_ORDER_LINK_TTL_SECONDS"):
            raise ValidationFailed("exp must be in the future and within the allowed order-link TTL")
        if scope not in ORDER_LINK_SCOPE_HIERARCHY:
            raise ValidationFailed(f"scope must be one of: {', '.join(ORDER_LINK_SCOPE_HIERARCHY)}")
        ceiling = SELF_SERVICE_SCOPE_CEILING[get_current_tenant().settings.features.order_self_service_mode]
        if ORDER_LINK_SCOPE_HIERARCHY.index(scope) > ORDER_LINK_SCOPE_HIERARCHY.index(ceiling):
            scope = ceiling
        token = mint_order_link_token(order, exp, scope)
        order.active_order_link_exp = exp
        OrderDAO.save(order)
        return token, scope

    # ----- answers ------------------------------------------------------------------------------------------------------

    @classmethod
    def tax_lines(cls, summary) -> list:
        """The summary's per-tax totals as strings: [{"name": "GST", "rate": "0.05", "amount": "4.00"}]."""
        return [{"name": t["name"], "rate": str(t["rate"]), "amount": str(t["amount"])} for t in summary.get("taxes", [])]

    @classmethod
    async def full_payload(cls, order):
        client = ClientDAO.get({"client_id": order.client_id})
        summary = await OrderLogic.calculate_order_summary(order)
        invoices = InvoiceDAO.get_by_secondary_key("OrderIdIndex", "order_id", order.order_id) or []
        return {
            "order": order.to_dict(), "client": client.to_dict() if client else {}, "items": summary["items"],
            "invoices": [i.to_dict() for i in invoices] or None,
            "summary": {**{name: str(summary[name]) for name in SUMMARY_FIELDS}, "taxes": cls.tax_lines(summary),
                        "currency": summary["currency"]},
            "payments": summary.get("payments", []),
        }

    @classmethod
    def client_names(cls, orders) -> dict:
        ids = {o.client_id for o in orders if getattr(o, "client_id", None)}
        found = ClientDAO.batch_get([{"client_id": c} for c in ids]) if ids else []
        return {c.client_id: f"{c.first_name or ''} {c.last_name or ''}".strip() for c in found}

    @classmethod
    def overview(cls, orders):
        """Counts and value over every order (lines at their stored price x quantity)."""
        counts = {status: 0 for status in vars(OrderStatus).values() if isinstance(status, str) and not status.startswith("_")}
        for order in orders:
            counts[order.status] = counts.get(order.status, 0) + 1
        return {
            "total_orders": len(orders),
            "total_items": sum(int(oi.quantity or 0) for o in orders for oi in o.orderItems),
            "total_value": str(sum((Decimal(str(oi.price or 0)) * int(oi.quantity or 0) for o in orders for oi in o.orderItems), Decimal(0))),
            "status_counts": counts,
        }

    @classmethod
    async def edit_result(cls, order, **extra):
        """What the item/tip edit routes answer: the recomputed totals, so the caller needs no second round trip."""
        summary = await OrderLogic.calculate_order_summary(order)
        return {"order_id": order.order_id, "order_total": str(summary["total_after_charge"]),
                "balance_due": str(summary["balance_due"]), **extra, "summary": {
                    **{name: str(summary[name]) for name in ("pre_discount_total", "discounted_subtotal", "discount_total", "tax",
                                                             "total_before_charge", "total_after_charge", "balance_due")},
                    "taxes": cls.tax_lines(summary), "currency": summary["currency"]}}

    @classmethod
    def revoke_invoice_links(cls, order):
        for invoice in InvoiceDAO.get_by_secondary_key("OrderIdIndex", "order_id", order.order_id) or []:
            if invoice.active_pay_link_exp is not None:
                invoice.active_pay_link_exp = None
                InvoiceDAO.save(invoice)
