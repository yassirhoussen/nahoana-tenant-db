import hashlib
import hmac
import time

from src.config.config import config
from src.utils.caller import scope_of
from src.utils.token_keys import tenant_token_key
from src.dao.invoice_dao import InvoiceDAO
from src.dao.pay_link_consumption_dao import PayLinkConsumptionDAO
from src.models.pay_link_consumption import PayLinkConsumption

TOKEN_HEADER = "X-Pay-Link-Token"


def _sign(invoice_id, order_id, exp) -> str:
    key = tenant_token_key(config.get("PAY_LINK_TOKEN_SECRET"))
    message = f"{invoice_id}:{order_id}:{exp}".encode()
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def mint_pay_link_token(invoice, exp: int) -> str:
    token_hmac = _sign(invoice.invoice_id, invoice.order_id, exp)
    return f"{exp}.{token_hmac}"


def validate_pay_link_token(request, invoice_id: str, scope: str):
    """
    Validates X-Pay-Link-Token against the given invoice_id. Returns the
    validated (invoice, exp) tuple on success, or None on any failure — every
    failure branch is intentionally indistinguishable to the caller (don't
    leak which check failed, per docs/PAY_BALANCE_SHOPFRONT_ROUTE_SPEC.md).

    Rejects the admin scope outright: these routes accept only the ecom key
    + a valid token, never admin-key access — staff already have
    POST /api/payments/create for manual entry.
    """
    if scope_of(scope) != "ecom":
        return None

    header = request.headers.get(TOKEN_HEADER)
    if not header:
        return None

    parts = header.split(".", 1)
    if len(parts) != 2:
        return None
    exp_str, token_hmac = parts
    if not exp_str.isdigit():
        return None
    exp = int(exp_str)

    if exp <= int(time.time()):
        return None

    invoice = InvoiceDAO.get({"invoice_id": invoice_id})
    if invoice is None:
        return None

    expected = _sign(invoice_id, invoice.order_id, exp)
    if not hmac.compare_digest(expected, token_hmac):
        return None

    # Supersession — only the most-recently-minted link is ever live.
    if invoice.active_pay_link_exp != exp:
        return None

    # Cheap early-exit for already-consumed tokens (covers the read endpoint,
    # which has no write of its own to gate on). The payments endpoint's real
    # single-use guarantee comes from PayLinkConsumptionDAO.create_if_absent's
    # conditional write, not this check — a race here is still possible and
    # is expected to be caught there.
    if PayLinkConsumptionDAO.get({"consumption_key": PayLinkConsumption.key_for(invoice_id, exp)}) is not None:
        return None

    return invoice, exp
