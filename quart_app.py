import hmac
import re
import time
import os
from quart import Quart, request, g
import logging
import json
from decimal import Decimal
from mangum import Mangum
from src.business_logic.tenant.auth_logic import AuthLogic
from src.business_logic.tenant.db_setup import DbSetup
from src.business_logic.tenant.platform_access import PlatformAccess
from src.business_logic.tenant.user_logic import UserLogic

if os.getenv("ENVIRONMENT", "development") == "development":
    from dotenv import load_dotenv

    load_dotenv()


class DecimalEncoder(json.JSONEncoder):
    """Serialize Decimal values as strings to avoid JSON TypeError."""

    def default(self, obj):
        if isinstance(obj, Decimal):
            return str(obj)
        return super().default(obj)


# Blueprints are found and mounted by RouteRegistry.mount() (src/core/api/route_registry.py),
# from src/config/route_manifest.json.

# import config file
from src.config.config import config
from src.dao.tenant.tenant_api_key_dao import TenantApiKeyDAO
from src.dao.tenant.tenant_dao import TenantDAO
from src.models.tenant.tenant_api_key import ApiKeyScope
from src.config.route_roles import CONSOLE_PUBLIC_ROUTES, LOGOUT_ROUTE, NON_STAFF_ROUTES, VERSIONS_ROUTE, min_role
from src.exceptions import AuthError
from src.models.constants import ErrorCode
from src.core.api.response import auth_error_response, error_response, success_response
from src.core.api.api_lifecycle import ApiLifecycle
from src.services import audit, metrics, rate_limit, structured_logging
from src.core.api.error_mapper import install_error_mapper
from src.core.api.route_registry import RouteRegistry
from src.utils.tenant_context import clear_current_tenant, get_current_tenant_or_none, set_current_tenant

# Set up logging: JSON lines tagged with tenant_id, api_scope and request_id (Phase 6).
logger = logging.getLogger()
logger.setLevel(logging.INFO)
structured_logging.install(logger, json_logs=config["JSON_LOGS"])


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

# The shared admin console's key (nahoana-tenant-admin). Alone it reaches only
# CONSOLE_PUBLIC_ROUTES; every other call also needs a staff session token.
CONSOLE_API_KEY = config.get("X_API_KEY_CONSOLE")

# Routes that only make sense for a signed-in staff member: a tenant API key has no user.
STAFF_ONLY_ROUTES = frozenset({
    LOGOUT_ROUTE,
    ("POST", "/api/users/update-password"),
    ("POST", "/api/users/token/refresh"),
})


async def _unauthorized():
    logger.warning(f"Unauthorized access attempt to {request.path}")
    return await error_response("Unauthorized", 401)


async def _forbidden(error_code=None):
    if error_code:
        return await error_response("Forbidden", 403, error_code=error_code)
    return await error_response("Forbidden", 403)


READ_METHODS = ("GET", "HEAD", "OPTIONS")
# The one platform route that takes the platform key and a typed operator name: the tables (and so any operator) do
# not exist yet when it runs.
PLATFORM_BOOTSTRAP_ROUTES = frozenset({("POST", "/api/platform/setup-db")})
# Platform routes the console may call (its key plus the signed-in operator's bearer token): the tenant picker.
CONSOLE_OPERATOR_ROUTES = frozenset({
    ("GET", "/api/platform/tenants"),
    ("GET", "/api/platform/tenants/<tenant_id>"),
    ("POST", "/api/platform/tenants/<tenant_id>/enter"),
})
# What an operator inside a tenant (suspended or offboarding: read-only) may still do: end or extend the session.
READ_ONLY_EXEMPT_ROUTES = frozenset({("POST", "/api/users/logout"), ("POST", "/api/users/token/refresh")})
# An entered session has no account in the tenant: routes about one's own account make no sense.
ENTERED_FORBIDDEN_ROUTES = frozenset({("POST", "/api/users/update-password")})


async def _authenticate_operator():
    """The caller must carry the bearer token of a signed-in Nahoana operator; sets `g.operator`. Returns an
    error response, or None when allowed."""
    try:
        g.operator = PlatformAccess.validate_operator(_bearer_token())
    except AuthError as e:
        return await auth_error_response(e)
    g.api_scope = "platform"
    return None


def _bearer_token():
    header = request.headers.get("Authorization", "")
    scheme, _, token = header.partition(" ")
    return token.strip() if scheme.lower() == "bearer" and token.strip() else None


@app.before_request
async def begin_request():
    """First hook: start the request's log context and clock (Phase 6). The id comes from the caller's
    X-Request-Id when it sent a sane one, so a console or storefront request can be followed end to end."""
    sent = request.headers.get("X-Request-Id", "")
    g.request_id = structured_logging.begin_request(sent if re.fullmatch(r"[A-Za-z0-9._-]{8,64}", sent) else None)
    g.started = time.monotonic()


@app.before_request
async def check_api_key():
    """
    Resolve every request to exactly one tenant from its API key
    (docs/MULTI_TENANCY_ROADMAP.md, Phase 1). Callers never send a tenant id.

    - Tenant key: sha256(key) -> TenantApiKeys -> Tenants. Key and tenant
      must both be active. Sets g.api_scope ("admin" | "ecom"), g.tenant and
      the tenant context used for table names and the tenant_id check.
    - Console key (X_API_KEY_CONSOLE, Phase 4): the public auth routes alone;
      every other route also needs `Authorization: Bearer <staff token>`. The
      token is re-checked in full on every call (session, user and tenant read
      fresh), the tenant and role come from our own records, and the route's
      minimum role (src/config/route_roles.py) is enforced here. Staff calls run
      with g.api_scope = "admin" (admin-equivalent inside the tenant), plus
      g.user / g.role / g.session.
    - Platform key: only routes under /api/platform/, no tenant context.
    - Anything else: 401.
    """
    # Never let a tenant carry over from an earlier request in this container.
    clear_current_tenant()
    g.tenant = None
    g.api_scope = None
    g.user = None
    g.role = None
    g.session = None
    g.operator = None

    if request.path in EXEMPT_PATHS:
        return
    api_key = request.headers.get(API_KEY_HEADER)
    if not api_key:
        return await _unauthorized()

    # Role, storefront and console tables are keyed by the version-less rule, so /api/v1/orders/list
    # and /api/orders/list are the same route as far as access goes.
    rule = RouteRegistry.normalize(request.url_rule.rule) if request.url_rule else None
    is_platform_route = RouteRegistry.normalize(request.path).startswith(PLATFORM_ROUTE_PREFIX)

    method = request.method

    if PLATFORM_API_KEY and hmac.compare_digest(api_key, PLATFORM_API_KEY):
        if not is_platform_route:
            logger.warning(f"Platform key denied for {request.method} {request.path}")
            return await _forbidden()
        if (method, rule) in PLATFORM_BOOTSTRAP_ROUTES:
            # No operator can exist before the tables do: this one route takes the key and a named operator.
            if audit.platform_operator() is None:
                return await error_response(
                    f"This call must name who is acting: send the {audit.OPERATOR_HEADER} header (2-100 characters)",
                    400, error_code=ErrorCode.OPERATOR_REQUIRED)
            g.api_scope = "platform"
            return
        # Every other platform call: the platform key AND the bearer token of a signed-in Nahoana operator.
        return await _authenticate_operator()

    if CONSOLE_API_KEY and hmac.compare_digest(api_key, CONSOLE_API_KEY):
        if is_platform_route:
            if (method, rule) in CONSOLE_OPERATOR_ROUTES:   # the console's tenant picker, for a signed-in operator
                return await _authenticate_operator()
            return await _forbidden()
        if (method, rule) in CONSOLE_PUBLIC_ROUTES or (method, rule) == VERSIONS_ROUTE:
            g.api_scope = "console_public"  # the handler resolves the tenant from tenant_slug
            return
        try:
            session, user, tenant = AuthLogic.validate_access_token(_bearer_token())
        except AuthError as e:
            if (method, rule) == LOGOUT_ROUTE:  # logging out with a dead token is still a success
                g.api_scope = "console_public"
                return
            return await auth_error_response(e)
        if session.read_only and method not in READ_METHODS and (method, rule) not in READ_ONLY_EXEMPT_ROUTES:
            logger.warning(f"Write refused in a read-only tenant ({tenant.status}): {method} {request.path}")
            return await _forbidden(ErrorCode.TENANT_READ_ONLY)
        if session.operator and (method, rule) in ENTERED_FORBIDDEN_ROUTES:
            return await _forbidden(ErrorCode.ROLE_FORBIDDEN)
        # A route an NhBlueprint declares names its own minimum role; every other route is in route_roles.py.
        spec = RouteRegistry.spec_for(method, rule, RouteRegistry.version_of(request.path))
        declared_role = spec.role if spec is not None else None
        required = None if (method, rule) in NON_STAFF_ROUTES else (declared_role or min_role(method, rule))
        if required is None or UserLogic.rank(user.role) < UserLogic.rank(required):
            logger.warning(f"Role {user.role} denied for {method} {request.path}")
            return await _forbidden(ErrorCode.ROLE_FORBIDDEN)
        g.api_scope = "admin"
        g.user, g.role, g.session, g.tenant = user, user.role, session, tenant
        return

    key_record = TenantApiKeyDAO.find_active(api_key)
    if key_record is None:
        return await _unauthorized()
    tenant = TenantDAO.get(key_record.tenant_id)
    if tenant is None or not tenant.is_active:
        logger.warning(f"Inactive or missing tenant for key on {request.path}")
        return await _unauthorized()

    if is_platform_route:
        logger.warning(f"Tenant key denied for platform route {request.method} {request.path}")
        return await _forbidden()

    if (method, rule) in CONSOLE_PUBLIC_ROUTES or (method, rule) in STAFF_ONLY_ROUTES:
        logger.warning(f"Tenant key denied for console-only route {method} {request.path}")
        return await _forbidden()

    if key_record.scope == ApiKeyScope.ECOM:
        # Platform default + this tenant's ecom_allow - ecom_deny, never the
        # platform's never-allowed routes (settings.api_access, 2.12).
        # The platform default is the built-in / env list plus the routes NhBlueprints declare ecom=True;
        # a tenant's ecom_allow / ecom_deny still apply on top of it.
        platform_default = ECOM_ALLOWED_ROUTES | RouteRegistry.ecom_routes()
        if (request.method, rule) not in tenant.settings.api_access.ecom_routes(platform_default):
            logger.warning(f"Ecom key denied for {request.method} {request.path}")
            return await _forbidden()
    elif key_record.scope != ApiKeyScope.ADMIN:
        return await _unauthorized()

    g.api_scope = key_record.scope
    g.tenant = tenant
    set_current_tenant(tenant)


@app.before_request
async def enforce_rate_limit():
    """Per-tenant request limit (Phase 6). Runs after check_api_key, so only for a request that resolved to
    a tenant; platform calls and the health check are not counted. Over the limit: 429 with Retry-After."""
    tenant = g.get("tenant")
    scope = g.get("api_scope")
    structured_logging.set_scope(scope)
    if tenant is not None and scope in (ApiKeyScope.ADMIN, ApiKeyScope.ECOM):
        rate_limit.check_request(tenant, scope)


@app.after_request
async def record_request_metrics(response):
    """Per-tenant request, error and latency metrics, and the request id on every answer (Phase 6)."""
    response.headers["X-Request-Id"] = g.get("request_id") or structured_logging.current_request_id()
    if request.path not in EXEMPT_PATHS:
        metrics.emit("Requests")
        if response.status_code >= 500:
            metrics.emit("Errors")
        started = g.get("started")
        if started is not None:
            metrics.emit("Latency", round((time.monotonic() - started) * 1000, 1), "Milliseconds")
    return response


@app.after_request
async def tag_config_version(response):
    """Let the console notice a settings change without polling: every response made as a tenant
    carries that tenant's current config_version (fresh on staff calls, cached on key calls)."""
    tenant = get_current_tenant_or_none()
    if tenant is not None:
        response.headers["X-Tenant-Config-Version"] = str(tenant.config_version)
    return response


@app.teardown_request
async def clear_tenant(exc=None):
    clear_current_tenant()


# Register every blueprint under /api/<version>/... (and the unversioned /api/... legacy alias)
# as listed in src/config/route_manifest.json.
RouteRegistry.mount(app)

# One place for errors raised under a route (NhBaseException -> the standard response), and the API version
# lifecycle: Deprecation / Sunset headers, 410 for retired versions and routes, GET /api/versions.
install_error_mapper(app)
ApiLifecycle.install(app)


@app.route("/api/health", methods=["GET", "POST", "PUT", "DELETE"])
async def health():
    return {"status": "ok"}


# default route
@app.route("/", methods=["GET"])
async def serve():
    return await error_response("I'm a teapot", 418)


@app.errorhandler(401)
@app.errorhandler(403)
async def forbidden(e):
    """
    Handle 401 and 403 errors by returning a JSON error.
    """
    logger.error(f"403 Error: {e}")
    return await error_response("Forbidden", 403)


@app.errorhandler(404)
async def not_found(e):
    """
    Handle 404 errors by returning a JSON error.
    """
    logger.error(f"404 Error: {e}")
    return await error_response("The requested URL was not found on the server.", 404, path=request.path)


@app.errorhandler(500)
async def internal_server_error(e):
    """
    Handle 500 errors by returning a JSON error.
    """
    logger.error(f"500 Error: {e}", exc_info=True)
    return await error_response("Internal server error", 500)


@app.route("/api/platform/setup-db", methods=["POST"])
async def setup_platform_db():
    """
    Idempotent bootstrap of every table of this environment: the platform
    tables and the shared tenant tables (all tenants' records live in the
    same tables, keyed by tenant_id). Platform key only; it only ever creates
    missing tables. Adding a tenant needs no table.
    """

    outcome = DbSetup.setup_all_tables()
    failed = bool(outcome["errors"])
    data = {"tables": outcome["results"], "errors": outcome["errors"]}
    if failed:
        return await error_response("Some tables could not be created", 500, data=data)
    return await success_response("Tables are ready", data)



# prod
handler = Mangum(app)

# In Lambda, build the DynamoDB resource while the function initialises rather than on the first request: the init phase runs
# with full CPU and is not part of any caller's latency, and creating the resource (loading botocore's service model) costs
# ~150 ms. Outside Lambda (tests, local) it stays lazy, so a mock or a local endpoint set up after import still applies.
if os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
    from src.services.dynamodb_service import get_dynamodb
    get_dynamodb()


if __name__ == "__main__":
    app.run(port=5001, host="localhost", debug=True)
