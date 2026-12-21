"""
Reports (docs/new/ANALYTICS_HANDLER.md): read-only aggregates over the tenant's orders, invoices, payments, items and
clients. Revenue always means the `total_before_charge` of PAID invoices, so every figure agrees with the dashboard.
Handlers parse and answer; nothing here knows `request` or `g`.
"""
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal

from src.dao.customer.client_dao import ClientDAO
from src.dao.sales.invoice_dao import InvoiceDAO
from src.dao.catalog.item_dao import ItemDAO
from src.dao.sales.order_dao import OrderDAO
from src.dao.sales.payment_dao import PaymentDAO
from src.exceptions import ValidationFailed
from src.models.constants import InvoiceStatus, OrderStatus, PaymentSource
from src.core.api.filters import filter_and_stats
from src.utils.tenant_time import tenant_now, to_tenant_local
from src.utils.utils import safe_int
from src.core.base_logic import BaseLogic
from src.business_logic.constants import DASHBOARD_PERIODS, TREND_PERIODS, FILTER_TYPES, NEEDS_VALUE, VIEWER_HIDDEN


class AnalyticsLogic(BaseLogic):
    """Reports (docs/new/ANALYTICS_HANDLER.md)."""

    @classmethod
    def _money(cls, value) -> Decimal:
        return Decimal(str(value or 0))

    @classmethod
    def _paid(cls, invoices):
        return [i for i in invoices if str(getattr(i, "status", "")).strip() == InvoiceStatus.PAID and i.total_before_charge is not None]

    @classmethod
    def order_total(cls, order) -> Decimal:
        """What the lines of an order add up to (price x quantity, tip included)."""
        return sum((cls._money(oi.price) * safe_int(oi.quantity) for oi in order.orderItems), Decimal(0))

    @classmethod
    def _period_label(cls, dt, period):
        if period == "hourly":
            return dt.strftime("%Y-%m-%dT%H")
        if period == "weekly":
            return f"{dt.year}-W{dt.isocalendar()[1]:02d}"
        if period == "monthly":
            return dt.strftime("%Y-%m")
        return dt.strftime("%Y-%m-%d")

    @classmethod
    def check_period(cls, period, allowed):
        if period not in allowed:
            raise ValidationFailed(f"Invalid period '{period}'. Valid values: {', '.join(sorted(allowed))}")
        return period

    # ----- the dashboard ----------------------------------------------------------------------------------------------------

    @classmethod
    def dashboard(cls, period=None, viewer=False) -> dict:
        orders, items, invoices, clients = OrderDAO.scan(), ItemDAO.scan(), InvoiceDAO.scan(), ClientDAO.scan()
        paid = cls._paid(invoices)
        status_counts = {s: 0 for s in (OrderStatus.DRAFT, OrderStatus.PLACED, OrderStatus.CONFIRMED, OrderStatus.DEPOSIT_RECEIVED, OrderStatus.PAYMENT_RECEIVED,
                                        OrderStatus.IN_PREPARATION, OrderStatus.READY_FOR_PICKUP, OrderStatus.READY_FOR_DELIVERY, OrderStatus.IN_TRANSIT,
                                        OrderStatus.DELIVERED, OrderStatus.COMPLETED, OrderStatus.CANCELED)}
        for order in orders:
            if order.status:
                status_counts[order.status] = status_counts.get(order.status, 0) + 1

        recognition = {s: Decimal("0.00") for s in (InvoiceStatus.DRAFT, InvoiceStatus.PENDING, InvoiceStatus.SENT, InvoiceStatus.PAID,
                                                     InvoiceStatus.OVERDUE, InvoiceStatus.CANCELLED, InvoiceStatus.REFUNDED)}
        for invoice in invoices:
            status = str(getattr(invoice, "status", "")).strip()
            if status in recognition:
                recognition[status] += cls._money(invoice.total_before_charge)

        sales = defaultdict(int)
        names = {i.item_id: i.name for i in items}
        for order in orders:
            if order.status != OrderStatus.CANCELED:
                for oi in order.orderItems:
                    sales[oi.item_id] += safe_int(oi.quantity)
        top_items = [{"name": names.get(item_id, item_id), "sold": sold} for item_id, sold in sorted(sales.items(), key=lambda x: x[1], reverse=True)[:5]]

        client_by_id = {c.client_id: c for c in clients}
        invoice_by_order = {}
        for invoice in invoices:
            invoice_by_order.setdefault(invoice.order_id, invoice)      # the first one found, as before
        recent = []
        for order in sorted(orders, key=lambda o: o.created_at or datetime.min, reverse=True)[:10]:
            client = client_by_id.get(order.client_id)
            invoice = invoice_by_order.get(order.order_id)
            total = cls._money(invoice.total_before_charge) if invoice and invoice.total_before_charge else cls.order_total(order)
            recent.append({"order_id": order.order_id, "client_name": f"{client.first_name or ''} {client.last_name or ''}".strip() if client else order.client_id,
                           "status": order.status, "total": float(round(total, 2)), "created_at": order.created_at.strftime("%Y-%m-%d") if order.created_at else None})

        result = {
            "total_orders": len(orders),
            "total_revenue": float(round(sum((cls._money(i.total_before_charge) for i in paid), Decimal(0)), 2)),
            "total_clients": sum(1 for c in clients if getattr(c, "status", "") != "merged"),
            "total_items": len(items),
            "order_status_counts": status_counts,
            "revenue_recognition": {k: float(round(v, 2)) for k, v in recognition.items()},
            "top_items": top_items,
            "recent_orders": recent,
        }
        if period:
            buckets = {}
            for invoice in paid:
                if invoice.created_at:
                    bucket = buckets.setdefault(cls._period_label(to_tenant_local(invoice.created_at), period), {"revenue": 0.0, "order_count": 0})
                    bucket["revenue"] += float(cls._money(invoice.total_before_charge))
                    bucket["order_count"] += 1
            result["period"] = period
            result["revenue_by_period"] = [{"label": label, "revenue": f"{b['revenue']:.2f}", "order_count": b["order_count"]} for label, b in sorted(buckets.items())]
        if viewer:
            for name in VIEWER_HIDDEN:
                result.pop(name, None)
        return result

    # ----- revenue ---------------------------------------------------------------------------------------------------------

    @classmethod
    def revenue_trend(cls, period) -> list:
        """Paid-invoice revenue over time: 24 hours by hour, 7 days by weekday, 12 months, or 5 calendar years. Every bucket is present."""
        now = tenant_now()          # the tenant's clock: its days and hours, not the server's
        paid = [i for i in cls._paid(InvoiceDAO.scan()) if i.created_at]
        if period == "daily":
            cutoff, buckets = now - timedelta(hours=24), {f"{h:02d}:00": Decimal("0.00") for h in range(24)}
            for invoice in paid:
                at = to_tenant_local(invoice.created_at)
                if at >= cutoff:
                    buckets[at.strftime("%H:00")] += cls._money(invoice.total_before_charge)
            start = (now.hour + 1) % 24
            return [{"label": f"{(start + i) % 24:02d}:00", "amount": float(round(buckets[f"{(start + i) % 24:02d}:00"], 2))} for i in range(24)]
        if period == "weekly":
            cutoff = (now - timedelta(days=6)).replace(hour=0, minute=0, second=0, microsecond=0)
            buckets = {}
            for i in range(6, -1, -1):
                day = (now - timedelta(days=i)).date()
                buckets[day.isoformat()] = {"label": day.strftime("%a"), "amount": Decimal("0.00")}
            for invoice in paid:
                at = to_tenant_local(invoice.created_at)
                key = at.date().isoformat()
                if at >= cutoff and key in buckets:
                    buckets[key]["amount"] += cls._money(invoice.total_before_charge)
            return [{"label": v["label"], "amount": float(round(v["amount"], 2))} for v in buckets.values()]
        if period == "monthly":
            buckets = {}
            for i in range(11, -1, -1):
                month = now.replace(day=1) - timedelta(days=i * 30)
                buckets[month.strftime("%Y-%m")] = {"label": month.strftime("%b %Y"), "amount": Decimal("0.00")}
            for invoice in paid:
                key = to_tenant_local(invoice.created_at).strftime("%Y-%m")
                if key in buckets:
                    buckets[key]["amount"] += cls._money(invoice.total_before_charge)
            return [{"label": v["label"], "amount": float(round(v["amount"], 2))} for v in buckets.values()]
        years = {str(y): Decimal("0.00") for y in range(now.year - 4, now.year + 1)}
        for invoice in paid:
            year = str(to_tenant_local(invoice.created_at).year)
            if year in years:
                years[year] += cls._money(invoice.total_before_charge)
        return [{"label": year, "amount": float(round(amount, 2))} for year, amount in years.items()]

    @classmethod
    def revenue_by_source(cls) -> list:
        """All-time Completed, non-refund payments by gateway / channel (every PaymentSource is present)."""
        sources = (PaymentSource.HELCIM, PaymentSource.SQUARE, PaymentSource.CASH, PaymentSource.ETRANSFER, PaymentSource.INTERNAL)
        buckets = {s: Decimal("0.00") for s in sources}
        for payment in PaymentDAO.scan():
            source = str(getattr(payment, "payment_source", "") or "").strip()
            if str(payment.status).strip() == "Completed" and str(payment.payment_stage).strip() != "Refund" and source in buckets:
                buckets[source] += cls._money(payment.total)
        return [{"source": source, "amount": float(round(amount, 2))} for source, amount in buckets.items()]

    @classmethod
    def revenue_by_market(cls, period) -> list:
        """Paid-invoice revenue, order count, average and top item per market (the order's delivery method), best first."""
        now = tenant_now()
        cutoff = {"daily": now - timedelta(hours=24), "weekly": (now - timedelta(days=6)).replace(hour=0, minute=0, second=0, microsecond=0),
                  "monthly": datetime(now.year, now.month, 1) - timedelta(days=11 * 30), "yearly": datetime(now.year - 4, 1, 1)}[period]
        names = {i.item_id: i.name for i in ItemDAO.scan()}
        paid_by_order = {i.order_id: i for i in cls._paid(InvoiceDAO.scan()) if i.order_id}
        markets = {}
        for order in OrderDAO.scan():
            invoice = paid_by_order.get(order.order_id)
            if not order.created_at or to_tenant_local(order.created_at) < cutoff or invoice is None:
                continue
            bucket = markets.setdefault(order.delivery_method or "Unknown", {"revenue": Decimal("0.00"), "order_count": 0, "item_sales": defaultdict(int)})
            bucket["revenue"] += cls._money(invoice.total_before_charge)
            bucket["order_count"] += 1
            for oi in order.orderItems:
                if oi.item_id and oi.item_id != "tip":
                    bucket["item_sales"][oi.item_id] += safe_int(oi.quantity)
        result = []
        for name, b in markets.items():
            top = max(b["item_sales"], key=b["item_sales"].__getitem__) if b["item_sales"] else None
            result.append({"market_name": name, "order_count": b["order_count"], "revenue": float(round(b["revenue"], 2)),
                           "avg_order_value": float(round(b["revenue"] / b["order_count"], 2)), "top_item": names.get(top, top) if top else None})
        return sorted(result, key=lambda m: m["revenue"], reverse=True)

    # ----- the period report (R2): one window, the numbers the console used to total by scanning ---------------------------

    AGE_BUCKETS = (("0-30", 0, 30), ("31-60", 31, 60), ("61-90", 61, 90), ("90+", 91, None))
    COMMITTED_STATUSES = (OrderStatus.PAYMENT_RECEIVED, OrderStatus.IN_PREPARATION)
    OUTSTANDING_STATUSES = (InvoiceStatus.PENDING, InvoiceStatus.SENT, InvoiceStatus.OVERDUE)

    @classmethod
    def parse_window(cls, start, end):
        """(start, end) as dates from ISO date strings; both required, end not before start, at most 366 days."""
        from datetime import date
        if not start or not end:
            raise ValidationFailed("from and to are required (YYYY-MM-DD)")
        low, high = date.fromisoformat(start), date.fromisoformat(end)
        if high < low:
            raise ValidationFailed("to must not be before from")
        if (high - low).days > 366:
            raise ValidationFailed("The window may not exceed 366 days")
        return low, high

    @classmethod
    def period_report(cls, start, end) -> dict:
        """Per tenant, for payments and orders dated `start`..`end` (tenant-local days, inclusive): fees by payment_source,
        tax paid, payments by payment_type, delivery order count. Plus two snapshots as of now, independent of the window:
        outstanding balances (Pending, Sent, Overdue invoices, with age buckets) and committed revenue."""
        low, high = cls.parse_window(start, end)

        def inside(moment):
            return bool(moment) and low <= to_tenant_local(moment).date() <= high

        money = lambda d: float(round(d, 2))  # noqa: E731
        fees, types, tax_paid, paid_total, payment_count = defaultdict(Decimal), defaultdict(Decimal), Decimal(0), Decimal(0), 0
        payments_by_invoice = defaultdict(Decimal)
        for payment in PaymentDAO.scan():
            if str(payment.status).strip() != "Completed" or str(payment.payment_stage).strip() == "Refund":
                continue
            if payment.invoice_id:
                payments_by_invoice[payment.invoice_id] += cls._money(payment.total)
            if not inside(payment.payment_datetime):
                continue
            payment_count += 1
            paid_total += cls._money(payment.total)
            tax_paid += cls._money(payment.tax)
            fees[str(payment.payment_source or "Unknown").strip()] += cls._money(payment.charge_amount)
            types[str(payment.payment_type or "Unknown").strip()] += cls._money(payment.total)

        orders = OrderDAO.scan()
        delivery_orders = sum(1 for o in orders if inside(o.created_at) and o.delivery_method == "Delivery" and o.status != OrderStatus.CANCELED)

        today = tenant_now().date()
        buckets = {name: {"count": 0, "balance_due": Decimal(0)} for name, _, _ in cls.AGE_BUCKETS}
        invoices = InvoiceDAO.scan()
        outstanding_total, outstanding_count = Decimal(0), 0
        for invoice in invoices:
            if str(invoice.status).strip() not in cls.OUTSTANDING_STATUSES:
                continue
            balance = max(cls._money(invoice.total) - payments_by_invoice.get(invoice.invoice_id, Decimal(0)), Decimal(0))
            if balance <= 0:
                continue
            age = (today - to_tenant_local(invoice.created_at).date()).days if invoice.created_at else 0
            name = next(n for n, lo, hi in cls.AGE_BUCKETS if age >= lo and (hi is None or age <= hi))
            buckets[name]["count"] += 1
            buckets[name]["balance_due"] += balance
            outstanding_total += balance
            outstanding_count += 1

        by_order = {i.order_id: i for i in invoices if i.order_id and str(i.status).strip() not in (InvoiceStatus.CANCELLED, InvoiceStatus.REFUNDED, InvoiceStatus.CREDITED)}
        committed, committed_count = Decimal(0), 0
        for order in orders:
            if order.status not in cls.COMMITTED_STATUSES:
                continue
            invoice = by_order.get(order.order_id)
            committed += cls._money(invoice.total_before_charge) if invoice is not None and invoice.total_before_charge is not None else cls.order_total(order)
            committed_count += 1

        return {
            "from": low.isoformat(), "to": high.isoformat(),
            "payments": {"count": payment_count, "total": money(paid_total), "tax_paid": money(tax_paid),
                         "fees_by_payment_source": [{"payment_source": k, "fees": money(v)} for k, v in sorted(fees.items())],
                         "by_payment_type": [{"payment_type": k, "total": money(v)} for k, v in sorted(types.items())]},
            "delivery_orders": delivery_orders,
            "outstanding": {"count": outstanding_count, "balance_due": money(outstanding_total),
                            "age_buckets": [{"bucket": n, "count": b["count"], "balance_due": money(b["balance_due"])} for n, b in buckets.items()]},
            "committed_revenue": {"count": committed_count, "total": money(committed), "statuses": list(cls.COMMITTED_STATUSES)},
        }

    # ----- order statistics (the /stats/... family) -------------------------------------------------------------------------

    @classmethod
    def parse_filter(cls, args, default_type=None) -> dict:
        """The date filter of the order statistics from the query string; a bad value is a 400 (not a crash)."""
        kind = args.get("filter_type", default_type)
        raw = args.get("filter_value")
        try:
            value = raw
            if raw is not None:
                if kind in ("month", "hour", "weekday_last_week", "trimester", "semester"):
                    value = int(raw)
                elif kind == "day":
                    value = datetime.strptime(raw, "%Y-%m-%d").date()
                elif kind == "month_range":
                    value = tuple(map(int, raw.split(",")))
                    if len(value) != 2:
                        raise ValueError("month_range needs two months")
                elif kind == "season":
                    value = raw.lower()
            start = datetime.strptime(args["start"], "%Y-%m-%d").date() if args.get("start") else None
            end = datetime.strptime(args["end"], "%Y-%m-%d").date() if args.get("end") else None
            year = int(args["year"]) if args.get("year") else None
        except (ValueError, TypeError) as e:
            raise ValidationFailed(f"Invalid filter: {e}") from None
        if kind in ("trimester", "semester", "month_range", "season") and year is None:
            raise ValidationFailed(f"year is required for filter_type={kind}")
        if (kind in NEEDS_VALUE and raw is None) or (kind == "range" and not (start and end)):
            kind = None                         # a period name with nothing to narrow it ("by/month") groups every order
        return {"filter_type": kind, "filter_value": value, "year": year, "start": start, "end": end}

    @classmethod
    def _orders(cls, status=None):
        return [o for o in OrderDAO.scan() if not status or o.status == status]

    @classmethod
    def stats(cls, value_func, args, default_type=None, status=None) -> dict:
        """count / average / median / quartiles of `value_func(order)` over the orders the filter keeps."""
        return filter_and_stats(cls._orders(status), value_func=value_func, **cls.parse_filter(args, default_type))

    @classmethod
    def orders_advanced(cls, args) -> dict:
        return cls.stats(cls.order_total, args)

    @classmethod
    def top_items(cls, args, period, top=5, status=None) -> list:
        """The best-selling items (by quantity) among the orders the date filter keeps."""
        selection = cls.parse_filter(args, period)
        sold = defaultdict(int)
        for order in cls._orders(status):          # one order at a time through the same filter the other statistics use
            if filter_and_stats([order], value_func=lambda o: 1, **selection)["total_count"]:
                for oi in order.orderItems:
                    sold[oi.item_id] += safe_int(oi.quantity)
        names = {i.item_id: i.name for i in ItemDAO.scan()}
        return [{"item_id": item_id, "name": names.get(item_id, str(item_id)), "sold": qty}
                for item_id, qty in sorted(sold.items(), key=lambda x: x[1], reverse=True)[:top]]

    @classmethod
    def status_distribution(cls) -> dict:
        counts = {v: 0 for k, v in vars(OrderStatus).items() if isinstance(v, str) and not k.startswith("_")}
        for order in OrderDAO.scan():
            counts[order.status] = counts.get(order.status, 0) + 1
        return counts

    @classmethod
    def average_order_value(cls) -> dict:
        orders = OrderDAO.scan()
        return {"average_order_value": (sum((cls.order_total(o) for o in orders), Decimal(0)) / len(orders)) if orders else 0}

    @classmethod
    def orders_per_client(cls) -> dict:
        counts = defaultdict(int)
        for order in OrderDAO.scan():
            counts[order.client_id] += 1
        return dict(counts)

    @classmethod
    def revenue_per_client(cls) -> dict:
        revenue = defaultdict(Decimal)
        for order in OrderDAO.scan():
            revenue[order.client_id] += cls.order_total(order)
        return dict(revenue)

    @classmethod
    def orders_per_item(cls) -> dict:
        counts = defaultdict(int)
        for order in OrderDAO.scan():
            for item_id in {oi.item_id for oi in order.orderItems}:
                counts[item_id] += 1
        return dict(counts)

    @classmethod
    def order_value_distribution(cls) -> dict:
        buckets = {"0-50": 0, "51-100": 0, "101-200": 0, "201-500": 0, "501+": 0}
        for order in OrderDAO.scan():
            value = cls.order_total(order)
            key = "0-50" if value <= 50 else "51-100" if value <= 100 else "101-200" if value <= 200 else "201-500" if value <= 500 else "501+"
            buckets[key] += 1
        return buckets

    @classmethod
    def repeat_customers(cls) -> list:
        return [client for client, count in cls.orders_per_client().items() if count > 1]
