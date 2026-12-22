import logging
from email.utils import formataddr

from src.config.config import config
from src.config.tenant_settings import current_settings
from src.exceptions import SenderUnavailableError, TenantSettingsError
from src.services import metrics, rate_limit
from src.utils.tenant_context import get_current_tenant_or_none


def resolve_sender(staff=False):
    """
    (From header, reply-to address) for the current tenant's emails.

    `staff=True` (a staff sign-in email: OTP, password reset, set-password) always uses the platform's
    shared sender (Nahoana's SES identity), whatever the tenant's own `email.sender` says: staff must be
    able to sign in even when the tenant's own sender is unset, unverified or broken. Customer emails
    (the rest of this docstring) follow the tenant's own sender.

    - Customer mail: the tenant's own sender (`settings.email.sender`), which must be marked verified
      (`settings.email.sender_verified`: set when `scripts/provision_tenant.py` created the tenant after checking
      SES, or later by `scripts/tenant_settings.py verify-sender`). **Never the shared platform sender** (owner
      rule, 2026-12-22): no own sender, or an unverified one, fails the send.
    - Staff mail: always the shared platform sender (`SES_SHARED_SENDER`).
    - Display name: the tenant's store name. Reply-to: its contact email.

    Never another tenant's sender: every value comes from the current
    tenant's settings or the platform config.
    """
    try:
        settings = current_settings()
        store_name = settings.store.name
        reply_to = settings.store.email
        if staff:
            address = config.get("SES_SHARED_SENDER")
            if not address:
                raise SenderUnavailableError("SES_SHARED_SENDER is not configured (staff sign-in mail)")
        else:
            address = settings.email.sender
            if not address:
                raise SenderUnavailableError("the tenant has no email.sender: customer mail never uses the shared sender")
            if not settings.email.sender_verified:
                raise SenderUnavailableError(f"own sender {address!r} is not verified in SES")
    except TenantSettingsError as e:
        raise SenderUnavailableError(str(e))
    return formataddr((store_name, address), charset="utf-8"), reply_to


class EmailService:
    def __init__(self):
        import boto3  # an EmailService is only built when a mail is about to be sent
        self.ses_client = boto3.client(
            "ses", region_name=config.get("AWS_REGION", "ca-central-1")
        )
        self.logger = logging.getLogger(__name__)

    def send_email(self, to_address, subject, body_text, body_html=None, capped=True, staff=False):
        """Send a transactional email via AWS SES, from the current tenant's sender.

        Args:
            to_address (str): Recipient email address.
            subject (str): Email subject line.
            body_text (str): Plain-text body.
            body_html (str, optional): HTML body; falls back to body_text if omitted.
            capped (bool): count toward the tenant's daily email cap (`limits.emails_per_day`). Staff
                sign-in emails (OTP, password reset) pass False: the customer cap must never lock staff out.
            staff (bool): a staff sign-in email: counted against `limits.staff_emails_per_day` instead.
        Returns:
            dict: {"success": True, "message_id": str} or {"success": False, "error": str}.
            Never raises: a missing sender is logged and reported, so the
            order or payment request that triggered the email is unaffected.
        """
        try:
            source, reply_to = resolve_sender(staff=staff)
        except SenderUnavailableError as e:
            tenant = get_current_tenant_or_none()
            self.logger.error(
                "[email_sender_unavailable] tenant=%s to=%s: %s",
                getattr(tenant, "tenant_id", None), to_address, e,
            )
            return {"success": False, "error": f"Email sender unavailable: {e}"}

        tenant = get_current_tenant_or_none()
        if capped and tenant is not None and not rate_limit.email_allowed(tenant):
            self.logger.error("[email_capped] tenant=%s to=%s: daily email cap reached", tenant.tenant_id, to_address)
            metrics.emit("EmailsCapped")
            return {"success": False, "error": "Daily email limit reached"}

        if staff and tenant is not None and not rate_limit.staff_email_allowed(tenant):
            self.logger.error("[staff_email_capped] tenant=%s to=%s: daily staff email cap reached", tenant.tenant_id, to_address)
            metrics.emit("EmailsCapped")
            return {"success": False, "error": "Daily staff email limit reached"}

        body = {"Text": {"Data": body_text, "Charset": "UTF-8"}}
        if body_html:
            body["Html"] = {"Data": body_html, "Charset": "UTF-8"}

        try:
            response = self.ses_client.send_email(
                Source=source,
                Destination={"ToAddresses": [to_address]},
                ReplyToAddresses=[reply_to],
                Message={
                    "Subject": {"Data": subject, "Charset": "UTF-8"},
                    "Body": body,
                },
            )
            message_id = response.get("MessageId")
            self.logger.info(f"Email sent to {to_address}: {message_id}")
            metrics.emit("EmailsSent")
            return {"success": True, "message_id": message_id}
        except Exception as e:
            self.logger.error(f"Failed to send email to {to_address}: {e}")
            metrics.emit("EmailsFailed")
            return {"success": False, "error": str(e)}
