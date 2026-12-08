import json
import os


def _env_bool(key, default=False):
    """Read an env var as a boolean. Handles string 'false'/'true' correctly."""
    val = os.getenv(key)
    if val is None:
        return default
    return val.strip().lower() in ("true", "1", "yes", "on")


# Routes callable by the ecom (shop-front) API key. Everything else is denied
# by default for that key — only the admin key has unrestricted access.
# Method/rule pairs must match the exact Quart/Werkzeug route rule strings
# (as registered by each blueprint's url_prefix + route path).
#
# This is the built-in default, used whenever the ECOM_ALLOWED_ROUTES env var
# is unset. Set that env var (JSON array of [method, route] pairs, e.g.
# '[["GET", "/api/items/list"], ["POST", "/api/orders/create"]]') and push it
# via `./build_lambda.sh --build false --env_action push` (or `diff`) to
# add/remove ecom-allowed routes without a code deploy.
_DEFAULT_ECOM_ALLOWED_ROUTES = [
    ["GET", "/api/markets/list"],
    ["GET", "/api/orders/full/<order_id>"],
    ["GET", "/api/invoices/id/<invoice_id>"],
    ["GET", "/api/payments/order/<order_id>"],
    ["GET", "/api/discounts/lookup"],
    ["GET", "/api/items/id/<item_id>"],
    ["GET", "/api/orders/id/<order_id>"],
    ["POST", "/api/preorders/create"],
    ["PUT", "/api/orders/update/<order_id>"],
    # order-view link token self-service edits (full/pay scope) — see
    # docs/ORDER_SELF_SERVICE_EDIT_DB_LAMBDA_IMPLEMENTATION_PLAN.md. Both
    # routes still gate on X-Order-Token scope inside the handler; this
    # allowlist entry only lets the ecom key reach the handler at all.
    ["PUT", "/api/orders/update/<order_id>/items"],
    ["PUT", "/api/orders/update/<order_id>/tip"],
    ["POST", "/api/orders/create"],
    ["POST", "/api/invoices/create"],
    ["POST", "/api/payments/create"],
    ["GET", "/api/items/list"],
    ["GET", "/api/categories/list"],
    ["GET", "/api/items/list/category/<category_id>"],
    ["POST", "/api/delivery/estimate"],
    ["POST", "/api/notifications/inquiry"],
    ["POST", "/api/notifications/order-confirmation"],
    # pay-link: gated by X-Pay-Link-Token (validate_pay_link_token), not
    # X-Order-Token. GET /api/pay-link/<invoice_id>/token (mint) is
    # deliberately absent — admin-only, enforced by omission from this set.
    ["GET", "/api/pay-link/<invoice_id>"],
    ["POST", "/api/pay-link/<invoice_id>/payments"],
]


def _load_ecom_allowed_routes():
    """Parse ECOM_ALLOWED_ROUTES env var (JSON array of [method, route] pairs).

    Falls back to _DEFAULT_ECOM_ALLOWED_ROUTES if the env var is unset or
    fails to parse (fail-safe to the known-good baseline, never fail-open).
    """
    raw = os.getenv("ECOM_ALLOWED_ROUTES")
    pairs = _DEFAULT_ECOM_ALLOWED_ROUTES
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list) and all(
                isinstance(p, list) and len(p) == 2 for p in parsed
            ):
                pairs = parsed
        except (ValueError, TypeError):
            pairs = _DEFAULT_ECOM_ALLOWED_ROUTES
    return {(method, route) for method, route in pairs}


config = {
    "DYNAMODB_HOST": os.environ.get("host", "http://localhost:8000"),
    "ENVIRONMENT": os.getenv("ENVIRONMENT", "development"),
    # Environment prefix, prepended to every table name before the tenant's
    # own prefix: TABLE_PREFIX + tenant.table_prefix + base name, e.g.
    # "nh_test_" + "acme_" + "Orders". Platform tables (Tenants,
    # TenantApiKeys) get only this prefix. See BaseModel.get_table_name().
    # Owner rule (2026-12-07): "nh_" for the prod Lambda, "nh_test_" for the
    # test Lambda. Enforced in production by _check_table_prefix() below.
    "TABLE_PREFIX": os.getenv("TABLE_PREFIX", ""),
    "ADMIN_URL": os.getenv("ADMIN_URL", "http://localhost:4000/"),
    # Tenant API keys live hashed in the TenantApiKeys table (one set per
    # tenant), not in env. The only env key is the platform key, for routes
    # under /api/platform/. No default: unset means no platform access.
    "X_API_KEY_PLATFORM": os.getenv("X_API_KEY_PLATFORM"),
    # Signs/verifies X-Pay-Link-Token (sw-db-lambda only — never shared with
    # sw-admin-console or sw-shop-front-lambda). No default for the same
    # fail-closed reason as the API keys above.
    "PAY_LINK_TOKEN_SECRET": os.getenv("PAY_LINK_TOKEN_SECRET"),
    "MAX_PAY_LINK_TTL_SECONDS": int(os.getenv("MAX_PAY_LINK_TTL_SECONDS", 30 * 24 * 60 * 60)),
    # Signs/verifies the derived order-view link token (a second, read-only
    # form of X-Order-Token) — sw-db-lambda only, never shared with
    # sw-admin-console or sw-ecom-lambda. No default for the same
    # fail-closed reason as the API keys above.
    "ORDER_LINK_TOKEN_SECRET": os.getenv("ORDER_LINK_TOKEN_SECRET"),
    "MAX_ORDER_LINK_TTL_SECONDS": int(os.getenv("MAX_ORDER_LINK_TTL_SECONDS", 7 * 24 * 60 * 60)),
    "AWS_ACCESS_KEY_ID": os.getenv("AWS_ACCESS_KEY_ID", ""),
    "AWS_SECRET_ACCESS_KEY": os.getenv("AWS_SECRET_ACCESS_KEY", ""),
    "AWS_REGION": os.getenv("REGION", "ca-central-1"),
    "STATIC_BUCKET_NAME": os.getenv("STATIC_BUCKET_NANE", ""),
    "STATIC_BUCKET_PATH": os.getenv("STATIC_BUCKET_PATH", ""),
    "BUCKET_PATH_SET": True if os.getenv("STATIC_BUCKET_NANE") is not None else False,
    "SES_SOURCE_EMAIL": os.getenv(
        "SES_SOURCE_EMAIL", os.getenv("SOURCE_EMAIL", "")
    ),
    "SHOP_CANONICAL_ORIGIN": os.getenv(
        "SHOP_CANONICAL_ORIGIN", "http://localhost:3000"
    ),
    "SES_ARN_TOPIC": os.getenv("SES_ARN_TOPIC", ""),
    "NB_TAX_RATE": os.getenv("NB_TAX_RATE", 0.15),
    "DELIVERY_TAXABLE": _env_bool("DELIVERY_TAXABLE", default=False),
    "TIP_TAXABLE": _env_bool("TIP_TAXABLE", default=False),
    "STORE_ADDRESS": {
        "street_name": os.getenv("STORE_ADDRESS_STREET_NAME", ""),
        "city": os.getenv("STORE_ADDRESS_CITY", ""),
        "state": os.getenv("STORE_ADDRESS_STATE", "NB"),
        "latitude": os.getenv("STORE_ADDRESS_LATITUDE", ""),
        "longitude": os.getenv("STORE_ADDRESS_LONGITUDE", ""),
        "postal_code": os.getenv("STORE_ADDRESS_POSTAL_CODE", ""),
        "country": os.getenv("STORE_ADDRESS_COUNTRY", "CANADA"),
        "phone": os.getenv("STORE_ADDRESS_PHONE", ""),
        "email": os.getenv("STORE_ADDRESS_EMAIL", ""),
    },
    "DELIVERY_PRICING": {
        "base_price": float(os.getenv("DELIVERY_BASE_PRICE", 6.00)),
        "per_km_price": float(os.getenv("DELIVERY_PER_KM_PRICE", 0.55)),
        "max_distance_km": int(os.getenv("DELIVERY_MAX_DISTANCE_KM", 50)),
        "free_delivery_threshold": float(os.getenv("DELIVERY_FREE_THRESHOLD", 250.00)),
        "default_price": float(os.getenv("DELIVERY_DEFAULT_PRICE", 15.00)),
    },
    "PAGINATION": {
        "MAX_PAGE_SIZE": int(os.getenv("MAX_PAGE_SIZE", 100)),
        "DEFAULT_PAGE_SIZE": int(os.getenv("DEFAULT_PAGE_SIZE", 20)),
    },
    "STORE_EMAIL": os.getenv("STORE_EMAIL", ""),
    "STORE_NAME": os.getenv("STORE_NAME", ""),
    "CUSTOM_PRODUCT_SUBJECT": os.getenv(
        "CUSTOM_PRODUCT_SUBJECT", "Custom Order Inquiry"
    ),
    "SETUP_COMPLETED": _env_bool("SETUP_COMPLETED", default=False),
    # Global kill switch for the order confirmation email — gated inside
    # send_order_confirmation() (notification_management.py), the single
    # choke point shared by POST /api/notifications/order-confirmation and
    # preorder creation's fire-and-forget send. Defaults to on so prod
    # behavior is unchanged; set to false for test/staging environments
    # (e.g. test-sw-db-lambda's .env.test) to stop real emails going out
    # during testing without touching per-request payload flags.
    "SEND_ORDER_CONFIRMATION_EMAIL": _env_bool("SEND_ORDER_CONFIRMATION_EMAIL", default=True),
    # Global kill switch for the order UPDATE email — separate flag from the
    # one above since this is new behavior with no prior default to
    # preserve. Off by default (opt-in) — gated inside
    # send_order_update_notification() (notification_management.py), called
    # fire-and-forget from the three order-update handlers
    # (PUT /orders/update/<id>, .../items, .../tip).
    "SEND_ORDER_UPDATE_EMAIL": _env_bool("SEND_ORDER_UPDATE_EMAIL", default=False),
    # TTL for the derived order-view link token minted into that update
    # email's "View my order" link (the real access_token can't be reused
    # for this — it only ever exists in memory during order creation).
    # Capped at MAX_ORDER_LINK_TTL_SECONDS at mint time, same as the
    # admin-triggered mint endpoint.
    "ORDER_UPDATE_LINK_TTL_SECONDS": int(os.getenv("ORDER_UPDATE_LINK_TTL_SECONDS", 7 * 24 * 60 * 60)),
    "ECOM_ALLOWED_ROUTES": _load_ecom_allowed_routes(),
    # Tenant prefix for human-readable order/invoice numbers
    # ("{PREFIX}-{YYMMDD}-{RANDOM}", see docs/ORDER_NUMBER_HUMAN_READABLE_REQUEST.md).
    # Shared by Order.order_number and Invoice.invoice_number — one tenant, one prefix.
    "ORDER_NUMBER_TENANT_PREFIX": os.getenv("ORDER_NUMBER_TENANT_PREFIX", "NH"),
}


# Every table this backend touches must start with "nh_" in production.
# The AWS account is shared with Sweet Vanilla, whose tables are unprefixed
# ("Orders", "Clients", ...): this makes them unreachable from here, even by
# a misconfigured deployment. Checked at import, so a bad deployment fails on
# cold start instead of serving traffic.
ALLOWED_TABLE_PREFIXES = ("nh_", "nh_test_")


def _check_table_prefix():
    if config["ENVIRONMENT"] != "production":
        return
    if config["TABLE_PREFIX"] not in ALLOWED_TABLE_PREFIXES:
        raise RuntimeError(
            f"TABLE_PREFIX must be one of {ALLOWED_TABLE_PREFIXES} in production "
            f"(got {config['TABLE_PREFIX']!r}): 'nh_' for the prod Lambda, "
            "'nh_test_' for the test Lambda."
        )


_check_table_prefix()
