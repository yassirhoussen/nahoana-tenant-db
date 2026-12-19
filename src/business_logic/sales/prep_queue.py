"""
The kitchen view (feature `order_board`): the day's orders in production order, and the kitchen's own progress marker.

`Order.prep_status` (pending, in_prep, ready) is deliberately separate from `Order.status`, so the people on the production floor can
mark progress without the access to move an order through its sales flow (a VIEWER can). Moving `prep_status` never changes `status`.
"""
from collections import Counter

from src.business_logic.inventory import inventory_logic
from src.dao.catalog.item_dao import ItemDAO
from src.dao.sales.order_dao import OrderDAO
from src.exceptions import Conflict, ValidationFailed
from src.models.constants import DeliveryMethod, PrepStatus
from src.services.audit import AuditType
from src.utils.tenant_time import tenant_today
from src.core.base_logic import BaseLogic
from src.business_logic.sales.order_service import OrderService
from src.business_logic.constants import QUEUE_STATUSES


class PrepQueue(BaseLogic):
    """The kitchen view (feature `order_board`)."""

    @classmethod
    def _lines(cls, order, items):
        """One kitchen line per order line: what to make, how many, and the customer's flavour selections."""
        lines = []
        for line in order.orderItems:
            if line.item_id in inventory_logic.NOT_ITEMS:        # the tip and the ad-hoc discount are not production
                continue
            item = items.get(line.item_id)
            option = item.option(line.option_id) if item and line.option_id else None
            lines.append({
                "item_id": line.item_id, "name": item.name if item else line.item_id, "option_id": line.option_id or None,
                "option_name": option.name if option else None, "quantity": line.quantity,
                "customizations": [{"group_name": c.group_name, "summary": c.summary()} for c in (line.customizations or [])],
            })
        return lines

    @classmethod
    def queue(cls, day=None, delivery_method=None, prep_status=None) -> dict:
        """
        The orders due on `day` (default: today in the tenant's time zone), earliest first, with what to make. `delivery_method`
        (`pickup` / `delivery`) and `prep_status` narrow it. `counts` is the kitchen's progress across the whole day, before the
        `prep_status` filter, so a screen can show "3 pending, 2 in prep, 5 ready" next to the filtered list.
        """
        day = day or tenant_today().isoformat()
        if prep_status and prep_status not in PrepStatus.ALL:
            raise ValidationFailed(f"prep_status must be one of: {', '.join(PrepStatus.ALL)}")
        wanted = (delivery_method or "").strip().lower()
        if wanted and wanted not in ("pickup", "delivery"):
            raise ValidationFailed("delivery_method must be pickup or delivery")
        due = [o for o in OrderDAO.find_by_delivery_date_range(day, day + "\uffff")
               if o.status in QUEUE_STATUSES and (o.delivery_date or "")[:10] == day]
        if wanted:
            due = [o for o in due if (o.delivery_method or "").lower().startswith(wanted)]
        due.sort(key=lambda o: (o.delivery_date or "", o.order_number or ""))
        counts = Counter(o.prep_status for o in due)
        shown = [o for o in due if not prep_status or o.prep_status == prep_status]
        item_ids = {line.item_id for o in shown for line in o.orderItems}
        items = {i.item_id: i for i in (ItemDAO.batch_get([{"item_id": i} for i in item_ids]) if item_ids else [])}
        names = OrderService.client_names(shown)
        return {
            "date": day,
            "counts": {s: counts.get(s, 0) for s in PrepStatus.ALL},
            "orders": [{
                "order_id": o.order_id, "order_number": o.order_number, "client_name": names.get(o.client_id, ""),
                "delivery_method": o.delivery_method, "delivery_date": o.delivery_date, "delivery_note": o.delivery_note,
                "status": o.status, "prep_status": o.prep_status, "items": cls._lines(o, items),
            } for o in shown],
        }

    @classmethod
    def set_prep_status(cls, order, new_status):
        """Move the kitchen marker. Any of the three values (a mis-tap can be undone); refused once the order is out of the kitchen's hands."""
        if new_status not in PrepStatus.ALL:
            raise ValidationFailed(f"prep_status must be one of: {', '.join(PrepStatus.ALL)}")
        if order.status not in QUEUE_STATUSES:
            raise Conflict(f"An order in status {order.status} is not in the prep queue")
        before = OrderService.audit_snapshot(order)
        if order.prep_status == new_status:
            return order
        order.prep_status = new_status
        from datetime import datetime
        order.updated_at = datetime.now()
        OrderService.save_audited(order, AuditType.ORDER_PREP_STATUS_CHANGED, before)
        return order
