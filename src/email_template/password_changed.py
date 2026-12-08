from datetime import datetime


def generate_password_changed_email(data):
    """
    Generates a confirmation email sent after a successful password reset.

    Args:
        data (dict): Optionally 'first_name' (str) and 'timestamp' (str).

    Returns:
        tuple[str, str]: (plain_text, html) email bodies.
    """
    first_name = data.get("first_name", "")
    timestamp = data.get("timestamp", datetime.now().isoformat())
    greeting = f"Dear {first_name}," if first_name else "Dear User,"

    plain_text = f"""{greeting}

This is a confirmation that the password for your Sweet Vanilla account was successfully changed at: {timestamp}

If you made this change, no further action is needed.

If you did not make this change, please contact us immediately.

Best regards,
Sweet Vanilla Team"""

    html = f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="UTF-8">
  <style>
    body {{ font-family: Arial, sans-serif; background: #f9f9f9; margin: 0; padding: 0; }}
    .container {{ max-width: 560px; margin: 40px auto; background: #ffffff; border-radius: 8px; padding: 32px; box-shadow: 0 2px 8px rgba(0,0,0,0.08); }}
    h2 {{ color: #b5477a; margin-top: 0; }}
    p {{ color: #333; line-height: 1.6; }}
    .footer {{ margin-top: 32px; font-size: 12px; color: #999; }}
  </style>
</head>
<body>
  <div class="container">
    <h2>Password Changed</h2>
    <p>{greeting}</p>
    <p>This is a confirmation that the password for your Sweet Vanilla account was successfully changed at: {timestamp}</p>
    <p>If you made this change, no further action is needed.</p>
    <p>If you did not make this change, please contact us immediately.</p>
    <div class="footer">Sweet Vanilla Team &mdash; <a href="https://sweetvanilla.ca">sweetvanilla.ca</a></div>
  </div>
</body>
</html>"""

    return plain_text, html
