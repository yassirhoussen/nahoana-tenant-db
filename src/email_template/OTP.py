from src.config.tenant_settings import get_branding
from src.utils.html_text import escape_html as h
from datetime import datetime


def generate_otp_email(data):
    """
    Email carrying a one-time password for staff login (MFA).

    Args:
        data (dict): 'otp' (str/int), optionally 'first_name' (str),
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
    otp = data.get("otp")
    first_name = data.get("first_name") or ""
    timestamp = data.get("timestamp", datetime.now().isoformat())
    greeting = f"Dear {first_name}," if first_name else "Dear User,"

    plain_text = f"""{greeting}

Your one-time password (OTP) is: {otp}

This code was generated at: {timestamp}
Use it to complete your sign-in to {brand}. It expires shortly.

If you did not try to sign in, ignore this email and consider changing your password.

Best regards,
The {brand} team"""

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
    <h2 style="color:{h(primary)};margin-top:0;">Your sign-in code</h2>
    <p style="color:#333;line-height:1.6;">{h(greeting)}</p>
    <p style="color:#333;line-height:1.6;">Use this one-time password to complete your sign-in to {h(brand)}:</p>
    <p style="font-size:28px;font-weight:bold;letter-spacing:6px;text-align:center;color:{h(primary)};margin:24px 0;">{h(otp)}</p>
    <p style="color:#333;line-height:1.6;">Generated at {h(timestamp)}. It expires shortly.</p>
    <p style="color:#333;line-height:1.6;">If you did not try to sign in, ignore this email and consider changing your password.</p>
    <div style="margin-top:32px;font-size:12px;color:#999;">The {h(brand)} team &mdash; <a href="{h(website_href)}">{h(website_label)}</a></div>
  </div>
</body>
</html>"""

    return plain_text, html
