"""
Physical stock counts (tenant feature `inventory`; docs/INVENTORY_STOCK_COUNT_REQUEST.md).

A count records WHO counted (`counted_by`), WHEN the counting was done (`counted_at`) and, per option, the quantity found against the
quantity the system held at that moment (`expected`). Every difference (`variance`) is a discrepancy that must be SIGNED OFF by a signed-in
person with a decision: write-off, lost, damaged, expired, theft (short); found, an unrecorded restock (over); or "the count was wrong".
The decision writes the matching StockMovement for the variance (same transaction as the count's line and its audit event), so the ledger
shows who decided, when, why, and which count it came from. A discrepancy nobody has decided stays open and the count stays `open`.

The adjustment is the VARIANCE, not "set the stock to the counted figure": sales that happened between counting and sign-off are kept.
"""
import logging
from datetime import datetime, timedelta

from src.config.tenant_settings import current_settings
from src.dao.catalog.item_dao import ItemDAO
from src.dao.inventory.stock_count_dao import StockCountDAO
from src.exceptions import Conflict, Forbidden, NotFound, RuleViolation, ValidationFailed
from src.models.constants import CountDecision, ErrorCode
from src.models.inventory.stock_count import StockCount, StockCountLine
from src.services import audit, metrics
from src.services.audit import AuditType
from src.core.base_logic import BaseLogic
from src.business_logic.inventory.inventory_logic import InventoryLogic
from src.business_logic.tenant.features import Features
from src.business_logic.constants import MAX_LINES

logger = logging.getLogger(__name__)


class StockCountLogic(BaseLogic):
    """Physical stock counts (tenant feature `inventory`; docs/INVENTORY_STOCK_COUNT_REQUEST.md)."""

    dao = StockCountDAO
    label = "Stock count"

    @classmethod
    def _when(cls, text):
        """`counted_at`: when the counting was done (may be earlier than the entry), never in the future."""
        if text in (None, ""):
            return datetime.now()
        try:
            when = datetime.fromisoformat(str(text))
        except ValueError:
            raise ValidationFailed("counted_at must be an ISO 8601 date-time") from None
        if when.tzinfo is not None:
            when = when.astimezone().replace(tzinfo=None)
        if when > datetime.now() + timedelta(minutes=5):
            raise ValidationFailed("counted_at cannot be in the future")
        return when

    @classmethod
    def create_count(cls, entries, note, counted_at, actor) -> StockCount:
        """Record a count: `entries` are `{item_id, option_id, counted}`. The system's figure is read now, per option."""
        Features.ensure_inventory()
        if not entries:
            raise ValidationFailed("a count needs at least one line")
        if len(entries) > MAX_LINES:
            raise ValidationFailed(f"a count has at most {MAX_LINES} lines")
        seen = set()
        for entry in entries:
            key = (entry["item_id"], entry["option_id"])
            if key in seen:
                raise ValidationFailed(f"option {entry['option_id']} is counted twice")
            seen.add(key)
        items = {i.item_id: i for i in ItemDAO.batch_get(sorted({e["item_id"] for e in entries}))}
        lines = []
        for entry in entries:
            item = items.get(entry["item_id"])
            option = item.option(entry["option_id"]) if item else None
            if option is None:
                raise NotFound(f"Item or option not found: {entry['item_id']} / {entry['option_id']}")
            if not option.track_inventory:
                raise RuleViolation(f"Stock is not tracked for {item.name} / {option.name}: turn on track_inventory before counting it")
            lines.append(StockCountLine(item_id=item.item_id, option_id=option.option_id, item_name=item.name, option_name=option.name,
                                        expected=option.quantity_on_hand or 0, counted=entry["counted"]))
        count = StockCount(note=note, counted_by=actor, counted_at=cls._when(counted_at), lines=lines)
        if not count.open_lines:
            count.closed_at = datetime.now()
        event = audit.build(AuditType.STOCK_COUNT_RECORDED, target_type="stock_count", target_id=count.count_id,
                            changes=[audit.change("lines", None, len(lines)), audit.change("lines_with_variance", None, sum(1 for l in lines if l.variance)),
                                     audit.change("counted_at", None, count.counted_at.isoformat())])
        StockCountDAO.save_with(count, audit.op(event))
        metrics.emit("StockCountRecorded")
        return count

    @classmethod
    def _validate(cls, count, resolutions):
        """Every resolution checked before any is written: the whole request is refused, or all of it is applied."""
        seen = set()
        for r in resolutions:
            key = (r["item_id"], r["option_id"])
            if key in seen:
                raise ValidationFailed(f"option {r['option_id']} is resolved twice in one request")
            seen.add(key)
            line = next((l for l in count.lines if (l.item_id, l.option_id) == key), None)
            if line is None:
                raise NotFound(f"Option {r['option_id']} is not in this count")
            if line.variance == 0:
                raise ValidationFailed(f"{line.item_name} / {line.option_name} matched: there is nothing to sign off")
            if line.decision:
                raise Conflict(f"{line.item_name} / {line.option_name} was already signed off ({line.decision})")
            allowed = CountDecision.SHORT if line.variance < 0 else CountDecision.OVER
            if r["decision"] not in allowed:
                kind = "short" if line.variance < 0 else "over"
                raise ValidationFailed(f"{line.item_name} / {line.option_name} is {kind} by {abs(line.variance)}: the decision must be one of {', '.join(allowed)}")

    @classmethod
    def resolve(cls, count_id, resolutions, caller) -> StockCount:
        """Sign off discrepancies. Needs a signed-in staff user (the record says who decided), and with `inventory.count_signoff_by_other` someone other than the counter."""
        Features.ensure_inventory()
        if not caller.is_staff or not getattr(caller.user, "user_id", None):
            raise Forbidden("Signing off a stock count needs a signed-in staff user: the record says who decided", error_code=ErrorCode.ROLE_FORBIDDEN)
        signer = caller.user.user_id
        count = StockCountDAO.get({"count_id": count_id}, consistent=True)
        if not count:
            raise NotFound("Stock count not found")
        if current_settings().inventory.count_signoff_by_other and signer == count.counted_by:
            raise Forbidden("This workspace needs a different person to sign off a count than the one who counted",
                            error_code=ErrorCode.ROLE_FORBIDDEN)
        if not resolutions:
            raise ValidationFailed("resolutions cannot be empty")
        cls._validate(count, resolutions)
        for r in resolutions:
            cls._apply_one(count_id, r, signer)
        return StockCountDAO.get({"count_id": count_id}, consistent=True)

    @classmethod
    def _apply_one(cls, count_id, r, signer) -> None:
        """One discrepancy: the movement, the count's line and the audit event in one transaction (retried if the count or the item moved)."""
        for _ in range(3):
            count = StockCountDAO.get({"count_id": count_id}, consistent=True)
            line = next(l for l in count.lines if (l.item_id, l.option_id) == (r["item_id"], r["option_id"]))
            if line.decision:
                raise Conflict(f"{line.item_name} / {line.option_name} was already signed off ({line.decision})")
            stored = count.updated_at.isoformat()
            note = r["note"].strip()

            def settle(movement_id):
                line.decision, line.decision_note, line.resolved_by, line.resolved_at = r["decision"], note, signer, datetime.now()
                line.movement_id = movement_id
                if not count.open_lines:
                    count.closed_at = datetime.now()
                count.updated_at = datetime.now()
                event = audit.build(AuditType.STOCK_COUNT_RESOLVED, target_type="stock_count", target_id=count_id,
                                    changes=[audit.change("option", None, f"{line.item_name} / {line.option_name}"),
                                             audit.change("variance", None, line.variance), audit.change("decision", None, r["decision"]),
                                             audit.change("note", None, note)])
                return [("put", StockCount, count, "updated_at = :expected", {":expected": stored}), audit.op(event)]

            try:
                if r["decision"] == CountDecision.COUNT_ERROR:
                    if StockCountDAO.save_if_unchanged(count, stored, settle(None)[1]) is None:
                        continue                # the count changed since we read it: look again
                else:
                    InventoryLogic.record(line.item_id, line.option_id, CountDecision.MOVEMENT[r["decision"]], line.variance, reason=note,
                                           user_id=signer, count_id=count_id, with_movement=lambda m: settle(m.movement_id))
                    StockCountDAO._after_write(count)
                metrics.emit("StockCountDiscrepancyResolved")
                return
            except RuntimeError:
                continue            # the count changed under us (another sign-off): read it again and look at the line
            except Conflict:
                continue
        raise Conflict("The stock count is changing too fast: try again")
