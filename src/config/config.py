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


# Routes no ecom key may ever reach, whatever a tenant's settings say
# (settings.api_access.ecom_allow is validated against this, and
# check_api_key() removes them again at request time). Exact rules, then
# prefixes. They mint signed links, create tables, or manage staff users and
# platform data: a leaked storefront key must never reach them.
ECOM_NEVER_ALLOWED_ROUTES = {
    ("GET", "/api/pay-link/<invoice_id>/token"),
    ("GET", "/api/orders/<order_id>/link-token"),
    ("POST", "/api/setup-db"),
}
ECOM_NEVER_ALLOWED_PREFIXES = ("/api/platform/", "/api/users/", "/api/admin/")


def ecom_route_never_allowed(method, rule):
    return (method, rule) in ECOM_NEVER_ALLOWED_ROUTES or any(
        (rule or "").startswith(p) for p in ECOM_NEVER_ALLOWED_PREFIXES
    )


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
    routes = {(method, route) for method, route in pairs}
    # The platform default itself can never open a never-allowed route.
    return {r for r in routes if not ecom_route_never_allowed(*r)}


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
    # Shared platform sender (Phase 2 record, 2.2): used by every tenant
    # without its own verified sender, with the tenant's store name as
    # display name and its contact email as reply-to. Must be a verified SES
    # identity. Never Sweet Vanilla's sender.
    "SES_SHARED_SENDER": os.getenv("SES_SHARED_SENDER", ""),
    # Nominatim User-Agent, one platform value for all tenants (2.4).
    "GEOCODING_USER_AGENT": os.getenv("GEOCODING_USER_AGENT", "nahoana-tenant-db/1.0"),
    # Shared storefront origin, used for order-view links when a tenant has
    # no `urls.shop` setting of its own.
    "SHOP_CANONICAL_ORIGIN": os.getenv(
        "SHOP_CANONICAL_ORIGIN", "http://localhost:3000"
    ),
    "SES_ARN_TOPIC": os.getenv("SES_ARN_TOPIC", ""),
    # Business settings (store, tax, delivery pricing, email flags,
    # order-number prefix, branding) are per tenant: Tenant.settings, read
    # with current_settings() from src/config/tenant_settings.py (Phase 2).
    "PAGINATION": {
        "MAX_PAGE_SIZE": int(os.getenv("MAX_PAGE_SIZE", 100)),
        "DEFAULT_PAGE_SIZE": int(os.getenv("DEFAULT_PAGE_SIZE", 20)),
    },
    # In-memory read cache (src/services/cache.py), one per Lambda container.
    # MAX_ENTRIES bounds the whole cache; MAX_ENTRIES_PER_OWNER bounds one
    # tenant (or the platform tables), so one tenant can't evict the others.
    "CACHE": {
        "TTL_SECONDS": int(os.getenv("CACHE_TTL_SECONDS", 60)),
        "MAX_ENTRIES": int(os.getenv("CACHE_MAX_ENTRIES", 5000)),
        "MAX_ENTRIES_PER_OWNER": int(os.getenv("CACHE_MAX_ENTRIES_PER_OWNER", 1000)),
    },
    "SETUP_COMPLETED": _env_bool("SETUP_COMPLETED", default=False),
    "ECOM_ALLOWED_ROUTES": _load_ecom_allowed_routes(),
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
