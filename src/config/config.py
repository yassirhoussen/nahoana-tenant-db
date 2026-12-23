import json
import re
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
    ["GET", "/api/versions"],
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
    # docs/archive/ORDER_SELF_SERVICE_EDIT_DB_LAMBDA_IMPLEMENTATION_PLAN.md. Both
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
    ["POST", "/api/pay-link/<invoice_id>/intent"],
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
ECOM_NEVER_ALLOWED_PREFIXES = ("/api/platform/", "/api/users/", "/api/admin/", "/api/tenants/", "/api/audit/")


def ecom_route_never_allowed(method, rule):
    return (method, rule) in ECOM_NEVER_ALLOWED_ROUTES or any(
        (rule or "").startswith(p) for p in ECOM_NEVER_ALLOWED_PREFIXES
    )


_DEFAULT_SUPPORT_ENTRIES = [{"id": "nahoana-support", "name": "Nahoana Support"}]
_SUPPORT_ENTRY_ID = re.compile(r"^[a-z][a-z0-9-]{2,39}$")


def _load_support_entries():
    """PLATFORM_SUPPORT_ENTRIES: a JSON list of {"id", "name"}, the names a Nahoana operator can act under inside a
    tenant. Falls back to the built-in single entry when unset or not valid (fail-safe, never empty)."""
    raw = os.getenv("PLATFORM_SUPPORT_ENTRIES", "").strip()
    if not raw:
        return list(_DEFAULT_SUPPORT_ENTRIES)
    try:
        entries = json.loads(raw)
        ok = (isinstance(entries, list) and entries and all(
            isinstance(e, dict) and _SUPPORT_ENTRY_ID.match(str(e.get("id", ""))) and str(e.get("name", "")).strip()
            for e in entries) and len({e["id"] for e in entries}) == len(entries))
        if ok:
            return [{"id": e["id"], "name": str(e["name"]).strip()[:60]} for e in entries]
    except ValueError:
        pass
    return list(_DEFAULT_SUPPORT_ENTRIES)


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


_DEFAULT_ANALYTICS_TTL = 900   # seconds a /api/stats result is kept: 15 minutes, reports are not real-time (owner, 2026-12-22)

config = {
    "DYNAMODB_HOST": os.environ.get("DYNAMODB_HOST") or os.environ.get("host") or "http://localhost:8000",
    "ENVIRONMENT": os.getenv("ENVIRONMENT", "development"),
    # Environment prefix, prepended to every table name: TABLE_PREFIX + base
    # name, e.g. "nh_test_" + "Orders". All tenants share these tables; each
    # record is keyed by tenant_id (Phase 3 record 3.8). See
    # BaseModel.get_table_name() / table_key_schema().
    # Owner rule (2026-12-07): "nh_" for the prod Lambda, "nh_test_" for the
    # test Lambda. Enforced in production by _check_table_prefix() below.
    "TABLE_PREFIX": os.getenv("TABLE_PREFIX", ""),
    "ADMIN_URL": os.getenv("ADMIN_URL", "http://localhost:4000/"),
    # Tenant API keys live hashed in the TenantApiKeys table (one set per
    # tenant), not in env. The only env key is the platform key, for routes
    # under /api/platform/. No default: unset means no platform access.
    "X_API_KEY_PLATFORM": os.getenv("X_API_KEY_PLATFORM"),
    # Console key (Phase 4): held only by the shared admin console
    # (nahoana-tenant-admin). On its own it reaches only the login, OTP,
    # forgot/reset-password and tenant lookup routes; every other route also
    # needs a valid staff access token. No default (fail closed).
    "X_API_KEY_CONSOLE": os.getenv("X_API_KEY_CONSOLE"),
    # Signs/verifies X-Pay-Link-Token (sw-db-lambda only — never shared with
    # sw-admin-console or sw-shop-front-lambda). No default for the same
    # fail-closed reason as the API keys above.
    "PAY_LINK_TOKEN_SECRET": os.getenv("PAY_LINK_TOKEN_SECRET"),
    "MAX_PAY_LINK_TTL_SECONDS": int(os.getenv("MAX_PAY_LINK_TTL_SECONDS", 30 * 24 * 60 * 60)),
    "PAYMENT_INTENT_TTL_SECONDS": int(os.getenv("PAYMENT_INTENT_TTL_SECONDS", 15 * 60)),   # how long a payment intent can be used to record a charge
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
    # Seconds a report result (GET /api/stats/...) is kept per tenant in a warm container; 0 turns it off.
    "ANALYTICS_CACHE_TTL_SECONDS": int(os.getenv("ANALYTICS_CACHE_TTL_SECONDS", _DEFAULT_ANALYTICS_TTL)),
    "CACHE": {
        "TTL_SECONDS": int(os.getenv("CACHE_TTL_SECONDS", 60)),
        "MAX_ENTRIES": int(os.getenv("CACHE_MAX_ENTRIES", 5000)),
        "MAX_ENTRIES_PER_OWNER": int(os.getenv("CACHE_MAX_ENTRIES_PER_OWNER", 1000)),
        # A whole-table scan (BaseDAO.scan_cached) is one cache entry; above this many records it is not
        # cached (one tenant's big table must not hold the container's memory).
        "SCAN_MAX_RECORDS": int(os.getenv("CACHE_SCAN_MAX_RECORDS", 2000)),
        # Off by default. On: every write to a cacheable tenant table also bumps a counter on the tenant's row
        # (one more write), which every staff request already reads fresh, so a container notices another
        # container's write to a cached list at once instead of when the TTL runs out.
        "VERSION_STAMP": os.getenv("CACHE_VERSION_STAMP", "false").strip().lower() in ("1", "true", "yes"),
    },
    # Per-tenant limits (Phase 6, owner answer 6.Q1). A tenant's `limits` settings override these.
    # 0 = no limit. Requests count per tenant and key scope in a one-minute window; the email cap is per day.
    "LIMITS": {
        "ADMIN_REQUESTS_PER_MINUTE": int(os.getenv("LIMIT_ADMIN_REQUESTS_PER_MINUTE", 600)),
        "ECOM_REQUESTS_PER_MINUTE": int(os.getenv("LIMIT_ECOM_REQUESTS_PER_MINUTE", 300)),
        "EMAILS_PER_DAY": int(os.getenv("LIMIT_EMAILS_PER_DAY", 500)),
        # Staff sign-in emails (one-time codes, reset codes, set-password links), counted apart from the above
        "STAFF_EMAILS_PER_DAY": int(os.getenv("LIMIT_STAFF_EMAILS_PER_DAY", 100)),
        # Address lookups (Nominatim, 1 request/second for the whole platform); past it, the default fee applies
        "GEOCODES_PER_DAY": int(os.getenv("LIMIT_GEOCODES_PER_DAY", 2000)),
    },
    # Tenant lifecycle (Phase 7, docs/multi-tenancy/PHASE_07_TENANT_LIFECYCLE.md)
    "LIFECYCLE": {
        # Private bucket the offboarding export is written to (owner answer 7.Q2). The ARN given was
        # arn:aws:s3:::nahona-db-tenant-offboarding (sic).
        "OFFBOARDING_BUCKET": os.getenv("OFFBOARDING_BUCKET", "nahona-db-tenant-offboarding"),
        # Empty = the bucket's default encryption (SSE-S3). A KMS key id/ARN makes every export object aws:kms.
        "OFFBOARDING_KMS_KEY_ID": os.getenv("OFFBOARDING_KMS_KEY_ID", ""),
        # Days between offboarding and the earliest deletion of a tenant's records (owner answer 7.Q1).
        "OFFBOARDING_RETENTION_DAYS": int(os.getenv("OFFBOARDING_RETENTION_DAYS", 90)),
        # A tenant API key older than this is due for rotation (owner answer 7.Q3).
        "KEY_ROTATION_DAYS": int(os.getenv("KEY_ROTATION_DAYS", 90)),
    },
    # Nahoana operators (docs/multi-tenancy/TENANT_LIFECYCLE_DESIGN.md, Option B). An operator is a SUPER_ADMIN user
    # of the operator tenant (the fixed constant `OPERATOR_TENANT_ID` in src/models/constants.py); signed in, they can call the platform API and enter any tenant as a support entry.
    "PLATFORM": {
        "SUPPORT_ENTRIES": _load_support_entries(),
    },
    # Log lines as JSON objects tagged with tenant_id, api_scope and request_id (Phase 6). "false" keeps plain text.
    "JSON_LOGS": os.getenv("JSON_LOGS", "true").strip().lower() in ("1", "true", "yes"),
    # Most entries one bulk request may carry (each costs a read and a write).
    "BULK_MAX_ENTRIES": int(os.getenv("BULK_MAX_ENTRIES", 200)),
    "ECOM_ALLOWED_ROUTES": _load_ecom_allowed_routes(),
    # Audit log (Phase 4B): records are kept this long (DynamoDB TTL), a read or export covers at
    # most this many days, and an export refuses more than this many rows.
    "AUDIT": {
        "RETENTION_DAYS": int(os.getenv("AUDIT_RETENTION_DAYS", 400)),
        "MAX_WINDOW_DAYS": int(os.getenv("AUDIT_MAX_WINDOW_DAYS", 30)),
        "EXPORT_MAX_ROWS": int(os.getenv("AUDIT_EXPORT_MAX_ROWS", 50000)),
    },
    # Staff sessions, one-time codes, login limits and password rules
    # (Phase 4 records 4.5, 4.13). Platform-wide in v1.
    "STAFF_AUTH": {
        "SESSION_MINUTES": int(os.getenv("STAFF_SESSION_MINUTES", 30)),
        "REFRESH_THRESHOLD_MINUTES": int(os.getenv("STAFF_REFRESH_THRESHOLD_MINUTES", 10)),
        "ABSOLUTE_MAX_MINUTES": int(os.getenv("STAFF_ABSOLUTE_MAX_MINUTES", 240)),
        "CHALLENGE_MINUTES": int(os.getenv("STAFF_CHALLENGE_MINUTES", 5)),
        "OTP_MAX_ATTEMPTS": int(os.getenv("STAFF_OTP_MAX_ATTEMPTS", 5)),
        "OTP_MAX_RESENDS": int(os.getenv("STAFF_OTP_MAX_RESENDS", 3)),
        "LOGIN_MAX_FAILURES": int(os.getenv("STAFF_LOGIN_MAX_FAILURES", 5)),
        "LOGIN_WINDOW_MINUTES": int(os.getenv("STAFF_LOGIN_WINDOW_MINUTES", 15)),
        "LOGIN_LOCK_MINUTES": int(os.getenv("STAFF_LOGIN_LOCK_MINUTES", 15)),
        "IP_LIMIT": int(os.getenv("STAFF_IP_LIMIT", 50)),
        "IP_WINDOW_MINUTES": int(os.getenv("STAFF_IP_WINDOW_MINUTES", 15)),
        "RESET_LIMIT": int(os.getenv("STAFF_RESET_LIMIT", 5)),  # forgot/reset tries per tenant+username per window
        "RESET_CODE_MINUTES": int(os.getenv("STAFF_RESET_CODE_MINUTES", 30)),  # forgot-password code lifetime
        "RESET_CODE_MAX_FAILURES": int(os.getenv("STAFF_RESET_CODE_MAX_FAILURES", 5)),  # wrong codes before the code dies
        "FORGOT_MIN_SECONDS": float(os.getenv("STAFF_FORGOT_MIN_SECONDS", 1.0)),  # forgot-password answers no faster than this
        "PASSWORD_MIN_LENGTH": int(os.getenv("STAFF_PASSWORD_MIN_LENGTH", 12)),
        "PASSWORD_MAX_LENGTH": int(os.getenv("STAFF_PASSWORD_MAX_LENGTH", 128)),
        "SET_PASSWORD_LINK_MINUTES": int(os.getenv("STAFF_SET_PASSWORD_LINK_MINUTES", 60 * 24)),
    },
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
