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

    html = f"""<!DOCTYPE html>
<html>
<head><meta charset="UTF-8"></head>
<body style="font-family:Arial,sans-serif;color:#333;max-width:600px;margin:0 auto;padding:20px">
  <h2 style="color:#b5451b">New Custom Order Inquiry</h2>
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
  <p style="background:#f9f5f0;border-left:4px solid #b5451b;padding:12px 16px;white-space:pre-wrap">{message}</p>
</body>
</html>"""

    return plain, html
