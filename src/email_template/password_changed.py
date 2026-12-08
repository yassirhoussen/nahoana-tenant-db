from src.config.tenant_settings import get_branding
from src.utils.html_text import escape_html as h
from datetime import datetime


def generate_password_changed_email(data):
    """
    Generates a confirmation email sent after a successful password reset.

    Args:
        data (dict): Optionally 'first_name' (str) and 'timestamp' (str).

    Returns:
        tuple[str, str]: (plain_text, html) email bodies.
    """
    # Tenant branding (Phase 2): every brand value in this email comes from here.
    b = data.get("branding") or get_branding()
    brand, contact, phone = b["name"], b["contact_email"], b["phone"]
    primary, light, page_bg = b["primary_color"], b["light_color"], b["background_color"]
    footer_address = b["footer_address"]
    website_href = b["website"] or f"mailto:{contact}"
    website_label = b["website"].split("://", 1)[-1] if b["website"] else contact
    contact_line = "  |  ".join(x for x in (contact, phone) if x)
    first_name = data.get("first_name", "")
    timestamp = data.get("timestamp", datetime.now().isoformat())
    greeting = f"Dear {first_name}," if first_name else "Dear User,"

    plain_text = f"""{greeting}

This is a confirmation that the password for your {brand} account was successfully changed at: {timestamp}

If you made this change, no further action is needed.

If you did not make this change, please contact us immediately.

Best regards,
{brand} Team"""

    # Everything below goes into HTML: escape it (the plain text above stays raw).
    primary = h(primary)
    greeting = h(greeting)
    brand = h(brand)
    timestamp = h(timestamp)
    website_href = h(website_href)
    website_label = h(website_label)

    html = f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="UTF-8">
  <style>
    body {{ font-family: Arial, sans-serif; background: #f9f9f9; margin: 0; padding: 0; }}
    .container {{ max-width: 560px; margin: 40px auto; background: #ffffff; border-radius: 8px; padding: 32px; box-shadow: 0 2px 8px rgba(0,0,0,0.08); }}
    h2 {{ color: {primary}; margin-top: 0; }}
    p {{ color: #333; line-height: 1.6; }}
    .footer {{ margin-top: 32px; font-size: 12px; color: #999; }}
  </style>
</head>
<body>
  <div class="container">
    <h2>Password Changed</h2>
    <p>{greeting}</p>
    <p>This is a confirmation that the password for your {brand} account was successfully changed at: {timestamp}</p>
    <p>If you made this change, no further action is needed.</p>
    <p>If you did not make this change, please contact us immediately.</p>
    <div class="footer">{brand} Team &mdash; <a href="{website_href}">{website_label}</a></div>
  </div>
</body>
</html>"""

    return plain_text, html
