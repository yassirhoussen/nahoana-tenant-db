from src.config.tenant_settings import get_branding
from src.utils.html_text import escape_html as h
from datetime import datetime


def generate_password_reset_link_email(data):
    """
    Generates an email with a clickable reset link for account setup or password recovery.

    Args:
        data (dict): Must contain 'reset_link' (str). Optionally 'first_name' (str)
                     and 'timestamp' (str).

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
    reset_link = data.get("reset_link", "")
    first_name = data.get("first_name", "")
    timestamp = data.get("timestamp", datetime.now().isoformat())
    greeting = f"Dear {first_name}," if first_name else "Dear User,"

    plain_text = f"""{greeting}

Your {brand} account has been created. To set your password and activate your account, click the link below:

{reset_link}

This link was generated at: {timestamp}
It will expire shortly — please use it as soon as possible.

If you did not expect this email, you can safely ignore it.

Best regards,
{brand} Team"""

    # Everything below goes into HTML: escape it (the plain text above stays raw).
    primary = h(primary)
    greeting = h(greeting)
    brand = h(brand)
    reset_link = h(reset_link)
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
    .btn {{ display: inline-block; margin-top: 16px; padding: 12px 28px; background-color: {primary}; color: #ffffff !important; text-decoration: none; border-radius: 4px; font-weight: bold; }}
    .footer {{ margin-top: 32px; font-size: 12px; color: #999; }}
  </style>
</head>
<body>
  <div class="container">
    <h2>Welcome to {brand}</h2>
    <p>{greeting}</p>
    <p>Your account has been created. Click the button below to set your password and activate your account:</p>
    <a href="{reset_link}" class="btn">Set My Password</a>
    <p style="margin-top:16px; font-size:13px; color:#666;">
      Or copy and paste this link into your browser:<br>
      <a href="{reset_link}">{reset_link}</a>
    </p>
    <p style="font-size:13px; color:#999;">This link was generated at: {timestamp}<br>It will expire shortly — please use it as soon as possible.</p>
    <p>If you did not expect this email, you can safely ignore it.</p>
    <div class="footer">{brand} Team &mdash; <a href="{website_href}">{website_label}</a></div>
  </div>
</body>
</html>"""

    return plain_text, html
