from datetime import datetime

def generate_otp_email(data):
    """
    Generates an email template for OTP verification.

    Args:
        data (dict): Dictionary containing 'otp' (str/int) and 'timestamp' (str).

    Returns:
        str: Formatted email content.
    """
    otp = data.get('otp')
    timestamp = data.get('timestamp', datetime.now().isoformat())

    email_content = f"""
    Dear User,

    Your One-Time Password (OTP) is: {otp}

    This OTP was generated at: {timestamp}
    Please use this code to complete your verification process.

    If you did not request this code, please ignore this email.

    Best regards,
    Your Security Team
    """
    return email_content.strip()