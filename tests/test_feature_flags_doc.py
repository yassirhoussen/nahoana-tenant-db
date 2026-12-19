"""
docs/TENANT_FEATURE_FLAGS_REFERENCE.md names every feature flag (offline, no AWS):

    python3 tests/test_feature_flags_doc.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.models.tenant.tenant_settings import FeatureSettings  # noqa: E402
from src.business_logic.constants import FEATURES  # noqa: E402

DOC = open(os.path.join(ROOT, "docs", "TENANT_FEATURE_FLAGS_REFERENCE.md")).read()


def check_every_flag_is_documented():
    flags = set(FeatureSettings.RULES) | set(FEATURES)
    missing = sorted(f for f in flags if f"`{f}`" not in DOC)
    assert not missing, f"docs/TENANT_FEATURE_FLAGS_REFERENCE.md does not mention: {missing}"
    print(f"PASS every one of the {len(flags)} feature flags is in the reference")


def check_documented_dependencies_are_enforced():
    from src.models.tenant.tenant_settings import TenantSettings
    for flag, needs in (("shared_customization_groups", "customization"), ("payment_due_dates", "partial_payment")):
        assert f"`{needs}`" in DOC
        errors = TenantSettings.validate({"features": {flag: True, needs: False}}, require_complete=False)
        assert errors, f"{flag} without {needs} must be refused"
    print("PASS the dependency rules the reference lists are enforced")


def check_inventory_settings_are_documented():
    for name in ("draft_hold_days", "count_signoff_by_other", "block_on_insufficient_stock"):
        assert name in DOC, f"{name} is missing from the reference"
    print("PASS the inventory settings are in the reference")


if __name__ == "__main__":
    check_every_flag_is_documented()
    check_documented_dependencies_are_enforced()
    check_inventory_settings_are_documented()
    print("\nAll feature flag doc checks passed.")
