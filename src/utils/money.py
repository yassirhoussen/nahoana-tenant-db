"""
Amounts as text in the current tenant's currency (Phase 5, owner answer 5.Q2).

    format_money(Decimal("250"))     # "$250.00"   (en: symbol first)
    format_money("250", "EUR", "fr-FR")  # "250,00 €"  (fr: comma, symbol last)

The currency is `settings.locale.currency` (ISO 4217, default CAD); the style follows the first
language of `settings.locale.locales`. Amounts are stored and sent in the API as plain decimals;
this is only for text a person reads (emails, messages).
"""
from decimal import Decimal, InvalidOperation

_SYMBOLS = {"CAD": "$", "USD": "$", "AUD": "$", "NZD": "$", "MXN": "$", "EUR": "€", "GBP": "£", "JPY": "¥", "CHF": "CHF"}


def currency_symbol(currency):
    return _SYMBOLS.get(currency, currency)


def format_money(amount, currency=None, locale=None):
    """`amount` as text. currency/locale default to the current tenant's settings."""
    if currency is None or locale is None:
        from src.config.tenant_settings import current_settings
        from src.exceptions import TenantContextError
        try:
            loc = current_settings().locale
            default_currency, default_locale = loc.currency, loc.locales[0]
        except TenantContextError:  # no tenant (a template rendered on its own)
            default_currency, default_locale = "CAD", "en-CA"
        currency = currency or default_currency
        locale = locale or default_locale
    symbol = currency_symbol(currency)
    try:
        value = Decimal(str(amount)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return f"{symbol}{amount}" if str(amount).strip() else ""  # blank or odd values are shown as they came
    if str(locale).lower().startswith("fr"):
        whole, _, cents = f"{abs(value):,.2f}".partition(".")
        text = f"{whole.replace(',', ' ')},{cents} {symbol}"
        return f"-{text}" if value < 0 else text
    text = f"{abs(value):,.2f}"
    return f"-{symbol}{text}" if value < 0 else f"{symbol}{text}"
