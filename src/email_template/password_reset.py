from datetime import datetime


def generate_password_reset_email(data):
    """
    Generates an email template for password reset.

    Args:
        data (dict): Dictionary containing 'reset_code' (str) and optionally
                     'first_name' (str) and 'timestamp' (str).

    Returns:
        str: Formatted email content.
    """
    reset_code = data.get("reset_code")
    first_name = data.get("first_name", "")
    timestamp = data.get("timestamp", datetime.now().isoformat())
    greeting = f"Dear {first_name}," if first_name else "Dear User,"

    email_content = f"""
{greeting}

We received a request to reset the password for your Sweet Vanilla account.

Your password reset code is: {reset_code}

This code was generated at: {timestamp}
It will expire shortly. Please use it to reset your password as soon as possible.

If you did not request a password reset, please ignore this email. Your password will remain unchanged.

Best regards,
Sweet Vanilla Team
    """
    return email_content.strip()
