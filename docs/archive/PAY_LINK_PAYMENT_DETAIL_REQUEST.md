# Backend request — capture full payment detail on `POST /api/pay-link/<invoice_id>/payments`

**Audience:** whoever owns `sw-db-lambda`'s `/api/pay-link/...` namespace.

**Drafted:** 2026-07-23, same day as the `feature/pay-link` rollout. Surfaced via
a real production payment: a $300 installment (on a $1000 balance) with a $9
convenience fee showed `Total Paid: $309.00` correctly on the order page's
Payment Installments table, but **Subtotal / Tax / Fees all showed $0** — the
fee is invisible in the record even though the customer's card really was
charged $309.

## The problem

`API_CONTRACT.md` §16 documents `POST /api/pay-link/<invoice_id>/payments`
with a 3-field request:

```json
{
  "amount": "50.00",
  "payment_source": "Helcim" | "Square",
  "transaction_number": "<gateway's returned payment/transaction id>"
}
```

Compare this to what `sw-ecom-lambda` sends on the general (`X-Order-Token`
gated) `POST /api/payments/create` for every non-pay-link payment
(`OrderController.addPayment`, `src/controller/OrderController.js`):

```js
{
    order_id, client_id,
    amount:            amount_paid,
    total:              amount_paid,
    payment_method:     'Online',
    charge_type,
    charge_amount,      // convenience-fee portion
    discount:           0.00,
    sub_total,          // amount applied to the invoice principal
    tax,
    transaction_number: transaction_id,
    payment_stage:      'FULL',
    payment_type:       charge_type,
    invoice_id,
    transaction_ip:     resolvedIp,
    payment_datetime,
    status:             'Completed',
    payment_source,
    notes:               `${gateway} txn ${transaction_id}`,
    transaction_gateway_detail: {
        gateway, transaction_id, date_created, status, type, amount, currency,
        card_type, card_number, cardholder_name, approval_code,
        invoice_number, card_token, avs_response, cvv_response,
        card_batch_id, customer_code
    }
}
```

The pay-link endpoint's contract is missing the entire `sub_total`/`tax`/
`charge_amount` breakdown and the entire `transaction_gateway_detail` object
(masked card number, approval code, AVS/CVV response, gateway transaction
type, etc. — used for payment-confirmation emails and support lookups on
every other payment path in this app). Right now, every pay-link payment is
recorded with only an aggregate `total` and nothing else — no fee visibility,
no card detail, no gateway audit trail.

## What `sw-ecom-lambda` already does today (as of `feature/pay-link`)

As a stopgap, `PaymentController.recordPayLinkPayment`
(`src/controller/PaymentController.js`) now sends the **full field set**
`OrderController.addPayment` sends on the general endpoint (see the "The
problem" comparison above) — everything except `order_id`/`client_id`/
`payment_stage`/`invoice_id`-as-a-body-field, since those either come from
the path/token per the pay-link design or aren't available in this flow's
narrower context (see "Open questions" below). `sub_total`/`charge_amount`
are computed the same way as before (re-derive the clamped installment
amount, subtract from the gateway's actual charged total to get the fee);
`transaction_gateway_detail` is now included too, built the identical way
`OrderController.addPayment` builds it (merging the gateway's own
`validateTransaction()` response — authoritative — with the Pay.js-event
fields as best-effort fallback):

```json
{
  "amount": "309.00",
  "total": "309.00",
  "sub_total": "300.00",
  "tax": "0.00",
  "charge_amount": "9.00",
  "discount": "0.00",
  "charge_type": "CREDIT_CARD",
  "payment_type": "CREDIT_CARD",
  "transaction_ip": "203.0.113.5",
  "payment_datetime": "2026-07-23T00:59:00",
  "status": "Completed",
  "notes": "Helcim txn 51960873",
  "transaction_gateway_detail": {
    "gateway": "Helcim", "transaction_id": "51960873",
    "date_created": "...", "status": "...", "type": "...",
    "amount": 309, "currency": "CAD", "card_type": "VISA",
    "card_number": "**** 1234", "cardholder_name": "Jane Doe",
    "approval_code": "...", "invoice_number": null, "card_token": "...",
    "avs_response": "M", "cvv_response": "M", "card_batch_id": "...",
    "customer_code": null
  },
  "payment_source": "Helcim",
  "transaction_number": "51960873"
}
```

**This alone does not fix the display gap** — the backend route handler for
this endpoint has to actually read and store these fields for them to show up
anywhere. This request is asking for that: extend the endpoint to accept
(and store) the same breakdown + gateway detail the general payments endpoint
already captures, rather than shop-front having to keep guessing at
undocumented fields that may or may not be read.

## Requested change

1. **Accept the fee breakdown.** `sub_total` (amount applied to invoice
   principal), `tax` (always `0` for this flow — invoices are taxed upfront
   on the original order, never re-taxed on an installment), `charge_amount`
   (convenience fee portion), `total` (same value as `amount` — sent because
   the general endpoint's own handler is documented in this repo as reading
   the balance-covered check from `total` specifically, not `amount`; if the
   pay-link handler shares that logic this could matter for more than just
   display). If `POST /api/pay-link/<invoice_id>/payments` internally calls
   the same shared payment-creation function `POST /api/payments/create`
   uses (per `docs/PAY_LINK_ORDER_TOKEN_REQUEST.md`'s "code reuse inside the
   backend is fine" note), this may just mean threading these fields through
   from the route handler into that shared call — the underlying function
   may already accept them.
2. **Accept `transaction_gateway_detail`.** Same shape sw-ecom-lambda already
   sends on the general endpoint (see above) — masked card number, approval
   code, AVS/CVV response, gateway transaction type/status, card batch id.
   Needed for the same reasons it's captured elsewhere: payment-confirmation
   emails, support lookups on a disputed/failed charge, PCI-adjacent audit
   trail.
3. **Accept the remaining metadata fields** sent on the general endpoint:
   `discount` (always `0.00` here), `charge_type`/`payment_type` (e.g.
   `"CREDIT_CARD"`), `transaction_ip`, `payment_datetime`, `status` (always
   `"Completed"` — this endpoint only ever gets called after a successful
   gateway charge), `notes` (a human-readable `"<gateway> txn <id>"` string).
   Lower priority than 1/2 above but free to add alongside them.
4. **Response, informational only:** no change requested to the documented
   `{ payment_id, balance_due_after, invoice_status }` response shape — the
   fields above only need to be *stored*, not echoed back. (Happy to also
   echo them back if that's useful for your own testing/verification, but
   not required from sw-ecom-lambda's side.)
5. **Backward compatible either way** — sw-ecom-lambda already sends all of
   the above today (harmless if currently ignored); this request is about
   making the backend actually use them. No breaking change to the 3
   currently-documented required fields.

## Why this wasn't just silently worked around further on the shop-front side

The pay-link endpoint is intentionally narrow and separate from the general
payments endpoint by design (`docs/PAY_LINK_ORDER_TOKEN_REQUEST.md`'s "A
dedicated endpoint namespace" section) — sw-ecom-lambda has no path to the
general `POST /api/payments/create` from this flow (no `X-Order-Token`
available), so there is no client-side fallback that would populate this data
correctly. The fix has to be on `sw-db-lambda`'s side of this specific
endpoint.

## Open questions for whoever picks this up

- Does the pay-link payments handler already call the same internal
  payment-creation function the general endpoint uses? If so, this is likely
  a small parameter-threading change, not new payment-creation logic.
- Is there a reason `sub_total`/`tax`/`charge_amount` were deliberately left
  out of this endpoint's original contract (e.g. an assumption that pay-link
  payments would always be a flat, feeless amount)? If the $9 convenience fee
  wasn't anticipated for this flow, worth confirming the fee is even supposed
  to be charged here — it currently is (`calculateConvenienceFee` runs the
  same way for pay-link checkouts as full-order checkouts), and this request
  assumes that's intentional and just needs to be *visible*, not removed.
- **`client_id` and `payment_stage` are intentionally not sent** — not a
  future ask, just noting why: `client_id` isn't present in
  `GET /api/pay-link/<invoice_id>`'s documented response shape (only
  `invoice`/`order`/`client.{first_name,last_name,email}`), and the backend
  already resolves the order/client from `invoice_id`+the token server-side
  anyway, same as it already does for `order_id`. `payment_stage` (the
  general endpoint always sends `"FULL"`, meaning "this transaction fully
  covers what it was for," not "this is the order's final payment") is
  ambiguous enough for a partial-installment context that this doc
  deliberately isn't asserting a value — if the storage schema has an
  equivalent field and needs one, that's a decision for whoever implements
  this, not something to guess at from the shop-front side.

## Resolution (2026-07-23)

Implemented in `create_pay_link_payment()`
(`src/handlers/pay_link_management.py`). Confirmed this was exactly the
small parameter-threading change the "Open questions" section speculated
about: `PaymentLogic.create_payment` (shared with the general endpoint) and
`Payment.from_dict` already fully supported every field in this request —
nothing needed to change outside the pay-link handler.

- `sub_total`, `tax`, `discount`, `charge_amount`, `charge_type`,
  `transaction_ip`, `payment_datetime`, `status`, `notes`, and
  `transaction_gateway_detail` are now forwarded into `payment_data`
  whenever present in the request body, and stored as-sent (the gateway
  detail blob has no sub-schema validation anywhere in this codebase — same
  as the general endpoint).
- `payment_type` can now be overridden by the client (falls back to the
  existing hardcoded `"Credit Card"` default when absent), consistent with
  the general endpoint's permissiveness.
- `payment_stage` is still never accepted from the client, on either
  endpoint — `PaymentLogic.create_payment` always overwrites it with the
  server-computed value based on `total` vs. the invoice balance, so this
  doc's "Open questions" note about it turned out not to need a decision.
- `client_id`/`payment_stage`/`invoice_id`/`order_id` remain server-resolved
  only, as this doc's "Open questions" section already established.
- **Known accepted limitation:** the backend's overpayment clamp (capping
  the applied amount at the invoice's remaining balance) still operates
  only on `total`/`amount`. If that clamp actually reduces the charged
  amount, the client-sent `sub_total`/`tax`/`charge_amount` breakdown is
  stored unscaled and can be inconsistent with the clamped `total` in that
  edge case. In practice `sw-ecom-lambda` already re-derives its own clamped
  amount before calling this endpoint, so this only surfaces if the balance
  changed between the client's read and this request. Not fixed here — out
  of scope for this request, which was about accepting/storing already-computed
  values.
