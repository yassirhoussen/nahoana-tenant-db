"""
Every mounted API route has a request in a Postman collection (offline, no AWS):

    python3 tests/test_postman_route_coverage.py

Same discipline as the contract: a new or changed route must be added to `scripts/postman/<resource>.py` and the collection
regenerated (`scripts/build_postman.py <name>`). The check matches (method, path) of every `/api/...` rule the app mounts
against the requests in `postman/*.collection.json`, a `{{variable}}` or `<param>` standing for any one path segment.
`UNCOVERED` is the debt that existed when this test was written: it may only shrink (a route that is covered but still listed
fails, so the list is cleaned as the gaps are filled), and a NEW route is never added to it.
"""
import glob
import json
import os
import re
import sys

sys.path.insert(0, ".")
os.environ.pop("ROUTE_MANIFEST_PATH", None)
os.environ.setdefault("ENVIRONMENT", "development")

UNCOVERED = {   # (METHOD, rule): see the module docstring
    ("DELETE", "/api/health"),
    ("DELETE", "/api/items/<item_id>/customization-groups/<group_id>"),
    ("DELETE", "/api/items/<item_id>/customization-groups/<group_id>/choices/<choice_id>"),
    ("GET", "/api/customization-groups/status/<value>"),
    ("GET", "/api/items/list/<item_id>/associate/available"),
    ("GET", "/api/items/list/available"),
    ("GET", "/api/notifications/email/<value>"),
    ("GET", "/api/notifications/status/<value>"),
    ("GET", "/api/orders/list/items/<item_id>"),
    ("POST", "/api/customization-groups/update/<customization_group_id>"),
    ("POST", "/api/discounts/bulk-upsert"),
    ("POST", "/api/health"),
    ("POST", "/api/invoices/update/status/<invoice_id>"),
    ("POST", "/api/items/<item_id>/customization-groups/<group_id>"),
    ("POST", "/api/items/<item_id>/customization-groups/<group_id>/choices"),
    ("POST", "/api/items/<item_id>/customization-groups/<group_id>/choices/<choice_id>"),
    ("POST", "/api/items/<item_id>/customization-groups/<group_id>/choices/bulk-update"),
    ("POST", "/api/items/bulk-create"),
    ("POST", "/api/items/bulk-update"),
    ("POST", "/api/items/create-item-image"),
    ("POST", "/api/items/create-item-option"),
    ("POST", "/api/items/create-item-size"),
    ("POST", "/api/items/update/<item_id>/<status>"),
    ("POST", "/api/notifications/inquiries/<inquiry_id>/status"),
    ("POST", "/api/notifications/order-confirmation"),
    ("POST", "/api/orders/<order_id>/override-address"),
    ("POST", "/api/orders/<order_id>/override-items"),
    ("POST", "/api/orders/<order_id>/override-status"),
    ("POST", "/api/orders/<order_id>/partial-payment"),
    ("POST", "/api/orders/<order_id>/prep-status"),
    ("POST", "/api/orders/bulk-status"),
    ("POST", "/api/orders/status/<order_id>"),
    ("POST", "/api/orders/update/<order_id>"),
    ("POST", "/api/orders/update/<order_id>/address"),
    ("POST", "/api/orders/update/<order_id>/items"),
    ("POST", "/api/orders/update/<order_id>/tip"),
    ("POST", "/api/platform/tenants/<tenant_id>/delete"),
    ("POST", "/api/platform/tenants/<tenant_id>/export"),
    ("POST", "/api/platform/tenants/<tenant_id>/keys"),
    ("POST", "/api/platform/tenants/<tenant_id>/keys/<key_id>/revoke"),
    ("POST", "/api/platform/tenants/<tenant_id>/offboard"),
    ("POST", "/api/users/bulk-create"),
    ("PUT", "/api/discounts/activate/<discount_id>"),
    ("PUT", "/api/discounts/deactivate/<discount_id>"),
    ("PUT", "/api/health"),
    ("PUT", "/api/items/<item_id>/customization-groups/<group_id>"),
    ("PUT", "/api/items/<item_id>/customization-groups/<group_id>/choices/<choice_id>"),
    ("PUT", "/api/items/<item_id>/customization-groups/<group_id>/choices/bulk-update"),
    ("PUT", "/api/items/bulk-update"),
    ("PUT", "/api/items/update/<item_id>/<status>"),
    ("PUT", "/api/orders/bulk-status"),
    ("PUT", "/api/orders/update/<order_id>/address"),
    ("PUT", "/api/users/bulk-update"),
}


def requests():
    out = set()

    def walk(items):
        for item in items:
            if "item" in item:
                yield from walk(item["item"])
            else:
                yield item

    for path in glob.glob("postman/*.collection.json"):
        for item in walk(json.load(open(path))["item"]):
            req = item.get("request") or {}
            raw = (req.get("url") or {}).get("raw", "") if isinstance(req.get("url"), dict) else str(req.get("url", ""))
            raw = raw.split("?", 1)[0].replace("{{base_url}}", "")
            out.add((req.get("method", "GET").upper(), tuple(s for s in raw.split("/") if s)))
    return out


def matches(rule_parts, request_parts):
    if len(rule_parts) != len(request_parts):
        return False
    for rule, req in zip(rule_parts, request_parts):
        if rule.startswith("<") or req.startswith("{{"):
            continue
        if rule != req:
            return False
    return True


def mounted():
    from quart_app import app
    out = set()
    for rule in app.url_map.iter_rules():
        if not rule.rule.startswith("/api/") or rule.rule.startswith("/api/v"):
            continue                                         # /api/v1/... repeats /api/... under the version prefix
        for method in rule.methods - {"HEAD", "OPTIONS"}:
            out.add((method, rule.rule))
    return out


def check_every_route_has_a_postman_request():
    sent = requests()
    missing = sorted((m, r) for m, r in mounted()
                     if not any(m == sm and matches([s for s in r.split("/") if s], sp) for sm, sp in sent))
    new = [x for x in missing if x not in UNCOVERED]
    assert not new, ("routes with no Postman request (add them to scripts/postman/<resource>.py, regenerate that collection "
                     "with scripts/build_postman.py <name>, and run tests/test_postman_collections.py <name>):\n  "
                     + "\n  ".join(f"{m} {r}" for m, r in new))
    stale = sorted(x for x in UNCOVERED if x not in missing)
    assert not stale, "now covered, remove from UNCOVERED:\n  " + "\n  ".join(f"{m} {r}" for m, r in stale)
    print(f"PASS every mounted route has a Postman request ({len(mounted())} routes, {len(UNCOVERED)} known gaps)")


if __name__ == "__main__":
    check_every_route_has_a_postman_request()
