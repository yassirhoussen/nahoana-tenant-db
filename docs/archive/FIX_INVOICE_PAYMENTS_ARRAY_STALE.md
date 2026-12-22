# Fix: `Invoice.to_dict()` serializes a stale `payments[]`, never the real payment history

**Status:** Fixed (commit `00f7a82`). Found while generating a
balance-reminder pay-link for a real invoice: `balance_due` correctly
reflected prior payments ($2,200 total, $1,043.21 due — implying ~$1,156.79
already paid), but the same response's `payments: []` came back empty.

This breaks the installment-schedule "next stage amount" derivation in
`sw-admin-console` (`src/services/paymentSchedule.js`'s `countPaidStages`)
for any invoice with more than zero real payments recorded — it always
computes `paidStageCount = 0` and proposes stage 1's nominal amount, no
matter how many installments have actually been paid.

## Root cause

**File:** `src/models/invoice.py`.

- `Invoice.to_dict()` (lines 248-302) computes `balance_due` via a **live
  query**: `PaymentDAO.list_page_by_gsi(index_name="InvoiceIdIndex",
  key_name="invoice_id", key_value=self.invoice_id, ...)` (lines 258-264),
  then sums completed non-refund payments and subtracts from `total`. This
  part is correct — confirmed the GSI and key are right.
- The `"payments"` key in the same dict (line 286) is just `self.payments`
  — the **instance attribute**, set once in `__init__` (line 202) from
  whatever was passed at construction time, and in `from_dict` (line 316)
  from `data.get("payments", [])` — i.e. whatever was persisted on the
  invoice record itself in DynamoDB. Since payments are written as their
  own independent items via `PaymentDAO` (through the payment-creation
  handlers), and nothing ever appends to or re-saves the invoice's own
  `payments` attribute when a new payment is recorded, `self.payments`
  stays `[]` (or whatever it was at invoice creation) forever — completely
  decoupled from the live payment history `balance_due` is correctly
  reading.

**Scope:** affects every endpoint that serializes an `Invoice` via
`to_dict()` — confirmed for `GET /id/<invoice_id>`; by the same code path,
also `GET /order/<order_id>` and the list endpoints (`list_invoices`).
`balance_due` is correct everywhere; `payments[]` is empty/stale everywhere.

## Fix

In `Invoice.to_dict()`, build the `payments` list from the **same query**
already used for `balance_due` (lines 258-264), rather than serializing
`self.payments`. Sketch (exact variable names depend on what that existing
query call is already bound to — reuse the result, don't query twice):

```python
# Existing query (already present, used for balance_due):
payment_items = PaymentDAO.list_page_by_gsi(
    index_name="InvoiceIdIndex",
    key_name="invoice_id",
    key_value=self.invoice_id,
    ...
)

# ... existing balance_due math using payment_items ...

# NEW: serialize the same query result instead of self.payments
"payments": [p.to_dict() for p in payment_items],
```

Confirm `payment_items` is a list of `Payment` model instances (not already
dicts) before calling `.to_dict()` on each — if `list_page_by_gsi` already
returns dicts, skip the `.to_dict()` call. Per `API_CONTRACT.md`, each
entry needs at minimum `status` and `payment_stage` for installment
tracking — `Payment.to_dict()` already includes these (confirmed in the
earlier partial-payment audit), so a straight serialization of the query
result should satisfy the contract without extra field-picking.

**Do not change `self.payments` itself or any code that sets it at
construction time** — that's a separate, intentional field (e.g. for
constructing a new `Invoice` instance before it has a `invoice_id` to query
against, such as during creation). The fix is scoped to `to_dict()`'s
serialization step only.

## Verification after applying

1. Record 2+ partial payments against one invoice (e.g. via
   `POST /api/payments/create` twice with `allow_partial_payment` set).
2. `GET /api/invoices/id/<invoice_id>` — confirm `payments[]` now has 2
   entries, each with `status: "Completed"` and the correct `payment_stage`.
3. Confirm `balance_due` and the sum of `payments[]`'s amounts are
   consistent with each other (same source of truth now, not two
   independent paths that can drift).
4. Re-test the case that surfaced this bug: an invoice with prior payments
   from before this fix shipped — confirm a fresh `GET` now shows them
   (no backfill/migration needed, since `to_dict()` now queries live data
   rather than reading a stored snapshot).
5. Spot-check `GET /api/invoices/order/<order_id>` and `GET /api/invoices/list`
   show the same fix (they share `to_dict()`, but verify, don't assume).
