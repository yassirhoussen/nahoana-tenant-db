#!/usr/bin/env python3
"""
Regenerate the Postman collections in postman/ (docs/HOWTO/HOWTO_POSTMAN.md).

    python3 scripts/build_postman.py            # every collection
    python3 scripts/build_postman.py discounts  # one

The collections are generated, so change the request lists in scripts/postman/<resource>.py and run this again
instead of editing the JSON. (The categories collection predates the generator and is still hand-maintained.)
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts.postman import (audit, auth, clients, customization_groups, delivery, discounts, inventory, invoices, items, markets, notifications, operations, orders, pay_link,  # noqa: E402
                             payments, platform, preorders, stats, tenants, tracking, users)

COLLECTIONS = {"discounts": discounts, "markets": markets, "delivery": delivery, "tracking": tracking,
               "clients": clients, "invoices": invoices, "payments": payments, "orders": orders, "preorders": preorders,
               "items": items, "stats": stats, "notifications": notifications, "pay-link": pay_link, "platform": platform, "auth": auth,
               "customization-groups": customization_groups, "users": users, "audit": audit, "tenants": tenants, "inventory": inventory, "operations": operations}
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "postman")


def main(argv):
    wanted = argv or list(COLLECTIONS)
    for name in wanted:
        if name not in COLLECTIONS:
            sys.exit(f"unknown collection {name!r}; choose from {', '.join(COLLECTIONS)}")
        path = os.path.join(OUT, f"nahoana-tenant-db.{name}.collection.json")
        with open(path, "w") as f:
            json.dump(COLLECTIONS[name].build(), f, indent=2, ensure_ascii=False)
            f.write("\n")
        print("wrote", os.path.relpath(path))


if __name__ == "__main__":
    main(sys.argv[1:])
