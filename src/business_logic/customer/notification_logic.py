"""
Notification rules (docs/new/PAY_LINK_NOTIFICATION_HANDLERS.md): the order confirmation and order-update emails, and the
inquiry form's save + two emails. Handlers authenticate and parse; nothing here knows `request` or `g`. The send
functions never raise for a delivery problem (callers are fire-and-forget): they answer {"success": ...}.
"""
import logging
import time
from datetime import datetime

from src.business_logic.sales.order_logic import OrderLogic
from src.config.config import config
from src.config.tenant_settings import current_settings
from src.dao.customer.client_dao import ClientDAO
from src.dao.customer.inquiry_dao import InquiryDAO
from src.dao.sales.order_dao import OrderDAO
from src.email_template.language import Language
from src.email_template.inquiry_confirmation import generate_inquiry_confirmation_email
from src.email_template.inquiry_internal import generate_inquiry_internal_email
from src.email_template.order_confirmation import generate_order_confirmation_email
from src.email_template.order_updated import generate_order_update_email
from src.exceptions import NotFound, ValidationFailed
from src.models.customer.inquiry import Inquiry, InquiryEmailStatus, InquiryStatus
from src.services.email_service import EmailService
from src.core.security.access_control import mint_order_link_token
from src.core.base_logic import BaseLogic

logger = logging.getLogger(__name__)


class NotificationLogic(BaseLogic):
    """Notification rules (docs/new/PAY_LINK_NOTIFICATION_HANDLERS.md)."""

    @classmethod
    def _build_order_url(cls, order_id: str, access_token: str = None) -> str:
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

    @classmethod
    async def send_order_confirmation(cls, order_id: str, client_id: str, access_token: str = None) -> dict:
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
            "order_url": cls._build_order_url(order_id, access_token),
        })

        order_number = order.order_number or order_id
        store_name = current_settings().store.name
        subject = Language.current().t(f"Votre commande {store_name} – #{order_number}", f"Your {store_name} order #{order_number}")

        result = EmailService().send_email(
            to_address=client.email,
            subject=subject,
            body_text=plain,
            body_html=html,
        )

        if result.get("success"):
            return {"success": True, "email": client.email}
        return {"success": False, "error": result.get("error", "Email send failed")}

    @classmethod
    async def send_order_update_notification(cls, order) -> dict:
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
            order_url = cls._build_order_url(order.order_id, token)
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
        subject = Language.current().t(f"Votre commande {store_name} a été mise à jour – #{order_number}",
                                       f"Your {store_name} order #{order_number} was updated")

        result = EmailService().send_email(
            to_address=client.email,
            subject=subject,
            body_text=plain,
            body_html=html,
        )

        if result.get("success"):
            return {"success": True, "email": client.email}
        return {"success": False, "error": result.get("error", "Email send failed")}

    # ----- inquiries -----------------------------------------------------------------------------------------------

    @classmethod
    def submit_inquiry(cls, data) -> Inquiry:
        """Save a custom-product / contact inquiry, then try both emails; a failed email is recorded on the inquiry, never raised."""
        inquiry = Inquiry(
            first_name=data["first_name"], last_name=data["last_name"], email=data["email"], message=data["message"],
            subject=data.get("subject") or current_settings().email.custom_product_subject,
            phone=data.get("phone") or None, expected_date=data.get("expected_date") or None,
            expected_location=data.get("expected_location") or None, received_at=datetime.now())
        InquiryDAO.save(inquiry)

        try:
            plain, html = generate_inquiry_internal_email({
                "first_name": inquiry.first_name, "last_name": inquiry.last_name, "email": inquiry.email, "message": inquiry.message,
                "subject": inquiry.subject, "phone": inquiry.phone, "expected_date": inquiry.expected_date,
                "expected_location": inquiry.expected_location, "timestamp": inquiry.received_at.isoformat()})
            result = EmailService().send_email(
                to_address=current_settings().internal_orders_email(),
                subject=f"[Custom Inquiry] {inquiry.subject} — {inquiry.first_name} {inquiry.last_name}",
                body_text=plain, body_html=html)
            if result.get("success"):
                inquiry.internal_email_status, inquiry.internal_email_sent_at = InquiryEmailStatus.SENT, datetime.now()
            else:
                inquiry.internal_email_status = InquiryEmailStatus.FAILED
        except Exception as e:  # noqa: BLE001 - fire and forget
            logger.error("Inquiry internal email failed: %s", e)
            inquiry.internal_email_status = InquiryEmailStatus.FAILED

        try:
            plain, html = generate_inquiry_confirmation_email({"first_name": inquiry.first_name, "message": inquiry.message})
            result = EmailService().send_email(
                to_address=inquiry.email, subject=Language.current().t(f"Nous avons bien reçu votre demande — {current_settings().store.name}", f"We received your inquiry — {current_settings().store.name}"),
                body_text=plain, body_html=html)
            if result.get("success"):
                inquiry.customer_email_status, inquiry.customer_email_sent_at = InquiryEmailStatus.SENT, datetime.now()
            else:
                inquiry.customer_email_status = InquiryEmailStatus.FAILED
        except Exception as e:  # noqa: BLE001
            logger.error("Inquiry customer email failed: %s", e)
            inquiry.customer_email_status = InquiryEmailStatus.FAILED

        InquiryDAO.save(inquiry)
        return inquiry

    @classmethod
    def apply_inquiry_status(cls, inquiry, new_status) -> Inquiry:
        """received -> read -> actioned -> complete, one step at a time. Changes the inquiry, does not save it."""
        if not InquiryStatus.can_transition(inquiry.status, new_status):
            raise ValidationFailed(f"Cannot transition from '{inquiry.status}' to '{new_status}'")
        inquiry.status = new_status
        inquiry.status_updated_at = inquiry.updated_at = datetime.now()
        return inquiry

    @classmethod
    def set_inquiry_status(cls, inquiry_id, new_status) -> Inquiry:
        """apply_inquiry_status + save (no audit event: the handler saves through BaseHandler.save_audited instead)."""
        inquiry = InquiryDAO.get({"inquiry_id": inquiry_id})
        if not inquiry:
            raise NotFound("Inquiry not found")
        return InquiryDAO.save(cls.apply_inquiry_status(inquiry, new_status))
