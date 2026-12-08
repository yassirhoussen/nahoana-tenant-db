# Backend request: Partial payment support (P1)

**Requested by:** sw-admin-console (BFF) — see its `TODO.md` P1 entry for the full cross-repo plan.
**Requested:** 2026-06-26
**Status:** Phase 0 answered 2026-06-26 (below) — implementation in progress on this repo.

## Why

Admin console wants to let staff record a deposit/partial payment against an order
instead of requiring full payment upfront. Today `POST /api/payments/create`
unconditionally marks the invoice `Paid` and the order `Payment Received` on any
successful payment — there's no way to record a payment that leaves the order in
an intermediate "partially paid" state. This document specs the backend changes
needed before the BFF can build the corresponding UI.

## Phase 0 — Questions to answer before implementation (blocking)

These change the data model, so they need answers first:

1. **Scope of the flag** — is `allow_partial_payment` set per-order by an admin
   action, or inherited from a per-item/per-category flag (e.g. custom cakes
   require a deposit, off-the-shelf items don't)? This spec assumes **per-order**,
   admin-toggled. Flag if that's wrong.
2. **Minimum deposit** — is there a required minimum (fixed dollar amount, % of
   total), or is any amount > 0 acceptable at admin/customer discretion? This spec
   assumes **no enforced minimum** — any amount between $0.01 and `balance_due` is
   accepted. Flag if a minimum needs enforcing server-side.
3. **Fulfilment gating** — does a `Deposit Received` order block prep/fulfilment
   workflow, or can staff proceed to `In Preparation` with a balance still owed?
   This spec assumes **non-blocking** — `Deposit Received` is purely informational
   and staff can manually advance the order status regardless of balance.
4. **Helcim/Square charge linkage** — are the deposit charge and the
   balance-payoff charge two independent gateway transactions (this spec assumes
   yes — simplest, no chain/auth-hold needed), or do they need to be linked as a
   single auth+capture chain? Flag if linkage is required — that's a much larger
   change to `helcim.js`/`square.js` equivalents.

**If any assumption above is wrong, the schema/logic below needs revision before
implementation starts.**

## Phase 1 — Required changes

### 1. `orders` table

Add `allow_partial_payment` boolean, default `false`.

- New field on the Order object (see API_CONTRACT.md "Order object").
- Settable via a new endpoint or an extension of `PUT /api/orders/update/<order_id>`
  — BFF preference is a dedicated `PATCH /api/orders/<order_id>/partial-payment`
  with body `{ "allow_partial_payment": true }`, since it's a discrete policy flag
  with a narrow set of valid transitions (see guard below), not general order
  field editing.
- **Guard:** only settable while order status is `Draft` or `Payment Received`.
  Reject with `400` otherwise.

### 2. `OrderStatus` enum

Add `Deposit Received`, positioned between `Confirmed` and `Payment Received` in
the existing wire-value list:

```
Draft · Placed · Confirmed · Deposit Received · Payment Received · In Preparation · Ready for pick-up · Ready for delivery · In Transit · Delivered · Canceled
```

Per Phase 0 Q3 assumption, this status does **not** gate the `can_update_items` /
`can_cancel` / next-statuses workflow logic — it behaves like `Payment Received`
for all other purposes except the auto-cascade in §4 below. If Q3's answer is
"blocking," the next-statuses logic needs additional rules.

### 3. `invoices` — `balance_due` field

Add a computed/returned `balance_due` field on the Invoice object:

```
balance_due = total - sum(payment.total for payment in payments if payment.status == "Completed" and payment.payment_stage != "Refund")
```

- Must appear in every response that returns an Invoice object: `GET /id/<invoice_id>`,
  `GET /order/<order_id>`, `GET /list`, `POST /create`, `PUT /update/<invoice_id>`.
- `balance_due` is `"0.00"` (string, matching existing monetary-field convention)
  when fully paid or overpaid (never negative — clamp at zero).
- The admin console's invoice view template already has UI wired to read
  `invoice.balance_due` (Financial Summary "Balance Due" line, Add Payment modal
  pre-fill) — it currently renders nothing because the field doesn't exist. No
  BFF template changes needed once this ships.

### 4. `POST /api/payments/create` — conditional cascade

Current behavior (per API_CONTRACT.md §7): every successful payment unconditionally
sets `invoice.status = "Paid"` and `order.status = "Payment Received"`.

**New behavior:**

- Compute `new_balance_due = invoice.balance_due - payment.amount` (using the
  invoice's balance *before* this payment is recorded).
- If `new_balance_due <= 0`:
  - Existing cascade unchanged — `invoice.status = "Paid"`, `order.status = "Payment Received"`.
- If `new_balance_due > 0`:
  - `invoice.status` stays `"Pending"` (do not advance to `Paid`).
  - `order.status` → `"Deposit Received"` **only if** `order.allow_partial_payment === true`
    **and** current order status is `"Draft"`, `"Placed"`, or `"Confirmed"` (i.e.
    never regress an order that's already further along, e.g. already
    `In Preparation`).
  - If `order.allow_partial_payment` is **not** true and the payment amount is
    less than `balance_due`, **reject the payment with `400`**:
    `{ "error": "This order does not allow partial payments. Payment amount must cover the full balance due." }`
    This is the server-side enforcement backstop — the BFF will also validate
    this client-side, but the backend must not trust it.
- `payment_stage` on the created Payment record should reflect which case applied:
  `"Full"` when it zeroes the balance, `"Partial"` otherwise (BFF will send this
  hint in the request, but the backend should not blindly trust the client value —
  recompute and override `payment_stage` based on the actual resulting balance).

### 5. No changes needed to refunds

Refunds remain full-refund-only per existing contract. Out of scope for this
request — flagged as a known follow-up gap if a partially-paid order later needs
a partial refund, but not blocking this feature.

## Response object changes (summary)

**Order object** — add field:
```json
{ "allow_partial_payment": false }
```

**Invoice object** — add field:
```json
{ "balance_due": "172.50" }
```

**OrderStatus enum** — add value:
```
"Deposit Received"
```

## Out of scope (explicitly not requested here)

- sw-shop-front customer-facing deposit checkout flow — separate request once
  this backend work and the admin console BFF work both ship.
- Per-item/category inheritance of `allow_partial_payment` (pending Phase 0 Q1).
- Linked Helcim/Square charge chains for deposit + balance payoff (pending Phase 0 Q4).
- Partial refunds.
