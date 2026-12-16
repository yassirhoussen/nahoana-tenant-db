"""
Per-tenant signing keys for link tokens (docs/MULTI_TENANCY_ROADMAP.md, Phase 2).

Pay-link tokens (PAY_LINK_TOKEN_SECRET) and order-view link tokens
(ORDER_LINK_TOKEN_SECRET) are HMACs. Each tenant signs with its own key,
derived from the master secret:

    key = HMAC-SHA256(master, "nahoana-tenant-token-key:" + tenant_id)

so a token minted for tenant A never verifies for tenant B, even for a
record with the same ID, and one master secret in env serves every tenant.
A tenant flagged `legacy_token_secret` (Sweet Vanilla after migration,
Phase 10) signs with the raw master secret instead, so links already sent by
sw-db-lambda keep working.
"""
import hashlib
import hmac

from src.utils.tenant_context import get_current_tenant

_LABEL = "nahoana-tenant-token-key:"


def tenant_token_key(master_secret: str) -> bytes:
    tenant = get_current_tenant()
    if getattr(tenant, "legacy_token_secret", False):
        return master_secret.encode()
    return hmac.new(
        master_secret.encode(), f"{_LABEL}{tenant.tenant_id}".encode(), hashlib.sha256
    ).digest()


def sign_hex(master_secret: str, message: str) -> str:
    """HMAC-SHA256 of `message` under the current tenant's key, as hex. Every link token (pay link, order view, payment intent) is signed here."""
    return hmac.new(tenant_token_key(master_secret), message.encode(), hashlib.sha256).hexdigest()
