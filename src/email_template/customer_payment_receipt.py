from src.config.tenant_settings import get_branding
from src.utils.html_text import escape_html as h
from src.utils.money import format_money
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
    # Tenant branding (Phase 2): every brand value in this email comes from here.
    b = data.get("branding") or get_branding()
    brand, contact, phone = b["name"], b["contact_email"], b["phone"]
    primary, light, page_bg = b["primary_color"], b["light_color"], b["background_color"]
    footer_address = b["footer_address"]
    website_href = b["website"] or f"mailto:{contact}"
    website_label = b["website"].split("://", 1)[-1] if b["website"] else contact
    contact_line = "  |  ".join(x for x in (contact, phone) if x)

    currency = (data.get("invoice") or {}).get("currency")  # frozen on the invoice; the tenant's currency when absent

    def money(amount):
        return format_money(amount, currency) if currency else format_money(amount)

    tax_names = [t["name"] for t in ((data.get("invoice") or {}).get("taxes") or []) if t.get("name")]
    tax_label = f"Tax ({', '.join(tax_names)})" if tax_names else "Tax"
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
                custom_html += f'<div style="font-size:11px;color:#888;margin-top:2px;padding-left:4px;">{h(group_name)}: {h(parts)}</div>'

        items_text_lines.append(f"  {label}  ×{qty}  @ {money(unit)}  =  {money(sub)}{custom_text}")
        items_html_rows.append(f"""
          <tr>
            <td style="padding:8px 10px;border-bottom:1px solid {light};">{h(label)}{custom_html}</td>
            <td style="padding:8px 10px;border-bottom:1px solid {light};text-align:center;">{h(qty)}</td>
            <td style="padding:8px 10px;border-bottom:1px solid {light};text-align:right;">{h(money(unit))}</td>
            <td style="padding:8px 10px;border-bottom:1px solid {light};text-align:right;font-weight:600;">{h(money(sub))}</td>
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
    discount_line = f"  Discount savings    : -{money(discount_total)}\n" if show_discount else ""
    charge_line   = f"  {charge_type} fee   : {money(charge_amount)}\n" if show_charge else ""
    tip_line      = f"  Tip                 : {money(tip_amount)}\n" if show_tip else ""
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
  Amount paid today   : {money(payment_total)}
  Invoice total       : {money(invoice_total)}
  Balance due         : {money(balance_due)}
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
  Amount              : {money(payment_total)}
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
  Subtotal            : {money(subtotal)}
{discount_line}  {tax_label:<20}: {money(tax)}
  Total before charge : {money(total_before)}
{charge_line}{tip_line}  TOTAL AMOUNT DUE    : {money(invoice_total)}

{payment_section}

Questions? Reply to this email or contact us at {contact}

Thank you for choosing {brand}!
""".strip()

    # ══════════════════════════════════════════════════════════════════════════
    # HTML
    # ══════════════════════════════════════════════════════════════════════════
    # Everything below goes into HTML: escape it (the plain text above stays raw).
    primary = h(primary)
    light = h(light)
    page_bg = h(page_bg)
    brand = h(brand)
    contact = h(contact)
    phone = h(phone)
    footer_address = h(footer_address)
    greeting_name = h(greeting_name)
    order_number = h(order_number)
    delivery_method = h(delivery_method)
    delivery_date = h(delivery_date)
    delivery_note = h(delivery_note)
    address_line = h(address_line)
    invoice_number = h(invoice_number)
    subtotal = h(subtotal)
    discount_total = h(discount_total)
    tax = h(tax)
    charge_type = h(charge_type)
    charge_amount = h(charge_amount)
    total_before = h(total_before)
    invoice_total = h(invoice_total)
    tip_amount = h(tip_amount)
    payment_type = h(payment_type)
    payment_total = h(payment_total)
    transaction_no = h(transaction_no)
    payment_dt = h(payment_dt)
    timestamp = h(timestamp)
    balance_due = h(balance_due)

    discount_row_html = f"""
              <tr>
                <td style="padding:4px 0;color:#666;">Discount savings</td>
                <td style="text-align:right;color:#c0392b;">− {money(discount_total)}</td>
              </tr>""" if show_discount else ""

    charge_row_html = f"""
              <tr>
                <td style="padding:4px 0;color:#666;">{charge_type} fee</td>
                <td style="text-align:right;">{money(charge_amount)}</td>
              </tr>""" if show_charge else ""

    tip_row_html = f"""
              <tr>
                <td style="padding:4px 0;color:#666;">Tip</td>
                <td style="text-align:right;">{money(tip_amount)}</td>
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
<body style="margin:0;padding:0;background:{page_bg};font-family:Georgia,serif;color:#333333;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background:{page_bg};padding:32px 0;">
    <tr><td align="center">
      <table width="600" cellpadding="0" cellspacing="0" style="background:#fff;border-radius:10px;overflow:hidden;box-shadow:0 2px 12px rgba(0,0,0,.07);">

        <!-- Header -->
        <tr>
          <td style="background:{primary};padding:32px 40px 24px;text-align:center;">
            <p style="margin:0 0 8px;color:#ffffff;font-size:13px;letter-spacing:2px;text-transform:uppercase;font-family:Arial,sans-serif;">{brand}</p>
            <h1 style="margin:0;color:#fff;font-size:26px;font-weight:normal;">{header_title}</h1>
            <p style="margin:10px 0 0;color:#f0f0f0;font-size:14px;font-family:Arial,sans-serif;">{header_subtitle}</p>
          </td>
        </tr>

        <!-- Confirmation badge -->
        <tr>
          <td style="background:{light};padding:16px 40px;text-align:center;border-bottom:1px solid {light};">
            <p style="margin:0;font-family:Arial,sans-serif;font-size:14px;color:#555555;">
              Order <strong>#{order_number}</strong> &nbsp;·&nbsp; Invoice <strong>{invoice_number}</strong> &nbsp;·&nbsp; {timestamp}
            </p>
          </td>
        </tr>

        <!-- Order details -->
        <tr>
          <td style="padding:28px 40px 0;">
            <h2 style="margin:0 0 14px;font-size:13px;font-family:Arial,sans-serif;letter-spacing:1.5px;text-transform:uppercase;color:#555555;border-bottom:1px solid {light};padding-bottom:8px;">Your Order</h2>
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
            <h2 style="margin:0 0 14px;font-size:13px;font-family:Arial,sans-serif;letter-spacing:1.5px;text-transform:uppercase;color:#555555;border-bottom:1px solid {light};padding-bottom:8px;">Order Items</h2>
            <table width="100%" cellpadding="0" cellspacing="0" style="font-size:13px;font-family:Arial,sans-serif;border-collapse:collapse;">
              <thead>
                <tr style="background:{page_bg};">
                  <th style="padding:8px 10px;text-align:left;border-bottom:2px solid {light};font-weight:600;color:{primary};">Item</th>
                  <th style="padding:8px 10px;text-align:center;border-bottom:2px solid {light};font-weight:600;color:{primary};">Qty</th>
                  <th style="padding:8px 10px;text-align:right;border-bottom:2px solid {light};font-weight:600;color:{primary};">Unit price</th>
                  <th style="padding:8px 10px;text-align:right;border-bottom:2px solid {light};font-weight:600;color:{primary};">Subtotal</th>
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
                <td style="text-align:right;">{money(subtotal)}</td>
              </tr>
              {discount_row_html}
              <tr>
                <td style="padding:4px 0;color:#666;">{tax_label}</td>
                <td style="text-align:right;">{money(tax)}</td>
              </tr>
              <tr>
                <td style="padding:4px 0;color:#666;">Total before charge</td>
                <td style="text-align:right;">{money(total_before)}</td>
              </tr>
              {charge_row_html}
              {tip_row_html}
              <tr style="border-top:2px solid {primary};">
                <td style="padding:10px 0 4px;font-size:16px;font-weight:bold;">Total Paid</td>
                <td style="text-align:right;font-size:16px;font-weight:bold;color:{primary};padding:10px 0 4px;">{money(invoice_total)}</td>
              </tr>
            </table>
          </td>
        </tr>

        <!-- Payment confirmation -->
        <tr>
          <td style="padding:24px 40px 0;">
            <h2 style="margin:0 0 14px;font-size:13px;font-family:Arial,sans-serif;letter-spacing:1.5px;text-transform:uppercase;color:#555555;border-bottom:1px solid {light};padding-bottom:8px;">{payment_confirm_title}</h2>
            <table width="100%" cellpadding="0" cellspacing="0" style="font-size:14px;font-family:Arial,sans-serif;">
              <tr><td style="width:160px;color:#888;padding:4px 0;">Amount paid today</td><td><strong style="color:{primary};">{money(payment_total)}</strong></td></tr>
              <tr><td style="color:#888;padding:4px 0;">Invoice total</td><td><strong style="color:{primary};">{money(invoice_total)}</strong></td></tr>
              {f'<tr><td style="color:#888;padding:4px 0;">Balance due</td><td><strong style="color:#c0392b;">{money(balance_due)}</strong></td></tr>' if is_partial else ''}
              <tr><td style="color:#888;padding:4px 0;">Payment method</td><td>{payment_type}</td></tr>
              <tr><td style="color:#888;padding:4px 0;">Date</td><td>{payment_dt}</td></tr>
              {txn_row_html}
            </table>
          </td>
        </tr>

        <!-- CTA / contact -->
        <tr>
          <td style="padding:28px 40px 32px;text-align:center;font-family:Arial,sans-serif;font-size:14px;color:#555555;">
            <p style="margin:0 0 8px;">Questions about your order?</p>
            <a href="mailto:{contact}" style="color:{primary};text-decoration:none;font-weight:600;">{contact}</a>
          </td>
        </tr>

        <!-- Footer -->
        <tr>
          <td style="background:{primary};padding:18px 40px;text-align:center;font-family:Arial,sans-serif;font-size:12px;color:#f0f0f0;">
            {brand} &nbsp;·&nbsp; {footer_address}<br>
            <span style="color:#dddddd;">This is an automated receipt — please do not reply to this email.</span>
          </td>
        </tr>

      </table>
    </td></tr>
  </table>
</body>
</html>"""

    return plain, html
