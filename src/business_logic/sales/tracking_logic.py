"""What a customer may see about where their order is: the answer of GET /api/tracking/<order_id>."""
from src.models.constants import DeliveryMethod, OrderStatus
from src.core.base_logic import BaseLogic
from src.business_logic.constants import COMMON, FLOW


class TrackingLogic(BaseLogic):
    """What a customer may see about where their order is."""

    @classmethod
    def _rank(cls, status):
        return OrderStatus.get_order_index(status) if status in OrderStatus._ORDER else -1

    @classmethod
    def steps_for(cls, order) -> list:
        """[{status, state}] with state done | current | upcoming (all upcoming for a draft; none when canceled)."""
        if order.status == OrderStatus.CANCELED:
            return []
        flow = FLOW.get(order.delivery_method, FLOW[DeliveryMethod.DELIVERY])
        here = cls._rank(order.status)
        steps, current_set = [], False
        for status in flow:
            rank = cls._rank(status)
            if rank < here or (status == order.status and status in (OrderStatus.DELIVERED, OrderStatus.COMPLETED)):
                state = "done"
            elif not current_set and (rank >= here and here > cls._rank(OrderStatus.DRAFT)):
                state, current_set = "current", True
            else:
                state = "upcoming"
            steps.append({"status": status, "state": state})
        return steps

    @classmethod
    def tracking_view(cls, order) -> dict:
        return {
            "order_id": order.order_id,
            "order_number": order.order_number,
            "status": order.status,
            "canceled": order.status == OrderStatus.CANCELED,
            "delivery_method": order.delivery_method,
            "delivery_date": order.delivery_date,
            "steps": cls.steps_for(order),
            "updated_at": order.updated_at.isoformat() if hasattr(order.updated_at, "isoformat") else order.updated_at,
        }
