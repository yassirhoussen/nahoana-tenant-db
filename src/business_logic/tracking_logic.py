"""What a customer may see about where their order is: the answer of GET /api/tracking/<order_id>."""
from src.models.constants import DeliveryMethod, OrderStatus

# The steps a customer follows, in order, for each way of getting the order. Deposit Received sits between
# Confirmed and Payment Received and is not a step of its own; Draft is before the first step.
COMMON = [OrderStatus.PLACED, OrderStatus.CONFIRMED, OrderStatus.PAYMENT_RECEIVED, OrderStatus.IN_PREPARATION]
FLOW = {
    DeliveryMethod.DELIVERY: COMMON + [OrderStatus.READY_FOR_DELIVERY, OrderStatus.IN_TRANSIT, OrderStatus.DELIVERED],
    DeliveryMethod.PICKUP: COMMON + [OrderStatus.READY_FOR_PICKUP, OrderStatus.COMPLETED],
}


def _rank(status):
    return OrderStatus.get_order_index(status) if status in OrderStatus._ORDER else -1


def steps_for(order) -> list:
    """[{status, state}] with state done | current | upcoming (all upcoming for a draft; none when canceled)."""
    if order.status == OrderStatus.CANCELED:
        return []
    flow = FLOW.get(order.delivery_method, FLOW[DeliveryMethod.DELIVERY])
    here = _rank(order.status)
    steps, current_set = [], False
    for status in flow:
        rank = _rank(status)
        if rank < here or (status == order.status and status in (OrderStatus.DELIVERED, OrderStatus.COMPLETED)):
            state = "done"
        elif not current_set and (rank >= here and here > _rank(OrderStatus.DRAFT)):
            state, current_set = "current", True
        else:
            state = "upcoming"
        steps.append({"status": status, "state": state})
    return steps


def tracking_view(order) -> dict:
    return {
        "order_id": order.order_id,
        "order_number": order.order_number,
        "status": order.status,
        "canceled": order.status == OrderStatus.CANCELED,
        "delivery_method": order.delivery_method,
        "delivery_date": order.delivery_date,
        "steps": steps_for(order),
        "updated_at": order.updated_at.isoformat() if hasattr(order.updated_at, "isoformat") else order.updated_at,
    }
