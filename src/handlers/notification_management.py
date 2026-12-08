import re
import time
from datetime import datetime
from quart import Blueprint, request, g

from src.utils.response import success_response, error_response
from src.dao.order_dao import OrderDAO
from src.dao.client_dao import ClientDAO
from src.dao.inquiry_dao import InquiryDAO
from src.models.inquiry import Inquiry, InquiryEmailStatus, InquiryStatus
from src.business_logic.order_logic import OrderLogic
from src.services.email_service import EmailService
from src.email_template.order_confirmation import generate_order_confirmation_email
from src.email_template.order_updated import generate_order_update_email
from src.email_template.inquiry_internal import generate_inquiry_internal_email
from src.email_template.inquiry_confirmation import generate_inquiry_confirmation_email
from src.config.config import config
from src.config.tenant_settings import current_settings
from src.utils.access_control import order_access_allowed, mint_order_link_token, TOKEN_HEADER
import logging
logger = logging.getLogger(__name__)

notification_management = Blueprint("notification_management", __name__)


def _build_order_url(order_id: str, access_token: str = None) -> str:
    # The order-scoped ecom endpoints require X-Order-Token (see access_control.py).
    # The plaintext token only ever exists in memory for the duration of the order
    # creation request — it cannot be recovered later (only its hash is persisted).
    # A link without it would 403 when clicked, so omit the link entirely rather than
    # hand out a broken one.
    if not access_token:
        return ""
    # The tenant's own storefront if set, else the shared platform storefront.
    origin = (current_settings().urls.shop or config.get("SHOP_CANONICAL_ORIGIN", "")).rstrip("/")
    return f"{origin}/order/{order_id}?t={access_token}"


async def send_order_confirmation(order_id: str, client_id: str, access_token: str = None) -> dict:
    """
    Core logic shared by the REST endpoint and the fire-and-forget helper.
    Returns {"success": True, "email": "..."} or {"success": False, "error": "..."}.
    """
    if not current_settings().email.send_order_confirmation:
        return {"success": False, "skipped": True, "reason": "disabled by tenant setting email.send_order_confirmation"}

    order = OrderDAO.get({"order_id": order_id})
    if not order:
        return {"success": False, "error": f"Order {order_id} not found"}

    client = ClientDAO.get({"client_id": client_id})
    if not client:
        return {"success": False, "error": f"Client {client_id} not found"}

    if not client.email:
        return {"success": False, "error": "Client has no email address"}

    summary = await OrderLogic.calculate_order_summary(order)

    plain, html = generate_order_confirmation_email({
        "order": order.to_dict(),
        "client": client.to_dict(),
        "summary": summary,
        "order_url": _build_order_url(order_id, access_token),
    })

    order_number = order.order_number or order_id
    store_name = current_settings().store.name
    subject = f"Votre commande {store_name} – #{order_number} / Your {store_name} order"

    result = EmailService().send_email(
        to_address=client.email,
        subject=subject,
        body_text=plain,
        body_html=html,
    )

    if result.get("success"):
        return {"success": True, "email": client.email}
    return {"success": False, "error": result.get("error", "Email send failed")}


async def send_order_update_notification(order) -> dict:
    """
    Fire-and-forget order-update email, called from the three order-update
    handlers (PUT /orders/update/<id>, .../items, .../tip) after the order
    has already been saved. Takes the already-loaded, already-updated Order
    object directly — no order_id re-fetch — since every caller already has
    it in hand post-save.

    Unlike send_order_confirmation(), the real access_token can't be reused
    here (it only ever exists in memory during the original order-creation
    request). Instead this mints a fresh "read"-scope derived order-view
    link token (see access_control.py) for the "View my order" link — which,
    per the single-live-token design, supersedes any previously issued link
    for this order, the same tradeoff already accepted for a staff-triggered
    invoice resend.

    Returns {"success": True, "email": "..."} or
    {"success": False, "error"/"skipped": ...} — never raises; callers
    should still wrap this in try/except since EmailService/DynamoDB calls
    underneath can still fail unexpectedly.
    """
    if not current_settings().email.send_order_update:
        return {"success": False, "skipped": True, "reason": "disabled by tenant setting email.send_order_update"}

    client = ClientDAO.get({"client_id": order.client_id})
    if not client:
        return {"success": False, "error": f"Client {order.client_id} not found"}

    if not client.email:
        return {"success": False, "error": "Client has no email address"}

    order_url = ""
    if config.get("ORDER_LINK_TOKEN_SECRET"):
        exp = int(time.time()) + current_settings().links.order_view_expiry_seconds
        token = mint_order_link_token(order, exp, "read")
        order.active_order_link_exp = exp
        OrderDAO.save(order)
        order_url = _build_order_url(order.order_id, token)
    else:
        # Fail-closed, same posture as the mint endpoint — but this is a
        # background email send, not a request a caller is blocked on, so
        # log and send the email without a link rather than erroring out.
        logger.warning(
            "ORDER_LINK_TOKEN_SECRET not configured — order update email for %s sent without a link",
            order.order_id,
        )

    summary = await OrderLogic.calculate_order_summary(order)

    plain, html = generate_order_update_email({
        "order": order.to_dict(),
        "client": client.to_dict(),
        "summary": summary,
        "order_url": order_url,
    })

    order_number = order.order_number or order.order_id
    store_name = current_settings().store.name
    subject = f"Votre commande {store_name} a été mise à jour – #{order_number} / Your {store_name} order was updated"

    result = EmailService().send_email(
        to_address=client.email,
        subject=subject,
        body_text=plain,
        body_html=html,
    )

    if result.get("success"):
        return {"success": True, "email": client.email}
    return {"success": False, "error": result.get("error", "Email send failed")}


@notification_management.route("/order-confirmation", methods=["POST"])
async def order_confirmation():
    try:
        body = await request.get_json() or {}
        order_id = body.get("order_id")

        if not order_id:
            return await error_response("order_id is required", 400)

        order = OrderDAO.get({"order_id": order_id})
        if not order:
            return await error_response(f"Order {order_id} not found", 404)

        if not order_access_allowed(order, g.get("api_scope"), request):
            return await error_response("Forbidden", 403)

        result = await send_order_confirmation(
            order_id, order.client_id,
            access_token=request.headers.get(TOKEN_HEADER),
        )

        if result.get("skipped"):
            return await success_response(
                "Confirmation email skipped", {"skipped": True, "reason": result["reason"]}
            )

        if not result["success"]:
            error = result["error"]
            if "not found" in error:
                return await error_response(error, 404)
            return await error_response(error, 500)

        return await success_response("Confirmation email sent", {"email": result["email"]})

    except Exception as e:
        logger.error(f"Error in order_confirmation notification: {e}")
        return await error_response(f"Failed to send confirmation: {str(e)}", 500)


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@notification_management.route("/inquiry", methods=["POST"])
async def submit_inquiry():
    """
    POST /api/notifications/inquiry
    Saves the inquiry to DynamoDB, then fire-and-forgets two transactional
    emails (internal boutique notification + customer confirmation).
    Email failures never block the 201 response.
    """
    try:
        body = await request.get_json() or {}

        # --- validation ---
        for field in ("first_name", "last_name", "email", "message"):
            if not body.get(field):
                return await error_response(f"Missing required field: {field}", 400)

        email = body["email"].strip()
        if not _EMAIL_RE.match(email):
            return await error_response("Invalid email address", 400)

        if len(body["message"]) > 1000:
            return await error_response("Message must be 1000 characters or fewer", 400)

        # --- build and persist inquiry ---
        default_subject = current_settings().email.custom_product_subject

        inquiry = Inquiry(
            first_name=body["first_name"].strip()[:100],
            last_name=body["last_name"].strip()[:100],
            email=email[:254],
            message=body["message"],
            subject=(body.get("subject") or default_subject)[:200],
            phone=(body.get("phone") or "")[:30] or None,
            expected_date=(body.get("expected_date") or "")[:100] or None,
            expected_location=(body.get("expected_location") or "")[:200] or None,
            received_at=datetime.now(),
        )
        InquiryDAO.save(inquiry)

        # --- fire-and-forget: internal notification ---
        try:
            store_email = current_settings().internal_orders_email()
            plain_int, html_int = generate_inquiry_internal_email({
                "first_name": inquiry.first_name,
                "last_name": inquiry.last_name,
                "email": inquiry.email,
                "message": inquiry.message,
                "subject": inquiry.subject,
                "phone": inquiry.phone,
                "expected_date": inquiry.expected_date,
                "expected_location": inquiry.expected_location,
                "timestamp": inquiry.received_at.isoformat(),
            })
            result_int = EmailService().send_email(
                to_address=store_email,
                subject=f"[Custom Inquiry] {inquiry.subject} — {inquiry.first_name} {inquiry.last_name}",
                body_text=plain_int,
                body_html=html_int,
            )
            if result_int.get("success"):
                inquiry.internal_email_status = InquiryEmailStatus.SENT
                inquiry.internal_email_sent_at = datetime.now()
            else:
                inquiry.internal_email_status = InquiryEmailStatus.FAILED
        except Exception as e_int:
            logger.error(f"Inquiry internal email failed: {e_int}")
            inquiry.internal_email_status = InquiryEmailStatus.FAILED

        # --- fire-and-forget: customer confirmation ---
        try:
            store_name = current_settings().store.name
            plain_cust, html_cust = generate_inquiry_confirmation_email({
                "first_name": inquiry.first_name,
                "message": inquiry.message,
            })
            result_cust = EmailService().send_email(
                to_address=inquiry.email,
                subject=f"We received your inquiry — {store_name}",
                body_text=plain_cust,
                body_html=html_cust,
            )
            if result_cust.get("success"):
                inquiry.customer_email_status = InquiryEmailStatus.SENT
                inquiry.customer_email_sent_at = datetime.now()
            else:
                inquiry.customer_email_status = InquiryEmailStatus.FAILED
        except Exception as e_cust:
            logger.error(f"Inquiry customer email failed: {e_cust}")
            inquiry.customer_email_status = InquiryEmailStatus.FAILED

        # --- persist final email statuses ---
        InquiryDAO.save(inquiry)

        return await success_response("Inquiry sent successfully", inquiry.to_dict(), 201)

    except Exception as e:
        logger.error(f"Error in submit_inquiry: {e}")
        return await error_response("Failed to send inquiry", 500)


@notification_management.route("/inquiries", methods=["GET"])
@notification_management.route("/inquiries/list", methods=["GET"])
async def list_inquiries():
    """GET /api/notifications/inquiries — paginated list of all inquiries."""
    from src.utils.utils import parse_pagination_params, build_pagination
    try:
        limit, cursor = parse_pagination_params(request.args)
        inquiries, next_cursor = InquiryDAO.list_page(limit=limit, cursor=cursor)
        return await success_response(
            "Inquiries retrieved",
            [i.to_dict() for i in inquiries],
            pagination=build_pagination(limit, cursor, next_cursor),
        )
    except Exception as e:
        logger.error(f"Error in list_inquiries: {e}")
        return await error_response(f"Error retrieving inquiries: {str(e)}", 500)


@notification_management.route("/inquiries/<inquiry_id>", methods=["GET"])
async def get_inquiry(inquiry_id):
    """GET /api/notifications/inquiries/<id>"""
    try:
        inquiry = InquiryDAO.get({"inquiry_id": inquiry_id})
        if not inquiry:
            return await error_response("Inquiry not found", 404)
        return await success_response("Inquiry retrieved", inquiry.to_dict())
    except Exception as e:
        logger.error(f"Error in get_inquiry: {e}")
        return await error_response(f"Error retrieving inquiry: {str(e)}", 500)


_VALID_STATUSES = {
    InquiryStatus.RECEIVED,
    InquiryStatus.READ,
    InquiryStatus.ACTIONED,
    InquiryStatus.COMPLETE,
}


@notification_management.route("/inquiries/<inquiry_id>/status", methods=["PATCH"])
async def update_inquiry_status(inquiry_id):
    """PATCH /api/notifications/inquiries/<id>/status"""
    try:
        body = await request.get_json() or {}
        new_status = body.get("status")

        if not new_status:
            return await error_response("Missing required field: status", 400)

        if new_status not in _VALID_STATUSES:
            return await error_response(
                f"Invalid status. Must be one of: {', '.join(sorted(_VALID_STATUSES))}", 400
            )

        inquiry = InquiryDAO.get({"inquiry_id": inquiry_id})
        if not inquiry:
            return await error_response("Inquiry not found", 404)

        if not InquiryStatus.can_transition(inquiry.status, new_status):
            return await error_response(
                f"Cannot transition from '{inquiry.status}' to '{new_status}'", 400
            )

        now = datetime.now()
        inquiry.status = new_status
        inquiry.status_updated_at = now
        inquiry.updated_at = now
        InquiryDAO.save(inquiry)

        return await success_response("Inquiry status updated", inquiry.to_dict())

    except Exception as e:
        logger.error(f"Error in update_inquiry_status: {e}")
        return await error_response(f"Error updating inquiry status: {str(e)}", 500)
