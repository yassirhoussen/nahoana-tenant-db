from src.config.tenant_settings import get_branding
from src.utils.html_text import escape_html as h
from datetime import datetime


def generate_inquiry_internal_email(data: dict) -> tuple[str, str]:
    """
    Internal notification email sent to the boutique when a new inquiry arrives.

    Args:
        data (dict): Keys — first_name, last_name, email, message, subject,
                     phone, expected_date, expected_location, timestamp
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
    first_name       = data.get("first_name", "")
    last_name        = data.get("last_name", "")
    email            = data.get("email", "")
    message          = data.get("message", "")
    subject          = data.get("subject", "Custom Order Inquiry")
    phone            = data.get("phone") or "—"
    expected_date    = data.get("expected_date") or "—"
    expected_location = data.get("expected_location") or "—"
    timestamp        = data.get("timestamp", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    full_name        = f"{first_name} {last_name}".strip()

    plain = f"""New custom order inquiry from {full_name}

Received:  {timestamp}
Email:     {email}
Phone:     {phone}
Date:      {expected_date}
Location:  {expected_location}
Subject:   {subject}

Message:
{message}
"""

    # Everything below goes into HTML: escape it (the plain text above stays raw).
    primary = h(primary)
    light = h(light)
    full_name = h(full_name)
    timestamp = h(timestamp)
    email = h(email)
    phone = h(phone)
    expected_date = h(expected_date)
    expected_location = h(expected_location)
    subject = h(subject)
    message = h(message)

    html = f"""<!DOCTYPE html>
<html>
<head><meta charset="UTF-8"></head>
<body style="font-family:Arial,sans-serif;color:#333;max-width:600px;margin:0 auto;padding:20px">
  <h2 style="color:{primary}">New Custom Order Inquiry</h2>
  <p><strong>From:</strong> {full_name}</p>
  <table style="border-collapse:collapse;width:100%;margin-bottom:16px">
    <tr><td style="padding:6px 12px 6px 0;color:#666;white-space:nowrap">Received</td><td style="padding:6px 0">{timestamp}</td></tr>
    <tr><td style="padding:6px 12px 6px 0;color:#666;white-space:nowrap">Email</td><td style="padding:6px 0"><a href="mailto:{email}">{email}</a></td></tr>
    <tr><td style="padding:6px 12px 6px 0;color:#666;white-space:nowrap">Phone</td><td style="padding:6px 0">{phone}</td></tr>
    <tr><td style="padding:6px 12px 6px 0;color:#666;white-space:nowrap">Desired date</td><td style="padding:6px 0">{expected_date}</td></tr>
    <tr><td style="padding:6px 12px 6px 0;color:#666;white-space:nowrap">Location</td><td style="padding:6px 0">{expected_location}</td></tr>
    <tr><td style="padding:6px 12px 6px 0;color:#666;white-space:nowrap">Subject</td><td style="padding:6px 0">{subject}</td></tr>
  </table>
  <p style="margin-bottom:4px"><strong>Message:</strong></p>
  <p style="background:{light};border-left:4px solid {primary};padding:12px 16px;white-space:pre-wrap">{message}</p>
</body>
</html>"""

    return plain, html
