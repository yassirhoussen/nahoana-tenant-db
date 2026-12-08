# Fix: invoice/order status fails to reach Paid/Payment Received once balance hits zero

**Status:** Fixed (commit `0dab4e1`). Actual root cause differed from both
hypotheses below: `redeem_credit` called `compute_payment_outcome` *after*
saving its own payment record, so the live re-query double-counted the
payment being created and threw off the branch decision. The other three
cascade call sites (`create_payment`, refund handlers) already sequenced
this correctly and needed no change. Fixed by reordering `redeem_credit` to
compute the outcome before saving the payment, matching `create_payment`'s
sequence, and using the computed `payment_stage` instead of a hardcoded
`Full` (see side note below — this also fixes the miscomputed
`payment_stage` on the redeem-credit path).

## Real repro case

`invoice_id: invoices_a1cceb`, `order_id: orders_99b266`, `total: "2200.00"`.

Four completed, non-refund payments exist on this invoice (chronological by
`payment_datetime`):

| # | Source | sub_total | total | payment_stage |
|---|---|---|---|---|
| 1 | Cash (manual, `POST /api/payments/create`) | — | $638.70 | Partial |
| 2 | E-Transfer (manual, `POST /api/payments/create`) | — | $447.09 | Partial |
| 3 | Store Credit (`POST /api/payments/redeem-credit`) | — | $71.00 | Full *(see note below)* |
| 4 | Helcim (online gateway, via `POST /api/payments/create`) | $1043.21 | $1073.76 | Partial |

After payment #4, `GET /api/invoices/id/invoices_a1cceb` correctly returns
`balance_due: "0"` — the live recompute (`invoice.to_dict()` querying
`PaymentDAO.list_page_by_gsi` on `InvoiceIdIndex`) is doing its job.

**But:**
- `invoice.status` is still `"Pending"` — should be `"Paid"`.
- `order.status` is still `"Deposit Received"` — should be `"Payment Received"`.

So the balance math is right; the **status cascade did not fire**, even
though the balance reached zero.

**Side note, flag separately, don't fix as part of this:** payment #3
(`redeem-credit`, $71) has `payment_stage: "Full"` even though roughly
$2,129 was still owed at the time it was recorded — that's very likely a
miscomputed `payment_stage` on the redeem-credit path specifically, not
related to the cascade bug below, but worth a second look while in this
code.

## What already exists — don't rebuild this

There already is a single shared business-logic function that both
`create_payment` (`src/handlers/payment_management.py:151-256`, used for
*both* manual entry and online-gateway-captured payments — the BFF calls
this same endpoint after its own Helcim/Square API call succeeds) and
`redeem_credit` (`src/handlers/payment_management.py:598-726`) call:

**`OrderLogic.compute_payment_outcome`**, `src/business_logic/order_logic.py:154-200`.

It already does a **live recompute** of balance — queries
`PaymentDAO.list_page_by_gsi(index_name="InvoiceIdIndex", key_name="invoice_id", ...)`
fresh on every call (lines 167-173), sums completed non-refund payments,
and branches:
- `new_balance <= 0` → `invoice.status = Paid`, `order.status = Payment Received`.
- `new_balance > 0` + `allow_partial_payment` + order in `[Draft, Placed, Confirmed]`
  → `invoice.status = Pending`, `order.status = Deposit Received`.
- `new_balance > 0` + `allow_partial_payment` + order already past those three
  statuses → `invoice.status = Pending`, **order status left unchanged**.
- `new_balance > 0` + not `allow_partial_payment` → reject with 400.

**This is the right design — reconciliation already happens on every
payment, not just at creation, via a live query rather than a trusted
stored field.** The fix below is to correct the bug inside this existing
function, not to add a new mechanism on top of it.

## Root cause hypothesis (confirm by reading the actual branch logic, don't guess blindly)

Given the repro: order was at `Deposit Received` when payment #4 (Helcim)
came in and zeroed the balance. The final invoice/order state shows the
**`new_balance <= 0` branch never applied** (invoice stayed `Pending`, order
stayed `Deposit Received` — neither flipped). Two candidate explanations,
both plausible from the documented branch shapes above — read the real code
at `order_logic.py:154-200` to determine which (or whether it's something
else entirely, e.g. a write/save call after the branch decision silently
failing):

1. **The `new_balance <= 0` branch itself has an unconditional `order.status
   = Payment Received` write — but something upstream of it computed
   `new_balance > 0` incorrectly** (e.g. summed `payment.total` including a
   non-refundable `charge_amount`/processing fee for one payment but
   `sub_total` for another, producing an inconsistent running balance
   depending on which field a given payment type populates — note payments
   #1/#2/#3 have no `sub_total` set at all in the live data, only `total`,
   while #4 has both). If the balance calc is inconsistent about which
   field to sum, it could land on a value that's slightly off zero in
   either direction depending on rounding/field choice, falling into the
   wrong branch.
2. **The `new_balance <= 0` branch is gated by the *same* "order currently
   in `[Draft, Placed, Confirmed]`" condition as the partial branch**,
   forgetting that an order already at `Deposit Received` also needs to be
   allowed to advance to `Payment Received` once the balance clears. If the
   `<= 0` branch's order-status write is wrapped in a status check that
   doesn't include `Deposit Received` as a valid "from" state, the order
   would silently stay put exactly as observed, while `invoice.status`
   might independently get stuck too if its own write is similarly gated.

**Whichever it is, fix it so that reaching `new_balance <= 0` always
advances `order.status` to `Payment Received` regardless of which
pre-payment-complete status the order was previously in** (`Draft`,
`Placed`, `Confirmed`, or `Deposit Received` — any non-terminal,
non-cancelled, pre-prep status), and always sets `invoice.status = Paid`
unconditionally on that branch (don't gate the invoice-status write on
order status at all — they're independent fields).

## Field-consistency check (verify while fixing, this may be the actual cause)

Confirm exactly which field (`total` vs `sub_total`) `compute_payment_outcome`
sums when recomputing balance, and confirm it's the **same field** used by
`Invoice.to_dict()`'s own `balance_due` computation (separately audited and
confirmed correct, see `FIX_INVOICE_PAYMENTS_ARRAY_STALE.md`). These two
calculations must use identical logic — if they diverge (e.g. one sums
`total`, the other sums `sub_total`), `balance_due` displayed to staff and
the cascade's internal decision can disagree, exactly the kind of drift this
fix needs to close. Pick one canonical definition (recommend: sum `total`
for completed non-refund payments, matching `Invoice.to_dict()`'s already-
confirmed-correct behavior) and make sure both call sites agree.

## What NOT to change

- `create_refund` (`payment_management.py:432-562`) and `manual_refund`
  (`payment_management.py:259-429`) have their own separate, hardcoded,
  unconditional cascade (→ `Refunded`/`Refunded`/`Canceled`) and do **not**
  call `compute_payment_outcome` — that's intentional (refunds are a
  different, always-terminal cascade shape) and out of scope here. Don't
  merge them into this function; just confirm they still behave correctly
  after your fix (they should be untouched by it).
- Don't add a new "reconciliation job" or scheduled task. The existing
  design — recompute live, on every payment-affecting write — is correct
  and is what already runs end-to-end on read (`balance_due`) and on write
  (`compute_payment_outcome`). The bug is a logic error inside the existing
  function, not a missing mechanism.

## Verification after fix

1. **Repro case itself**: re-run the same sequence of 4 payments (or
   directly re-trigger reconciliation against `invoices_a1cceb` /
   `orders_99b266` if there's a way to do so without re-creating payments)
   and confirm `invoice.status` becomes `"Paid"` and `order.status` becomes
   `"Payment Received"`.
2. **New test, same shape**: create a fresh order with
   `allow_partial_payment: true`, record a partial payment (order →
   `Deposit Received`), then record a second payment that exactly zeroes
   the balance — confirm both invoice and order advance correctly in one
   step, starting from `Deposit Received` specifically (not just from
   `Draft`/`Placed`/`Confirmed`, which presumably already worked or the
   original Phase 1 testing would have caught this).
3. **Overpayment case**: same as above, but the final payment overshoots
   the balance slightly (e.g. due to a rounding difference) — confirm
   `new_balance` still correctly evaluates as `<= 0` (not exactly `0`) and
   the cascade fires.
4. **Mixed payment types**: repeat with a sequence that includes a
   redeem-credit payment as the zeroing payment (not just a manual/Helcim
   one) — confirm the same cascade fires there too, since `redeem_credit`
   calls the same shared function.
5. Spot-check that a GET on the invoice/order immediately after the fix
   shows fully consistent values with no caching/staleness — this was a
   separate confirmed bug on the BFF side already (`Client.` cache
   prefix not invalidated by `redeem-credit`) but worth confirming the
   backend side has no analogous staleness now that this cascade is fixed.

## Separately flagged, not part of this fix

The BFF-side invoice Financial Summary doesn't sum convenience
fee/`charge_amount` across multiple payments (each payment can carry its
own `charge_amount`, e.g. payment #4 above has `$30.55`) — this looks like
a BFF display aggregation issue, not a backend data issue, since the
correct per-payment `charge_amount` values are already present in the
`payments[]` array per the fix in `FIX_INVOICE_PAYMENTS_ARRAY_STALE.md`.
Tracked separately; no backend change expected for this specific symptom
unless investigation shows otherwise.
