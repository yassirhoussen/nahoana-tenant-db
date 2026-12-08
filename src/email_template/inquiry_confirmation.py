from src.config.tenant_settings import get_branding
from src.utils.html_text import escape_html as h
from datetime import datetime


def generate_inquiry_confirmation_email(data: dict) -> tuple[str, str]:
    """
    Customer confirmation email sent to the person who submitted the inquiry.

    Args:
        data (dict): Keys — first_name, message, store_name, store_phone, store_email, timestamp
    Returns:
        tuple[str, str]: (plain_text_body, html_body)
    """
    # Tenant branding (Phase 2): every brand value in this email comes from here.
    b = data.get("branding") or get_branding()
    brand, contact, phone = b["name"], b["contact_email"], b["phone"]
    primary, light, page_bg = b["primary_color"], b["light_color"], b["background_color"]
    footer_address = b["footer_address"]
    website_href = b["website"] or f"mailto:{contact}"
    website_label = b["website"].split("://", 1)[-1] if b["website"] else contact
    contact_line = "  |  ".join(x for x in (contact, phone) if x)
    first_name  = data.get("first_name", "")
    message     = data.get("message", "")
    store_name, store_phone, store_email = brand, phone, contact

    plain = f"""Hi {first_name},

Thank you for reaching out! We've received your custom order request and will get back to you within 1-2 business days.

Your message:
{message}

— The {store_name} Team
{store_phone}
{store_email}
"""

    # Everything below goes into HTML: escape it (the plain text above stays raw).
    primary = h(primary)
    light = h(light)
    first_name = h(first_name)
    message = h(message)
    store_name = h(store_name)
    store_phone = h(store_phone)
    store_email = h(store_email)

    html = f"""<!DOCTYPE html>
<html>
<head><meta charset="UTF-8"></head>
<body style="font-family:Arial,sans-serif;color:#333;max-width:600px;margin:0 auto;padding:20px">
  <h2 style="color:{primary}">We received your inquiry!</h2>
  <p>Hi {first_name},</p>
  <p>Thank you for reaching out! We've received your custom order request and will get back to you within <strong>1–2 business days</strong>.</p>
  <p style="margin-bottom:4px"><strong>Your message:</strong></p>
  <p style="background:{light};border-left:4px solid {primary};padding:12px 16px;white-space:pre-wrap">{message}</p>
  <br>
  <p style="color:#666">— The {store_name} Team<br>{store_phone}<br>{store_email}</p>
</body>
</html>"""

    return plain, html
