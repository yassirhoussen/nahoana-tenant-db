# Delivery plan: Partial payment, installment schedule & store credit

**Audience:** whoever (human or agent) implements this in `sw-db-lambda`.
**Requested by:** sw-admin-console (BFF team).
**Drafted:** 2026-06-26.
**Purpose:** this is the single executable spec. It supersedes/consolidates
three prior documents written at different stages of design discussion:
`PARTIAL_PAYMENT_REQUEST.md` (Phase 1), `PARTIAL_PAYMENT_SCHEDULE_REQUEST.md`
(Phase 3), `STORE_CREDIT_REQUEST.md`. Those remain as historical design
record — **this file is the one to execute against.**

## Current repo state (verified 2026-06-26)

- `main` is at `30a488c`.
- Branch `feature/partial_payment` (`7f27701` + `1e59b0f`) sits on top of
  `main` but **is not yet merged**. It implements everything in "Step 1"
  below already.
- **First action for whoever executes this: merge `feature/partial_payment`
  into `main` (or confirm it's already done by the time this is picked up)
  before starting Step 2.** Steps 2 and 3 are written assuming Step 1's
  fields/behavior already exist.

## Sequencing — do not reorder

```
Step 1 (DONE on feature/partial_payment, needs merging)
  → Step 2 (independent, no dependency on Step 3 — do anytime after Step 1)
  → Step 3a (small, isolated — do anytime after Step 1)
  → Step 3b (the installment/schedule work — depends on Step 1 only)
  → Step 4 (store credit — fully independent of 2/3, can be done in parallel)
```

Steps 2, 3a, 3b, 4 have no dependencies on each other — they can be done in
any order, or in parallel by different people, as long as Step 1 is merged
first.

---

## Step 1 — Partial payment core (merge, don't re-implement)

**Status: code already exists on `feature/partial_payment`.** Action item is
merging it, not writing it. Summary of what it contains, for verification:

1. `Order.allow_partial_payment` — boolean, default `false`. Settable via
   `PATCH /api/orders/partial-payment/<order_id>`, body
   `{ "allow_partial_payment": true }`, gated to order status `Draft` or
   `Payment Received` (400 otherwise).
2. `OrderStatus` enum gains `Deposit Received`, positioned between
   `Confirmed` and `Payment Received`.
3. `Invoice.balance_due` — computed field (not stored), present on every
   response that returns an Invoice object:
   `balance_due = total - sum(payment.total for payment in payments if payment.status == "Completed" and payment.payment_stage != "Refund")`,
   clamped at zero, string-formatted like other monetary fields.
4. `POST /api/payments/create` conditional cascade:
   - `new_balance_due <= 0` → existing behavior (`invoice.status = "Paid"`,
     `order.status = "Payment Received"`).
   - `new_balance_due > 0` and `order.allow_partial_payment === true` and
     current order status in `{Draft, Placed, Confirmed}` → `order.status =
     "Deposit Received"`, `invoice.status` stays `"Pending"`.
   - `new_balance_due > 0` and `allow_partial_payment` is not true → reject
     with `400`.
   - `payment_stage` is always server-recomputed (`"Full"`/`"Partial"`),
     never trusted from the client.

**Verification checklist before calling Step 1 done:**
- [ ] Branch merged to `main`.
- [ ] `balance_due` appears in `GET /id/<invoice_id>`, `GET
      /order/<order_id>`, `GET /list`, `POST /create`, `PUT
      /update/<invoice_id>` responses.
- [ ] A 3rd, 4th sequential partial payment against the same invoice
      produces correct `balance_due` and does not error (the existing
      settlement math is N-payment-safe by construction — confirm with a
      manual test of 3 partial payments on one invoice, not just 2).

---

## Step 2 — Customer receipt email: partial vs. full copy (independent, do anytime)

`customer_payment_receipt.py` currently sends identical "your order is
confirmed" copy regardless of `balance_due`, and separately prints
`payment.total` next to `invoice.total` with no distinguishing label.

**Deliverable:**
- Thread `computed_payment_stage` (already computed in
  `payment_management.py:182`) and `invoice.balance_due` into the email's
  `email_data`.
- Branch headline/subject:
  - `Partial`: subject `"Deposit received — Order #{order_number}"`. Body:
    amount just paid, remaining balance, note that the customer will be
    contacted when the next payment is due.
  - `Full` (single full payment OR final installment that zeroes the
    balance): keep existing "payment received, order confirmed" copy.
- Fix the mislabel: explicitly show "Amount paid today: $X" and "Invoice
  total: $Y" as two clearly labeled lines, not two adjacent unlabeled numbers.

**No schema change. No new endpoint. Pure email-template logic.**

---

## Step 3a — Refund gap: allow refunding a deposit before prep starts

**Deliverable: one-line fix, two locations.**

Add `Deposit Received` to both refund handlers' allowed-status sets:
- `manual_refund` — `_REFUNDABLE_ORDER_STATUSES` (`payment_management.py:286`).
- `create_refund` — `_REFUNDABLE_STATUSES` (`payment_management.py:467`).

**No other change.** The existing cascade (refunded payment's
`payment_stage` → `Refund`, invoice → `Refunded`, order → `Canceled`) runs
exactly as it does today for a fully-paid order. `balance_due` recomputes
correctly automatically.

**Explicitly do not build:** per-payment-isolated refund (refund one
installment, keep order alive), credit-memo/price-adjustment mechanism,
payment-count-aware cascade gating. `In Preparation` through `In Transit`
remain correctly excluded from both allow-lists — mid-prep refund blocking
is intentional and unchanged.

---

## Step 3b — Installment schedule support

**No new fields on Order, Invoice, or Payment.** The schedule itself
(percentages, stage count) lives entirely in the BFF's env config — the
backend has no concept of "stage 2 of 3," only "how much has been paid so
far," which Step 1 already tracks correctly. Two concrete asks:

1. **Confirm payment list responses retain per-payment `status` and
   `payment_stage`** on `GET /api/invoices/<id>` and `GET
   /api/invoices/order/<order_id>` (likely already true via
   `payment.to_dict()` — verify, add a test if one doesn't exist, don't
   assume).
2. **Confirm `POST /api/payments/create` has no admin-session-specific
   behavior** that would prevent it from being called from
   `sw-shop-front-lambda` context the same way `sw-admin-console` calls it
   today (same auth/API-key model). This is the endpoint
   `sw-shop-front-lambda`'s new pay-balance page will call after a
   successful gateway charge — confirm it just works, don't rebuild it.

**Explicitly out of scope:** stored schedule/plan config, signed pay-link
generation/verification (HMAC, `PAY_LINK_SECRET` — entirely BFF + shop-front,
zero backend involvement), general partial-refund-of-a-single-payment
support, any price/invoice adjustment mechanism, any cascade change for
orders past `Deposit Received` (mid-prep blocking stays as-is).

---

## Step 4 — Store credit (independent feature, can run in parallel with 2/3)

### New model: `ClientCreditEntry`

New file, e.g. `src/models/client_credit.py`:

```python
class ClientCreditEntry:
    credit_id: str                        # PK
    client_id: str                        # FK; needs a GSI for "all entries for this client"
    amount: Decimal                       # positive = issued, negative = redeemed
    reason: str                           # e.g. "Refund credit — payment {payment_id}"
    source_payment_id: str | None         # original payment, if issued via refund-as-credit
    redeemed_via_payment_id: str | None   # the new Payment created on redemption (set on the debit row)
    created_at: datetime
```

Append-only — never mutate existing rows. Balance for a client =
`sum(amount for all entries with that client_id)`. Same "derive from
history, never store" pattern as `balance_due`.

### New endpoint 1: issue credit

`POST /api/clients/<client_id>/credit`

Body: `{ amount, reason, source_payment_id }`.
- Creates one `+amount` ledger row.
- Validate `amount > 0`.
- If `source_payment_id` is provided, sanity-check `amount <=
  payment.sub_total` — don't trust the caller's number blindly, but the
  caller (BFF) owns deciding when this gets called (staff choosing "issue as
  credit" instead of a real refund).
- **Does not touch order or invoice status.** This is deliberate — see "Open
  question" below.

### New endpoint 2: redeem credit (atomic)

`POST /api/payments/redeem-credit`

Body: `{ invoice_id, order_id, client_id, amount }`.
- Validate `amount <= current credit balance for client_id` → 400 if
  insufficient.
- Validate `amount <= invoice.balance_due` → 400 if it would overpay.
- **In one handler call** (not two separate calls from the BFF):
  1. Create a `Payment` record: `payment_type: 'Internal'`, `payment_source:
     'Store Credit'`, `amount`, `status: 'Completed'` — flows through the
     existing balance/cascade logic unchanged (same settlement math as any
     other payment).
  2. Create a `-amount` `ClientCreditEntry` row, `redeemed_via_payment_id`
     set to the new Payment's ID.
- **Both writes must succeed or neither does.** Use a transactional write
  (e.g. DynamoDB `transact_write_items` if both tables are Dynamo-backed) —
  a partial failure here is a real-money bug (credit spent but balance
  unchanged, or vice versa). Do not implement this as two sequential
  independent writes with a try/except "best effort" pattern.

### Response object changes

- **Client object** — add computed field `credit_balance` (string,
  same monetary-field convention as `balance_due`), computed in
  `to_dict()`, never stored.

### Open question — needs an answer before merging, not a guess

What happens to order/invoice status when credit is issued instead of a real
refund? Reusing `Refunded`/`Cancelled` verbatim misrepresents "business kept
the money" as "money left the business" in any future financial reporting.
**Do not silently pick one** — this needs either a new invoice status value
(e.g. `Credited`) or a note/flag field, decided explicitly with the BFF team
before the issue-credit endpoint ships, since it affects what every
downstream report/dashboard needs to handle.

### Explicitly out of scope

- Customer self-service redemption (shop-front checkout applying credit) —
  staff-mediated only.
- Credit expiry.
- Splitting one refund action into part-cash-part-credit.

---

## Acceptance checklist (for whoever reviews this work before merge)

- [ ] Step 1 merged, verified per its checklist above.
- [ ] Step 2: a partial payment's receipt email says "deposit received,
      balance $X remaining" — not "order confirmed."
- [ ] Step 3a: refunding a payment on a `Deposit Received` order succeeds
      and cascades order → `Canceled`, invoice → `Refunded`, same as it
      already does for a `Payment Received` order.
- [ ] Step 3b: 3+ sequential partial payments against one invoice all
      succeed; payment list responses on invoice GETs include `status` and
      `payment_stage` per payment.
- [ ] Step 4: issuing credit creates a ledger row and (once the open
      question above is answered) the correct order/invoice status side
      effect; redeeming credit is verified atomic under a simulated failure
      between the two writes (not just the happy path).
