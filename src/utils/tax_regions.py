"""
Countries and regions, normalised so a tenant's tax table can be matched
against an order's delivery address (Phase 5, docs/multi-tenancy/PHASE_05_LOCALIZATION.md).

An address says "NB", "New Brunswick" or "nb"; a country says "CA", "Canada"
or "Canada ". `country_code()` and `region_code()` turn those into one
comparable form: an ISO 3166-1 alpha-2 country code, and a short region code
(the two-letter Canadian province code, or whatever the tenant typed, upper-cased).
"""

_COUNTRIES = {
    "CANADA": "CA", "CA": "CA", "CAN": "CA",
    "UNITED STATES": "US", "UNITED STATES OF AMERICA": "US", "USA": "US", "US": "US", "U.S.": "US", "U.S.A.": "US",
    "FRANCE": "FR", "FR": "FR",
    "UNITED KINGDOM": "GB", "UK": "GB", "GB": "GB", "GREAT BRITAIN": "GB",
    "MEXICO": "MX", "MX": "MX",
}

_CANADIAN_PROVINCES = {
    "ALBERTA": "AB", "BRITISH COLUMBIA": "BC", "MANITOBA": "MB", "NEW BRUNSWICK": "NB",
    "NEWFOUNDLAND AND LABRADOR": "NL", "NEWFOUNDLAND": "NL", "NOVA SCOTIA": "NS",
    "NORTHWEST TERRITORIES": "NT", "NUNAVUT": "NU", "ONTARIO": "ON", "PRINCE EDWARD ISLAND": "PE",
    "QUEBEC": "QC", "QUÉBEC": "QC", "SASKATCHEWAN": "SK", "YUKON": "YT",
}
_CANADIAN_CODES = set(_CANADIAN_PROVINCES.values())


def country_code(value):
    """ISO alpha-2 code for a country name or code; None when empty. An unknown name is upper-cased as is."""
    text = str(value or "").strip().upper()
    if not text:
        return None
    return _COUNTRIES.get(text, text)


def region_code(value):
    """Short code for a province/state name or code, upper-cased; None when empty."""
    text = str(value or "").strip().upper().rstrip(".")
    if not text:
        return None
    return _CANADIAN_PROVINCES.get(text, text)


def is_canadian_province(code):
    return code in _CANADIAN_CODES
