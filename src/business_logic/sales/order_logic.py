import math
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from src.models.constants import DiscountScope, DiscountType
from src.config.tenant_settings import (
    TenantSettingsError,
    delivery_pricing,
    current_settings,
    store_coordinates,
)
from src.exceptions import TaxRegionError
from src.utils.tenant_time import tenant_now
from src.models.constants import OrderStatus, DeliveryMethod
from src.utils.money import format_money
from src.dao.catalog.discount_dao import DiscountDAO
from src.dao.catalog.item_dao import ItemDAO
from src.dao.customer.client_dao import ClientDAO
from src.dao.sales.payment_dao import PaymentDAO
from src.services.address_calc import geocode_address, haversine_distance
from src.utils.utils import decimal_2_places, normalize_bool
import logging
from src.core.base_logic import BaseLogic
from src.business_logic.catalog.customization_library import CustomizationLibrary
logger = logging.getLogger(__name__)


class TaxRate:
    """
    The current tenant's tax rate (tenant setting `tax.rate`). Read per call:
    it differs between tenants, so it can't be a class constant.
    """

    @staticmethod
    def current():
        return current_settings().tax.rate


class OrderLogic(BaseLogic):
    @staticmethod
    def tax_components(order):
        """
        The taxes that apply to `order`: a TaxComponent list (empty = untaxed), or None for the store's
        own region (resolved when a tax is charged). The delivery address's region for a delivery
        order, the store's own region for pickup. Raises TaxRegionError when the tenant doesn't ship there.
        """
        address = getattr(order, "delivery_address", None)
        if address is not None and str(getattr(order, "delivery_method", "")).upper() == str(DeliveryMethod.DELIVERY).upper():
            return current_settings().tax_for_destination(address.country, address.province)
        return current_settings().tax_for_destination()

    @staticmethod
    def tax_breakdown(total, components=None):
        """
        [{"name", "rate", "amount"}] for `total`, one entry per tax component, each amount rounded to
        cents. components=None means the store's own region.
        """
        if components is None:
            components = current_settings().tax.home_components()
        total = Decimal(str(total))
        return [{"name": c.name, "rate": c.rate, "amount": decimal_2_places(total * c.rate)} for c in components]

    @classmethod
    def calculate_tax(cls, total, components=None):
        """
        Calculate tax based on the total amount: the sum of the per-component amounts.
        """
        return decimal_2_places(sum((t["amount"] for t in cls.tax_breakdown(total, components)), Decimal("0")))

    @staticmethod
    def calculate_total(item_ids):
        """
        Calculate the total price for a list of item IDs (no discounts).
        """
        t_sum = 0
        # check if item_ids is a list of Strings or a list of Item objects
        if not all(isinstance(item_id, str) for item_id in item_ids):
            t_sum = sum(item.price * item.quantity for item in item_ids if item_ids)
        else:
            items = [ItemDAO.get({"item_id": item_id}) for item_id in item_ids]
            t_sum = sum(item.price * item.quantity for item in items if item)
        return decimal_2_places(t_sum)

    @staticmethod
    def calculate_total_itemized(item_lines):
        """
        Calculate the total price for a list of itemized line dicts (no discounts).
        Expects each dict to have 'unit_price' and 'quantity'.
        """
        t_sum = sum(
            Decimal(line["unit_price"]) * int(line["quantity"])
            for line in item_lines
            if line
        )
        return decimal_2_places(t_sum)

    @staticmethod
    def validate_delivery_date(delivery_date):
        """
        Validates and returns the delivery date in ISO format.
        """
        if delivery_date is None:
            return None
        if isinstance(delivery_date, str):
            try:
                delivery_date_obj = datetime.fromisoformat(delivery_date)
            except ValueError:
                raise ValueError(
                    "delivery_date must be in ISO format (YYYY-MM-DDTHH:MM:SS)"
                )
        elif isinstance(delivery_date, datetime):
            delivery_date_obj = delivery_date
        else:
            raise ValueError("delivery_date must be a string or datetime object")

        now = tenant_now()          # the delivery date is the tenant's wall clock
        if delivery_date_obj.date() < now.date() or (
            delivery_date_obj.date() == now.date()
            and delivery_date_obj.time() < now.time()
        ):
            raise ValueError(
                "Delivery date must be today (future time) or in the future."
            )
        return delivery_date_obj.isoformat()

    @staticmethod
    def can_transition_status(current_status, new_status, balance_due=None):
        """
        Validates if an order can transition from current_status to new_status.
        Uses OrderStatus constants for clarity.
        If exiting DEPOSIT_RECEIVED to any status other than IN_PREPARATION,
        balance_due must be <= 0. IN_PREPARATION is exempt so tenants can
        start prep on a deposit (BFF enforces its own minimum-deposit gate).
        """
        allowed_transitions = {
            OrderStatus.DRAFT: [OrderStatus.PLACED, OrderStatus.DEPOSIT_RECEIVED, OrderStatus.CANCELED],
            OrderStatus.PLACED: [OrderStatus.CONFIRMED, OrderStatus.CANCELED],
            OrderStatus.CONFIRMED: [OrderStatus.DEPOSIT_RECEIVED, OrderStatus.PAYMENT_RECEIVED, OrderStatus.CANCELED],
            OrderStatus.DEPOSIT_RECEIVED: [
                OrderStatus.PAYMENT_RECEIVED,
                OrderStatus.IN_PREPARATION,
                OrderStatus.CANCELED,
            ],
            OrderStatus.IN_PREPARATION: [
                OrderStatus.READY_FOR_PICKUP,
                OrderStatus.READY_FOR_DELIVERY,
            ],
            OrderStatus.READY_FOR_PICKUP: [OrderStatus.COMPLETED],
            OrderStatus.READY_FOR_DELIVERY: [
                OrderStatus.IN_TRANSIT,
                OrderStatus.CANCELED,
            ],
            OrderStatus.IN_TRANSIT: [OrderStatus.DELIVERED, OrderStatus.CANCELED],
            OrderStatus.DELIVERED: [],
            OrderStatus.COMPLETED: [],
            OrderStatus.CANCELED: [],
            OrderStatus.PAYMENT_RECEIVED: [
                OrderStatus.IN_PREPARATION,
                OrderStatus.CANCELED,
            ],
        }

        if new_status not in allowed_transitions.get(current_status, []):
            return False

        if current_status == OrderStatus.DEPOSIT_RECEIVED and new_status != OrderStatus.IN_PREPARATION:
            if balance_due is not None and Decimal(str(balance_due)) > 0:
                return False

        return True

    @staticmethod
    def update_status(order, new_status, balance_due=None):
        """
        Updates the order status if the transition is valid.
        """
        if not OrderLogic.can_transition_status(order.status, new_status, balance_due=balance_due):
            if order.status == OrderStatus.DEPOSIT_RECEIVED and balance_due is not None:
                if Decimal(str(balance_due)) > 0:
                    raise ValueError(
                        f"Cannot advance from Deposit Received. "
                        f"Order has outstanding balance of {format_money(balance_due)}. "
                        f"Payment must be completed first."
                    )
            raise ValueError(f"Cannot transition from {order.status} to {new_status}")
        order.status = new_status
        order.updated_at = datetime.now()
        return order

    @staticmethod
    def compute_payment_outcome(invoice, payment_amount, allow_partial_payment, current_order_status):
        """
        Computes the outcome of a payment against an invoice.
        Returns tuple: (new_invoice_status, new_order_status, payment_stage)
        Raises ValueError if payment is rejected.
        """
        from src.models.constants import InvoiceStatus, PaymentStage

        # Use the invoice's already-computed balance_due (Invoice.to_dict() derives
        # it from the live payment history) as the single source of truth. Do not
        # re-derive it here from a second, independent GSI query — a prior version
        # of this function did that and silently fell back to the full invoice total
        # on any query failure, which understated how much had already been paid and
        # left fully-paid invoices/payments stuck in Pending/Partial.
        balance_before = Decimal(str(invoice.get('balance_due', invoice.get('total', 0)) or 0))
        balance_before = max(balance_before, Decimal(0))
        new_balance = balance_before - Decimal(str(payment_amount))

        if new_balance <= 0:
            new_order_status = current_order_status
            if not OrderStatus.is_greater_than(current_order_status, OrderStatus.PAYMENT_RECEIVED):
                new_order_status = OrderStatus.PAYMENT_RECEIVED
            return InvoiceStatus.PAID, new_order_status, PaymentStage.FULL
        else:
            if not allow_partial_payment:
                raise ValueError(
                    "This order does not allow partial payments. "
                    "Payment amount must cover the full balance due."
                )

            if current_order_status in [OrderStatus.DRAFT, OrderStatus.PLACED, OrderStatus.CONFIRMED]:
                new_order_status = OrderStatus.DEPOSIT_RECEIVED
            else:
                new_order_status = current_order_status

            return InvoiceStatus.PENDING, new_order_status, PaymentStage.PARTIAL

    @staticmethod
    def validate_items(item_ids):
        """
        Validates that all item IDs exist and are available.
        """
        for item_id in item_ids:
            item = ItemDAO.get({"item_id": item_id})
            if not item:
                raise ValueError(f"Item {item_id} does not exist.")
            # Optionally check stock/availability here

    @staticmethod
    def validate_client(client_id):
        """
        Validates that the client exists.
        """
        client = ClientDAO.get({"client_id": client_id})
        if not client:
            raise ValueError(f"Client {client_id} does not exist.")
        return client

    # ------ ORder sumary ---------
    @classmethod
    async def calculate_order_summary(cls, order):
        lines = await cls.itemized_lines(order)
        pre_discount_total = sum(Decimal(line["subtotal"]) for line in lines)
        discounted_subtotal = sum(
            Decimal(line["discounted_subtotal"]) for line in lines
        )
        discount_total = pre_discount_total - discounted_subtotal
        taxable_subtotal = sum(
            Decimal(line["discounted_subtotal"])
            for line in lines
            if normalize_bool(line.get("is_taxable"), default=False)
        )
        non_taxable_subtotal = discounted_subtotal - taxable_subtotal
        tax = sum(Decimal(line.get("tax", "0.00")) for line in lines)
        tip_amount = sum(
            Decimal(line["discounted_subtotal"])
            for line in lines
            if line.get("item_id") == cls.TIP_SENTINEL
        )
        total_before_tip = pre_discount_total - tip_amount
        tip_tax = sum(
            Decimal(line.get("tax", "0.00"))
            for line in lines
            if line.get("item_id") == cls.TIP_SENTINEL
        )
        total = discounted_subtotal + tax
        taxes = cls.sum_taxes(lines)
        payments = PaymentDAO.get_by_secondary_key(
            "OrderIdIndex", "order_id", order.order_id
        )
        # Calculate charge aggregates from payments
        charge_amount = Decimal("0.00")
        charge_types = set()

        if payments:
            for payment in payments:
                if hasattr(payment, "charge_amount") and payment.charge_amount:
                    charge_amount += Decimal(payment.charge_amount)
                if hasattr(payment, "charge_type") and payment.charge_type:
                    charge_types.add(payment.charge_type)

        # Determine charge_type based on unique types
        if len(charge_types) == 0:
            charge_type = ""
        elif len(charge_types) == 1:
            charge_type = charge_types.pop()
        else:
            charge_type = "VARIOUS COMBINATION"

        # Calculate total after charge
        total_after_charge = total + charge_amount

        payment_total = (
            sum(
                Decimal(payment.total)
                for payment in payments
                if str(payment.status).lower() in ["approved", "paid", "completed"]
            )
            if payments
            else Decimal("0.00")
        )

        balance_due = total_after_charge - payment_total
        return {
            "items": lines,
            "pre_discount_total": decimal_2_places(pre_discount_total),
            "discounted_subtotal": decimal_2_places(discounted_subtotal),
            "discount_total": decimal_2_places(discount_total),
            "taxable_subtotal": decimal_2_places(taxable_subtotal),
            "non_taxable_subtotal": decimal_2_places(non_taxable_subtotal),
            "tax": decimal_2_places(tax),
            "taxes": taxes,
            "currency": current_settings().locale.currency,
            "total_before_charge": decimal_2_places(total),
            "total_after_charge": decimal_2_places(total_after_charge),
            "charge_type": charge_type,
            "charge_amount": decimal_2_places(charge_amount),
            "tip_amount": decimal_2_places(tip_amount),
            "tip_tax": decimal_2_places(tip_tax),
            "total_before_tip": decimal_2_places(total_before_tip),
            "payments": [payment.to_dict() for payment in payments] if payments else [],
            "payment_total": decimal_2_places(payment_total),
            "balance_due": decimal_2_places(balance_due),
        }

    @staticmethod
    def sum_taxes(lines):
        """[{"name", "rate", "amount"}] totals per tax name over all lines, in first-seen order."""
        totals = {}
        for line in lines:
            for t in line.get("taxes") or []:
                entry = totals.setdefault(t["name"], {"name": t["name"], "rate": t["rate"], "amount": Decimal("0.00")})
                entry["amount"] += Decimal(str(t["amount"]))
        return [{**e, "amount": decimal_2_places(e["amount"])} for e in totals.values()]

    # ----- Discount Logic -----
    @classmethod
    def apply_line_discount(cls, order, line, discounts, order_subtotal=None):
        """
        Applies the best matching discount to one itemized line.

        For order-scope discounts the discount is prorated proportionally:
            line_discount = order_discount_amount × (line_subtotal / order_subtotal)
        Pass order_subtotal (Decimal) when discounts may include DiscountScope.ORDER.
        """
        if not discounts:
            return line

        best_discount = None
        best_discounted_total = Decimal(line["subtotal"])

        for discount in discounts:
            if not getattr(discount, "is_active", False):
                continue

            applies = False
            line_subtotal = Decimal(line["subtotal"])
            discounted_total = line_subtotal

            match discount.scope:
                case DiscountScope.ITEM:
                    item_id_field = getattr(discount, "item_id", None)
                    item_ids_field = getattr(discount, "item_ids", []) or []
                    applies = (
                        line["item_id"] == item_id_field
                        or line["item_id"] in item_ids_field
                    )

                case DiscountScope.ASSOCIATED_ITEMS:
                    associated_ids = getattr(discount, "associated_item_ids", []) or []
                    applies = line["item_id"] in associated_ids

                case DiscountScope.CATEGORY:
                    applies = getattr(discount, "category_id", None) in (
                        line.get("category_ids") or [line.get("category_id")]
                    )

                case DiscountScope.ORDER:
                    applies = True

                case _:
                    applies = False

            if not applies:
                continue

            discount_value = Decimal(str(getattr(discount, "discount_value", 0) or 0))

            match discount.scope:
                case DiscountScope.ORDER:
                    # Compute the order-level reduction then prorate to this line.
                    total = Decimal(str(order_subtotal)) if order_subtotal else line_subtotal
                    if total > Decimal("0"):
                        match discount.type:
                            case DiscountType.PERCENT:
                                order_reduction = total * discount_value / Decimal("100")
                            case _:  # FIXED
                                order_reduction = min(discount_value, total)
                        line_reduction = (order_reduction * line_subtotal / total).quantize(
                            Decimal("0.01"), rounding=ROUND_HALF_UP
                        )
                        discounted_total = max(line_subtotal - line_reduction, Decimal("0.00"))
                    else:
                        discounted_total = line_subtotal

                case _:
                    match discount.type:
                        case DiscountType.PERCENT:
                            discounted_total = line_subtotal - (
                                line_subtotal * discount_value / Decimal("100")
                            )
                        case _:  # FIXED
                            discounted_total = line_subtotal - discount_value

            discounted_total = max(decimal_2_places(discounted_total), Decimal("0.00"))

            if discounted_total < best_discounted_total:
                best_discounted_total = discounted_total
                best_discount = discount

        if best_discount:
            discount_amount = Decimal(line["subtotal"]) - best_discounted_total

            line["discounts"].append(
                {
                    "discount_id": best_discount.discount_id,
                    "name": getattr(best_discount, "name", ""),
                    "scope": getattr(best_discount, "scope", ""),
                    "type": getattr(best_discount, "type", ""),
                    "amount": decimal_2_places(discount_amount),
                }
            )

            line["discounted_subtotal"] = decimal_2_places(best_discounted_total)

        return line

    TIP_SENTINEL = "tip"

    # Admin-console-only line item representing an ad-hoc price reduction
    # (negotiated deal, goodwill credit — anything the discount-code engine
    # doesn't model). Same architectural pattern as TIP_SENTINEL: bypasses
    # the catalogue lookup entirely, price is caller-supplied (a negative
    # amount reduces the order total, since itemized_lines sums line
    # subtotals directly with no sign-flip logic needed). Unlike tip, this
    # is never accepted from any derived X-Order-Token at any scope — see
    # docs/archive/ORDER_SELF_SERVICE_EDIT_DB_LAMBDA_IMPLEMENTATION_PLAN.md §5b.
    # Always non-taxable — a price adjustment isn't itself a taxable good.
    DISCOUNT_SENTINEL = "discount"

    @classmethod
    def set_tip(cls, order, tip_amount):
        """
        Replaces or removes the tip sentinel line item. tip_amount == 0
        removes the tip line entirely; any positive amount replaces
        whatever tip line (if any) already existed.
        """
        from src.models.sales.order import OrderItem  # deferred: order.py imports this module

        order.orderItems = [oi for oi in order.orderItems if oi.item_id != cls.TIP_SENTINEL]
        if tip_amount and tip_amount > 0:
            tip_taxable = current_settings().tax.tip_taxable
            order.orderItems.append(
                OrderItem(
                    item_id=cls.TIP_SENTINEL,
                    quantity=1,
                    option_id="",
                    price=tip_amount,
                    is_taxable=tip_taxable,
                )
            )
        return order

    @classmethod
    async def itemized_lines(cls, order):
        tax_components = cls.tax_components(order)  # before the try: a destination we don't ship to must fail loudly
        """
        Returns a list of dicts, each representing an item line with discount info,
        using the order's discount list and calculate_discounted_total.
        Tip and discount-sentinel items are handled inline — no catalogue lookup.
        """
        try:
            sentinel_ids = (cls.TIP_SENTINEL, cls.DISCOUNT_SENTINEL)
            catalogue_ois = [oi for oi in order.orderItems if oi.item_id not in sentinel_ids]
            tip_ois = [oi for oi in order.orderItems if oi.item_id == cls.TIP_SENTINEL]
            discount_sentinel_ois = [oi for oi in order.orderItems if oi.item_id == cls.DISCOUNT_SENTINEL]

            item_ids = list({oi.item_id for oi in catalogue_ois})
            from_db_items = ItemDAO.batch_get(item_ids)
            items_map = {item.item_id: item for item in from_db_items}
            discount_ids = list(order.discount_ids or [])
            discounts = []
            if discount_ids:
                discounts = DiscountDAO.find_by_attribute("discount_id", discount_ids)
            lines = []

            # Pre-compute catalogue subtotal for order-scope discount proration.
            catalogue_subtotal = sum(
                decimal_2_places(
                    Decimal(str(oi.price if oi.price else (items_map.get(oi.item_id).price if items_map.get(oi.item_id) else 0)))
                    * Decimal(str(oi.quantity))
                )
                for oi in catalogue_ois
                if items_map.get(oi.item_id)
            )

            for oi in catalogue_ois:
                item = items_map.get(oi.item_id)
                if not item:
                    continue
                quantity = oi.quantity
                item_unit_price = oi.price if oi.price else item.price
                option_name = ""
                if oi.option_id and item.options:
                    for opt in item.options:
                        opt_id = (
                            opt.get("option_id")
                            if isinstance(opt, dict)
                            else getattr(opt, "option_id", None)
                        )
                        if opt_id == oi.option_id:
                            option_name = (
                                opt.get("name")
                                if isinstance(opt, dict)
                                else getattr(opt, "name", "")
                            )
                            break
                is_taxable = normalize_bool(
                    getattr(oi, "is_taxable", getattr(item, "is_taxable", True)),
                    default=True,
                )
                subtotal = decimal_2_places(
                    Decimal(item_unit_price) * Decimal(quantity)
                )

                oi_customizations = getattr(oi, "customizations", None) or None
                customization_summary = []
                if oi_customizations:
                    for cg in oi_customizations:
                        customization_summary.append({"group_name": cg.group_name, "summary": cg.summary()})

                line = {
                    "item_id": item.item_id,
                    "category_id": item.category_id,
                    "category_ids": item.category_ids,
                    "name": item.name,
                    "quantity": quantity,
                    "option_id": oi.option_id if oi.option_id else "",
                    "option_name": option_name,
                    "unit_price": decimal_2_places(item_unit_price),
                    "subtotal": decimal_2_places(subtotal),
                    "discounts": [],
                    "discounted_subtotal": subtotal,
                    "is_taxable": is_taxable,
                    "tax": Decimal(0.00),
                    "customizations": customization_summary,
                }
                line = cls.apply_line_discount(order, line, discounts, order_subtotal=catalogue_subtotal)
                line["is_taxable"] = normalize_bool(line["is_taxable"], default=False)
                cls.apply_tax(line, tax_components)
                lines.append(line)

            items_discounted_subtotal = sum(
                Decimal(line["discounted_subtotal"]) for line in lines
            )
            delivery_line = await cls.build_delivery_line(order, items_discounted_subtotal, tax_components)
            if delivery_line:
                lines.append(delivery_line)

            # Tip lines — no catalogue lookup, no discount logic
            tip_is_taxable = current_settings().tax.tip_taxable
            for oi in tip_ois:
                tip_price = decimal_2_places(Decimal(str(oi.price or "0.00")))
                tip_taxes = cls.tax_breakdown(tip_price, tax_components) if tip_is_taxable else []
                tip_tax = sum((t["amount"] for t in tip_taxes), Decimal("0.00"))
                lines.append({
                    "item_id": cls.TIP_SENTINEL,
                    "category_id": cls.TIP_SENTINEL,
                    "name": "Tip",
                    "quantity": 1,
                    "option_id": oi.option_id if oi.option_id else "",
                    "option_name": oi.option_id if oi.option_id else "",
                    "unit_price": tip_price,
                    "subtotal": tip_price,
                    "discounts": [],
                    "discounted_subtotal": tip_price,
                    "is_taxable": tip_is_taxable,
                    "tax": tip_tax,
                    "taxes": tip_taxes,
                })

            # Discount-sentinel lines — no catalogue lookup, no discount logic,
            # never taxable. Price is typically negative (a reduction);
            # summed into pre_discount_total like any other line, no
            # special-cased sign handling needed elsewhere.
            for oi in discount_sentinel_ois:
                amount = decimal_2_places(Decimal(str(oi.price or "0.00")))
                lines.append({
                    "item_id": cls.DISCOUNT_SENTINEL,
                    "category_id": cls.DISCOUNT_SENTINEL,
                    "name": "Discount adjustment",
                    "quantity": 1,
                    "option_id": oi.option_id if oi.option_id else "",
                    "option_name": oi.option_id if oi.option_id else "",
                    "unit_price": amount,
                    "subtotal": amount,
                    "discounts": [],
                    "discounted_subtotal": amount,
                    "is_taxable": False,
                    "tax": Decimal("0.00"),
                    "taxes": [],
                })

            return lines
        except (TenantSettingsError, TaxRegionError):
            # A misconfigured tenant (no tax rate, a destination it does not ship to) must fail the request: swallowing it
            # priced the order at nothing, and an invoice was then made from that.
            raise
        except Exception as e:
            logger.error("Error in itemized_lines: %s", e, exc_info=True)
            return []

    @classmethod
    def apply_tax(cls, line, components):
        """Sets line["tax"] (total) and line["taxes"] (per component) from the line's discounted subtotal."""
        taxes = cls.tax_breakdown(line["discounted_subtotal"], components) if line["is_taxable"] else []
        line["taxes"] = taxes
        line["tax"] = sum((t["amount"] for t in taxes), Decimal("0.00"))
        return line

    # ------ Delivery Price Calculation ------

    @classmethod
    async def build_delivery_line(cls, order, order_subtotal=Decimal("0.00"), tax_components=None):
        """
        Builds delivery line item if applicable.
        - Returns None for pickup orders.
        - Returns a $0.00 "Free Delivery" line when order_subtotal >= free threshold.
        - Returns a distance-based (quarter-rounded) or default-price line otherwise.
        - Delivery lines are never discounted and never taxable.
        """
        try:
            if (
                str(order.delivery_method).upper()
                != str(DeliveryMethod.DELIVERY).upper()
            ):
                return None

            delivery_address = getattr(order, "delivery_address", None)
            if not delivery_address:
                return None

            if tax_components is None:
                tax_components = cls.tax_components(order)
            free_threshold = current_settings().delivery.free_delivery_threshold
            is_taxable = current_settings().tax.delivery_taxable

            # Free delivery when item subtotal meets threshold
            if order_subtotal >= free_threshold:
                return {
                    "item_id": "delivery",
                    "name": f"Free Delivery (orders {format_money(free_threshold)} and above)",
                    "category_id": "delivery",
                    "option_id": "",
                    "option_name": "",
                    "quantity": 1,
                    "unit_price": decimal_2_places(Decimal("0.00")),
                    "subtotal": decimal_2_places(Decimal("0.00")),
                    "discounts": [],
                    "discounted_subtotal": decimal_2_places(Decimal("0.00")),
                    "is_taxable": False,
                    "tax": Decimal("0.00"),
                    "taxes": [],
                }

            delivery_line = await cls.create_delivery_line_item(delivery_address)

            delivery_line["option_id"] = ""
            delivery_line["option_name"] = ""
            delivery_line["category_id"] = "delivery"
            # Delivery lines are excluded from discount logic intentionally
            delivery_line["is_taxable"] = is_taxable
            cls.apply_tax(delivery_line, tax_components)

            return delivery_line

        except (TenantSettingsError, TaxRegionError):
            # A misconfigured tenant must fail the request, not silently drop
            # the delivery charge.
            raise
        except Exception as e:
            logger.error("Error building delivery line: %s", e, exc_info=True)
            return None

    @staticmethod
    async def is_delivery_address_in_area(delivery_address):
        """
        Returns True if the delivery address is within the serviceable area, False otherwise.
        """
        src_lat, src_lon = store_coordinates()
        dest_lat = delivery_address.get("latitude")
        dest_lon = delivery_address.get("longitude")
        # Treat empty strings as missing
        if not dest_lat or not dest_lon or dest_lat == "" or dest_lon == "":
            try:
                dest_lat, dest_lon = await geocode_address(delivery_address)
            except Exception as geo_err:
                logger.debug(
                    f"Geocoding failed in is_delivery_address_in_area (non-blocking): {geo_err}"
                )
                return False
        distance_km = haversine_distance(src_lat, src_lon, dest_lat, dest_lon)
        max_distance_km = delivery_pricing()["max_distance_km"]
        return distance_km <= max_distance_km

    # handing delivery line items
    @classmethod
    async def create_delivery_line_item(cls, delivery_address, order_total=0):
        """
        Create a delivery line item based on the delivery address and order total.
        Returns a dict with delivery details.
        """
        # If it's an Address object, convert to dict
        if hasattr(delivery_address, "to_dict"):
            delivery_address = delivery_address.to_dict()
        if not delivery_address or not isinstance(delivery_address, dict):
            raise ValueError("Invalid delivery address provided.")
        lat = delivery_address.get("latitude")
        lon = delivery_address.get("longitude")
        if not lat or not lon:
            try:
                lat, lon = await geocode_address(delivery_address)
                delivery_address["latitude"] = lat
                delivery_address["longitude"] = lon
            except Exception as geo_err:
                logger.debug(
                    f"Geocoding failed in create_delivery_line_item (non-blocking): {geo_err}"
                )

        logger.debug("Delivery Address in create_delivery_line_item: %s", delivery_address)
        # Only validate area if we have coordinates; skip check when geocoding unavailable
        has_coords = delivery_address.get("latitude") and delivery_address.get(
            "longitude"
        )
        if has_coords and not await cls.is_delivery_address_in_area(delivery_address):
            raise ValueError("Delivery address is outside the delivery area.")
        # Calculate delivery price
        delivery_price = await cls._calculate_delivery_price(delivery_address)

        return {
            "item_id": "delivery",
            "name": "Delivery Charge",
            "quantity": 1,
            "unit_price": decimal_2_places(delivery_price),
            "subtotal": decimal_2_places(delivery_price),
            "discounts": [],
            "discounted_subtotal": decimal_2_places(delivery_price),
        }

    @staticmethod
    async def _calculate_delivery_price(delivery_address, order_total=0):
        """
        Calculate delivery price based on distance from store (source) to delivery address.
        delivery_address: dict with at least 'latitude' and 'longitude' (or enough info to geocode).
        Returns the delivery price as a float.
        """
        # Store coordinates and pricing: the current tenant's settings
        src_lat, src_lon = store_coordinates()
        pricing = delivery_pricing()
        base_price = pricing["base_price"]
        per_km_price = pricing["per_km_price"]
        max_distance_km = pricing["max_distance_km"]
        free_threshold = pricing["free_delivery_threshold"]

        # Get destination coordinates, geocode if missing
        dest_lat = delivery_address.get("latitude")
        dest_lon = delivery_address.get("longitude")
        if not dest_lat or not dest_lon:
            try:
                dest_lat, dest_lon = await geocode_address(delivery_address)
            except Exception as geo_err:
                logger.debug(
                    f"Geocoding failed in _calculate_delivery_price (non-blocking): {geo_err}"
                )
                dest_lat, dest_lon = None, None

        # Fall back to default price when coordinates are unavailable (geocoding failed)
        if not dest_lat or not dest_lon:
            return round(float(pricing["default_price"]), 2)

        # Calculate distance
        distance_km = haversine_distance(src_lat, src_lon, dest_lat, dest_lon)

        # Calculate price
        if distance_km > max_distance_km:
            raise ValueError("Delivery address is outside the delivery area.")

        raw_price = base_price + (distance_km * per_km_price)
        # Round up to nearest $0.25 quarter
        return math.ceil(raw_price / 0.25) * 0.25

    # ----- Payment Summary -----
    @classmethod
    async def generate_payment_summary(cls, order, delivery_address=None):
        """
        Generate the full payment summary for an order, including:
        - All itemized items with associated discounts
        - Delivery line item (if applicable)
        - Tax line
        - Final total to pay

        Returns a dict:
        {
            "items": [...],  # itemized lines with discounts
            "delivery": {...} or None,
            "tax": Decimal,
            "subtotal": Decimal,
            "total": Decimal
        }
        """
        # 1. Get all items
        items = []
        for oi in order.orderItems:
            item = ItemDAO.get({"item_id": oi.item_id})
            if item:
                items.append(item)
        item_lines = await cls.itemized_lines(items)
        subtotal = sum(line["discounted_subtotal"] for line in item_lines)

        # 2. Delivery line (if applicable)
        delivery_line = None
        delivery_price = Decimal("0")
        if (
            getattr(order, "delivery_method", None) == DeliveryMethod.DELIVERY
            and delivery_address
        ):
            delivery_line = await cls.create_delivery_line_item(
                delivery_address.to_dict(), subtotal
            )
            delivery_price = delivery_line["discounted_subtotal"]

        # 3. Tax
        taxable_amount = subtotal + delivery_price
        tax = cls.calculate_tax(taxable_amount)

        # 4. Total
        total = taxable_amount + tax

        # 5. Assemble result
        result = {
            "items": item_lines,
            "delivery": delivery_line,
            "tax": tax,
            "subtotal": subtotal,
            "total": total,
        }
        return result

    @classmethod
    async def preview_order_summary(cls, order, delivery_address=None):
        """
        Returns a preview of the order summary (without persisting), including all calculations.
        """
        return await cls.generate_payment_summary(order, delivery_address)

    @classmethod
    async def recalculate_totals(cls, order, delivery_address=None):
        """
        Recalculate totals if items, discounts, or delivery details change.
        """
        return await cls.generate_payment_summary(order, delivery_address)

    @staticmethod
    def _customization_groups(item, option_id=None):
        """The groups an order line of this item may use, from the library
        (src/business_logic/catalog/customization_library.py). A plain dict item (no model) carries its groups inline."""
        if hasattr(item, "to_dict"):
            return CustomizationLibrary.groups_for(item, option_id)
        return item.get("customization_groups", [])

    @staticmethod
    def resolve_customization_price(option, customizations, item):
        base = Decimal(str(option.get("price", "0"))) if isinstance(option, dict) else Decimal(str(getattr(option, "price", "0")))
        if not customizations:
            return base
        modifier_total = Decimal("0.00")
        groups_by_id = {g["customization_group_id"]: g for g in OrderLogic._customization_groups(item)}
        for cg_entry in customizations:
            group = groups_by_id.get(cg_entry["customization_group_id"])
            if not group:
                continue
            choices_by_id = {c["choice_id"]: c for c in group.get("choices", [])}
            for sel in cg_entry.get("selections", []):
                choice = choices_by_id.get(sel["choice_id"])
                if choice:
                    modifier_total += Decimal(str(choice.get("price_modifier", "0"))) * int(sel["quantity"])
        return base + modifier_total

    @staticmethod
    def snapshot_customizations(customizations, item):
        if not customizations:
            return None
        groups_by_id = {g["customization_group_id"]: g for g in OrderLogic._customization_groups(item)}
        result = []
        for cg_entry in customizations:
            group = groups_by_id.get(cg_entry["customization_group_id"], {})
            choices_by_id = {c["choice_id"]: c for c in group.get("choices", [])}
            result.append({
                "customization_group_id": cg_entry["customization_group_id"],
                "group_name": group.get("name", ""),
                "selections": [
                    {
                        "choice_id": sel["choice_id"],
                        "choice_name": choices_by_id.get(sel["choice_id"], {}).get("name", ""),
                        "quantity": int(sel["quantity"]),
                    }
                    for sel in cg_entry.get("selections", [])
                ],
            })
        return result if result else None

    @staticmethod
    def validate_customizations(order_item_data, item):
        """
        Validates customizations on a single order item against its item master.
        Raises ValueError with HTTP-friendly messages on failure.
        Returns the validated customizations list (may be None).
        """
        item_dict = item.to_dict() if hasattr(item, "to_dict") else item
        item_name = item_dict.get("name", item_dict.get("item_id", ""))
        customization_groups = OrderLogic._customization_groups(item, order_item_data.get("option_id") or None)

        if not customization_groups:
            return order_item_data.get("customizations") or None

        submitted = order_item_data.get("customizations") or []
        submitted_by_group_id = {cg["customization_group_id"]: cg for cg in submitted}

        # Resolve selected option to find capacity
        option_id = order_item_data.get("option_id", "")
        selected_option = None
        for opt in item_dict.get("options", []):
            oid = opt.get("option_id") if isinstance(opt, dict) else getattr(opt, "option_id", None)
            if oid == option_id:
                selected_option = opt
                break

        active_groups = [g for g in customization_groups if g.get("status", "active") == "active"]

        for group in active_groups:
            group_id = group["customization_group_id"]
            group_name = group.get("name", group_id)
            is_required = group.get("is_required", True)
            if isinstance(is_required, str):
                is_required = is_required.lower() in ("true", "1", "yes")

            if is_required and group_id not in submitted_by_group_id:
                raise ValueError(
                    f"Missing required customization group: '{group_name}' for item '{item_name}'. "
                    "If the order was started before this group was added to the item, reopen the item and choose it, "
                    "or take the item off the order.")

        for cg_entry in submitted:
            group_id = cg_entry["customization_group_id"]
            group = next((g for g in customization_groups if g["customization_group_id"] == group_id), None)
            if not group or group.get("status", "active") != "active":
                raise ValueError(f"Unknown or inactive customization group '{group_id}' on item '{item_name}'")

            group_name = group.get("name", group_id)
            selections = cg_entry.get("selections", [])

            # Capacity check against the selected option
            capacity = None
            if selected_option:
                cap_val = selected_option.get("capacity") if isinstance(selected_option, dict) else getattr(selected_option, "capacity", None)
                if cap_val is not None:
                    try:
                        capacity = int(cap_val)
                    except (TypeError, ValueError):
                        capacity = None

            if capacity is not None:
                total_qty = sum(int(sel.get("quantity", 0)) for sel in selections)
                if total_qty != capacity:
                    raise ValueError(f"Customization '{group_name}' requires exactly {capacity} selections, got {total_qty}")

            choices_by_id = {c["choice_id"]: c for c in group.get("choices", [])}

            for sel in selections:
                choice_id = sel["choice_id"]
                choice = choices_by_id.get(choice_id)
                if not choice or choice.get("status", "active") != "active":
                    raise ValueError(f"Choice '{choice_id}' is unavailable in group '{group_name}'")
                q = int(sel.get("quantity", 1))
                if q < 1:
                    choice_name = choice.get("name", choice_id)
                    raise ValueError(f"Choice '{choice_name}' quantity must be at least 1 in '{group_name}'")
