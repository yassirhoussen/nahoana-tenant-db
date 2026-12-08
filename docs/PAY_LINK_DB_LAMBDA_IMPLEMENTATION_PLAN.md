# `sw-db-lambda` implementation plan — pay-link order token

**Audience:** whoever implements this in `sw-db-lambda`.

**Companion docs:** `docs/PAY_LINK_ORDER_TOKEN_REQUEST.md` (the design
rationale — read that first) and `docs/PAY_BALANCE_SHOPFRONT_ROUTE_SPEC.md`
(the `sw-ecom-lambda` side that consumes these endpoints). This doc is the
concrete route/handler/DB implementation plan derived from those.

## Context

`sw-admin-console`'s balance-reminder email links to a customer-facing
"pay balance" page (`sw-ecom-lambda`'s `/pay-balance/:invoice_id`, not yet
built). That page must call this backend with the **ecom** API key, which
per `API_CONTRACT.md` v4.7's `X-Order-Token` rule would `403` — no such
token exists for this flow (`sw-admin-console` never captures a checkout
`access_token`, and can't use one anyway since it must be re-obtainable on
demand, without rotating, weeks apart). The agreed design: a **separate**,
small, dedicated endpoint namespace (`/api/pay-link/...`), authenticated by
a **new** derived, `exp`-bound, single-use, single-*live* credential
(`X-Pay-Link-Token`) — never touching the existing `X-Order-Token` gate or
the general Order/Invoice/Payment endpoints at all.

This plan specifies exactly what `sw-db-lambda` needs to build: routes,
handler logic, and the one DB field + one small ledger required. Framework
specifics (exact file layout, ORM/DAO conventions) aren't verified against
the live `sw-db-lambda` codebase in this pass — the logic below is written
so it can be dropped into whatever routing/handler pattern this repo
already uses for its other endpoints, following the same conventions
(`Standard Response Envelope`, `X-API-KEY` check, etc.) documented in
`API_CONTRACT.md`.

## New config

`PAY_LINK_TOKEN_SECRET` — required env var, `sw-db-lambda` only. Never
shared with `sw-admin-console` or `sw-ecom-lambda` (unlike `PAY_LINK_SECRET`,
which both of those hold to sign/verify the outer link). Load it the same
way `X_API_KEY_ADMIN`/`X_API_KEY_ECOM` are already loaded from env — fail
startup (or fail the three new routes with a clear 500) if unset, same
severity class as those.

## New DB changes

1. **`Invoice.active_pay_link_exp`** — new nullable integer (unix seconds)
   field on the existing Invoice record. Written only by the mint endpoint
   (overwrite semantics — always replaces whatever was there). Read by the
   token-validation logic shared across all three new endpoints.
2. **`pay_link_consumption`** — new small collection, one entry per
   *consumed* link (not one per issued link — nothing is written until a
   payment actually succeeds through this flow):
   - Key: `invoice_id` (partition) + `exp` (sort) — composite key uniquely
     identifies one issued link.
   - Fields: `consumed_at` (timestamp), `payment_id` (string, for audit).
   - Written once, by the payment endpoint, in the same transaction/write
     path as the Payment record it's tied to — never updated after.
   - Purely a marker table — no field on it is ever treated as secret or
     re-derivable into a credential.

No changes to the Order model. No changes to `access_token_hash` or any
existing Order/Invoice/Payment endpoint's request/response shape.

## Shared logic — token validation (used by all three new endpoints)

Implement once, call from all three handlers below (equivalent to a
decorator/middleware if this repo's framework supports one scoped to just
these three routes — must **not** be attached to the existing
`X-Order-Token`-gated routes).

```
function validate_pay_link_token(request, invoice_id):
    header = request.headers.get("X-Pay-Link-Token")
    if not header:
        return 403

    # 1. Parse
    parts = header.split(".", 1)
    if len(parts) != 2:
        return 403
    exp_str, hmac_hex = parts
    if not exp_str.isdigit():
        return 403
    exp = int(exp_str)

    # 2. Expiry — real, server-side, unlike the outer link's exp which
    #    sw-ecom-lambda checks only locally for UX purposes.
    if exp <= current_unix_time():
        return 403

    # 3. Resolve invoice + its order_id
    invoice = InvoiceDAO.get_by_id(invoice_id)
    if invoice is None:
        return 403  # do not distinguish "not found" from "bad token" in the response

    # 4. Recompute HMAC — binds token to this exact (invoice_id, order_id, exp)
    expected = hmac_sha256(
        key=PAY_LINK_TOKEN_SECRET,
        message=f"{invoice_id}:{invoice.order_id}:{exp}",
    )
    if not constant_time_equals(expected, hmac_hex):
        return 403

    # 5. Supersession — only the most-recently-minted link is ever live
    if invoice.active_pay_link_exp != exp:
        return 403

    # 6. Single-use
    if PayLinkConsumptionDAO.exists(invoice_id, exp):
        return 403

    return invoice  # validated — handler proceeds using this invoice record
```

All six failure branches return the same `403` shape (generic message,
per `docs/PAY_BALANCE_SHOPFRONT_ROUTE_SPEC.md`'s "don't leak which check
failed" requirement) — do not vary the response body per branch.

This function must reject the admin key outright before even reaching step
1 (or simply never be wired to accept it) — these three endpoints accept
**only** the ecom key + `X-Pay-Link-Token`, nothing else. Staff already
have `POST /api/payments/create` for manual payment entry.

## New endpoints

### `GET /api/pay-link/<invoice_id>/token?exp=<unix_ts>`

- **Auth:** admin key only. `403` for the ecom key — this route accepts no
  `X-Pay-Link-Token`/`X-Order-Token` at all, admin-key check is the only
  gate (same pattern as any other admin-only endpoint in this API).
- **Handler logic:**
  ```
  invoice = InvoiceDAO.get_by_id(invoice_id)  # 404 if missing
  exp = int(request.args["exp"])              # 400 if missing/non-numeric
  if exp <= current_unix_time() or exp > current_unix_time() + MAX_PAY_LINK_TTL_SECONDS:
      return 400   # sanity bound — don't trust caller's exp blindly;
                    # MAX_PAY_LINK_TTL_SECONDS suggested ~30 days

  token_hmac = hmac_sha256(
      key=PAY_LINK_TOKEN_SECRET,
      message=f"{invoice_id}:{invoice.order_id}:{exp}",
  )
  pay_link_token = f"{exp}.{token_hmac}"

  InvoiceDAO.update(invoice_id, active_pay_link_exp=exp)  # supersedes prior value, if any

  return 200, { "message": "Pay-link token issued", "data": { "pay_link_token": pay_link_token } }
  ```
- Pure computation for the token itself; the only write is the
  `active_pay_link_exp` overwrite.

### `GET /api/pay-link/<invoice_id>`

- **Auth:** ecom key + `X-Pay-Link-Token`, via the shared validator above.
- **Handler logic:**
  ```
  invoice = validate_pay_link_token(request, invoice_id)  # 403 short-circuits here
  order = OrderDAO.get_by_id(invoice.order_id)
  client = ClientDAO.get_by_id(invoice.client_id)

  return 200, {
    "message": "Pay-link invoice retrieved",
    "data": {
      "invoice": { "invoice_number": invoice.invoice_number, "balance_due": invoice.balance_due (computed, existing logic), "status": invoice.status },
      "order": { "order_id": order.order_id, "allow_partial_payment": order.allow_partial_payment, "status": order.status },
      "client": { "first_name": client.first_name, "last_name": client.last_name, "email": client.email },
    }
  }
  ```
- Reuse the existing `balance_due` computation (already exists for the
  general `GET /api/invoices/id/<id>` endpoint) rather than re-deriving it
  — same value, narrower response shape only.
- Read-only. No DB write.

### `POST /api/pay-link/<invoice_id>/payments`

- **Auth:** ecom key + `X-Pay-Link-Token`, via the shared validator above.
- **Request body:**
  ```json
  { "amount": "50.00", "payment_source": "Helcim" | "Square", "transaction_number": "<gateway txn id>" }
  ```
  No `order_id`/`invoice_id` (from the URL/token), no `payment_method`
  field — always hardcoded `"Online"` server-side.
- **Handler logic:**
  ```
  invoice = validate_pay_link_token(request, invoice_id)  # 403 short-circuits here

  balance_due = compute_balance_due(invoice)  # existing logic
  if balance_due <= 0:
      return 409  # already paid — nothing to charge

  charge_amount = min(parse_decimal(request.body["amount"]), balance_due)
  if charge_amount <= 0:
      return 400

  # Reuse the existing internal payment-creation function that
  # POST /api/payments/create's handler already calls — same DAO writes,
  # same Deposit Received/Payment Received + invoice Paid/Pending cascade.
  # Call the internal function directly, NOT via an HTTP self-call, and
  # NOT by duplicating its logic — this is the one place code reuse across
  # the two flows is fine, since it's internal, not a shared HTTP surface.
  payment = create_payment_internal(
      order_id=invoice.order_id,
      invoice_id=invoice_id,
      amount=charge_amount,
      payment_method="Online",       # hardcoded, not from request body
      payment_source=request.body["payment_source"],
      transaction_number=request.body["transaction_number"],
  )

  PayLinkConsumptionDAO.create(
      invoice_id=invoice_id,
      exp=<exp parsed from the validated token>,
      consumed_at=current_unix_time(),
      payment_id=payment.payment_id,
  )
  # Optional, not required for correctness (step 6 of the validator already
  # blocks reuse independent of this): also clear invoice.active_pay_link_exp
  # back to None here.

  return 201, {
    "message": "Payment recorded",
    "data": {
      "payment_id": payment.payment_id,
      "balance_due_after": compute_balance_due(invoice) (post-write),
      "invoice_status": invoice.status (post-write),
    }
  }
  ```
- **Ordering matters:** the consumption record must be written only after
  the payment itself is confirmed persisted — if the internal payment
  function can partially fail, don't write consumption on a failed/rolled
  back attempt (a customer should be able to retry with the same still-live
  token if the charge itself never actually landed).

## What must NOT change

- `GET /invoices/id/<id>`, `GET /orders/full/<id>`, `POST /payments/create`,
  and every other existing `X-Order-Token`-gated endpoint: **zero code
  changes**. No new branch, no awareness of `X-Pay-Link-Token`,
  `PAY_LINK_TOKEN_SECRET`, or `active_pay_link_exp` inside their handlers.
- `access_token_hash` / the existing `X-Order-Token` validation function:
  untouched, not reused, not extended. The new validator above is a
  separate function.
- No existing response shape changes on any endpoint outside the three new
  ones.

## Verification (once implemented in `sw-db-lambda`)

1. Mint: `GET /api/pay-link/<invoice_id>/token?exp=<future_ts>` with the
   admin key → `200` + a `pay_link_token` string shaped `<exp>.<hex>`;
   confirm `invoice.active_pay_link_exp` now equals that `exp` in DB.
2. Read: `GET /api/pay-link/<invoice_id>` with the ecom key +
   `X-Pay-Link-Token: <minted token>` → `200` with the purpose-built shape;
   same call with a bit flipped in the token → `403`; same call after
   `exp` has passed (or with a manually-constructed past `exp`) → `403`.
3. Supersession: mint a second token for the same invoice (different
   `exp`), then retry step 2 with the **first** token → `403`.
4. Payment: `POST /api/pay-link/<invoice_id>/payments` with a valid,
   unconsumed token → `201`, confirm a Payment record exists, a
   `pay_link_consumption` row exists for `(invoice_id, exp)`, and the
   existing Deposit Received/Payment Received cascade fired exactly as it
   does for `POST /api/payments/create`.
5. Replay: retry the same `POST /api/pay-link/<invoice_id>/payments` call
   with the now-consumed token → `403`; retry `GET /api/pay-link/<invoice_id>`
   with it too → `403` (read access also dies on consumption, not just
   writes).
6. Cross-invoice replay: mint a token for invoice A, present it (with
   invoice A's own `exp`) against invoice B's path → `403` (HMAC mismatch,
   since `order_id`/`invoice_id` differ).
7. Admin/`X-Order-Token` rejection: call any of the three new endpoints
   with the admin key, or with a valid `X-Order-Token` but no
   `X-Pay-Link-Token` → `403` in both cases.
