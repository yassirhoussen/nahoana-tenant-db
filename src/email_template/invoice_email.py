"""
Staff-sent invoice mail (docs/INVOICE_EMAIL_ROUTES_REQUEST.md): the invoice itself (a receipt once it is paid) and the
balance reminder. Wording follows the tenant's languages through `Language`; branding comes from `get_branding()`.

    plain, html = generate_invoice_email({"invoice": ..., "order": ..., "client": ..., "payments": [...], "pay_url": ""})
    plain, html = generate_balance_reminder_email({..., "amount": "50.00", "balance_after": "0.00", "due_context": "final", "pay_url": "..."})
"""
from src.config.tenant_settings import get_branding
from src.email_template.language import Language
from src.utils.html_text import escape_html as h
from src.utils.money import format_money


def _shared(data):
    b = data.get("branding") or get_branding()
    invoice, order, client = data.get("invoice") or {}, data.get("order") or {}, data.get("client") or {}
    currency = invoice.get("currency")
    return {
        "b": b, "lang": Language.current(), "invoice": invoice, "order": order,
        "money": lambda v: "" if v in (None, "") else (format_money(v, currency) if currency else format_money(v)),
        "first": (client.get("first_name") or "").strip(),
        "client_name": f"{client.get('first_name') or ''} {client.get('last_name') or ''}".strip(),
    }


def _lines(ctx):
    """(plain, html rows) for the invoice's line items, customization choices underneath."""
    money, light = ctx["money"], ctx["b"]["light_color"]
    text, rows = [], []
    for item in ctx["invoice"].get("items") or []:
        label = item.get("name", "Item") + (f" ({item['option_name']})" if item.get("option_name") else "")
        qty, sub = item.get("quantity", ""), item.get("discounted_subtotal", item.get("subtotal", ""))
        extra_text, extra_html = "", ""
        for cg in item.get("customizations") or []:
            if cg.get("summary"):
                extra_text += f"\n      {cg.get('group_name', '')}: {cg['summary']}"
                extra_html += f'<div style="font-size:11px;color:#888;margin-top:2px;">{h(cg.get("group_name", ""))}: {h(cg["summary"])}</div>'
        text.append(f"  {label}  x{qty}  =  {money(sub)}{extra_text}")
        rows.append(f'<tr><td style="padding:8px 10px;border-bottom:1px solid {light};">{h(label)}{extra_html}</td>'
                    f'<td style="padding:8px 10px;border-bottom:1px solid {light};text-align:center;">{h(qty)}</td>'
                    f'<td style="padding:8px 10px;border-bottom:1px solid {light};text-align:right;font-weight:600;">{h(money(sub))}</td></tr>')
    return "\n".join(text) or "  -", "".join(rows)


def _totals(ctx):
    """(label, amount) pairs: subtotal, discount, taxes, charge, tip, total."""
    inv, lang, money = ctx["invoice"], ctx["lang"], ctx["money"]

    def positive(key):
        try:
            return float(str(inv.get(key) or 0)) > 0
        except ValueError:
            return False

    rows = [(lang.t("Sous-total", "Subtotal"), inv.get("discounted_subtotal", inv.get("pre_discount_total", "0.00")))]
    if positive("discount_total"):
        rows.append((lang.t("Rabais", "Discount"), "-" + money(inv.get("discount_total")).lstrip("-")))
    rows.append((lang.t("Taxes", "Tax"), inv.get("tax", "0.00")))
    if positive("charge_amount") and inv.get("charge_type"):
        rows.append((inv["charge_type"], inv.get("charge_amount")))
    if positive("tip_amount"):
        rows.append((lang.t("Pourboire", "Tip"), inv.get("tip_amount")))
    rows.append((lang.t("Total", "Total"), inv.get("total", "0.00")))
    return [(label, v if isinstance(v, str) and not v.replace(".", "").replace("-", "").isdigit() else money(v)) for label, v in rows]


def _button(ctx, url, label):
    if not url:
        return "", ""
    return (f"\n{label}: {url}\n",
            f'<p style="text-align:center;margin:24px 0;"><a href="{h(url)}" style="background:{ctx["b"]["primary_color"]};color:#fff;'
            f'text-decoration:none;padding:12px 28px;border-radius:6px;font-weight:600;display:inline-block;">{h(label)}</a></p>')


def _wrap(ctx, title, intro_text, intro_html, body_text, body_html):
    b, lang = ctx["b"], ctx["lang"]
    contact = "  |  ".join(x for x in (b["contact_email"], b["phone"]) if x)
    logo = f'<img src="{h(b["logo_url"])}" alt="{h(b["name"])}" style="max-height:60px;margin-bottom:8px;">' if b.get("logo_url") else ""
    plain = f"{intro_text}\n\n{body_text}\n\n{lang.t('Des questions ? Écrivez-nous', 'Questions? Contact us')}: {contact}\n{b['name']}"
    html = f"""<!DOCTYPE html><html lang="{lang.html_lang}"><body style="margin:0;background:{b['background_color']};font-family:Arial,sans-serif;color:#333;">
<div style="max-width:600px;margin:0 auto;background:#fff;">
<div style="background:{b['primary_color']};padding:20px;text-align:center;color:#fff;">{logo}<h1 style="margin:0;font-size:20px;">{h(title)}</h1></div>
<div style="padding:24px;">{intro_html}{body_html}
<p style="font-size:13px;color:#777;">{h(lang.t('Des questions ? Écrivez-nous', 'Questions? Contact us'))}: {h(contact)}</p></div>
<div style="padding:16px;text-align:center;font-size:12px;color:#999;background:{b['light_color']};">{h(b['name'])}<br>{h(b['footer_address'] or '')}</div>
</div></body></html>"""
    return plain, html


def generate_invoice_email(data: dict) -> tuple[str, str]:
    """The invoice mail; receipt wording with a payments table when the invoice is Paid."""
    ctx = _shared(data)
    lang, money, inv, light = ctx["lang"], ctx["money"], ctx["invoice"], ctx["b"]["light_color"]
    receipt = inv.get("status") == "Paid"
    number = inv.get("invoice_number", "")
    title = lang.t(f"Reçu {number}", f"Receipt {number}") if receipt else lang.t(f"Facture {number}", f"Invoice {number}")
    hello = lang.t(f"Bonjour {ctx['first']},", f"Hello {ctx['first']},") if ctx["first"] else lang.t("Bonjour,", "Hello,")
    if receipt:
        note = lang.block("Merci ! Voici le reçu de votre commande, entièrement payée.", "Thank you! Here is the receipt for your order, paid in full.")
        note_html = lang.block("Merci ! Voici le reçu de votre commande, entièrement payée.", "Thank you! Here is the receipt for your order, paid in full.", html=True)
    else:
        note = lang.block("Voici votre facture.", "Here is your invoice.")
        note_html = lang.block("Voici votre facture.", "Here is your invoice.", html=True)
    items_text, items_rows = _lines(ctx)
    totals = _totals(ctx)
    totals_text = "\n".join(f"  {label:<22}: {value}" for label, value in totals)
    totals_html = "".join(f'<tr><td style="padding:4px 10px;text-align:right;">{h(label)}</td><td style="padding:4px 10px;text-align:right;width:110px;">{h(value)}</td></tr>' for label, value in totals)

    pay_text, pay_html, pay_block_text = "", "", ""
    payments = data.get("payments") or []
    if receipt and payments:
        pay_text = "\n" + lang.t("Paiements", "Payments") + "\n" + "\n".join(f"  {str(p.get('payment_datetime') or '')[:10]}  {money(p.get('total'))}" for p in payments)
        pay_html = (f'<h3 style="font-size:14px;">{h(lang.t("Paiements", "Payments"))}</h3><table style="width:100%;border-collapse:collapse;">'
                    + "".join(f'<tr><td style="padding:6px 10px;border-bottom:1px solid {light};">{h(str(p.get("payment_datetime") or "")[:10])}</td>'
                              f'<td style="padding:6px 10px;border-bottom:1px solid {light};text-align:right;">{h(money(p.get("total")))}</td></tr>' for p in payments)
                    + "</table>")
    else:
        pay_block_text, pay_html_button = _button(ctx, data.get("pay_url"), lang.t("Payer maintenant", "Pay now"))
        pay_html = pay_html_button

    body_text = (f"{title}\n{lang.t('Commande', 'Order')} #{ctx['order'].get('order_number', '')}\n\n{items_text}\n\n{totals_text}{pay_text}{pay_block_text}")
    body_html = (f'<table style="width:100%;border-collapse:collapse;"><tr style="background:{light};"><th style="padding:8px 10px;text-align:left;">{h(lang.t("Article", "Item"))}</th>'
                 f'<th>{h(lang.t("Qté", "Qty"))}</th><th style="text-align:right;padding:8px 10px;">{h(lang.t("Montant", "Amount"))}</th></tr>{items_rows}</table>'
                 f'<table style="width:100%;margin-top:12px;">{totals_html}</table>{pay_html}')
    return _wrap(ctx, title, f"{hello}\n\n{note}", f"<p>{h(hello)}</p><p>{note_html}</p>", body_text, body_html)


def generate_balance_reminder_email(data: dict) -> tuple[str, str]:
    """The balance reminder: the amount due now, the balance after it, a pay link."""
    ctx = _shared(data)
    lang, money, inv = ctx["lang"], ctx["money"], ctx["invoice"]
    final = data.get("due_context") == "final"
    number = inv.get("invoice_number", "")
    title = lang.t("Rappel de paiement", "Payment reminder")
    hello = lang.t(f"Bonjour {ctx['first']},", f"Hello {ctx['first']},") if ctx["first"] else lang.t("Bonjour,", "Hello,")
    fr, en = (("Ce paiement complète votre commande.", "This payment completes your order.") if final
              else ("Voici le prochain versement de votre commande.", "Here is the next instalment for your order."))
    due_label, after_label = lang.t("Montant à payer", "Amount due now"), lang.t("Solde après ce paiement", "Balance after this payment")
    body_text = (f"{lang.t('Facture', 'Invoice')} {number}  -  {lang.t('Commande', 'Order')} #{ctx['order'].get('order_number', '')}\n\n"
                 f"  {due_label}: {money(data.get('amount'))}\n  {after_label}: {money(data.get('balance_after'))}")
    link_text, link_html = _button(ctx, data.get("pay_url"), lang.t("Payer maintenant", "Pay now"))
    body_html = (f'<table style="width:100%;margin:16px 0;font-size:15px;"><tr><td>{h(due_label)}</td><td style="text-align:right;font-weight:700;">{h(money(data.get("amount")))}</td></tr>'
                 f'<tr><td>{h(after_label)}</td><td style="text-align:right;">{h(money(data.get("balance_after")))}</td></tr></table>{link_html}')
    return _wrap(ctx, title, f"{hello}\n\n{lang.block(fr, en)}", f"<p>{h(hello)}</p><p>{lang.block(fr, en, html=True)}</p>", body_text + link_text, body_html)
