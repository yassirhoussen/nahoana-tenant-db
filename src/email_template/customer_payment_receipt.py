from datetime import datetime


def generate_customer_payment_receipt_email(data: dict) -> tuple[str, str]:
    """
    Generates a customer-facing payment receipt email.

    Args:
        data (dict): Keys expected:
            order         — Order.to_dict()
            invoice       — Invoice.to_dict()
            payment       — Payment.to_dict()
            client        — Client.to_dict() or None
            timestamp     — datetime string (defaults to now)
            payment_stage — "Full" or "Partial" (computed server-side)
            balance_due   — remaining balance after this payment (Decimal or string)

    Returns:
        tuple[str, str]: (plain_text_body, html_body)
    """
    order     = data.get("order", {})
    invoice   = data.get("invoice", {})
    payment   = data.get("payment", {})
    client    = data.get("client") or {}
    timestamp = data.get("timestamp", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    payment_stage = data.get("payment_stage", "Full")
    balance_due = data.get("balance_due", "0.00")

    # ── Client ─────────────────────────────────────────────────────────────────
    first_name    = client.get("first_name", "").strip()
    client_name   = f"{first_name} {client.get('last_name', '')}".strip() or "Valued Customer"
    greeting_name = first_name or client_name

    # ── Order ──────────────────────────────────────────────────────────────────
    order_number    = order.get("order_number", "N/A")
    delivery_method = order.get("delivery_method", "N/A")
    delivery_date   = order.get("delivery_date", "N/A")
    delivery_note   = order.get("delivery_note") or ""

    delivery_addr = order.get("delivery_address") or {}
    if delivery_addr and delivery_method == "Delivery":
        address_line = ", ".join(filter(None, [
            delivery_addr.get("civic_number"),
            delivery_addr.get("street_name"),
            delivery_addr.get("town"),
            delivery_addr.get("province"),
            delivery_addr.get("postal_code"),
        ]))
    else:
        address_line = ""

    # ── Invoice ────────────────────────────────────────────────────────────────
    invoice_number  = invoice.get("invoice_number", "N/A")
    subtotal        = invoice.get("discounted_subtotal", invoice.get("pre_discount_total", "0.00"))
    discount_total  = invoice.get("discount_total", "0.00")
    tax             = invoice.get("tax", "0.00")
    charge_type     = invoice.get("charge_type") or ""
    charge_amount   = invoice.get("charge_amount") or "0.00"
    total_before    = invoice.get("total_before_charge", "0.00")
    invoice_total   = invoice.get("total", "0.00")
    tip_amount      = invoice.get("tip_amount") or "0.00"

    try:
        show_discount = float(str(discount_total)) > 0
    except (ValueError, TypeError):
        show_discount = False
    try:
        show_charge = float(str(charge_amount)) > 0 and charge_type
    except (ValueError, TypeError):
        show_charge = False
    try:
        show_tip = float(str(tip_amount)) > 0
    except (ValueError, TypeError):
        show_tip = False

    # ── Line items ─────────────────────────────────────────────────────────────
    items = invoice.get("items", [])
    items_text_lines = []
    items_html_rows  = []
    for item in items:
        name  = item.get("name", "Item")
        option = item.get("option_name") or ""
        qty   = item.get("quantity", "?")
        unit  = item.get("unit_price", "?")
        sub   = item.get("discounted_subtotal", item.get("subtotal", "?"))
        label = f"{name}{f' ({option})' if option else ''}"
        customizations = item.get("customizations") or []
        custom_text = ""
        custom_html = ""
        for cg in customizations:
            group_name = cg.get("group_name", "")
            parts = cg.get("summary", "")
            if parts:
                custom_text += f"\n      {group_name}: {parts}"
                custom_html += f'<div style="font-size:11px;color:#888;margin-top:2px;padding-left:4px;">{group_name}: {parts}</div>'

        items_text_lines.append(f"  {label}  ×{qty}  @ ${unit}  =  ${sub}{custom_text}")
        items_html_rows.append(f"""
          <tr>
            <td style="padding:8px 10px;border-bottom:1px solid #f0ebe3;">{label}{custom_html}</td>
            <td style="padding:8px 10px;border-bottom:1px solid #f0ebe3;text-align:center;">{qty}</td>
            <td style="padding:8px 10px;border-bottom:1px solid #f0ebe3;text-align:right;">${unit}</td>
            <td style="padding:8px 10px;border-bottom:1px solid #f0ebe3;text-align:right;font-weight:600;">${sub}</td>
          </tr>""")

    items_text = "\n".join(items_text_lines) if items_text_lines else "  (no items)"
    items_html = "".join(items_html_rows) if items_html_rows else \
        '<tr><td colspan="4" style="padding:10px;color:#999;">No items</td></tr>'

    # ── Payment ────────────────────────────────────────────────────────────────
    payment_type   = payment.get("payment_type", "N/A")
    payment_total  = payment.get("total", "N/A")
    transaction_no = payment.get("transaction_number") or ""
    payment_dt     = payment.get("payment_datetime", timestamp)

    # ══════════════════════════════════════════════════════════════════════════
    # PLAIN TEXT
    # ══════════════════════════════════════════════════════════════════════════
    discount_line = f"  Discount savings    : -${discount_total}\n" if show_discount else ""
    charge_line   = f"  {charge_type} fee   : ${charge_amount}\n" if show_charge else ""
    tip_line      = f"  Tip                 : ${tip_amount}\n" if show_tip else ""
    address_block = f"  Delivery address    : {address_line}\n" if address_line else ""
    note_block    = f"  Note                : {delivery_note}\n" if delivery_note else ""
    txn_block     = f"  Transaction #       : {transaction_no}\n" if transaction_no else ""

    is_partial = payment_stage == "Partial"

    if is_partial:
        greeting_block = f"""Hi {greeting_name},

We've received your deposit payment. Your order is confirmed and we'll contact you when the next payment is due.

"""
        payment_section = f"""━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
PAYMENT RECEIVED
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  Amount paid today   : ${payment_total}
  Invoice total       : ${invoice_total}
  Balance due         : ${balance_due}
  Payment method      : {payment_type}
  Date                : {payment_dt}
{txn_block}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"""
    else:
        greeting_block = f"""Hi {greeting_name},

Thank you for your order! We've received your payment and your order is confirmed.

"""
        payment_section = f"""━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
PAYMENT CONFIRMATION
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  Amount              : ${payment_total}
  Payment method      : {payment_type}
  Date                : {payment_dt}
{txn_block}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"""

    plain = f"""{greeting_block}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
ORDER SUMMARY  —  #{order_number}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  Delivery method     : {delivery_method}
  Delivery date       : {delivery_date}
{address_block}{note_block}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
INVOICE  {invoice_number}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

{items_text}

  ─────────────────────────────────────
  Subtotal            : ${subtotal}
{discount_line}  Tax (HST)           : ${tax}
  Total before charge : ${total_before}
{charge_line}{tip_line}  TOTAL AMOUNT DUE    : ${invoice_total}

{payment_section}

Questions? Reply to this email or contact us at hello@sweetvanilladelights.ca

Thank you for choosing Sweet Vanilla!
""".strip()

    # ══════════════════════════════════════════════════════════════════════════
    # HTML
    # ══════════════════════════════════════════════════════════════════════════
    discount_row_html = f"""
              <tr>
                <td style="padding:4px 0;color:#666;">Discount savings</td>
                <td style="text-align:right;color:#c0392b;">− ${discount_total}</td>
              </tr>""" if show_discount else ""

    charge_row_html = f"""
              <tr>
                <td style="padding:4px 0;color:#666;">{charge_type} fee</td>
                <td style="text-align:right;">${charge_amount}</td>
              </tr>""" if show_charge else ""

    tip_row_html = f"""
              <tr>
                <td style="padding:4px 0;color:#666;">Tip</td>
                <td style="text-align:right;">${tip_amount}</td>
              </tr>""" if show_tip else ""

    address_row_html = f"""
              <tr><td style="color:#666;padding:3px 0;">Address</td><td>{address_line}</td></tr>""" if address_line else ""

    note_row_html = f"""
              <tr><td style="color:#666;padding:3px 0;vertical-align:top;">Note</td><td style="font-style:italic;">{delivery_note}</td></tr>""" if delivery_note else ""

    txn_row_html = f"""
              <tr><td style="color:#666;padding:3px 0;">Transaction #</td><td><code style="background:#f8f4ef;padding:2px 6px;border-radius:4px;font-size:12px;">{transaction_no}</code></td></tr>""" if transaction_no else ""

    if is_partial:
        header_title = f"Deposit Received, {greeting_name}"
        header_subtitle = "We'll contact you when the next payment is due."
        payment_confirm_title = "Payment Received"
    else:
        header_title = f"Thank you, {greeting_name}!"
        header_subtitle = "Your payment has been received and your order is confirmed."
        payment_confirm_title = "Payment Confirmation"

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>{"Deposit received" if is_partial else "Payment Receipt"} — Order #{order_number}</title>
</head>
<body style="margin:0;padding:0;background:#faf7f4;font-family:Georgia,serif;color:#3a2e28;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background:#faf7f4;padding:32px 0;">
    <tr><td align="center">
      <table width="600" cellpadding="0" cellspacing="0" style="background:#fff;border-radius:10px;overflow:hidden;box-shadow:0 2px 12px rgba(0,0,0,.07);">

        <!-- Header -->
        <tr>
          <td style="background:#3a2e28;padding:32px 40px 24px;text-align:center;">
            <p style="margin:0 0 8px;color:#d4a96a;font-size:13px;letter-spacing:2px;text-transform:uppercase;font-family:Arial,sans-serif;">Sweet Vanilla</p>
            <h1 style="margin:0;color:#fff;font-size:26px;font-weight:normal;">{header_title}</h1>
            <p style="margin:10px 0 0;color:#b8a99a;font-size:14px;font-family:Arial,sans-serif;">{header_subtitle}</p>
          </td>
        </tr>

        <!-- Confirmation badge -->
        <tr>
          <td style="background:#f5ede1;padding:16px 40px;text-align:center;border-bottom:1px solid #ede0d0;">
            <p style="margin:0;font-family:Arial,sans-serif;font-size:14px;color:#7a5c3e;">
              Order <strong>#{order_number}</strong> &nbsp;·&nbsp; Invoice <strong>{invoice_number}</strong> &nbsp;·&nbsp; {timestamp}
            </p>
          </td>
        </tr>

        <!-- Order details -->
        <tr>
          <td style="padding:28px 40px 0;">
            <h2 style="margin:0 0 14px;font-size:13px;font-family:Arial,sans-serif;letter-spacing:1.5px;text-transform:uppercase;color:#7a5c3e;border-bottom:1px solid #ede0d0;padding-bottom:8px;">Your Order</h2>
            <table width="100%" cellpadding="0" cellspacing="0" style="font-size:14px;font-family:Arial,sans-serif;">
              <tr><td style="width:160px;color:#888;padding:4px 0;">Delivery method</td><td><strong>{delivery_method}</strong></td></tr>
              <tr><td style="color:#888;padding:4px 0;">Expected date</td><td><strong>{delivery_date}</strong></td></tr>
              {address_row_html}
              {note_row_html}
            </table>
          </td>
        </tr>

        <!-- Line items -->
        <tr>
          <td style="padding:24px 40px 0;">
            <h2 style="margin:0 0 14px;font-size:13px;font-family:Arial,sans-serif;letter-spacing:1.5px;text-transform:uppercase;color:#7a5c3e;border-bottom:1px solid #ede0d0;padding-bottom:8px;">Order Items</h2>
            <table width="100%" cellpadding="0" cellspacing="0" style="font-size:13px;font-family:Arial,sans-serif;border-collapse:collapse;">
              <thead>
                <tr style="background:#faf7f4;">
                  <th style="padding:8px 10px;text-align:left;border-bottom:2px solid #ede0d0;font-weight:600;color:#3a2e28;">Item</th>
                  <th style="padding:8px 10px;text-align:center;border-bottom:2px solid #ede0d0;font-weight:600;color:#3a2e28;">Qty</th>
                  <th style="padding:8px 10px;text-align:right;border-bottom:2px solid #ede0d0;font-weight:600;color:#3a2e28;">Unit price</th>
                  <th style="padding:8px 10px;text-align:right;border-bottom:2px solid #ede0d0;font-weight:600;color:#3a2e28;">Subtotal</th>
                </tr>
              </thead>
              <tbody>{items_html}</tbody>
            </table>
          </td>
        </tr>

        <!-- Totals -->
        <tr>
          <td style="padding:16px 40px 0;">
            <table width="100%" cellpadding="0" cellspacing="0" style="font-size:14px;font-family:Arial,sans-serif;max-width:280px;margin-left:auto;">
              <tr>
                <td style="padding:4px 0;color:#666;">Subtotal</td>
                <td style="text-align:right;">${subtotal}</td>
              </tr>
              {discount_row_html}
              <tr>
                <td style="padding:4px 0;color:#666;">Tax (HST)</td>
                <td style="text-align:right;">${tax}</td>
              </tr>
              <tr>
                <td style="padding:4px 0;color:#666;">Total before charge</td>
                <td style="text-align:right;">${total_before}</td>
              </tr>
              {charge_row_html}
              {tip_row_html}
              <tr style="border-top:2px solid #3a2e28;">
                <td style="padding:10px 0 4px;font-size:16px;font-weight:bold;">Total Paid</td>
                <td style="text-align:right;font-size:16px;font-weight:bold;color:#3a2e28;padding:10px 0 4px;">${invoice_total}</td>
              </tr>
            </table>
          </td>
        </tr>

        <!-- Payment confirmation -->
        <tr>
          <td style="padding:24px 40px 0;">
            <h2 style="margin:0 0 14px;font-size:13px;font-family:Arial,sans-serif;letter-spacing:1.5px;text-transform:uppercase;color:#7a5c3e;border-bottom:1px solid #ede0d0;padding-bottom:8px;">{payment_confirm_title}</h2>
            <table width="100%" cellpadding="0" cellspacing="0" style="font-size:14px;font-family:Arial,sans-serif;">
              <tr><td style="width:160px;color:#888;padding:4px 0;">Amount paid today</td><td><strong style="color:#3a2e28;">${payment_total}</strong></td></tr>
              <tr><td style="color:#888;padding:4px 0;">Invoice total</td><td><strong style="color:#3a2e28;">${invoice_total}</strong></td></tr>
              {f'<tr><td style="color:#888;padding:4px 0;">Balance due</td><td><strong style="color:#c0392b;">${balance_due}</strong></td></tr>' if is_partial else ''}
              <tr><td style="color:#888;padding:4px 0;">Payment method</td><td>{payment_type}</td></tr>
              <tr><td style="color:#888;padding:4px 0;">Date</td><td>{payment_dt}</td></tr>
              {txn_row_html}
            </table>
          </td>
        </tr>

        <!-- CTA / contact -->
        <tr>
          <td style="padding:28px 40px 32px;text-align:center;font-family:Arial,sans-serif;font-size:14px;color:#7a5c3e;">
            <p style="margin:0 0 8px;">Questions about your order?</p>
            <a href="mailto:hello@sweetvanilladelights.ca" style="color:#d4a96a;text-decoration:none;font-weight:600;">hello@sweetvanilladelights.ca</a>
          </td>
        </tr>

        <!-- Footer -->
        <tr>
          <td style="background:#3a2e28;padding:18px 40px;text-align:center;font-family:Arial,sans-serif;font-size:12px;color:#8a7a6e;">
            Sweet Vanilla &nbsp;·&nbsp; sweetvanilladelights.ca<br>
            <span style="color:#5a4a44;">This is an automated receipt — please do not reply to this email.</span>
          </td>
        </tr>

      </table>
    </td></tr>
  </table>
</body>
</html>"""

    return plain, html
