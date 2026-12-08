from datetime import datetime


def generate_order_payment_received_email(data: dict) -> tuple[str, str]:
    """
    Generates a plain-text and HTML email notifying the team that a payment
    has been received and the order is now in "Payment Received" status.

    Args:
        data (dict): Keys expected:
            order         — Order.to_dict()
            invoice       — Invoice.to_dict()
            payment       — Payment.to_dict()
            client        — Client.to_dict() or None
            timestamp     — ISO datetime string (defaults to now)

    Returns:
        tuple[str, str]: (plain_text_body, html_body)
    """
    order   = data.get("order", {})
    invoice = data.get("invoice", {})
    payment = data.get("payment", {})
    client  = data.get("client") or {}
    timestamp = data.get("timestamp", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

    # ── Client info ────────────────────────────────────────────────────────────
    client_name = f"{client.get('first_name', '')} {client.get('last_name', '')}".strip() or "N/A"
    client_email = client.get("email", "N/A")
    client_phone = client.get("phone_number", "N/A")

    # ── Order info ─────────────────────────────────────────────────────────────
    order_id       = order.get("order_id", "N/A")
    order_number   = order.get("order_number", "N/A")
    order_status   = order.get("status", "N/A")
    delivery_method = order.get("delivery_method", "N/A")
    delivery_date  = order.get("delivery_date", "N/A")
    delivery_note  = order.get("delivery_note") or ""
    order_source   = order.get("source", "N/A")
    order_created  = order.get("created_at", "N/A")

    delivery_addr  = order.get("delivery_address") or {}
    if delivery_addr:
        address_line = ", ".join(filter(None, [
            delivery_addr.get("civic_number"),
            delivery_addr.get("street_name"),
            delivery_addr.get("town"),
            delivery_addr.get("province"),
            delivery_addr.get("postal_code"),
            delivery_addr.get("country"),
        ]))
    else:
        address_line = "N/A"

    # ── Invoice info ───────────────────────────────────────────────────────────
    invoice_id     = invoice.get("invoice_id", "N/A")
    invoice_number = invoice.get("invoice_number", "N/A")
    invoice_status = invoice.get("status", "N/A")
    subtotal       = invoice.get("discounted_subtotal", invoice.get("pre_discount_total", "N/A"))
    discount_total = invoice.get("discount_total", "0.00")
    tax            = invoice.get("tax", "N/A")
    charge_type    = invoice.get("charge_type") or "N/A"
    charge_amount  = invoice.get("charge_amount") or "0.00"
    total_before   = invoice.get("total_before_charge", "N/A")
    invoice_total  = invoice.get("total", "N/A")

    # ── Invoice line items ─────────────────────────────────────────────────────
    items = invoice.get("items", [])
    items_text_lines = []
    items_html_rows  = []
    for item in items:
        name     = item.get("name", "Unknown item")
        option   = item.get("option_name") or ""
        qty      = item.get("quantity", "?")
        unit     = item.get("unit_price", "?")
        subtotal_line = item.get("discounted_subtotal", item.get("subtotal", "?"))
        taxable  = "Taxable" if str(item.get("is_taxable", "true")).lower() == "true" else "Non-taxable"
        label    = f"{name}{f' ({option})' if option else ''}"
        customizations = item.get("customizations") or []
        custom_text = ""
        custom_html = ""
        for cg in customizations:
            group_name = cg.get("group_name", "")
            parts = cg.get("summary", "")
            if parts:
                custom_text += f"\n      {group_name}: {parts}"
                custom_html += f'<div style="font-size:11px;color:#777;margin-top:2px;padding-left:4px;">{group_name}: {parts}</div>'

        items_text_lines.append(
            f"  • {label}  ×{qty}  @ ${unit}  =  ${subtotal_line}  [{taxable}]{custom_text}"
        )
        items_html_rows.append(f"""
          <tr>
            <td style="padding:6px 8px;border-bottom:1px solid #eee;">{label}{custom_html}</td>
            <td style="padding:6px 8px;border-bottom:1px solid #eee;text-align:center;">{qty}</td>
            <td style="padding:6px 8px;border-bottom:1px solid #eee;text-align:right;">${unit}</td>
            <td style="padding:6px 8px;border-bottom:1px solid #eee;text-align:right;">${subtotal_line}</td>
            <td style="padding:6px 8px;border-bottom:1px solid #eee;text-align:center;color:#888;">{taxable}</td>
          </tr>""")

    items_text  = "\n".join(items_text_lines) if items_text_lines else "  (no line items)"
    items_html  = "".join(items_html_rows)    if items_html_rows  else '<tr><td colspan="5" style="padding:8px;color:#999;">No line items</td></tr>'

    # ── Payment info ───────────────────────────────────────────────────────────
    payment_id     = payment.get("payment_id", "N/A")
    payment_type   = payment.get("payment_type", "N/A")
    payment_source = payment.get("payment_source") or "N/A"
    payment_method = payment.get("payment_method", "N/A")
    payment_stage  = payment.get("payment_stage", "N/A")
    payment_total  = payment.get("total", "N/A")
    transaction_no = payment.get("transaction_number") or "N/A"
    payment_notes  = payment.get("notes") or ""
    payment_dt     = payment.get("payment_datetime", "N/A")

    # ══════════════════════════════════════════════════════════════════════════
    # PLAIN TEXT
    # ══════════════════════════════════════════════════════════════════════════
    plain = f"""
Payment Received — Sweet Vanilla Order Notification
=====================================================
Received at: {timestamp}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
CLIENT
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  Name   : {client_name}
  Email  : {client_email}
  Phone  : {client_phone}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
ORDER  #{order_number}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  Order ID       : {order_id}
  Status         : {order_status}
  Source         : {order_source}
  Delivery method: {delivery_method}
  Delivery date  : {delivery_date}
  Delivery address: {address_line}
  Delivery note  : {delivery_note or '—'}
  Created at     : {order_created}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
INVOICE  {invoice_number}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  Invoice ID     : {invoice_id}
  Status         : {invoice_status}

Items:
{items_text}

  Subtotal (after discounts) : ${subtotal}
  Discount savings           : -${discount_total}
  Tax                        : ${tax}
  Total before charge        : ${total_before}
  {charge_type} charge       : ${charge_amount}
  ─────────────────────────────
  TOTAL                      : ${invoice_total}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
PAYMENT
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  Payment ID     : {payment_id}
  Amount         : ${payment_total}
  Type           : {payment_type}
  Source         : {payment_source}
  Method         : {payment_method}
  Stage          : {payment_stage}
  Transaction #  : {transaction_no}
  Date/Time      : {payment_dt}
  Notes          : {payment_notes or '—'}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
This is an automated notification. Do not reply.
Sweet Vanilla — orders@sweetvanilladelights.ca
""".strip()

    # ══════════════════════════════════════════════════════════════════════════
    # HTML
    # ══════════════════════════════════════════════════════════════════════════
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Payment Received — Order {order_number}</title>
</head>
<body style="margin:0;padding:0;background:#f4f4f4;font-family:Arial,sans-serif;color:#333;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background:#f4f4f4;padding:24px 0;">
    <tr><td align="center">
      <table width="620" cellpadding="0" cellspacing="0" style="background:#fff;border-radius:8px;overflow:hidden;box-shadow:0 2px 8px rgba(0,0,0,.08);">

        <!-- Header -->
        <tr>
          <td style="background:#2d6a4f;padding:24px 32px;">
            <h1 style="margin:0;color:#fff;font-size:22px;">✅ Payment Received</h1>
            <p style="margin:6px 0 0;color:#b7e4c7;font-size:13px;">Order {order_number} &nbsp;·&nbsp; {timestamp}</p>
          </td>
        </tr>

        <!-- Client -->
        <tr>
          <td style="padding:24px 32px 0;">
            <h2 style="margin:0 0 12px;font-size:15px;color:#2d6a4f;border-bottom:2px solid #d8f3dc;padding-bottom:6px;">CLIENT</h2>
            <table width="100%" cellpadding="0" cellspacing="0" style="font-size:14px;">
              <tr><td style="width:140px;color:#666;padding:3px 0;">Name</td><td><strong>{client_name}</strong></td></tr>
              <tr><td style="color:#666;padding:3px 0;">Email</td><td>{client_email}</td></tr>
              <tr><td style="color:#666;padding:3px 0;">Phone</td><td>{client_phone}</td></tr>
            </table>
          </td>
        </tr>

        <!-- Order -->
        <tr>
          <td style="padding:20px 32px 0;">
            <h2 style="margin:0 0 12px;font-size:15px;color:#2d6a4f;border-bottom:2px solid #d8f3dc;padding-bottom:6px;">ORDER &nbsp;<span style="color:#555;font-weight:normal;">#{order_number}</span></h2>
            <table width="100%" cellpadding="0" cellspacing="0" style="font-size:14px;">
              <tr><td style="width:160px;color:#666;padding:3px 0;">Order ID</td><td style="color:#888;font-size:12px;">{order_id}</td></tr>
              <tr><td style="color:#666;padding:3px 0;">Status</td><td><span style="background:#d8f3dc;color:#1b4332;padding:2px 8px;border-radius:12px;font-size:12px;">{order_status}</span></td></tr>
              <tr><td style="color:#666;padding:3px 0;">Source</td><td>{order_source}</td></tr>
              <tr><td style="color:#666;padding:3px 0;">Delivery method</td><td>{delivery_method}</td></tr>
              <tr><td style="color:#666;padding:3px 0;">Delivery date</td><td><strong>{delivery_date}</strong></td></tr>
              <tr><td style="color:#666;padding:3px 0;">Address</td><td>{address_line}</td></tr>
              {"<tr><td style='color:#666;padding:3px 0;'>Note</td><td style='font-style:italic;'>" + delivery_note + "</td></tr>" if delivery_note else ""}
              <tr><td style="color:#666;padding:3px 0;">Created</td><td>{order_created}</td></tr>
            </table>
          </td>
        </tr>

        <!-- Invoice -->
        <tr>
          <td style="padding:20px 32px 0;">
            <h2 style="margin:0 0 12px;font-size:15px;color:#2d6a4f;border-bottom:2px solid #d8f3dc;padding-bottom:6px;">INVOICE &nbsp;<span style="color:#555;font-weight:normal;">{invoice_number}</span></h2>
            <p style="margin:0 0 10px;font-size:12px;color:#aaa;">Invoice ID: {invoice_id} &nbsp;·&nbsp; Status: <strong>{invoice_status}</strong></p>

            <!-- Line items table -->
            <table width="100%" cellpadding="0" cellspacing="0" style="font-size:13px;border-collapse:collapse;margin-bottom:16px;">
              <thead>
                <tr style="background:#f0faf3;">
                  <th style="padding:8px;text-align:left;border-bottom:2px solid #d8f3dc;">Item</th>
                  <th style="padding:8px;text-align:center;border-bottom:2px solid #d8f3dc;">Qty</th>
                  <th style="padding:8px;text-align:right;border-bottom:2px solid #d8f3dc;">Unit price</th>
                  <th style="padding:8px;text-align:right;border-bottom:2px solid #d8f3dc;">Subtotal</th>
                  <th style="padding:8px;text-align:center;border-bottom:2px solid #d8f3dc;">Tax</th>
                </tr>
              </thead>
              <tbody>{items_html}</tbody>
            </table>

            <!-- Totals -->
            <table width="100%" cellpadding="0" cellspacing="0" style="font-size:14px;max-width:320px;margin-left:auto;">
              <tr><td style="padding:3px 0;color:#666;">Subtotal (after discounts)</td><td style="text-align:right;">${subtotal}</td></tr>
              <tr><td style="padding:3px 0;color:#666;">Discount savings</td><td style="text-align:right;color:#e76f51;">− ${discount_total}</td></tr>
              <tr><td style="padding:3px 0;color:#666;">Tax (HST)</td><td style="text-align:right;">${tax}</td></tr>
              <tr><td style="padding:3px 0;color:#666;">Total before charge</td><td style="text-align:right;">${total_before}</td></tr>
              <tr><td style="padding:3px 0;color:#666;">{charge_type} charge</td><td style="text-align:right;">${charge_amount}</td></tr>
              <tr style="border-top:2px solid #2d6a4f;">
                <td style="padding:6px 0;font-weight:bold;font-size:16px;">TOTAL</td>
                <td style="text-align:right;font-weight:bold;font-size:16px;color:#2d6a4f;">${invoice_total}</td>
              </tr>
            </table>
          </td>
        </tr>

        <!-- Payment -->
        <tr>
          <td style="padding:20px 32px 28px;">
            <h2 style="margin:0 0 12px;font-size:15px;color:#2d6a4f;border-bottom:2px solid #d8f3dc;padding-bottom:6px;">PAYMENT</h2>
            <table width="100%" cellpadding="0" cellspacing="0" style="font-size:14px;">
              <tr><td style="width:160px;color:#666;padding:3px 0;">Payment ID</td><td style="color:#888;font-size:12px;">{payment_id}</td></tr>
              <tr><td style="color:#666;padding:3px 0;">Amount</td><td><strong style="color:#2d6a4f;">${payment_total}</strong></td></tr>
              <tr><td style="color:#666;padding:3px 0;">Type</td><td>{payment_type}</td></tr>
              <tr><td style="color:#666;padding:3px 0;">Source</td><td>{payment_source}</td></tr>
              <tr><td style="color:#666;padding:3px 0;">Method</td><td>{payment_method}</td></tr>
              <tr><td style="color:#666;padding:3px 0;">Stage</td><td>{payment_stage}</td></tr>
              <tr><td style="color:#666;padding:3px 0;">Transaction #</td><td><code style="background:#f4f4f4;padding:2px 6px;border-radius:4px;">{transaction_no}</code></td></tr>
              <tr><td style="color:#666;padding:3px 0;">Date / Time</td><td>{payment_dt}</td></tr>
              {"<tr><td style='color:#666;padding:3px 0;'>Notes</td><td style='font-style:italic;'>" + payment_notes + "</td></tr>" if payment_notes else ""}
            </table>
          </td>
        </tr>

        <!-- Footer -->
        <tr>
          <td style="background:#f0faf3;padding:16px 32px;text-align:center;font-size:12px;color:#888;border-top:1px solid #d8f3dc;">
            Automated notification — Sweet Vanilla &nbsp;·&nbsp; orders@sweetvanilladelights.ca
          </td>
        </tr>

      </table>
    </td></tr>
  </table>
</body>
</html>"""

    return plain, html
