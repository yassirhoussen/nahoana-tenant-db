#!/usr/bin/env python3
"""Add one index, declared on a model, to a table that already exists (docs/FUTURE_RELEASES.md,
"Adding a GSI after several customers are onboarded").

`POST /api/platform/setup-db` only creates missing tables, so an index added to a model later is not on the live
shared table. This calls DynamoDB UpdateTable for that one index (one per call; the table stays available and the
index backfills in the background, then this waits for it to be ACTIVE). Idempotent: an index that exists is skipped.
Tables are shared by all tenants, so this runs once per environment, not per tenant.

Create the index BEFORE deploying code that queries it. (DeliveryDateIndex has a scan fallback, so the order
does not break it, but the list stays a scan until the index exists.)

Usage, from the repo root:
    python3 scripts/add_gsi.py --env-file .env.test --model Order --index DeliveryDateIndex [--dry-run]
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv

parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
parser.add_argument("--env-file", required=True, help="which environment to run against, e.g. .env.test")
parser.add_argument("--model", required=True, help="model class name, e.g. Order")
parser.add_argument("--index", required=True, help="IndexName declared on the model, e.g. DeliveryDateIndex")
parser.add_argument("--dry-run", action="store_true", help="report only, change nothing")
args = parser.parse_args()
if not os.path.isfile(args.env_file):
    parser.error(f"env file not found: {args.env_file}")
# Must happen before src.config is imported.
load_dotenv(args.env_file, override=True)

from src.business_logic.tenant.db_setup import DbSetup  # noqa: E402
from src.services.dynamodb_service import get_dynamodb, update_table_definition


def main():
    models = {m.__name__: m for m in DbSetup.tenant_tables()}
    model = models.get(args.model)
    if model is None:
        sys.exit(f"Unknown model {args.model!r}. Known: {', '.join(sorted(models)) or '(none found)'}")
    wanted = [i for i in model.table_indexes() if i["IndexName"] == args.index]
    if not wanted:
        sys.exit(f"{args.model} declares no index {args.index!r}.")
    table = model.get_table_name()
    described = get_dynamodb().meta.client.describe_table(TableName=table)["Table"]
    if args.index in {i["IndexName"] for i in described.get("GlobalSecondaryIndexes", [])}:
        print(f"{table}: {args.index} already exists. Nothing to do.")
        return
    print(f"{table}: {args.index} is missing" + (" (dry run, not created)" if args.dry_run else ", creating it ..."))
    if args.dry_run:
        return
    update_table_definition(model, model.table_attribute_definitions(), wanted, new_billing_mode=None)
    print(f"{table}: {args.index} is ACTIVE.")


if __name__ == "__main__":
    main()
