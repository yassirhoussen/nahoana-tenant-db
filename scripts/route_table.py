#!/usr/bin/env python3
"""
The route table of every mounted BaseHandler resource: every method of every URL, aliases included, as the markdown
that belongs in API_CONTRACT.md ("Route table" under each resource). A BFF may depend on an alias or on the POST twin
of a PUT, so the contract must list them all; tests/test_api_contract_routes.py fails when it doesn't.

    python3 scripts/route_table.py                 # all mounted resources
    python3 scripts/route_table.py discounts       # one (the URL prefix word, e.g. categories, discounts)

Offline: reads the routes the handlers declare, touches no AWS.
"""
import os
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)
# Mounted resources that are not BaseHandlers (no model, no CRUD) but are declared with an NhBlueprint and still
# belong in the contract table.
SERVICE_BLUEPRINTS = ("delivery_management", "order_tracking", "pay_link_management", "preorder_management", "analytics")
HEADER = "| Method | URL | Min. role | Storefront key | Alias of | Deprecated |\n|---|---|---|---|---|---|"


def handlers():
    """[(url prefix like '/api/discounts', handler)] for every mounted BaseHandler and service blueprint, in the manifest's order."""
    from src.handlers.base_handler import BaseHandler
    from src.core.api.route_registry import RouteRegistry

    manifest = RouteRegistry.manifest()
    discovered = RouteRegistry.discover()
    return [(f"/api{prefix}", discovered[name]) for name, prefix in manifest.blueprints.items()
            if isinstance(discovered.get(name), BaseHandler) or name in SERVICE_BLUEPRINTS]


def rows(prefix, handler):
    """[(method, full url, role, ecom, alias_of, deprecation)]: canonical routes first, then aliases. `deprecation` is
    the manifest's `routes` entry ("since <date>, use <path>") or ''."""
    from src.core.api.route_registry import RouteRegistry

    entries = RouteRegistry.manifest().routes
    out = []
    for spec in handler.specs:
        alias = f"`{prefix}{spec.alias_of}`" if spec.alias_of else ""
        entry = (entries.get(f"{spec.method} {prefix}{spec.rule}") or {}).get("v1") or {}
        note = f"since {entry['deprecated_on']}" + (f", use `{entry['replaced_by']}`" if entry.get("replaced_by") else "") if entry else ""
        out.append((spec.method, f"{prefix}{spec.rule}", spec.role or "none (not for staff)", "yes" if spec.ecom else "no", alias, note))
    return sorted(out, key=lambda r: (r[4] != "", r[1], r[0]))


def markdown(prefix, handler):
    lines = [HEADER]
    for method, url, role, ecom, alias, note in rows(prefix, handler):
        lines.append(f"| {method} | `{url}` | {role} | {ecom} | {alias} | {note} |")
    return "\n".join(lines)


def main(argv=None):
    wanted = (argv if argv is not None else sys.argv[1:])
    for prefix, handler in handlers():
        if wanted and prefix.rsplit("/", 1)[-1] not in wanted:
            continue
        print(f"### Route table: {prefix}\n\n{markdown(prefix, handler)}\n")


if __name__ == "__main__":
    main()
