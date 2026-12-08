# Backend request — payment integrity

**Status:** Items 1 and 2 implemented on 2026-11-28 (`API_CONTRACT.md` v6.0) and deployed to
`test-sw-db-lambda`, where `test_PaymentClaims` was created. Not on production. Acceptance tests
1-6 passed there on 2026-11-28 (run `71779c`), except that the notification count in test 1 was not
checked against the mailbox. Parallel pay-link requests on one token return `403`, not `409`, to the
losers (single-use token). Test tables not backfilled. Item 0 confirmed by reading the deployed
`sw-db-lambda` package (last modified 2026-11-21): it has the lookup-based rejection.
Item 3 is not part of this repo.
**Audience:** items 0–2, whoever implements `sw-db-lambda`'s payment endpoints; item 3,
whoever owns `admin-lambda`.
**Drafted:** 2026-11-28, against `API_CONTRACT.md` v5.9.
**Related:** shop front [PR #54](https://github.com/yassirhoussen/sw-shop-front-lambda/pull/54).

This was written from the API contract and from a review note about `payment_logic.py`.
Neither `sw-db-lambda` nor `admin-lambda` code was read while drafting, so check each
statement about current behaviour against it before implementing.

## Summary

| # | Change | Owner | Priority |
|---|---|---|---|
| 0 | Confirm what production currently runs | `sw-db-lambda` | Do first |
| 1 | Make the duplicate `transaction_number` rejection atomic | `sw-db-lambda` | High |
| 2 | Return a machine-readable reason with that `409` | `sw-db-lambda` | Medium |
| 3 | Reconcile recorded payments against the gateway | `admin-lambda` | Recommended |

Endpoints in scope: `POST /api/payments/create` and
`POST /api/pay-link/<invoice_id>/payments`.

## 0. Confirm the production version

The contract has documented the duplicate rejection since v5.2. Confirm that the
**deployed** production function includes it. A behaviour check (record one
`transaction_number` twice, expect `409` the second time) should be run against the test
backend only, since it writes payment records.

## 1. Atomic duplicate rejection

### Problem
The backend looks up the `transaction_number` and then saves the payment. Two requests
arriving together can both pass the lookup and both save. One gateway charge is then
credited twice: a $300 charge counts as $600 against the invoice.

The shop front cannot prevent this. Its Lambda instances share no state, and both
requests are genuine as far as it can tell (same real transaction, amount and order).
A double click, a retry or a deliberate parallel request can all cause it.

### Requirement
Claiming the transaction number and saving the payment must be **one atomic operation**.
Of any number of simultaneous requests with the same number, exactly one succeeds.

### Suggested design (DynamoDB)
A conditional write on the payment item alone only works if the transaction number is its
key. A secondary index cannot enforce uniqueness. So add a claim item and write both in
one transaction:

```python
client.transact_write_items(TransactItems=[
    {"Put": {
        "TableName": CLAIMS_TABLE,            # new table, or a reserved key space
        "Item": {"claim_key": {"S": f"txn#{transaction_number}"},
                 "payment_id": {"S": payment_id},
                 "created_at": {"S": now}},
        "ConditionExpression": "attribute_not_exists(claim_key)",
    }},
    {"Put": {"TableName": PAYMENTS_TABLE, "Item": payment_item}},
])
# TransactionCanceledException with ConditionalCheckFailed on the first item -> 409
```

### Rules
- **Scope.** Claim only for non-refund, `Completed` payments whose `payment_source` is a
  gateway or external reference (`Helcim`, `Square`).
- **Do not apply it blindly to internal numbers.** Store credit uses values like
  `STORE-CREDIT-invoices_a1cceb`, which look reusable for a second redemption on the same
  invoice. Check how store credit, cash and e-transfer numbers are generated first.
- **Empty or missing numbers** are never claimed.
- **Keep the existing lookup**, so current rejections do not change.
- **Claims are permanent.** Do not release one when a payment is refunded or canceled:
  the original gateway transaction must not become recordable again.
- **No side effects for the loser.** Status cascades, balance updates and notification
  emails must happen only after the atomic write succeeds.
- **Partial failure.** If anything after the write fails, the claim and payment both
  exist, so a retry gets `409`. Make sure the follow-up updates can be repaired.
- **IAM.** Allow the function the transactional write on both tables.

### Existing data
Backfill a claim for every existing payment in scope **before** relying on the claims.
Report any transaction number already recorded more than once for manual review; do not
delete records automatically.

### Related races to check
Not confirmed, but the same pattern may apply:
- Pay-link token consumption: can two parallel requests both use one single-use token?
- Balance calculation: do two *different* payments arriving together leave the invoice
  and order status correct?

## 2. A reason code on the `409`

`409` is also returned for a dead order or invoice, and (pay link) when nothing is owed.
Clients cannot tell these apart except by message text.

Add a `code` field, keeping `message` as it is:

```json
{ "message": "A payment with this transaction number already exists",
  "code": "duplicate_transaction" }
```

Include `payment_id` only if the existing payment belongs to the same order or invoice as
the request. Never reveal another customer's identifiers.

The shop front currently turns this `409` into a `500`, so a customer whose payment was
already recorded may be told to confirm it. With the code, it can treat that case as
success. That is a separate shop front change.

## 3. Reconcile payments in `admin-lambda`

Moved to `PAYMENT_RECONCILIATION_ADMIN_REQUEST.md`. `sw-db-lambda` is **not** given a
gateway credential, but that document's section 6 lists the fields and endpoints it needs
from the backend.

## Acceptance tests

1. Many parallel `POST /payments/create` requests with one transaction number: one `201`,
   the rest `409`; one payment record; balance reduced once; one notification.
2. The same for the pay-link endpoint, and across the two endpoints at once.
3. A refunded payment's transaction number still returns `409`.
4. Two store credit redemptions on one invoice still behave as they do today.
5. A request without a transaction number still behaves as it does today.
6. A duplicate returns `code: "duplicate_transaction"`.

## Rollout
Items 1 and 2 are additive and need no shop front change: deploy to the test backend,
backfill, verify, then production. Update `API_CONTRACT.md` with each change.
