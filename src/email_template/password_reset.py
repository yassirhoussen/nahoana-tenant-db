from src.config.tenant_settings import get_branding
from src.utils.html_text import escape_html as h
from datetime import datetime


def generate_password_reset_email(data):
    """
    Email carrying a password reset code.

    Args:
        data (dict): 'reset_code' (str), optionally 'first_name' (str),
                     'timestamp' (str) and 'branding' (dict).

    Returns:
        tuple[str, str]: (plain_text, html) email bodies.
    """
    # Tenant branding (Phase 2): every brand value in this email comes from here.
    b = data.get("branding") or get_branding()
    brand, contact = b["name"], b["contact_email"]
    primary, page_bg = b["primary_color"], b["background_color"]
    website_href = b["website"] or f"mailto:{contact}"
    website_label = b["website"].split("://", 1)[-1] if b["website"] else contact
    reset_code = data.get("reset_code")
    first_name = data.get("first_name") or ""
    timestamp = data.get("timestamp", datetime.now().isoformat())
    greeting = f"Dear {first_name}," if first_name else "Dear User,"

    plain_text = f"""{greeting}

We received a request to reset the password for your {brand} account.

Your password reset code is: {reset_code}

This code was generated at: {timestamp}
It will expire shortly. Please use it to reset your password as soon as possible.

If you did not request a password reset, please ignore this email. Your password will remain unchanged.

Best regards,
{brand} Team"""

    header_brand = (
        f'<img src="{h(b["logo_url"])}" alt="{h(brand)}" style="max-height:56px;max-width:240px;">'
        if b["logo_url"] else h(brand)
    )
    html = f"""<!DOCTYPE html>
<html>
<head><meta charset="UTF-8"></head>
<body style="margin:0;padding:0;background:{h(page_bg)};font-family:Arial,sans-serif;">
  <div style="max-width:560px;margin:40px auto;background:#ffffff;border-radius:8px;padding:32px;box-shadow:0 2px 8px rgba(0,0,0,0.08);">
    <div style="margin-bottom:16px;color:{h(primary)};font-size:20px;font-weight:bold;">{header_brand}</div>
    <h2 style="color:{h(primary)};margin-top:0;">Reset your password</h2>
    <p style="color:#333;line-height:1.6;">{h(greeting)}</p>
    <p style="color:#333;line-height:1.6;">We received a request to reset the password for your {h(brand)} account. Your reset code is:</p>
    <p style="font-family:monospace;font-size:18px;font-weight:bold;text-align:center;background:#f4f4f4;border-radius:6px;padding:12px;margin:24px 0;word-break:break-all;">{h(reset_code)}</p>
    <p style="color:#333;line-height:1.6;">Generated at {h(timestamp)}. It expires shortly.</p>
    <p style="color:#333;line-height:1.6;">If you did not request a password reset, ignore this email. Your password will remain unchanged.</p>
    <div style="margin-top:32px;font-size:12px;color:#999;">{h(brand)} Team &mdash; <a href="{h(website_href)}">{h(website_label)}</a></div>
  </div>
</body>
</html>"""

    return plain_text, html
