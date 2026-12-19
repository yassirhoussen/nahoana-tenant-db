from src.config.tenant_settings import get_branding
from src.email_template.language import Language
from src.utils.html_text import escape_html as h


def generate_waitlist_restock_email(data: dict) -> tuple[str, str]:
    """
    Sent once to a customer who joined an item's waitlist, when it is back.

    Args:
        data (dict): Keys: name (customer's name, may be empty), item_name, option_name (may be empty), shop_url (may be empty).
    Returns:
        tuple[str, str]: (plain_text_body, html_body)
    """
    b = data.get("branding") or get_branding()
    brand, contact, phone = b["name"], b["contact_email"], b["phone"]
    primary = b["primary_color"]
    name = (data.get("name") or "").strip()
    what = data["item_name"] + (f" ({data['option_name']})" if data.get("option_name") else "")
    shop_url = data.get("shop_url") or ""
    lang = Language.current()
    words = {
        "fr": {"title": "Il est de retour !", "hi": "Bonjour {name}," if name else "Bonjour,",
               "body": "Bonne nouvelle : « {what} » est de nouveau disponible chez {store}. Les quantités sont limitées, ne tardez pas.",
               "cta": "Voir la boutique", "once": "Vous recevez ce courriel une seule fois, parce que vous nous avez demandé de vous prévenir."},
        "en": {"title": "It's back!", "hi": "Hi {name}," if name else "Hi,",
               "body": "Good news: \"{what}\" is available again at {store}. Quantities are limited, so don't wait too long.",
               "cta": "Visit the shop", "once": "You are getting this email once, because you asked us to let you know."},
    }
    plain_parts, html_parts = [], []
    for code in lang.codes:
        w = words[code]
        hi, body = w["hi"].format(name=name), w["body"].format(what=what, store=brand)
        plain_parts.append(f"{hi}\n\n{body}" + (f"\n{shop_url}" if shop_url else "") + f"\n\n{w['once']}")
        link = f'<p><a href="{h(shop_url)}" style="color:{h(primary)}">{w["cta"]}</a></p>' if shop_url else ""
        html_parts.append(f'  <h2 style="color:{h(primary)}">{w["title"]}</h2>\n  <p>{h(hi)}</p>\n  <p>{h(body)}</p>\n  {link}\n'
                          f'  <p style="color:#666;font-size:12px">{w["once"]}</p>\n')
    footer = "  |  ".join(x for x in (contact, phone) if x)
    plain = "\n\n---\n\n".join(plain_parts) + f"\n\n— {brand}\n{footer}\n"
    html = ('<!DOCTYPE html>\n<html>\n<head><meta charset="UTF-8"></head>\n'
            '<body style="font-family:Arial,sans-serif;color:#333;max-width:600px;margin:0 auto;padding:20px">\n'
            + "".join(html_parts) + f'  <br>\n  <p style="color:#666">— {h(brand)}<br>{h(footer)}</p>\n</body>\n</html>')
    return plain, html
