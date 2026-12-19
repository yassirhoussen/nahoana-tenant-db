"""
Countries and regions, normalised so a tenant's tax table can be matched
against an order's delivery address (Phase 5, docs/multi-tenancy/PHASE_05_LOCALIZATION.md).

An address says "NB", "New Brunswick" or "nb"; a country says "CA", "Canada"
or "Canada ". `country_code()` and `region_code()` turn those into one
comparable form: an ISO 3166-1 alpha-2 country code, and a short region code
(the two-letter Canadian province code, or whatever the tenant typed, upper-cased).
"""
from src.core.base_logic import BaseLogic
from src.business_logic.constants import _COUNTRIES, _CANADIAN_PROVINCES, _CANADIAN_CODES


class TaxRegions(BaseLogic):
    """Countries and regions, normalised so a tenant's tax table can be matched against an order's delivery address (Phase 5, docs/multi-tenancy/PHASE_05_LOCALIZATION.md)."""

    @classmethod
    def country_code(cls, value):
        """ISO alpha-2 code for a country name or code; None when empty. An unknown name is upper-cased as is."""
        text = str(value or "").strip().upper()
        if not text:
            return None
        return _COUNTRIES.get(text, text)

    @classmethod
    def region_code(cls, value):
        """Short code for a province/state name or code, upper-cased; None when empty."""
        text = str(value or "").strip().upper().rstrip(".")
        if not text:
            return None
        return _CANADIAN_PROVINCES.get(text, text)

    @classmethod
    def is_canadian_province(cls, code):
        return code in _CANADIAN_CODES
