import hashlib
import hmac
import secrets
import time

from src.config.config import config
from src.utils.caller import scope_of
from src.utils.token_keys import tenant_token_key

TOKEN_HEADER = "X-Order-Token"


def generate_access_token() -> str:
    return secrets.token_urlsafe(24)


def hash_access_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# Ascending order matters: index comparison is how a higher scope is made to
# satisfy a lower requirement (pay implies read, full implies pay implies
# read). "full" is the item/delivery/promo-edit capability — see
# docs/ORDER_SELF_SERVICE_EDIT_DB_LAMBDA_IMPLEMENTATION_PLAN.md. Note the one
# exception to "higher always works": PUT .../tip requires only "pay", not
# "full" — a pay-scope token satisfies it directly (not via escalation), and
# a full-scope token satisfies it too via the hierarchy, but a full-scope
# token does NOT imply "pay is enough for /items" — required_scope="full" on
# /items still needs an actual full-scope (or better, once such a value
# exists) token; the hierarchy only ever helps a higher scope satisfy a
# lower requirement, never the reverse.
ORDER_LINK_SCOPE_HIERARCHY = ("read", "pay", "full")


def _scope_satisfies(token_scope: str, required_scope: str) -> bool:
    if token_scope not in ORDER_LINK_SCOPE_HIERARCHY or required_scope not in ORDER_LINK_SCOPE_HIERARCHY:
        return False
    return ORDER_LINK_SCOPE_HIERARCHY.index(token_scope) >= ORDER_LINK_SCOPE_HIERARCHY.index(required_scope)


def _sign_order_link(order_id: str, token_scope: str, exp: int) -> str:
    key = tenant_token_key(config.get("ORDER_LINK_TOKEN_SECRET"))
    message = f"{order_id}:{token_scope}:{exp}".encode()
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def mint_order_link_token(order, exp: int, token_scope: str) -> str:
    return f"{exp}.{token_scope}.{_sign_order_link(order.order_id, token_scope, exp)}"


def _derived_order_link_scope_satisfies(order, provided: str, required_scope: str) -> bool:
    """Validates the derived "<exp>.<scope>.<hmac_hex>" order-view link token
    form and checks its embedded scope satisfies required_scope (hierarchy:
    pay implies read). Never call with required_scope=None — write endpoints
    that grant no scope reject the derived form before reaching here.
    """
    parts = provided.split(".", 2)
    if len(parts) != 3:
        return False
    exp_str, token_scope, hmac_hex = parts
    if not exp_str.isdigit() or token_scope not in ORDER_LINK_SCOPE_HIERARCHY:
        return False
    exp = int(exp_str)
    if exp <= int(time.time()):
        return False
    # Supersession — only the most-recently-minted token is ever live,
    # regardless of its scope.
    if getattr(order, "active_order_link_exp", None) != exp:
        return False
    expected = _sign_order_link(order.order_id, token_scope, exp)
    if not hmac.compare_digest(expected, hmac_hex):
        return False
    return _scope_satisfies(token_scope, required_scope)


def client_identity_matches(existing_client, payload_client: dict) -> bool:
    """True if the payload's email or phone_number matches the existing client record.
    An empty payload (neither field supplied) never matches — no match by omission.
    """
    payload_email = (payload_client.get("email") or "").strip().lower()
    if payload_email and payload_email == (existing_client.email or "").strip().lower():
        return True
    payload_phone = (payload_client.get("phone_number") or "").strip()
    if payload_phone and payload_phone == (existing_client.phone_number or "").strip():
        return True
    return False


def order_access_allowed(order, scope, request, required_scope: str = None):
    """Admin scope always passes. Ecom scope must present a matching X-Order-Token.
    Orders with no access_token_hash (legacy, pre-dating this check) always deny
    ecom access via the real token — they remain reachable via the admin key only.

    Returns one of:
      None      — denied
      "admin"   — admin api_scope, unconditional
      "real"    — matched order.access_token_hash
      "derived" — matched a valid, scope-satisfying derived order-view link token

    Every non-None return value is truthy, so existing call sites written as
    `if not order_access_allowed(...): return 403` keep working unchanged —
    only a call site that needs to know *which* credential matched (currently
    only POST /payments/create, to decide whether to additionally restrict
    payment_source) should compare the return value to "derived".

    required_scope defaults to None (fail-closed): None means "reject every
    derived token outright" — write endpoints that haven't been granted any
    scope yet call this with no argument and inherit that behavior
    automatically, even if this call site is never touched. Only "read" or
    "pay" additionally accept a derived, mailable order-view link token whose
    own embedded scope is >= required_scope in the hierarchy (pay implies
    read) — see mint_order_link_token / GET /api/orders/<order_id>/link-token.
    """
    scope = scope_of(scope)                          # a Caller, or the legacy scope string
    if scope == "admin":
        return "admin"
    provided = request.headers.get(TOKEN_HEADER)
    if not provided:
        return None
    stored_hash = getattr(order, "access_token_hash", None)
    if stored_hash and hmac.compare_digest(stored_hash, hash_access_token(provided)):
        return "real"
    if required_scope is None:
        return None
    if _derived_order_link_scope_satisfies(order, provided, required_scope):
        return "derived"
    return None
