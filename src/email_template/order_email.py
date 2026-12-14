"""
The customer's order email: one layout for the confirmation and the update (they differ only in
wording, see KINDS). Languages follow the tenant's locales (src/email_template/language.py), amounts
follow its currency (src/utils/money.py), and the tax rows list each tax the order was charged
(`summary["taxes"]`), e.g. GST and QST on separate lines.

generate_order_confirmation_email / generate_order_update_email (the two modules next to this one)
call build_order_email(kind, data); see them for the `data` contract.
"""
from src.config.tenant_settings import get_branding
from src.email_template.language import Language
from src.utils.html_text import escape_html as h
from src.utils.money import format_money

# kind -> wording as (fr, en) pairs
KINDS = {
    "confirmation": {
        "title": ("Merci pour votre commande {brand} !", "Thank you for your {brand} order!"),
        "intro": ("Nous avons bien reçu votre commande. Voici le récapitulatif.", "We have received your order. Here is your summary."),
        "html_intro": ("Nous avons bien reçu votre commande et elle est en cours de préparation.",
                       "We have received your order and it is being prepared."),
        "heading": ("Confirmation de commande", "Order Confirmation"),
    },
    "update": {
        "title": ("Votre commande {brand} a été mise à jour", "Your {brand} order has been updated"),
        "intro": ("Votre commande a été modifiée. Voici le récapitulatif à jour.", "Your order has been changed. Here is the updated summary."),
        "html_intro": ("Votre commande a été modifiée. Voici le récapitulatif à jour.",
                       "Your order has been changed. Here is the updated summary."),
        "heading": ("Mise à jour de commande", "Order Update"),
    },
}


def build_order_email(kind: str, data: dict) -> tuple[str, str]:
    words = KINDS[kind]
    lang = Language.current()
    t = lang.t
    b = data.get("branding") or get_branding()
    brand, contact, phone = b["name"], b["contact_email"], b["phone"]
    primary, light, page_bg = b["primary_color"], b["light_color"], b["background_color"]
    contact_line = "  |  ".join(x for x in (contact, phone) if x)
    order = data.get("order", {})
    client = data.get("client", {})
    summary = data.get("summary", {})
    order_url = data.get("order_url", "")
    currency = summary.get("currency")

    def money(amount):
        return format_money(amount, currency) if currency else format_money(amount)

    client_name = f"{client.get('first_name', '')} {client.get('last_name', '')}".strip() or t("Client", "Customer")
    order_number = order.get("order_number", order.get("order_id", ""))
    delivery_method = order.get("delivery_method", "")
    delivery_date = order.get("delivery_date", "")
    delivery_note = order.get("delivery_note") or ""

    delivery_addr = order.get("delivery_address") or {}
    address_line = ", ".join(filter(None, [
        delivery_addr.get("civic_number"), delivery_addr.get("street_name"), delivery_addr.get("town"),
        delivery_addr.get("province"), delivery_addr.get("postal_code"),
    ])) if delivery_addr else ""

    items = summary.get("items", order.get("orderItems", []))
    total_after_charge = summary.get("total_after_charge", summary.get("total", ""))
    taxes = [t_ for t_ in (summary.get("taxes") or []) if str(t_.get("amount") or "0") not in ("0", "0.00")]
    tax = summary.get("tax", "")
    discount_total = summary.get("discount_total", "0.00")
    tip_amount = summary.get("tip_amount", "0.00")

    is_delivery = str(delivery_method).upper() == "DELIVERY"
    method = t("Livraison", "Delivery") if is_delivery else t("Cueillette", "Pickup")

    # Tax rows: one per tax when the order was charged several, else a single "Taxes / Tax" row.
    tax_rows = [(f'{x["name"]} ({_percent(x["rate"])})', x["amount"]) for x in taxes] if len(taxes) > 1 \
        else [(t("Taxes", "Tax"), tax)]

    # ── Line items ─────────────────────────────────────────────────────────────
    items_text_lines, items_html_rows = [], []
    for item in items:
        if item.get("item_id") in ("delivery", "tip"):
            continue
        name = item.get("name", t("Article", "Item"))
        option = item.get("option_name") or ""
        qty = item.get("quantity", "")
        subtotal = item.get("discounted_subtotal", item.get("subtotal", ""))
        label = f"{name}{f' ({option})' if option else ''}"
        custom_text, custom_html = "", ""
        for cg in item.get("customizations") or []:
            group_name, parts = cg.get("group_name", ""), cg.get("summary", "")
            if parts:
                custom_text += f"\n      {group_name}: {parts}"
                custom_html += f'<div style="font-size:11px;color:#888;margin-top:2px;padding-left:4px;">{h(group_name)}: {h(parts)}</div>'
        items_text_lines.append(f"  • {label}  ×{qty}  =  {money(subtotal)}{custom_text}")
        items_html_rows.append(f"""
          <tr>
            <td style="padding:7px 8px;border-bottom:1px solid {light};">{h(label)}{custom_html}</td>
            <td style="padding:7px 8px;border-bottom:1px solid {light};text-align:center;">{h(qty)}</td>
            <td style="padding:7px 8px;border-bottom:1px solid {light};text-align:right;">{h(money(subtotal))}</td>
          </tr>""")

    items_text = "\n".join(items_text_lines) or f"  ({t('aucun article', 'no items')})"
    items_html = "".join(items_html_rows) or '<tr><td colspan="3" style="padding:8px;color:#aaa;">—</td></tr>'

    has_discount = float(str(discount_total or 0)) > 0
    has_tip = float(str(tip_amount or 0)) > 0
    rows_text = []
    if has_discount:
        rows_text.append(f"  {t('Rabais', 'Discount'):<25}: -{money(discount_total)}")
    rows_text += [f"  {label:<25}: {money(amount)}" for label, amount in tax_rows]
    if has_tip:
        rows_text.append(f"  {t('Pourboire', 'Tip'):<25}: {money(tip_amount)}")
    rows_html = []
    if has_discount:
        rows_html.append(f'<tr><td style="padding:3px 0;color:#666;">{h(t("Rabais", "Discount"))}</td>'
                         f'<td style="text-align:right;color:#c0392b;">− {h(money(discount_total))}</td></tr>')
    rows_html += [f'<tr><td style="padding:3px 0;color:#888;">{h(label)}</td><td style="text-align:right;">{h(money(amount))}</td></tr>'
                  for label, amount in tax_rows]
    if has_tip:
        rows_html.append(f'<tr><td style="padding:3px 0;color:#666;">{h(t("Pourboire", "Tip"))}</td>'
                         f'<td style="text-align:right;">{h(money(tip_amount))}</td></tr>')

    delivery_html = ""
    if is_delivery and address_line:
        delivery_html = f'<tr><td style="color:#666;padding:3px 0;">{h(t("Adresse", "Address"))}</td><td>{h(address_line)}</td></tr>'
    if delivery_note:
        delivery_html += f'<tr><td style="color:#666;padding:3px 0;">Note</td><td style="font-style:italic;">{h(delivery_note)}</td></tr>'

    title = t(words["title"][0], words["title"][1]).replace("{brand}", brand)
    heading_plain = t(*words["heading"])
    thanks = lang.block(f"Merci de magasiner chez {brand} !", f"Thank you for shopping at {brand}!")
    view_label = t("Voir votre commande", "View your order")
    meta_rule = "━" * 36
    address_text = f"\n  {t('Adresse', 'Address'):<18}: {address_line}" if is_delivery and address_line else ""
    note_text = f"\n  {'Note':<18}: {delivery_note}" if delivery_note else ""
    notice_title = lang.block("AVIS : Ceci n'est pas une facture.", "NOTE: This is not an invoice. A receipt will be sent upon payment.")
    view_text = f"\n{view_label}:\n{order_url}\n" if order_url else ""
    rows_block = "\n".join(rows_text)

    plain = f"""
{title}
{"=" * 84}

{t("Bonjour", "Hello")} {client_name},

{lang.block(*words["intro"])}

{meta_rule}
{t("COMMANDE", "ORDER")}  #{order_number}
{meta_rule}
  {"Mode":<18}: {method}
  {"Date":<18}: {delivery_date or '—'}{address_text}{note_text}

{t("Articles", "Items")}:
{items_text}
{rows_block}
  {"─" * 34}
  {"TOTAL":<25}: {money(total_after_charge)}
{view_text}
{meta_rule}
{notice_title}
{meta_rule}
{thanks}

{contact_line}
""".strip()

    # ══ HTML: everything below is escaped (the plain text above stays raw) ══
    header_brand = (
        f'<img src="{h(b["logo_url"])}" alt="{h(brand)}" style="max-height:56px;max-width:240px;">'
        if b["logo_url"] else h(brand)
    )
    primary, light, page_bg = h(primary), h(light), h(page_bg)
    brand_h, contact_h, phone_h = h(brand), h(contact), h(phone)
    client_name_h, order_number_h, delivery_date_h = h(client_name), h(order_number), h(delivery_date)
    order_url_h = h(order_url)
    heading_html = t(*words["heading"], sep=" &nbsp;·&nbsp; ")
    thanks_html = t(f"Merci de magasiner chez {brand_h} !", f"Thank you for shopping at {brand_h}!", sep=" &nbsp;·&nbsp; ")
    notice_html = (
        f'⚠️&nbsp; <strong>{t("Ceci n&#39;est pas une facture.", "This is not an invoice.", sep="</strong> &nbsp;/&nbsp; <strong>")}</strong><br>\n'
        f'                  <span style="font-weight:normal;">'
        f'{t("Un reçu vous sera envoyé après réception du paiement.", "A receipt will be sent upon payment.", sep=" &nbsp;·&nbsp; ")}</span>'
    )
    cta_html = f'''<tr>
          <td style="padding:24px 32px;text-align:center;">
            <a href="{order_url_h}" style="display:inline-block;background:{primary};color:#fff;text-decoration:none;padding:12px 28px;border-radius:6px;font-size:14px;font-weight:bold;">
              {t("Voir ma commande", "View my order", sep=" &nbsp;/&nbsp; ")}
            </a>
          </td>
        </tr>''' if order_url else ""
    section = (f'style="margin:0 0 12px;font-size:14px;color:{primary};border-bottom:2px solid {light};'
               'padding-bottom:6px;text-transform:uppercase;letter-spacing:0.5px;"')
    th = f'padding:8px;border-bottom:2px solid {light};'

    html = f"""<!DOCTYPE html>
<html lang="{lang.html_lang}">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>{h(words["heading"][0] if lang.codes[0] == "fr" else words["heading"][1])} #{order_number_h}</title>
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
              {heading_html}
            </p>
          </td>
        </tr>

        <!-- Greeting -->
        <tr>
          <td style="padding:28px 32px 0;">
            <p style="margin:0;font-size:16px;">{t("Bonjour", "Hello")} <strong>{client_name_h}</strong>,</p>
            <p style="margin:10px 0 0;font-size:14px;color:#666;line-height:1.6;">
              {lang.block(*words["html_intro"], html=True)}
            </p>
          </td>
        </tr>

        <!-- Order meta -->
        <tr>
          <td style="padding:20px 32px 0;">
            <h2 {section}>
              {t("Commande", "Order")} &nbsp;<span style="color:#888;font-weight:normal;">#{order_number_h}</span>
            </h2>
            <table width="100%" cellpadding="0" cellspacing="0" style="font-size:14px;">
              <tr><td style="width:160px;color:#888;padding:4px 0;">Mode</td><td><strong>{method}</strong></td></tr>
              <tr><td style="color:#888;padding:4px 0;">Date</td><td><strong>{delivery_date_h or '—'}</strong></td></tr>
              {delivery_html}
            </table>
          </td>
        </tr>

        <!-- Items -->
        <tr>
          <td style="padding:20px 32px 0;">
            <h2 {section}>
              {t("Articles", "Items")}
            </h2>
            <table width="100%" cellpadding="0" cellspacing="0" style="font-size:13px;border-collapse:collapse;">
              <thead>
                <tr style="background:{light};">
                  <th style="{th}text-align:left;">{t("Article", "Item")}</th>
                  <th style="{th}text-align:center;">{t("Qté", "Qty")}</th>
                  <th style="{th}text-align:right;">{t("Sous-total", "Subtotal")}</th>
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
              {"".join(rows_html)}
              <tr style="border-top:2px solid {primary};">
                <td style="padding:8px 0 4px;font-weight:bold;font-size:16px;">TOTAL</td>
                <td style="text-align:right;font-weight:bold;font-size:16px;color:{primary};">{h(money(total_after_charge))}</td>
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
                  {notice_html}
                </td>
              </tr>
            </table>
          </td>
        </tr>

        <!-- CTA -->
        {cta_html}

        <!-- Footer -->
        <tr>
          <td style="background:{light};padding:16px 32px;text-align:center;font-size:12px;color:#777777;border-top:1px solid {light};">
            {thanks_html}<br>
            <a href="mailto:{contact_h}" style="color:{primary};">{contact_h}</a>
            {("&nbsp;·&nbsp; " + phone_h) if phone else ""}
          </td>
        </tr>

      </table>
    </td></tr>
  </table>
</body>
</html>"""

    return plain, html


def _percent(rate):
    """0.09975 -> '9.975%', 0.05 -> '5%'."""
    from decimal import Decimal
    text = format((Decimal(str(rate)) * 100).normalize(), "f")
    return f"{text}%"
