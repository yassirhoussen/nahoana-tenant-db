"""
Reports (docs/new/ANALYTICS_HANDLER.md): read-only aggregates, an `NhBlueprint` over
src/business_logic/reporting/analytics_logic.py. Mounted at /api/stats.

  GET /dashboard                    key figures, recent orders, top items (a VIEWER gets activity, not money)
  GET /revenue?period=              paid-invoice revenue trend
  GET /revenue-by-source            completed payments by gateway / channel
  GET /by-market?period=            paid-invoice revenue per market
  GET /period-report?from=&to=      fees by source, tax paid, payments by type, delivery orders (window) + outstanding and committed (now)
  GET /stats/...                    order statistics over a date filter (the console's advanced reports)

What changes for a caller: the `/stats/...` reports read the order's lines (`orderItems`: they read a field that doesn't
exist, so every one answered 400), `GET /stats/top-items/by/<period>` answers the top items of the filtered orders (it
crashed), a bad filter value is a 400 naming it, and the ~45 placeholder routes that answered `{}` (`/orders/count`,
`/invoices/...`, `/clients/...` ...) are gone: they carried no data.
"""
from urllib.parse import urlencode

from quart import request

from src.business_logic.reporting import analytics_logic as logic
from src.config.config import config
from src.exceptions import ValidationFailed
from src.models.constants import UserRole
from src.core.api.nh_blueprint import NhBlueprint
from src.core.api.request_args import iso_date_arg
from src.core.api.response import ok
from src.services.cache import TTLCache
from src.core.security.caller import Caller
from src.utils.tenant_context import get_current_tenant
from src.business_logic.reporting.analytics_logic import AnalyticsLogic

analytics = NhBlueprint("analytics", __name__)

# Report results are kept per tenant for ANALYTICS_CACHE_TTL_SECONDS (default 900 = 15 minutes, 0 = off): every report reads whole
# tables, and the reports are not real-time (owner, 2026-12-22). Keyed by route, query string and (for the dashboard) the
# role's view; the tenant is the cache owner, so one tenant's figures are never served to another. Other warm
# containers keep their own copy, so a figure can be up to the TTL old anywhere.
_reports = TTLCache(default_ttl=900, max_entries=500, max_per_owner=100)


def _report(compute):
    ttl = config.get("ANALYTICS_CACHE_TTL_SECONDS") or 0
    if ttl <= 0:
        return compute()
    key = f"{request.path}?{urlencode(sorted(request.args.items(multi=True)))}|{Caller.current().role}"
    return _reports.get_or_load(get_current_tenant().tenant_id, "report", key, compute, ttl=ttl)


@analytics.route("/dashboard", methods=["GET"], role=UserRole.VIEWER, operation="stats.dashboard")
async def dashboard_stats():
    period = request.args.get("period")
    if period:
        AnalyticsLogic.check_period(period, logic.DASHBOARD_PERIODS)
    return await ok(_report(lambda: AnalyticsLogic.dashboard(period, viewer=Caller.current().role == UserRole.VIEWER)), "Dashboard stats")


@analytics.route("/revenue", methods=["GET"], role=UserRole.MANAGER, operation="stats.revenue")
async def revenue_trend():
    period = AnalyticsLogic.check_period((request.args.get("period") or "").lower(), logic.TREND_PERIODS)
    return await ok(_report(lambda: AnalyticsLogic.revenue_trend(period)), "Revenue trend")


@analytics.route("/revenue-by-source", methods=["GET"], role=UserRole.MANAGER, operation="stats.revenue_by_source")
async def revenue_by_source():
    return await ok(_report(lambda: AnalyticsLogic.revenue_by_source()), "Revenue by source")


@analytics.route("/by-market", methods=["GET"], role=UserRole.MANAGER, operation="stats.by_market")
async def revenue_by_market():
    period = AnalyticsLogic.check_period((request.args.get("period") or "").lower(), logic.TREND_PERIODS)
    return await ok(_report(lambda: AnalyticsLogic.revenue_by_market(period)), "Revenue by market")


@analytics.route("/period-report", methods=["GET"], role=UserRole.MANAGER, operation="stats.period_report")
async def period_report():
    start, end = iso_date_arg("from"), iso_date_arg("to")
    return await ok(_report(lambda: AnalyticsLogic.period_report(start, end)), "Period report")


# ----- order statistics over a date filter: ?filter_type & filter_value & year & start & end (& status) ----------------

@analytics.route("/stats/orders/advanced", methods=["GET"], role=UserRole.MANAGER, operation="stats.orders_advanced")
async def stats_orders_advanced():
    return await ok(_report(lambda: AnalyticsLogic.orders_advanced(request.args)), "Advanced order statistics")


@analytics.route("/stats/revenue/by/<period>", methods=["GET"], role=UserRole.MANAGER, operation="stats.revenue_by")
async def stats_revenue_by_period(period):
    stats = _report(lambda: AnalyticsLogic.stats(AnalyticsLogic.order_total, request.args, default_type=period, status=request.args.get("status")))
    return await ok(stats, f"Revenue grouped by {request.args.get('filter_type', period)}")


@analytics.route("/stats/top-items/by/<period>", methods=["GET"], role=UserRole.MANAGER, operation="stats.top_items_by")
async def stats_top_items_by_period(period):
    top = request.args.get("top", default=5, type=int)
    if top is None or top < 1:
        raise ValidationFailed("top must be a positive whole number")
    return await ok(_report(lambda: AnalyticsLogic.top_items(request.args, period, top, request.args.get("status"))), f"Top items grouped by {request.args.get('filter_type', period)}")


@analytics.route("/stats/status-distribution", methods=["GET"], role=UserRole.MANAGER, operation="stats.status_distribution")
async def stats_status_distribution():
    return await ok(_report(lambda: AnalyticsLogic.status_distribution()), "Order status distribution")


@analytics.route("/stats/average-order-value", methods=["GET"], role=UserRole.MANAGER, operation="stats.average_order_value")
async def stats_average_order_value():
    return await ok(_report(lambda: AnalyticsLogic.average_order_value()), "Average order value")


@analytics.route("/stats/orders-per-client", methods=["GET"], role=UserRole.MANAGER, operation="stats.orders_per_client")
async def stats_orders_per_client():
    return await ok(_report(lambda: AnalyticsLogic.orders_per_client()), "Orders per client")


@analytics.route("/stats/revenue-per-client", methods=["GET"], role=UserRole.MANAGER, operation="stats.revenue_per_client")
async def stats_revenue_per_client():
    return await ok(_report(lambda: AnalyticsLogic.revenue_per_client()), "Revenue per client")


@analytics.route("/stats/orders-per-item", methods=["GET"], role=UserRole.MANAGER, operation="stats.orders_per_item")
async def stats_orders_per_item():
    return await ok(_report(lambda: AnalyticsLogic.orders_per_item()), "Orders per item")


@analytics.route("/stats/order-value-distribution", methods=["GET"], role=UserRole.MANAGER, operation="stats.order_value_distribution")
async def stats_order_value_distribution():
    return await ok(_report(lambda: AnalyticsLogic.order_value_distribution()), "Order value distribution")


@analytics.route("/stats/repeat-customers", methods=["GET"], role=UserRole.MANAGER, operation="stats.repeat_customers")
async def stats_repeat_customers():
    return await ok(_report(lambda: AnalyticsLogic.repeat_customers()), "Repeat customers")
