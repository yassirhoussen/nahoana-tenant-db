from src.email_template.order_email import build_order_email


def generate_order_confirmation_email(data: dict) -> tuple[str, str]:
    """
    The customer's order confirmation email, in the tenant's language(s) and currency
    (layout and wording: src/email_template/order_email.py).

    Args:
        data (dict): Keys expected:
            order        — Order.to_dict()
            client       — Client.to_dict()
            summary      — OrderLogic.calculate_order_summary() result
            order_url    — full URL to view the order on the shop
            branding     — optional; defaults to the current tenant's get_branding()

    Returns:
        tuple[str, str]: (plain_text_body, html_body)
    """
    return build_order_email("confirmation", data)
