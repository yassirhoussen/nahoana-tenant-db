import hmac
import os
from quart import Quart, jsonify, request, g
import logging
import json
from decimal import Decimal
from mangum import Mangum

if os.getenv("ENVIRONMENT", "development") == "development":
    from dotenv import load_dotenv

    load_dotenv()


class DecimalEncoder(json.JSONEncoder):
    """Serialize Decimal values as strings to avoid JSON TypeError."""

    def default(self, obj):
        if isinstance(obj, Decimal):
            return str(obj)
        return super().default(obj)


# Import your handlers here
from src.handlers.category_management import category_management
from src.handlers.order_management import order_management
from src.handlers.item_management import item_management
from src.handlers.discount_management import discount_management
from src.handlers.client_management import client_management
from src.handlers.order_tracking import order_tracking
from src.handlers.user_management import user_management
from src.handlers.payment_management import payment_management
from src.handlers.invoice_management import invoices_management
from src.handlers.preorder_management import preorder_management
from src.handlers.market_management import market_management
from src.handlers.analytics import analytics
from src.handlers.delivery_management import delivery_management
from src.handlers.notification_management import notification_management
from src.handlers.pay_link_management import pay_link_management

# import config file
from src.config.config import config
from src.dao.tenant_api_key_dao import TenantApiKeyDAO
from src.dao.tenant_dao import TenantDAO
from src.models.tenant_api_key import ApiKeyScope
from src.utils.tenant_context import clear_current_tenant, set_current_tenant

# Set up logging
logger = logging.getLogger()
logger.setLevel(logging.INFO)


app = Quart(__name__)
app.json_encoder = DecimalEncoder  # Handle Decimal in all JSON responses
app.env = config.get("ENVIRONMENT")  # 'production'
if app.env == "production":
    app.config["DEBUG"] = False
else:
    app.config["DEBUG"] = True


API_KEY_HEADER = "X-API-KEY"

# Platform key: tenant-independent operations under /api/platform/ only
# (e.g. creating the registry tables). No default: unset means no platform
# access at all. A tenant key can never reach /api/platform/.
PLATFORM_API_KEY = config.get("X_API_KEY_PLATFORM")
PLATFORM_ROUTE_PREFIX = "/api/platform/"

# Routes callable by a tenant's ecom (storefront) key. Everything else is
# denied by default for that key; a tenant's admin key is unrestricted within
# its own tenant. Sourced from config (ECOM_ALLOWED_ROUTES env var, falling
# back to a built-in default) so routes can be added/removed via env var push
# without a code deploy — see src/config/config.py.
ECOM_ALLOWED_ROUTES = config.get("ECOM_ALLOWED_ROUTES")

EXEMPT_PATHS = ("/api/health", "/")


def _unauthorized():
    logger.warning(f"Unauthorized access attempt to {request.path}")
    return jsonify({"error": "Unauthorized"}), 401


@app.before_request
async def check_api_key():
    """
    Resolve every request to exactly one tenant from its API key
    (docs/MULTI_TENANCY_ROADMAP.md, Phase 1). Callers never send a tenant id.

    - Tenant key: sha256(key) -> TenantApiKeys -> Tenants. Key and tenant
      must both be active. Sets g.api_scope ("admin" | "ecom"), g.tenant and
      the tenant context used for table names and the tenant_id check.
    - Platform key: only routes under /api/platform/, no tenant context.
    - Anything else: 401.
    """
    # Never let a tenant carry over from an earlier request in this container.
    clear_current_tenant()
    g.tenant = None
    g.api_scope = None

    if request.path in EXEMPT_PATHS:
        return
    api_key = request.headers.get(API_KEY_HEADER)
    if not api_key:
        return _unauthorized()

    rule = request.url_rule.rule if request.url_rule else None
    is_platform_route = request.path.startswith(PLATFORM_ROUTE_PREFIX)

    if PLATFORM_API_KEY and hmac.compare_digest(api_key, PLATFORM_API_KEY):
        if not is_platform_route:
            logger.warning(f"Platform key denied for {request.method} {request.path}")
            return jsonify({"error": "Forbidden"}), 403
        g.api_scope = "platform"
        return

    key_record = TenantApiKeyDAO.find_active(api_key)
    if key_record is None:
        return _unauthorized()
    tenant = TenantDAO.get(key_record.tenant_id)
    if tenant is None or not tenant.is_active:
        logger.warning(f"Inactive or missing tenant for key on {request.path}")
        return _unauthorized()

    if is_platform_route:
        logger.warning(f"Tenant key denied for platform route {request.method} {request.path}")
        return jsonify({"error": "Forbidden"}), 403

    if key_record.scope == ApiKeyScope.ECOM:
        # Platform default + this tenant's ecom_allow - ecom_deny, never the
        # platform's never-allowed routes (settings.api_access, 2.12).
        if (request.method, rule) not in tenant.settings.api_access.ecom_routes(ECOM_ALLOWED_ROUTES):
            logger.warning(f"Ecom key denied for {request.method} {request.path}")
            return jsonify({"error": "Forbidden"}), 403
    elif key_record.scope != ApiKeyScope.ADMIN:
        return _unauthorized()

    g.api_scope = key_record.scope
    g.tenant = tenant
    set_current_tenant(tenant)


@app.teardown_request
async def clear_tenant(exc=None):
    clear_current_tenant()


# Register blueprint for API endpoints
app.register_blueprint(client_management, url_prefix="/api/clients")
app.register_blueprint(order_management, url_prefix="/api/orders")
app.register_blueprint(order_tracking, url_prefix="/api/tracking")
app.register_blueprint(user_management, url_prefix="/api/users")
app.register_blueprint(item_management, url_prefix="/api/items")
app.register_blueprint(category_management, url_prefix="/api/categories")
app.register_blueprint(discount_management, url_prefix="/api/discounts")
app.register_blueprint(payment_management, url_prefix="/api/payments")
app.register_blueprint(invoices_management, url_prefix="/api/invoices")
app.register_blueprint(preorder_management, url_prefix="/api/preorders")
app.register_blueprint(analytics, url_prefix="/api/stats")
app.register_blueprint(market_management, url_prefix="/api/markets")
app.register_blueprint(delivery_management, url_prefix="/api/delivery")
app.register_blueprint(notification_management, url_prefix="/api/notifications")
app.register_blueprint(pay_link_management, url_prefix="/api/pay-link")


@app.route("/api/health", methods=["GET", "POST", "PUT", "DELETE"])
async def health():
    return {"status": "ok"}


# default route
@app.route("/", methods=["GET"])
async def serve():
    return jsonify({"error": "I'm a teapot"}), 418


@app.errorhandler(401)
@app.errorhandler(403)
async def forbidden(e):
    """
    Handle 401 and 403 errors by returning a JSON error.
    """
    logger.error(f"403 Error: {e}")
    return jsonify({"error": "Forbidden"}), 403


@app.errorhandler(404)
async def not_found(e):
    """
    Handle 404 errors by returning a JSON error.
    """
    logger.error(f"404 Error: {e}")
    return (
        jsonify(
            {
                "error": "Not found",
                "message": "The requested URL was not found on the server.",
                "path": request.path,
            }
        ),
        404,
    )


@app.errorhandler(500)
async def internal_server_error(e):
    """
    Handle 500 errors by returning a JSON error.
    """
    logger.error(f"500 Error: {e}", exc_info=True)
    return jsonify({"error": "Internal server error"}), 500


@app.route("/api/platform/setup-db", methods=["POST"])
async def setup_platform_db():
    """
    Idempotent bootstrap of the platform tables (Tenants, TenantApiKeys).
    Platform key only. Not affected by SETUP_COMPLETED: it only ever creates
    missing tables.
    """
    from src.utils.db_setup import setup_platform_tables

    outcome = setup_platform_tables()
    failed = bool(outcome["errors"])
    return (
        jsonify(
            {
                "status": "error" if failed else "success",
                "tables": outcome["results"],
                "errors": outcome["errors"],
            }
        ),
        500 if failed else 200,
    )


@app.route("/api/setup-db", methods=["POST"])
async def setup_db():
    """
    Idempotent DynamoDB table bootstrap for the CALLING TENANT's tables
    (resolved from its API key). No payload required.
    Blocked when SETUP_COMPLETED env var is truthy.
    """
    if g.get("api_scope") != ApiKeyScope.ADMIN:
        return jsonify({"error": "Forbidden"}), 403
    if config.get("SETUP_COMPLETED", False):
        return (
            jsonify(
                {
                    "status": "error",
                    "message": "SETUP_COMPLETED is set — setup is locked.",
                }
            ),
            400,
        )

    from src.utils.db_setup import setup_all_tables

    outcome = setup_all_tables()

    status = "error" if outcome["errors"] else "success"
    http_status = 500 if outcome["errors"] else 200
    return (
        jsonify(
            {
                "status": status,
                "tables": outcome["results"],
                "errors": outcome["errors"],
            }
        ),
        http_status,
    )


# prod
handler = Mangum(app)

if __name__ == "__main__":
    app.run(port=5001, host="localhost", debug=True)
