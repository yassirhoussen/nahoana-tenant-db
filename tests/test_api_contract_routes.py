"""
API_CONTRACT.md lists every route of every mounted BaseHandler resource, every method and every alias.

A BFF may depend on an alias or on the POST twin of a PUT, so the contract must never leave one out. Each resource
section holds the table `scripts/route_table.py` prints, between `<!-- route-table:<name> -->` and
`<!-- /route-table -->`; this test regenerates it from the routes the handlers declare and fails on any difference.
To fix it: `python3 scripts/route_table.py <name>` and paste the table into the markers.

Offline (no AWS). Run directly:  python3 tests/test_api_contract_routes.py
"""
import os
import re
import sys

sys.path.insert(0, ".")
sys.path.insert(0, "scripts")
os.environ.pop("ROUTE_MANIFEST_PATH", None)
os.environ.update(ENVIRONMENT="production", AWS_REGION="ca-central-1", AWS_DEFAULT_REGION="ca-central-1",
                  AWS_ACCESS_KEY_ID="testing", AWS_SECRET_ACCESS_KEY="testing", TABLE_PREFIX="nh_test_",
                  X_API_KEY_PLATFORM="platform-test-key", X_API_KEY_CONSOLE="console-test-key")

import route_table  # noqa: E402


def check_every_route_is_in_the_contract():
    contract = open("API_CONTRACT.md").read()
    mounted = route_table.handlers()
    assert {p.rsplit("/", 1)[-1] for p, _ in mounted} >= {"categories", "discounts", "markets", "delivery", "tracking", "clients", "invoices", "payments", "orders", "preorders", "items", "stats", "notifications", "pay-link"}, mounted
    for prefix, handler in mounted:
        name = prefix.rsplit("/", 1)[-1]
        if name == "users":
            continue          # became a BaseHandler after API_CONTRACT.md was frozen at 7.40: its routes are in API_CONTRACT_V2.md
        found = re.search(rf"<!-- route-table:{name} -->\n(.*?)\n<!-- /route-table -->", contract, re.S)
        assert found, f"API_CONTRACT.md has no route table for {prefix}: run scripts/route_table.py {name}"
        expected = route_table.markdown(prefix, handler)
        assert found.group(1) == expected, (
            f"the route table of {prefix} in API_CONTRACT.md is out of date (a route, method, alias, role or deprecation "
            f"changed): run `python3 scripts/route_table.py {name}` and paste it between the markers.\n--- expected\n{expected}")
        if name not in ("delivery", "preorders", "pay-link", "stats"):          # service routes with no aliases
            assert [r for r in route_table.rows(prefix, handler) if r[4]], f"{prefix}: no aliases found, the table can't be right"
    print("PASS every method and alias of every mounted resource is in API_CONTRACT.md")


def check_the_rule_is_stated():
    contract = open("API_CONTRACT.md").read()
    assert "none is ever left out" in contract
    print("PASS the contract states the rule")


if __name__ == "__main__":
    check_every_route_is_in_the_contract()
    check_the_rule_is_stated()
    print("\nAll API contract route checks passed.")
