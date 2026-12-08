#!/usr/bin/env python3
"""Create a claim for every existing gateway payment
(docs/PAYMENT_INTEGRITY_BACKEND_REQUEST.md, "Existing data").

Creates the PaymentClaims table if it is missing, so run it BEFORE deploying
the code that writes claims, then once more after the deploy to cover payments
recorded in between. Idempotent. Never modifies or deletes a payment;
transaction numbers recorded more than once are reported for manual review.

Usage, from the repo root:
    python3 scripts/backfill_payment_claims.py --env-file .env.test --tenant <tenant_id> [--dry-run]
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv

parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
parser.add_argument("--env-file", required=True, help="which environment to run against, e.g. .env.test")
parser.add_argument("--tenant", required=True, help="tenant_id whose tables to backfill")
parser.add_argument("--dry-run", action="store_true", help="report only, write nothing")
args = parser.parse_args()
if not os.path.isfile(args.env_file):
    parser.error(f"env file not found: {args.env_file}")
# Must happen before src.config is imported.
load_dotenv(args.env_file, override=True)

from src.dao.payment_claim_dao import PaymentClaimDAO
from src.models.constants import PaymentSource, PaymentStage, PaymentStatus
from src.models.payment import Payment
from src.models.payment_claim import PaymentClaim
from src.services.dynamodb_service import check_tenant_items, get_table
from src.utils.tenant_cli import script_tenant_scope

SOURCES = (PaymentSource.HELCIM, PaymentSource.SQUARE)
# Refunded/Canceled originals are claimed too: the gateway transaction must not
# become recordable again. "deleted" (a rolled-back write), Pending and Failed
# were never recorded as money received.
STATUSES = (PaymentStatus.COMPLETED, PaymentStatus.REFUNDED, PaymentStatus.CANCELED)


def all_payments():
    """Every page of the table, as raw dicts."""
    table = get_table(Payment)
    kwargs = {}
    while True:
        response = table.scan(**kwargs)
        yield from check_tenant_items(Payment, response.get("Items", []))
        if "LastEvaluatedKey" not in response:
            return
        kwargs["ExclusiveStartKey"] = response["LastEvaluatedKey"]


def describe(p):
    return (f"{p['payment_id']} (order {p.get('order_id')}, source {p.get('payment_source')}, "
            f"status {p.get('status')}, total {p.get('total')})")


def main():
    print(f"Payments table: {Payment.get_table_name()} | claims table: {PaymentClaim.get_table_name()}"
          f"{' | DRY RUN' if args.dry_run else ''}")
    if not args.dry_run:
        PaymentClaim.create_table()

    by_number = {}
    unknown_source = 0
    for p in all_payments():
        number = p.get("transaction_number")
        if not number or p.get("payment_stage") == PaymentStage.REFUND or p.get("status") not in STATUSES:
            continue
        if not p.get("payment_source"):
            unknown_source += 1
        elif p["payment_source"] in SOURCES:
            by_number.setdefault(number, []).append(p)

    created = existing = 0
    for number, payments in by_number.items():
        payments.sort(key=lambda p: p.get("created_at") or "")
        if args.dry_run:
            continue
        claim = PaymentClaim(PaymentClaim.key_for(number), payments[0]["payment_id"])
        if PaymentClaimDAO.create_if_absent(claim, "attribute_not_exists(claim_key)"):
            created += 1
        else:
            existing += 1

    duplicates = {n: ps for n, ps in by_number.items() if len(ps) > 1}
    print(f"Transaction numbers in scope: {len(by_number)}")
    if not args.dry_run:
        print(f"Claims created: {created} | already present: {existing}")
    if unknown_source:
        print(f"Not claimed, no payment_source (older records): {unknown_source}")
    print(f"Recorded more than once, review manually: {len(duplicates)}")
    for number, payments in duplicates.items():
        print(f"  {number}:")
        for p in payments:
            print(f"    {describe(p)}")


if __name__ == "__main__":
    with script_tenant_scope(args.tenant):
        main()
