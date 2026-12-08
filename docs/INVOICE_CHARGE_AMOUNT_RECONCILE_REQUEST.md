# Backend request — reconcile `invoice.charge_amount` against actual payment fees

**Status: Implemented 2026-07-14** (v4.6, see `API_CONTRACT.md` Revision
History). `Invoice.to_dict()` in `src/models/invoice.py` now recomputes
`charge_amount` live from the invoice's linked payments, the same way
`balance_due` is already computed — no write-path change, no new endpoint,
no backfill needed, since every read recomputes fresh regardless of
history. See "What actually shipped" at the bottom of this doc for the
final approach, which differs from the two options originally proposed
below.

**Audience:** whoever implements this in `sw-db-lambda`.
**Drafted:** 2026-07-14, deferred out of scope from
`docs/INVOICE_STATUS_RECONCILE_REQUEST.md` — see that doc's "Decided" note
under "What it does." Filed here as its own follow-up, not a modification to
`reconcile-status`.

## The drift

Per `API_CONTRACT.md`'s Invoice object schema, `invoice.charge_amount` is a
**single scalar field**, set once at invoice generation time (`total *
charge rate` for whatever `charge_type` was assumed for a full payment).
Each individual `Payment` record also carries its own `charge_amount` (the
actual processing fee for that specific transaction — see `POST
/api/payments/create`).

When an invoice is paid in one shot, these two are usually equal enough that
the drift never surfaces. When an invoice is paid across **multiple
installments** (partial payments), each with its own gateway/fee context,
`invoice.charge_amount` is never recomputed — it stays frozen at its
generation-time estimate while the real fee total is the sum of each
payment's own `charge_amount`. The two numbers diverge, and nothing
currently corrects `invoice.charge_amount` back to reality.

**Confirmed workaround already in place:** `sw-admin-console`'s invoice view
computes a `fees_collected` value from `payments[]` client-side for display
— so staff looking at the invoice page see the correct number today. This
request is about the **stored field itself**, which any backend/reporting
code reading `invoice.charge_amount` directly (bypassing the admin console)
still sees as stale.

## Why this is a separate ticket, not part of `reconcile-status`

`docs/INVOICE_STATUS_RECONCILE_REQUEST.md` was deliberately scoped to
status/stage fields only, specifically because that endpoint needs to stay
safe to call speculatively/as an unattended sweep — a bar that's much easier
to clear for a small status enum than for a money field. Silently rewriting
a financial figure across a sweep carries different risk than flipping a
status enum, and deserves its own explicit spec rather than riding along on
that endpoint's contract.

## Proposed fix

Define `invoice.charge_amount` as **derived**, recomputed the same way
`balance_due` already is — as the sum of `charge_amount` across every
payment record that was actually processed, excluding only the refund
line-items themselves:

```
invoice.charge_amount = sum(p.charge_amount for p in payments
                             if p.payment_stage != "Refund"
                             and p.status in ("Completed", "Refunded"))
```

**Processing fees are never refunded** — store policy is that card/debit
processing fees are not the store's to return, full stop, regardless of
whether the underlying payment was later fully or partially refunded. That
means a payment's `charge_amount` must stay counted in the invoice-level sum
even after the payment record itself transitions to `status = "Refunded"`
(see Refund Flow in `CLAUDE.md` — the original payment moves to `Refunded`,
not `Completed`, once reversed). Filtering on `status == "Completed"` alone
would silently zero out that fee the moment a refund cascades, which is
wrong. The refund `Payment` record created by the cascade (negative `total`,
`payment_stage == "Refund"`) is excluded from the sum on its own — it's a
ledger entry for the reversal, not a fee-bearing transaction — so fees are
never double-subtracted or double-counted through it.

Two implementation options — pick whichever fits the existing money-field
recompute pattern better on the backend:

1. **Recompute on every payment write** (same pattern as `balance_due`) —
   `POST /api/payments/create` updates `invoice.charge_amount` atomically
   alongside `balance_due` whenever a new Completed payment lands. No new
   endpoint; closes the drift going forward for every future invoice.
2. **Add a reconcile action**, mirroring `reconcile-status`'s shape but
   scoped only to this field — e.g. `POST
   /api/invoices/<invoice_id>/reconcile-charge-amount` — idempotent,
   recomputes `charge_amount` from `payments[]`, returns a before/after
   diff. Useful as a one-time backfill for invoices that already drifted
   before option 1 ships, even if option 1 is also implemented.

**Recommendation:** do both — option 1 to stop the drift at the source,
option 2 (or a one-off backfill script, does not need to be a permanent
endpoint) to correct the existing backlog of already-drifted invoices. If
only one is feasible right now, option 1 is higher priority — it prevents
the problem from growing while a backfill is scheduled separately.

## Non-goals

- Does **not** touch `payment_stage`, `invoice.status`, or `order.status` —
  that's `reconcile-status`'s job, unchanged.
- Does **not** change what an individual `Payment.charge_amount` means or
  how it's computed per-transaction — only how the invoice-level aggregate
  is derived from those existing values.
- Refunded payments' `charge_amount` stays **in** the sum — processing fees
  are never refunded (store policy, applies to full and partial/installment
  refunds alike on CC/Debit). Only the refund record's own `payment_stage
  == "Refund"` line is excluded, to avoid double-counting the reversal
  ledger entry — the original fee-bearing payment still contributes.

## Acceptance check

Given an invoice paid across two installments with different processing
fees (e.g. `$16.76` on the first payment, `$7.76` on the second):
- `GET` the invoice: `charge_amount` reflects `16.76 + 7.76 = 24.52`, not
  whatever single-payment estimate was set at generation time.
- A refunded installment's `charge_amount` **stays in** the sum even after
  its `status` moves to `"Refunded"` — the fee was charged and is not
  returned. Only the separate refund ledger record (`payment_stage ==
  "Refund"`) is excluded from the sum.
- Calling the reconcile action (if option 2 is built) a second time with no
  new payments in between is a no-op — same idempotency contract as
  `reconcile-status`.

## What actually shipped

`Invoice.to_dict()` already computed `balance_due` live on every read by
querying the invoice's linked payments via the `InvoiceIdIndex` GSI —
`balance_due` was never a stored field. `charge_amount`, however, was a
stored field frozen at generation time (`self.charge_amount`, set from the
`POST /create` request payload).

Rather than adding write-path recompute logic to `POST
/api/payments/create` (option 1) or a new reconcile endpoint (option 2),
`charge_amount` was changed to compute live in `to_dict()` exactly like
`balance_due`, reusing the same payment list already fetched for that
calculation:

```python
if payment.payment_stage == PaymentStage.REFUND:
    continue
if payment.status == PaymentStatus.COMPLETED:
    balance_due -= Decimal(str(payment.total or 0))
if payment.status in (PaymentStatus.COMPLETED, PaymentStatus.REFUNDED):
    charge_amount += Decimal(str(payment.charge_amount or 0))
```

Note the filter is **not** identical to `balance_due`'s: `balance_due`
correctly stops counting a payment's principal once it's `Refunded` (the
money went back), but `charge_amount` must keep counting that payment's fee
even after `status` flips to `Refunded`, because processing fees are never
refunded (store policy, applies to full and partial/installment refunds
alike on CC/Debit). Only the refund ledger record itself
(`payment_stage == "Refund"`) is excluded from both sums.

`self.charge_amount` (the stored generation-time estimate) is untouched in
the constructor / `from_dict` / DB record — it still seeds the value
`POST /create` writes before any payments exist, but `to_dict()` no longer
reads it; every read recomputes fresh from `payments[]`. This means no
backfill was needed for already-drifted invoices — the fix applies
retroactively for free on the next read.

Verified with a mock-driven script (two installments, one later refunded)
confirming `charge_amount = 24.52` (both fees counted) and
`balance_due = 100.00` (only the still-`Completed` installment reduces it).

## BFF-side follow-up (sw-admin-console, not yet built — separate ticket)

Once the backend field is reliably correct, `InvoiceController`/the invoice
view's client-computed `fees_collected` workaround can be simplified or
removed in favor of trusting `invoice.charge_amount` directly. Not scoped
further here — raise as its own small cleanup item once the backend change
lands and is confirmed live.
