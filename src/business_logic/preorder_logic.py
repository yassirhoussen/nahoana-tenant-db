"""
Pre-orders (docs/new/ORDER_PREORDER_HANDLERS.md): a storefront checkout creates (or reuses) the client and the order in
one call. The order itself is built by order_service; this module owns the client half and the confirmation email.
"""
import logging

from src.business_logic import order_service
from src.dao.client_dao import ClientDAO
from src.exceptions import NotFound, ValidationFailed
from src.models.client import Client
from src.services import audit
from src.core.security.access_control import client_identity_matches
from src.services.audit import AuditType

logger = logging.getLogger(__name__)

# What a checkout may set on a NEW client. Never client_id, status or merged_into: those would let a payload
# overwrite or hide someone else's record.
CLIENT_FIELDS = ("first_name", "last_name", "email", "phone_number", "billing_address", "billing_same_as_delivery", "client_type")


def new_client(payload: dict) -> Client:
    data = {k: payload[k] for k in CLIENT_FIELDS if k in payload}
    if not isinstance(data.get("billing_address"), dict):
        raise ValidationFailed("client.billing_address is required")
    try:
        Client.validate(data)
    except ValueError as e:
        raise ValidationFailed(str(e)) from None
    client = Client.from_dict(data)            # generates its own client_id
    client.addNotes("Client record created")
    audit.save(ClientDAO, client, AuditType.RECORD_CREATED, "client", client.client_id,
               [audit.change("client_type", None, client.client_type), audit.change("source", None, "preorder")])
    return client


def resolve_client(payload: dict, *, is_admin: bool) -> Client:
    """
    The client an order is for. A `client_id` is reused only if the storefront caller's email or phone matches the stored
    record (a 6-hex-char id is guessable) or the caller is staff; otherwise a NEW client is created, silently, and any
    duplicate is reconciled later by the client merge. An unknown `client_id` is a 404.
    """
    client_id = payload.get("client_id")
    if client_id:
        existing = ClientDAO.get({"client_id": client_id})
        if not existing:
            raise NotFound(f"Client {client_id} not found")
        if is_admin or client_identity_matches(existing, payload):
            return existing
        logger.warning("[preorder_create] client_id %s did not match the submitted contact details: creating a new client", client_id)
    return new_client(payload)


async def create(client_payload: dict, order_payload: dict, *, is_admin: bool, send_email: bool):
    """(order, client, access_token, notification)."""
    client = resolve_client(client_payload, is_admin=is_admin)
    order, token = await order_service.create({**order_payload, "client_id": client.client_id}, is_admin=is_admin)
    if not send_email:
        return order, client, token, {"success": False, "skipped": True, "reason": "suppressed"}
    try:                                       # fire-and-forget: a failed email never fails the order
        from src.business_logic.notification_logic import send_order_confirmation
        notification = await send_order_confirmation(order.order_id, client.client_id, access_token=token)
    except Exception as e:  # noqa: BLE001
        logger.error("[preorder_create] confirmation email failed (non-blocking): %s", e)
        notification = {"success": False, "error": str(e)}
    return order, client, token, notification
