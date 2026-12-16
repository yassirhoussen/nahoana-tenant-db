# Backend request: Store credit (in lieu of refund)

**Requested by:** sw-admin-console (BFF) — companion to
`PARTIAL_PAYMENT_SCHEDULE_REQUEST.md`. Full design context in
`sw-admin-console/docs/STORE_CREDIT_DESIGN.md`.
**Requested:** 2026-06-26
**Status:** Built in `nahoana-tenant-db` (store credit: `ClientCreditEntry`, issue/redeem, audit events). Originally a design-only request from sw-admin-console, 2026-06-26.

## Why

Staff currently have exactly one outcome when refunding a payment: money
goes back to the customer. There's no way to instead issue a **store
credit** the customer can redeem on a future order, while the business keeps
the original payment. Confirmed via audit: fully greenfield — no `Client`
balance field, no ledger model, no redemption endpoint exists today.
`PaymentType.INTERNAL` is purely a label for redeeming credit a customer
already has through some external system (gift card, spreadsheet) — this app
has never tracked a real balance.

## Decisions made (see BFF design doc for full reasoning)

- **Ledger model**, not a mutable balance field — append-only entries,
  balance computed as a sum on read (same precedent as `invoice.balance_due`
  — never stored, never needs cache invalidation).
- **Never calls a payment gateway.** Whether the original payment was
  Helcim/Square/Cash/E-Transfer, issuing credit only ever creates a ledger
  row — the original charge stays captured exactly as it was.
- **Staff-mediated only** — no customer self-service/shop-front changes in
  this request.
- **Redemption must be atomic** — one handler call creates both the new
  `Payment` record and the ledger debit, so there's no window where one
  succeeds and the other doesn't (which would let a customer's credit be
  spent without the balance actually decreasing, or vice versa).

## New model: `ClientCreditEntry`

`src/models/client_credit.py` (new file):

```python
class ClientCreditEntry:
    credit_id: str                    # PK
    client_id: str                    # FK; needs a GSI for "all entries for this client"
    amount: Decimal                   # positive = issued, negative = redeemed
    reason: str                       # e.g. "Refund credit — payment {payment_id}"
    source_payment_id: str | None     # original payment, if issued via refund-as-credit
    redeemed_via_payment_id: str | None  # the new Payment created on redemption (set on the debit row)
    created_at: datetime
```

No `status` field needed — never mutate existing rows, only append. Balance
= `sum(amount for entries with this client_id)`. This mirrors `balance_due`'s
"derive from history, never store" pattern already established for invoices.

## New endpoints

### 1. `GET /api/clients/<client_id>/credit-balance`

Returns `{ "client_id": "...", "balance": "40.00" }` — sum of all ledger
entries. Alternatively, fold into the existing `GET /api/clients/<id>`
response as a computed `credit_balance` field (same shape as
`invoice.balance_due` being computed in `to_dict()`) — BFF's preference,
since the client view page already fetches the client object and would
otherwise need a second round trip just for this number.

### 2. `POST /api/clients/<client_id>/credit`

Issues credit. Body: `{ amount, reason, source_payment_id }`.

- Creates one `+amount` ledger row.
- Called by the BFF's refund flow when staff choose "issue as store credit"
  instead of a real refund. **Does not touch order or invoice status itself**
  — see "Order/invoice status" below, this is the one real open design
  question in this request.
- Validate `amount > 0`. No upper bound enforced server-side (the BFF
  computes the proposed amount from the original payment's `sub_total`, same
  convention as existing refunds excluding the processing fee) — but the
  backend should not assume the BFF's number is gospel; sanity-check against
  `payment.sub_total` if `source_payment_id` is provided, reject if the
  requested amount exceeds it.

### 3. `POST /api/payments/redeem-credit`

Redeems credit against an invoice in one atomic call. Body:
`{ invoice_id, order_id, client_id, amount }`.

- Validates `amount <= current credit balance` for `client_id` — reject 400
  if insufficient.
- Validates `amount <= invoice.balance_due` — same backstop already applied
  to ordinary partial payments (can't "pay" more than what's owed).
- In one handler/transaction:
  1. Creates a `Payment` record: `payment_type: 'Internal'`,
     `payment_source: 'Store Credit'`, `amount`, `status: 'Completed'` —
     same shape as any other payment, so it flows through the existing
     balance_due/cascade logic (`order_logic.py`'s existing settlement math,
     already confirmed N-payment-safe in the partial-payment audit)
     unchanged.
  2. Creates a `-amount` `ClientCreditEntry` row, with
     `redeemed_via_payment_id` set to the new Payment's ID.
- Both writes must succeed or neither does — this is the one place in this
  request that needs real transactional care (e.g. DynamoDB transact-write
  if both tables are Dynamo-backed) rather than two sequential independent
  writes, since a partial failure here is a real-money bug (credit spent but
  balance unchanged, or balance reduced but credit not debited).

## Open item: order/invoice status when credit is issued in lieu of refund

A real refund's existing cascade (order → `Canceled`, invoice → `Refunded`)
makes sense because money actually left the business. Store credit is
different — the business keeps the money, it's earmarked for later use.
Reusing `Refunded`/`Cancelled` verbatim would misreport this in any
financial reporting that distinguishes "money out the door" from "deferred
liability." This request does **not** resolve that — `POST
/api/clients/<client_id>/credit` deliberately does not touch order/invoice
status, leaving that decision (new invoice status value, e.g. `Credited`, vs.
a note/flag field) for a follow-up once the reporting requirements are
clearer. Flagging explicitly rather than guessing.

## Response object changes (summary)

- **Client object** — add computed field `credit_balance` (string, same
  monetary-field convention as `balance_due`).
- **New model** `ClientCreditEntry` — not exposed as its own object type
  anywhere except a future "credit history" list endpoint if/when the
  client-view UI needs to show issue/redeem history (not required for v1 —
  v1 only needs the current balance, per BFF design doc).
- **No changes to existing Order/Invoice/Payment objects** beyond what
  Phase 1 (partial payment) already added.

## Out of scope

- Customer self-service redemption (shop-front checkout applying credit) —
  staff-mediated only, per BFF design doc decision.
- Credit expiry — no expiry in v1, consistent with not building speculative
  configurability ahead of an actual tenant need.
- Partial-refund-to-credit-and-cash split in one action (e.g. half refunded,
  half credited) — out of scope; each refund action is either a full refund
  or a full credit issuance for that payment's amount, not a split.
