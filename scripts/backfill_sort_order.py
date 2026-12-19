#!/usr/bin/env python3
"""One-off backfill for the Category/Item/ItemOption `sort_order` field
(docs/CATEGORY_ITEM_SORT_ORDER_REQUEST.md).

Existing rows have `sort_order = None`. This assigns 0..N-1 to every row
that doesn't already have one, ranked by today's apparent order (name-alpha
for categories; name-alpha per category_id for items; name-alpha per
item_id for an item's own options) — so the first deploy of this change
causes zero visible reordering. Rows that already have an explicit
sort_order are left untouched, so this is safe to re-run.

Usage (run from repo root, with the same env vars the app itself uses —
DYNAMODB_HOST/host for local, or AWS creds/region for prod):
    python3 scripts/backfill_sort_order.py --tenant <tenant_id> [--dry-run]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

if os.getenv("ENVIRONMENT", "development") == "development":
    from dotenv import load_dotenv
    load_dotenv()

from src.dao.catalog.category_dao import CategoryDAO
from src.dao.catalog.item_dao import ItemDAO
from scripts.lib.tenant_cli import script_tenant_scope


def backfill_categories(dry_run):
    categories = CategoryDAO.scan()
    todo = [c for c in categories if getattr(c, "sort_order", None) is None]
    todo.sort(key=lambda c: (c.name or "").lower())
    for idx, category in enumerate(todo):
        print(f"Category {category.category_id!r} ({category.name!r}) -> sort_order={idx}")
        if not dry_run:
            category.sort_order = idx
            CategoryDAO.save(category)
    print(f"Backfilled {len(todo)} of {len(categories)} categories.")


def backfill_items(dry_run):
    items = ItemDAO.scan()
    by_category = {}
    for item in items:
        by_category.setdefault(item.category_id, []).append(item)

    total_todo = 0
    for category_id, category_items in by_category.items():
        todo = [i for i in category_items if getattr(i, "sort_order", None) is None]
        todo.sort(key=lambda i: (i.name or "").lower())
        total_todo += len(todo)
        for idx, item in enumerate(todo):
            print(f"Item {item.item_id!r} ({item.name!r}, category={category_id!r}) -> sort_order={idx}")
            if not dry_run:
                item.sort_order = idx
                ItemDAO.save(item)
    print(f"Backfilled {total_todo} of {len(items)} items.")


def backfill_item_options(dry_run):
    items = ItemDAO.scan()
    total_todo = 0
    total_options = 0
    for item in items:
        options = item.options or []
        total_options += len(options)
        todo = [o for o in options if getattr(o, "sort_order", None) is None]
        if not todo:
            continue
        todo.sort(key=lambda o: (o.name or "").lower())
        existing_vals = [
            o.sort_order for o in options if getattr(o, "sort_order", None) is not None
        ]
        next_order = (max(existing_vals) + 1) if existing_vals else 0
        for option in todo:
            print(f"Option {option.option_id!r} ({option.name!r}, item={item.item_id!r}) -> sort_order={next_order}")
            option.sort_order = next_order
            next_order += 1
        total_todo += len(todo)
        if not dry_run:
            ItemDAO.save(item)
    print(f"Backfilled {total_todo} of {total_options} item options.")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Backfill sort_order for one tenant.")
    parser.add_argument("--tenant", required=True, help="tenant_id whose tables to backfill")
    parser.add_argument("--dry-run", action="store_true")
    cli = parser.parse_args()
    if cli.dry_run:
        print("Dry run — no writes will be made.\n")
    with script_tenant_scope(cli.tenant):
        backfill_categories(cli.dry_run)
        backfill_items(cli.dry_run)
        backfill_item_options(cli.dry_run)
