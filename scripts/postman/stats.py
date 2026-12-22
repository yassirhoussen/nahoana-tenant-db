"""Postman collection for /api/stats (docs/new/ANALYTICS_HANDLER.md)."""
from scripts.postman.builder import collection, common_folders, folder, req

REPORTS = ("average-order-value", "order-value-distribution", "orders-per-client", "orders-per-item",
           "repeat-customers", "revenue-per-client", "status-distribution")


def build():
    c = common_folders()
    return collection(
        "nahoana-tenant-db: analytics",
        "Read-only reports over the tenant's orders. Staff only (a storefront key is refused). See docs/HOWTO/HOWTO_POSTMAN.md.",
        {},
        c["health"],
        folder(
            "1. Dashboard and revenue",
            c["login"],
            req("Dashboard (VIEWER or above)", "GET", "/api/stats/dashboard", key="console_key", bearer=True, expect=200),
            req("Revenue (monthly)", "GET", "/api/stats/revenue", key="console_key", bearer=True, expect=200, query={"period": "monthly"}),
            req("Revenue by source", "GET", "/api/stats/revenue-by-source", key="console_key", bearer=True, expect=200),
            req("By market", "GET", "/api/stats/by-market", key="console_key", bearer=True, expect=200, query={"period": "monthly"}),
            req("Period report (fees by source, tax paid, by payment type, delivery orders, outstanding, committed)", "GET", "/api/stats/period-report",
                key="console_key", bearer=True, expect=200, query={"from": "2026-01-01", "to": "2026-12-31"},
                desc="Window numbers for payments and orders dated from..to (at most 366 days); `outstanding` and `committed_revenue` are as of now."),
            req("Period report: window missing (400)", "GET", "/api/stats/period-report", key="console_key", bearer=True, expect=400),
            req("Revenue: no period (400)", "GET", "/api/stats/revenue", key="console_key", bearer=True, expect=400),
        ),
        folder(
            "2. Order statistics",
            *[req(name, "GET", f"/api/stats/stats/{name}", key="console_key", bearer=True, expect=200) for name in REPORTS],
            req("Advanced order statistics", "GET", "/api/stats/stats/orders/advanced", key="console_key", bearer=True, expect=200),
            req("Revenue by month", "GET", "/api/stats/stats/revenue/by/month", key="console_key", bearer=True, expect=200, query={"year": 2027}),
            req("Top items by month", "GET", "/api/stats/stats/top-items/by/month", key="console_key", bearer=True, expect=200, query={"year": 2027}),
        ),
        folder(
            "3. Refused",
            req("Storefront key (403)", "GET", "/api/stats/dashboard", key="ecom_key", expect=403),
            req("No key (401)", "GET", "/api/stats/dashboard", key=None, expect=401),
        ),
    )
