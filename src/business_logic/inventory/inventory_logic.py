"""
Stock per item option (tenant feature `inventory`; docs/INVENTORY_MANAGEMENT_REQUEST.md, design in docs/new/INVENTORY_MANAGEMENT_DESIGN.md).

An option with `track_inventory` has a StockMovement ledger: append-only rows of signed `delta`, each with the option's
`resulting_balance`. `ItemOption.quantity_on_hand` is a cache of that ledger, written in the SAME transaction as the row that
changes it, with the item saved only if nobody changed it since it was read (retried), so two sales of the last unit can't both
read the old count. Nothing but this module changes `quantity_on_hand`.

  record()        one movement (manual: restock / lost / damaged / expired / adjustment; automatic: sale / return)
  sync_order()    makes the ledger say what an order now holds: sale rows for what it took, return rows for what it gave back
                  (a line removed or reduced, the order Canceled). Idempotent, so every place that saves an order just calls it
  check_stock()   with `inventory.block_on_insufficient_stock`, refuses an order that asks for more than is on hand (409)
  prepare_options() / flush_seeds()  the item form's side: tracking is turned on with an opening count, never a free `quantity_on_hand`

A failure to write stock never fails or rolls back an order (the order is already saved): sync_order() logs it and emits the
`InventorySyncFailed` metric. An `is_available: false` item is a separate, ledger-free switch (item_logic / order_service).
"""
import html
import logging
from collections import defaultdict

from src.config.tenant_settings import current_settings
from src.dao.catalog.item_dao import ItemDAO
from src.dao.inventory.stock_movement_dao import StockMovementDAO
from src.exceptions import NhBaseException, Conflict, NotFound, RuleViolation, ValidationFailed
from src.models.constants import ErrorCode, OrderStatus, StockMovementType
from src.models.catalog.item import ItemOption
from src.models.inventory.stock_movement import StockMovement
from src.services import metrics
from src.utils.utils import normalize_bool, safe_int
from src.core.base_logic import BaseLogic
from src.business_logic.tenant.features import Features
from src.business_logic.constants import RETRIES, NOT_ITEMS

logger = logging.getLogger(__name__)


# ----- one movement -------------------------------------------------------------------------------------------------


class InventoryLogic(BaseLogic):
    """Stock per item option (tenant feature `inventory`; docs/INVENTORY_MANAGEMENT_REQUEST.md, design in docs/new/INVENTORY_MANAGEMENT_DESIGN.md)."""

    @classmethod
    def _check_movement(cls, movement_type, delta, reason, order_id, user_id):
        if movement_type not in StockMovementType.ALL:
            raise ValidationFailed(f"movement_type must be one of: {', '.join(StockMovementType.ALL)}")
        if not isinstance(delta, int) or isinstance(delta, bool) or delta == 0:
            raise ValidationFailed("delta must be a whole number other than zero")
        if movement_type in StockMovementType.OUT and delta > 0:
            raise ValidationFailed(f"a {movement_type} takes stock out: delta must be negative")
        if movement_type in StockMovementType.IN and delta < 0:
            raise ValidationFailed(f"a {movement_type} puts stock in: delta must be positive")
        if movement_type in StockMovementType.NEEDS_REASON and not (reason or "").strip():
            raise ValidationFailed(f"a reason is required for {movement_type}")
        if bool(order_id) == bool(user_id):
            raise ValidationFailed("a movement carries an order_id (sale, return) or a user_id (manual), never both and never neither")

    @classmethod
    def record(cls, item_id, option_id, movement_type, delta, *, reason=None, order_id=None, user_id=None, enforce_block=False,
               count_id=None, with_movement=None, refuse_negative=False):
        """
        Write one movement and update the option's quantity_on_hand atomically. Returns (movement, quantity_on_hand,
        low_stock_alert_triggered). The ledger never refuses a negative balance (it records what happened); `enforce_block`
        (an order pre-flight only) refuses a sale that would take the count below zero when the tenant blocks on insufficient stock:
        the check runs on the count read for this very write, which is saved only if still unchanged, so it is atomic.
        `refuse_negative` (a manual movement typed in by staff) refuses any stock-out that would take the count below zero: you cannot
        lose, damage or write off what is not on hand (409 INSUFFICIENT_STOCK), whatever the tenant's blocking setting.
        `with_movement(movement)`, when given, returns the transaction op (or a list of them) written together with the movement (a stock
        count's sign-off saves the count's line and its audit event in the same transaction); it is called again on every retry.
        """
        Features.ensure_inventory()
        cls._check_movement(movement_type, delta, reason, order_id, user_id)
        for _ in range(RETRIES):
            item = ItemDAO.get({"item_id": item_id}, consistent=True)
            if not item:
                raise NotFound("Item not found")
            option = item.option(option_id)
            if option is None:
                raise NotFound("Option not found")
            if not option.track_inventory:
                raise RuleViolation("Stock is not tracked for this option: turn on track_inventory first", error_code=ErrorCode.VALIDATION_FAILED)
            before = option.quantity_on_hand or 0
            after = before + delta
            if (enforce_block or (refuse_negative and delta < 0)) and after < 0:
                raise NhBaseException(f"Not enough stock for {option.name or option_id}: {before} on hand", 409, ErrorCode.INSUFFICIENT_STOCK,
                               data={"short": [{"item_id": item_id, "option_id": option_id, "option_name": option.name,
                                                "requested_more": -delta, "on_hand": before}]})
            option.quantity_on_hand = after
            movement = StockMovement(item_id=item_id, option_id=option_id, movement_type=movement_type, delta=delta,
                                     resulting_balance=after, reason=(reason or "").strip() or None, order_id=order_id, user_id=user_id, count_id=count_id)
            stored = item.updated_at.isoformat()
            ops = [("put", StockMovement, movement, None)]
            if with_movement is not None:
                more = with_movement(movement)
                ops.extend(more if isinstance(more, list) else [more])
            if ItemDAO.save_if_unchanged(item, stored, *ops) is not None:
                triggered = cls._crossed(option, before, after)
                if triggered:
                    cls._alert(item, option, after)
                return movement, after, triggered
        raise Conflict("The stock count is changing too fast: try again")

    @classmethod
    def _crossed(cls, option, before, after) -> bool:
        """Edge-triggered: only the move from above the threshold to at or below it, so a sale while already low does not alert again."""
        threshold = option.low_stock_threshold
        return threshold is not None and before > threshold >= after

    @classmethod
    def _alert(cls, item, option, on_hand) -> None:
        """The low-stock email, when the tenant turned alerts on; fire-and-forget (a failure is logged, never raised)."""
        metrics.emit("LowStockCrossed")
        try:
            settings = current_settings()
            if not settings.inventory.low_stock_alerts:
                return
            from src.services.email_service import EmailService
            to = settings.inventory.alert_email or settings.internal_orders_email()
            name = f"{item.name} / {option.name}" if option.name else item.name
            text = (f"{name} is low on stock: {on_hand} left (alert level {option.low_stock_threshold}).\n"
                    f"Item {item.item_id}, option {option.option_id}.\n")
            body = f"<p><strong>{html.escape(str(name))}</strong> is low on stock: <strong>{on_hand}</strong> left (alert level {option.low_stock_threshold}).</p>"
            EmailService().send_email(to_address=to, subject=f"[{settings.store.name}] Low stock: {name}", body_text=text, body_html=body)
        except Exception as e:  # noqa: BLE001
            logger.error("Low-stock email failed (non-blocking) for %s/%s: %s", item.item_id, option.option_id, e)

    # ----- reads --------------------------------------------------------------------------------------------------------

    @classmethod
    def low_stock(cls) -> list:
        """Every tracked option with a threshold whose count is at or below it."""
        out = []
        for item in ItemDAO.scan_cached():
            if item.status == "deleted":
                continue
            for option in item.options:
                if option.track_inventory and option.low_stock_threshold is not None and (option.quantity_on_hand or 0) <= option.low_stock_threshold:
                    out.append({"item_id": item.item_id, "item_name": item.name, "option_id": option.option_id, "option_name": option.name,
                                "quantity_on_hand": option.quantity_on_hand or 0, "low_stock_threshold": option.low_stock_threshold})
        return sorted(out, key=lambda r: (r["quantity_on_hand"] - r["low_stock_threshold"], str(r["item_name"])))

    # ----- orders -------------------------------------------------------------------------------------------------------

    @classmethod
    def _wanted(cls, items, order_status=None) -> dict:
        """{(item_id, option_id): quantity} an order's lines hold; nothing once the order is Canceled. Lines without an option hold no stock."""
        if order_status == OrderStatus.CANCELED:
            return {}
        wanted = defaultdict(int)
        for line in items or []:
            if line.item_id in NOT_ITEMS or not getattr(line, "option_id", None):
                continue
            wanted[(line.item_id, line.option_id)] += safe_int(line.quantity)
        return dict(wanted)

    @classmethod
    def _sold(cls, order_id) -> dict:
        """{(item_id, option_id): units the ledger says this order holds}: what its sale rows took less what its return rows gave back."""
        sold = defaultdict(int)
        for row in StockMovementDAO.by_order(order_id) if order_id else []:
            sold[(row.item_id, row.option_id)] -= row.delta
        return dict(sold)

    @classmethod
    def _tracked(cls, keys) -> dict:
        """{(item_id, option_id): ItemOption} for the keys whose option exists and is tracked."""
        items = {i.item_id: i for i in ItemDAO.batch_get(sorted({k[0] for k in keys}))}
        found = {}
        for item_id, option_id in keys:
            option = items[item_id].option(option_id) if item_id in items else None
            if option is not None and option.track_inventory:
                found[(item_id, option_id)] = option
        return found

    @classmethod
    def check_stock(cls, order_id, items) -> None:
        """Pre-flight for an order write: with block_on_insufficient_stock, more than is on hand is a 409 INSUFFICIENT_STOCK (data.short)."""
        if not Features.feature_enabled("inventory") or not current_settings().inventory.block_on_insufficient_stock:
            return
        wanted, sold = cls._wanted(items), cls._sold(order_id)
        more = {k: q - sold.get(k, 0) for k, q in wanted.items() if q - sold.get(k, 0) > 0}
        short = []
        for key, option in cls._tracked(more).items():
            on_hand = option.quantity_on_hand or 0
            if more[key] > on_hand:
                short.append({"item_id": key[0], "option_id": key[1], "option_name": option.name, "requested_more": more[key], "on_hand": on_hand})
        if short:
            raise NhBaseException("Not enough stock for " + ", ".join(f"{s['option_name'] or s['option_id']} ({s['on_hand']} left)" for s in short),
                           409, ErrorCode.INSUFFICIENT_STOCK, data={"short": short})

    @classmethod
    def _apply(cls, order_id, wanted, *, enforce_block=False, problems=None) -> None:
        """
        Write the sale / return rows that bring the ledger from what `order_id` holds to `wanted`. With `problems` (a list) a row that fails
        is reported there and the rest still go; without it the first failure is raised. With `enforce_block` a sale that would take the
        count below zero is refused atomically (409 INSUFFICIENT_STOCK).
        """
        sold = cls._sold(order_id)
        keys = sorted(set(wanted) | set(sold))
        tracked = cls._tracked(keys)
        for key in keys:
            if key not in tracked:
                continue           # not tracked (any more): no stock to move
            diff = wanted.get(key, 0) - sold.get(key, 0)
            if diff == 0:
                continue
            try:
                cls.record(key[0], key[1], StockMovementType.SALE if diff > 0 else StockMovementType.RETURN, -diff, order_id=order_id,
                       enforce_block=enforce_block and diff > 0)
            except Exception as e:  # noqa: BLE001
                if problems is None:
                    raise
                problems.append({"item_id": key[0], "option_id": key[1], "error": str(e)})
                logger.error("stock sync failed for order %s, %s/%s: %s", order_id, key[0], key[1], e, exc_info=True)

    @classmethod
    def sync_order(cls, order) -> list:
        """
        Make the ledger say what `order` now holds. Call it after any save of the order. Returns the problems it met (each also logged
        and counted); never raises, because the order is already saved and rolling back across two writes is the bigger hazard.
        """
        if not Features.feature_enabled("inventory"):
            return []
        problems = []
        try:
            cls._apply(order.order_id, cls._wanted(order.orderItems, order.status), problems=problems)
        except Exception as e:  # noqa: BLE001
            problems.append({"error": str(e)})
            logger.error("stock sync failed for order %s: %s", order.order_id, e, exc_info=True)
        if problems:
            metrics.emit("InventorySyncFailed")
        return problems

    @classmethod
    def _blocking(cls) -> bool:
        return Features.feature_enabled("inventory") and bool(current_settings().inventory.block_on_insufficient_stock)

    @classmethod
    def reserve(cls, order, previous=None) -> None:
        """
        With `inventory.block_on_insufficient_stock`, take the order's stock BEFORE the order is saved, each unit check atomic with its write
        (409 INSUFFICIENT_STOCK when the count would go below zero). `previous` is `(items, status)` the order is stored with, None for a
        new order. If anything is refused the ledger is put back to `previous` and the error is raised; if the order save then fails,
        the caller calls `release()`. Without blocking this does nothing: the post-save `sync_order` does the work. Two orders racing for
        the last unit: the second one's write sees the first's count and is refused.
        """
        if not cls._blocking():
            return
        cls.check_stock(order.order_id, order.orderItems)           # the friendly message: every short line at once (not the guard)
        try:
            cls._apply(order.order_id, cls._wanted(order.orderItems, order.status), enforce_block=True)
        except Exception:
            cls.release(order.order_id, previous)
            raise

    @classmethod
    def release(cls, order_id, previous=None) -> None:
        """Put the ledger back to what the order was stored with (`(items, status)`), or to nothing for an order that was never saved."""
        if not cls._blocking():
            return
        try:
            cls._apply(order_id, cls._wanted(*previous) if previous else {})
        except Exception as e:  # noqa: BLE001
            logger.error("could not put stock back for order %s: %s", order_id, e, exc_info=True)
            metrics.emit("InventorySyncFailed")

    @classmethod
    def holds_stock(cls, order_id) -> int:
        """Units of tracked stock the ledger says this order holds."""
        return sum(q for q in cls._sold(order_id).values() if q > 0)

    # ----- the item form: turning tracking on needs an opening count -------------------------------------------------------

    @classmethod
    def prepare_options(cls, before, raw_options):
        """
        Called with the item's options before an update and the raw `options` list the caller sent. Strips `initial_quantity`
        and refuses a changed `quantity_on_hand` (it only moves through movements; the console's echo of the current value is fine).
        Returns {option_id: initial_quantity} for the options newly tracked, which `finish_options` and `flush_seeds` complete.
        """
        old = {o.option_id: o for o in before or []}
        seeds = {}
        for raw in raw_options or []:
            if not isinstance(raw, dict):
                continue
            initial = raw.pop("initial_quantity", None)
            previous = old.get(raw.get("option_id"))
            sent = raw.pop("quantity_on_hand", None)
            if sent not in (None, "") and (previous is None or safe_int(sent) != previous.quantity_on_hand):
                raise ValidationFailed("quantity_on_hand cannot be set directly: record a stock movement (POST .../stock-movements)")
            wants = normalize_bool(raw["track_inventory"], False) if "track_inventory" in raw else bool(previous and previous.track_inventory)
            was = bool(previous and previous.track_inventory)
            if wants and not was:
                Features.ensure_inventory()
                try:
                    count = int(str(initial)) if initial not in (None, "") else None
                except ValueError:
                    count = None
                if count is None or count < 0:
                    raise ValidationFailed("initial_quantity (the opening stock count, 0 or more) is required when stock tracking is turned on")
                if not raw.get("option_id"):
                    raw["option_id"] = ItemOption().option_id        # the id must exist now: the opening movement points at it
                seeds[raw["option_id"]] = count
        return seeds

    @classmethod
    def finish_options(cls, item, before) -> None:
        """After the options were rebuilt from the request: keep every stored count, and clear it where tracking was turned off."""
        old = {o.option_id: o for o in before or []}
        for option in item.options:
            previous = old.get(option.option_id)
            if not option.track_inventory:
                option.quantity_on_hand = None
            elif previous is not None and previous.track_inventory:
                option.quantity_on_hand = previous.quantity_on_hand
            else:
                option.quantity_on_hand = None           # newly tracked: the opening movement sets it

    @classmethod
    def flush_seeds(cls, item_id, seeds, user_id) -> None:
        """Write the opening-count movements of the options just made tracked (after the item is saved)."""
        for option_id, count in (seeds or {}).items():
            try:
                cls.record(item_id, option_id, StockMovementType.ADJUSTMENT, count, reason="Opening stock count", user_id=user_id) if count else cls._open_empty(item_id, option_id, user_id)
            except Exception as e:  # noqa: BLE001
                logger.error("opening stock count failed for %s/%s: %s", item_id, option_id, e, exc_info=True)
                metrics.emit("InventorySyncFailed")

    @classmethod
    def _open_empty(cls, item_id, option_id, user_id) -> None:
        """A tracked option opened at 0 has no delta to write: start its count at 0 (a zero row would be refused as meaningless)."""
        for _ in range(RETRIES):
            item = ItemDAO.get({"item_id": item_id}, consistent=True)
            option = item.option(option_id) if item else None
            if option is None or option.quantity_on_hand is not None:
                return
            option.quantity_on_hand = 0
            if ItemDAO.save_if_unchanged(item, item.updated_at.isoformat()) is not None:
                return
