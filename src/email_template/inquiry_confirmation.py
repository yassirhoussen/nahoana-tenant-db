from datetime import datetime


def generate_inquiry_confirmation_email(data: dict) -> tuple[str, str]:
    """
    Customer confirmation email sent to the person who submitted the inquiry.

    Args:
        data (dict): Keys — first_name, message, store_name, store_phone, store_email, timestamp
    Returns:
        tuple[str, str]: (plain_text_body, html_body)
    """
    first_name  = data.get("first_name", "")
    message     = data.get("message", "")
    store_name  = data.get("store_name", "Sweet Vanilla")
    store_phone = data.get("store_phone", "")
    store_email = data.get("store_email", "")

    plain = f"""Hi {first_name},

Thank you for reaching out! We've received your custom order request and will get back to you within 1-2 business days.

Your message:
{message}

— The {store_name} Team
{store_phone}
{store_email}
"""

    html = f"""<!DOCTYPE html>
<html>
<head><meta charset="UTF-8"></head>
<body style="font-family:Arial,sans-serif;color:#333;max-width:600px;margin:0 auto;padding:20px">
  <h2 style="color:#b5451b">We received your inquiry!</h2>
  <p>Hi {first_name},</p>
  <p>Thank you for reaching out! We've received your custom order request and will get back to you within <strong>1–2 business days</strong>.</p>
  <p style="margin-bottom:4px"><strong>Your message:</strong></p>
  <p style="background:#f9f5f0;border-left:4px solid #b5451b;padding:12px 16px;white-space:pre-wrap">{message}</p>
  <br>
  <p style="color:#666">— The {store_name} Team<br>{store_phone}<br>{store_email}</p>
</body>
</html>"""

    return plain, html
