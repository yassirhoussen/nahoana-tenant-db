# Backend request: Scheduled installments support (P1 — Phase 3)

**Requested by:** sw-admin-console (BFF) — companion to `PARTIAL_PAYMENT_REQUEST.md`
(Phase 1) and `sw-admin-console/docs/PARTIAL_PAYMENT_SCHEDULE_DESIGN.md` (BFF-side
design for the reminder email + signed pay-link).
**Requested:** 2026-06-26
**Status (2026-12-16): built in `nahoana-tenant-db`, everything in this repo.** The tenant's schedule is `settings.partial_payment.schedule`
(not a BFF env var), so this repo computes it: `src/business_logic/payment_schedule.py` (`compute`, `for_invoice`, `paid_percent`), exposed as
`payment_schedule` on the invoice reads and the pay-link read (contract 7.36), derived on every read and never stored. Stages are met by
*cumulative amount paid* (not by counting payments), which also handles uneven and over-payments. Also enforced now: `prep_gate_percent`
(refuse `In Preparation` until that share is paid) and `min_order_value` (partial payment only on orders of at least that value);
`min_deposit_percent` is exposed as `minimum_deposit` but not enforced on a payment, because a gateway has already charged when the payment is
recorded. Items 2 and 3 below were already in place when this was built (stage-aware receipt email; `Deposit Received` refundable) and the
payment lists keep `status` / `payment_stage` (tested). Due dates and overdue were added the same day (flag `payment_due_dates`, setting `due_days_before`, contract 7.37): estimated from the order's delivery or pick-up date, computed on read, never stored. Not built, on purpose: the reminder emails and the scheduled job (they need a timer; a future release for the worker repo, `docs/FUTURE_RELEASES.md`). A way to refuse a too-small payment before the money moves is only a proposal: `docs/PAYMENT_INTENT_MINIMUM_DEPOSIT_PROPOSAL.md`. Tests: `tests/test_payment_schedule.py`.

**Blocking precondition:** `feature/partial_payment` (Phase 1) is not yet merged
to `main` as of this writing. This request assumes Phase 1 ships first — the
fields/cascade/endpoint below build directly on `allow_partial_payment`,
`Deposit Received`, and `balance_due`.

## Why

Phase 1 supports exactly one split: a deposit, then a single balance payoff.
The BFF now wants multi-stage installment plans — e.g. 30% now, 30% at a second
milestone, 40% at pickup/delivery — driven by a tenant-wide schedule config
(`PARTIAL_PAYMENT_SCHEDULE=30,30,40`, lives in the BFF's env, not the backend's).
The backend needs to support **any number of sequential partial payments**
against one invoice and expose enough data for the BFF to compute "what's the
next amount due."

## What already works and needs no backend change

Confirmed by direct code audit (`order_logic.py:153-200`, `invoice.py:253-272`):

- The `POST /api/payments/create` cascade recomputes `balance_before` from
  scratch each call by summing all prior completed non-refund payments — it
  does **not** assume exactly two payments. A 3rd, 4th, 5th... partial payment
  against the same invoice already works today and correctly keeps the order
  at `Deposit Received` / invoice at `Pending` until `new_balance_due <= 0`.
- `invoice.balance_due` is derived fresh on every `to_dict()` call, not stored
  — so it's automatically correct after any number of installments with zero
  cache-invalidation risk.
- `payment_stage` (`Partial`/`Full`/`Refund`) is already server-recomputed,
  never trusted from the client — this convention extends to installments
  with no change.

**This means the core settlement math is installment-ready as-is.** What's
missing is everything *around* it: knowing which stage a payment represents,
emailing the customer about the next one, and a safe way for them to pay it
online.

## What does NOT exist and needs new work

### 1. Installment ordinal — derive, don't store

No new stored field. The "stage index" of the *next* payment is:

```python
paid_stage_count = len([
    p for p in payments
    if p.status == "Completed" and p.payment_stage != "Refund"
])
```

This already matches the existing convention used to compute `balance_due` —
same query, same payments list, just counted instead of summed. No schema
change. The BFF owns the percentage-to-dollar-amount schedule lookup (it knows
the tenant's `PARTIAL_PAYMENT_SCHEDULE`); the backend only needs to expose
enough payment history for the BFF to count completed stages. It already does,
via the existing `payments` list on `GET /api/invoices/<id>` / `GET
/api/invoices/order/<order_id>`.

**Backend change needed:** confirm (or add, if missing) that invoice payment
list responses include enough per-payment data for the BFF to filter on
`status` and `payment_stage` client-side — i.e. don't strip those fields from
the list response even though the invoice object itself doesn't need them.
Likely already true (`payment.to_dict()` includes both), but worth an explicit
contract confirmation since the BFF's `nextStageAmount()` logic depends on it.

### 2. Customer payment receipt email — stage-aware copy (do first, independent)

`customer_payment_receipt.py` currently sends identical "your order is
confirmed" copy regardless of `balance_due`, and separately mislabels
`payment.total` (amount of *this* payment) next to `invoice.total` (full
invoice total) with no distinguishing label — already misleading today for a
single deposit, and actively confusing once there are 2-3 installments in
flight.

**Fix (no dependency on the schedule/link work below, ships independently):**

- Thread `computed_payment_stage` (already computed in
  `payment_management.py:182`) and `invoice.balance_due` (already on
  `invoice.to_dict()`) into the email's `email_data`.
- Branch headline/subject:
  - `Partial`: subject `"Deposit received — Order #{order_number}"`. Body
    states the amount just paid, the remaining balance, and that the customer
    will be contacted when the next payment is due.
  - `Full` (covers a single full payment AND the final installment that
    zeroes the balance): keep existing "payment received, order confirmed" copy.
- Fix the total/paid mislabel: explicitly label "Amount paid today: $X" vs.
  "Invoice total: $Y" — don't print two unlabeled numbers next to each other.

### 3. Refund gap: allow refunding a deposit before prep starts

Both refund handlers (`manual_refund` at `payment_management.py:256`,
`create_refund` at `:429`) gate to `_REFUNDABLE_ORDER_STATUSES = {Payment
Received, Delivered}` only (enforced at lines 327 / 473 respectively) —
**`Deposit Received` is excluded from both allow-lists.** Today this means an
order cannot be refunded at all while it sits at `Deposit Received`, even
before any kitchen work has started.

**Scope clarification (resolved in discussion, not a per-payment feature):**
Mid-prep refunds are *already* correctly blocked today — `In Preparation`,
`Ready for pick-up`, `Ready for delivery`, and `In Transit` are all absent
from both allow-lists, so once the kitchen has started, nothing can
refund-and-cancel the order. That's the right behavior and needs no change.

The only real gap is the window *before* prep starts: a customer pays a
deposit, then wants to cancel (changed their mind, ordering error, etc.)
before anything has been produced. Today that has no clean path — staff would
have to manually force-cancel the order and arrange the deposit return
outside the system. The fix is **not** a new partial-refund-without-cascade
mechanism, a price-adjustment feature, or per-payment isolation logic —
clerical/preference mistakes are handled by cancel-and-reorder, same as any
other order. It's a single-line scope fix:

- Add `Deposit Received` to `_REFUNDABLE_ORDER_STATUSES` /
  `_REFUNDABLE_STATUSES` in both handlers (`payment_management.py:286` and
  `:467`).
- **No other change.** The existing cascade (refunded payment's
  `payment_stage` → `Refund`, invoice → `Refunded`, order → `Canceled`) runs
  exactly as it does today for a fully-paid order — refunding the deposit
  cancels the order, same semantics, same code path. `balance_due` recomputes
  correctly automatically since the refunded payment is already excluded from
  its sum.
- If a customer paid 2 of 3 installments and wants out before prep, the same
  single refund call still only refunds the most recent/selected payment
  record — staff would call refund once per completed payment if multiple
  need reversing. That's acceptable: this is an edge case (cancel before
  prep with multiple installments already paid), not a path the schedule
  feature needs to optimize for.

**Explicitly out of scope per discussion:** no "refund one installment, keep
the order alive" mechanism, no credit-memo/price-adjustment feature (confirmed
fully greenfield in the codebase — no existing mechanism to reduce what's
owed without refunding), no per-invoice payment-count-aware cascade gating.
If a customer wants a partial price reduction on an order that's already in
production (e.g. size mix-up after the cake is baked), that's a manual,
off-system business decision — not something this backend request should try
to model.

### 4. Pay-balance endpoint reuse — confirm, don't rebuild

The BFF's design doc proposes a new shop-front route
(`GET /pay-balance/:invoice_id`) that, after a successful gateway charge,
calls the **existing** `POST /api/payments/create` with `payment_method:
'Online'` and the charged amount — relying entirely on the cascade described
above. **No new backend payment-creation endpoint is requested.** The only
backend-side ask here is confirmation that `POST /api/payments/create`
already accepts being called from shop-front context the same way it's called
from admin-console context today (same auth/API-key model, no admin-only
gating on the endpoint itself) — if there's any admin-session-specific
behavior baked into that handler, flag it now rather than discovering it at
integration time.

## Response object changes (summary)

**None required.** No new fields on Order, Invoice, or Payment. This is the
key difference from Phase 1 — Phase 3 is schedule/messaging logic that lives
entirely in the BFF, layered on data the backend already returns correctly.

The only two real backend asks are:
1. Confirm payment list responses retain `status`/`payment_stage` per-payment
   (likely already true — verify, don't assume).
2. One-line fix: add `Deposit Received` to both refund handlers'
   `_REFUNDABLE_*` allow-lists (see §3) — no other change, existing
   cascade behavior is reused as-is.

## Out of scope (explicitly not requested here)

- Any stored schedule/plan/percentage config on the backend — this lives
  entirely in the BFF's `PARTIAL_PAYMENT_SCHEDULE` env var. The backend has no
  concept of "stage 2 of 3" — only "how much has been paid so far," which it
  already tracks correctly.
- Signed pay-link generation/verification (`PAY_LINK_SECRET`, HMAC) — entirely
  BFF + shop-front, no backend involvement; backend just receives a normal
  `POST /api/payments/create` call same as today.
- General partial-refund-of-a-single-payment support (refunding less than a
  payment's full amount) — distinct, larger feature from the narrower
  "refund one completed installment in full" ask in §3.
- Price/invoice adjustment (credit memo, post-creation discount, write-off) —
  confirmed fully greenfield in the codebase, not needed for this request.
  Production-stage pricing disputes (e.g. wrong cake size after baking) are a
  manual business decision, not a system feature.
- Any cascade change for orders already past `Deposit Received` — mid-prep
  refund blocking is correct today and stays unchanged.
