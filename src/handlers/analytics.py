import json
from quart import Blueprint, request
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
from src.dao.user_dao import UserDAO
from src.models.user import User
from src.dao.item_dao import ItemDAO
from src.dao.invoice_dao import InvoiceDAO
from src.dao.payment_dao import PaymentDAO
from src.dao.client_dao import ClientDAO
from src.utils.response import success_response, error_response
from src.models.constants import OrderStatus, InvoiceStatus, PaymentSource
from src.dao.order_dao import OrderDAO
from src.models.order import Order
from src.models.item import Item
from src.models.address import Address
from src.services.dynamodb_service import get_table
from src.utils.filters import filter_and_stats
from src.utils.utils import decimal_to_float, safe_decimal, safe_int
import logging
logger = logging.getLogger(__name__)

# Define the blueprint for analytics managemen
# This will handle all category-related endpoints
# The blueprint will be registered in the main app file
# with the prefix '/api/stats'
analytics = Blueprint('analytics', __name__)


# --- Helper for relative date parsing ---
def parse_relative(relative):
    if not relative:
        return None, None
    today = datetime.today().date()
    if relative.startswith("last_"):
        parts = relative.split("_")
        if len(parts) == 3 and parts[2] in ("days", "months"):
            n = int(parts[1])
            if parts[2] == "days":
                return today - timedelta(days=n), today
            elif parts[2] == "months":
                # Approximate months as 30 days
                return today - timedelta(days=n*30), today
    return None, None

def parse_period(period):
    #  Query params:
    #     filter_type: month, last_30_days, day, hour, weekday_last_week, trimester, semester, month_range, season, range
    #     filter_value: depends on filter_type (see filter_and_stats doc)
    #     year: for season/trimester/semester/month_range
    #     start: YYYY-MM-DD (for range)
    #     end: YYYY-MM-DD (for range)
    pass
    
def _period_label(dt, period):
    """Return the bucketing label for a datetime given the requested period."""
    if period == "hourly":
        return dt.strftime("%Y-%m-%dT%H")
    if period == "daily":
        return dt.strftime("%Y-%m-%d")
    if period == "weekly":
        # ISO week: YYYY-Www
        return f"{dt.year}-W{dt.isocalendar()[1]:02d}"
    if period == "monthly":
        return dt.strftime("%Y-%m")
    return dt.strftime("%Y-%m-%d")


@analytics.route('/dashboard', methods=['GET'])
async def dashboard_stats():
    """
    Aggregate all key dashboard stats in a single API call.

    Optional query param:
        ?period=hourly|daily|weekly|monthly

    When ?period is supplied the response includes an extra field:
        revenue_by_period: [{ label, revenue, order_count }, ...]
    """
    try:
        period = request.args.get("period")
        valid_periods = {"hourly", "daily", "weekly", "monthly"}
        if period and period not in valid_periods:
            return await error_response(
                f"Invalid period '{period}'. Valid values: {', '.join(sorted(valid_periods))}",
                400,
            )

        # Scan all data sources in parallel-friendly sequence
        orders = OrderDAO.scan()
        items = ItemDAO.scan()
        invoices = InvoiceDAO.scan()
        clients = ClientDAO.scan()

        # --- Core counts ---
        total_orders = len(orders)
        total_items = len(items)
        # Count unique active clients (exclude merged)
        total_clients = sum(
            1 for c in clients if getattr(c, "status", "") != "merged"
        )

        # --- Total revenue: sum of total_before_charge on Paid invoices ---
        total_revenue = sum(
            Decimal(str(inv.total_before_charge or 0))
            for inv in invoices
            if str(getattr(inv, "status", "")).strip() == InvoiceStatus.PAID
            and inv.total_before_charge is not None
        )

        # --- Order status counts (exact status strings) ---
        all_statuses = [
            OrderStatus.DRAFT, OrderStatus.PLACED, OrderStatus.CONFIRMED,
            OrderStatus.DEPOSIT_RECEIVED,
            OrderStatus.PAYMENT_RECEIVED, OrderStatus.IN_PREPARATION,
            OrderStatus.READY_FOR_PICKUP, OrderStatus.READY_FOR_DELIVERY,
            OrderStatus.IN_TRANSIT, OrderStatus.DELIVERED, OrderStatus.COMPLETED,
            OrderStatus.CANCELED,
        ]
        status_counts = {s: 0 for s in all_statuses}
        for order in orders:
            s = getattr(order, "status", None)
            if s in status_counts:
                status_counts[s] += 1
            elif s:
                status_counts[s] = status_counts.get(s, 0) + 1

        # --- Revenue recognition: sum of total_before_charge grouped by invoice status ---
        all_invoice_statuses = [
            InvoiceStatus.DRAFT, InvoiceStatus.PENDING, InvoiceStatus.SENT,
            InvoiceStatus.PAID, InvoiceStatus.OVERDUE,
            InvoiceStatus.CANCELLED, InvoiceStatus.REFUNDED,
        ]
        revenue_recognition = {s: Decimal("0.00") for s in all_invoice_statuses}
        for inv in invoices:
            inv_status = str(getattr(inv, "status", "")).strip()
            amount = Decimal(str(inv.total_before_charge or 0))
            if inv_status in revenue_recognition:
                revenue_recognition[inv_status] += amount

        # --- Top selling items (by quantity across all non-cancelled orders) ---
        item_sales = defaultdict(int)
        item_id_to_name = {item.item_id: item.name for item in items}
        excluded_statuses = {OrderStatus.CANCELED}
        for order in orders:
            if getattr(order, "status", "") in excluded_statuses:
                continue
            for oi in order.orderItems:
                item_sales[oi.item_id] += safe_int(oi.quantity)
        top_items_sorted = sorted(item_sales.items(), key=lambda x: x[1], reverse=True)[:5]
        top_items_list = [
            {"name": item_id_to_name.get(iid, iid), "sold": sold}
            for iid, sold in top_items_sorted
        ]

        # --- Recent orders (last 10, with client name resolved) ---
        client_map = {c.client_id: c for c in clients}
        recent_orders = sorted(
            orders, key=lambda o: o.created_at or datetime.min, reverse=True
        )[:10]
        recent_orders_list = []
        for o in recent_orders:
            client = client_map.get(o.client_id)
            if client:
                client_name = f"{getattr(client, 'first_name', '')} {getattr(client, 'last_name', '')}".strip()
            else:
                client_name = o.client_id
            # Use total_before_charge from matching paid invoice if available, else item subtotal
            order_invoice = next(
                (inv for inv in invoices if inv.order_id == o.order_id), None
            )
            order_total = (
                Decimal(str(order_invoice.total_before_charge or 0))
                if order_invoice and order_invoice.total_before_charge
                else sum(
                    Decimal(str(oi.price or 0)) * safe_int(oi.quantity)
                    for oi in o.orderItems
                )
            )
            recent_orders_list.append({
                "order_id": o.order_id,
                "client_name": client_name,
                "status": o.status,
                "total": float(round(order_total, 2)),
                "created_at": o.created_at.strftime("%Y-%m-%d") if o.created_at else None,
            })

        result = {
            "total_orders": total_orders,
            "total_revenue": float(round(total_revenue, 2)),
            "total_clients": total_clients,
            "total_items": total_items,
            "order_status_counts": status_counts,
            "revenue_recognition": {
                k: float(round(v, 2)) for k, v in revenue_recognition.items()
            },
            "top_items": top_items_list,
            "recent_orders": recent_orders_list,
        }

        if period:
            # Build revenue_by_period breakdown from Paid invoices
            buckets = {}
            for inv in invoices:
                if str(getattr(inv, "status", "")).strip() != InvoiceStatus.PAID:
                    continue
                ts = getattr(inv, "created_at", None)
                if not ts:
                    continue
                label = _period_label(ts, period)
                amount = float(Decimal(str(inv.total_before_charge or 0)))
                if label not in buckets:
                    buckets[label] = {"revenue": 0.0, "order_count": 0}
                buckets[label]["revenue"] += amount
                buckets[label]["order_count"] += 1

            result["period"] = period
            result["revenue_by_period"] = [
                {
                    "label": label,
                    "revenue": f"{data['revenue']:.2f}",
                    "order_count": data["order_count"],
                }
                for label, data in sorted(buckets.items())
            ]

        return await success_response("Dashboard stats", result)
    except Exception as e:
        logger.error(f"Error getting dashboard stats: {str(e)}")
        import traceback; traceback.print_exc()
        return await error_response(f"Error getting dashboard stats: {str(e)}", status_code=500)


@analytics.route('/revenue', methods=['GET'])
async def revenue_trend():
    """
    GET /api/stats/revenue?period=<daily|weekly|monthly|yearly>

    Revenue trend over time based on Paid invoices (total_before_charge).

    - daily:   last 24 hours by hour          label = "09:00"
    - weekly:  last 7 days by weekday         label = "Mon", "Tue" …
    - monthly: last 12 months by month        label = "Jan 2026"
    - yearly:  last 5 calendar years by year  label = "2022", "2023" …
    """
    try:
        period = request.args.get("period", "").lower()
        valid = {"daily", "weekly", "monthly", "yearly"}
        if period not in valid:
            return await error_response(
                f"Invalid period '{period}'. Valid values: {', '.join(sorted(valid))}", 400
            )

        now = datetime.now()
        invoices = InvoiceDAO.scan()

        # Only Paid invoices contribute to recognised revenue
        paid_invoices = [
            inv for inv in invoices
            if str(getattr(inv, "status", "")).strip() == InvoiceStatus.PAID
            and inv.total_before_charge is not None
            and getattr(inv, "created_at", None)
        ]

        if period == "daily":
            # Last 24 hours, bucketed by hour label "HH:00"
            cutoff = now - timedelta(hours=24)
            buckets = {f"{h:02d}:00": Decimal("0.00") for h in range(24)}
            for inv in paid_invoices:
                if inv.created_at >= cutoff:
                    label = inv.created_at.strftime("%H:00")
                    buckets[label] += Decimal(str(inv.total_before_charge))
            # Return hours in chronological order starting from the hour after now
            start_hour = (now.hour + 1) % 24
            ordered = []
            for i in range(24):
                h = (start_hour + i) % 24
                label = f"{h:02d}:00"
                ordered.append({"label": label, "amount": float(round(buckets[label], 2))})
            data = ordered

        elif period == "weekly":
            # Last 7 days, bucketed by weekday name
            day_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
            cutoff = (now - timedelta(days=6)).replace(hour=0, minute=0, second=0, microsecond=0)
            # Build ordered list: 7 days ending today
            buckets = {}
            for i in range(6, -1, -1):
                d = (now - timedelta(days=i)).date()
                label = d.strftime("%a")  # "Mon", "Tue" …
                buckets[d.isoformat()] = {"label": label, "amount": Decimal("0.00")}
            for inv in paid_invoices:
                if inv.created_at >= cutoff:
                    key = inv.created_at.date().isoformat()
                    if key in buckets:
                        buckets[key]["amount"] += Decimal(str(inv.total_before_charge))
            data = [
                {"label": v["label"], "amount": float(round(v["amount"], 2))}
                for v in buckets.values()
            ]

        elif period == "monthly":
            # Last 12 months, bucketed by "Mon YYYY"
            buckets = {}
            for i in range(11, -1, -1):
                # Step back i months from current month
                month_date = now.replace(day=1) - timedelta(days=i * 30)
                key = month_date.strftime("%Y-%m")
                label = month_date.strftime("%b %Y")  # "Jan 2026"
                buckets[key] = {"label": label, "amount": Decimal("0.00")}
            cutoff = datetime(now.year, now.month, 1) - timedelta(days=11 * 30)
            for inv in paid_invoices:
                key = inv.created_at.strftime("%Y-%m")
                if key in buckets:
                    buckets[key]["amount"] += Decimal(str(inv.total_before_charge))
            data = [
                {"label": v["label"], "amount": float(round(v["amount"], 2))}
                for v in buckets.values()
            ]

        else:  # yearly
            # Last 5 calendar years
            current_year = now.year
            buckets = {
                str(y): Decimal("0.00")
                for y in range(current_year - 4, current_year + 1)
            }
            for inv in paid_invoices:
                key = str(inv.created_at.year)
                if key in buckets:
                    buckets[key] += Decimal(str(inv.total_before_charge))
            data = [
                {"label": year, "amount": float(round(amount, 2))}
                for year, amount in buckets.items()
            ]

        return await success_response("Revenue trend", data)
    except Exception as e:
        logger.error(f"Error getting revenue trend: {str(e)}")
        import traceback; traceback.print_exc()
        return await error_response(f"Error getting revenue trend: {str(e)}", status_code=500)


@analytics.route('/revenue-by-source', methods=['GET'])
async def revenue_by_source():
    """
    GET /api/stats/revenue-by-source

    All-time revenue breakdown by payment source (Completed payments only).
    source values match PaymentSource enum exactly.
    """
    try:
        payments = PaymentDAO.scan()

        all_sources = [
            PaymentSource.HELCIM,
            PaymentSource.SQUARE,
            PaymentSource.CASH,
            PaymentSource.ETRANSFER,
            PaymentSource.INTERNAL,
        ]
        buckets = {s: Decimal("0.00") for s in all_sources}

        for pmt in payments:
            # Only count completed, non-refund payments
            status = str(getattr(pmt, "status", "")).strip()
            stage = str(getattr(pmt, "payment_stage", "")).strip()
            if status != "Completed":
                continue
            if stage == "Refund":
                continue
            source = str(getattr(pmt, "payment_source", "") or "").strip()
            if source in buckets:
                total = Decimal(str(pmt.total or 0))
                buckets[source] += total

        data = [
            {"source": source, "amount": float(round(amount, 2))}
            for source, amount in buckets.items()
        ]

        return await success_response("Revenue by source", data)
    except Exception as e:
        logger.error(f"Error getting revenue by source: {str(e)}")
        import traceback; traceback.print_exc()
        return await error_response(f"Error getting revenue by source: {str(e)}", status_code=500)


@analytics.route('/stats/orders/advanced', methods=['GET'])
async def stats_orders_advanced():
    """
    Query params:
        filter_type: month, last_30_days, day, hour, weekday_last_week, trimester, semester, month_range, season, range
        filter_value: depends on filter_type (see filter_and_stats doc)
        year: for season/trimester/semester/month_range
        start: YYYY-MM-DD (for range)
        end: YYYY-MM-DD (for range)
        
        example of usage:
        /stats/orders/by/day
        /stats/orders/by/month
        /stats/orders/by/year
        /stats/orders/by/day?start=YYYY-MM-DD&end=YYYY-MM-DD
        /stats/orders/by/month?start=YYYY-MM-DD&end=YYYY-MM-DD
        /stats/orders/by/month?status=delivered&start=YYYY-MM-DD&end=YYYY-MM-DD
        /stats/orders/by/year?status=delivered
        /stats/orders/by/month?relative=last_6_months
        /stats/orders/by/month?filter_type=month_range&filter_value=1,3&year=2024
        /stats/orders/by/month?filter_type=season&filter_value=summer&year=2024
        /stats/orders/by/month?filter_type=trimester&filter_value=2&year=2024
        /stats/orders/by/month?filter_type=semester&filter_value=1&year=2024
        /stats/orders/by/day?filter_type=last_30_days
        /stats/orders/by/day?filter_type=weekday_last_week&filter_value=2 (for a specific weekday last week)
        /stats/orders/by/hour?filter_type=hour&filter_value=14 (for a specific hour of the day)
    """
    try:
        filter_type = request.args.get("filter_type")
        filter_value = request.args.get("filter_value")
        year = request.args.get("year", type=int)
        start_str = request.args.get("start")
        end_str = request.args.get("end")

        # Parse filter_value for complex types
        match filter_type:
            case "month": filter_value = int(filter_value)
            case "day":  filter_value = datetime.strptime(filter_value, "%Y-%m-%d").date()
            case "hour": filter_value = int(filter_value)
            case "weekday_last_week": filter_value = int(filter_value)  # 0=Monday, 6=Sunday
            case "trimester": filter_value = int(filter_value)  # 1-4
            case "semester": filter_value = int(filter_value)  # 1 or 2
            case "month_range":
                # e.g. filter_value=1,3 for Jan-Mar
                filter_value = tuple(map(int, filter_value.split(",")))
            case "season": filter_value = filter_value.lower()
            case "range": pass # handled below
            
        start = datetime.strptime(start_str, "%Y-%m-%d").date() if start_str else None
        end = datetime.strptime(end_str, "%Y-%m-%d").date() if end_str else None

        orders = OrderDAO.scan()
        stats = filter_and_stats(
            orders,
            value_func=lambda o: sum(item.price * safe_int(item.quantity) for item in o.items),
            filter_type=filter_type,
            filter_value=filter_value,
            year=year,
            start=start,
            end=end
        )
        return await success_response("Advanced order statistics", stats)
    except Exception as e:
        return await error_response(f"Error in advanced order stats: {str(e)}", status_code=400)


#@analytics.route('/stats/orders/by/<period>', methods=['GET'])
async def stats_orders_by_period(period):
    """
    Returns order counts grouped by the given period or filter.
    period: 'day', 'month', 'year', or any filter_type supported by filter_and_stats.
    Query params:
        filter_type: month, last_30_days, day, hour, weekday_last_week, trimester, semester, month_range, season, range
        filter_value: depends on filter_type (see filter_and_stats doc)
        year: for season/trimester/semester/month_range
        start: YYYY-MM-DD (for range)
        end: YYYY-MM-DD (for range)
        status: filter by order status (optional)
    """
    try:
        filter_type = request.args.get("filter_type", period)
        filter_value = request.args.get("filter_value")
        year = request.args.get("year", type=int)
        start_str = request.args.get("start")
        end_str = request.args.get("end")
        status_filter = request.args.get("status")

        # Parse filter_value for complex types
        if filter_value is not None:
            match filter_type:
                case "month" | "hour" | "weekday_last_week" | "trimester" | "semester":
                    filter_value = int(filter_value)
                case "day":
                    filter_value = datetime.strptime(filter_value, "%Y-%m-%d").date()
                case "month_range":
                    filter_value = tuple(map(int, filter_value.split(",")))
                case "season":
                    filter_value = filter_value.lower()
                case "range":
                    pass  # handled below

        start = datetime.strptime(start_str, "%Y-%m-%d").date() if start_str else None
        end = datetime.strptime(end_str, "%Y-%m-%d").date() if end_str else None

        orders = OrderDAO.scan()
        # Filter by status if provided
        if status_filter:
            orders = [o for o in orders if getattr(o, "status", None) == status_filter]

        # Use filter_and_stats to group and count orders
        stats = filter_and_stats(
            orders,
            value_func=lambda o: 1,  # count orders
            filter_type=filter_type,
            filter_value=filter_value,
            year=year,
            start=start,
            end=end
        )
        return await success_response(f"Orders grouped by {filter_type}", stats)
    except Exception as e:
        return await error_response(f"Error getting orders by {period}: {str(e)}", status_code=400)

@analytics.route('/stats/revenue/by/<period>', methods=['GET'])
async def stats_revenue_by_period(period):
    """
    Returns revenue grouped by the given period or filter.
    period: 'day', 'month', 'year', or any filter_type supported by filter_and_stats.
    Query params:
        filter_type: month, last_30_days, day, hour, weekday_last_week, trimester, semester, month_range, season, range
        filter_value: depends on filter_type (see filter_and_stats doc)
        year: for season/trimester/semester/month_range
        start: YYYY-MM-DD (for range)
        end: YYYY-MM-DD (for range)
        status: filter by order status (optional)
    """
    try:
        filter_type = request.args.get("filter_type", period)
        filter_value = request.args.get("filter_value")
        year = request.args.get("year", type=int)
        start_str = request.args.get("start")
        end_str = request.args.get("end")
        status_filter = request.args.get("status")

        # Parse filter_value for complex types
        if filter_value is not None:
            match filter_type:
                case "month" | "hour" | "weekday_last_week" | "trimester" | "semester":
                    filter_value = int(filter_value)
                case "day":
                    filter_value = datetime.strptime(filter_value, "%Y-%m-%d").date()
                case "month_range":
                    filter_value = tuple(map(int, filter_value.split(",")))
                case "season":
                    filter_value = filter_value.lower()
                case "range":
                    pass  # handled below

        start = datetime.strptime(start_str, "%Y-%m-%d").date() if start_str else None
        end = datetime.strptime(end_str, "%Y-%m-%d").date() if end_str else None

        orders = OrderDAO.scan()
        # Filter by status if provided
        if status_filter:
            orders = [o for o in orders if getattr(o, "status", None) == status_filter]

        # Use filter_and_stats to group and sum revenue
        stats = filter_and_stats(
            orders,
            value_func=lambda o: sum(item.price * item.quantity for item in o.items),  # sum revenue
            filter_type=filter_type,
            filter_value=filter_value,
            year=year,
            start=start,
            end=end
        )
        return await success_response(f"Revenue grouped by {filter_type}", stats)
    except Exception as e:
        return await error_response(f"Error getting revenue by {period}: {str(e)}", status_code=400)


@analytics.route('/stats/top-items/by/<period>', methods=['GET'])
async def stats_top_items_by_period(period):
    """
    Returns top selling items grouped by the given period or filter.
    period: 'day', 'month', 'year', or any filter_type supported by filter_and_stats.
    Query params:
        filter_type: month, last_30_days, day, hour, weekday_last_week, trimester, semester, month_range, season, range
        filter_value: depends on filter_type (see filter_and_stats doc)
        year: for season/trimester/semester/month_range
        start: YYYY-MM-DD (for range)
        end: YYYY-MM-DD (for range)
        top: number of top items to return (default 5)
        status: filter by order status (optional)
    """
    try:
        filter_type = request.args.get("filter_type", period)
        filter_value = request.args.get("filter_value")
        year = request.args.get("year", type=int)
        start_str = request.args.get("start")
        end_str = request.args.get("end")
        top_n = request.args.get("top", default=5, type=int)
        status_filter = request.args.get("status")

        # Parse filter_value for complex types
        if filter_value is not None:
            match filter_type:
                case "month" | "hour" | "weekday_last_week" | "trimester" | "semester":
                    filter_value = int(filter_value)
                case "day":
                    filter_value = datetime.strptime(filter_value, "%Y-%m-%d").date()
                case "month_range":
                    filter_value = tuple(map(int, filter_value.split(",")))
                case "season":
                    filter_value = filter_value.lower()
                case "range":
                    pass  # handled below

        start = datetime.strptime(start_str, "%Y-%m-%d").date() if start_str else None
        end = datetime.strptime(end_str, "%Y-%m-%d").date() if end_str else None

        orders = OrderDAO.scan()
        # Filter by status if provided
        if status_filter:
            orders = [o for o in orders if getattr(o, "status", None) == status_filter]

        # Group orders by period using filter_and_stats, but collect items sold
        grouped = filter_and_stats(
            orders,
            value_func=lambda o: [(item.item_id, item.quantity) for item in o.items],
            filter_type=filter_type,
            filter_value=filter_value,
            year=year,
            start=start,
            end=end
        )

        # For each period, aggregate item sales and get top N
        items = ItemDAO.scan()
        item_id_to_name = {item.item_id: item.name for item in items}
        result = {}
        for period_key, item_list in grouped.items():
            sales = defaultdict(int)
            for entry in item_list:
                for item_id, qty in entry:
                    sales[item_id] += safe_int(qty)
            top_items = sorted(sales.items(), key=lambda x: x[1], reverse=True)[:top_n]
            result[period_key] = [
                {"item_id": item_id, "name": item_id_to_name.get(item_id, str(item_id)), "sold": sold}
                for item_id, sold in top_items
            ]

        return await success_response(f"Top items grouped by {filter_type}", result)
    except Exception as e:
        return await error_response(f"Error getting top items by {period}: {str(e)}", status_code=400)

@analytics.route('/stats/status-distribution', methods=['GET'])
async def stats_status_distribution():
    try:
        orders = OrderDAO.scan()
        status_counts = {status: 0 for status in vars(OrderStatus).values()}
        for order in orders:
            status_counts[order.status] = status_counts.get(order.status, 0) + 1
        return await success_response("Order status distribution", status_counts)
    except Exception as e:
        return await error_response(f"Error getting status distribution: {str(e)}", status_code=400)

@analytics.route('/stats/average-order-value', methods=['GET'])
async def stats_average_order_value():
    try:
        orders = OrderDAO.scan()
        if not orders:
            return await success_response("No orders found", {"average_order_value": 0})
        total_value = sum(sum(item.price * item.quantity for item in order.items) for order in orders)
        avg_value = total_value / len(orders)
        return await success_response("Average order value", {"average_order_value": avg_value})
    except Exception as e:
        return await error_response(f"Error getting average order value: {str(e)}", status_code=400)

@analytics.route('/stats/orders-per-client', methods=['GET'])
async def stats_orders_per_client():
    try:
        orders = OrderDAO.scan()
        client_counts = defaultdict(int)
        for order in orders:
            client_counts[order.client_id] += 1
        return await success_response("Orders per client", dict(client_counts))
    except Exception as e:
        return await error_response(f"Error getting orders per client: {str(e)}", status_code=400)

@analytics.route('/stats/revenue-per-client', methods=['GET'])
async def stats_revenue_per_client():
    try:
        orders = OrderDAO.scan()
        client_revenue = defaultdict(float)
        for order in orders:
            total = sum(item.price * item.quantity for item in order.items)
            client_revenue[order.client_id] += total
        return await success_response("Revenue per client", dict(client_revenue))
    except Exception as e:
        return await error_response(f"Error getting revenue per client: {str(e)}", status_code=400)

@analytics.route('/stats/orders-per-item', methods=['GET'])
async def stats_orders_per_item():
    try:
        orders = OrderDAO.scan()
        item_order_counts = defaultdict(int)
        for order in orders:
            item_ids = set(item.item_id for item in order.items)
            for item_id in item_ids:
                item_order_counts[item_id] += 1
        return await success_response("Orders per item", dict(item_order_counts))
    except Exception as e:
        return await error_response(f"Error getting orders per item: {str(e)}", status_code=400)

@analytics.route('/stats/order-value-distribution', methods=['GET'])
async def stats_order_value_distribution():
    try:
        orders = OrderDAO.scan()
        buckets = {
            "0-50": 0,
            "51-100": 0,
            "101-200": 0,
            "201-500": 0,
            "501+": 0
        }
        for order in orders:
            value = sum(item.price * safe_int(item.quantity) for item in order.items)
            if value <= 50:
                buckets["0-50"] += 1
            elif value <= 100:
                buckets["51-100"] += 1
            elif value <= 200:
                buckets["101-200"] += 1
            elif value <= 500:
                buckets["201-500"] += 1
            else:
                buckets["501+"] += 1
        return await success_response("Order value distribution", buckets)
    except Exception as e:
        return await error_response(f"Error getting order value distribution: {str(e)}", status_code=400)

@analytics.route('/stats/repeat-customers', methods=['GET'])
async def stats_repeat_customers():
    try:
        orders = OrderDAO.scan()
        client_counts = defaultdict(int)
        for order in orders:
            client_counts[order.client_id] += 1
        repeat_customers = [client_id for client_id, count in client_counts.items() if count > 1]
        return await success_response("Repeat customers", repeat_customers)
    except Exception as e:
        return await error_response(f"Error getting repeat customers: {str(e)}", status_code=400)
    
    # --- Order Analytics ---
@analytics.route('/orders/count', methods=['GET'])
async def orders_count():
    
    
    return await success_response("Order count", {})

@analytics.route('/orders/by/<period>', methods=['GET'])
async def orders_by_period(period):
    # TODO: implement logic
    return await success_response(f"Orders by {period}", {})

@analytics.route('/orders/revenue/by/<period>', methods=['GET'])
async def orders_revenue_by_period(period):
    # TODO: implement logic
    return await success_response(f"Revenue by {period}", {})

@analytics.route('/orders/status-distribution', methods=['GET'])
async def orders_status_distribution():
    # TODO: implement logic
    return await success_response("Order status distribution", {})

@analytics.route('/orders/top-items/by/<period>', methods=['GET'])
async def orders_top_items_by_period(period):
    # TODO: implement logic
    return await success_response(f"Top items by {period}", {})

@analytics.route('/orders/per-client', methods=['GET'])
async def orders_per_client():
    # TODO: implement logic
    return await success_response("Orders per client", {})

@analytics.route('/orders/revenue-per-client', methods=['GET'])
async def orders_revenue_per_client():
    # TODO: implement logic
    return await success_response("Revenue per client", {})

@analytics.route('/orders/per-city', methods=['GET'])
async def orders_per_city():
    # TODO: implement logic
    return await success_response("Orders per city", {})

@analytics.route('/orders/average-order-value', methods=['GET'])
async def orders_average_order_value():
    # TODO: implement logic
    return await success_response("Average order value", {})

@analytics.route('/orders/value-distribution', methods=['GET'])
async def orders_value_distribution():
    # TODO: implement logic
    return await success_response("Order value distribution", {})

@analytics.route('/orders/repeat-customers', methods=['GET'])
async def orders_repeat_customers():
    # TODO: implement logic
    return await success_response("Repeat customers", {})

# --- Invoice Analytics ---
@analytics.route('/invoices/count', methods=['GET'])
async def invoices_count():
    # TODO: implement logic
    return await success_response("Invoice count", {})

@analytics.route('/invoices/by/<period>', methods=['GET'])
async def invoices_by_period(period):
    # TODO: implement logic
    return await success_response(f"Invoices by {period}", {})

@analytics.route('/invoices/total/by/<period>', methods=['GET'])
async def invoices_total_by_period(period):
    # TODO: implement logic
    return await success_response(f"Total invoiced by {period}", {})

@analytics.route('/invoices/status-distribution', methods=['GET'])
async def invoices_status_distribution():
    # TODO: implement logic
    return await success_response("Invoice status distribution", {})

@analytics.route('/invoices/per-client', methods=['GET'])
async def invoices_per_client():
    # TODO: implement logic
    return await success_response("Invoices per client", {})

@analytics.route('/invoices/per-city', methods=['GET'])
async def invoices_per_city():
    # TODO: implement logic
    return await success_response("Invoices per city", {})

@analytics.route('/invoices/average-invoice-value', methods=['GET'])
async def invoices_average_invoice_value():
    # TODO: implement logic
    return await success_response("Average invoice value", {})

# --- Discount Analytics ---
@analytics.route('/discounts/count', methods=['GET'])
async def discounts_count():
    # TODO: implement logic
    return await success_response("Discount count", {})

@analytics.route('/discounts/by/<period>', methods=['GET'])
async def discounts_by_period(period):
    # TODO: implement logic
    return await success_response(f"Discounts by {period}", {})

@analytics.route('/discounts/usage/by/<period>', methods=['GET'])
async def discounts_usage_by_period(period):
    # TODO: implement logic
    return await success_response(f"Discount usage by {period}", {})

@analytics.route('/discounts/status-distribution', methods=['GET'])
async def discounts_status_distribution():
    # TODO: implement logic
    return await success_response("Discount status distribution", {})

@analytics.route('/discounts/per-client', methods=['GET'])
async def discounts_per_client():
    # TODO: implement logic
    return await success_response("Discounts per client", {})

@analytics.route('/discounts/per-city', methods=['GET'])
async def discounts_per_city():
    # TODO: implement logic
    return await success_response("Discounts per city", {})

# --- Client Analytics ---
@analytics.route('/clients/count', methods=['GET'])
async def clients_count():
    # TODO: implement logic
    return await success_response("Client count", {})

@analytics.route('/clients/by/<period>', methods=['GET'])
async def clients_by_period(period):
    # TODO: implement logic
    return await success_response(f"Clients by {period}", {})

@analytics.route('/clients/per-city', methods=['GET'])
async def clients_per_city():
    # TODO: implement logic
    return await success_response("Clients per city", {})

@analytics.route('/clients/active', methods=['GET'])
async def clients_active():
    # TODO: implement logic
    return await success_response("Active clients", {})

@analytics.route('/clients/repeat', methods=['GET'])
async def clients_repeat():
    # TODO: implement logic
    return await success_response("Repeat clients", {})

# --- Payment Analytics ---
@analytics.route('/payments/count', methods=['GET'])
async def payments_count():
    # TODO: implement logic
    return await success_response("Payment count", {})

@analytics.route('/payments/by/<period>', methods=['GET'])
async def payments_by_period(period):
    # TODO: implement logic
    return await success_response(f"Payments by {period}", {})

@analytics.route('/payments/total/by/<period>', methods=['GET'])
async def payments_total_by_period(period):
    # TODO: implement logic
    return await success_response(f"Total payments by {period}", {})

@analytics.route('/payments/status-distribution', methods=['GET'])
async def payments_status_distribution():
    # TODO: implement logic
    return await success_response("Payment status distribution", {})

@analytics.route('/payments/per-client', methods=['GET'])
async def payments_per_client():
    # TODO: implement logic
    return await success_response("Payments per client", {})

@analytics.route('/payments/per-city', methods=['GET'])
async def payments_per_city():
    # TODO: implement logic
    return await success_response("Payments per city", {})

@analytics.route('/payments/method-distribution', methods=['GET'])
async def payments_method_distribution():
    # TODO: implement logic
    return await success_response("Payment method distribution", {})

# --- Category Analytics ---
@analytics.route('/categories/count', methods=['GET'])
async def categories_count():
    # TODO: implement logic
    return await success_response("Category count", {})

@analytics.route('/categories/by/<period>', methods=['GET'])
async def categories_by_period(period):
    # TODO: implement logic
    return await success_response(f"Categories by {period}", {})

@analytics.route('/categories/status-distribution', methods=['GET'])
async def categories_status_distribution():
    # TODO: implement logic
    return await success_response("Category status distribution", {})

@analytics.route('/categories/per-city', methods=['GET'])
async def categories_per_city():
    # TODO: implement logic
    return await success_response("Categories per city", {})

# --- Item Analytics ---
@analytics.route('/items/count', methods=['GET'])
async def items_count():
    # TODO: implement logic
    return await success_response("Item count", {})

@analytics.route('/items/by/<period>', methods=['GET'])
async def items_by_period(period):
    # TODO: implement logic
    return await success_response(f"Items by {period}", {})

@analytics.route('/items/sold/by/<period>', methods=['GET'])
async def items_sold_by_period(period):
    # TODO: implement logic
    return await success_response(f"Items sold by {period}", {})

@analytics.route('/items/top/by/<period>', methods=['GET'])
async def items_top_by_period(period):
    # TODO: implement logic
    return await success_response(f"Top items by {period}", {})

@analytics.route('/items/per-category', methods=['GET'])
async def items_per_category():
    # TODO: implement logic
    return await success_response("Items per category", {})

@analytics.route('/items/per-city', methods=['GET'])
async def items_per_city():
    # TODO: implement logic
    return await success_response("Items per city", {})


@analytics.route('/by-market', methods=['GET'])
async def revenue_by_market():
    """
    GET /api/stats/by-market?period=daily|weekly|monthly|yearly

    Revenue breakdown grouped by delivery_method (which encodes the market name).
    Revenue is sourced from Paid invoices (total_before_charge) so it matches the
    figures shown everywhere else in the dashboard.

    Period windows mirror /api/stats/revenue:
      daily   — last 24 hours
      weekly  — last 7 days
      monthly — last 12 months
      yearly  — last 5 calendar years
    """
    try:
        period = request.args.get("period", "").lower()
        valid = {"daily", "weekly", "monthly", "yearly"}
        if period not in valid:
            return await error_response(
                f"Invalid period '{period}'. Valid values: {', '.join(sorted(valid))}", 400
            )

        now = datetime.now()

        if period == "daily":
            cutoff = now - timedelta(hours=24)
        elif period == "weekly":
            cutoff = (now - timedelta(days=6)).replace(hour=0, minute=0, second=0, microsecond=0)
        elif period == "monthly":
            cutoff = datetime(now.year, now.month, 1) - timedelta(days=11 * 30)
        else:  # yearly
            cutoff = datetime(now.year - 4, 1, 1)

        orders = OrderDAO.scan()
        invoices = InvoiceDAO.scan()
        items = ItemDAO.scan()

        item_id_to_name = {item.item_id: item.name for item in items}

        # Index paid invoices by order_id for O(1) lookup
        paid_invoice_by_order = {}
        for inv in invoices:
            if str(getattr(inv, "status", "")).strip() != InvoiceStatus.PAID:
                continue
            if not getattr(inv, "order_id", None):
                continue
            paid_invoice_by_order[inv.order_id] = inv

        # Filter orders to the requested period
        period_orders = [
            o for o in orders
            if getattr(o, "created_at", None) and o.created_at >= cutoff
        ]

        # Aggregate per market (delivery_method)
        market_data = {}  # market_name -> {revenue, order_count, item_sales}

        for order in period_orders:
            market = getattr(order, "delivery_method", None) or "Unknown"
            inv = paid_invoice_by_order.get(order.order_id)
            if inv is None:
                continue  # only count orders with a paid invoice

            revenue = Decimal(str(inv.total_before_charge or 0))

            if market not in market_data:
                market_data[market] = {
                    "revenue": Decimal("0.00"),
                    "order_count": 0,
                    "item_sales": defaultdict(int),
                }

            bucket = market_data[market]
            bucket["revenue"] += revenue
            bucket["order_count"] += 1

            for oi in order.orderItems:
                if oi.item_id and oi.item_id != "tip":
                    bucket["item_sales"][oi.item_id] += safe_int(oi.quantity)

        result = []
        for market_name, bucket in market_data.items():
            order_count = bucket["order_count"]
            revenue = bucket["revenue"]
            avg = revenue / order_count if order_count else Decimal("0.00")

            top_item = None
            if bucket["item_sales"]:
                top_item_id = max(bucket["item_sales"], key=bucket["item_sales"].__getitem__)
                top_item = item_id_to_name.get(top_item_id, top_item_id)

            result.append({
                "market_name": market_name,
                "order_count": order_count,
                "revenue": float(round(revenue, 2)),
                "avg_order_value": float(round(avg, 2)),
                "top_item": top_item,
            })

        result.sort(key=lambda x: x["revenue"], reverse=True)

        return await success_response("Revenue by market", result)
    except Exception as e:
        logger.error(f"Error getting revenue by market: {str(e)}")
        import traceback; traceback.print_exc()
        return await error_response(f"Error getting revenue by market: {str(e)}", status_code=500)