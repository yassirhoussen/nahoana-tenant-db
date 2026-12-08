from src.config.tenant_settings import get_branding
from src.utils.html_text import escape_html as h
def generate_order_update_email(data: dict) -> tuple[str, str]:
    """
    Generates a bilingual (FR primary / EN secondary) order update email for the customer.
    Based on generate_order_confirmation_email() in order_confirmation.py — same layout
    and data contract, with "update" rather than "confirmation" messaging so the two are
    visually distinguishable in an inbox while still giving the customer the full current
    order summary and a link to view it.

    Args:
        data (dict): Keys expected:
            order        — Order.to_dict()
            client       — Client.to_dict()
            summary      — OrderLogic.calculate_order_summary() result
            order_url    — full URL to view the order on the shop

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
    order = data.get("order", {})
    client = data.get("client", {})
    summary = data.get("summary", {})
    order_url = data.get("order_url", "")

    client_name = f"{client.get('first_name', '')} {client.get('last_name', '')}".strip() or "Client"
    order_id = order.get("order_id", "")
    order_number = order.get("order_number", order_id)
    delivery_method = order.get("delivery_method", "")
    delivery_date = order.get("delivery_date", "")
    delivery_note = order.get("delivery_note") or ""

    delivery_addr = order.get("delivery_address") or {}
    if delivery_addr:
        address_line = ", ".join(filter(None, [
            delivery_addr.get("civic_number"),
            delivery_addr.get("street_name"),
            delivery_addr.get("town"),
            delivery_addr.get("province"),
            delivery_addr.get("postal_code"),
        ]))
    else:
        address_line = ""

    items = summary.get("items", order.get("orderItems", []))
    total_after_charge = summary.get("total_after_charge", summary.get("total", ""))
    tax = summary.get("tax", "")
    discount_total = summary.get("discount_total", "0.00")
    tip_amount = summary.get("tip_amount", "0.00")

    is_delivery = str(delivery_method).upper() == "DELIVERY"
    method_fr = "Livraison" if is_delivery else "Cueillette"
    method_en = "Delivery" if is_delivery else "Pickup"

    # ── Line items ─────────────────────────────────────────────────────────────
    items_text_lines = []
    items_html_rows = []
    for item in items:
        if item.get("item_id") in ("delivery", "tip"):
            continue
        name = item.get("name", "Article")
        option = item.get("option_name") or ""
        qty = item.get("quantity", "")
        subtotal = item.get("discounted_subtotal", item.get("subtotal", ""))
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
        items_text_lines.append(f"  • {label}  ×{qty}  =  ${subtotal}{custom_text}")
        items_html_rows.append(f"""
          <tr>
            <td style="padding:7px 8px;border-bottom:1px solid {light};">{h(label)}{custom_html}</td>
            <td style="padding:7px 8px;border-bottom:1px solid {light};text-align:center;">{h(qty)}</td>
            <td style="padding:7px 8px;border-bottom:1px solid {light};text-align:right;">${h(subtotal)}</td>
          </tr>""")

    items_text = "\n".join(items_text_lines) or "  (aucun article / no items)"
    items_html = "".join(items_html_rows) or '<tr><td colspan="3" style="padding:8px;color:#aaa;">—</td></tr>'

    discount_row_text = f"\n  Rabais / Discount        : -${discount_total}" if float(str(discount_total or 0)) > 0 else ""
    tip_row_text = f"\n  Pourboire / Tip          : ${tip_amount}" if float(str(tip_amount or 0)) > 0 else ""
    discount_row_html = f'<tr><td style="padding:3px 0;color:#666;">Rabais / Discount</td><td style="text-align:right;color:#c0392b;">− ${h(discount_total)}</td></tr>' if float(str(discount_total or 0)) > 0 else ""
    tip_row_html = f'<tr><td style="padding:3px 0;color:#666;">Pourboire / Tip</td><td style="text-align:right;">${h(tip_amount)}</td></tr>' if float(str(tip_amount or 0)) > 0 else ""

    delivery_html = ""
    if is_delivery and address_line:
        delivery_html = f'<tr><td style="color:#666;padding:3px 0;">Adresse / Address</td><td>{h(address_line)}</td></tr>'
    if delivery_note:
        delivery_html += f'<tr><td style="color:#666;padding:3px 0;">Note</td><td style="font-style:italic;">{h(delivery_note)}</td></tr>'

    # ══════════════════════════════════════════════════════════════════════════
    # PLAIN TEXT
    # ══════════════════════════════════════════════════════════════════════════
    plain = f"""
Votre commande {brand} a été mise à jour / Your {brand} order has been updated
====================================================================================

Bonjour {client_name},

Votre commande a été modifiée. Voici le récapitulatif à jour.
Your order has been changed. Here is the updated summary.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
COMMANDE / ORDER  #{order_number}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  Mode             : {method_fr} / {method_en}
  Date             : {delivery_date or '—'}
  {f'Adresse         : {address_line}' if is_delivery and address_line else ''}
  {f'Note            : {delivery_note}' if delivery_note else ''}

Articles / Items:
{items_text}
{discount_row_text}
  Taxes / Tax              : ${tax}
{tip_row_text}
  ──────────────────────────────────
  TOTAL                    : ${total_after_charge}
{f'''
Voir votre commande / View your order:
{order_url}
''' if order_url else ''}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
AVIS : Ceci n'est pas une facture.
NOTE: This is not an invoice. A receipt will be sent upon payment.
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Merci de magasiner chez {brand} !
Thank you for shopping at {brand}!

{contact_line}
""".strip()

    # ══════════════════════════════════════════════════════════════════════════
    # HTML
    # ══════════════════════════════════════════════════════════════════════════
    # Everything below goes into HTML: escape it (the plain text above stays raw).
    header_brand = (
        f'<img src="{h(b["logo_url"])}" alt="{h(brand)}" style="max-height:56px;max-width:240px;">'
        if b["logo_url"] else h(brand)
    )
    primary = h(primary)
    light = h(light)
    page_bg = h(page_bg)
    brand = h(brand)
    contact = h(contact)
    phone = h(phone)
    client_name = h(client_name)
    order_number = h(order_number)
    delivery_date = h(delivery_date)
    tax = h(tax)
    total_after_charge = h(total_after_charge)
    order_url = h(order_url)

    html = f"""<!DOCTYPE html>
<html lang="fr">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Mise à jour de commande #{order_number}</title>
</head>
<body style="margin:0;padding:0;background:{page_bg};font-family:Arial,sans-serif;color:#333333;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background:{page_bg};padding:24px 0;">
    <tr><td align="center">
      <table width="600" cellpadding="0" cellspacing="0" style="background:#fff;border-radius:10px;overflow:hidden;box-shadow:0 2px 10px rgba(0,0,0,.08);">

        <!-- Header -->
        <tr>
          <td style="background:{primary};padding:28px 32px;text-align:center;">
            <h1 style="margin:0;color:#fff;font-size:24px;letter-spacing:0.5px;">{header_brand}</h1>
            <p style="margin:8px 0 0;color:#ffffff;font-size:14px;">
              Mise à jour de commande &nbsp;·&nbsp; Order Update
            </p>
          </td>
        </tr>

        <!-- Greeting -->
        <tr>
          <td style="padding:28px 32px 0;">
            <p style="margin:0;font-size:16px;">Bonjour / Hello <strong>{client_name}</strong>,</p>
            <p style="margin:10px 0 0;font-size:14px;color:#666;line-height:1.6;">
              Votre commande a été modifiée. Voici le récapitulatif à jour.<br>
              <em>Your order has been changed. Here is the updated summary.</em>
            </p>
          </td>
        </tr>

        <!-- Order meta -->
        <tr>
          <td style="padding:20px 32px 0;">
            <h2 style="margin:0 0 12px;font-size:14px;color:{primary};border-bottom:2px solid {light};padding-bottom:6px;text-transform:uppercase;letter-spacing:0.5px;">
              Commande / Order &nbsp;<span style="color:#888;font-weight:normal;">#{order_number}</span>
            </h2>
            <table width="100%" cellpadding="0" cellspacing="0" style="font-size:14px;">
              <tr><td style="width:160px;color:#888;padding:4px 0;">Mode</td><td><strong>{method_fr} / {method_en}</strong></td></tr>
              <tr><td style="color:#888;padding:4px 0;">Date</td><td><strong>{delivery_date or '—'}</strong></td></tr>
              {delivery_html}
            </table>
          </td>
        </tr>

        <!-- Items -->
        <tr>
          <td style="padding:20px 32px 0;">
            <h2 style="margin:0 0 12px;font-size:14px;color:{primary};border-bottom:2px solid {light};padding-bottom:6px;text-transform:uppercase;letter-spacing:0.5px;">
              Articles / Items
            </h2>
            <table width="100%" cellpadding="0" cellspacing="0" style="font-size:13px;border-collapse:collapse;">
              <thead>
                <tr style="background:{light};">
                  <th style="padding:8px;text-align:left;border-bottom:2px solid {light};">Article / Item</th>
                  <th style="padding:8px;text-align:center;border-bottom:2px solid {light};">Qté</th>
                  <th style="padding:8px;text-align:right;border-bottom:2px solid {light};">Sous-total</th>
                </tr>
              </thead>
              <tbody>{items_html}</tbody>
            </table>
          </td>
        </tr>

        <!-- Totals -->
        <tr>
          <td style="padding:16px 32px 0;">
            <table width="100%" cellpadding="0" cellspacing="0" style="font-size:14px;max-width:280px;margin-left:auto;">
              {discount_row_html}
              <tr><td style="padding:3px 0;color:#888;">Taxes / Tax</td><td style="text-align:right;">${tax}</td></tr>
              {tip_row_html}
              <tr style="border-top:2px solid {primary};">
                <td style="padding:8px 0 4px;font-weight:bold;font-size:16px;">TOTAL</td>
                <td style="text-align:right;font-weight:bold;font-size:16px;color:{primary};">${total_after_charge}</td>
              </tr>
            </table>
          </td>
        </tr>

        <!-- Not-an-invoice notice -->
        <tr>
          <td style="padding:16px 32px 0;">
            <table width="100%" cellpadding="0" cellspacing="0">
              <tr>
                <td style="background:#fff8e6;border:1px solid #f5d87a;border-radius:6px;padding:10px 14px;font-size:12px;color:#7a5c00;text-align:center;">
                  ⚠️&nbsp; <strong>Ceci n'est pas une facture.</strong> &nbsp;/&nbsp; <strong>This is not an invoice.</strong><br>
                  <span style="font-weight:normal;">Un reçu vous sera envoyé après réception du paiement. &nbsp;·&nbsp; A receipt will be sent upon payment.</span>
                </td>
              </tr>
            </table>
          </td>
        </tr>

        <!-- CTA -->
        {f'''<tr>
          <td style="padding:24px 32px;text-align:center;">
            <a href="{order_url}" style="display:inline-block;background:{primary};color:#fff;text-decoration:none;padding:12px 28px;border-radius:6px;font-size:14px;font-weight:bold;">
              Voir ma commande &nbsp;/&nbsp; View my order
            </a>
          </td>
        </tr>''' if order_url else ''}

        <!-- Footer -->
        <tr>
          <td style="background:{light};padding:16px 32px;text-align:center;font-size:12px;color:#777777;border-top:1px solid {light};">
            Merci de magasiner chez {brand} ! &nbsp;·&nbsp; Thank you for shopping at {brand}!<br>
            <a href="mailto:{contact}" style="color:{primary};">{contact}</a>
            {("&nbsp;·&nbsp; " + phone) if phone else ""}
          </td>
        </tr>

      </table>
    </td></tr>
  </table>
</body>
</html>"""

    return plain, html
