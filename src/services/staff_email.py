"""Emails sent to staff accounts: set-password link, OTP, reset code, password changed."""
import logging
from datetime import datetime
from urllib.parse import urlencode

from src.config.config import config
from src.config.tenant_settings import current_settings
from src.services.email_service import EmailService

logger = logging.getLogger(__name__)


def _now():
    return datetime.now().isoformat()


def set_password_link(tenant_slug, username, reset_code):
    """`<console host>/t/<slug>/auth/reset-password?username=<u>&reset_code=<c>` (the console routes
    the tenant by path; the account is the workspace + username)."""
    query = urlencode({"username": username, "reset_code": reset_code})
    return f"{config['ADMIN_URL'].rstrip('/')}/t/{tenant_slug}/auth/reset-password?{query}"


def send_set_password_email(user, reset_code, tenant_slug=None):
    """Welcome / reactivation email with the set-password link. Failure is logged, never raised."""
    from src.email_template.password_reset_link import generate_password_reset_link_email

    try:
        link = set_password_link(tenant_slug, user.username, reset_code)
        plain_text, html = generate_password_reset_link_email(
            {"reset_link": link, "first_name": user.firstname, "timestamp": _now()}
        )
        EmailService().send_email(capped=False, staff=True,
            to_address=user.email,
            subject=f"Set your {current_settings().store.name} password",
            body_text=plain_text,
            body_html=html,
        )
    except Exception as e:  # noqa: BLE001
        logger.error("Failed to send set-password email to user %s: %s", user.user_id, e)


def send_otp_email(user, otp):
    from src.email_template.OTP import generate_otp_email

    text, html = generate_otp_email({"otp": otp, "first_name": user.firstname, "timestamp": _now()})
    EmailService().send_email(capped=False, staff=True, to_address=user.email, subject="Your OTP Code", body_text=text, body_html=html)


def send_reset_code_email(user, reset_code):
    from src.email_template.password_reset import generate_password_reset_email

    text, html = generate_password_reset_email(
        {"reset_code": reset_code, "first_name": user.firstname, "timestamp": _now()}
    )
    EmailService().send_email(capped=False, staff=True,
        to_address=user.email, subject="Your Password Reset Code", body_text=text, body_html=html
    )


def send_password_changed_email(user):
    from src.email_template.password_changed import generate_password_changed_email

    try:
        text, html = generate_password_changed_email({"first_name": user.firstname, "timestamp": _now()})
        EmailService().send_email(capped=False, staff=True,
            to_address=user.email,
            subject=f"Your {current_settings().store.name} password was changed",
            body_text=text,
            body_html=html,
        )
    except Exception as e:  # noqa: BLE001
        logger.error("Failed to send password-changed email to user %s: %s", user.user_id, e)
